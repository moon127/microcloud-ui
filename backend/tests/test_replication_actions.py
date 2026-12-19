"""Disaster recovery R2 (D114): protecting a project, accepting it as a standby on the
linked side, making it the leader, copying now, the schedule, unprotecting; and the
leader's page saying which instances aren't on the standby and why (from the two apps'
inventories). Each side's LXD is a small stateful fake, shaped as LXD 6.10.3 answered
in the DR rig (LIVE-TESTS 2026-12-13)."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

import httpx
import pytest
import respx

from mcui.replication import peers, service
from tests.conftest import lxd_ok
from tests.test_api import CSRF_HEADER, client, login
from tests.test_replication_links import LXD_A, LXD_B, NOW, TOKEN, admin, two  # noqa: F401

OP = {"id": "op1", "status": "Running", "created_at": "2026-01-01"}


def err(msg: str, code: int) -> httpx.Response:
    return httpx.Response(code, json={"type": "error", "error": msg, "error_code": code})


class FakeLXD:
    """Just enough of LXD for the replication routes, with state."""

    def __init__(self, ep: str, router: respx.MockRouter) -> None:
        self.ep = ep
        self.calls: list[tuple[str, str, dict[str, str]]] = []
        self.projects: dict[str, dict[str, Any]] = {
            "default": {"name": "default", "config": {}, "replica_mode": "", "description": ""}
        }
        self.groups: dict[str, dict[str, Any]] = {}
        self.replicators: dict[tuple[str, str], dict[str, Any]] = {}
        self.profiles: dict[tuple[str, str], dict[str, Any]] = {}
        self.instances: dict[str, list[dict[str, Any]]] = {}
        self.networks: dict[str, dict[str, Any]] = {}
        self.pools = ["local"]
        self.links: list[dict[str, Any]] = []
        self.runs: list[tuple[str, str, str]] = []
        self.refuse_profiles: set[str] = set()
        self.refuse_replicators = False
        self.copy_fails = False
        self.bulk: list[tuple[str, str, bool]] = []
        self.router = router
        router.route(url__startswith=ep).mock(side_effect=lambda r: self.handle(r))

    def project(self, name: str, **config: str) -> None:
        self.projects[name] = {
            "name": name,
            "config": dict(config),
            "replica_mode": "",
            "description": "",
        }
        self.profiles[(name, "default")] = {
            "name": "default",
            "description": "",
            "config": {},
            "devices": {},
        }

    def handle(self, request: httpx.Request) -> httpx.Response:  # noqa: C901, PLR0911, PLR0912
        m, path = request.method, request.url.path
        q = request.url.params
        self.calls.append((m, path, dict(q)))
        body = json.loads(request.content) if request.content else {}
        p = q.get("project", "default")
        if path.startswith("/1.0/operations/"):
            if "opfail" in path:
                return lxd_ok({**OP, "id": "opfail", "status": "Failure", "err": "copy failed"})
            return lxd_ok({**OP, "status": "Success"})
        if path == "/1.0":
            return lxd_ok(
                {"api_extensions": ["cluster_links", "replicators", "project_replica_mode"]}
            )
        if path == "/1.0/cluster/links":
            if m == "POST":
                self.links.append({"name": body["name"], "type": "bidirectional", "used_by": []})
                return lxd_ok(TOKEN if "trust_token" not in body else {})
            return lxd_ok(self.links)
        g = re.fullmatch(r"/1\.0/cluster/links/(.+)", path)
        if g:
            found = [ln for ln in self.links if ln["name"] == g[1]]
            if not found:
                return err("Cluster link not found", 404)
            if m == "DELETE":
                self.links.remove(found[0])
            return lxd_ok(found[0])
        if path == "/1.0/warnings":
            return lxd_ok([])
        if path == "/1.0/storage-pools":
            return lxd_ok([f"/1.0/storage-pools/{x}" for x in self.pools])
        if path == "/1.0/auth/groups" and m == "POST":
            self.groups[body["name"]] = {
                "description": body.get("description", ""),
                "permissions": [],
            }
            return lxd_ok({})
        g = re.fullmatch(r"/1\.0/auth/groups/(.+)", path)
        if g:
            if g[1] not in self.groups:
                return err("not found", 404)
            if m == "PUT":
                self.groups[g[1]] = body
            if m == "DELETE":
                del self.groups[g[1]]
            return lxd_ok(self.groups.get(g[1], {}))
        if path == "/1.0/projects":
            if m == "POST":
                self.project(body["name"], **body.get("config", {}))
                return lxd_ok({})
            return lxd_ok(list(self.projects.values()))
        g = re.fullmatch(r"/1\.0/projects/([^/]+)(/state)?", path)
        if g:
            pr = self.projects.get(g[1])
            if pr is None:
                return err("Project not found", 404)
            if g[2]:
                pr["replica_mode"] = body["replica_mode"]
                return httpx.Response(202, json={"type": "async", "metadata": OP})
            if m == "DELETE":
                del self.projects[g[1]]
                for key in [k for k in self.profiles if k[0] == g[1]]:
                    del self.profiles[key]
                return lxd_ok({})
            if m == "PATCH":  # an empty value unsets a key, as LXD does
                for k, v in body.get("config", {}).items():
                    if v == "":
                        pr["config"].pop(k, None)
                    else:
                        pr["config"][k] = v
            if m == "PUT":
                pr["config"] = body.get("config", {})
            return lxd_ok(pr)
        if path == "/1.0/replicators":
            if m == "POST" and self.refuse_replicators:
                return err("Failed creating replicator", 500)
            if m == "POST":
                self.replicators[(p, body["name"])] = {
                    "name": body["name"],
                    "project": p,
                    "config": body["config"],
                    "description": body.get("description", ""),
                    "last_run_status": "Pending",
                    "last_run_at": "0001-01-01T00:00:00Z",
                    "last_success_at": "0001-01-01T00:00:00Z",
                }
                return lxd_ok({})
            return lxd_ok([r for (pp, _), r in self.replicators.items() if pp == p])
        g = re.fullmatch(r"/1\.0/replicators/([^/]+)(/state)?", path)
        if g:
            if g[2]:
                self.runs.append((p, g[1], body["action"]))
                op = {**OP, "id": "opfail"} if self.copy_fails else OP
                return httpx.Response(202, json={"type": "async", "metadata": op})
            if m == "PUT":
                self.replicators[(p, g[1])].update(body)
            if m == "DELETE":
                del self.replicators[(p, g[1])]
            return lxd_ok({})
        if path == "/1.0/profiles":
            if m == "POST":
                if body["name"] in self.refuse_profiles:
                    return err("Device validation failed", 400)
                self.profiles[(p, body["name"])] = body
                return lxd_ok({})
            return lxd_ok([v for (pp, _), v in self.profiles.items() if pp == p])
        g = re.fullmatch(r"/1\.0/profiles/([^/]+)", path)
        if g and m == "DELETE":
            self.profiles.pop((p, g[1]), None)
            return lxd_ok({})
        if g and m == "PUT":
            self.profiles[(p, g[1])] = {"name": g[1], **body}
            return lxd_ok({})
        if path == "/1.0/instances":
            if m == "PUT":  # every instance at once (instance_bulk_state_change)
                st = body["state"]
                self.bulk.append((p, st["action"], st["force"]))
                for i in self.instances.get(p, []):
                    i["status"] = "Running" if st["action"] == "start" else "Stopped"
                return httpx.Response(202, json={"type": "async", "metadata": OP})
            return lxd_ok(self.instances.get(p, []))
        if path == "/1.0/networks":
            return lxd_ok(list(self.networks.values()))
        g = re.fullmatch(r"/1\.0/instances/([^/]+)/snapshots", path)
        if g and m == "GET":
            found = [i for i in self.instances.get(p, []) if i.get("name") == g[1]]
            return lxd_ok(found[0].get("snapshots", [])) if found else err("not found", 404)
        return err(f"fake LXD has no {m} {path}", 404)


async def accept(c: httpx.AsyncClient, project: str, headers: dict[str, str]) -> httpx.Response:
    return await c.post(
        "/api/replication/offers/accept",
        json={"link": "site-a", "project": project},
        headers=headers,
    )


def inst(name: str, profiles=("default",), **devices: dict[str, str]) -> dict[str, Any]:
    return {"name": name, "profiles": list(profiles), "expanded_devices": devices}


@pytest.fixture
def clouds(two):  # noqa: F811
    # its own router: the fakes' routes go with each test
    with respx.mock(assert_all_called=False) as router:
        yield two, FakeLXD(LXD_A, router), FakeLXD(LXD_B, router)


async def link(two) -> None:  # noqa: F811
    (a_app, _), (b_app, _) = two
    async with client(a_app) as c:
        r = await c.post("/api/replication/links", json={"name": "site-b"}, headers=await admin(c))
        code = r.json()["code"]
    async with client(b_app) as c:
        r = await c.post(
            "/api/replication/links/join",
            json={"name": "site-a", "code": code},
            headers=await admin(c),
        )
        assert r.status_code == 200, r.text


async def test_protect_accept_activate_copy(clouds):
    two_, A, B = clouds
    (a_app, a), (b_app, b) = two_
    await link(two_)
    A.project(
        "web",
        **{
            "features.profiles": "true",
            "features.storage.volumes": "true",
            "features.networks": "true",
            "user.secret": "x",
        },
    )
    A.profiles[("web", "default")]["devices"] = {
        "root": {"type": "disk", "path": "/", "pool": "local"}
    }
    A.profiles[("web", "gpu")] = {
        "name": "gpu",
        "description": "a GPU",
        "config": {"x": "y"},
        "devices": {"gpu": {"type": "gpu"}},
    }
    A.networks["web-net"] = {"name": "web-net", "config": {"ipv4.address": "10.1.0.1/24"}}
    nic = {"type": "nic", "network": "web-net"}
    A.instances["web"] = [
        inst("c1", root={"type": "disk", "path": "/", "pool": "local"}),
        inst("c2", ("default", "gpu"), eth0={**nic, "ipv4.address": "10.1.0.5"}),
        inst(
            "c3",
            eth0={**nic, "ipv4.address": "10.1.0.6"},
            data={"type": "disk", "path": "/srv", "pool": "fast", "source": "v"},
        ),
    ]
    async with client(a_app) as c:
        h = await admin(c)
        r = await c.post(
            "/api/replication/projects/web/protect",
            json={"link": "site-b", "schedule": "@hourly"},
            headers=h,
        )
        assert r.status_code == 200, r.text
        assert r.json()["replicator"] == "to-site-b"
        # not yet: B hasn't accepted
        r = await c.post("/api/replication/projects/web/activate", headers=h)
        assert r.status_code == 409 and "accept it there first" in r.json()["detail"]
    assert A.projects["web"]["config"]["replica.cluster"] == "site-b"
    assert A.replicators[("web", "to-site-b")]["config"] == {
        "cluster": "site-b",
        "schedule": "@hourly",
    }
    assert A.groups["mcui-dr-site-b"]["permissions"] == [
        {"entity_type": "project", "url": "/1.0/projects/web", "entitlement": e}
        for e in ("can_view", "operator")
    ]
    # B is offered it (the peers are read in the background: done here), and accepts it
    await b.replication.refresh_peers()
    async with client(b_app) as c:
        h = await admin(c)
        offers = (await c.get("/api/replication/offers")).json()
        assert offers == [{"link": "site-a", "project": "web", "role": ""}]
        r = await c.post(
            "/api/replication/offers/accept", json={"link": "site-a", "project": "web"}, headers=h
        )
        assert r.status_code == 200, r.text
        assert r.json()["problems"] == []
        again = await c.post(
            "/api/replication/offers/accept", json={"link": "site-a", "project": "web"}, headers=h
        )
        assert again.status_code == 409
    web_b = B.projects["web"]
    assert web_b["replica_mode"] == "standby"
    assert web_b["config"] == {
        "features.profiles": "true",
        "features.storage.volumes": "true",
        "features.networks": "true",
        "replica.cluster": "site-a",
    }
    # profiles copied whole: their config too (review: nesting, limits survive a failover)
    assert B.profiles[("web", "gpu")] == {
        "name": "gpu",
        "description": "a GPU",
        "config": {"x": "y"},
        "devices": {"gpu": {"type": "gpu"}},
    }
    assert B.profiles[("web", "default")]["devices"]["root"]["pool"] == "local"
    assert [x["entitlement"] for x in B.groups["mcui-dr-site-a"]["permissions"]] == list(
        ("can_view", "operator")
    )
    # A: the leader now, and the first copy started
    async with client(a_app) as c:
        h = await admin(c)
        r = await c.post("/api/replication/projects/web/activate", headers=h)
        assert r.status_code == 200 and r.json()["operation"]["id"] == "op1"
    assert A.projects["web"]["replica_mode"] == "leader"
    assert A.runs == [("web", "to-site-b", "start")]
    # B lacks the gpu profile? no: but only c1 arrived; c2, c3 say why
    B.instances["web"] = [inst("c1")]
    B.networks["web-net"] = {"name": "web-net", "config": {"ipv4.address": "10.9.0.1/24"}}
    del B.profiles[("web", "gpu")]
    a.replication.forget()
    await a.replication.refresh_peers()
    async with client(a_app) as c:
        await login(c, "viewer", "viewerpw")
        v = (await c.get("/api/replication")).json()
        mine = (await c.get("/api/replication/projects/web")).json()
    web = next(p for p in v["projects"] if p["project"] == "web")
    assert v["peers"] == {"site-b": {"state": "ok", "error": ""}}
    assert web["peer"] == {"link": "site-b", "role": "standby", "running": 0}
    assert web["missing"] == [
        {
            "instance": "c2",
            "reasons": [
                "fixed address 10.1.0.5 is outside network web-net's subnet there",
                "profile gpu isn't in the project there",
            ],
        },
        {
            "instance": "c3",
            "reasons": [
                "fixed address 10.1.0.6 is outside network web-net's subnet there",
                "storage pool fast doesn't exist there",
            ],
        },
    ]
    assert mine["missing"] == web["missing"]  # on the project's own page too


async def test_protect_refuses_what_couldnt_work(clouds):
    two_, A, _ = clouds
    (a_app, _), _ = two_
    A.project("own", **{"features.profiles": "true", "features.storage.volumes": "true"})
    A.project("shared", **{"features.profiles": "false", "features.storage.volumes": "true"})
    A.project("vols", **{"features.profiles": "true"})
    async with client(a_app) as c:
        h = await admin(c)

        async def protect(project: str, **body: str) -> httpx.Response:
            return await c.post(
                f"/api/replication/projects/{project}/protect",
                json={"link": "site-b", **body},
                headers=h,
            )

        r = await protect("own")
        assert r.status_code == 409 and "link the two on this page first" in r.json()["detail"]
        await link(two_)
        assert "default project's profiles" in (await protect("shared")).json()["detail"]
        assert "volumes in the default project" in (await protect("vols")).json()["detail"]
        # restricted with snapshots blocked: every copy would fail (live, 2026-12-14)
        A.project(
            "tight",
            **{
                "features.profiles": "true",
                "features.storage.volumes": "true",
                "restricted": "true",
            },
        )
        r = await protect("tight")
        assert r.status_code == 409 and "restricted.snapshots=allow" in r.json()["detail"]
        A.projects["tight"]["config"]["restricted.snapshots"] = "allow"
        assert (await protect("tight")).status_code == 200
        assert (await protect("own", schedule="every so often")).status_code == 422
        assert (await protect("bad name!")).status_code == 422
        assert (await protect("own", schedule="")).status_code == 200  # by hand only
        assert "config" in A.replicators[("own", "to-site-b")]
        assert "schedule" not in A.replicators[("own", "to-site-b")]["config"]
        assert "already takes part" in (await protect("own")).json()["detail"]
        assert (await protect("missing")).status_code == 404
    async with client(a_app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        for path in ("own/protect", "own/activate", "own/copy", "own/unprotect"):
            r = await c.post(
                f"/api/replication/projects/{path}", json={"link": "site-b"}, headers=h
            )
            assert r.status_code == 403, path


async def test_copy_now_schedule_and_unprotect(clouds):
    two_, A, B = clouds
    (a_app, a), (b_app, _) = two_
    await link(two_)
    A.project("web", **{"features.profiles": "true", "features.storage.volumes": "true"})
    async with client(a_app) as c:
        h = await admin(c)
        await c.post("/api/replication/projects/web/protect", json={"link": "site-b"}, headers=h)
        r = await c.post("/api/replication/projects/web/copy", headers=h)
        assert r.status_code == 200 and A.runs == [("web", "to-site-b", "start")]
        r = await c.put(
            "/api/replication/projects/web/schedule",
            json={"replicator": "to-site-b", "schedule": "0 */6 * * *"},
            headers=h,
        )
        assert r.status_code == 200
        assert A.replicators[("web", "to-site-b")]["config"]["schedule"] == "0 */6 * * *"
        r = await c.put(
            "/api/replication/projects/web/schedule",
            json={"replicator": "to-site-b", "schedule": ""},
            headers=h,
        )
        assert "schedule" not in A.replicators[("web", "to-site-b")]["config"]
        r = await c.put(
            "/api/replication/projects/web/schedule",
            json={"replicator": "nope", "schedule": ""},
            headers=h,
        )
        assert r.status_code == 404
        A.projects["web"]["replica_mode"] = "leader"
        r = await c.post("/api/replication/projects/web/unprotect", headers=h)
        assert r.status_code == 200, r.text
        assert (
            await c.post("/api/replication/projects/web/unprotect", headers=h)
        ).status_code == 409
        assert (await c.post("/api/replication/projects/web/copy", headers=h)).status_code == 409
    assert not A.replicators and A.projects["web"]["replica_mode"] == ""
    assert "replica.cluster" not in A.projects["web"]["config"]
    assert A.groups["mcui-dr-site-b"]["permissions"] == []
    acts = [e["action"] for e in a.store.audit_entries()]
    for want in (
        "replication.protect",
        "replication.copy",
        "replication.schedule",
        "replication.unprotect",
    ):
        assert want in acts
    # a standby is unprotected with force, as LXD asks
    B.project("db", **{"replica.cluster": "site-a"})
    B.projects["db"]["replica_mode"] = "standby"
    async with client(b_app) as c:
        r = await c.post("/api/replication/projects/db/unprotect", headers=await admin(c))
        assert r.status_code == 200
    assert ("PUT", "/1.0/projects/db/state", {"force": "true"}) in B.calls


async def test_accept_says_what_it_couldnt_copy(clouds):
    two_, A, B = clouds
    (a_app, _), (b_app, _) = two_
    await link(two_)
    A.project(
        "web",
        **{
            "features.profiles": "true",
            "features.storage.volumes": "true",
            "replica.cluster": "site-b",
        },
    )
    A.profiles[("web", "gpu")] = {"name": "gpu", "description": "", "config": {}, "devices": {}}
    B.refuse_profiles.add("gpu")
    async with client(b_app) as c:
        h = await admin(c)
        r = await c.post(
            "/api/replication/offers/accept", json={"link": "site-a", "project": "nope"}, headers=h
        )
        assert r.status_code == 404
        r = await c.post(
            "/api/replication/offers/accept", json={"link": "site-a", "project": "web"}, headers=h
        )
        assert r.status_code == 200
        assert r.json()["problems"] == ["profile gpu: Device validation failed"]
        assert B.projects["web"]["replica_mode"] == "standby"


async def test_a_peer_that_cant_be_reached_is_said(clouds):
    two_, A, _ = clouds
    (a_app, a), _ = two_
    await link(two_)
    A.project(
        "web",
        **{
            "features.profiles": "true",
            "features.storage.volumes": "true",
            "replica.cluster": "site-b",
        },
    )
    A.projects["web"]["replica_mode"] = "leader"

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    a.replication.transport = httpx.MockTransport(down)
    await a.replication.refresh_peers()
    async with client(a_app) as c:
        await login(c, "viewer", "viewerpw")
        v = (await c.get("/api/replication")).json()
        assert v["peers"]["site-b"]["state"] == "error"
        assert "not reachable" in v["peers"]["site-b"]["error"]
        h = await admin(c)
        r = await c.post("/api/replication/projects/web/activate", headers=h)
        assert r.status_code == 502 and "not reachable" in r.json()["detail"]


async def test_accept_never_takes_the_peers_word_on_its_own_profiles(clouds):
    """Review: a peer saying features.profiles=false would have had the profile writes land
    in this cloud's default project."""
    two_, A, B = clouds
    (_, _), (b_app, _) = two_
    await link(two_)
    A.project(
        "web",
        **{
            "features.profiles": "false",
            "features.storage.volumes": "false",
            "replica.cluster": "site-b",
        },
    )
    A.profiles[("web", "default")] = {
        "name": "default",
        "description": "",
        "config": {},
        "devices": {"host": {"type": "disk", "source": "/"}},
    }
    A.project("db", **{"replica.cluster": "site-b"})
    A.projects["db"]["replica_mode"] = "standby"
    A.project("odd", **{"replica.cluster": "site-b"})
    A.profiles[("odd", "../default")] = {
        "name": "../default",
        "description": "",
        "config": {},
        "devices": {},
    }
    async with client(b_app) as c:
        h = await admin(c)
        r = await c.post(
            "/api/replication/offers/accept", json={"link": "site-a", "project": "web"}, headers=h
        )
        assert r.status_code == 200, r.text
        # a standby there is never offered as one to accept here
        r = await c.post(
            "/api/replication/offers/accept", json={"link": "site-a", "project": "db"}, headers=h
        )
        assert r.status_code == 404
        r = await c.post(
            "/api/replication/offers/accept", json={"link": "site-a", "project": "odd"}, headers=h
        )
        assert r.status_code == 502 and "odd" not in B.projects
    cfg = B.projects["web"]["config"]
    assert cfg["features.profiles"] == "true" and cfg["features.storage.volumes"] == "true"
    assert ("default", "default") not in B.profiles or B.profiles[("default", "default")][
        "devices"
    ] == {}
    assert ("web", "default") in B.profiles


async def test_a_failed_accept_or_protect_is_undone(clouds):
    two_, A, B = clouds
    (a_app, _), (b_app, _) = two_
    await link(two_)
    A.project(
        "web",
        **{
            "features.profiles": "true",
            "features.storage.volumes": "true",
            "replica.cluster": "site-b",
        },
    )
    A.profiles[("web", "gpu")] = {"name": "gpu", "description": "", "config": {}, "devices": {}}
    orig = B.handle

    def no_standby(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/1.0/projects/web/state":
            return err("Failed demoting", 500)
        return orig(request)

    B.handle = no_standby  # type: ignore[method-assign]
    async with client(b_app) as c:
        r = await c.post(
            "/api/replication/offers/accept",
            json={"link": "site-a", "project": "web"},
            headers=await admin(c),
        )
    assert r.status_code == 502
    assert "web" not in B.projects and ("web", "gpu") not in B.profiles
    assert B.groups["mcui-dr-site-a"]["permissions"] == []
    # protect: the replicator refused, so the rights and the link's name go again
    A.project("shop", **{"features.profiles": "true", "features.storage.volumes": "true"})
    A.refuse_replicators = True
    async with client(a_app) as c:
        r = await c.post(
            "/api/replication/projects/shop/protect",
            json={"link": "site-b"},
            headers=await admin(c),
        )
    assert r.status_code == 502
    assert "replica.cluster" not in A.projects["shop"]["config"]
    assert A.groups["mcui-dr-site-b"]["permissions"] == []


async def test_odd_or_slow_peers_never_break_the_page(clouds, monkeypatch):
    two_, A, _ = clouds
    (a_app, a), (_, b) = two_
    await link(two_)
    A.project(
        "web",
        **{
            "features.profiles": "true",
            "features.storage.volumes": "true",
            "replica.cluster": "site-b",
        },
    )
    A.projects["web"]["replica_mode"] = "leader"
    pb = b.replication.peers.by_link("site-a")

    def odd(body: bytes):
        def handler(request: httpx.Request) -> httpx.Response:
            f = peers.parse_auth(request.headers.get("authorization"))
            sig = peers.sign_answer(pb, f["n"], body, NOW)
            return httpx.Response(200, content=body, headers={"X-MCUI-Signature": sig})

        return httpx.MockTransport(handler)

    for body in (
        b'{"projects": []}',
        b'{"projects": {"web": "x"}}',
        b'{"projects": {"web": {"instances": [1]}}}',
    ):
        a.replication.transport = odd(body)
        await a.replication.refresh_peers()
        v = await a.replication.read()
        assert v["peers"]["site-b"]["state"] == "error"
        assert "shaped" in v["peers"]["site-b"]["error"]
        assert next(p for p in v["projects"] if p["project"] == "web")["state"]
    # a peer that never answers: the read doesn't wait for it, the refresh gives up
    monkeypatch.setattr(service, "PEER_DEADLINE", 0.2)

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    a.replication.transport = httpx.MockTransport(slow)
    a.replication.forget()
    started = time.monotonic()
    await a.replication.read()  # kicks a refresh, doesn't wait for it
    assert time.monotonic() - started < 1
    await a.replication._peer_task
    v = await a.replication.read()
    assert "no answer within" in v["peers"]["site-b"]["error"]


async def test_protect_can_restrict_the_project(clouds):  # noqa: F811
    """Owner, 2026-12-14 (option 3): restrict on protect (opt-in), with the snapshots
    replication needs. (A restricted standby can't take a copy after the first unless it
    allows low-level options, live: so Accept doesn't offer it.)"""
    two_, A, B = clouds
    (a_app, a), _ = two_
    await link(two_)
    feats = {"features.profiles": "true", "features.storage.volumes": "true"}
    A.project("web", **feats)
    async with client(a_app) as c:
        r = await c.post(
            "/api/replication/projects/web/protect",
            json={"link": "site-b", "restrict": True},
            headers=await admin(c),
        )
        assert r.status_code == 200, r.text
    assert A.projects["web"]["config"]["restricted"] == "true"
    assert A.projects["web"]["config"]["restricted.snapshots"] == "allow"
    entry = next(e for e in a.store.audit_entries() if e["action"] == "replication.protect")
    assert entry["detail"]["restricted_before"] == {"restricted": "", "restricted.snapshots": ""}
    # restricted, but leaving something that reaches the host in place: refused (review)
    A.project("lab", **feats, **{"restricted.containers.privilege": "allow"})
    async with client(a_app) as c:
        r = await c.post(
            "/api/replication/projects/lab/protect",
            json={"link": "site-b", "restrict": True},
            headers=await admin(c),
        )
    assert r.status_code == 409 and "restricted.containers.privilege" in r.json()["detail"]
    assert "restricted" not in A.projects["lab"]["config"]
    # host paths confining the disks: not a route (as the page reads it, review)
    A.project(
        "paths",
        **feats,
        **{"restricted.devices.disk": "allow", "restricted.devices.disk.paths": "/srv"},
    )
    async with client(a_app) as c:
        r = await c.post(
            "/api/replication/projects/paths/protect",
            json={"link": "site-b", "restrict": True},
            headers=await admin(c),
        )
    assert r.status_code == 200, r.text


async def test_restricting_that_lxd_refuses_is_said_and_undone(clouds):  # noqa: F811
    two_, A, _ = clouds
    (a_app, a), _ = two_
    await link(two_)
    A.project("web", **{"features.profiles": "true", "features.storage.volumes": "true"})
    orig = A.handle
    status = [400]

    def refuse(request: httpx.Request) -> httpx.Response:
        if (
            request.method == "PATCH"
            and b"restricted" in request.content
            and b'"true"' in request.content
        ):
            return err("Invalid project configuration: instance c2 uses nesting", status[0])
        return orig(request)

    A.handle = refuse  # type: ignore[method-assign]
    async with client(a_app) as c:
        r = await c.post(
            "/api/replication/projects/web/protect",
            json={"link": "site-b", "restrict": True},
            headers=await admin(c),
        )
    assert r.status_code == 409 and "can't be restricted as it is" in r.json()["detail"]
    assert "c2 uses nesting" in r.json()["detail"] and not A.replicators
    # audited, and only LXD's refusal gets that advice (review)
    assert any(
        e["action"] == "replication.protect" and e["ok"] is False for e in a.store.audit_entries()
    )
    status[0] = 500
    async with client(a_app) as c:
        r = await c.post(
            "/api/replication/projects/web/protect",
            json={"link": "site-b", "restrict": True},
            headers=await admin(c),
        )
    assert r.status_code == 502
    # restricted, then a later step fails: put back as it was
    A.handle = orig  # type: ignore[method-assign]
    A.refuse_replicators = True
    async with client(a_app) as c:
        r = await c.post(
            "/api/replication/projects/web/protect",
            json={"link": "site-b", "restrict": True},
            headers=await admin(c),
        )
    assert r.status_code == 502
    assert "restricted" not in A.projects["web"]["config"]
    # a restricted project with snapshots blocked: restricting allows them
    A.refuse_replicators = False
    A.projects["web"]["config"]["restricted"] = "true"
    async with client(a_app) as c:
        r = await c.post(
            "/api/replication/projects/web/protect",
            json={"link": "site-b", "restrict": True},
            headers=await admin(c),
        )
    assert r.status_code == 200 and A.projects["web"]["config"]["restricted.snapshots"] == "allow"
