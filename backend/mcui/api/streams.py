"""Terminal, text console and VGA console (IN-7, IN-8, IN-9).

The backend starts the LXD exec/console operation, keeps its websocket secrets
server-side, and lets the user who started it attach through ``/api/streams/{id}``:
binary frames are the session's data, text frames are LXD control messages
(window-resize). The backend itself holds LXD's control channel while any browser
connection is attached, because LXD waits for every channel before it proceeds
(seen live: a missing control channel left exec pending and broke a later stop).
SPICE (VGA) opens several data connections (main, display, inputs, …) to the same
stream; each is proxied and they share one control channel. The browser never
talks to LXD or sees a secret (D4, D25, D48).
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Callable, Coroutine
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response, WebSocket
from pydantic import BaseModel, Field
from websockets.asyncio.client import ClientConnection

from mcui.api.audited import audited
from mcui.api.deps import (
    COOKIE,
    LXDDep,
    ProjectOperateDep,
    ServicesDep,
    StoreDep,
    project_restricted,
)
from mcui.api.instances import InstName, ProjectName
from mcui.api.wsproxy import POLICY, UPSTREAM, authenticate, relay_stream
from mcui.auth.policy import allowed
from mcui.kubernetes import podshell
from mcui.kubernetes.kube import KubeError
from mcui.kubernetes.service import Problem as ClusterProblem
from mcui.kubernetes.stacks import Problem as KubeProblem
from mcui.lxd import operations
from mcui.lxd.client import LXDClient, LXDError
from mcui.lxd.server import members
from mcui.services import Services
from mcui.streams import Stream, StreamRegistry, session_key

router = APIRouter(prefix="/api")

DEFAULT_SHELL = [
    "sh",
    "-c",
    "if command -v bash >/dev/null; then exec bash -l; else exec sh -l; fi",
]


def get_registry(services: ServicesDep) -> StreamRegistry:
    return services.streams


RegistryDep = Annotated[StreamRegistry, Depends(get_registry)]


async def member_url(lxd: LXDClient, location: str | None) -> str | None:
    """The API URL of the member running an operation (its websockets live there)."""
    if not location or location == "none":
        return None
    for m in await members(lxd):
        if m.name == location:
            return m.url
    return None


async def _start(
    action: str,
    kind: str,
    path: str,
    payload: dict[str, Any],
    project: str,
    name: str,
    session: Any,
    store: Any,
    lxd: LXDClient,
    registry: StreamRegistry,
    detail: dict[str, Any],
) -> dict[str, Any]:
    st = await audited(
        session,
        store,
        action,
        f"{project}/{name}",
        operations.start(lxd, "POST", path, json=payload, params={"project": project}),
        detail=detail,
    )
    op = st.operation or {}
    fds = (op.get("metadata") or {}).get("fds") or {}
    if "0" not in fds:
        raise LXDError("LXD did not return a websocket for this session", 502)
    stream = Stream(
        id=uuid.uuid4().hex,
        kind=kind,
        owner=session.user.username,
        session=session_key(session.token),
        project=project,
        instance=name,
        operation=str(op.get("id")),
        base=await member_url(lxd, op.get("location")),
        secrets={"data": fds["0"], **({"control": fds["control"]} if "control" in fds else {})},
    )
    registry.add(stream)
    return {"id": stream.id, "kind": kind, "operation": stream.operation}


class ExecRequest(BaseModel):
    command: list[str] = Field(default_factory=lambda: list(DEFAULT_SHELL))
    cols: int = Field(default=80, ge=10, le=1000)
    rows: int = Field(default=24, ge=5, le=500)


@router.post("/instances/{project}/{name}/exec")
async def start_exec(
    project: ProjectName,
    name: InstName,
    body: ExecRequest,
    session: ProjectOperateDep,
    store: StoreDep,
    lxd: LXDDep,
    registry: RegistryDep,
) -> dict[str, Any]:
    payload = {
        "command": body.command,
        "environment": {"TERM": "xterm-256color", "HOME": "/root"},
        "interactive": True,
        "wait-for-websocket": True,
        "width": body.cols,
        "height": body.rows,
    }
    return await _start(
        "instance.exec",
        "exec",
        f"/1.0/instances/{name}/exec",
        payload,
        project,
        name,
        session,
        store,
        lxd,
        registry,
        {"command": body.command},
    )


class ConsoleRequest(BaseModel):
    type: Literal["console", "vga"] = "console"
    cols: int = Field(default=80, ge=10, le=1000)
    rows: int = Field(default=24, ge=5, le=500)


@router.post("/instances/{project}/{name}/console")
async def start_console(
    project: ProjectName,
    name: InstName,
    body: ConsoleRequest,
    session: ProjectOperateDep,
    store: StoreDep,
    lxd: LXDDep,
    registry: RegistryDep,
) -> dict[str, Any]:
    payload = {"type": body.type, "width": body.cols, "height": body.rows}
    kind = "vga" if body.type == "vga" else "console"
    return await _start(
        "instance.console",
        kind,
        f"/1.0/instances/{name}/console",
        payload,
        project,
        name,
        session,
        store,
        lxd,
        registry,
        {"type": body.type},
    )


@router.get("/instances/{project}/{name}/console-log")
async def console_log(
    project: ProjectName, name: InstName, _: ProjectOperateDep, lxd: LXDDep
) -> Response:
    r = await lxd.raw("GET", f"/1.0/instances/{name}/console", params={"project": project})
    if r.status_code != 200:
        msg = (
            r.json().get("error")
            if r.headers.get("content-type", "").startswith("application/json")
            else None
        )
        # LXD's "not found" is a 404, as the app's handler makes it (D106)
        status = 404 if r.status_code == 404 else 502
        return Response(
            f"LXD: {msg or f'HTTP {r.status_code}'}", status_code=status, media_type="text/plain"
        )
    return Response(r.content, media_type="text/plain; charset=utf-8")


@router.delete("/instances/{project}/{name}/console-log")
async def clear_console_log(
    project: ProjectName, name: InstName, session: ProjectOperateDep, store: StoreDep, lxd: LXDDep
) -> dict[str, Any]:
    st = await audited(
        session,
        store,
        "instance.console-log.clear",
        f"{project}/{name}",
        operations.start(
            lxd, "DELETE", f"/1.0/instances/{name}/console", params={"project": project}
        ),
    )
    return st.as_dict()


RECHECK_SECONDS = 30.0


@router.websocket("/streams/{stream_id}")
async def attach(ws: WebSocket, stream_id: str) -> None:
    # starting the stream needed the operate right in its project; only its owner attaches
    session = await authenticate(ws, subprotocols=("binary",))
    if session is None:
        return
    services: Services = ws.app.state.services
    stream = services.streams.get(stream_id)
    user = session.user
    if (
        stream is None
        or stream.owner != user.username
        or stream.session != session_key(session.token)
        or services.lxd is None
    ):
        await ws.close(code=POLICY, reason="no such session")
        return
    lxd = services.lxd
    # the right, again: a grant removed (or a project no longer restricted) since the
    # stream started ends it (D88)
    if not allowed(user, stream.project, "operate") or (
        user.role == "project" and not await project_restricted(ws, lxd, stream.project)
    ):
        await ws.close(code=POLICY, reason=f"no longer allowed in {stream.project}")
        return
    token = ws.cookies.get(COOKIE) or ""
    pod_shell = stream.kind == "pod-shell"

    async def still_allowed() -> bool:
        current = services.store.get_session(token)
        if current is None:  # logged out, expired, user deleted
            return False
        if pod_shell and not services.kubernetes.enabled():  # Kubernetes switched off
            return False
        u = current.user
        return allowed(u, stream.project, "operate") and (
            u.role != "project" or await project_restricted(ws, lxd, stream.project)
        )

    async def watch() -> None:
        # an open terminal follows a logout or a removed grant within RECHECK_SECONDS (D90)
        while True:
            await asyncio.sleep(RECHECK_SECONDS)
            if not await still_allowed():
                with contextlib.suppress(RuntimeError, OSError):
                    await ws.close(code=POLICY, reason="no longer allowed")
                return

    if pod_shell:
        if not services.kubernetes.enabled():  # switched off since it started (review)
            await ws.close(code=POLICY, reason="Kubernetes is switched off")
            return
        # its owner's, checked: used up now, so one attach is one audited shell (review)
        if services.streams.take(stream_id) is None:  # another attach got there first
            await ws.close(code=POLICY, reason="no such session")
            return
        await _pod_shell(ws, stream, services, watch)
        return
    path = f"/1.0/operations/{stream.operation}/websocket"

    async def connect(secret: str) -> ClientConnection:
        return await lxd.websocket(path, {"secret": secret}, base=stream.base)

    try:
        control = await stream.acquire_control(connect)
    except LXDError as e:
        await stream.release_control()
        await ws.close(code=UPSTREAM, reason=str(e)[:120])
        return
    try:
        data = await connect(stream.secrets["data"])
    except LXDError as e:
        await stream.release_control()
        await ws.close(code=UPSTREAM, reason=str(e)[:120])
        return
    watcher = asyncio.create_task(watch())
    try:
        await relay_stream(ws, data, control)
    finally:
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher
        await stream.release_control()


async def _pod_shell(
    ws: WebSocket,
    stream: Stream,
    services: Services,
    watch: Callable[[], Coroutine[Any, Any, None]],
) -> None:
    """A shell in a Kubernetes pod (D112): the cluster's exec (or a debug container's
    attach) websocket, relayed in the instance terminal's protocol."""
    t = stream.target or {}
    k3s = services.kubernetes
    try:
        upstream = await k3s.stacks.shell_connect(
            stream.project, t["stack"], t["pod"], t["container"], t["mode"]
        )
    except (KubeProblem, ClusterProblem, KubeError) as e:
        await ws.close(code=UPSTREAM, reason=str(e)[:120])
        return
    watcher = asyncio.create_task(watch())
    try:
        with contextlib.suppress(Exception):  # the size can wait for the first resize
            await upstream.send(podshell.resize(t["cols"], t["rows"]))
        if t["mode"] == "attach":
            await ws.send_bytes(podshell.ATTACHED)
        leave = podshell.LEAVE if t["mode"] == "attach" else b""
        await podshell.relay(ws, upstream, leave=leave)
    finally:
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher
        with contextlib.suppress(Exception):
            await upstream.close()


# a stream is attached only by the session that started it, which needed the
# operate right then (D81)
attach.POLICY = "stream-owner"  # type: ignore[attr-defined]
