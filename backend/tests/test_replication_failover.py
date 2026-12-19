"""Disaster recovery R3 (D114): take over, stand down (a planned switchover), stop for
hand-back and copy back (a failback), each side doing its own part, with LXD and the
other app faked as in test_replication_actions."""

from __future__ import annotations

import httpx
import pytest

from tests.test_api import CSRF_HEADER, client, login
from tests.test_replication_actions import clouds, inst, link  # noqa: F401
from tests.test_replication_links import admin, two  # noqa: F401


def protected(A, B) -> None:
    """web: live on A (replicator to-site-b), a standby on B, with two instances each."""
    feats = {"features.profiles": "true", "features.storage.volumes": "true"}
    A.project("web", **feats, **{"replica.cluster": "site-b"})
    B.project("web", **feats, **{"replica.cluster": "site-a"})
    A.projects["web"]["replica_mode"] = "leader"
    B.projects["web"]["replica_mode"] = "standby"
    A.replicators[("web", "to-site-b")] = {
        "name": "to-site-b",
        "project": "web",
        "config": {"cluster": "site-b"},
    }
    A.instances["web"] = [inst("c1"), inst("c2")]
    B.instances["web"] = [inst("c1"), inst("c2")]
    for i in A.instances["web"]:
        i["status"] = "Running"


async def post(app, path: str, **body) -> httpx.Response:
    async with client(app) as c:
        return await c.post(f"/api/replication/projects/{path}", json=body, headers=await admin(c))


async def test_a_planned_switchover_and_back(clouds):  # noqa: F811
    two_, A, B = clouds
    (a_app, a), (b_app, b) = two_
    await link(two_)
    protected(A, B)
    # B can't take over while A answers that it's live
    r = await post(b_app, "web/take-over")
    assert r.status_code == 409 and "still live there" in r.json()["detail"]
    assert B.projects["web"]["replica_mode"] == "standby"
    # A stands down: stopped first, then the last copy, then demoted
    r = await post(a_app, "web/stand-down")
    assert r.status_code == 200 and r.json()["copied"] is True
    assert A.bulk == [("web", "stop", False)]
    assert A.runs == [("web", "to-site-b", "start")]
    assert A.projects["web"]["replica_mode"] == "standby"
    assert [c[1] for c in A.calls].index("/1.0/instances") < [c[1] for c in A.calls].index(
        "/1.0/replicators/to-site-b/state"
    )
    # B takes over and starts
    r = await post(b_app, "web/take-over", start=True)
    assert r.status_code == 200 and "Move your traffic" in r.json()["warning"]
    assert B.projects["web"]["replica_mode"] == "leader" and B.bulk == [("web", "start", False)]
    assert all(i["status"] == "Running" for i in B.instances["web"])
    # back: B stops for hand-back (stays live), A copies back, B stands down, A takes over
    r = await post(b_app, "web/stop-for-hand-back")
    assert r.status_code == 200 and B.projects["web"]["replica_mode"] == "leader"
    assert all(i["status"] == "Stopped" for i in B.instances["web"])
    await a.replication.refresh_peers()
    v = await a.replication.read()
    web = next(p for p in v["projects"] if p["project"] == "web")
    assert web["peer"] == {"link": "site-b", "role": "leader", "running": 0}
    r = await post(a_app, "web/copy-back")
    assert r.status_code == 200 and A.runs[-1] == ("web", "to-site-b", "restore")
    # B, the side that took over, stands down only once told A has copied back (review)
    r = await post(b_app, "web/stand-down", last_copy=True)
    assert r.status_code == 409 and "only after site-a has copied back" in r.json()["detail"]
    assert B.projects["web"]["replica_mode"] == "leader"
    r = await post(b_app, "web/stand-down", last_copy=True, copied_back=True)
    assert r.status_code == 200 and r.json()["copied"] is False  # B has no replicator
    r = await post(a_app, "web/take-over", start=True)
    assert r.status_code == 200 and A.projects["web"]["replica_mode"] == "leader"
    acts = [e["action"] for e in a.store.audit_entries()]
    for want in ("replication.stand-down", "replication.copy-back", "replication.take-over"):
        assert want in acts


async def test_a_failover_and_a_forced_one(clouds):  # noqa: F811
    two_, A, B = clouds
    (a_app, _), (b_app, b) = two_
    await link(two_)
    protected(A, B)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    # A is lost: B can take over without force
    b.replication.transport = httpx.MockTransport(down)
    r = await post(b_app, "web/take-over", start=False)
    assert r.status_code == 200 and B.bulk == []
    assert ("PUT", "/1.0/projects/web/state", {"force": "true"}) not in B.calls  # unforced
    assert B.projects["web"]["replica_mode"] == "leader"
    # forced, while the other answers live: allowed, said, and the alert fires
    A.projects["web"]["replica_mode"] = "leader"
    B.projects["web"]["replica_mode"] = "standby"
    b.replication.transport = httpx.ASGITransport(app=a_app)
    r = await post(b_app, "web/take-over", force=True, start=False)
    assert r.status_code == 200
    assert ("PUT", "/1.0/projects/web/state", {"force": "true"}) in B.calls
    from mcui.alerts import rules
    from mcui.alerts.rules import Context
    from mcui.config import DEFAULT_THRESHOLDS
    from mcui.replication.switch import KEY

    b.store.set_setting(KEY, True)
    b.replication.forget()
    await b.replication.refresh_peers()
    ctx = Context(b, {}, dict(DEFAULT_THRESHOLDS))
    found = {x.subject: x for x in await rules.replication(ctx)}
    assert found["web:both-live"].severity == "critical"
    audit = [e for e in b.store.audit_entries() if e["action"] == "replication.take-over"]
    assert audit[0]["detail"]["force"] is True


async def test_a_failed_last_copy_stops_the_stand_down(clouds):  # noqa: F811
    two_, A, B = clouds
    (a_app, _), _ = two_
    await link(two_)
    protected(A, B)
    A.copy_fails = True
    r = await post(a_app, "web/stand-down")
    assert r.status_code == 409 and "still the live copy here" in r.json()["detail"]
    assert A.projects["web"]["replica_mode"] == "leader"  # not demoted
    r = await post(a_app, "web/stand-down", last_copy=False)
    assert r.status_code == 200 and A.projects["web"]["replica_mode"] == "standby"


async def test_each_step_only_where_it_makes_sense(clouds):  # noqa: F811
    two_, A, B = clouds
    (a_app, _), (b_app, _) = two_
    await link(two_)
    protected(A, B)
    for app, path, says in (
        (a_app, "web/take-over", "isn't a standby"),
        (b_app, "web/stand-down", "isn't the live copy"),
        (b_app, "web/stop-for-hand-back", "only as the side that took over"),
        (a_app, "web/stop-for-hand-back", "only as the side that took over"),  # A copies out
        (a_app, "web/copy-back", "only as a standby"),
        (b_app, "web/copy-back", "only as a standby"),  # a standby with no replicator
    ):
        r = await post(app, path)
        assert r.status_code == 409 and says in r.json()["detail"], path
    async with client(a_app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        for path in ("take-over", "stand-down", "stop-for-hand-back", "copy-back"):
            r = await c.post(f"/api/replication/projects/web/{path}", json={}, headers=h)
            assert r.status_code == 403, path


@pytest.mark.parametrize("path", ["take-over", "stand-down", "stop-for-hand-back", "copy-back"])
async def test_lxd_failing_is_audited(clouds, path):  # noqa: F811
    two_, A, B = clouds
    (a_app, a), (b_app, b) = two_
    await link(two_)
    protected(A, B)
    app, side, fake = (
        (b_app, b, B) if path in ("take-over", "stop-for-hand-back") else (a_app, a, A)
    )
    if path == "copy-back":  # A the original side, B live with its instances stopped
        A.projects["web"]["replica_mode"] = "standby"
        B.projects["web"]["replica_mode"] = "leader"
    if path == "stop-for-hand-back":  # B took over
        B.projects["web"]["replica_mode"] = "leader"
    if path == "stand-down":
        A.replicators.clear()
        B.projects["web"]["replica_mode"] = "absent"
    if path == "take-over":
        b.replication.transport = httpx.MockTransport(
            lambda r: (_ for _ in ()).throw(httpx.ConnectError("x"))
        )
    orig = fake.handle

    def broken(request: httpx.Request) -> httpx.Response:
        if (
            request.method == "PUT"
            and request.url.path in ("/1.0/instances", "/1.0/projects/web/state")
            or request.url.path.endswith("/state")
            and request.method == "PUT"
        ):
            return httpx.Response(500, json={"type": "error", "error": "boom", "error_code": 500})
        return orig(request)

    fake.handle = broken  # type: ignore[method-assign]
    r = await post(app, f"web/{path}")
    assert r.status_code == 502
    names = {"stop-for-hand-back": "replication.stop-for-hand-back"}
    want = names.get(path, f"replication.{path}")
    assert [e for e in side.store.audit_entries() if e["action"] == want and e["ok"] is False]


async def test_guards_before_anything_stops(clouds):  # noqa: F811
    """Review: a last copy that can't work, a copy back from a side still running, a take
    over against an app that answers but can't say: refused first, nothing touched."""
    two_, A, B = clouds
    (a_app, a), (b_app, b) = two_
    await link(two_)
    protected(A, B)
    # both live (A back after a loss): a last copy is refused before stopping anything
    B.projects["web"]["replica_mode"] = "leader"
    r = await post(a_app, "web/stand-down", last_copy=True)
    assert r.status_code == 409 and "untick the last copy" in r.json()["detail"]
    assert A.bulk == [] and "Nothing was stopped" in r.json()["detail"]
    r = await post(a_app, "web/stand-down", last_copy=False, force_stop=True)
    assert r.status_code == 200 and A.bulk == [("web", "stop", True)]
    # copy back: B live but still running
    for i in B.instances["web"]:
        i["status"] = "Running"
    r = await post(a_app, "web/copy-back")
    assert r.status_code == 409 and "2 running" in r.json()["detail"]
    r = await post(a_app, "web/copy-back", force=True)
    assert r.status_code == 200
    entry = next(e for e in a.store.audit_entries() if e["action"] == "replication.copy-back")
    assert entry["detail"]["force"] is True and entry["detail"]["running_there"] == 2


async def test_take_over_asks_for_confirmation_when_the_other_side_cant_say(clouds):  # noqa: F811
    two_, A, B = clouds
    (a_app, _), (b_app, b) = two_
    await link(two_)
    protected(A, B)
    del A.projects["web"]  # A's app answers, but holds no such project
    r = await post(b_app, "web/take-over", start=False)
    assert r.status_code == 409 and "can't say" in r.json()["detail"]
    r = await post(b_app, "web/take-over", start=False, force=True)
    assert r.status_code == 200
    # confirmed: LXD's promotion forced too (A's LXD may be live behind an app that can't
    # say: LXD would refuse unforced; docs review)
    assert ("PUT", "/1.0/projects/web/state", {"force": "true"}) in B.calls


async def test_a_take_over_that_promotes_but_cant_start_says_so(clouds):  # noqa: F811
    two_, A, B = clouds
    (_, _), (b_app, b) = two_
    await link(two_)
    protected(A, B)
    A.projects["web"]["replica_mode"] = "standby"
    orig = B.handle

    def no_start(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/1.0/instances":
            return httpx.Response(
                500, json={"type": "error", "error": "no network", "error_code": 500}
            )
        return orig(request)

    B.handle = no_start  # type: ignore[method-assign]
    r = await post(b_app, "web/take-over", start=True)
    assert (
        r.status_code == 200
        and "live here, but starting its instances failed" in r.json()["warning"]
    )
    entry = next(e for e in b.store.audit_entries() if e["action"] == "replication.take-over")
    assert entry["detail"]["promoted"] is True and "no network" in entry["detail"]["start_error"]


async def test_one_step_at_a_time(clouds):  # noqa: F811
    from mcui.replication import failover

    two_, A, B = clouds
    (a_app, _), _ = two_
    await link(two_)
    protected(A, B)
    async with failover.one_step("web"):
        r = await post(a_app, "web/stand-down")
    assert r.status_code == 409 and "already running" in r.json()["detail"]


async def test_no_false_live_on_both_after_a_take_over(clouds):  # noqa: F811
    """Review: B's cached view said A was live (from before A stood down)."""
    from mcui.alerts import rules
    from mcui.alerts.rules import Context
    from mcui.config import DEFAULT_THRESHOLDS
    from mcui.replication.switch import KEY

    two_, A, B = clouds
    (_, _), (b_app, b) = two_
    await link(two_)
    protected(A, B)
    b.store.set_setting(KEY, True)
    await b.replication.refresh_peers()  # cached: A live
    A.projects["web"]["replica_mode"] = "standby"  # A stands down
    r = await post(b_app, "web/take-over", start=False)
    assert r.status_code == 200
    found = {x.subject for x in await rules.replication(Context(b, {}, dict(DEFAULT_THRESHOLDS)))}
    assert "web:both-live" not in found


async def test_running_is_unknown_from_an_older_app():
    from mcui.replication.service import running

    assert running({"instances": [{"name": "c1"}]}) is None
    assert running({"instances": [{"name": "c1", "status": "Frozen"}]}) == 1
    assert running(None) == 0


async def test_never_forced_against_a_standby_and_an_unreachable_side_is_said(clouds):  # noqa: F811
    two_, A, B = clouds
    (_, _), (b_app, b) = two_
    await link(two_)
    protected(A, B)
    A.projects["web"]["replica_mode"] = "standby"  # A stood down
    r = await post(b_app, "web/take-over", start=False, force=True)
    assert r.status_code == 200
    assert ("PUT", "/1.0/projects/web/state", {"force": "true"}) not in B.calls
    # A's app unreachable: B's view still has the project's other side, as not answering
    B.projects["web"]["replica_mode"] = "standby"

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    b.replication.transport = httpx.MockTransport(down)
    await b.replication.refresh_peers()
    v = await b.replication.read()
    web = next(p for p in v["projects"] if p["project"] == "web")
    assert web["peer"] == {"link": "site-a", "role": "", "running": None, "unreachable": True}
    # a "live on both" open before it stopped answering is held, not cleared
    from mcui.alerts import rules
    from mcui.alerts.rules import Context
    from mcui.config import DEFAULT_THRESHOLDS

    B.projects["web"]["replica_mode"] = "leader"
    b.replication.forget()
    await b.replication.refresh_peers()
    ctx = Context(b, {"replication:web:both-live": "critical"}, dict(DEFAULT_THRESHOLDS))
    await rules.replication(ctx)
    assert "replication:web:both-live" in ctx.unknown


async def test_an_unreachable_app_with_a_live_lxd_asks_to_confirm(clouds):  # noqa: F811
    """Review: the other app is down but LXD reaches the other side and finds it live."""
    two_, A, B = clouds
    (_, _), (b_app, b) = two_
    await link(two_)
    protected(A, B)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    b.replication.transport = httpx.MockTransport(down)
    orig = B.handle

    def refuses_unforced(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/1.0/projects/web/state" and "force" not in request.url.params:
            return httpx.Response(
                400,
                json={
                    "type": "error",
                    "error_code": 400,
                    "error": 'Source project "web" on '
                    'cluster "site-a" is still in leader mode, demote it first or use --force',
                },
            )
        return orig(request)

    B.handle = refuses_unforced  # type: ignore[method-assign]
    r = await post(b_app, "web/take-over", start=False)
    assert r.status_code == 409 and "still reports web live there" in r.json()["detail"]
    assert B.projects["web"]["replica_mode"] == "standby"
    r = await post(b_app, "web/take-over", start=False, force=True)
    assert r.status_code == 200
    assert ("PUT", "/1.0/projects/web/state", {"force": "true"}) in B.calls
    # its peer entry (not answering) raises no "live on both"
    from mcui.alerts import rules
    from mcui.alerts.rules import Context
    from mcui.config import DEFAULT_THRESHOLDS

    await b.replication.refresh_peers()
    found = {x.subject for x in await rules.replication(Context(b, {}, dict(DEFAULT_THRESHOLDS)))}
    assert "web:both-live" not in found


async def test_how_old_this_side_s_copy_is(clouds):  # noqa: F811
    """U1.2 (D115): from the snapshots here alone, for the take-over dialog."""
    two_, _, B = clouds
    (_, _), (b_app, _) = two_
    B.project("web")
    B.instances["web"] = [
        {
            "name": "c1",
            "snapshots": [
                {"created_at": "2026-12-19T10:00:00.123456789Z"},
                {"created_at": "2026-12-19T11:00:00Z"},
            ],
        },
        {"name": "c2", "snapshots": [{"created_at": "2026-12-19T10:30:00Z"}]},
        {"name": "c3", "snapshots": []},
    ]
    async with client(b_app) as c:
        await login(c, "admin", "adminpw")
        r = (await c.get("/api/replication/projects/web/copy-age")).json()
    # c3: never copied, or its snapshots expired (the standby prunes them itself): unknown
    assert r["as_of"] == 1797676200.0 and r["unknown"] == ["c3"] and r["age"] > 0
    assert r["instances"] == 3
    B.instances["web"] = [{"name": "c3"}]
    async with client(b_app) as c:
        await login(c, "admin", "adminpw")
        r = (await c.get("/api/replication/projects/web/copy-age")).json()
    assert r == {"as_of": None, "age": None, "instances": 1, "unknown": ["c3"]}
