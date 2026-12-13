"""Disaster recovery R2 (D114): linking two MicroClouds from the app, and the signed
channel between the two microcloud-ui apps (docs/dev/DR-DESIGN.md 6). Two apps run in
this process, each with its own (mocked) LXD; each reaches the other through an
in-memory transport, as if over https."""

from __future__ import annotations

import base64
import dataclasses
import json
import ssl
from typing import Any

import httpx
import pytest
import respx

from mcui.config import Settings
from mcui.lxd.client import LXDClient
from mcui.main import create_app
from mcui.replication import peers, tables
from mcui.replication.peers import Pairing, PeerError, PeerStore
from mcui.replication.switch import KEY
from mcui.services import build_services
from tests.conftest import fast_store, lxd_err, lxd_ok
from tests.test_api import CSRF_HEADER, client, login

NOW = 1_800_000_000.0
LXD_A = "https://192.0.2.1:8443"
LXD_B = "https://198.51.100.1:8443"
URL_A = "https://mcui-a.example.org"
URL_B = "https://mcui-b.example.org"
TOKEN = {
    "addresses": ["192.0.2.1:8443"],
    "client_name": "site-b",
    "expires_at": "2027-01-29T08:00:00Z",
    "fingerprint": "ab" * 32,
    "secret": "cd" * 32,
    "type": "Cluster link certificate",
}


def make(tmp_path, ep: str, url: str | None, name: str):
    store = fast_store()
    store.add_user("admin", "adminpw", "admin")
    store.add_user("viewer", "viewerpw", "viewer")
    store.set_setting(KEY, True)
    server: dict[str, Any] = {"data_dir": str(tmp_path / name), "secure_cookies": False}
    if url:
        server["public_url"] = url
    settings = Settings(server=server)
    ctx = ssl.create_default_context()
    services = build_services(
        settings, store=store, clients=(LXDClient([ep], verify=ctx), LXDClient([ep], verify=ctx))
    )
    app = create_app(services=services, static_dir=None)
    services.replication.peers.clock = lambda: NOW
    return app, services


@pytest.fixture
def two(tmp_path):
    a_app, a = make(tmp_path, LXD_A, URL_A, "a")
    b_app, b = make(tmp_path, LXD_B, URL_B, "b")
    # each app's calls to the other's address go to the other app, in memory
    a.replication.transport = httpx.ASGITransport(app=b_app)
    b.replication.transport = httpx.ASGITransport(app=a_app)
    yield (a_app, a), (b_app, b)
    a.store.close()
    b.store.close()


def mock_side(ep: str, token: dict[str, Any] | None = None) -> dict[str, respx.Route]:
    return {
        # nothing of that name in LXD yet
        "get_link": respx.get(url__regex=rf"{ep}/1\.0/cluster/links/.+").mock(
            return_value=lxd_err("Cluster link not found", 404)
        ),
        "get_group": respx.get(url__regex=rf"{ep}/1\.0/auth/groups/.+").mock(
            return_value=lxd_err("not found", 404)
        ),
        "groups": respx.post(f"{ep}/1.0/auth/groups").mock(return_value=lxd_ok({})),
        "link": respx.post(f"{ep}/1.0/cluster/links").mock(return_value=lxd_ok(token or {})),
        "delete_link": respx.delete(url__regex=rf"{ep}/1\.0/cluster/links/.*").mock(
            return_value=lxd_ok({})
        ),
        "delete_group": respx.delete(url__regex=rf"{ep}/1\.0/auth/groups/.*").mock(
            return_value=lxd_ok({})
        ),
    }


async def admin(c: httpx.AsyncClient) -> dict[str, str]:
    return {CSRF_HEADER: await login(c, "admin", "adminpw")}


async def link_both(two) -> tuple[str, dict[str, respx.Route], dict[str, respx.Route]]:
    (a_app, _), (b_app, _) = two
    ra, rb = mock_side(LXD_A, TOKEN), mock_side(LXD_B)
    async with client(a_app) as c:
        r = await c.post("/api/replication/links", json={"name": "site-b"}, headers=await admin(c))
        assert r.status_code == 200, r.text
        code = r.json()["code"]
    async with client(b_app) as c:
        r = await c.post(
            "/api/replication/links/join",
            json={"name": "site-a", "code": code},
            headers=await admin(c),
        )
        assert r.status_code == 200, r.text
    return code, ra, rb


# --- the pieces -------------------------------------------------------------------------


def test_the_table_is_made_once():
    store = fast_store()
    assert tables.migrate(store.db) == 1
    assert tables.migrate(store.db) == 1
    store.close()


def pairing(**over: Any) -> Pairing:
    base = dict(
        role="maker",
        id="ab" * 16,
        link="site-b",
        secret="11" * 32,
        peer_url=URL_B,
        peer_fp="",
        state="active",
        created_at=NOW,
        created_by="admin",
    )
    return Pairing(**{**base, **over})


def test_signing_both_ways():
    p, q = pairing(), pairing(role="joiner")  # the two sides of one pairing
    auth, nonce = peers.sign_request(p, "get", "/x?y=1", b"body", NOW)
    f = peers.parse_auth(auth)
    assert f is not None and f["id"] == p.id and f["n"] == nonce
    assert peers.request_ok(q, f, "GET", "/x?y=1", b"body")
    # never accepted back by the side that sent it (review: a bounced request)
    assert not peers.request_ok(p, f, "GET", "/x?y=1", b"body")
    for method, path, body in (
        ("POST", "/x?y=1", b"body"),
        ("GET", "/x", b"body"),
        ("GET", "/x?y=1", b"other"),
    ):
        assert not peers.request_ok(q, f, method, path, body)
    assert not peers.request_ok(
        pairing(role="joiner", secret="22" * 32), f, "GET", "/x?y=1", b"body"
    )
    sig = peers.sign_answer(q, nonce, b"{}", NOW)
    assert peers.answer_ok(p, nonce, sig, b"{}", NOW)
    assert not peers.answer_ok(q, nonce, sig, b"{}", NOW)  # its own answer, bounced
    assert not peers.answer_ok(p, "another-nonce", sig, b"{}", NOW)  # bound to its request
    assert not peers.answer_ok(p, nonce, sig, b"{ }", NOW)
    assert not peers.answer_ok(p, nonce, sig, b"{}", NOW + 301)
    for bad in (
        None,
        "",
        "t=1",
        "t=x,n=y,s=z",
        "t=1,n=ab,s=" + "é" * 64,
        "t=nan,n=ab,s=" + "a" * 64,
    ):
        assert not peers.answer_ok(p, nonce, bad, b"{}", NOW)
    for bad in (
        None,
        "Bearer x",
        "MCUI-HMAC id=a,t=1",
        f"MCUI-HMAC id=a,t=nan,n={'a' * 16},s={'b' * 64}",
        f"MCUI-HMAC id=a,t=1,n={'a' * 16},s={'é' * 64}",
        f"MCUI-HMAC id=a,t=1,n=xyz,s={'b' * 64}",
    ):
        assert peers.parse_auth(bad) is None
    assert peers.derive("ab" * 32, "01", "02") != peers.derive("ab" * 32, "02", "01")


def test_freshness_and_replay():
    store = fast_store()
    tables.migrate(store.db)
    now = [NOW]
    s = PeerStore(store.db, clock=lambda: now[0])
    assert s.fresh("p", NOW, "a" * 16)
    assert not s.fresh("p", NOW, "a" * 16)  # seen
    assert s.fresh("q", NOW, "a" * 16)  # another pairing's
    assert not s.fresh("p", NOW - 301, "b" * 16) and not s.fresh("p", NOW + 301, "b" * 16)
    assert not s.fresh("p", NOW, "short")
    now[0] += 700  # forgotten once out of the window
    assert s.fresh("p", now[0], "a" * 16)
    store.close()


def test_the_link_code():
    code = peers.make_code(TOKEN, URL_A, "cd" * 16, "ab" * 32, "", "Home lab")
    assert code.startswith("mcui-link:")
    got = peers.read_code(" " + code[:30] + "\n" + code[30:] + " ")  # pasted with breaks
    assert got["url"] == URL_A and got["token"] == TOKEN and got["name"] == "Home lab"
    bad = {
        "nonsense": "that isn't a link code",
        "mcui-link:!!!": "damaged",
        "mcui-link:" + base64.urlsafe_b64encode(b'{"v": 2}').decode(): "newer microcloud-ui",
    }
    for text, says in bad.items():
        with pytest.raises(ValueError, match=says):
            peers.read_code(text)
    for over in ({"url": "http://x"}, {"secret": "zz" * 32}, {"secret": "ab"}, {"token": "x"}):
        data = {"v": 1, "token": TOKEN, "url": URL_A, "id": "cd" * 16, "secret": "ab" * 32, **over}
        raw = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
        with pytest.raises(ValueError, match="incomplete"):
            peers.read_code("mcui-link:" + raw)
    assert json.loads(base64.b64decode(peers.lxd_trust_token(TOKEN))) == TOKEN


def test_own_fingerprint(certs):
    fp = peers.own_fingerprint(certs.server_cert)
    assert len(fp) == 64 and peers.own_fingerprint(None) == ""


# --- linking through the two apps ---------------------------------------------------------


@respx.mock
async def test_link_two_microclouds(two):
    (a_app, a), (b_app, b) = two
    code, ra, rb = await link_both(two)
    # A: a group with no rights, the link in it
    assert json.loads(ra["groups"].calls.last.request.content)["name"] == "mcui-dr-site-b"
    assert json.loads(ra["link"].calls.last.request.content) == {
        "name": "site-b",
        "type": "bidirectional",
        "auth_groups": ["mcui-dr-site-b"],
        "description": "made by microcloud-ui",
    }
    # B: joined with LXD's token as LXD's CLI sends it
    sent = json.loads(rb["link"].calls.last.request.content)
    assert sent["name"] == "site-a" and sent["auth_groups"] == ["mcui-dr-site-a"]
    assert json.loads(base64.b64decode(sent["trust_token"])) == TOKEN
    pa, pb = a.replication.peers.by_link("site-b"), b.replication.peers.by_link("site-a")
    assert pa is not None and pb is not None
    assert (pa.state, pa.peer_url, pb.state, pb.peer_url) == ("active", URL_B, "active", URL_A)
    assert pa.id == pb.id and pa.secret == pb.secret  # the same key, derived on each side
    assert (pa.role, pb.role) == ("maker", "joiner")
    # the code's own secret is spent: it opens nothing now (review)
    spent = pairing(id=pb.id, secret=peers.read_code(code)["secret"], role="joiner", peer_url=URL_A)
    assert spent.secret != pb.secret
    with pytest.raises(PeerError, match="refused"):
        await peers.call(
            spent,
            "GET",
            "/api/replication/peer/inventory",
            clock=lambda: NOW,
            transport=b.replication.transport,
        )
    acts = [e["action"] for e in a.store.audit_entries()]
    assert "replication.link.create" in acts and "replication.peer.hello" in acts
    assert "replication.link.join" in [e["action"] for e in b.store.audit_entries()]
    # the code was used: another app with it can't take the pairing over
    pb2 = pairing(id=pb.id, secret=pb.secret, role="joiner", peer_url=URL_A)
    with pytest.raises(PeerError, match="used already"):
        await peers.call(
            pb2,
            "POST",
            "/api/replication/peer/hello",
            body={"url": "https://evil.example.org", "nonce": "ab" * 8},
            clock=lambda: NOW,
            transport=b.replication.transport,
        )
    # the list shows the pairing, never its secret
    respx.get(f"{LXD_A}/1.0/cluster/links").mock(
        return_value=lxd_ok([{"name": "site-b", "type": "bidirectional"}])
    )
    async with client(a_app) as c:
        await login(c, "viewer", "viewerpw")
        got = (await c.get("/api/replication/links")).json()
    assert got[0]["pairing"]["peer_url"] == URL_B and "secret" not in json.dumps(got)


@respx.mock
async def test_a_link_needs_public_https_addresses(tmp_path):
    app, s = make(tmp_path, LXD_A, None, "x")
    mock_side(LXD_A, TOKEN)
    async with client(app) as c:
        h = await admin(c)
        r = await c.post("/api/replication/links", json={"name": "site-b"}, headers=h)
        assert r.status_code == 409 and "public_url" in r.json()["detail"]
        r = await c.post("/api/replication/links", json={"name": "Site B!"}, headers=h)
        assert r.status_code == 422
    s.store.close()


@respx.mock
async def test_only_cluster_admins_link(two):
    (a_app, _), _ = two
    async with client(a_app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        for path, body in (("", {"name": "x"}), ("/join", {"name": "x", "code": "y"})):
            assert (
                await c.post("/api/replication/links" + path, json=body, headers=h)
            ).status_code == 403
        assert (await c.delete("/api/replication/links/x", headers=h)).status_code == 403


@respx.mock
async def test_joining_fails_cleanly(two):
    (a_app, a), (b_app, b) = two
    mock_side(LXD_A, TOKEN)
    rb = mock_side(LXD_B)
    async with client(a_app) as c:
        code = (
            await c.post("/api/replication/links", json={"name": "site-b"}, headers=await admin(c))
        ).json()["code"]
    data = peers.read_code(code)
    async with client(b_app) as c:
        h = await admin(c)
        r = await c.post(
            "/api/replication/links/join", json={"name": "site-a", "code": "x"}, headers=h
        )
        assert r.status_code == 422
        # a code with the wrong key: A refuses the hello, nothing is made on B
        forged = peers.make_code(TOKEN, URL_A, data["id"], "99" * 32, "", "x")
        r = await c.post(
            "/api/replication/links/join", json={"name": "site-a", "code": forged}, headers=h
        )
        assert r.status_code == 502 and "refused" in r.json()["detail"]
        assert b.replication.peers.by_link("site-a") is None and not rb["link"].called
        # LXD refuses the join: the pairing and the group are taken back
        rb["link"].mock(return_value=lxd_err("Invalid trust token", 400))
        r = await c.post(
            "/api/replication/links/join", json={"name": "site-a", "code": code}, headers=h
        )
        assert r.status_code == 502
        assert b.replication.peers.by_link("site-a") is None and rb["delete_group"].called
    # a code made here can't be joined here
    async with client(a_app) as c:
        r = await c.post(
            "/api/replication/links/join",
            json={"name": "site-z", "code": code},
            headers=await admin(c),
        )
        assert r.status_code == 409


@respx.mock
async def test_lxd_refusing_the_link_takes_the_group_back(two):
    (a_app, a), _ = two
    ra = mock_side(LXD_A)
    ra["link"].mock(return_value=lxd_err("Failed creating link", 500))
    async with client(a_app) as c:
        r = await c.post("/api/replication/links", json={"name": "site-b"}, headers=await admin(c))
    assert r.status_code >= 400 and ra["delete_group"].called
    assert not ra["delete_link"].called  # it made no link: none is deleted
    assert a.replication.peers.by_link("site-b") is None
    ra["link"].mock(return_value=lxd_ok({"no": "secret"}))
    async with client(a_app) as c:
        r = await c.post("/api/replication/links", json={"name": "site-b"}, headers=await admin(c))
    assert r.status_code == 502


@respx.mock
async def test_unsigned_replayed_or_unlinked_requests_are_refused(two):
    code, ra, _ = await link_both(two)
    (a_app, a), (b_app, b) = two
    pb = b.replication.peers.by_link("site-a")
    async with client(a_app) as c:
        assert (await c.get("/api/replication/peer/inventory")).status_code == 401
        auth, _ = peers.sign_request(pb, "GET", "/api/replication/peer/inventory", b"", NOW)
        h = {"Authorization": auth}
        respx.get(f"{LXD_A}/1.0/projects").mock(return_value=lxd_ok([]))
        respx.get(f"{LXD_A}/1.0/storage-pools").mock(return_value=lxd_ok([]))
        assert (await c.get("/api/replication/peer/inventory", headers=h)).status_code == 200
        assert (await c.get("/api/replication/peer/inventory", headers=h)).status_code == 401
        stale, _ = peers.sign_request(pb, "GET", "/api/replication/peer/inventory", b"", NOW - 600)
        r = await c.get("/api/replication/peer/inventory", headers={"Authorization": stale})
        assert r.status_code == 401
    # unlinked on A: B's requests are refused from then on
    ra["get_link"].mock(return_value=lxd_ok({"used_by": []}))
    async with client(a_app) as c:
        r = await c.delete("/api/replication/links/site-b", headers=await admin(c))
        assert r.status_code == 200
    with pytest.raises(PeerError, match="refused"):
        await peers.call(
            pb,
            "GET",
            "/api/replication/peer/inventory",
            clock=lambda: NOW,
            transport=b.replication.transport,
        )


@respx.mock
async def test_unlinking_waits_for_what_uses_it(two):
    _, ra, _ = await link_both(two)
    (a_app, a), _ = two
    used = ra["get_link"].mock(return_value=lxd_ok({"used_by": ["/1.0/projects/web"]}))
    async with client(a_app) as c:
        h = await admin(c)
        r = await c.delete("/api/replication/links/site-b", headers=h)
        assert r.status_code == 409 and "stop protecting" in r.json()["detail"]
        used.mock(return_value=lxd_err("not found", 404))  # gone from LXD already
        assert (await c.delete("/api/replication/links/site-b", headers=h)).status_code == 200
    assert a.replication.peers.by_link("site-b") is None


@respx.mock
async def test_switched_off_the_peer_gets_nothing(two):
    await link_both(two)
    (a_app, a), (_, b) = two
    a.store.set_setting(KEY, False)
    with pytest.raises(PeerError, match="refused"):
        await peers.call(
            b.replication.peers.by_link("site-a"),
            "GET",
            "/api/replication/peer/inventory",
            clock=lambda: NOW,
            transport=b.replication.transport,
        )


def fake_peer(p: Pairing, status: int = 200, body: bytes = b"{}", sign: bool = True):
    """A peer app as an httpx transport: answers ``body``, signed with ``p``'s key."""

    def handler(request: httpx.Request) -> httpx.Response:
        f = peers.parse_auth(request.headers.get("authorization"))
        assert f is not None
        them = dataclasses.replace(p, role=peers.other(p.role))  # the peer answers
        headers = {"X-MCUI-Signature": peers.sign_answer(them, f["n"], body, NOW)} if sign else {}
        return httpx.Response(status, content=body, headers=headers)

    return httpx.MockTransport(handler)


async def test_what_the_client_wont_accept():
    p = pairing()

    async def call(transport, **kw):
        return await peers.call(p, "GET", "/x", clock=lambda: NOW, transport=transport, **kw)

    assert await call(fake_peer(p, body=b'{"a": 1}')) == {"a": 1}
    assert await call(fake_peer(p, body=b"")) == {}
    cases = {
        "isn't signed with the link's key": fake_peer(p, sign=False),
        r"refused the request \(HTTP 401\)": fake_peer(p, 401, sign=False),
        "isn't JSON": fake_peer(p, body=b"<html>"),
        "it said: nope": fake_peer(p, 409, b'{"detail": "nope"}'),
        "isn't an object": fake_peer(p, body=b"[1]"),
        "too large": fake_peer(p, body=b'"' + b"x" * (peers.MAX_ANSWER + 10) + b'"'),
    }
    for says, transport in cases.items():
        with pytest.raises(PeerError, match=says):
            await call(transport)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    with pytest.raises(PeerError, match="not reachable at https://mcui-b"):
        await call(httpx.MockTransport(down))
    with pytest.raises(PeerError, match="hasn't said where"):
        await peers.call(pairing(peer_url=""), "GET", "/x", clock=lambda: NOW)


@respx.mock
async def test_hello_checks_what_it_is_told(two):
    (a_app, a), (_, b) = two
    mock_side(LXD_A, TOKEN)
    async with client(a_app) as c:
        code = (
            await c.post("/api/replication/links", json={"name": "site-b"}, headers=await admin(c))
        ).json()["code"]
    data = peers.read_code(code)
    p = pairing(id=data["id"], secret=data["secret"], role="joiner", peer_url=URL_A)
    t = b.replication.transport
    for body, says in (
        ({"url": "http://b.example.org", "nonce": "ab" * 8}, "https"),
        ({"url": URL_B, "fp": "xyz", "nonce": "ab" * 8}, "64 hex"),
    ):
        with pytest.raises(PeerError, match=says):
            await peers.call(
                p, "POST", "/api/replication/peer/hello", body=body, clock=lambda: NOW, transport=t
            )
    hello = {"url": URL_B, "fp": "AB" * 32, "nonce": "ab" * 8}
    got = await peers.call(
        p, "POST", "/api/replication/peer/hello", body=hello, clock=lambda: NOW, transport=t
    )
    assert got["ok"] is True and got["link"] == "site-b" and peers.NONCE.fullmatch(got["nonce"])
    pa = a.replication.peers.by_link("site-b")
    assert pa.peer_fp == "ab" * 32 and pa.state == "active"
    assert pa.secret == peers.derive(data["secret"], "ab" * 8, got["nonce"])
    # once paired: no second hello, not even to change the pin (review)
    with pytest.raises(PeerError, match="used already"):
        await peers.call(
            dataclasses.replace(p, secret=pa.secret),
            "POST",
            "/api/replication/peer/hello",
            body={**hello, "fp": "cd" * 32},
            clock=lambda: NOW,
            transport=t,
        )
    assert a.replication.peers.by_link("site-b").peer_fp == "ab" * 32


@respx.mock
async def test_never_takes_over_or_deletes_what_it_didnt_make(two):
    """Live (2026-12-13): a link of that name left in LXD was deleted when the app's own
    create failed. Now it refuses first, on either side."""
    (a_app, _), (b_app, _) = two
    ra, rb = mock_side(LXD_A, TOKEN), mock_side(LXD_B)
    ra["get_link"].mock(return_value=lxd_ok({"name": "site-b", "used_by": ["/1.0/projects/x"]}))
    async with client(a_app) as c:
        r = await c.post("/api/replication/links", json={"name": "site-b"}, headers=await admin(c))
    assert r.status_code == 409 and "cluster link named site-b already" in r.json()["detail"]
    ra["get_link"].mock(return_value=lxd_err("not found", 404))
    ra["get_group"].mock(return_value=lxd_ok({"name": "mcui-dr-site-b"}))
    async with client(a_app) as c:
        r = await c.post("/api/replication/links", json={"name": "site-b"}, headers=await admin(c))
    assert r.status_code == 409 and "group mcui-dr-site-b already" in r.json()["detail"]
    for route in ("groups", "link", "delete_link", "delete_group"):
        assert not ra[route].called, route
    # B: the same before it says hello
    ra["get_group"].mock(return_value=lxd_err("not found", 404))
    async with client(a_app) as c:
        code = (
            await c.post("/api/replication/links", json={"name": "site-b"}, headers=await admin(c))
        ).json()["code"]
    rb["get_link"].mock(return_value=lxd_ok({"name": "site-a"}))
    async with client(b_app) as c:
        r = await c.post(
            "/api/replication/links/join",
            json={"name": "site-a", "code": code},
            headers=await admin(c),
        )
    assert r.status_code == 409 and not rb["delete_link"].called and not rb["link"].called


def self_signed_peer(p: Pairing, claims: str, seen: list[str]):
    """A peer whose certificate the CAs refuse (the first try of each call fails as a
    self-signed one would), answering inventory {} and whoami with ``claims``."""
    state = {"first": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["first"]:
            state["first"] = False
            raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] self-signed certificate")
        seen.append(request.url.path)
        f = peers.parse_auth(request.headers.get("authorization"))
        body = json.dumps({"fp": claims} if request.url.path.endswith("whoami") else {}).encode()
        them = dataclasses.replace(p, role=peers.other(p.role))
        sig = peers.sign_answer(them, f["n"], body, NOW)
        return httpx.Response(200, content=body, headers={"X-MCUI-Signature": sig})

    return httpx.MockTransport(handler)


async def test_pinned_certificates(monkeypatch):
    presented = ["ab" * 32]
    monkeypatch.setattr(peers, "presented_fp", lambda r: presented[0])
    repinned: list[str] = []

    async def call(pin: str, claims: str, seen: list[str]):
        p = pairing(peer_fp=pin)
        return await peers.call(
            p,
            "GET",
            "/x",
            clock=lambda: NOW,
            repin=repinned.append,
            transport=self_signed_peer(p, claims, seen),
        )

    with pytest.raises(PeerError, match="none was pinned"):
        await call("", "", [])
    assert await call("ab" * 32, "", []) == {}  # the pinned one
    # renewed: it vouches for the new one, signed, over it: re-pinned, and on we go
    presented[0] = "cd" * 32
    seen: list[str] = []
    assert await call("ab" * 32, "cd" * 32, seen) == {}
    # (the first /x went before the change was seen: a signed GET, useless to anyone else)
    assert repinned == ["cd" * 32] and seen == ["/x", "/api/replication/peer/whoami", "/x"]
    # a stranger's certificate: the real peer (relayed) vouches for its own, not this one
    with pytest.raises(PeerError, match="can't vouch"):
        await call("ab" * 32, "ef" * 32, [])
    assert repinned == ["cd" * 32]
