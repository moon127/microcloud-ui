"""Linking two MicroClouds from the app (D114, R2): the LXD cluster link with a group of its
own for the other side (no rights until a project is protected), paired with the other
cloud's microcloud-ui by a link code (``peers``). Cluster admins only; every change
audited."""

from __future__ import annotations

import re
import secrets
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from mcui import instance
from mcui.api.deps import AdminDep, ClusterReadDep, LXDDep, ServicesDep
from mcui.lxd.client import LXDClient, LXDError
from mcui.replication import peers

router = APIRouter(prefix="/api/replication/links")

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def group_of(link: str) -> str:
    """The LXD auth group holding the other side's identity for a link made here."""
    return f"mcui-dr-{link}"


def _name(name: str) -> str:
    if not NAME.fullmatch(name):
        raise HTTPException(
            422, "a link's name: lower-case letters, digits and dashes (up to 40), e.g. site-b"
        )
    return name


def _own_url(services: Any) -> str:
    url = services.settings.server.public_url
    if not url or not url.startswith("https://"):
        raise HTTPException(
            409,
            "set [server] public_url to this microcloud-ui's https address first: the other "
            "one needs it to reach this one",
        )
    return str(url).rstrip("/")


def _own_fp(services: Any) -> str:
    return peers.own_fingerprint(services.settings.server.tls_cert)


async def _group(lxd: LXDClient, name: str, link: str) -> None:
    await lxd.query(
        "POST",
        "/1.0/auth/groups",
        json={"name": name, "description": f"microcloud-ui: the MicroCloud linked as {link}"},
    )


async def _exists(lxd: LXDClient, path: str) -> bool:
    try:
        await lxd.get(path)
    except LXDError as e:
        if e.status == 404:
            return False
        raise
    return True


async def _free(lxd: LXDClient, link: str) -> None:
    """Refused if LXD has a link or group by that name already: the app never takes over,
    or on failure removes, what it didn't make (live: a leftover link was deleted)."""
    if await _exists(lxd, f"/1.0/cluster/links/{link}"):
        raise HTTPException(
            409, f"LXD has a cluster link named {link} already: choose another name"
        )
    if await _exists(lxd, f"/1.0/auth/groups/{group_of(link)}"):
        raise HTTPException(
            409, f"LXD has a group {group_of(link)} already: delete it, or choose another name"
        )


async def _drop_group(lxd: LXDClient, link: str) -> None:
    """The group made for a link that then couldn't be made."""
    try:
        await lxd.query("DELETE", f"/1.0/auth/groups/{group_of(link)}")
    except LXDError as e:
        if e.status != 404:
            raise


async def _drop(lxd: LXDClient, link: str) -> None:
    """The link and its group gone, whichever exists."""
    for path in (f"/1.0/cluster/links/{link}", f"/1.0/auth/groups/{group_of(link)}"):
        try:
            await lxd.query("DELETE", path)
        except LXDError as e:
            if e.status != 404:
                raise


@router.get("")
async def list_links(_: ClusterReadDep, lxd: LXDDep, services: ServicesDep) -> list[dict[str, Any]]:
    """LXD's links, each with its pairing (made in the app) if it has one."""
    pairs = {p.link: p.view() for p in services.replication.peers.all()}
    out = []
    for ln in await lxd.get("/1.0/cluster/links", recursion="1") or []:
        out.append(
            {
                "name": ln.get("name", ""),
                "type": ln.get("type", ""),
                "pairing": pairs.pop(ln.get("name", ""), None),
            }
        )
    # a pairing whose LXD link is gone (deleted with lxc): shown, to be unlinked
    out += [{"name": k, "type": "", "pairing": v} for k, v in pairs.items()]
    return out


class Create(BaseModel):
    name: str


@router.post("")
async def create_link(
    body: Create, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """This side's half: the LXD link (a pending identity for the other side in a group of
    its own, with no rights) and a link code to paste into the other microcloud-ui."""
    link = _name(body.name)
    url, fp = _own_url(services), _own_fp(services)
    store = services.replication.peers
    if store.by_link(link):
        raise HTTPException(409, f"{link} is already linked from here")
    await _free(lxd, link)
    await _group(lxd, group_of(link), link)
    try:
        token = await lxd.query(
            "POST",
            "/1.0/cluster/links",
            json={
                "name": link,
                "type": "bidirectional",
                "auth_groups": [group_of(link)],
                "description": "made by microcloud-ui",
            },
        )
    except LXDError:
        await _drop_group(lxd, link)
        raise
    if not isinstance(token, dict) or not token.get("secret"):
        await _drop(lxd, link)  # made, but unusable: this side's half goes
        raise HTTPException(502, "LXD didn't give a trust token for the link")
    p = peers.Pairing(
        id=secrets.token_hex(16),
        link=link,
        secret=secrets.token_hex(32),
        peer_url="",
        peer_fp="",
        state="pending",
        created_at=services.replication.peers.clock(),
        created_by=session.user.username,
        role="maker",
    )
    store.add(p)
    code = peers.make_code(token, url, p.id, p.secret, fp, instance.name(services.store))
    services.store.audit(session.user.username, "replication.link.create", link)
    return {"link": link, "code": code, "expires_at": token.get("expires_at", "")}


class Join(BaseModel):
    name: str
    code: str


@router.post("/join")
async def join_link(
    body: Join, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """The other side's half: tell the app that made the code where this one is (which
    proves the code), then join LXD's link with its token."""
    link = _name(body.name)
    try:
        data = peers.read_code(body.code)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    store = services.replication.peers
    if store.by_link(link):
        raise HTTPException(409, f"{link} is already linked from here")
    if store.by_id(data["id"]):
        raise HTTPException(409, "this link code was made here: paste it into the other one")
    await _free(lxd, link)
    p = peers.Pairing(
        id=data["id"],
        link=link,
        secret=data["secret"],
        peer_url=data["url"].rstrip("/"),
        peer_fp=data.get("fp", "").lower(),
        state="pending",
        created_at=store.clock(),
        created_by=session.user.username,
        role="joiner",
    )
    nonce = secrets.token_hex(16)
    hello = {"url": _own_url(services), "fp": _own_fp(services), "nonce": nonce}
    try:
        said = await peers.call(
            p,
            "POST",
            "/api/replication/peer/hello",
            body=hello,
            clock=store.clock,
            transport=services.replication.transport,
        )
    except peers.PeerError as e:
        raise HTTPException(502, f"The other microcloud-ui: {e}") from e
    theirs = str(said.get("nonce", ""))
    if not peers.NONCE.fullmatch(theirs):
        raise HTTPException(502, "The other microcloud-ui didn't finish pairing: link again")
    p.secret = peers.derive(p.secret, nonce, theirs)  # the code is spent from here
    store.add(p)
    made_group = False
    try:
        await _group(lxd, group_of(link), link)
        made_group = True
        await lxd.query(
            "POST",
            "/1.0/cluster/links",
            json={
                "name": link,
                "type": "bidirectional",
                "auth_groups": [group_of(link)],
                "trust_token": peers.lxd_trust_token(data["token"]),
                "description": "made by microcloud-ui",
            },
        )
    except LXDError:
        store.remove(link)
        if made_group:
            await _drop_group(lxd, link)
        raise
    store.activate(p.id, p.peer_url, p.peer_fp, p.secret)
    services.store.audit(
        session.user.username, "replication.link.join", link, detail={"peer": p.peer_url}
    )
    return {"link": link, "peer_url": p.peer_url, "other_name": data.get("name", "")}


@router.delete("/{name}")
async def delete_link(
    name: str, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """Unlink: refused while LXD says a project or replicator uses it. The other side keeps
    its half until it unlinks too; its requests are refused from now on."""
    link = _name(name)
    if services.replication.peers.by_link(link) is None:
        raise HTTPException(
            409, f"{link} wasn't linked from microcloud-ui: remove it with lxc cluster link delete"
        )
    try:
        got = await lxd.get(f"/1.0/cluster/links/{link}")
    except LXDError as e:
        if e.status != 404:
            raise
        got = None
    used = (got or {}).get("used_by") or []
    if used:
        raise HTTPException(
            409,
            f"{link} is still used by {len(used)} project(s) or replicator(s): "
            "stop protecting them first",
        )
    await _drop(lxd, link)
    services.replication.peers.remove(link)
    services.store.audit(session.user.username, "replication.link.delete", link)
    return {"link": link}
