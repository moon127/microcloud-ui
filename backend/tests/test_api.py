import ssl
import time
from types import SimpleNamespace

import httpx
import pytest
import respx

from mcui.api.deps import COOKIE, CSRF_HEADER
from mcui.config import Settings
from mcui.lxd.client import LXDClient
from mcui.main import create_app
from mcui.services import build_services
from tests.conftest import EP1, EP2, fast_store, fixture_json, fixture_text, lxd_err, lxd_ok


def client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def lxd_pair():
    ctx = ssl.create_default_context()
    return LXDClient([EP1, EP2], verify=ctx), LXDClient([EP1, EP2], verify=ctx)


@pytest.fixture
def services(tmp_path):
    store = fast_store()
    store.add_user("admin", "adminpw", "admin")
    store.add_user("viewer", "viewerpw", "viewer")
    settings = Settings(server={"data_dir": str(tmp_path), "secure_cookies": False})
    return build_services(settings, store=store, clients=lxd_pair())


@pytest.fixture
def app(services):
    return create_app(services=services, static_dir=None)


async def login(c: httpx.AsyncClient, user: str, pw: str) -> str:
    r = await c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return r.json()["csrf"]


async def test_login_me_logout(app, services):
    async with client(app) as c:
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
        assert r.json()["user"] == {
            "username": "admin",
            "role": "admin",
            "grants": {},
            "host_devices": [],
            "break_glass": True,
            "two_factor": False,
            "provider": None,
        }
        cookie = r.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Secure" not in cookie
        csrf = r.json()["csrf"]
        me = await c.get("/api/auth/me")
        assert me.json() == {
            "user": {
                "username": "admin",
                "role": "admin",
                "grants": {},
                "host_devices": [],
                "break_glass": True,
                "two_factor": False,
                "provider": None,
            },
            "csrf": csrf,
            "needs_2fa": False,
        }
        assert (await c.post("/api/auth/logout")).status_code == 403  # no CSRF header
        r = await c.post("/api/auth/logout", headers={CSRF_HEADER: csrf})
        assert r.status_code == 204
        assert (await c.get("/api/auth/me")).status_code == 401
    actions = [(e["username"], e["action"]) for e in services.store.audit_entries()]
    assert actions == [("admin", "auth.logout"), ("admin", "auth.login")]


async def test_secure_cookie_flag(tmp_path):
    store = fast_store()
    store.add_user("a", "b")
    svc = build_services(Settings(server={"data_dir": str(tmp_path)}), store=store)
    async with client(create_app(services=svc, static_dir=None)) as c:
        r = await c.post("/api/auth/login", json={"username": "a", "password": "b"})
    assert "Secure" in r.headers["set-cookie"]


async def test_bad_login_is_audited(app, services):
    async with client(app) as c:
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "nope"})
        assert r.status_code == 401
        assert (await c.post("/api/auth/login", json={"username": ""})).status_code == 422
    (e,) = services.store.audit_entries()
    assert e["action"] == "auth.login" and e["ok"] is False and e["username"] == "admin"


async def test_unknown_cookie_is_401(app):
    async with client(app) as c:
        c.cookies.set(COOKIE, "forged")
        assert (await c.get("/api/auth/me")).status_code == 401


async def test_viewer_cannot_admin(app):
    async with client(app) as c:
        csrf = await login(c, "viewer", "viewerpw")
        assert (await c.get("/api/users")).status_code == 403
        r = await c.post(
            "/api/users", json={"username": "x", "password": "y"}, headers={CSRF_HEADER: csrf}
        )
        assert r.status_code == 403
        assert (await c.get("/api/audit")).status_code == 200  # viewers read everything


async def test_user_management(app, services):
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post("/api/users", json={"username": "carol", "password": "pw"}, headers=h)
        assert r.status_code == 201 and r.json() == {
            "username": "carol",
            "role": "viewer",
            "grants": {},
            "host_devices": [],
            "break_glass": False,
            "two_factor": False,
            "provider": None,
        }
        dup = await c.post("/api/users", json={"username": "carol", "password": "pw"}, headers=h)
        assert dup.status_code == 409
        # setting someone's password asks for the admin's own again (D99)
        change = {"role": "admin", "password": "new"}
        r = await c.patch("/api/users/carol", json=change, headers=h)
        assert r.status_code == 403 and "your password" in r.text
        change["confirm_password"] = "adminpw"  # noqa: S105
        r = await c.patch("/api/users/carol", json=change, headers=h)
        assert r.json()["role"] == "admin"
        assert services.store.authenticate("carol", "new") is not None
        r = await c.patch("/api/users/carol", json={"role": "admin"}, headers=h)
        assert r.status_code == 200  # no-op change
        assert (await c.patch("/api/users/nobody", json={}, headers=h)).status_code == 404
        users = (await c.get("/api/users")).json()
        assert {u["username"] for u in users} == {"admin", "viewer", "carol"}
        assert (await c.delete("/api/users/carol", headers=h)).status_code == 204
        audit = (await c.get("/api/audit", params={"limit": 2})).json()
    assert [e["action"] for e in audit] == ["user.delete", "user.update"]
    assert audit[1]["detail"] is None and audit[1]["target"] == "carol"  # the no-op update


@respx.mock
async def test_project_grants(app, services):
    """Project users and their grants (D81). Operator and admin only on restricted projects:
    LXD then refuses the routes to the host even to our admin certificate."""
    respx.get(f"{EP1}/1.0/projects/web").mock(
        return_value=lxd_ok({"name": "web", "config": {"restricted": "true"}})
    )
    respx.get(f"{EP1}/1.0/projects/open").mock(return_value=lxd_ok({"name": "open", "config": {}}))
    respx.get(f"{EP1}/1.0/projects/gone").mock(return_value=lxd_err("Project not found", 404))
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post(
            "/api/users", json={"username": "pat", "password": "pw", "role": "project"}, headers=h
        )
        assert r.json()["role"] == "project" and r.json()["grants"] == {}
        put = lambda u, p, role: c.put(f"/api/users/{u}/grants/{p}", json={"role": role}, headers=h)  # noqa: E731
        r = await put("pat", "web", "operator")
        assert r.status_code == 200 and r.json()["grants"] == {"web": "operator"}
        r = await put("pat", "open", "admin")
        assert r.status_code == 409 and "isn't restricted" in r.text
        r = await put("pat", "open", "viewer")  # a viewer grant is fine anywhere
        assert r.json()["grants"] == {"open": "viewer", "web": "operator"}
        assert (await put("pat", "gone", "admin")).status_code == 404
        assert (await put("viewer", "web", "viewer")).status_code == 409  # has a global role
        assert (await put("nobody", "web", "viewer")).status_code == 404
        assert (await put("pat", "web", "owner")).status_code == 422
        assert (await put("pat", "../x", "viewer")).status_code in (404, 422)
        r = await c.delete("/api/users/pat/grants/open", headers=h)
        assert r.json()["grants"] == {"web": "operator"}
        assert (await c.delete("/api/users/pat/grants/open", headers=h)).status_code == 404
        users = {u["username"]: u for u in (await c.get("/api/users")).json()}
        assert users["pat"]["grants"] == {"web": "operator"}
        # the host-devices right (D86): admin grants only
        host = {"role": "operator", "host_devices": True}
        r = await c.put("/api/users/pat/grants/web", json=host, headers=h)
        assert r.status_code == 409 and "only an admin grant" in r.text
        r = await c.put("/api/users/pat/grants/web", json={**host, "role": "admin"}, headers=h)
        assert r.json()["host_devices"] == ["web"]
        assert services.store.audit_entries(limit=1)[0]["detail"]["host_devices"] is True
        r = await put("pat", "web", "admin")  # a grant set again without it loses it
        assert r.json()["host_devices"] == []
        await put("pat", "web", "operator")
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        r = await c.put("/api/users/pat/grants/web", json={"role": "admin"}, headers=h)
        assert r.status_code == 403
    actions = [e["action"] for e in services.store.audit_entries(limit=10)]
    assert "user.grant" in actions and "user.revoke" in actions


@respx.mock
async def test_create_a_user_with_grants(app, services):
    """D115 U3.15: a project user and their first projects in one request; every grant is
    checked first, so a refused one creates nothing."""
    respx.get(f"{EP1}/1.0/projects/web").mock(
        return_value=lxd_ok({"name": "web", "config": {"restricted": "true"}})
    )
    respx.get(f"{EP1}/1.0/projects/open").mock(return_value=lxd_ok({"name": "open", "config": {}}))
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        new = {"username": "sam", "password": "pw", "role": "project"}
        r = await c.post(
            "/api/users",
            json={**new, "grants": {"web": {"role": "admin"}, "open": {"role": "admin"}}},
            headers=h,
        )
        assert r.status_code == 409 and "isn't restricted" in r.text
        assert services.store.get_user("sam") is None
        r = await c.post(
            "/api/users",
            json={**new, "role": "viewer", "grants": {"web": {"role": "viewer"}}},
            headers=h,
        )
        assert r.status_code == 409 and services.store.get_user("sam") is None
        r = await c.post(
            "/api/users",
            json={
                **new,
                "grants": {
                    "web": {"role": "admin", "host_devices": True},
                    "open": {"role": "viewer"},
                },
            },
            headers=h,
        )
        assert r.status_code == 201
        assert r.json()["grants"] == {"open": "viewer", "web": "admin"}
        assert r.json()["host_devices"] == ["web"]
        actions = [e["action"] for e in services.store.audit_entries(limit=3)]
        assert actions.count("user.grant") == 2 and "user.create" in actions
        # the rest refused before anything is made (review)
        respx.get(f"{EP1}/1.0/projects/gone").mock(return_value=lxd_err("Project not found", 404))
        for grants, code in (
            ({"gone": {"role": "viewer"}}, 404),
            ({"web": {"role": "operator", "host_devices": True}}, 409),
            ({"../x": {"role": "viewer"}}, 422),
            ({f"p{i}": {"role": "viewer"} for i in range(65)}, 422),
        ):
            r = await c.post(
                "/api/users", json={**new, "username": "kim", "grants": grants}, headers=h
            )
            assert r.status_code == code, grants
            assert services.store.get_user("kim") is None
        # an existing name: refused, and its grants untouched
        r = await c.post(
            "/api/users", json={**new, "grants": {"open": {"role": "viewer"}}}, headers=h
        )
        assert r.status_code == 409
        assert services.store.get_user("sam").grants == {"open": "viewer", "web": "admin"}


async def test_a_user_and_grants_are_one_transaction(services, monkeypatch):
    """A grant failing after the user is inserted leaves no user (review)."""
    store = services.store
    calls = {"n": 0}
    real = store.set_grant

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("disk full")
        return real(*a, **k)

    monkeypatch.setattr(store, "set_grant", flaky)
    with pytest.raises(RuntimeError):
        store.add_user_with_grants(
            "sam", "pw", "project", {"a": ("viewer", False), "b": ("viewer", False)}
        )
    assert store.get_user("sam") is None
    # and works when nothing fails
    monkeypatch.setattr(store, "set_grant", real)
    user = store.add_user_with_grants("sam", "pw", "project", {"a": ("admin", True)})
    assert user.grants == {"a": "admin"} and user.host_devices == frozenset({"a"})


async def test_users_without_lxd(tmp_path):
    """A user alone needs no LXD: only grants are checked against it (review)."""
    from mcui.config import Settings
    from mcui.services import build_services
    from tests.conftest import fast_store

    store = fast_store()
    store.add_user("admin", "adminpw", "admin")
    settings = Settings(server={"data_dir": str(tmp_path), "secure_cookies": False})
    app = create_app(services=build_services(settings, store=store, clients=None), static_dir=None)
    assert app.state.services.lxd is None
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        new = {"username": "sam", "password": "pw", "role": "project"}
        assert (await c.post("/api/users", json=new, headers=h)).status_code == 201
        r = await c.post(
            "/api/users",
            json={**new, "username": "kim", "grants": {"web": {"role": "viewer"}}},
            headers=h,
        )
        assert r.status_code == 503 and store.get_user("kim") is None


async def test_project_user_signs_in(app, services):
    """A project user signs in and learns their grants (D81); what they may see and do is
    tested in test_policy.py."""
    services.store.add_user("pat", "patpw", "project")
    services.store.set_grant("pat", "web", "operator")
    async with client(app) as c:
        await login(c, "pat", "patpw")
        me = (await c.get("/api/auth/me")).json()["user"]
        assert me == {
            "username": "pat",
            "role": "project",
            "grants": {"web": "operator"},
            "host_devices": [],
            "break_glass": False,
            "two_factor": False,
            "provider": None,
        }


async def test_last_admin_protected(app):
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        assert (await c.delete("/api/users/admin", headers=h)).status_code == 409
        r = await c.patch("/api/users/admin", json={"role": "viewer"}, headers=h)
        assert r.status_code == 409
        assert (await c.delete("/api/users/nobody", headers=h)).status_code == 404


async def test_lxd_routes_need_login(app):
    async with client(app) as c:
        for path in ("/api/server", "/api/cluster/members", "/api/metrics/live"):
            assert (await c.get(path)).status_code == 401


@respx.mock
async def test_server_and_members(app):
    respx.get(f"{EP1}/1.0").mock(return_value=lxd_ok(fixture_json("server_clustered.json")))
    respx.get(f"{EP1}/1.0/cluster/members", params={"recursion": "1"}).mock(
        return_value=lxd_ok(fixture_json("cluster_members.json"))
    )
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        server = (await c.get("/api/server")).json()
        assert server["version"] == "5.21.8" and server["endpoint"] == EP1
        assert server["features"]["metrics"] is True
        ms = (await c.get("/api/cluster/members")).json()
        assert [m["name"] for m in ms] == ["m1", "m2"]


@respx.mock
async def test_live_metrics(app):
    respx.get(f"{EP1}/1.0").mock(return_value=lxd_ok(fixture_json("server_clustered.json")))
    respx.get(f"{EP1}/1.0/cluster/members", params={"recursion": "1"}).mock(
        return_value=lxd_ok(fixture_json("cluster_members.json"))
    )
    respx.get("https://192.0.2.1:8443/1.0/metrics").mock(
        return_value=httpx.Response(200, text=fixture_text("metrics_m1_t0.txt"))
    )
    respx.get("https://192.0.2.2:8443/1.0/metrics").mock(return_value=httpx.Response(403))
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        body = (await c.get("/api/metrics/live")).json()
    assert {i["name"] for i in body["instances"]} == {"c1", "v1"}
    assert [m["scrape"]["ok"] for m in body["members"]] == [True, False]


@respx.mock
async def test_lxd_errors_mapped(app):
    respx.get(f"{EP1}/1.0").mock(return_value=lxd_err("Forbidden", 403))
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        r = await c.get("/api/server")
        assert r.status_code == 502 and r.json() == {"detail": "LXD: Forbidden"}
        respx.get(f"{EP1}/1.0").mock(side_effect=httpx.ConnectError("down"))
        respx.get(f"{EP2}/1.0").mock(side_effect=httpx.ConnectError("down"))
        r = await c.get("/api/server")
        assert r.status_code == 503 and "no LXD endpoint reachable" in r.json()["detail"]


async def test_not_configured(tmp_path):
    store = fast_store()
    store.add_user("v", "pw")
    svc = build_services(
        Settings(server={"data_dir": str(tmp_path), "secure_cookies": False}), store=store
    )
    async with client(create_app(services=svc, static_dir=None)) as c:
        assert (await c.get("/api/health")).json()["lxd_configured"] is False
        await login(c, "v", "pw")
        for path in ("/api/server", "/api/metrics/live"):
            r = await c.get(path)
            assert r.status_code == 503 and r.json()["detail"] == "LXD is not configured"


@respx.mock
async def test_member_resources_and_instances(app):
    respx.get(f"{EP1}/1.0").mock(return_value=lxd_ok(fixture_json("server_clustered.json")))
    respx.get(f"{EP1}/1.0/cluster/members", params={"recursion": "1"}).mock(
        return_value=lxd_ok(fixture_json("cluster_members.json"))
    )
    respx.get(f"{EP1}/1.0/resources", params={"target": "m2"}).mock(
        return_value=lxd_ok({"cpu": {"total": 8}})
    )
    insts = [
        {"name": "b", "project": "p", "type": "container", "status": "Running", "location": "m1"},
        {"name": "a", "project": "p", "type": "virtual-machine", "status": "Stopped"},
    ]
    respx.get(f"{EP1}/1.0/instances").mock(return_value=lxd_ok(insts))
    respx.get(f"{EP1}/1.0/instances/b").mock(return_value=lxd_ok(insts[0]))
    respx.get(f"{EP1}/1.0/instances/zzz").mock(return_value=lxd_err("Instance not found", 404))
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        assert (await c.get("/api/cluster/members/m2/resources")).json() == {"cpu": {"total": 8}}
        assert (await c.get("/api/cluster/members/nope/resources")).status_code == 404
        # a standalone server: asked without target, which LXD refuses there (D91 review)
        info = fixture_json("server_clustered.json")
        info["environment"] = {**info["environment"], "server_clustered": False}
        respx.get(f"{EP1}/1.0").mock(return_value=lxd_ok(info))
        bare = respx.get(f"{EP1}/1.0/resources", params={}).mock(
            return_value=lxd_ok({"cpu": {"total": 4}})
        )
        name = info["environment"]["server_name"]
        assert (await c.get(f"/api/cluster/members/{name}/resources")).json()["cpu"]["total"] == 4
        assert "target" not in str(bare.calls.last.request.url)
        listed = (await c.get("/api/instances")).json()
        assert [i["name"] for i in listed] == ["a", "b"]
        assert (await c.get("/api/instances/p/b")).json()["location"] == "m1"
        assert (await c.get("/api/instances/p/zzz")).status_code == 404  # LXD said so


async def test_instances_not_configured(tmp_path):
    store = fast_store()
    store.add_user("v", "pw")
    svc = build_services(
        Settings(server={"data_dir": str(tmp_path), "secure_cookies": False}), store=store
    )
    async with client(create_app(services=svc, static_dir=None)) as c:
        await login(c, "v", "pw")
        assert (await c.get("/api/instances")).status_code == 503


@respx.mock
async def test_storage_pools(app):
    respx.get(f"{EP1}/1.0/storage-pools").mock(
        return_value=lxd_ok(
            [
                {
                    "name": "remote",
                    "driver": "ceph",
                    "status": "Created",
                    "used_by": ["/1.0/instances/a"],
                    "locations": ["m1"],
                    "config": {"ceph.osd.pool_name": "lxd"},
                },
                {"name": "x"},
            ]
        )
    )
    empty = {"config": {}, "used_by": 0, "locations": [], "space": {}}
    # each member's space, from the collector's last reading (D115 U2.9)
    app.state.services.collector = SimpleNamespace(
        state_last={
            "m1": (
                time.time(),
                {"storage_pools": {"remote": {"space": {"used": 30, "total": 100}}}},
            ),
            "m2": (time.time(), {"storage_pools": {"remote": {"space": {"used": 30, "total": 0}}}}),
            # offline for an hour: its last reading isn't shown (review)
            "m3": (
                time.time() - 3600,
                {"storage_pools": {"remote": {"space": {"used": 9, "total": 9}}}},
            ),
        }
    )
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        assert (await c.get("/api/storage-pools")).json() == [
            {
                "name": "remote",
                "driver": "ceph",
                "status": "Created",
                "description": "",
                "config": {"ceph.osd.pool_name": "lxd"},
                "used_by": 1,
                "locations": ["m1"],
                "space": {"m1": {"used": 30, "total": 100}},
            },
            {"name": "x", "driver": "", "status": "", "description": "", **empty},
        ]


async def test_security_headers(app):
    """CSP, no framing, nosniff, referrer policy; HSTS only over https (D88)."""
    async with client(app) as c:
        for url in ("/api/health", "/api/auth/me"):
            r = await c.get(url, headers={"host": "mcui.example:8843"})
            csp = r.headers["content-security-policy"]
            assert "script-src 'self';" in csp and "frame-ancestors 'none'" in csp
            assert "connect-src 'self' wss://mcui.example:8843 ws://mcui.example:8843" in csp
            assert r.headers["x-content-type-options"] == "nosniff"
            assert r.headers["x-frame-options"] == "DENY"
            assert r.headers["referrer-policy"] == "same-origin"
            assert "strict-transport-security" not in r.headers
    import httpx

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as c:
        r = await c.get("/api/health")
        assert r.headers["strict-transport-security"] == "max-age=31536000"


def test_security_headers_without_a_host():
    from starlette.requests import Request

    from mcui.main import security_headers_for

    req = Request({"type": "http", "scheme": "http", "headers": [], "path": "/", "server": None})
    assert "connect-src 'self';" in security_headers_for(req)["Content-Security-Policy"]
