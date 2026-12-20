"""Every route declares exactly one access policy (D81, Phase 6). A route added without
one fails here, so nothing ships unchecked."""

import pytest
import respx
from fastapi.routing import APIRoute, APIWebSocketRoute

from mcui import experimental
from mcui.auth.policy import Scope, allowed
from mcui.auth.store import User
from mcui.config import Settings
from mcui.lxd.client import LXDClient, LXDError
from mcui.lxd.projects import is_restricted
from mcui.main import create_app
from mcui.services import build_services
from tests.conftest import EP1, fast_store, lxd_err, lxd_ok
from tests.test_api import CSRF_HEADER, client, login, lxd_pair
from tests.test_api_ops import async_resp

# no session at all
PUBLIC = {
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/login/second"),  # a ticket from the right password (D99)
    ("POST", "/api/auth/login/key"),
    # OIDC sign-in (D98): the buttons, and the flow's two ends (bound to the browser)
    ("GET", "/api/auth/providers"),
    ("GET", "/api/auth/setup"),  # first run: no account yet (D115), a boolean
    ("GET", "/api/auth/oidc/{provider_id}/start"),
    ("GET", "/api/auth/oidc/callback/{slug}"),
    ("GET", "/api/health"),
}
# the paired microcloud-ui's routes (D114, R2): signed with the pairing's key, no session
PEER = {
    ("POST", "/api/replication/peer/hello"),
    ("GET", "/api/replication/peer/whoami"),
    ("GET", "/api/replication/peer/inventory"),
}
# only "signed in": about the user themselves, or what every page and the create wizard
# need and holds no project data (server features, pool names and free space, image
# servers and their catalogues)
SESSION_ONLY = {
    ("GET", "/api/auth/me"),
    ("POST", "/api/auth/logout"),
    ("GET", "/api/server"),
    ("GET", "/api/storage-pools"),
    ("GET", "/api/images/remote/{remote}"),
    ("GET", "/api/image-registries"),
    # the alert rules' names and descriptions, for a channel's rule picker (D115 U3.16)
    ("GET", "/api/alerts/rules"),
    # a user's own two-factor and password (D99)
    ("GET", "/api/auth/2fa"),
    ("POST", "/api/auth/2fa/setup"),
    ("POST", "/api/auth/2fa/confirm"),
    ("POST", "/api/auth/2fa/recovery-codes"),
    ("POST", "/api/auth/2fa/remove"),
    ("POST", "/api/auth/password"),
    ("POST", "/api/auth/2fa/keys/options"),
    ("POST", "/api/auth/2fa/totp/remove"),
    ("POST", "/api/auth/2fa/keys"),
    ("POST", "/api/auth/2fa/keys/assert"),
    ("POST", "/api/auth/2fa/keys/{key_id}/remove"),
    # finishing an email sign-in: checked against who started it and their rights (D96)
    ("POST", "/api/notify/oauth/finish"),
}


def _policies(dependant) -> set[str]:
    found = set()
    for d in dependant.dependencies:
        p = getattr(d.call, "POLICY", None)
        if p:
            found.add(p)
        found |= _policies(d)
    return found


def _flat(rs):
    """FastAPI 0.16x keeps included routers wrapped; their routes carry the full path (our
    routers set their own prefix) and every dependency (Kubernetes is included with its
    on-or-off check, which declares no policy: D105)."""
    for r in rs:
        inner = getattr(r, "original_router", None)
        if inner is not None:
            yield from _flat(inner.routes)
        else:
            yield r


def routes(tmp_path):
    # every experimental feature on: their routes need a policy like the rest (D101 review)
    settings = Settings(
        server={"data_dir": str(tmp_path), "secure_cookies": False},
        # (Kubernetes' routes are always mounted, answering when it's on: D105)
        experimental={"features": list(experimental.FEATURES)},
    )
    app = create_app(
        services=build_services(settings, store=fast_store(), clients=lxd_pair()), static_dir=None
    )
    out = {}
    for r in _flat(app.routes):
        if isinstance(r, APIRoute):
            for m in r.methods - {"HEAD"}:
                out[(m, r.path)] = _policies(r.dependant)
        elif isinstance(r, APIWebSocketRoute):
            ep = getattr(r.endpoint, "POLICY", None)
            out[("WS", r.path)] = {ep} if ep else set()
    return out


def test_every_route_declares_one_policy(tmp_path):
    found = routes(tmp_path)
    assert len(found) >= 135
    problems = []
    for key, pols in sorted(found.items()):
        if key in PUBLIC:
            if pols:
                problems.append(f"{key}: public but has {sorted(pols)}")
            continue
        own = pols - {"session"}
        if key in SESSION_ONLY:
            if own or "session" not in pols:
                problems.append(f"{key}: should be session-only, has {sorted(pols)}")
        elif len(own) != 1:
            problems.append(f"{key}: {sorted(own) or 'no policy'}")
        elif (own == {"peer"}) != (key in PEER):
            problems.append(f"{key}: the paired app's policy only on its own routes, {own}")
    assert problems == [], "\n".join(problems)


# --- enforcement for a project user (D81) ---------------------------------------------


INST = f"{EP1}/1.0/instances"


def test_roles_and_grants():
    admin, viewer = User(1, "a", "admin"), User(2, "v", "viewer")
    pat = User(3, "p", "project", {"web": "operator", "lab": "viewer"})
    assert allowed(admin, "any", "manage") and allowed(viewer, "any", "read")
    assert not allowed(viewer, "any", "operate")
    assert allowed(pat, "web", "operate") and not allowed(pat, "web", "manage")
    assert allowed(pat, "lab", "read") and not allowed(pat, "lab", "operate")
    assert not allowed(pat, "other", "read")
    assert Scope.of(viewer).sees("x") and Scope.of(pat).projects == {"web", "lab"}
    assert not Scope.of(pat).sees("other")


@pytest.fixture
def scoped(tmp_path):
    """The app with pat: operator in the restricted project web, viewer in lab."""
    from mcui.config import Settings
    from mcui.main import create_app
    from mcui.services import build_services
    from tests.conftest import fast_store
    from tests.test_api import lxd_pair

    store = fast_store()
    store.add_user("pat", "patpw", "project")
    store.set_grant("pat", "web", "operator")
    store.set_grant("pat", "lab", "viewer")
    store.set_grant("pat", "old", "operator")  # a project since deleted in LXD
    settings = Settings(server={"data_dir": str(tmp_path), "secure_cookies": False})
    app = create_app(
        services=build_services(settings, store=store, clients=lxd_pair()), static_dir=None
    )
    return app


@respx.mock
async def test_project_user_rights(scoped):
    respx.get(f"{INST}/c1", params={"project": "web", "recursion": "1"}).mock(
        return_value=lxd_ok({"name": "c1"})
    )
    project = respx.get(f"{EP1}/1.0/projects/web").mock(
        return_value=lxd_ok({"config": {"restricted": "true"}})
    )
    state = respx.put(f"{INST}/c1/state").mock(return_value=async_resp())
    async with client(scoped) as c:
        h = {CSRF_HEADER: await login(c, "pat", "patpw")}
        assert (await c.get("/api/instances/web/c1")).json() == {"name": "c1"}
        # another project: not found, not "forbidden", so its existence isn't revealed
        r = await c.get("/api/instances/other/c1")
        assert r.status_code == 404 and r.json() == {"detail": "not found"}
        # a project they can see, but without the right
        r = await c.put("/api/instances/lab/c1/state", json={"action": "start"}, headers=h)
        assert r.status_code == 403 and "operate right in lab" in r.text
        r = await c.put("/api/instances/web/c1/state", json={"action": "start"}, headers=h)
        assert r.status_code == 200 and state.called
        await c.put("/api/instances/web/c1/state", json={"action": "stop"}, headers=h)
        assert project.call_count == 1  # the restricted check is cached
        r = await c.delete("/api/instances/web/c1", headers=h)
        assert r.status_code == 403 and "manage right in web" in r.text
        # creating: the project is in the body
        new = {"name": "c2", "image": {"alias": "a"}, "project": "other"}
        assert (await c.post("/api/instances", json=new, headers=h)).status_code == 404
        r = await c.post("/api/instances", json={**new, "project": "web"}, headers=h)
        assert r.status_code == 403
        # cluster-wide pages need a cluster role
        assert (await c.get("/api/ceph")).status_code == 403


@respx.mock
async def test_unrestricted_project_turns_read_only(scoped):
    respx.get(f"{EP1}/1.0/projects/web").mock(return_value=lxd_ok({"config": {}}))
    respx.get(f"{EP1}/1.0/projects/old").mock(return_value=lxd_err("Project not found", 404))
    async with client(scoped) as c:
        h = {CSRF_HEADER: await login(c, "pat", "patpw")}
        r = await c.put("/api/instances/web/c1/state", json={"action": "start"}, headers=h)
        assert r.status_code == 403 and "no longer restricted" in r.text
        r = await c.put("/api/instances/old/c1/state", json={"action": "start"}, headers=h)
        assert r.status_code == 403  # a vanished project grants nothing beyond read


@respx.mock
async def test_restricted_but_low_level_allowed_is_read_only(scoped):
    """raw.qemu and the like reach the host, restricted or not (D81; D102 review)."""
    for key in ("restricted.virtual-machines.lowlevel", "restricted.containers.lowlevel"):
        respx.get(f"{EP1}/1.0/projects/web").mock(
            return_value=lxd_ok({"config": {"restricted": "true", key: "allow"}})
        )
        async with client(scoped) as c:
            h = {CSRF_HEADER: await login(c, "pat", "patpw")}
            r = await c.put("/api/instances/web/c1/state", json={"action": "start"}, headers=h)
            assert r.status_code == 403 and "low-level instance options" in r.text, key
        scoped.state.restricted_cache.clear()


@respx.mock
async def test_is_restricted_passes_other_errors_on():
    import ssl

    respx.get(f"{EP1}/1.0/projects/web").mock(return_value=lxd_err("boom", 500))
    lxd = LXDClient([EP1], verify=ssl.create_default_context())
    with pytest.raises(LXDError):
        await is_restricted(lxd, "web")
    await lxd.aclose()


# --- what a project user sees (Phase 6b) ----------------------------------------------

INSTANCES = [
    {"name": n, "project": p, "status": "Running", "location": "m1"}
    for n, p in (("a", "web"), ("b", "lab"), ("x", "other"))
]


@respx.mock
async def test_lists_are_filtered(scoped):
    respx.get(f"{EP1}/1.0/instances", params={"recursion": "2", "all-projects": "true"}).mock(
        return_value=lxd_ok(INSTANCES)
    )
    respx.get(f"{EP1}/1.0/profiles", params={"recursion": "1", "project": "web"}).mock(
        return_value=lxd_ok([{"name": "default", "description": "", "config": {}, "devices": {}}])
    )
    respx.get(f"{EP1}/1.0/projects", params={"recursion": "1"}).mock(
        return_value=lxd_ok([{"name": p} for p in ("default", "web", "lab", "other")])
    )
    # as on LXD 6.10: no project field; the object's URL names it (no ?project= is default)
    respx.get(f"{EP1}/1.0/network-allocations", params={"all-projects": "true"}).mock(
        return_value=lxd_ok(
            [
                {"addresses": "10.0.0.2/32", "used_by": "/1.0/instances/a?project=web"},
                {"addresses": "10.0.0.9/32", "used_by": "/1.0/instances/x?project=other"},
                {"addresses": "10.0.0.1/24", "used_by": "/1.0/networks/shared"},
            ]
        )
    )
    respx.get(f"{EP1}/1.0/networks/shared/leases", params={"project": "web"}).mock(
        return_value=lxd_ok(
            [{"hostname": "a", "project": "web"}, {"hostname": "x", "project": "other"}]
        )
    )
    async with client(scoped) as c:
        await login(c, "pat", "patpw")
        assert {i["name"] for i in (await c.get("/api/instances")).json()} == {"a", "b"}
        assert (await c.get("/api/profiles", params={"project": "web"})).status_code == 200
        for path in (
            "/api/profiles",
            "/api/images",
            "/api/networks",
            "/api/volumes",
            "/api/network-acls",
            "/api/placement-groups",
        ):
            r = await c.get(path, params={"project": "other"})
            assert r.status_code == 404, path
        r = await c.get("/api/networks", params={"project": "web", "target": "m1"})
        assert r.status_code == 403  # the host's own interfaces
        assert [p["name"] for p in (await c.get("/api/projects")).json()] == ["web", "lab"]
        allocs = (await c.get("/api/network-allocations")).json()
        assert [a["used_by"] for a in allocs] == ["/1.0/instances/a?project=web"]
        assert (
            await c.get("/api/network-allocations", params={"project": "other"})
        ).status_code == 404
        leases = (await c.get("/api/networks/web/shared/leases")).json()
        assert [x["hostname"] for x in leases] == ["a"]


@respx.mock
async def test_operations_are_filtered(scoped):
    # as LXD reports them: no project field. LXD 6 names the object in
    # metadata.entity_url, 5.21 in resources; cluster-wide ones name none
    ops = {
        "running": [
            {
                "id": "w",
                "created_at": "3",
                "metadata": {"entity_url": "/1.0/instances/a?project=web"},
            },
            {
                "id": "b",
                "created_at": "2",
                "resources": {"instances": ["/1.0/instances/b?project=lab"]},
            },
            {"id": "o", "created_at": "1", "metadata": {"entity_url": "/1.0/projects/other"}},
            {"id": "c", "created_at": "0", "metadata": {}, "resources": {}},
        ]
    }
    respx.get(f"{EP1}/1.0/operations", params={"recursion": "2", "all-projects": "true"}).mock(
        return_value=lxd_ok(ops)
    )
    respx.get(f"{EP1}/1.0/operations/w").mock(return_value=lxd_ok(ops["running"][0]))
    respx.get(f"{EP1}/1.0/operations/o").mock(return_value=lxd_ok(ops["running"][2]))
    async with client(scoped) as c:
        await login(c, "pat", "patpw")
        assert [o["id"] for o in (await c.get("/api/operations")).json()] == ["w", "b"]
        assert (await c.get("/api/operations/w")).json()["id"] == "w"
        assert (await c.get("/api/operations/o")).status_code == 404
        assert (await c.get("/api/operations/o", params={"wait": 5})).status_code == 404


async def test_metrics_are_filtered(scoped, monkeypatch):
    import mcui.api.metrics as metrics_api

    services = scoped.state.services

    async def fake_top(store, metric, s, e, limit, match):
        rows = [
            {"project": p, "name": n, "value": v}
            for p, n, v in (("other", "x", 9), ("web", "a", 5), ("lab", "b", 1))
        ]
        return {
            "metric": metric,
            "rows": [r for r in rows if match.get("project") in (None, r["project"])][:limit],
        }

    async def fake_find(name, match):
        return [(1, {"project": p, "name": n}, None) for p, n in (("web", "a"), ("other", "x"))] + [
            (3, {"member": "m1"}, None)
        ]

    async def fake_snapshot():
        return {
            "members": [{"name": "m1"}],
            "instances": [{"project": "web", "name": "a"}, {"project": "other", "name": "x"}],
        }

    monkeypatch.setattr(metrics_api, "top", fake_top)
    monkeypatch.setattr(services.metrics, "find_series", fake_find)
    monkeypatch.setattr(services.live, "snapshot", fake_snapshot)

    from types import SimpleNamespace

    async def fake_query(name, match, s, e, fn="value", res=None, by=None):
        series = [
            SimpleNamespace(labels={"project": p, "name": n, "device": "eth0"}, points=[(10, 1.0)])
            for p, n in (("web", "a"), ("other", "x"))
        ]
        return SimpleNamespace(series=series, resolution=15, as_dict=lambda: {"series": []})

    async def fake_nics():
        return {
            ("web", "a", "eth0"): ("net-web", True),
            ("other", "x", "eth0"): ("net-other", True),
        }

    monkeypatch.setattr(services.metrics, "query", fake_query)
    monkeypatch.setattr(services.instances, "nic_networks", fake_nics)
    async with client(scoped) as c:
        await login(c, "pat", "patpw")
        top = (await c.get("/api/metrics/top", params={"metric": "cpu", "limit": 5})).json()
        assert [r["name"] for r in top["rows"]] == ["a", "b"]
        r = await c.get("/api/metrics/top", params={"metric": "cpu", "project": "other"})
        assert r.status_code == 404
        series = (await c.get("/api/metrics/series", params={"name": "m"})).json()
        assert series == [{"project": "web", "name": "a"}]  # no other project, no host series
        r = await c.get("/api/metrics/query", params={"name": "m"})
        assert r.status_code == 403 and "must match a project" in r.text
        r = await c.get("/api/metrics/query", params={"name": "m", "match": "project=other"})
        assert r.status_code == 404
        r = await c.get("/api/metrics/query", params={"name": "m", "match": "project=web"})
        assert r.status_code == 200
        live = (await c.get("/api/metrics/live")).json()
        assert live["members"] == [] and [i["name"] for i in live["instances"]] == ["a"]
        top = (await c.get("/api/metrics/top", params={"metric": "cpu", "project": "web"})).json()
        assert [r["name"] for r in top["rows"]] == ["a"]
        traffic = (await c.get("/api/metrics/network-traffic")).json()
        assert [x["labels"] for x in traffic["rx"]] == [{"network": "net-web"}]


async def test_audit_is_filtered(scoped):
    store = scoped.state.services.store
    store.audit("admin", "instance.start", "web/a")
    store.audit("admin", "instance.start", "other/x")
    store.audit("admin", "user.grant", "pat", detail={"project": "web"})
    store.audit("pat", "auth.login")
    async with client(scoped) as c:
        await login(c, "pat", "patpw")
        assert [e["target"] for e in (await c.get("/api/audit")).json()] == ["web/a"]


def test_events_keep_the_users_projects():
    from mcui.api.wsproxy import ProjectEvents

    keep = ProjectEvents(Scope(frozenset({"web"})), lambda m: True)
    assert keep('{"type":"lifecycle","project":"web"}')
    assert not keep('{"type":"lifecycle","project":"other"}')
    assert not keep('{"type":"operation"}')  # no project: cluster-wide
    assert not keep(b"\x01") and not keep("[1]")


def test_project_from_lxd_urls():
    from mcui.lxd.entities import operation_project, url_project

    assert url_project("/1.0/instances/c1?project=web") == "web"
    assert url_project("/1.0/instances/c1") == "default"
    assert url_project("/1.0/projects/web") == "web"
    assert url_project("/1.0/storage-pools/remote/volumes/custom/v?project=lab&target=m1") == "lab"
    assert operation_project({"metadata": {"entity_url": "/1.0/projects/web"}}) == "web"
    assert operation_project({"resources": {"containers": ["/1.0/instances/x"]}}) == "default"
    assert operation_project({"metadata": None, "resources": None}) is None


@respx.mock
async def test_a_project_move_needs_manage_in_both(tmp_path):
    """Phase 7c (D83): pat is admin in web and lab, operator in ops, nothing in other."""
    store = fast_store()
    store.add_user("pat", "patpw", "project")
    for project, role in (("web", "admin"), ("lab", "admin"), ("ops", "operator")):
        store.set_grant("pat", project, role)
    settings = Settings(server={"data_dir": str(tmp_path), "secure_cookies": False})
    app = create_app(
        services=build_services(settings, store=store, clients=lxd_pair()), static_dir=None
    )
    for p in ("web", "lab", "ops"):
        respx.get(f"{EP1}/1.0/projects/{p}").mock(
            return_value=lxd_ok({"config": {"restricted": "true"}})
        )
    move = respx.post(f"{INST}/c1").mock(return_value=async_resp())
    respx.get(f"{INST}/c1").mock(return_value=lxd_ok({"name": "c1", "devices": {}}))
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "pat", "patpw")}
        url = "/api/instances/web/c1/move"
        r = await c.post(url, json={"project": "other"}, headers=h)
        assert r.status_code == 404 and not move.called
        r = await c.post(url, json={"project": "ops"}, headers=h)
        assert r.status_code == 403 and "manage right in ops" in r.text and not move.called
        assert (await c.post(url, json={"project": "lab"}, headers=h)).status_code == 200
        assert move.called


@respx.mock
async def test_a_project_user_chooses_a_member_only_where_the_project_allows(tmp_path):
    """D115 review: LXD lets the app's admin certificate past restricted.cluster.target
    (CheckClusterTargetRestriction's override), so the app refuses a project user's member
    target itself. web blocks it (LXD's default), lab allows it; a cluster group (@g) is
    LXD's to check (restricted.cluster.groups has no override)."""
    store = fast_store()
    store.add_user("pat", "patpw", "project")
    store.set_grant("pat", "web", "admin")
    store.set_grant("pat", "lab", "admin")
    settings = Settings(server={"data_dir": str(tmp_path), "secure_cookies": False})
    app = create_app(
        services=build_services(settings, store=store, clients=lxd_pair()), static_dir=None
    )
    respx.get(f"{EP1}/1.0/projects/web").mock(
        return_value=lxd_ok({"config": {"restricted": "true"}})
    )
    respx.get(f"{EP1}/1.0/projects/lab").mock(
        return_value=lxd_ok(
            {"config": {"restricted": "true", "restricted.cluster.target": "allow"}}
        )
    )
    respx.get(f"{EP1}/1.0/profiles/default").mock(return_value=lxd_ok({"devices": {}}))
    create = respx.post(INST).mock(return_value=async_resp())
    move = respx.post(f"{INST}/c1").mock(return_value=async_resp())
    respx.get(f"{INST}/c1").mock(return_value=lxd_ok({"name": "c1", "devices": {}}))
    new = {"name": "n1", "type": "virtual-machine", "image": None, "profiles": ["default"]}
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "pat", "patpw")}
        r = await c.post(
            "/api/instances", json={**new, "project": "web", "target": "m2"}, headers=h
        )
        assert r.status_code == 403 and "doesn't allow choosing a member" in r.text
        r = await c.post("/api/instances/web/c1/move", json={"target": "m2"}, headers=h)
        assert r.status_code == 403
        r = await c.post(
            "/api/instances/web/c1/copy", json={"name": "c2", "target": "m2"}, headers=h
        )
        assert r.status_code == 403
        # into a project that blocks it, from one that allows it
        r = await c.post(
            "/api/instances/lab/c1/move", json={"target": "m2", "project": "web"}, headers=h
        )
        assert r.status_code == 403
        assert not create.called and not move.called
        r = await c.post(
            "/api/instances", json={**new, "project": "web", "target": "@gpu"}, headers=h
        )
        assert r.status_code == 200 and create.calls[-1].request.url.params["target"] == "@gpu"
        r = await c.post(
            "/api/instances", json={**new, "project": "lab", "target": "m2"}, headers=h
        )
        assert r.status_code == 200 and create.calls[-1].request.url.params["target"] == "m2"
        r = await c.post("/api/instances/lab/c1/move", json={"target": "m2"}, headers=h)
        assert r.status_code == 200 and move.called
        r = await c.post("/api/instances", json={**new, "project": "web"}, headers=h)
        assert r.status_code == 200  # LXD chooses


# --- shared default objects (0.3.4 follow-up, D88) ---------------------------------------


@respx.mock
async def test_project_users_dont_write_the_default_projects_shared_objects(tmp_path):
    """Without features.profiles, LXD applies a project's profile writes to default's
    profiles and checks restrictions there (LXD source, AllowProfileUpdate on the effective
    project). The same for images, volumes and networks: refused for project users."""
    store = fast_store()
    store.add_user("pat", "patpw", "project")
    store.set_grant("pat", "web", "admin")
    settings = Settings(server={"data_dir": str(tmp_path), "secure_cookies": False})
    app = create_app(
        services=build_services(settings, store=store, clients=lxd_pair()), static_dir=None
    )
    cfg = {"restricted": "true"}
    respx.get(f"{EP1}/1.0/projects/web").mock(side_effect=lambda req: lxd_ok({"config": cfg}))
    put = respx.put(f"{EP1}/1.0/profiles/default").mock(return_value=lxd_ok(None))
    respx.get(f"{EP1}/1.0/profiles/default").mock(return_value=lxd_ok({"name": "default"}))
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "pat", "patpw")}
        writes = [
            ("PUT", "/api/profiles/web/default", {"config": {}}, "features.profiles"),
            ("POST", "/api/profiles", {"name": "p", "project": "web"}, "features.profiles"),
            ("DELETE", "/api/images/web/" + "a" * 64, None, "features.images"),
            ("DELETE", "/api/volumes/web/remote/v1", None, "features.storage.volumes"),
            ("DELETE", "/api/networks/web/net1", None, "features.networks"),
            ("POST", "/api/network-acls", {"name": "a", "project": "web"}, "features.networks"),
        ]
        for method, url, body, feature in writes:
            r = await c.request(method, url, json=body, headers=h)
            assert r.status_code == 403 and feature in r.text, (url, r.text)
        assert not put.called
        assert (await c.get("/api/profiles/web/default")).status_code == 200  # reading is fine
        app.state.restricted_cache.clear()
        cfg["features.profiles"] = "true"
        r = await c.put("/api/profiles/web/default", json={"config": {}}, headers=h)
        assert r.status_code == 200 and put.called
