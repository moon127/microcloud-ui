"""A shell in an app's pod (D112): the Kubernetes API's exec websocket, relayed to the
instance terminal's browser protocol.

The browser speaks what the instance terminal speaks (mcui.api.streams): binary frames
are keystrokes and output, a text frame ``{"command": "window-resize", "args":
{"width", "height"}}`` resizes. The cluster speaks ``v5.channel.k8s.io``: each binary
frame starts with its channel, 0 stdin, 1 stdout, 2 stderr, 3 the exit status (a
Kubernetes Status, as JSON), 4 a resize (``{"Width", "Height"}``); v5 adds 255 to close
a channel. Checked live on k3s v1.37 (D112 spike).

A **debug container** (``kubectl debug``'s ephemeral container) runs an image the user
picks beside the app's container, seeing its processes (``targetContainerName``): for
images with no shell. Its own command is the shell, and the session *attaches* to it,
as ``kubectl debug -it`` does. ``exit`` stops it; so does the browser leaving (a closed
tab, a logout), by Ctrl-C and Ctrl-D sent to the shell (``LEAVE``). Kubernetes keeps it in the
pod's spec (stopped) until the pod is replaced; it gets no ``securityContext`` from
here, so the pod's own rules apply.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import secrets
from typing import Any
from urllib.parse import quote

from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

PROTOCOL = "v5.channel.k8s.io"
STDIN, STDOUT, STDERR, STATUS, RESIZE, CLOSE = 0, 1, 2, 3, 4, 255
# bash where there is one, else sh; an image with neither says so (exec fails)
SHELL = ["sh", "-c", "command -v bash >/dev/null 2>&1 && exec bash || exec sh"]
DEFAULT_DEBUG_IMAGE = "docker.io/library/busybox:1.37"
# an image reference: [registry[:port]/]path[:tag][@digest]; no spaces or shell syntax
IMAGE = re.compile(
    r"^[a-z0-9]+([._-][a-z0-9]+)*(:[0-9]+)?(/[a-z0-9]+([._-][a-z0-9]+)*)*"
    r"(:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(@sha256:[0-9a-f]{64})?$"
)
# seconds for a debug container's image to pull and start: under the 90 s a reverse
# proxy often allows a request (DEPLOY.md), so the answer gets back (review)
DEBUG_WAIT = 60
MAX_DEBUG = 3  # debug containers running in one pod at once
DEBUG_POLL = 1.0  # seconds between looks at it meanwhile
# a debug container's shell started before the browser attached: its prompt is gone
ATTACHED = b"\x1b[2m[a debug container: if you don't see a prompt, press Enter]\x1b[0m\r\n"


def exec_url(server: str, namespace: str, pod: str, container: str, command: list[str]) -> str:
    """The exec websocket's URL on the cluster's API (names checked by the caller)."""
    q = [
        f"container={quote(container, safe='')}",
        "stdin=true",
        "stdout=true",
        "stderr=true",
        "tty=true",
        *(f"command={quote(c, safe='')}" for c in command),
    ]
    base = server.replace("https://", "wss://", 1)
    return f"{base}/api/v1/namespaces/{namespace}/pods/{pod}/exec?{'&'.join(q)}"


def attach_url(server: str, namespace: str, pod: str, container: str) -> str:
    """The attach websocket's URL: a debug container's own shell, as ``kubectl debug``."""
    q = f"container={quote(container, safe='')}&stdin=true&stdout=true&tty=true"
    base = server.replace("https://", "wss://", 1)
    return f"{base}/api/v1/namespaces/{namespace}/pods/{pod}/attach?{q}"


def stdin(data: bytes) -> bytes:
    return bytes([STDIN]) + data


def resize(width: int, height: int) -> bytes:
    return bytes([RESIZE]) + json.dumps({"Width": width, "Height": height}).encode()


def browser_resize(text: str) -> bytes | None:
    """The browser's resize message, for the cluster; None if it isn't one."""
    try:
        msg = json.loads(text)
        if msg.get("command") != "window-resize":
            return None
        args = msg.get("args") or {}
        w, h = int(args.get("width", 0)), int(args.get("height", 0))
    except (ValueError, TypeError, AttributeError):
        return None
    if not (1 <= w <= 1000 and 1 <= h <= 500):
        return None
    return resize(w, h)


def ended(status: bytes) -> str:
    """The exit status, as a line for the terminal."""
    try:
        st = json.loads(status)
    except ValueError:
        return "[session ended]"
    if st.get("status") == "Success":
        return "[session ended]"
    causes = ((st.get("details") or {}).get("causes")) or []
    code = next((c.get("message") for c in causes if c.get("reason") == "ExitCode"), None)
    if code is not None:
        return f"[session ended: exit code {code}]"
    message = str(st.get("message") or "failed")
    if "executable file not found" in message or "no such file or directory" in message:
        return (
            "[no shell in this container: open a debug container instead, which brings its "
            "own tools]"
        )
    return f"[session ended: {message[:300]}]"


def debug_container(image: str, target: str) -> dict[str, Any]:
    """An ephemeral container for ``target``: its own image, sharing target's processes."""
    return {
        "name": f"debug-{secrets.token_hex(3)}",
        "image": image,
        "targetContainerName": target,
        "stdin": True,
        # one attach only, as `kubectl debug -it`; what ends its shell when the browser
        # goes is LEAVE (stdin closing alone doesn't, under a TTY: seen live)
        "stdinOnce": True,
        "tty": True,
        "command": list(SHELL),
    }


# a debug shell's goodbye when the browser leaves without "exit": Ctrl-C clears the
# line, Ctrl-D on the empty line ends sh. Closing the attach alone leaves it running
# (seen live, stdinOnce or not: with a TTY, no EOF reaches the shell)
LEAVE = b"\x03\x04"


async def relay(client: WebSocket, upstream: ClientConnection, *, leave: bytes = b"") -> None:
    """Browser <-> the cluster's exec websocket until either ends; the exit status is
    written to the terminal before it closes. ``leave``: sent to the shell's stdin when
    the browser goes first (a debug container's, so it stops)."""

    async def down() -> None:
        async for msg in upstream:
            if not isinstance(msg, bytes) or not msg:
                continue
            ch, data = msg[0], msg[1:]
            if ch in (STDOUT, STDERR):
                await client.send_bytes(data)
            elif ch == STATUS:
                await client.send_bytes(f"\r\n\x1b[2m{ended(data)}\x1b[0m\r\n".encode())
                return
        # closed with no status (the pod went, the connection dropped): still say so
        await client.send_bytes(f"\r\n\x1b[2m{ended(b'')}\x1b[0m\r\n".encode())

    async def up() -> None:
        while True:
            msg = await client.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes") is not None:
                await upstream.send(stdin(msg["bytes"]))
            elif msg.get("text") is not None:
                frame = browser_resize(msg["text"])
                if frame is not None:
                    await upstream.send(frame)

    tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        if leave and tasks[1] in done:  # the browser went; the shell is still there
            with contextlib.suppress(Exception):
                await upstream.send(stdin(leave))
        for t in tasks:
            with contextlib.suppress(
                asyncio.CancelledError, ConnectionClosed, WebSocketDisconnect, RuntimeError, OSError
            ):
                await t
    finally:
        with contextlib.suppress(Exception):
            await upstream.close()
        with contextlib.suppress(RuntimeError, OSError):
            await client.close()
