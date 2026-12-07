"""A small client for a cluster's Kubernetes API (D102, K3): HTTPS with the cluster's admin
certificate, pinned to its own CA; no Kubernetes SDK.

The kubeconfig is the one the app made (k3s's, pointed at the API address), so its four
fields are read directly. Names that reach URLs are checked first (``name``).
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import ssl
import tempfile
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

import httpx

FIELD_MANAGER = "microcloud-ui"
ADOPT_TRIES = 5
MAX_BODY = 8 * 1024 * 1024  # a list or object read whole
MAX_LOG = 1024 * 1024  # of a log read at once
# DNS-1123 labels: namespaces, apps (Services are named after them)
LABEL = re.compile(r"^[a-z]([a-z0-9-]{0,61}[a-z0-9])?$")
# DNS-1123 subdomains: pods, Secrets, claims
SUBDOMAIN = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")


class KubeError(Exception):
    """What the API said (its Status message), with the HTTP status."""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


def name(value: str, kind: str = "name", *, label: bool = True) -> str:
    """``value`` if it's a valid Kubernetes name (it goes into URLs), else ValueError."""
    if not (LABEL if label else SUBDOMAIN).match(value or ""):
        raise ValueError(f"{value!r} isn't a valid {kind}: lower-case letters, digits and -")
    return value


@dataclass(frozen=True)
class Credentials:
    server: str
    ca: str  # PEM
    cert: str  # PEM
    key: str  # PEM


def credentials(kubeconfig: str) -> Credentials:
    """The server and the three PEMs of a kubeconfig the app wrote."""

    def field(key: str) -> str:
        m = re.search(rf"^\s*{key}:\s*(\S+)\s*$", kubeconfig, re.M)
        if not m:
            raise KubeError(f"the kubeconfig has no {key}")
        return m.group(1)

    def pem(key: str) -> str:
        return base64.b64decode(field(key)).decode()

    server = field("server")
    if not server.startswith("https://"):
        raise KubeError(f"the kubeconfig's server isn't https: {server}")
    return Credentials(
        server=server,
        ca=pem("certificate-authority-data"),
        cert=pem("client-certificate-data"),
        key=pem("client-key-data"),
    )


def tls(creds: Credentials) -> ssl.SSLContext:
    """Trust only the cluster's CA, and present its admin certificate. ``ssl`` loads a key
    only from a file: written to a private temporary directory and removed at once."""
    ctx = ssl.create_default_context(cadata=creds.ca)
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "client.pem")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(creds.cert + "\n" + creds.key)
        ctx.load_cert_chain(path)
    return ctx


class Kube:
    def __init__(
        self,
        creds: Credentials,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 15,
    ) -> None:
        self.server = creds.server
        self.http = httpx.AsyncClient(
            base_url=creds.server,
            verify=tls(creds),
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self.http.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        params: dict[str, str] | None = None,
        content_type: str = "application/json",
        accept: str = "application/json",
    ) -> Any:
        headers = {"accept": accept}
        content = None
        if body is not None:
            content = json.dumps(body).encode()
            headers["content-type"] = content_type
        try:
            async with self.http.stream(
                method, path, params=params, content=content, headers=headers
            ) as r:
                data = await _capped(r, MAX_BODY)
        except httpx.HTTPError as e:
            raise KubeError(f"the cluster's API: {type(e).__name__}: {e}") from e
        try:
            parsed = json.loads(data) if data else None
        except ValueError:
            parsed = None
        if r.status_code >= 400:
            msg = str(parsed.get("message") or "") if isinstance(parsed, dict) else ""
            causes = ((parsed or {}).get("details") or {}).get("causes") if msg else None
            cause = str((causes[0] or {}).get("message") or "") if causes else ""
            if cause and cause not in msg:  # a 422's real reason is only there (review)
                msg = f"{msg}: {cause}"
            raise KubeError(msg or f"HTTP {r.status_code}", r.status_code)
        return parsed

    async def get(self, path: str, **params: str) -> Any:
        return await self.request("GET", path, params=params or None)

    async def text(self, path: str, **params: str) -> str:
        """A plain-text answer (a kubelet's metrics through the API's node proxy), at most
        ``MAX_BODY`` bytes."""
        try:
            async with self.http.stream(
                "GET", path, params=params or None, headers={"accept": "text/plain"}
            ) as r:
                data = await _capped(r, MAX_BODY)
        except httpx.HTTPError as e:
            raise KubeError(f"the cluster's API: {type(e).__name__}: {e}") from e
        if r.status_code >= 400:
            raise KubeError(_message(data, r.status_code), r.status_code)
        return data.decode("utf-8", "replace")

    async def create(self, path: str, obj: dict[str, Any]) -> Any:
        """Make ``obj`` (a 409 if it's there), owned by the app's field manager, as an
        apply would be: so a later apply can drop fields it no longer sends."""
        return await self.request("POST", path, body=obj, params={"fieldManager": FIELD_MANAGER})

    async def apply(self, path: str, obj: dict[str, Any]) -> Any:
        """Server-side apply: makes or updates ``obj`` at ``path`` (its own URL), owning the
        fields it sets."""
        return await self.request(
            "PATCH",
            path,
            body=obj,
            params={"fieldManager": FIELD_MANAGER, "force": "true"},
            content_type="application/apply-patch+yaml",  # JSON is YAML
        )

    async def patch(self, path: str, patch: dict[str, Any]) -> Any:
        return await self.request(
            "PATCH",
            path,
            body=patch,
            params={"fieldManager": FIELD_MANAGER},
            content_type="application/merge-patch+json",
        )

    async def adopt(self, path: str) -> bool:
        """Drop the "Update" field ownership the app's own creates and patches recorded
        (and K3a's, whose create named no manager: the client's user agent), so that only
        its applies own fields and an apply can drop what it no longer sets. Without
        this, Kubernetes keeps every field an Update ever set (D102 review). As kubectl's
        csaupgrade does: the managedFields rewritten, guarded by the resourceVersion.
        Returns whether anything was dropped.

        Read again and tried again when the object changed in between: right after a
        create, the controller updates the Deployment's status, and the guarded patch is
        refused ("the server rejected our request due to an error in our request", live)."""
        refused: KubeError | None = None
        tested = None
        for attempt in range(ADOPT_TRIES):
            obj = await self.get(path)
            meta = obj.get("metadata") or {}
            if refused and meta.get("resourceVersion") == tested:
                raise refused  # refused for something else: trying again won't help (review)
            tested = meta.get("resourceVersion")
            fields = meta.get("managedFields") or []
            keep = [f for f in fields if not _ours_update(f)]
            if len(keep) == len(fields):
                return False
            try:
                await self.request(
                    "PATCH",
                    path,
                    body=[
                        {
                            "op": "test",
                            "path": "/metadata/resourceVersion",
                            "value": meta.get("resourceVersion"),
                        },
                        {"op": "replace", "path": "/metadata/managedFields", "value": keep},
                    ],
                    content_type="application/json-patch+json",
                )
            except KubeError as e:
                if e.status not in (409, 422) or attempt == ADOPT_TRIES - 1:
                    raise
                refused = e
                await asyncio.sleep(0.05 * (attempt + 1))  # a burst of status updates
                continue
            return True
        return False  # pragma: no cover - the loop returns or raises

    async def updated_by_us(self, path: str) -> bool:
        """Does an "Update" entry of ours still own fields (an app from before adopt)?"""
        fields = ((await self.get(path)).get("metadata") or {}).get("managedFields") or []
        return any(_ours_update(f) for f in fields)

    async def delete(self, path: str, **params: str) -> Any:
        try:
            return await self.request("DELETE", path, params=params or None)
        except KubeError as e:
            if e.status != 404:
                raise
            return None

    async def logs(self, namespace: str, pod: str, container: str = "", *, tail: int = 500) -> str:
        """The last ``tail`` lines of a pod's log (at most ``MAX_LOG`` bytes)."""
        params = {"tailLines": str(tail), "timestamps": "true"}
        if container:
            params["container"] = name(container, "container")
        path = f"/api/v1/namespaces/{name(namespace)}/pods/{name(pod, label=False)}/log"
        try:
            async with self.http.stream("GET", path, params=params) as r:
                data = await _capped(r, MAX_LOG, keep_tail=r.status_code < 400)
        except httpx.HTTPError as e:
            raise KubeError(f"the cluster's API: {type(e).__name__}: {e}") from e
        if r.status_code >= 400:
            raise KubeError(_message(data, r.status_code), r.status_code)
        return data.decode("utf-8", "replace")

    async def follow(
        self, namespace: str, pod: str, container: str = "", *, since: int = 0
    ) -> AsyncGenerator[bytes]:
        """A pod's log as it's written, from ``since`` seconds ago (0: from now)."""
        params = {"follow": "true", "timestamps": "true"}
        params["sinceSeconds" if since else "tailLines"] = str(since) if since else "0"
        if container:
            params["container"] = name(container, "container")
        path = f"/api/v1/namespaces/{name(namespace)}/pods/{name(pod, label=False)}/log"
        try:
            async with self.http.stream("GET", path, params=params, timeout=None) as r:
                if r.status_code >= 400:
                    raise KubeError(_message(await _capped(r, 65536), r.status_code), r.status_code)
                async for chunk in r.aiter_bytes():
                    yield chunk
        except httpx.HTTPError as e:  # the API restarted (an upgrade), a node went
            raise KubeError(f"the cluster's API: {type(e).__name__}: {e}") from e


def _ours_update(entry: dict[str, Any]) -> bool:
    manager = str(entry.get("manager", ""))
    return (
        entry.get("operation") == "Update"
        and not entry.get("subresource")
        and (manager == FIELD_MANAGER or manager.startswith("python-httpx"))
    )


async def _capped(r: httpx.Response, limit: int, *, keep_tail: bool = False) -> bytes:
    """At most ``limit`` bytes: over it, an error (413, not "unreachable"), or with
    ``keep_tail`` the last ``limit`` bytes (a long log's newest lines)."""
    buf = bytearray()
    async for chunk in r.aiter_bytes():
        buf += chunk
        if len(buf) > limit:
            if not keep_tail:
                raise KubeError(f"the cluster's answer is over {limit // 1024} KiB", 413)
            del buf[: len(buf) - limit]
    return bytes(buf)


def _message(data: bytes, status: int) -> str:
    try:
        msg = json.loads(data).get("message")
    except (ValueError, AttributeError):
        msg = None
    return str(msg or f"HTTP {status}")
