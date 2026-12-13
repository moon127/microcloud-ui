"""The channel between two microcloud-ui apps (D114, R2; docs/dev/DR-DESIGN.md 6): each LXD
cluster link made from the app is paired with the other cloud's app by a **link code**,
and the two then sign every request and answer to each other with the pairing's key.

- **The code is spent at first use:** the joining app's hello (signed with the code's
  secret) carries a nonce, the maker's signed answer another, and both switch to a key
  derived from the two; the code's secret then opens nothing. A maker's pending pairing
  expires with LXD's token (15 days), and hello is refused once a pairing is active.
- **Signatures say which way they go:** a request is signed for its receiver's role (the
  maker or the joiner of the code), an answer for its sender's, so neither can be bounced
  back to the app that sent it; an answer is bound to its request's nonce.
- **Freshness:** a request is refused outside ±5 minutes, or with a nonce already seen.
- **TLS:** verified against the system's CAs first; a peer whose certificate doesn't
  verify (a self-signed one) is reached only if it's the fingerprint pinned at pairing. A
  changed certificate is re-pinned only when the peer vouches for it in a signed answer
  received over that same certificate (``whoami``): a renewal heals, a stranger doesn't.

What a peer may ask is read-only (the inventory of the projects protected towards it);
neither app holds the other cloud's credentials.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import re
import secrets
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

SCHEME = "MCUI-HMAC"
SKEW = 300.0  # seconds either way a signed request or answer may be off
CODE_PREFIX = "mcui-link:"
MAX_ANSWER = 4 << 20  # an inventory larger than this is refused
TIMEOUT = httpx.Timeout(10.0, connect=4.0)
PENDING_DAYS = 15  # as LXD's link token
HEX64 = re.compile(r"^[0-9a-f]{64}$")
NONCE = re.compile(r"^[0-9a-f]{8,64}$")
ROLES = ("maker", "joiner")


class PeerError(Exception):
    """The other app couldn't be reached, or its answer couldn't be trusted. ``answered``:
    it did answer (it's up), with an error or something this side won't take."""

    def __init__(self, message: str, answered: bool = False) -> None:
        super().__init__(message)
        self.answered = answered


def other(role: str) -> str:
    return "joiner" if role == "maker" else "maker"


@dataclass
class Pairing:
    id: str
    link: str
    secret: str
    peer_url: str
    peer_fp: str
    state: str
    created_at: float
    created_by: str
    role: str  # this side's: "maker" (made the code) or "joiner"

    def view(self) -> dict[str, Any]:
        """What a page may show (never the key)."""
        return {
            "link": self.link,
            "peer_url": self.peer_url,
            "pinned": bool(self.peer_fp),
            "state": self.state,
            "created_at": self.created_at,
            "created_by": self.created_by,
        }


class PeerStore:
    def __init__(self, db: Any, clock: Callable[[], float] = time.time) -> None:
        self.db = db
        self.clock = clock
        self._seen: dict[tuple[str, str], float] = {}  # (pairing, nonce) -> when

    def _row(self, row: Any) -> Pairing | None:
        return Pairing(*row) if row else None

    def by_id(self, pid: str) -> Pairing | None:
        return self._row(
            self.db.execute("SELECT * FROM replication_peers WHERE id = ?", (pid,)).fetchone()
        )

    def by_link(self, link: str) -> Pairing | None:
        return self._row(
            self.db.execute("SELECT * FROM replication_peers WHERE link = ?", (link,)).fetchone()
        )

    def all(self) -> list[Pairing]:
        rows = self.db.execute("SELECT * FROM replication_peers ORDER BY link").fetchall()
        return [Pairing(*r) for r in rows]

    def add(self, p: Pairing) -> None:
        self.db.execute(
            "INSERT INTO replication_peers VALUES (?,?,?,?,?,?,?,?,?)",
            (
                p.id,
                p.link,
                p.secret,
                p.peer_url,
                p.peer_fp,
                p.state,
                p.created_at,
                p.created_by,
                p.role,
            ),
        )

    def activate(self, pid: str, url: str, fp: str, secret: str) -> None:
        """Paired: the other's address and pin, and the key both derived."""
        self.db.execute(
            "UPDATE replication_peers SET peer_url = ?, peer_fp = ?, secret = ?, "
            "state = 'active' WHERE id = ?",
            (url, fp, secret, pid),
        )

    def repin(self, pid: str, fp: str) -> None:
        self.db.execute("UPDATE replication_peers SET peer_fp = ? WHERE id = ?", (fp, pid))

    def remove(self, link: str) -> None:
        self.db.execute("DELETE FROM replication_peers WHERE link = ?", (link,))

    def expired(self, p: Pairing) -> bool:
        """A code shown but never used, past LXD's token's life."""
        return p.state == "pending" and self.clock() - p.created_at > PENDING_DAYS * 86400

    def fresh(self, pid: str, t: float, nonce: str) -> bool:
        """Within the clock window and not seen before (then remembered)."""
        now = self.clock()
        if not math.isfinite(t) or abs(now - t) > SKEW or not NONCE.fullmatch(nonce):
            return False
        for k in [k for k, at in self._seen.items() if now - at > 2 * SKEW]:
            del self._seen[k]
        if (pid, nonce) in self._seen:
            return False
        self._seen[(pid, nonce)] = now
        return True


# --- signing ----------------------------------------------------------------------------


def _digest(secret: str, parts: list[str]) -> str:
    return hmac.new(bytes.fromhex(secret), "\n".join(parts).encode(), hashlib.sha256).hexdigest()


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8", "replace"), b.encode("utf-8", "replace"))


def body_hash(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def sign_request(p: Pairing, method: str, path: str, body: bytes, now: float) -> tuple[str, str]:
    """(the Authorization header, its nonce), signed for the other side to receive."""
    t, nonce = str(int(now)), secrets.token_hex(16)
    parts = ["request", "to:" + other(p.role), method.upper(), path, t, nonce, body_hash(body)]
    return f"{SCHEME} id={p.id},t={t},n={nonce},s={_digest(p.secret, parts)}", nonce


def parse_auth(header: str | None) -> dict[str, str] | None:
    if not header or not header.startswith(SCHEME + " "):
        return None
    out: dict[str, str] = {}
    for part in header[len(SCHEME) + 1 :].split(","):
        k, _, v = part.strip().partition("=")
        out[k] = v
    ok = (
        {"id", "t", "n", "s"} <= set(out)
        and out["t"].isdigit()
        and NONCE.fullmatch(out["n"]) is not None
        and HEX64.fullmatch(out["s"]) is not None
    )
    return out if ok else None


def request_ok(p: Pairing, fields: dict[str, str], method: str, path: str, body: bytes) -> bool:
    """Signed by the other side, for this side."""
    parts = [
        "request",
        "to:" + p.role,
        method.upper(),
        path,
        fields["t"],
        fields["n"],
        body_hash(body),
    ]
    return _same(_digest(p.secret, parts), fields["s"])


def sign_answer(p: Pairing, request_nonce: str, body: bytes, now: float) -> str:
    t, nonce = str(int(now)), secrets.token_hex(16)
    parts = ["answer", "from:" + p.role, request_nonce, t, nonce, body_hash(body)]
    return f"t={t},n={nonce},s={_digest(p.secret, parts)}"


def answer_ok(p: Pairing, request_nonce: str, header: str | None, body: bytes, now: float) -> bool:
    """Signed by the other side, for the request with ``request_nonce``."""
    if not header:
        return False
    f = dict(part.strip().partition("=")[::2] for part in header.split(","))
    if not {"t", "n", "s"} <= set(f) or not f["t"].isdigit() or not HEX64.fullmatch(f["s"]):
        return False
    if abs(now - int(f["t"])) > SKEW:
        return False
    parts = ["answer", "from:" + other(p.role), request_nonce, f["t"], f["n"], body_hash(body)]
    return _same(_digest(p.secret, parts), f["s"])


def derive(secret: str, joiner_nonce: str, maker_nonce: str) -> str:
    """The pairing's working key, from the code's secret and the two hello nonces."""
    return _digest(secret, ["pairing", joiner_nonce, maker_nonce])


# --- the link code ----------------------------------------------------------------------


def make_code(token: dict[str, Any], url: str, pid: str, secret: str, fp: str, name: str) -> str:
    """One string to paste into the other app: LXD's trust token, this app's address, the
    pairing and its one-time secret. Shown once; works like a password until used."""
    data = {"v": 1, "token": token, "url": url, "id": pid, "secret": secret, "fp": fp, "name": name}
    raw = json.dumps(data, separators=(",", ":")).encode()
    return CODE_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def read_code(code: str) -> dict[str, Any]:
    """The code's parts, or ValueError saying what's wrong with it."""
    text = "".join(code.split())
    if not text.startswith(CODE_PREFIX):
        raise ValueError("that isn't a link code from another microcloud-ui (mcui-link:…)")
    body = text[len(CODE_PREFIX) :]
    try:
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (binascii.Error, ValueError, UnicodeDecodeError) as e:
        raise ValueError("the link code is damaged: copy it again, whole") from e
    if not isinstance(data, dict) or data.get("v") != 1:
        raise ValueError("this link code is from a newer microcloud-ui: upgrade this one")
    fp = data.get("fp", "")
    ok = (
        isinstance(data.get("token"), dict)
        and isinstance(data.get("url"), str)
        and isinstance(data.get("id"), str)
        and re.fullmatch(r"[0-9a-f]{32}", data["id"]) is not None
        and isinstance(data.get("secret"), str)
        and HEX64.fullmatch(data["secret"]) is not None
        and isinstance(fp, str)
        and (fp == "" or HEX64.fullmatch(fp) is not None)
        and isinstance(data.get("name", ""), str)
    )
    if not ok or urlsplit(data["url"]).scheme != "https" or not urlsplit(data["url"]).hostname:
        raise ValueError("the link code is incomplete: make a new one")
    return data


def lxd_trust_token(token: dict[str, Any]) -> str:
    """LXD's join field ``trust_token``: its token object, base64 (as its CLI prints it)."""
    return base64.b64encode(json.dumps(token).encode()).decode()


def own_fingerprint(cert: Path | None) -> str:
    """SHA-256 of this app's own TLS certificate, when it serves TLS itself."""
    if cert is None:
        return ""
    pem = cert.read_text()
    der = ssl.PEM_cert_to_DER_cert(pem[pem.index("-----BEGIN CERTIFICATE-----") :])
    return hashlib.sha256(der).hexdigest()


# --- the client -------------------------------------------------------------------------


class _Unverified(Exception):
    """The peer's certificate doesn't verify against the system's CAs."""


class _PinChanged(Exception):
    def __init__(self, presented: str) -> None:
        self.presented = presented


def presented_fp(r: httpx.Response) -> str:
    """SHA-256 of the certificate the peer presented on this connection ('' if none)."""
    stream = r.extensions.get("network_stream")
    obj = stream.get_extra_info("ssl_object") if stream is not None else None
    der = obj.getpeercert(binary_form=True) if obj is not None else None
    return hashlib.sha256(der).hexdigest() if der else ""


def _ca_context() -> ssl.SSLContext:
    """The system's CAs (not a bundled list: a private CA installed on the host counts)."""
    return ssl.create_default_context()


def _cert_error(e: BaseException) -> bool:
    while e is not None:
        if isinstance(e, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e):
            return True
        e = e.__cause__ or e.__context__  # type: ignore[assignment]
    return False


async def _once(
    p: Pairing,
    base: str,
    method: str,
    path: str,
    data: bytes,
    pin: str | None,
    clock: Callable[[], float],
    transport: httpx.AsyncBaseTransport | None,
) -> tuple[dict[str, Any], str]:
    """One signed exchange: its answer, and the certificate presented. ``pin`` None: CA
    verification; a fingerprint: that certificate only (checked before reading)."""
    auth, nonce = sign_request(p, method, path, data, clock())
    headers = {"Authorization": auth, "Content-Type": "application/json"}
    verify: ssl.SSLContext | bool = _ca_context() if pin is None else False
    try:
        async with (
            httpx.AsyncClient(
                timeout=TIMEOUT, verify=verify, follow_redirects=False, transport=transport
            ) as c,
            c.stream(method, base + path, content=data, headers=headers) as r,
        ):
            seen = presented_fp(r)
            if pin is not None and not _same(seen, pin):
                raise _PinChanged(seen)
            raw = b""
            async for chunk in r.aiter_bytes():
                raw += chunk
                if len(raw) > MAX_ANSWER:
                    raise PeerError("its answer is too large")
    except httpx.HTTPError as e:
        if pin is None and _cert_error(e):
            raise _Unverified from e
        raise PeerError(f"not reachable at {base}: {type(e).__name__}") from e
    if not answer_ok(p, nonce, r.headers.get("X-MCUI-Signature"), raw, clock()):
        if r.status_code in (401, 403, 404):
            raise PeerError(
                f"it refused the request (HTTP {r.status_code}): is it still linked?", True
            )
        raise PeerError(f"its answer isn't signed with the link's key (HTTP {r.status_code})", True)
    try:
        got = json.loads(raw) if raw else {}
    except ValueError as e:
        raise PeerError("its answer isn't JSON", True) from e
    if r.status_code >= 400:
        raise PeerError(f"it said: {got.get('detail') if isinstance(got, dict) else got}", True)
    if not isinstance(got, dict):
        raise PeerError("its answer isn't an object")
    return got, seen


async def call(
    p: Pairing,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    url: str | None = None,
    fp: str | None = None,
    clock: Callable[[], float] = time.time,
    transport: httpx.AsyncBaseTransport | None = None,
    repin: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """A signed request to the other app, and its signed answer."""
    base = (url if url is not None else p.peer_url).rstrip("/")
    pin = p.peer_fp if fp is None else fp
    if not base:
        raise PeerError("the other microcloud-ui hasn't said where it is yet")
    data = json.dumps(body).encode() if body is not None else b""
    try:
        return (await _once(p, base, method, path, data, None, clock, transport))[0]
    except _Unverified:
        if not pin:
            raise PeerError(
                f"its certificate at {base} isn't trusted here and none was pinned at linking"
            ) from None
    try:
        return (await _once(p, base, method, path, data, pin, clock, transport))[0]
    except _PinChanged as changed:
        # a renewal heals only if the peer vouches for the new certificate, signed, over it
        try:
            who, seen = await _once(
                p,
                base,
                "GET",
                "/api/replication/peer/whoami",
                b"",
                changed.presented,
                clock,
                transport,
            )
        except (_PinChanged, PeerError):
            who, seen = {}, ""
        if not seen or not _same(str(who.get("fp", "")), seen) or repin is None:
            raise PeerError(
                "its certificate isn't the one it was linked with, and it can't vouch for it"
            ) from None
        repin(seen)
        return (await _once(p, base, method, path, data, seen, clock, transport))[0]
