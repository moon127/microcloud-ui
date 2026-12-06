"""Image update checks (D102, K5d): is there a newer image for an app's tag?

Two questions, asked of the image's registry by the app (the Distribution API, as
``docker`` and containerd do; nothing is pulled):

- **Rebuilt:** the tag now names another image than the app's pods run (``postgres:17``
  after a patch release, ``latest`` after any build). The pods' image digest (Kubernetes'
  ``imageID``) against the tag's manifest digest, from a ``HEAD`` (Docker Hub doesn't
  count those as pulls).
- **A newer version:** a tag of the same form and higher version (``1.27.3`` -> ``1.29.0``
  in the same major, and the newest major apart: ``17`` -> ``18`` is a database upgrade,
  not a patch), from the registry's tag list.

Registries' token handshake (a ``401`` naming a realm) is followed, anonymously or with
the app's pull credentials. Only https; hosts that can't be a registry (loopback,
link-local) refused, as a token realm or a redirect could name any URL.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import socket
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

DOCKER_HUB = "docker.io"
ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)
TIMEOUT = 10.0
MAX_BODY = 2 * 1024 * 1024  # a tag list page, a manifest, a token
MAX_PAGES = 5  # of a thousand tags each
MAX_REDIRECTS = 3
CHECK_TIMEOUT = 60.0  # one image, all its requests
TAG = re.compile(r"^(?P<prefix>v?)(?P<version>\d+(\.\d+){0,3})(?P<suffix>[-_][A-Za-z0-9._-]+)?$")
HOST = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?$")


class RegistryError(Exception):
    """Why a registry couldn't say."""


@dataclass(frozen=True)
class Ref:
    registry: str  # as written; docker.io for Docker Hub
    repository: str  # library/postgres on Docker Hub
    tag: str  # "" with only a digest
    digest: str  # "sha256:…", pinned in the reference

    @property
    def api(self) -> str:
        """Where its registry's API is."""
        return (
            "registry-1.docker.io"
            if self.registry in (DOCKER_HUB, "index.docker.io")
            else (self.registry)
        )


def parse(image: str) -> Ref:
    """An image reference as containerd reads it: a first part with a dot or a port (or
    ``localhost``) is the registry, else Docker Hub, whose single names are
    ``library/``'s."""
    rest, _, digest = image.strip().partition("@")
    first, sep, after = rest.partition("/")
    if sep and ("." in first or ":" in first or first == "localhost"):
        registry, path = first.lower(), after
    else:
        registry, path = DOCKER_HUB, rest
    tag = ""
    last = path.rsplit("/", 1)[-1]
    if ":" in last:
        path, _, tag = path.rpartition(":")
    if registry == DOCKER_HUB and "/" not in path:
        path = f"library/{path}"
    if not path or not re.fullmatch(r"[a-z0-9]+([._/-][a-z0-9]+)*", path):
        raise RegistryError(f"{image!r} isn't an image reference")
    if not tag and not digest:
        tag = "latest"
    return Ref(registry, path, tag, digest)


HUB_NAMES = (DOCKER_HUB, "index.docker.io", "registry-1.docker.io")


def same_registry(image: str, registry: str) -> bool:
    """Is ``image`` on ``registry`` (an app's private registry, whose credentials it may
    take)? As kubelet matches them; Docker Hub's names as one."""
    try:
        host = parse(image).registry
    except RegistryError:
        return False
    reg = registry.strip().lower()
    return host == reg or (host in HUB_NAMES and reg in HUB_NAMES)


def _bad(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified


def _safe(url: str) -> str:
    """``url`` if it's https to a host that can be a registry (by its name; its
    addresses are checked when it's asked: ``Registry._check``)."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        netloc = parts.netloc.lower()
    except ValueError:
        raise RegistryError(f"not an https registry address: {url[:200]}") from None
    if parts.scheme != "https" or not host or not HOST.match(netloc):
        raise RegistryError(f"not an https registry address: {url[:200]}")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if host == "localhost" or host.endswith(".localhost") or (addr is not None and _bad(addr)):
        raise RegistryError(f"{host} can't be a registry")
    return url


async def _resolve(host: str) -> list[str]:
    """Its addresses, as the connection will find them."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [str(i[4][0]) for i in infos]


def _challenge(header: str) -> tuple[str, dict[str, str]]:
    """``Bearer realm="…",service="…"`` -> ("bearer", {realm, service})."""
    scheme, _, rest = header.strip().partition(" ")
    params = {k.lower(): v for k, v in re.findall(r'(\w+)="([^"]*)"', rest)}
    return scheme.lower(), params


def _host(url: str) -> str:
    return urlsplit(url).netloc.lower()


Creds = tuple[str, str] | None


def who(creds: Creds) -> str:
    """Whose token: the credentials' hash, never the username alone (a token got with
    one password isn't another's, in another project; review)."""
    if not creds:
        return ""
    return hashlib.sha256(f"{creds[0]}\0{creds[1]}".encode()).hexdigest()


class Registry:
    """Asks registries; tokens kept for as long as they say they last. Credentials and
    tokens go only to the registry they're for: never after a redirect, nor to a token
    realm or next page another host named (review)."""

    def __init__(self, http: Any, clock: Any = time.monotonic, resolve: Any = _resolve) -> None:
        self.http = http
        self.clock = clock
        self.resolve = resolve
        self._tokens: dict[tuple[str, str, str], tuple[float, str]] = {}

    async def _check(self, url: str) -> str:
        """``_safe``, and every address its host has: a name for a loopback or
        link-local address (``127.1``, ``x.localhost``, a DNS name) refused too."""
        host = (urlsplit(_safe(url)).hostname or "").lower()
        try:
            addrs = await self.resolve(host)
        except OSError as e:
            raise RegistryError(f"{host}: can't be found ({e.strerror or e})") from None
        for a in addrs:
            try:
                bad = _bad(ipaddress.ip_address(a.split("%")[0]))
            except ValueError:
                bad = True
            if bad:
                raise RegistryError(f"{host} can't be a registry")
        return url

    async def _send(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        auth: Any = None,
        limit: int = MAX_BODY,
    ) -> tuple[httpx.Response, bytes, str]:
        """One request (redirects followed by hand, each checked), its body capped; and
        the address it was answered from."""
        for _ in range(MAX_REDIRECTS + 1):
            host = urlsplit(url).hostname if "//" in url else url[:80]
            try:
                async with self.http.stream(
                    method, await self._check(url), headers=headers, auth=auth, timeout=TIMEOUT
                ) as r:
                    body = bytearray()
                    async for chunk in r.aiter_bytes():
                        body += chunk
                        if len(body) > limit:
                            raise RegistryError(f"{host}: an answer too big")
            except (httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
                raise RegistryError(f"{host}: {type(e).__name__}") from e
            finally:
                self.http.cookies.clear()  # a registry's cookies go to no other
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                try:
                    url = urljoin(url, r.headers["location"])
                except ValueError:
                    raise RegistryError(f"{host}: a bad redirect") from None
                auth = None  # credentials never follow to another address
                headers = {k: v for k, v in headers.items() if k.lower() != "authorization"}
                continue
            return r, bytes(body), url
        raise RegistryError(f"{host}: too many redirects")

    async def _token(self, ref: Ref, header: str, creds: Creds) -> str | None:
        """A bearer token from the realm a 401 named; None if it asked for basic."""
        scheme, params = _challenge(header)
        key = (ref.api, ref.repository, who(creds))
        hit = self._tokens.get(key)
        if hit and hit[0] > self.clock():
            return hit[1]
        if scheme == "basic":
            return None
        if scheme != "bearer" or not params.get("realm"):
            raise RegistryError(f"{ref.api}: an unknown sign-in ({scheme})")
        q = {"scope": params.get("scope") or f"repository:{ref.repository}:pull"}
        if params.get("service"):
            q["service"] = params["service"]
        try:
            url = str(httpx.URL(params["realm"], params=q))
        except (httpx.InvalidURL, ValueError, TypeError):
            raise RegistryError(f"{ref.api}: its sign-in's address isn't one") from None
        r, body, _ = await self._send("GET", url, {"accept": "application/json"}, creds)
        if r.status_code != 200:
            raise RegistryError(f"{ref.api}: its sign-in said HTTP {r.status_code}")
        try:
            data = httpx.Response(200, content=body).json()
            token = str(data.get("token") or data.get("access_token") or "")
            life = float(data.get("expires_in") or 60)
        except (ValueError, AttributeError, TypeError) as e:
            raise RegistryError(f"{ref.api}: its sign-in's answer isn't a token") from e
        if not token:
            raise RegistryError(f"{ref.api}: its sign-in gave no token")
        self._tokens[key] = (self.clock() + max(min(life, 3600) - 10, 10), token)
        return token

    async def _ask(
        self,
        ref: Ref,
        path: str,
        method: str,
        creds: Creds,
        accept: str = "application/json",
    ) -> tuple[httpx.Response, bytes]:
        url = (
            path if path.startswith("https://") else f"https://{ref.api}/v2/{ref.repository}/{path}"
        )
        headers = {"accept": accept}
        key = (ref.api, ref.repository, who(creds))
        if (hit := self._tokens.get(key)) and hit[0] > self.clock() and _host(url) == ref.api:
            headers["authorization"] = f"Bearer {hit[1]}"
        r, body, answered = await self._send(method, url, headers)
        if r.status_code == 401 and _host(answered) == ref.api:
            # a host it was sent on to gets neither credentials nor a token (review)
            token = await self._token(ref, r.headers.get("www-authenticate", ""), creds)
            if token:
                r, body, _ = await self._send(
                    method, url, {**headers, "authorization": f"Bearer {token}"}
                )
            elif creds:
                r, body, _ = await self._send(method, url, headers, creds)
        if r.status_code in (401, 403):
            raise RegistryError(
                f"{ref.api} refused {ref.repository} (HTTP {r.status_code}): "
                + ("check its credentials" if creds else "private? give it a registry login")
            )
        if r.status_code == 404:
            raise RegistryError(f"{ref.api} has no {ref.repository}:{ref.tag or ref.digest}")
        if r.status_code == 429:
            raise RegistryError(f"{ref.api}: too many requests (rate limited); later")
        if r.status_code >= 400:
            raise RegistryError(f"{ref.api}: HTTP {r.status_code}")
        return r, body

    async def digest(self, ref: Ref, creds: Creds = None) -> str:
        """The digest the tag names now."""
        r, _ = await self._ask(ref, f"manifests/{ref.tag}", "HEAD", creds, ACCEPT)
        digest = r.headers.get("docker-content-digest", "")
        if not digest:  # not every registry says it on a HEAD
            r, body = await self._ask(ref, f"manifests/{ref.tag}", "GET", creds, ACCEPT)
            digest = r.headers.get("docker-content-digest") or (
                "sha256:" + hashlib.sha256(body).hexdigest()
            )
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise RegistryError(f"{ref.api}: an odd digest {digest[:80]!r}")
        return str(digest)

    async def tags(self, ref: Ref, creds: Creds = None) -> list[str]:
        """Its tags (the first ``MAX_PAGES`` thousand), from its own host only."""
        out: list[str] = []
        path = "tags/list?n=1000"
        for _ in range(MAX_PAGES):
            r, body = await self._ask(ref, path, "GET", creds)
            try:
                got = httpx.Response(200, content=body).json().get("tags") or []
            except (ValueError, AttributeError) as e:
                raise RegistryError(f"{ref.api}: its tag list isn't JSON") from e
            out += [str(t) for t in got if isinstance(t, str)]
            m = re.search(r'<([^>]+)>\s*;\s*rel="?next"?', r.headers.get("link", ""))
            if not m:
                break
            try:
                path = urljoin(f"https://{ref.api}/v2/{ref.repository}/tags/list", m.group(1))
            except ValueError:
                break
            if _host(path) != ref.api:  # its token stays with it (review)
                break
        return out


def _version(tag: str) -> tuple[str, tuple[int, ...], str] | None:
    m = TAG.match(tag)
    if not m:
        return None
    nums = tuple(int(x) for x in m.group("version").split("."))
    return m.group("prefix"), nums, m.group("suffix") or ""


def newer(tag: str, tags: list[str]) -> tuple[str, str]:
    """The newest tag of the same form above ``tag`` in its major, and the newest of a
    later major ("" for none): ``16`` has only majors; ``1.27.3`` both."""
    mine = _version(tag)
    if mine is None:
        return "", ""
    prefix, nums, suffix = mine
    same, major = "", ""
    best_same: tuple[int, ...] = nums
    best_major: tuple[int, ...] = nums
    for t in tags:
        v = _version(t)
        if v is None or v[0] != prefix or v[2] != suffix or len(v[1]) != len(nums):
            continue
        if v[1][0] == nums[0] and len(nums) > 1 and v[1] > best_same:
            best_same, same = v[1], t
        elif v[1][0] > nums[0] and v[1] > best_major:
            best_major, major = v[1], t
    return same, major


async def remote(registry: Registry, image: str, creds: Creds = None) -> dict[str, Any]:
    """What the registry says of ``image``: the digest its tag names now (``latest``), a
    digest it pins, newer version tags, or why it couldn't say (``error``)."""
    out: dict[str, Any] = {"latest": "", "pinned": "", "newer": "", "newer_major": "", "error": ""}
    try:
        async with asyncio.timeout(CHECK_TIMEOUT):  # a registry that drips (review)
            ref = parse(image)
            out["pinned"] = ref.digest
            if ref.tag:
                out["latest"] = await registry.digest(ref, creds)
            if _version(ref.tag):
                out["newer"], out["newer_major"] = newer(ref.tag, await registry.tags(ref, creds))
    except RegistryError as e:
        out["error"] = str(e)[:300]
    except TimeoutError:
        out["error"] = f"its registry took over {CHECK_TIMEOUT:.0f} s"
    except Exception as e:  # noqa: BLE001 - one odd registry never stops the rest (review)
        out["error"] = f"its registry's answer couldn't be read ({type(e).__name__})"
    return out


def verdict(found: dict[str, Any], running: set[str]) -> dict[str, Any]:
    """``found`` (``remote``'s) for an app whose pods run ``running`` (digests; empty: none
    running). ``state``: current, rebuilt (its tag names another image now), unknown (no
    pod to compare) or error."""
    have = {found["pinned"]} if found["pinned"] else running
    if found["error"]:
        state = "error"
    elif not found["latest"]:
        state = "current"  # only a digest: it never moves
    elif not have:
        state = "unknown"
    else:
        state = "current" if have == {found["latest"]} else "rebuilt"
    return {
        "state": state,
        "running": sorted(running),
        "latest": found["latest"],
        "newer": found["newer"],
        "newer_major": found["newer_major"],
        "error": found["error"],
    }


def with_digest(image: str, digest: str) -> str:
    """``image`` pinned to ``digest``, its tag kept to read (``postgres:17@sha256:…``):
    a fixed tag's new build, which a restart wouldn't pull."""
    return f"{image.partition('@')[0]}@{digest}"
