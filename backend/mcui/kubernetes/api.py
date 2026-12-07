"""Routes of the k3s feature (D102), under /api/kubernetes.

Seeing a project's cluster needs read in the project; making or deleting one, and the
kubeconfig, need manage (project admins and cluster admins, as the owner decided). A
project user's manage right needs a restricted project (D81), and a cluster needs an
unrestricted one for now, so until LXD's fix only cluster admins can make one.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from mcui.api.deps import (
    AdminDep,
    ProjectManageDep,
    ProjectReadDep,
    ScopeDep,
    ServicesDep,
)
from mcui.api.instances import NAME, ProjectName
from mcui.kubernetes import apps_api, nodes
from mcui.kubernetes.kube import KubeError
from mcui.kubernetes.nodes import DEFAULT_VERSION, PRESETS, Size
from mcui.kubernetes.service import Acme, K3s, Problem, Spec, too_old
from mcui.kubernetes.stacks import Problem as StackProblem
from mcui.lxd.client import LXDError
from mcui.services import Services

NODE = r"^[a-z][a-z0-9-]{0,38}[a-z0-9]$"  # a node's VM: <cluster>-<n>
router = APIRouter(prefix="/api/kubernetes")


def get_k3s(services: ServicesDep) -> K3s:
    k: K3s = services.kubernetes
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
async def versions(_: ScopeDep, k3s: K3sDep) -> dict[str, Any]:
    """k3s's release channels (stable, latest, one per minor), checked hourly."""
    usable = await k3s.channels()
    return {"default": usable.get("stable", nodes.DEFAULT_VERSION), "channels": usable}


@router.get("/projects/{project}/options")
async def options(project: ProjectName, session: ProjectManageDep, k3s: K3sDep) -> dict[str, Any]:
    """What the create form offers in this project: for those who may make one, as it
    tells of the cluster's pools and members (D81's cluster views; D102 review)."""
    ops = k3s.ops()
    if ops is None:
        raise HTTPException(status_code=503, detail="LXD is not configured")
    try:
        missing = await ops.missing_extensions()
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
        "unsupported": too_old(missing) if missing else "",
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


class Upgrade(BaseModel):
    version: str = Field(max_length=40)


@router.post("/projects/{project}/cluster/upgrade")
async def upgrade_cluster(
    project: ProjectName, body: Upgrade, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    """Upgrade k3s on every node in turn, after an etcd snapshot (D102, K2)."""
    try:
        await k3s.upgrade(project, body.version, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return {"status": "upgrading"}


class AddNodes(BaseModel):
    kind: Literal["agent", "servers"]


@router.post("/projects/{project}/cluster/nodes")
async def add_nodes(
    project: ProjectName, body: AddNodes, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    """A worker, or two more servers for high availability (K5g)."""
    try:
        await k3s.add_nodes(project, body.kind, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e
    return {"status": "adding"}


@router.delete("/projects/{project}/cluster/nodes/{node}")
async def remove_node(
    project: ProjectName,
    node: Annotated[str, Path(pattern=NODE, max_length=40)],
    session: ProjectManageDep,
    k3s: K3sDep,
) -> dict[str, str]:
    """A worker drained and deleted (K5g); servers stay."""
    try:
        await k3s.remove_node(project, node, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return {"status": "removing"}


@router.delete("/projects/{project}/cluster")
async def delete_cluster(
    project: ProjectName, session: ProjectManageDep, k3s: K3sDep, keep_volumes: bool = True
) -> dict[str, str]:
    try:
        await k3s.delete(project, keep_volumes, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return {"status": "deleting"}


@router.get("/projects/{project}/cluster/snapshots")
async def list_snapshots(project: ProjectName, _: ProjectManageDep, k3s: K3sDep) -> dict[str, Any]:
    """The etcd snapshots on the cluster's first server (K5l)."""
    try:
        return await k3s.snapshots(project)
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e


@router.post("/projects/{project}/cluster/snapshots")
async def take_snapshot(
    project: ProjectName, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    try:
        return {"snapshot": await k3s.take_snapshot(project, session.user.username)}
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e


class Restore(BaseModel):
    snapshot: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,250}$")


@router.post("/projects/{project}/cluster/restore")
async def restore_cluster(
    project: ProjectName, body: Restore, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    """Put Kubernetes back as an etcd snapshot had it (K5l): in the background."""
    try:
        await k3s.restore(project, body.snapshot, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e
    return {"status": "restoring"}


class Web(BaseModel):
    enabled: bool
    address: str = Field(default="", max_length=15)  # "": the next free one
    ca_domain: str = Field(default="", max_length=200)  # "": no CA


@router.put("/projects/{project}/cluster/web")
async def set_web(
    project: ProjectName, body: Web, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    """The cluster's web address and its CA (D102, K4b)."""
    try:
        await k3s.set_web(
            project, body.enabled, body.address, body.ca_domain, session.user.username
        )
    except Problem as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e
    return {"status": "set"}


class AcmeIn(BaseModel):
    email: str = Field(default="", max_length=254)
    server: Literal["staging", "production"] = "staging"
    http: bool = False
    dns_server: str = Field(default="", max_length=260)
    dns_zone: str = Field(default="", max_length=253)
    dns_key_name: str = Field(default="", max_length=253)
    dns_key_alg: Literal["hmac-sha256", "hmac-sha512", "hmac-sha1"] = "hmac-sha256"
    dns_key_secret: str = Field(default="", max_length=1024)  # write-only; empty keeps
    shared: bool = False  # the MicroCloud's zone, a key made here (K4b-3)
    wildcard: bool = False


@router.put("/projects/{project}/cluster/acme")
async def set_acme(
    project: ProjectName, body: AcmeIn, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    """Let's Encrypt for the cluster's host names (D102, K4b-2)."""
    try:
        await k3s.set_acme(project, Acme(**body.model_dump()), session.user.username)
    except Problem as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"status": "set"}


class DnsDefault(BaseModel):
    server: str = Field(default="", max_length=260)  # "": none
    zone: str = Field(default="", max_length=253)
    alg: Literal["hmac-sha256", "hmac-sha512", "hmac-sha1"] = "hmac-sha256"


@router.get("/dns")
async def get_dns(_: AdminDep, k3s: K3sDep) -> dict[str, Any]:
    """The MicroCloud's DNS zone for clusters' DNS-01 (cluster admins; K4b-3)."""
    return {"dns": k3s.dns_default()}


@router.put("/dns")
async def put_dns(body: DnsDefault, session: AdminDep, k3s: K3sDep) -> dict[str, str]:
    try:
        k3s.set_dns_default(body.server, body.zone, body.alg, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"status": "set"}


@router.get("/projects/{project}/cluster/bind")
async def bind_lines(
    project: ProjectName, session: AdminDep, k3s: K3sDep, services: ServicesDep
) -> PlainTextResponse:
    """The cluster's key for bind9, with its secret (cluster admins: they run the DNS
    server; audited)."""
    try:
        text = k3s.bind_lines(project)
    except Problem as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    services.store.audit(session.user.username, "k3s.dns.key", project)
    return PlainTextResponse(text, headers={"cache-control": "no-store"})


class StorageIn(BaseModel):
    local_pool: str = Field(default="", max_length=63)  # "": no local class


@router.get("/projects/{project}/cluster/storage")
async def get_storage(project: ProjectName, session: AdminDep, k3s: K3sDep) -> dict[str, Any]:
    """The local LXD pools to choose from for the local class (cluster admins; K5a)."""
    row = k3s.row(project)
    if row is None:
        raise HTTPException(status_code=404, detail=f"project {project} has no cluster")
    try:
        choices = await k3s.local_pools()
    except Problem as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e
    return {"local_pool": row["local_pool"], "choices": choices}


@router.put("/projects/{project}/cluster/storage")
async def set_storage(
    project: ProjectName, body: StorageIn, session: AdminDep, k3s: K3sDep
) -> dict[str, str]:
    """The cluster's local StorageClass on a local LXD pool (cluster admins: a pool's a
    MicroCloud-wide thing; K5a)."""
    try:
        await k3s.set_local_pool(project, body.local_pool, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e
    except KubeError as e:
        raise HTTPException(status_code=502, detail=f"the cluster: {e}") from e
    return {"status": "set"}


@router.get("/projects/{project}/cluster/ca.crt")
async def ca_certificate(project: ProjectName, _: ProjectReadDep, k3s: K3sDep) -> PlainTextResponse:
    """The cluster CA's certificate, to trust on devices (public: no key)."""
    row = k3s.row(project)
    if row is None or not row["ca_domain"]:
        raise HTTPException(status_code=404, detail="the cluster has no CA")
    try:
        pem = await k3s.ca_certificate(project)
    except Exception as e:  # noqa: BLE001 - the cluster's API: said, as any other
        raise HTTPException(status_code=502, detail=f"the cluster: {e}") from e
    if not pem:
        raise HTTPException(status_code=409, detail="the CA isn't made yet: try again shortly")
    return PlainTextResponse(
        pem,
        media_type="application/x-pem-file",
        headers={"content-disposition": f'attachment; filename="{project}-ca.crt"'},
    )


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


class MyKubeconfig(BaseModel):
    days: int = Field(default=30, ge=1, le=90)


@router.get("/projects/{project}/cluster/kubeconfigs")
async def kubeconfigs(project: ProjectName, session: ProjectReadDep, k3s: K3sDep) -> dict[str, Any]:
    """Per-user kubeconfigs (K5f): a cluster admin sees everyone's, others their own; and
    what one of theirs would be allowed."""
    user = session.user
    rows = k3s.kubeconfig_rows(project, None if user.is_admin else user.username)
    return {"kubeconfigs": rows, "role": k3s.kube_role(user, project)}


@router.post("/projects/{project}/cluster/kubeconfig/mine")
async def my_kubeconfig(
    project: ProjectName, body: MyKubeconfig, session: ProjectReadDep, k3s: K3sDep
) -> JSONResponse:
    """A kubeconfig of one's own: as one's role in the app allows (K5f; audited). Its
    text, for the page to save (a POST: each makes a new token)."""
    try:
        text = await k3s.user_kubeconfig(project, session.user, body.days)
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except StackProblem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    file = f"{project}-{_safe_name(session.user.username)}-kubeconfig.yaml"
    return JSONResponse({"kubeconfig": text, "file": file}, headers={"cache-control": "no-store"})


@router.delete("/projects/{project}/cluster/kubeconfigs/{username:path}")
async def revoke_kubeconfig(
    project: ProjectName,
    username: Annotated[str, Path(max_length=256)],
    session: ProjectReadDep,
    k3s: K3sDep,
) -> dict[str, str]:
    """One's own kubeconfig revoked, or (cluster admins) anyone's; with no record too
    (an account left by a request cut short)."""
    if username != session.user.username and not session.user.is_admin:
        raise HTTPException(status_code=403, detail="only cluster admins revoke others'")
    try:
        await k3s.revoke_kubeconfig(project, username, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except StackProblem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    return {"status": "revoked"}


def _safe_name(username: str) -> str:
    """A username as part of a file name (any printable character can be in one)."""
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in username)[:64] or "user"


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


@router.get("/networks")
async def networks(_: AdminDep, k3s: K3sDep) -> list[dict[str, Any]]:
    """Each OVN network's own load balancer address pools (cluster admins; K4c)."""
    try:
        return await k3s.networks()
    except Problem as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except LXDError as e:
        raise HTTPException(status_code=502, detail=f"LXD: {e}") from e


@router.post("/networks/{net_project}/{network}/pools")
async def add_network_pool(
    net_project: Annotated[str, Path(pattern=NAME, max_length=63)],
    network: Annotated[str, Path(pattern=NAME, max_length=63)],
    body: NewPool,
    session: AdminDep,
    k3s: K3sDep,
) -> dict[str, Any]:
    try:
        return await k3s.add_network_pool(
            net_project, network, body.addresses, body.use, body.project, session.user.username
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


router.include_router(apps_api.router)  # stacks and apps (K3a)


def make(services: Services) -> K3s:
    from mcui.kubernetes.ops import Ops

    k = K3s(
        services.store,
        lambda: Ops(services.lxd) if services.lxd is not None else None,
        http=services.oidc_http,
    )
    if services.settings.metrics.collect:  # pods' use in the history too (K5m)
        k.metric_store = services.metrics
    return k
