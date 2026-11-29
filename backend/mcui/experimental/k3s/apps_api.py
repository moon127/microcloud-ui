"""Routes for stacks and apps (D102, K3a), under /api/experimental/k3s/projects/{project}.

Reading (stacks, apps, pods, logs, events) needs read in the project; deploying and
changing need manage (for now cluster admins: clusters are in unrestricted projects).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from mcui.api.deps import AdminDep, ProjectManageDep, ProjectReadDep, ServicesDep
from mcui.api.instances import ProjectName
from mcui.experimental.k3s import apps, compose
from mcui.experimental.k3s.kube import KubeError
from mcui.experimental.k3s.service import K3s
from mcui.experimental.k3s.service import Problem as ClusterProblem
from mcui.experimental.k3s.stacks import Problem

router = APIRouter(prefix="/projects/{project}")  # under the feature's /api/experimental/k3s

K8S_NAME = r"^[a-z]([a-z0-9-]{0,61}[a-z0-9])?$"
POD_NAME = r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$"
Stack = Annotated[str, Path(pattern=K8S_NAME, max_length=63)]
App = Annotated[str, Path(pattern=K8S_NAME, max_length=63)]
Pod = Annotated[str, Path(pattern=POD_NAME, max_length=253)]
FOLLOW_SECONDS = 600  # a followed log ends after ten minutes; the page offers it again


def get_k3s(services: ServicesDep) -> K3s:
    k: K3s = services.experimental["k3s"]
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


class EnvIn(BaseModel):
    name: str = Field(max_length=128)
    value: str = Field(default="", max_length=32768)
    from_secret: str = Field(default="", max_length=253)


class VolumeIn(BaseModel):
    size_gib: int = Field(ge=1, le=4096)
    mount_path: str = Field(max_length=1024)
    storage_class: Literal["ceph", "cephfs"] = "ceph"
    claim: str = Field(default="", max_length=253)  # an existing claim in the stack


class FileIn(BaseModel):
    path: str = Field(max_length=1024)
    content: str = Field(max_length=apps.MAX_FILES_BYTES)


class CheckIn(BaseModel):
    kind: Literal["http", "tcp"]
    port: int = Field(ge=1, le=65535)
    path: str = Field(default="/", max_length=1024)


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
    pull: Literal["", "always", "if-not-present"] = ""
    registry: str = Field(default="", max_length=260)
    registry_username: str = Field(default="", max_length=256)  # write-only, with the
    registry_password: str = Field(default="", max_length=4096)  # registry's password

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
            ports=[apps.Port(p.port, p.protocol, p.name) for p in self.ports],
            volume=apps.Volume(
                self.volume.size_gib,
                self.volume.mount_path,
                self.volume.storage_class,
                self.volume.claim.strip(),
            )
            if self.volume
            else None,
            cpu=self.cpu.strip(),
            memory=self.memory.strip(),
            command=self.command,
            args=self.args,
            check=apps.Check(self.check.kind, self.check.port, self.check.path)
            if self.check
            else None,
            files=[apps.File(f.path, f.content) for f in self.files],
            pull=self.pull,
            registry=self.registry.strip().lower(),
        )


class Scale(BaseModel):
    replicas: int = Field(ge=0, le=20)


class StackSecrets(BaseModel):
    values: dict[str, str] = Field(min_length=1, max_length=50)


@router.get("/stacks")
async def stacks(project: ProjectName, _: ProjectReadDep, k3s: K3sDep) -> list[dict[str, Any]]:
    return await _do(k3s.stacks.stacks(project))


@router.get("/apps")
async def list_apps(project: ProjectName, _: ProjectReadDep, k3s: K3sDep) -> list[dict[str, Any]]:
    return await _do(k3s.stacks.apps(project))


@router.post("/apps")
async def deploy(
    project: ProjectName, body: Deploy, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    await _do(
        k3s.stacks.deploy(project, body.spec(), body.secret_env, session.user.username, body.auth())
    )
    return {"status": "deployed"}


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
    notes = await _do(
        k3s.stacks.update(project, body.spec(), body.secret_env, session.user.username, body.auth())
    )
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
    project: ProjectName, stack: Stack, app: App, _: ProjectReadDep, k3s: K3sDep
) -> dict[str, Any]:
    return await _do(k3s.stacks.app(project, stack, app))


@router.get("/apps/{stack}/{app}/pods/{pod}/logs")
async def logs(
    project: ProjectName,
    stack: Stack,
    app: App,
    pod: Pod,
    _: ProjectReadDep,
    k3s: K3sDep,
    container: Annotated[str, Query(pattern=r"^$|" + K8S_NAME, max_length=63)] = "",
    tail: Annotated[int, Query(ge=1, le=5000)] = 500,
) -> PlainTextResponse:
    text = await _do(k3s.stacks.logs(project, stack, app, pod, container, tail))
    return PlainTextResponse(text, headers={"cache-control": "no-store"})


@router.get("/apps/{stack}/{app}/pods/{pod}/logs/follow")
async def follow(
    project: ProjectName,
    stack: Stack,
    app: App,
    pod: Pod,
    _: ProjectReadDep,
    k3s: K3sDep,
    container: Annotated[str, Query(pattern=r"^$|" + K8S_NAME, max_length=63)] = "",
) -> StreamingResponse:
    """The log as it's written, for up to ten minutes; a few at a time per cluster."""
    await _do(k3s.stacks.check_follow(project, stack, app, pod))  # the app's pod; reachable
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


@router.post("/apps/{stack}/{app}/restart")
async def restart(
    project: ProjectName, stack: Stack, app: App, session: ProjectManageDep, k3s: K3sDep
) -> dict[str, str]:
    await _do(k3s.stacks.restart(project, stack, app, session.user.username))
    return {"status": "restarting"}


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
    await _do(k3s.stacks.delete_stack(project, stack, with_apps, with_volumes, user))
    return {"status": "deleted"}


class ComposeFile(BaseModel):
    text: str = Field(min_length=1, max_length=compose.MAX_BYTES)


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
