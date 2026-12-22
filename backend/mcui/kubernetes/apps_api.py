"""Routes for stacks and apps (D102, K3a), under /api/kubernetes/projects/{project}.

Reading (stacks, apps, pods, logs, events) needs read in the project; deploying and
changing need manage (for now cluster admins: clusters are in unrestricted projects).
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Iterable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from mcui.api.deps import (
    AdminDep,
    ProjectManageDep,
    ProjectOperateDep,
    ProjectReadDep,
    ServicesDep,
)
from mcui.api.instances import ProjectName
from mcui.kubernetes import apps, certs, compose, helm, podshell, shares, templates, web
from mcui.kubernetes.kube import KubeError
from mcui.kubernetes.service import K3s
from mcui.kubernetes.service import Problem as ClusterProblem
from mcui.kubernetes.stacks import Problem
from mcui.kubernetes.switch import hidden_categories
from mcui.lxd.client import LXDError
from mcui.streams import Stream, session_key

router = APIRouter(prefix="/projects/{project}")  # under the feature's /api/kubernetes

K8S_NAME = r"^[a-z]([a-z0-9-]{0,61}[a-z0-9])?$"
POD_NAME = r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$"
Stack = Annotated[str, Path(pattern=K8S_NAME, max_length=63)]
App = Annotated[str, Path(pattern=K8S_NAME, max_length=63)]
Pod = Annotated[str, Path(pattern=POD_NAME, max_length=253)]
FOLLOW_SECONDS = 600  # a followed log ends after ten minutes; the page offers it again


def get_k3s(services: ServicesDep) -> K3s:
    k: K3s = services.kubernetes
    return k


K3sDep = Annotated[K3s, Depends(get_k3s)]


async def _do[T](job: Awaitable[T]) -> T:
    try:
        return await job
    except Problem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    except ClusterProblem as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except (KubeError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


class PortIn(BaseModel):
    port: int = Field(ge=1, le=65535)
    protocol: Literal["TCP", "UDP"] = "TCP"
    name: str = Field(default="", max_length=15)
    public: bool = False  # on a MicroCloud address too (K4a)
    host: str = Field(default="", max_length=253)  # a web address's host name (K4b)


class EnvIn(BaseModel):
    name: str = Field(max_length=128)
    value: str = Field(default="", max_length=32768)
    from_secret: str = Field(default="", max_length=253)


class VolumeIn(BaseModel):
    size_gib: int = Field(ge=1, le=4096)
    mount_path: str = Field(max_length=1024)
    storage_class: Literal["ceph", "cephfs", "local"] = "ceph"
    claim: str = Field(default="", max_length=253)  # an existing claim in the stack
    seed: str = Field(default="", max_length=253)  # a claim whose files start it (D116)
    owner: str = Field(default="", max_length=11)  # "uid[:gid]" of a new volume (D116)


class MountIn(BaseModel):
    claim: str = Field(max_length=253)
    mount_path: str = Field(max_length=1024)
    read_only: bool = False


class FileIn(BaseModel):
    path: str = Field(max_length=1024)
    content: str = Field(max_length=apps.MAX_FILES_BYTES)


class CheckIn(BaseModel):
    kind: Literal["http", "tcp"]
    port: int = Field(ge=1, le=65535)
    path: str = Field(default="/", max_length=1024)
    # a liveness probe too: off unless asked (owner, 2026-12-22); forms stored before it
    # was asked for read as on (apps.Check's default), as those apps were made
    restart: bool = False


class Deploy(BaseModel):
    stack: str = Field(pattern=K8S_NAME, max_length=63)
    name: str = Field(pattern=K8S_NAME, max_length=apps.MAX_APP_NAME)
    image: str = Field(max_length=255)
    replicas: int = Field(default=1, ge=0, le=20)
    env: list[EnvIn] = Field(default_factory=list, max_length=100)
    secret_env: dict[str, str] = Field(default_factory=dict, max_length=50)  # write-only
    ports: list[PortIn] = Field(default_factory=list, max_length=20)
    volume: VolumeIn | None = None
    cpu: str = Field(default="", max_length=16)
    memory: str = Field(default="", max_length=16)
    command: list[str] = Field(default_factory=list, max_length=50)
    args: list[str] = Field(default_factory=list, max_length=100)
    check: CheckIn | None = None
    files: list[FileIn] = Field(default_factory=list, max_length=apps.MAX_FILES)
    mounts: list[MountIn] = Field(default_factory=list, max_length=apps.MAX_MOUNTS)  # K5c
    template: str = Field(default="", max_length=48)  # set by a template's deploy (K5c)
    pull: Literal["", "always", "if-not-present"] = ""
    registry: str = Field(default="", max_length=260)
    registry_username: str = Field(default="", max_length=256)  # write-only, with the
    registry_password: str = Field(default="", max_length=4096)  # registry's password
    address: str = Field(default="", max_length=15)  # its public ports' (K4a); "": next free
    kind: Literal["deployment", "statefulset", "job", "cronjob"] = "deployment"  # K5a, K5d
    schedule: str = Field(default="", max_length=200)  # a cronjob's (K5d)
    time_zone: str = Field(default="", max_length=80)
    concurrency: Literal["forbid", "allow", "replace"] = "forbid"
    suspend: bool = False
    retries: int = Field(default=2, ge=0, le=apps.MAX_RETRIES)
    timeout_minutes: int = Field(default=0, ge=0, le=apps.MAX_TIMEOUT_MINUTES)
    tls: Literal["", "cluster", "upload", "letsencrypt", "default"] = ""  # its host names' HTTPS
    tls_cert: str = Field(default="", max_length=65536)  # write-only, an uploaded certificate
    tls_key: str = Field(default="", max_length=16384)  # and its key; empty keeps the set

    def pem(self) -> tuple[str, str] | None:
        if self.tls_cert and self.tls_key:
            return self.tls_cert, self.tls_key
        if self.tls_cert or self.tls_key:
            raise HTTPException(status_code=400, detail="a certificate needs its key, and both")
        return None

    def auth(self) -> tuple[str, str] | None:
        if self.registry_username and self.registry_password:
            return self.registry_username, self.registry_password
        if self.registry_username or self.registry_password:
            raise HTTPException(
                status_code=400, detail="a registry needs both a username and a password"
            )
        return None

    def spec(self) -> apps.AppSpec:
        return apps.AppSpec(
            stack=self.stack,
            name=self.name,
            image=self.image.strip(),
            replicas=self.replicas,
            env=[apps.Env(e.name, e.value, e.from_secret) for e in self.env],
            secret_env=sorted(self.secret_env),
            ports=[
                apps.Port(p.port, p.protocol, p.name, p.public, p.host.strip().lower())
                for p in self.ports
            ],
            volume=apps.Volume(
                self.volume.size_gib,
                self.volume.mount_path,
                self.volume.storage_class,
                self.volume.claim.strip(),
                self.volume.seed.strip(),
                owner=self.volume.owner.strip(),
            )
            if self.volume
            else None,
            mounts=[apps.Mount(m.claim.strip(), m.mount_path, m.read_only) for m in self.mounts],
            template=self.template,
            cpu=self.cpu.strip(),
            memory=self.memory.strip(),
            command=self.command,
            args=self.args,
            check=apps.Check(self.check.kind, self.check.port, self.check.path, self.check.restart)
            if self.check
            else None,
            files=[apps.File(f.path, f.content) for f in self.files],
            pull=self.pull,
            registry=self.registry.strip().lower(),
            address=self.address.strip(),
            kind=self.kind,
            tls=self.tls,
            schedule=self.schedule.strip(),
            time_zone=self.time_zone.strip(),
            concurrency=self.concurrency,
            suspend=self.suspend,
            retries=self.retries,
            timeout_minutes=self.timeout_minutes,
        )


class Scale(BaseModel):
    replicas: int = Field(ge=0, le=20)


class StackSecrets(BaseModel):
    values: dict[str, str] = Field(min_length=1, max_length=50)


@router.get("/stacks")
async def stacks(project: ProjectName, _: ProjectReadDep, k3s: K3sDep) -> list[dict[str, Any]]:
    return await _do(k3s.stacks.stacks(project))


@router.get("/capacity")
async def get_capacity(project: ProjectName, _: ProjectReadDep, k3s: K3sDep) -> dict[str, Any]:
    """Kubernetes' view of the nodes' room: requests and limits against allocatable (K5k)."""
    return await _do(k3s.stacks.capacity(project))


@router.get("/pod-usage")
async def get_pod_usage(
    project: ProjectName,
    _: ProjectReadDep,
    k3s: K3sDep,
    stack: Annotated[str, Query(max_length=63, pattern=r"^$|^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")] = "",
    app: Annotated[str, Query(max_length=63)] = "",
) -> dict[str, Any]:
    """What each pod uses now, against its requests and limits (K5m); ``history``:
    whether their use over time is kept (metric collection on)."""
    got = await _do(k3s.stacks.pod_usage(project, stack, app))
    return {**got, "history": k3s.metric_store is not None}


@router.get("/apps")
async def list_apps(project: ProjectName, _: ProjectReadDep, k3s: K3sDep) -> list[dict[str, Any]]:
    return await _do(k3s.stacks.apps(project))


@router.post("/apps")
async def deploy(
    project: ProjectName, body: Deploy, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    await _address_ok(k3s, project, body)
    user = session.user.username
    await _do(
        k3s.stacks.deploy(
            project, body.spec(), body.secret_env, user, body.auth(), tls_pem=body.pem()
        )
    )
    return {"status": "deployed"}


async def _address_ok(
    k3s: K3s, project: str, body: Deploy, new: bool = True, picked: Iterable[str] = ()
) -> None:
    """An asked-for address in a services pool the project may use, and host names the
    cluster can serve that no other app has, said at once rather than on the app's page
    later (review)."""
    address = body.address.strip()
    row = k3s.row(project)
    local = body.volume and body.volume.storage_class == "local"
    if local and row is not None and not row["local_pool"]:  # K5a: only with a local pool
        raise HTTPException(
            status_code=400,
            detail="the cluster has no local storage: name a local LXD pool on its page",
        )
    hosts = [p.host.strip().lower() for p in body.ports if p.host]
    if hosts and row is not None:  # K4b: through the cluster's web address
        if new and not row["web"]:  # an edit with its web off waits for it (review)
            raise HTTPException(
                status_code=400,
                detail="the cluster's web address is off: switch it on on the cluster's page",
            )
        domain = row["ca_domain"]
        if body.tls == "cluster" and not domain:
            raise HTTPException(status_code=400, detail="the cluster has no CA: give it a domain")
        if body.tls == "cluster" and any(not web.under(h, domain) for h in hosts):
            raise HTTPException(
                status_code=400,
                detail=f"the cluster's CA signs names under {domain} only",
            )
        if body.tls == "default":  # K4b-3: the cluster's wildcard covers one level
            zone = web.default_zone(row)
            if not zone:
                raise HTTPException(
                    status_code=400, detail="the cluster has no wildcard certificate"
                )
            for h in hosts:
                if not (h == zone or (h.endswith("." + zone) and "." not in h[: -len(zone) - 1])):
                    raise HTTPException(
                        status_code=400,
                        detail=f"{h}: the cluster's wildcard covers *.{zone} (one level)",
                    )
        if body.tls == "letsencrypt":  # K4b-2: a way to prove each name
            if not web.acme_on(row):
                raise HTTPException(
                    status_code=400, detail="the cluster has no Let's Encrypt set up"
                )
            zone = row["dns_zone"]
            for h in hosts:
                if not (zone and web.under(h, zone)) and not row["acme_http"]:
                    raise HTTPException(
                        status_code=400,
                        detail=f"{h}: Let's Encrypt can't check it: it isn't in the DNS zone"
                        f"{f' {zone}' if zone else ''} and HTTP-01 is off",
                    )
        taken = await _do(k3s.stacks.hosts(project))
        mine = {(body.stack, n) for n in apps.ingress_names(body.name)}
        for h in hosts:
            if h in taken and taken[h] not in mine:
                raise HTTPException(
                    status_code=409, detail=f"{h} is another app's ({taken[h][0]}/{taken[h][1]})"
                )
    if not address or row is None or not any(p.public for p in body.ports):
        return
    try:
        why = await k3s.in_pool(project, row["network"], "services", address)
    except (ClusterProblem, LXDError) as e:
        why = str(e)
    if why:
        raise HTTPException(status_code=400, detail=why)
    # another app's, or just chosen for another deploy (owner, 2026-12-21)
    own = (body.stack, apps.public_name(body.name))
    web_address = str(row.get("web_address") or "") if row.get("web") else None
    if why := await k3s.lbs.taken(project, address, own, picked, web_address):
        raise HTTPException(status_code=409, detail=why)


@router.put("/apps/{stack}/{app}")
async def edit_app(
    project: ProjectName,
    stack: Stack,
    app: App,
    body: Deploy,
    session: ProjectManageDep,
    k3s: K3sDep,
) -> dict[str, Any]:
    """The same form, applied as a rolling update. Secret values left out are kept."""
    if (body.stack, body.name) != (stack, app):
        raise HTTPException(status_code=400, detail="an app's stack and name can't change")
    await _address_ok(k3s, project, body, new=False)
    user = session.user.username
    notes = await _do(
        k3s.stacks.update(
            project, body.spec(), body.secret_env, user, body.auth(), tls_pem=body.pem()
        )
    )
    k3s.forget_update(project, stack, app)  # its image may have changed (K5d)
    return {"status": "updated", "notes": notes}


class Image(BaseModel):
    image: str = Field(min_length=1, max_length=255)


@router.post("/apps/{stack}/{app}/image")
async def set_image(
    project: ProjectName,
    stack: Stack,
    app: App,
    body: Image,
    session: ProjectManageDep,
    k3s: K3sDep,
) -> dict[str, str]:
    await _do(k3s.stacks.set_image(project, stack, app, body.image, session.user.username))
    k3s.forget_update(project, stack, app)  # its last check was of the old image (K5d)
    return {"status": "updating"}


@router.get("/apps/{stack}/{app}/yaml")
async def get_yaml(
    project: ProjectName, stack: Stack, app: App, _: ProjectManageDep, k3s: K3sDep
) -> dict[str, Any]:
    """The app's Deployment as the cluster has it (shown as YAML; JSON is YAML). For those
    who manage the project: an app made otherwise may hold values only kubeconfig holders
    saw (D102 review)."""
    return await _do(k3s.stacks.yaml(project, stack, app))


@router.put("/apps/{stack}/{app}/yaml")
async def put_yaml(
    project: ProjectName,
    stack: Stack,
    app: App,
    body: dict[str, Any],
    session: AdminDep,
    k3s: K3sDep,
) -> dict[str, str]:
    """Cluster admins only: YAML can ask for anything the form can't (D102)."""
    await _do(k3s.stacks.set_yaml(project, stack, app, body, session.user.username))
    return {"status": "applied"}


@router.get("/apps/{stack}/{app}")
async def get_app(
    project: ProjectName,
    stack: Stack,
    app: App,
    _: ProjectReadDep,
    k3s: K3sDep,
    services: ServicesDep,
) -> dict[str, Any]:
    got = await _do(k3s.stacks.app(project, stack, app))
    if (got.get("form") or {}).get("tls") == "default" and got.get("web"):
        # on the cluster's wildcard: its state is the app's (K4b-4)
        got["certificate"] = await certs.state(
            k3s.stacks.client(project), web.SYSTEM, _default_cert(k3s, project)
        )
    acme = k3s.lbs.state(project).acme_state
    if got.get("certificate") and (got.get("form") or {}).get("tls") == "letsencrypt" and acme:
        got["certificate"] = f"the cluster's Let's Encrypt account: {acme}"  # the cause
    if got.get("certificate"):  # after the account's: the hint for what's shown (review)
        got["certificate_hint"] = certs.hint(got["certificate"])
    if got.get("public"):  # why it has no address yet, if the controller said (K4a)
        seen = k3s.lbs.state(project).services.get(f"{stack}/{got['public']['service']}")
        got["public"]["error"] = (seen or {}).get("error", "")
    got["update"] = k3s.update_of(project, stack, app)  # its image's last check (K5d)
    # when each claim fills at last week's rate (D112); whether its use is kept, and at
    # what levels the page says it's filling (review)
    got["volumes"] = await k3s.claim_estimates(project, stack, got.get("volumes") or [])
    got["history"] = k3s.metric_store is not None
    got["claim_levels"] = _claim_levels(services)
    return got


@router.get("/updates")
async def image_updates(project: ProjectName, _: ProjectReadDep, k3s: K3sDep) -> dict[str, Any]:
    """The last check of the apps' images for newer ones (K5d); one starts when due."""
    return k3s.updates(project)


@router.post("/updates/check")
async def check_image_updates(
    project: ProjectName, _: ProjectManageDep, k3s: K3sDep
) -> dict[str, Any]:
    """Check every app's image now (not again within a minute)."""
    return await _do(k3s.check_updates(project))


def _default_cert(k3s: K3s, project: str) -> str:
    """The certificate Traefik serves by default: Let's Encrypt's wildcard, else the
    cluster CA's."""
    row = k3s.row(project, with_secrets=True) or {}
    return web.LE_WILDCARD if web.acme_on(row) and web.wildcard_on(row) else web.WILDCARD


Claim = Annotated[str, Path(pattern=POD_NAME, max_length=253)]


class GrowIn(BaseModel):
    size_gib: int = Field(ge=1, le=4096)


class SnapshotIn(BaseModel):
    name: str = Field(pattern=POD_NAME, max_length=253)


class RestoreIn(BaseModel):
    claim: str = Field(pattern=POD_NAME, max_length=253)


class ShareIn(BaseModel):
    name: str = Field(pattern=POD_NAME, max_length=63)  # as the form's
    kind: Literal["nfs", "smb"]
    server: str = Field(max_length=253)
    path: str = Field(max_length=1024)
    read_only: bool = True
    nfs_version: Literal["4.2", "4.1", "4.0", "3"] = "4.1"
    uid: int = Field(default=1000, ge=0, le=2**31 - 1)
    gid: int = Field(default=1000, ge=0, le=2**31 - 1)
    username: str = Field(default="", max_length=104)
    password: str = Field(default="", max_length=256)
    domain: str = Field(default="", max_length=253)


class CredentialsIn(BaseModel):
    username: str = Field(max_length=104)
    password: str = Field(max_length=256)
    domain: str = Field(default="", max_length=253)


@router.post("/stacks/{stack}/shares")
async def add_share(
    project: ProjectName, stack: Stack, body: ShareIn, session: AdminDep, k3s: K3sDep
) -> dict[str, str]:
    """A network share as a claim (cluster admins: it points the cluster at a server on
    the LAN, with credentials; K5c)."""
    share, creds = _share(body)
    await _do(k3s.stacks.add_share(project, stack, share, creds, session.user.username))
    return {"status": "added"}


@router.put("/stacks/{stack}/shares/{claim}/credentials")
async def set_share_credentials(
    project: ProjectName,
    stack: Stack,
    claim: Claim,
    body: CredentialsIn,
    session: AdminDep,
    k3s: K3sDep,
) -> dict[str, str]:
    creds = (body.username, body.password, body.domain)
    await _do(k3s.stacks.set_share_credentials(project, stack, claim, creds, session.user.username))
    return {"status": "set"}


# --- the cluster's network shares (K5c part 3) -----------------------------------------

ShareName = Annotated[str, Path(pattern=POD_NAME, max_length=63)]  # as ShareIn.name


def _share(body: ShareIn) -> tuple[shares.Share, tuple[str, str, str] | None]:
    share = shares.Share(
        name=body.name,
        kind=body.kind,
        server=body.server,
        path=body.path,
        read_only=body.read_only,
        nfs_version=body.nfs_version,
        uid=body.uid,
        gid=body.gid,
    )
    return share, (body.username, body.password, body.domain) if body.kind == "smb" else None


@router.get("/shares")
async def list_cluster_shares(
    project: ProjectName, session: ProjectReadDep, k3s: K3sDep
) -> list[dict[str, Any]]:
    """The cluster's shares, each with the stacks that have it (None when the cluster
    can't be asked); the SMB account's name for cluster admins only (review)."""
    out = k3s.cluster_shares(project)
    copies: dict[str, list[tuple[str, str]]] | None = None
    if out:
        try:
            copies = await k3s.stacks.cluster_share_copies(project)
        except (Problem, KubeError):
            copies = None
    for s in out:
        s["stacks"] = None if copies is None else [st for st, _ in copies.get(s["name"], [])]
        if not session.user.is_admin:
            s["username"] = s["domain"] = ""
    return out


@router.post("/shares")
async def add_cluster_share(
    project: ProjectName, body: ShareIn, session: AdminDep, k3s: K3sDep
) -> dict[str, str]:
    """A share any stack of the cluster can use (cluster admins: it points the cluster at
    a server on the LAN, with an account); nothing is mounted yet."""
    share, creds = _share(body)
    try:
        k3s.add_cluster_share(project, share, creds, session.user.username)
    except Problem as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"status": "added"}


@router.put("/shares/{share}/credentials")
async def set_cluster_share_credentials(
    project: ProjectName, share: ShareName, body: CredentialsIn, session: AdminDep, k3s: K3sDep
) -> dict[str, Any]:
    """The account saved and given to every stack's copy; ``not_updated``: stacks that
    couldn't be reached (setting it again tries them again)."""
    creds = (body.username, body.password, body.domain)
    missed = await _do(
        k3s.set_cluster_share_credentials(project, share, creds, session.user.username)
    )
    return {"status": "set", "not_updated": missed}


@router.delete("/shares/{share}")
async def delete_cluster_share(
    project: ProjectName, share: ShareName, session: AdminDep, k3s: K3sDep
) -> dict[str, str]:
    await _do(k3s.delete_cluster_share(project, share, session.user.username))
    return {"status": "deleted"}


@router.post("/shares/{share}/stacks/{stack}")
async def use_cluster_share(
    project: ProjectName, share: ShareName, stack: Stack, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    """The cluster's share as a claim of the stack (made if new): anyone managing the
    project, as a cluster admin defined it (owner, 2026-12-06)."""
    made = await _do(k3s.use_cluster_share(project, stack, share, session.user.username))
    return {"status": "added" if made else "there"}


def _claim_levels(services: Any) -> list[float]:
    """The claim alert's warning and critical levels (%), as Settings has them: the pages
    say "filling up" and "nearly full" at the same points (D112 review)."""
    alerts = getattr(services, "alerts", None)
    warn, crit = (
        alerts.thresholds().get("kubernetes_claims", (85.0, 95.0)) if alerts else (85.0, 95.0)
    )
    return [warn, crit]


@router.get("/storage")
async def get_storage(
    project: ProjectName, _: ProjectReadDep, k3s: K3sDep, services: ServicesDep
) -> dict[str, Any]:
    """Claims and snapshots (K5b), with how full each claim is (D112)."""
    got = await _do(k3s.stacks.storage(project))
    got["claim_levels"] = _claim_levels(services)
    return got


@router.post("/stacks/{stack}/claims/{claim}/grow")
async def grow_claim(
    project: ProjectName,
    stack: Stack,
    claim: Claim,
    body: GrowIn,
    session: ProjectManageDep,
    k3s: K3sDep,
) -> dict[str, str]:
    await _do(k3s.stacks.grow_claim(project, stack, claim, body.size_gib, session.user.username))
    return {"status": "growing"}


@router.post("/stacks/{stack}/claims/{claim}/snapshots")
async def snapshot_claim(
    project: ProjectName,
    stack: Stack,
    claim: Claim,
    body: SnapshotIn,
    session: ProjectManageDep,
    k3s: K3sDep,
) -> dict[str, str]:
    user = session.user.username
    await _do(k3s.stacks.snapshot_claim(project, stack, claim, body.name, user))
    return {"status": "taken"}


@router.delete("/stacks/{stack}/claims/{claim}")
async def delete_claim(
    project: ProjectName, stack: Stack, claim: Claim, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    # a network share: cluster admins, who add them (review)
    admin = session.user.is_admin
    await _do(k3s.stacks.delete_claim(project, stack, claim, session.user.username, admin))
    return {"status": "deleted"}


@router.post("/stacks/{stack}/snapshots/{snapshot}/restore")
async def restore_snapshot(
    project: ProjectName,
    stack: Stack,
    snapshot: Claim,
    body: RestoreIn,
    session: ProjectManageDep,
    k3s: K3sDep,
) -> dict[str, str]:
    user = session.user.username
    await _do(k3s.stacks.restore_snapshot(project, stack, snapshot, body.claim, user))
    return {"status": "restoring"}


@router.delete("/stacks/{stack}/snapshots/{snapshot}")
async def delete_snapshot(
    project: ProjectName, stack: Stack, snapshot: Claim, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    await _do(k3s.stacks.delete_snapshot(project, stack, snapshot, session.user.username))
    return {"status": "deleted"}


@router.get("/certificates")
async def certificates(
    project: ProjectName, _: ProjectReadDep, k3s: K3sDep
) -> list[dict[str, Any]]:
    """The cluster's certificates and what each is waiting on (K4b-4)."""
    return await _do(k3s.certificates(project))


@router.post("/certificates/{namespace}/{name}/retry")
async def retry_certificate(
    project: ProjectName,
    namespace: Stack,
    name: Annotated[str, Path(pattern=r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")],
    session: ProjectManageDep,
    k3s: K3sDep,
) -> dict[str, Any]:
    """Start a certificate again now, skipping cert-manager's back-off."""
    gone = await _do(k3s.retry_certificate(project, namespace, name, session.user.username))
    return {"status": "retrying", "removed": gone}


@router.post("/cluster/acme/test")
async def test_dns_key(project: ProjectName, _: ProjectManageDep, k3s: K3sDep) -> dict[str, Any]:
    """The cluster's DNS-01 key tried against its DNS server: a test TXT record added and
    removed (K4b-4)."""
    try:
        return await _do(k3s.test_dns_key(project))  # the cluster's errors a 4xx (review)
    except ClusterProblem as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/addresses")
async def service_addresses(project: ProjectName, _: ProjectReadDep, k3s: K3sDep) -> dict[str, Any]:
    """The cluster's Services on MicroCloud addresses, as the last pass found them, and
    the services pools' next free address (K4a)."""
    row = k3s.row(project)
    if row is None:
        raise HTTPException(status_code=404, detail=f"project {project} has no cluster")
    state = k3s.lbs.state(project)
    try:
        nxt, why = await k3s.lbs.next_free(project, row["network"])
    except (ClusterProblem, LXDError) as e:
        nxt, why = None, str(e)
    return {
        "at": state.at,
        "error": state.error,
        "services": sorted(state.services.values(), key=lambda s: (s["namespace"], s["name"])),
        "next": nxt,
        "why": why,
    }


@router.get("/apps/{stack}/{app}/pods/{pod}/logs")
async def logs(
    project: ProjectName,
    stack: Stack,
    app: App,
    pod: Pod,
    session: ProjectReadDep,
    k3s: K3sDep,
    container: Annotated[str, Query(pattern=r"^$|" + K8S_NAME, max_length=63)] = "",
    tail: Annotated[int, Query(ge=1, le=5000)] = 500,
) -> PlainTextResponse:
    everywhere = session.user.role == "admin"  # as kubeconfigs (owner, 2026-12-13)
    text = await _do(
        k3s.stacks.logs(project, stack, app, pod, container, tail, everywhere=everywhere)
    )
    return PlainTextResponse(text, headers={"cache-control": "no-store"})


@router.get("/apps/{stack}/{app}/pods/{pod}/logs/follow")
async def follow(
    project: ProjectName,
    stack: Stack,
    app: App,
    pod: Pod,
    session: ProjectReadDep,
    k3s: K3sDep,
    container: Annotated[str, Query(pattern=r"^$|" + K8S_NAME, max_length=63)] = "",
) -> StreamingResponse:
    """The log as it's written, for up to ten minutes; a few at a time per cluster."""
    everywhere = session.user.role == "admin"  # as kubeconfigs (owner, 2026-12-13)
    # the app's pod, in a stack the user may read; the cluster reachable
    await _do(k3s.stacks.check_follow(project, stack, app, pod, everywhere=everywhere))
    slot = k3s.stacks.follow_slot(project)
    await _do(slot.__aenter__())

    async def stream() -> AsyncIterator[bytes]:
        end = time.monotonic() + FOLLOW_SECONDS
        it = k3s.stacks.follow(project, stack, pod, container)
        try:
            while (left := end - time.monotonic()) > 0:
                try:
                    yield await asyncio.wait_for(it.__anext__(), left)
                except (StopAsyncIteration, TimeoutError):
                    return
                except (KubeError, ClusterProblem, Problem) as e:
                    yield f"\n[the log stopped: {e}]\n".encode()
                    return
        finally:
            await it.aclose()
            await slot.__aexit__(None, None, None)

    return StreamingResponse(
        stream(),
        media_type="text/plain; charset=utf-8",
        headers={"cache-control": "no-store", "x-accel-buffering": "no"},
    )


class ShellIn(BaseModel):
    # an RFC 1123 label: may start with a digit (review)
    container: str = Field(default="", pattern=r"^$|^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
    cols: int = Field(default=80, ge=10, le=1000)
    rows: int = Field(default=24, ge=5, le=500)
    # a debug container beside ``container`` instead of a shell in it, from this image
    # (blank: busybox)
    debug: bool = False
    debug_image: str = Field(default="", max_length=255)


@router.post("/apps/{stack}/{app}/pods/{pod}/shell")
async def start_shell(
    project: ProjectName,
    stack: Stack,
    app: App,
    pod: Pod,
    body: ShellIn,
    session: ProjectOperateDep,
    services: ServicesDep,
    k3s: K3sDep,
) -> dict[str, Any]:
    """A shell in one of the app's pods (D112), or in a debug container beside it: a
    stream the terminal attaches to at /api/streams/{id}, as an instance's."""
    got = await _do(
        k3s.stacks.shell(
            project,
            stack,
            app,
            pod,
            body.container,
            (body.debug_image.strip() or podshell.DEFAULT_DEBUG_IMAGE) if body.debug else "",
            session.user.username,
        )
    )
    stream = Stream(
        id=uuid.uuid4().hex,
        kind="pod-shell",
        owner=session.user.username,
        session=session_key(session.token),
        project=project,
        instance=f"{stack}/{pod}",
        operation="",
        base=None,
        secrets={},
        target={
            "stack": stack,
            "pod": pod,
            "container": got["container"],
            "mode": got["mode"],
            "cols": body.cols,
            "rows": body.rows,
        },
    )
    services.streams.add(stream)
    return {"id": stream.id, "kind": stream.kind, "container": got["container"]}


@router.post("/apps/{stack}/{app}/restart")
async def restart(
    project: ProjectName, stack: Stack, app: App, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    await _do(k3s.stacks.restart(project, stack, app, session.user.username))
    k3s.forget_update(project, stack, app)  # pulled again, maybe (K5d)
    return {"status": "restarting"}


@router.post("/apps/{stack}/{app}/run")
async def run_job(
    project: ProjectName, stack: Stack, app: App, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    """A job run now (K5d): a Job's run again, a CronJob's run started now."""
    run = await _do(k3s.stacks.run(project, stack, app, session.user.username))
    return {"status": "started", "run": run}


class Pause(BaseModel):
    paused: bool


@router.post("/apps/{stack}/{app}/pause")
async def pause_job(
    project: ProjectName,
    stack: Stack,
    app: App,
    body: Pause,
    session: ProjectManageDep,
    k3s: K3sDep,
) -> dict[str, str]:
    """A scheduled job's schedule paused or resumed (K5d)."""
    await _do(k3s.stacks.pause(project, stack, app, body.paused, session.user.username))
    return {"status": "paused" if body.paused else "resumed"}


@router.post("/apps/{stack}/{app}/scale")
async def scale(
    project: ProjectName,
    stack: Stack,
    app: App,
    body: Scale,
    session: ProjectManageDep,
    k3s: K3sDep,
) -> dict[str, str]:
    await _do(k3s.stacks.scale(project, stack, app, body.replicas, session.user.username))
    return {"status": "scaled"}


@router.delete("/apps/{stack}/{app}")
async def delete_app(
    project: ProjectName,
    stack: Stack,
    app: App,
    session: ProjectManageDep,
    k3s: K3sDep,
    keep_volume: bool = True,
) -> dict[str, str]:
    await _do(k3s.stacks.delete(project, stack, app, keep_volume, session.user.username))
    return {"status": "deleted"}


@router.get("/stacks/{stack}/secrets")
async def stack_secrets(
    project: ProjectName, stack: Stack, _: ProjectReadDep, k3s: K3sDep
) -> dict[str, list[str]]:
    """The stack secrets' names (their values are never read back)."""
    return {"keys": await _do(k3s.stacks.stack_secret_keys(project, stack))}


@router.put("/stacks/{stack}/secrets")
async def set_stack_secrets(
    project: ProjectName, stack: Stack, body: StackSecrets, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    await _do(k3s.stacks.set_stack_secrets(project, stack, body.values, session.user.username))
    return {"status": "set"}


@router.delete("/stacks/{stack}")
async def delete_stack(
    project: ProjectName,
    stack: Stack,
    session: ProjectManageDep,
    k3s: K3sDep,
    with_apps: bool = False,
    with_volumes: bool = False,
) -> dict[str, str]:
    """A stack; with apps, only ``with_apps``; with claims, only ``with_volumes`` (they and
    their LXD volumes go)."""
    user = session.user.username
    admin = session.user.is_admin  # a stack holding network shares: cluster admins (review)
    await _do(k3s.stacks.delete_stack(project, stack, with_apps, with_volumes, user, admin))
    return {"status": "deleted"}


class ComposeFile(BaseModel):
    text: str = Field(min_length=1, max_length=compose.MAX_BYTES)


# --- app templates (K5c) --------------------------------------------------------------

TemplateId = Annotated[str, Path(pattern=r"^[a-z][a-z0-9-]{0,30}[a-z0-9]$")]


class TemplateIn(BaseModel):
    stack: str = Field(pattern=K8S_NAME, max_length=63)
    answers: dict[str, str | int | bool | None] = Field(default_factory=dict, max_length=40)


# --- Helm (K5e): listed for anyone who sees the project; cluster admins change ---------

Release = Annotated[str, Path(pattern=r"^[a-z]([a-z0-9-]{0,48}[a-z0-9])?$", max_length=50)]


class ChartIn(BaseModel):
    name: str = Field(max_length=50)
    stack: str = Field(pattern=K8S_NAME, max_length=63)
    chart: str = Field(max_length=300)
    repo: str = Field(default="", max_length=500)
    version: str = Field(default="", max_length=64)
    values: str = Field(default="", max_length=helm.MAX_VALUES)

    def chart_(self) -> helm.Chart:
        return helm.Chart(
            name=self.name,
            stack=self.stack,
            chart=self.chart.strip(),
            repo=self.repo.strip(),
            version=self.version.strip(),
            values=self.values,
        )


@router.get("/helm")
async def helm_list(project: ProjectName, _: ProjectReadDep, k3s: K3sDep) -> dict[str, Any]:
    return await _do(k3s.stacks.helm_list(project))


@router.get("/helm-versions")
async def helm_versions(
    project: ProjectName,
    _: AdminDep,
    k3s: K3sDep,
    repo: Annotated[str, Query(max_length=500)],
    chart: Annotated[str, Query(max_length=100)],
) -> dict[str, Any]:
    """A chart's versions in a repository (its index.yaml), newest first."""
    return {"versions": await _do(k3s.helm_versions(repo, chart))}


@router.get("/helm/{release}")
async def helm_detail(
    project: ProjectName, release: Release, _: AdminDep, k3s: K3sDep
) -> dict[str, Any]:
    """A chart installed here: its form (values too) and its install Job's state and log."""
    return await _do(k3s.stacks.helm_detail(project, release, values=True))


@router.post("/helm")
async def helm_install(
    project: ProjectName, body: ChartIn, session: AdminDep, k3s: K3sDep
) -> dict[str, str]:
    await _do(k3s.stacks.helm_install(project, body.chart_(), session.user.username))
    return {"status": "installing"}


@router.put("/helm/{release}")
async def helm_upgrade(
    project: ProjectName, release: Release, body: ChartIn, session: AdminDep, k3s: K3sDep
) -> dict[str, str]:
    if body.name != release:
        raise HTTPException(status_code=400, detail="a release's name can't change")
    await _do(k3s.stacks.helm_upgrade(project, body.chart_(), session.user.username))
    return {"status": "upgrading"}


@router.delete("/helm/{release}")
async def helm_uninstall(
    project: ProjectName, release: Release, session: AdminDep, k3s: K3sDep
) -> dict[str, str]:
    await _do(k3s.stacks.helm_uninstall(project, release, session.user.username))
    return {"status": "uninstalling"}


@router.get("/templates")
async def list_templates(
    project: ProjectName, _: ProjectReadDep, services: ServicesDep
) -> list[dict[str, Any]]:
    """Every template, in the gallery's order (by category, then name), each saying
    whether its category is hidden on Settings (D116)."""
    hidden = set(hidden_categories(services))
    order = list(templates.CATEGORIES)
    return [
        {**t.card(), "hidden": t.category in hidden}
        for t in sorted(
            templates.catalogue().values(),
            key=lambda t: (order.index(t.category), t.name.lower()),
        )
    ]


async def _template_apps(
    k3s: K3s, project: str, template: str, body: TemplateIn, hold: bool = True
) -> tuple[templates.Template, list[Deploy], list[str]]:
    """Its apps as deploy requests, each checked as the deploy form's are; nothing is
    deployed unless every one passes. Also the cluster's shares it chose that the stack
    hasn't got yet: added to it first (K5c part 3)."""
    t = templates.catalogue().get(template)
    if t is None:
        raise HTTPException(status_code=404, detail=f"no template {template}")
    try:
        answers = templates.answers_of(t, dict(body.answers))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    chosen = await _next_free_answers(k3s, project, t, answers, hold)
    try:
        return await _template_checked(k3s, project, t, body, answers, picked=chosen)
    except BaseException:  # nothing deployed: the addresses it chose go back (review)
        for a in chosen:
            k3s.lbs.release(project, a)
        raise


async def _template_checked(
    k3s: K3s,
    project: str,
    t: templates.Template,
    body: TemplateIn,
    answers: dict[str, Any],
    picked: list[str],
) -> tuple[templates.Template, list[Deploy], list[str]]:
    try:
        bodies = [Deploy(**b) for b in templates.render(t, body.stack, answers)]
        for b in bodies:
            apps.check(b.spec(), b.secret_env)
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=_first(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    named = [b.address for b in bodies if b.address]
    if dup := sorted({a for a in named if named.count(a) > 1}):  # one Service each (review)
        raise HTTPException(
            status_code=400, detail=f"{dup[0]} is given to two of its apps: give each its own"
        )
    for b in bodies:
        await _address_ok(k3s, project, b, picked=picked)  # its own choice isn't another's
    # the claims it uses: there and free, before anything is deployed (review); a share
    # of the cluster's the stack hasn't got yet is added first (K5c part 3)
    claims = [m.claim for b in bodies for m in b.mounts]
    claims += [b.volume.claim for b in bodies if b.volume and b.volume.claim]
    claims += [b.volume.seed for b in bodies if b.volume and b.volume.seed]  # D116
    chosen = {str(answers[q.id]) for q in t.questions if q.kind == "share" and answers.get(q.id)}
    cluster = {s["name"] for s in k3s.cluster_shares(project)}
    have = await _do(k3s.stacks.claim_origins(project, body.stack)) if chosen & cluster else {}
    # the stack's own claim of that name isn't the cluster's share: said, never mounted
    # instead (review)
    if wrong := sorted(c for c in chosen & cluster if c in have and have[c] != c):
        raise HTTPException(
            status_code=409,
            detail=f"{body.stack} has its own claim {wrong[0]}, not the cluster's share "
            f"{wrong[0]}: choose another stack",
        )
    to_add = sorted((chosen & cluster) - set(have))
    await _do(k3s.stacks.claims_ok(project, body.stack, [c for c in claims if c not in to_add]))
    taken = {a["name"] for a in await _do(k3s.stacks.apps(project)) if a["stack"] == body.stack}
    if clash := sorted(taken & {b.name for b in bodies}):
        raise HTTPException(
            status_code=409, detail=f"{body.stack} has {', '.join(clash)} already: another stack?"
        )
    return t, bodies, to_add


async def _next_free_answers(
    k3s: K3s, project: str, t: templates.Template, answers: dict[str, Any], hold: bool
) -> list[str]:
    """An address asked for and left empty is the next free one, chosen now, so every
    {{slot}} that names it agrees (D116: Minecraft tells its players the address; Plex
    advertises it). None free, or no pool: left empty, and the deploy says why."""
    row = k3s.row(project)
    chosen: list[str] = []
    # its other addresses, typed or chosen just now, are never chosen again (review)
    typed = {str(answers[q.id]) for q in t.questions if q.kind == "address" and answers.get(q.id)}
    for q in t.questions:
        asked = not q.when or answers.get(q.when)
        if q.kind != "address" or not asked or answers.get(q.id) or row is None:
            continue
        try:  # uncached, and never one another deploy just chose (review)
            nxt = await k3s.lbs.choose(project, row["network"], hold, {*typed, *chosen})
        except (ClusterProblem, LXDError):
            nxt = None
        if nxt:
            answers[q.id] = nxt
            chosen.append(nxt)
    return chosen if hold else []


def _first(e: ValidationError) -> str:
    err = e.errors()[0]
    return f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}"


@router.post("/templates/{template}/preview")
async def preview_template(
    project: ProjectName, template: TemplateId, body: TemplateIn, _: ProjectManageDep, k3s: K3sDep
) -> dict[str, Any]:
    """What it would deploy, every check passed (nothing changed); secret values left out."""
    t, bodies, to_add = await _template_apps(
        k3s, project, template, body, hold=False
    )  # a preview only looks
    return {
        "shares": to_add,
        "apps": [
            {
                "name": b.name,
                "image": b.image,
                "address": b.address,  # the next free one, when left empty (D116)
                "ports": [p.model_dump() for p in b.ports],
                "volume": b.volume.model_dump() if b.volume else None,
                "mounts": [m.model_dump() for m in b.mounts],
                "secret_values": sorted(b.secret_env),  # names only
            }
            for b in bodies
        ],
        "secrets": t.secrets,
    }


@router.post("/templates/{template}/deploy")
async def deploy_template(
    project: ProjectName,
    template: TemplateId,
    body: TemplateIn,
    session: ProjectManageDep,
    k3s: K3sDep,
) -> dict[str, Any]:
    """Its stack secrets (generated, where the stack hasn't them), then its apps in order;
    the first refusal stops it, saying which were deployed."""
    t, bodies, to_add = await _template_apps(k3s, project, template, body)
    user = session.user.username
    added: list[str] = []
    for name in to_add:  # the cluster's shares it uses, as the stack's claims
        try:
            await _do(k3s.use_cluster_share(project, body.stack, name, user))
        except HTTPException as e:  # those added before it said too (review)
            if added:
                e.detail = f"{', '.join(added)} added to {body.stack}; {name}: {e.detail}"
            raise
        added.append(name)
    if t.secrets:
        try:
            have = await k3s.stacks.stack_secret_keys(project, body.stack)
        except Problem as e:
            if e.status != 404:
                raise HTTPException(status_code=e.status, detail=str(e)) from e
            have = []
        if new := templates.generated(t.secrets, have):
            await _do(k3s.stacks.set_stack_secrets(project, body.stack, new, user))
    done: list[str] = []
    for b in bodies:
        try:
            await k3s.stacks.deploy(
                project, b.spec(), b.secret_env, user, b.auth(), tls_pem=b.pem()
            )
        except (Problem, ClusterProblem, KubeError, LXDError, ValueError) as e:
            failed = {"app": b.name, "error": str(e)}
            break
        done.append(b.name)
    else:
        failed = None
    k3s.store.audit(  # deployed in part too (review)
        user,
        "k3s.template",
        project,
        detail={
            "template": f"{t.id}@{t.version}",
            "stack": body.stack,
            # the licences the user accepted, by ticking them (D116)
            "agreed": [q.id for q in t.questions if q.kind == "agree"],
            "apps": done,
            "failed": failed["app"] if failed else "",
        },
    )
    return {"deployed": done, "failed": failed, "shares": added}


@router.post("/compose")
async def read_compose(
    project: ProjectName, body: ComposeFile, _: ProjectManageDep
) -> dict[str, Any]:
    """A Compose file's services as deploy forms to check (K3c); nothing is deployed."""
    try:
        # in a thread: a large file mustn't hold up everyone else's requests (review)
        return {"services": await asyncio.to_thread(compose.read, body.text)}
    except compose.ComposeError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
