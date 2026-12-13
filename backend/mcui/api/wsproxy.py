"""Browser websocket <-> LXD websocket relay, with cookie auth and an Origin check."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import deque
from collections.abc import Callable, Coroutine
from typing import Any
from urllib.parse import urlsplit

from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect, WebSocketState
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

from mcui.api.deps import COOKIE
from mcui.auth.policy import Scope
from mcui.auth.store import Session
from mcui.lxd.operations import redact
from mcui.services import Services

# Close codes in the private 4000-4999 range
POLICY = 4403
UNAUTHORIZED = 4401
UPSTREAM = 4502


def same_origin(ws: WebSocket, public_url: str | None = None) -> bool:
    """The browser's Origin must name this host (blocks cross-site websocket hijacking).

    Behind a proxy that rewrites ``Host`` or drops a non-default port, the configured
    ``public_url`` is accepted too (D65).
    """
    origin = ws.headers.get("origin")
    if not origin:
        return False
    if public_url is not None and origin.lower().rstrip("/") == public_url:
        return True
    host = ws.headers.get("host")
    return host is not None and urlsplit(origin).netloc == host


async def authenticate(
    ws: WebSocket, *, admin: bool = False, subprotocols: tuple[str, ...] = ()
) -> Session | None:
    """Accept the socket and return the session, or close it with a reason and return ``None``.

    Accepting first lets the browser see the close code (4401/4403) instead of a
    bare failed handshake.
    """
    services: Services = ws.app.state.services
    offered = ws.scope.get("subprotocols") or []
    chosen = next((p for p in subprotocols if p in offered), None)
    await ws.accept(subprotocol=chosen)
    if not same_origin(ws, services.settings.server.public_url):
        await ws.close(code=POLICY, reason="cross-origin websocket refused")
        return None
    token = ws.cookies.get(COOKIE)
    session = services.store.get_session(token) if token else None
    if session is None:
        await ws.close(code=UNAUTHORIZED, reason="not logged in")
        return None
    if admin and not session.user.is_admin:
        await ws.close(code=POLICY, reason="admin role required")
        return None
    return session


class ProjectEvents:
    """For a project user: keep only events from their projects (D81). Anything that
    isn't a JSON event naming one of them is dropped."""

    def __init__(self, scope: Scope, then: Callable[[str | bytes], bool]) -> None:
        self.scope, self.then = scope, then

    def __call__(self, msg: str | bytes) -> bool:
        try:
            project = json.loads(msg).get("project")
        except (ValueError, AttributeError):
            return False
        return isinstance(project, str) and self.scope.sees(project) and self.then(msg)


def redact_event(msg: str | bytes) -> str | bytes:
    """An operation event without the operation's websocket secrets (D88, D90): every
    role gets these events, and an exec's or a migration's secrets let anyone take its
    terminal or data stream over."""
    raw = msg if isinstance(msg, bytes) else msg.encode()
    # exec/console fds, migration secrets (websocket class), trust and cluster-join tokens
    # ("secret"; lxc config trust add, microcloud add) (D88, D90)
    if not any(k in raw for k in (b'"fds"', b'"websocket"', b'"secret"', b'"secrets"')):
        return msg
    try:
        event = json.loads(msg)
    except ValueError:
        return msg
    if not isinstance(event, dict) or not isinstance(event.get("metadata"), dict):
        return msg
    return json.dumps({**event, "metadata": redact(event["metadata"])})


class SessionEnded(RuntimeError):
    """The events socket's session was logged out, expired or its user deleted. A
    RuntimeError, so the relay closes the socket quietly; the browser's reconnect then
    meets the login check."""


class LiveEvents:
    """The events filter, re-reading the session every ``every`` seconds (D88): a grant
    removed, a role changed or a logout applies to an open event stream within that
    time, instead of lasting as long as the socket. Then it's ``ProjectEvents`` for a
    project user, everything for a global role, both deduplicated."""

    def __init__(
        self,
        lookup: Callable[[], Session | None],
        user_scope: Scope,
        dedupe: Callable[[str | bytes], bool],
        every: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.lookup, self.scope, self.dedupe = lookup, user_scope, dedupe
        self.every, self.clock = every, clock
        self.checked = clock()

    def __call__(self, msg: str | bytes) -> bool:
        if self.clock() - self.checked >= self.every:
            session = self.lookup()
            if session is None:
                raise SessionEnded("session ended")
            self.scope, self.checked = Scope.of(session.user), self.clock()
        if self.scope.everything:
            return self.dedupe(msg)
        return ProjectEvents(self.scope, self.dedupe)(msg)


class Dedupe:
    """Drops frames identical to one of the last ``size`` frames.

    A clustered LXD sends every event twice on ``/1.0/events`` (same timestamp,
    member and payload), so the events relay filters exact repeats.
    """

    def __init__(self, size: int = 256) -> None:
        self._order: deque[str | bytes] = deque(maxlen=size)
        self._seen: set[str | bytes] = set()

    def __call__(self, msg: str | bytes) -> bool:
        if msg in self._seen:
            return False
        if len(self._order) == self._order.maxlen:
            self._seen.discard(self._order[0])
        self._order.append(msg)
        self._seen.add(msg)
        return True


async def relay_stream(
    client: WebSocket, data: ClientConnection, control: ClientConnection | None
) -> None:
    """Console/terminal relay: browser binary frames go to LXD's data channel, browser
    text frames (JSON such as window-resize) to the control channel."""

    async def down() -> None:
        async for msg in data:
            if msg == "":
                # LXD's end of the stream: an empty text frame, then it waits for us to
                # close (seen live on LXD 6.10: after `exit`, the terminal never ended)
                return
            if isinstance(msg, bytes):
                await client.send_bytes(msg)
            else:
                await client.send_text(msg)

    async def up() -> None:
        while True:
            msg = await client.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes") is not None:
                await data.send(msg["bytes"])
            elif msg.get("text") is not None and control is not None:
                await control.send(msg["text"])

    await _pump(client, data, down, up)


async def _pump(
    client: WebSocket,
    upstream: ClientConnection,
    down: Callable[[], Coroutine[Any, Any, None]],
    up: Callable[[], Coroutine[Any, Any, None]],
) -> None:
    tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(
                asyncio.CancelledError, ConnectionClosed, WebSocketDisconnect, RuntimeError, OSError
            ):
                await t
    finally:
        await upstream.close()
        if client.client_state == WebSocketState.CONNECTED:
            # the browser may vanish between the check and the close
            with contextlib.suppress(RuntimeError, OSError):
                await client.close()


async def relay(
    client: WebSocket,
    upstream: ClientConnection,
    *,
    read_client: bool = True,
    keep: Callable[[str | bytes], bool] | None = None,
    rewrite: Callable[[str | bytes], str | bytes] | None = None,
) -> None:
    """Pump frames both ways until either side closes. Text stays text, binary stays binary.

    ``keep`` filters frames going to the browser, then ``rewrite`` changes them.
    """

    async def down() -> None:
        async for msg in upstream:
            if keep is not None and not keep(msg):
                continue
            if rewrite is not None:
                msg = rewrite(msg)
            if isinstance(msg, bytes):
                await client.send_bytes(msg)
            else:
                await client.send_text(msg)

    async def up() -> None:
        while True:
            msg = await client.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if not read_client:
                continue
            if msg.get("bytes") is not None:
                await upstream.send(msg["bytes"])
            elif msg.get("text") is not None:
                await upstream.send(msg["text"])

    await _pump(client, upstream, down, up)
