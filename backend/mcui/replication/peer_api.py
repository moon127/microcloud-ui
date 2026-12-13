"""The routes the paired app calls (D114, R2): no session, no CSRF; every request signed
with the pairing's key and every answer signed back (``peers``). Read-only, apart from
``hello``, which records the caller's address on a pairing made here."""

from __future__ import annotations

import json
import logging
import secrets
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from mcui.api.deps import ServicesDep, _policy
from mcui.replication import inventory, peers

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/replication/peer")


@_policy("peer")
async def peer_request(request: Request, services: ServicesDep) -> tuple[peers.Pairing, str]:
    """The pairing a signed request comes from, and its nonce; 401 otherwise (unsigned:
    nothing to sign it with)."""
    r = services.replication
    fields = peers.parse_auth(request.headers.get("authorization"))
    p = r.peers.by_id(fields["id"]) if fields and r is not None else None
    path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    body = await request.body()
    try:
        t = float(fields["t"]) if fields else 0.0
    except ValueError:
        t = 0.0
    if (
        fields is None
        or p is None
        or not peers.request_ok(p, fields, request.method, path, body)
        or not r.peers.fresh(p.id, t, fields["n"])
        # until paired, the code's secret opens only hello
        or (p.state != "active" and request.url.path != "/api/replication/peer/hello")
    ):
        raise HTTPException(401, "not a signed request from a linked microcloud-ui")
    return p, fields["n"]


PeerDep = Annotated[tuple[peers.Pairing, str], Depends(peer_request)]


def _signed(
    services: Any, peer: tuple[peers.Pairing, str], data: Any, status: int = 200
) -> Response:
    p, nonce = peer
    body = json.dumps(data, separators=(",", ":")).encode()
    sig = peers.sign_answer(p, nonce, body, services.replication.peers.clock())
    return Response(
        body, status_code=status, media_type="application/json", headers={"X-MCUI-Signature": sig}
    )


class Hello(BaseModel):
    url: str
    fp: str = ""
    nonce: str


def own_fp(services: Any) -> str:
    return peers.own_fingerprint(services.settings.server.tls_cert)


@router.post("/hello")
async def hello(body: Hello, peer: PeerDep, services: ServicesDep) -> Response:
    """The other app, having taken this app's link code, says where it is; the two then
    switch to a key derived from both sides' nonces, so the code is spent."""
    p, _ = peer
    store = services.replication.peers
    if p.role != "maker" or p.state != "pending":
        # a code is used once: nobody can take an active pairing over, or re-pin it
        return _signed(services, peer, {"detail": "this link code was used already"}, 409)
    if store.expired(p):
        return _signed(
            services, peer, {"detail": "this link code has expired: make a new one"}, 409
        )
    u = urlsplit(body.url)
    if u.scheme != "https" or not u.hostname:
        return _signed(services, peer, {"detail": "its address must be https://…"}, 422)
    fp = body.fp.lower()
    if fp and not peers.HEX64.fullmatch(fp):
        return _signed(services, peer, {"detail": "a fingerprint is 64 hex digits"}, 422)
    if not peers.NONCE.fullmatch(body.nonce):
        return _signed(services, peer, {"detail": "a nonce is hex"}, 422)
    mine = secrets.token_hex(16)
    store.activate(p.id, body.url.rstrip("/"), fp, peers.derive(p.secret, body.nonce, mine))
    services.store.audit(
        "peer:" + p.link, "replication.peer.hello", p.link, detail={"url": body.url}
    )
    # answered with the code's key, which the other side still holds
    return _signed(services, peer, {"ok": True, "link": p.link, "nonce": mine})


@router.get("/whoami")
async def whoami(peer: PeerDep, services: ServicesDep) -> Response:
    """This app's own certificate, signed: the other side re-pins a renewed one only when
    this answer, received over it, vouches for it."""
    return _signed(services, peer, {"fp": own_fp(services)})


@router.get("/inventory")
async def peer_inventory(peer: PeerDep, services: ServicesDep) -> Response:
    """The projects protected towards the caller, as ``inventory.build`` gives them."""
    p, _ = peer
    if services.lxd is None:  # pragma: no cover - always configured where it's linked
        return _signed(services, peer, {"detail": "LXD is not configured"}, 503)
    try:
        data = await inventory.build(services.lxd, p.link)
    except Exception as e:  # noqa: BLE001 - logged here, not sent: LXD's words stay here
        log.info("inventory for %s: %s", p.link, e)
        return _signed(services, peer, {"detail": "its LXD couldn't be read just now"}, 502)
    return _signed(services, peer, data)
