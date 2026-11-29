"""Routes of the k3s feature (D102), under /api/experimental/k3s.

Seeing a project's cluster needs read in the project; making or deleting one, and the
kubeconfig, need manage (project admins and cluster admins, as the owner decided). A
project user's manage right needs a restricted project (D81), and a cluster needs an
unrestricted one for now, so until LXD's fix only cluster admins can make one.
"""

from __future__ import annotations

import time
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from mcui.api.deps import (
    AdminDep,
    ProjectManageDep,
    ProjectReadDep,
    ScopeDep,
    ServicesDep,
)
from mcui.api.instances import NAME, ProjectName
from mcui.experimental.k3s import nodes
from mcui.experimental.k3s.nodes import DEFAULT_VERSION, PRESETS, Size
from mcui.experimental.k3s.service import K3s, Problem, Spec
from mcui.lxd.client import LXDError
from mcui.services import Services

router = APIRouter(prefix="/api/experimental/k3s")

CHANNELS_URL = "https://update.k3s.io/v1-release/channels"
_channels: dict[str, Any] = {"at": None, "data": {}}  # at: when last asked (monotonic)


def get_k3s(services: ServicesDep) -> K3s:
    k: K3s = services.experimental["k3s"]
    return k


K3sDep = Annotated[K3s, Depends(get_k3s)]


class Create(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,22}[a-z0-9]$")
    nodes: Literal[1, 3] = 1
    preset: Literal["small", "medium", "large", "custom"] = "small"
    cpu: int | None = Field(default=None, ge=2, le=64)
    memory_gib: int | None = Field(default=None, ge=3, le=512)
    disk_gib: int | None = Field(default=None, ge=20, le=4096)
    pool: str = Field(pattern=NAME, max_length=63)
    network: str = Field(pattern=NAME, max_length=63)
    version: str = Field(default=DEFAULT_VERSION, max_length=40)
    dns: list[str] = Field(default_factory=list, max_length=3)
    api_address: str = Field(default="", max_length=45)  # or "auto": the uplink's next free

    def spec(self) -> Spec:
        if self.preset == "custom":
            if None in (self.cpu, self.memory_gib, self.disk_gib):
                raise HTTPException(
                    status_code=400, detail="a custom size needs CPU, memory and disk"
                )
            size = Size(int(self.cpu or 0), int(self.memory_gib or 0), int(self.disk_gib or 0))
        else:
            size = PRESETS[self.preset]
        return Spec(
            name=self.name,
            nodes=self.nodes,
            size=size,
            pool=self.pool,
            network=self.network,
            version=self.version,
            dns=[d.strip() for d in self.dns if d.strip()],
            api_address=self.api_address.strip(),
        )


@router.get("/clusters")
async def list_clusters(scope: ScopeDep, k3s: K3sDep) -> list[dict[str, Any]]:
    return scope.keep(k3s.rows())


@router.get("/versions")
async def versions(_: ScopeDep, services: ServicesDep) -> dict[str, Any]:
    """k3s's release channels (stable, latest, one per minor), checked hourly."""
    if _channels["at"] is None or time.monotonic() - _channels["at"] > 3600:
        try:
            r = await services.oidc_http.get(CHANNELS_URL, timeout=10)
            data = {
                c["name"]: c["latest"]
                for c in r.json().get("data", [])
                if isinstance(c, dict) and nodes.VERSION.match(str(c.get("latest", "")))
            }
            if data:
                _channels.update(at=time.monotonic(), data=data)
        except (httpx.HTTPError, ValueError, AttributeError):
            # the default below will do; tried again in five minutes, not on every form
            # load (D102 review)
            _channels["at"] = time.monotonic() - 3300
    data = dict(_channels["data"]) or {"stable": nodes.DEFAULT_VERSION}
    usable = {k: v for k, v in data.items() if _usable(v)}
    return {"default": usable.get("stable", nodes.DEFAULT_VERSION), "channels": usable}


def _usable(version: str) -> bool:
    try:
        nodes.check_version(version)
    except ValueError:
        return False
    return True


@router.get("/projects/{project}/options")
async def options(project: ProjectName, session: ProjectManageDep, k3s: K3sDep) -> dict[str, Any]:
    """What the create form offers in this project: for those who may make one, as it
    tells of the cluster's pools and members (D81's cluster views; D102 review)."""
    ops = k3s.ops()
    if ops is None:
        raise HTTPException(status_code=503, detail="LXD is not configured")
    try:
        config = await ops.project_config(project)
        pools = await ops.pools()
        nets = await ops.networks(project)
        members = await ops.members()
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e
    # what "auto" would take now on each OVN network, or why not; for cluster admins only,
    # as it's worked out from every project's addresses (D102 review). A failure here
    # leaves the rest of the form working.
    auto: dict[str, tuple[str | None, str]] = {}
    cache: dict[str, Any] = {}
    for n, t in nets:
        if t != "ovn":
            continue
        if not session.user.is_admin:
            auto[n] = (None, "only cluster admins see the pools")
            continue
        try:
            auto[n] = await k3s.next_address(project, n, cache=cache)
        except (Problem, LXDError) as e:
            auto[n] = (None, str(e))
    return {
        "restricted": config.get("restricted") == "true",
        "pools": [{"name": n, "driver": d} for n, d in pools],
        "networks": [
            {
                "name": n,
                "type": t,
                "next_address": auto.get(n, (None, ""))[0],
                "next_note": auto.get(n, (None, ""))[1],
            }
            for n, t in nets
            if t in ("ovn", "bridge")
        ],
        "members": len(members),
        "presets": {k: vars(v) for k, v in nodes.PRESETS.items()},
        "has_cluster": k3s.row(project) is not None,
    }


@router.get("/projects/{project}/cluster")
async def get_cluster(project: ProjectName, _: ProjectReadDep, k3s: K3sDep) -> dict[str, Any]:
    return {"cluster": await k3s.status(project)}


@router.post("/projects/{project}/cluster")
async def create_cluster(
    project: ProjectName, body: Create, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, Any]:
    try:
        return {"cluster": await k3s.create(project, body.spec(), session.user.username)}
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e


@router.delete("/projects/{project}/cluster")
async def delete_cluster(
    project: ProjectName, session: ProjectManageDep, k3s: K3sDep, keep_volumes: bool = True
) -> dict[str, str]:
    try:
        await k3s.delete(project, keep_volumes, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return {"status": "deleting"}


@router.get("/projects/{project}/cluster/kubeconfig")
async def kubeconfig(
    project: ProjectName, session: ProjectManageDep, k3s: K3sDep, services: ServicesDep
) -> PlainTextResponse:
    """The cluster's admin kubeconfig (project and cluster admins; audited)."""
    try:
        text = k3s.kubeconfig(project)
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    services.store.audit(session.user.username, "k3s.kubeconfig", project)
    return PlainTextResponse(
        text,
        media_type="application/yaml",
        headers={
            "content-disposition": f'attachment; filename="{project}-kubeconfig.yaml"',
            "cache-control": "no-store",
        },
    )


class NewPool(BaseModel):
    # a subnet, first-last, first- (to the OVN range or the subnet's end) or one address
    addresses: str = Field(max_length=40)
    use: Literal["api", "services"] = "api"
    project: str = Field(default="", pattern=r"^$|" + NAME, max_length=63)  # "": shared


@router.get("/uplinks")
async def uplinks(_: AdminDep, k3s: K3sDep) -> list[dict[str, Any]]:
    """Each uplink's load balancer address pools (cluster admins)."""
    try:
        return await k3s.uplinks()
    except Problem as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e


@router.post("/uplinks/{uplink}/pools")
async def add_pool(
    uplink: Annotated[str, Path(pattern=NAME, max_length=63)],
    body: NewPool,
    session: AdminDep,
    k3s: K3sDep,
) -> dict[str, Any]:
    try:
        return await k3s.add_pool(
            uplink, body.addresses, body.use, body.project, session.user.username
        )
    except Problem as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e


@router.delete("/pools/{pool_id}")
async def delete_pool(pool_id: int, session: AdminDep, k3s: K3sDep) -> dict[str, str]:
    try:
        k3s.delete_pool(pool_id, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return {"status": "deleted"}


def make(services: Services) -> K3s:
    from mcui.experimental.k3s.ops import Ops

    return K3s(services.store, lambda: Ops(services.lxd) if services.lxd is not None else None)
