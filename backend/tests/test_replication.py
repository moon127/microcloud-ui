"""Disaster recovery, phase R1 (D114): the switch, what's protected and how fresh its copies
are, the standby's readiness check, the graph's history and the alert rule. LXD's answers
are shaped as the DR rig's (LXD 6.10.3, LIVE-TESTS 2026-12-13)."""

from __future__ import annotations

import copy
from typing import Any

import httpx
import pytest
import respx

from mcui.alerts import rules
from mcui.alerts.rules import Context
from mcui.config import DEFAULT_THRESHOLDS, Settings, threshold_problem
from mcui.lxd.server import features
from mcui.main import create_app
from mcui.replication import readiness, switch
from mcui.replication.alerts import span
from mcui.replication.schedule import interval
from mcui.replication.service import AGE, FRESH, Replication, when
from mcui.services import build_services
from tests.conftest import EP1, fast_store, lxd_err, lxd_ok
from tests.test_api import CSRF_HEADER, client, login, lxd_pair

NOW = 1_800_000_000.0
T = "2027-01-15T08:00:00.123456789Z"  # NOW, as LXD writes it
EXT = ["clustering", "cluster_links", "replicators", "project_replica_mode"]

LINKS = [
    {
        "config": {"volatile.addresses": "192.0.2.12:8443,192.0.2.13:8443"},
        "description": "the other room",
        "name": "site-b",
        "type": "bidirectional",
        "used_by": ["/1.0/projects/web", "/1.0/replicators/r1?project=web"],
    }
]
PROJECTS = [
    {"name": "default", "config": {}, "replica_mode": ""},
    {
        "name": "web",
        "config": {
            "features.profiles": "true",
            "features.storage.volumes": "true",
            "replica.cluster": "site-b",
        },
        "replica_mode": "leader",
    },
    {
        "name": "db",
        "config": {
            "features.profiles": "true",
            "features.storage.volumes": "true",
            "replica.cluster": "site-b",
        },
        "replica_mode": "standby",
    },
    {"name": "old", "config": {"replica.cluster": "site-b"}, "replica_mode": "leader"},
]


def rep(name: str = "r1", status: str = "Completed", ago: float | None = 600, **config):
    return {
        "name": name,
        "project": "web",
        "config": {"cluster": "site-b", **config},
        "description": "",
        "last_run_at": T,
        "last_run_status": status,
        "last_success_at": "0001-01-01T00:00:00Z" if ago is None else iso(NOW - ago),
        "last_success_oldest_snapshot_at": T,
    }


def iso(t: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f") + "123Z"


INSTANCES = [
    {
        "name": "c1",
        "profiles": ["default"],
        "expanded_devices": {
            "root": {"type": "disk", "path": "/", "pool": "remote"},
            "eth0": {"type": "nic", "network": "web-net", "ipv4.address": "10.1.0.5"},
            "data": {"type": "disk", "path": "/srv", "pool": "remote", "source": "data"},
        },
    }
]
NETWORKS = [{"name": "web-net", "config": {"ipv4.address": "10.1.0.1/24"}}]
WARNINGS = [  # as LXD 6.10.3 raises it (DR rig, 2026-12-13)
    {
        "entity_url": "/1.0/replicators/r1?project=web",
        "last_message": "Replication of 1 out of 2 instances failed",
        "project": "web",
        "severity": "high",
        "status": "new",
        "type": "Replicator run failed",
    },
    {"entity_url": "/1.0/instances/x?project=web", "type": "Other", "status": "new"},
]


def mock_lxd(
    *,
    ext: list[str] | None = None,
    reps: dict[str, list[dict[str, Any]]] | None = None,
    instances: list[dict[str, Any]] | None = None,
    networks: list[dict[str, Any]] | None = None,
    pools: tuple[str, ...] = ("remote",),
    profiles: tuple[str, ...] = ("default",),
    volumes: tuple[str, ...] = ("data",),
) -> dict[str, respx.Route]:
    reps = {"web": [rep(schedule="@hourly")], "db": [], "old": []} if reps is None else reps
    r = {
        "server": respx.get(f"{EP1}/1.0").mock(
            return_value=lxd_ok({"api_extensions": EXT if ext is None else ext})
        ),
        "links": respx.get(f"{EP1}/1.0/cluster/links").mock(return_value=lxd_ok(LINKS)),
        "projects": respx.get(f"{EP1}/1.0/projects").mock(return_value=lxd_ok(PROJECTS)),
        "pools": respx.get(f"{EP1}/1.0/storage-pools").mock(
            return_value=lxd_ok([f"/1.0/storage-pools/{p}" for p in pools])
        ),
        "networks": respx.get(f"{EP1}/1.0/networks").mock(
            return_value=lxd_ok(NETWORKS if networks is None else networks)
        ),
        "profiles": respx.get(f"{EP1}/1.0/profiles").mock(
            return_value=lxd_ok([f"/1.0/profiles/{p}?project=db" for p in profiles])
        ),
        "volumes": respx.get(f"{EP1}/1.0/storage-pools/remote/volumes/custom").mock(
            return_value=lxd_ok(
                [f"/1.0/storage-pools/remote/volumes/custom/{v}?project=db" for v in volumes]
            )
        ),
        "instances": respx.get(f"{EP1}/1.0/instances").mock(
            return_value=lxd_ok(INSTANCES if instances is None else instances)
        ),
        "warnings": respx.get(f"{EP1}/1.0/warnings").mock(return_value=lxd_ok(WARNINGS)),
    }

    def replicators(request: httpx.Request) -> httpx.Response:
        return lxd_ok(reps.get(request.url.params["project"], []))

    r["replicators"] = respx.get(f"{EP1}/1.0/replicators").mock(side_effect=replicators)
    return r


@pytest.fixture
def services(tmp_path):
    store = fast_store()
    store.add_user("admin", "adminpw", "admin")
    store.add_user("viewer", "viewerpw", "viewer")
    store.add_user("pat", "patpw", "project")
    store.set_grant("pat", "web", "viewer")
    settings = Settings(server={"data_dir": str(tmp_path), "secure_cookies": False})
    yield build_services(settings, store=store, clients=lxd_pair())
    store.close()


@pytest.fixture
def app(services):
    return create_app(services=services, static_dir=None)


def switch_on(services) -> None:
    services.store.set_setting(switch.KEY, True)


# --- the schedule and LXD's times -----------------------------------------------------------


def test_schedule_intervals():
    assert interval("@hourly") == 3600
    assert interval("@daily") == interval("0 2 * * *") == 86400
    assert interval("*/15 * * * *") == 900
    assert interval("0,30 * * * *") == 1800  # a cron line's own commas
    assert interval("0 */6 * * *") == 21600
    assert interval("0 2 * * 1") == interval("@weekly") == 7 * 86400
    assert interval("0 2 * * 7") == 7 * 86400  # Sunday as 7
    assert interval("0 0 1 * *") is None  # monthly or rarer: not judged (review)
    assert interval("0 0 1 1 *") is None and interval("@monthly") == 31 * 86400
    assert interval("30 2 1-31 * 1") == 86400  # a written range is a restriction: either
    assert interval("0 2 ? * *") == 86400
    assert interval("0 0 1,15 * *") == 17 * 86400  # twice a month: its worst gap
    assert interval("0 0 1 * 1") == 7 * 86400  # day or weekday, as cron
    assert interval("0 9-17 * * 1-5") == 64 * 3600  # Friday 17:00 to Monday 9:00
    assert interval("@daily, @hourly") == 3600  # several: the most frequent
    assert interval("@daily, */10 * * * *") == 600
    for bad in (
        "",
        "  ",
        "bad",
        "61 * * * *",
        "* * * *",
        "@sometimes",
        "*/0 * * * *",
        "5-1 * * * *",
    ):
        assert interval(bad) is None, bad


def test_lxd_times():
    assert when(T) == pytest.approx(NOW + 0.123456, abs=1e-3)
    assert when("0001-01-01T00:00:00Z") is None and when("") is None and when(None) is None
    assert when("yesterday") is None


def test_the_feature_and_its_threshold():
    assert features(EXT)["replication"] and not features(EXT[:-1])["replication"]
    assert DEFAULT_THRESHOLDS["replication"] == (2, 4)
    assert threshold_problem("replication", (2, 4)) is None
    assert threshold_problem("replication", (1, 100)) is None
    for bad in ((0.5, 4), (4, 2), (2, 101)):
        assert "times the schedule" in str(threshold_problem("replication", bad))
    assert span(30) == "30 seconds" and span(60) == "1 minute" and span(7300) == "2 hours"
    assert span(86400 * 3) == "3 days"


# --- the switch -----------------------------------------------------------------------------


@respx.mock
async def test_off_by_default_and_then_nothing_of_it(app, services):
    routes = mock_lxd()
    async with client(app) as c:
        await login(c, "admin", "adminpw")
        assert (await c.get("/api/health")).json()["replication"] is False
        for path in ("/api/replication", "/api/replication/projects/web"):
            r = await c.get(path)
            assert r.status_code == 404 and "switched off" in r.json()["detail"]
    ctx = Context(services, {}, dict(DEFAULT_THRESHOLDS), NOW)
    assert await rules.replication(ctx) == []
    assert not routes["links"].called and not routes["replicators"].called


@respx.mock
async def test_switched_on_and_off_by_an_admin(app, services):
    mock_lxd()
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        assert (await c.get("/api/settings/replication")).json() == {
            "enabled": False,
            "supported": True,
        }
        r = await c.put("/api/settings/replication", json={"enabled": True}, headers=h)
        assert r.json() == {"enabled": True, "supported": True}
        assert (await c.get("/api/health")).json()["replication"] is True
        assert (await c.get("/api/replication")).status_code == 200
        again = await c.put("/api/settings/replication", json={"enabled": True}, headers=h)
        assert again.json()["enabled"] is True
        r = await c.put("/api/settings/replication", json={"enabled": False}, headers=h)
        assert r.json()["enabled"] is False
        assert (await c.get("/api/replication")).status_code == 404
    audit = [e for e in services.store.audit_entries() if e["action"] == "settings.replication"]
    assert [e["detail"]["enabled"] for e in audit] == [False, True]
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get("/api/settings/replication")).status_code == 403
        r = await c.put("/api/settings/replication", json={"enabled": True}, headers=h)
        assert r.status_code == 403


@respx.mock
async def test_not_on_without_lxds_replicators(app, services):
    route = mock_lxd(ext=["clustering", "cluster_links"])
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        assert (await c.get("/api/settings/replication")).json()["supported"] is False
        r = await c.put("/api/settings/replication", json={"enabled": True}, headers=h)
        assert r.status_code == 409 and "LXD 6.10" in r.json()["detail"]
        route["server"].mock(return_value=lxd_err("down", 500))
        assert (await c.get("/api/settings/replication")).json()["supported"] is None
        r = await c.put("/api/settings/replication", json={"enabled": True}, headers=h)
        assert r.status_code == 503
        route["server"].mock(return_value=lxd_ok({"api_extensions": EXT}))  # upgraded
        r = await c.put("/api/settings/replication", json={"enabled": True}, headers=h)
        assert r.json() == {"enabled": True, "supported": True}
    assert switch.is_on(services)


# --- what's protected ------------------------------------------------------------------------


@respx.mock
async def test_the_overview(app, services):
    switch_on(services)
    routes = mock_lxd()
    services.replication.clock = lambda: NOW
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        v = (await c.get("/api/replication")).json()
    assert v["supported"] is True and v["read_at"] == NOW
    assert v["links"] == [
        {
            "name": "site-b",
            "description": "the other room",
            "type": "bidirectional",
            "addresses": ["192.0.2.12:8443", "192.0.2.13:8443"],
            "projects": ["web"],
            "replicators": 1,
        }
    ]
    by = {p["project"]: p for p in v["projects"]}
    assert sorted(by) == ["db", "old", "web"]  # default isn't taking part
    web = by["web"]
    assert web["role"] == "leader" and web["link"] == "site-b" and web["state"] == "ok"
    assert web["age"] == pytest.approx(600, abs=1) and web["interval"] == 3600
    assert web["replicators"][0] | {"last_success_at": 0} == {
        "name": "r1",
        "link": "site-b",
        "schedule": "@hourly",
        "interval": 3600,
        "last_run_at": pytest.approx(NOW, abs=1),
        "last_run_status": "Completed",
        "failed": False,
        "warning": "",
        "last_success_at": 0,
        "oldest_snapshot_at": pytest.approx(NOW, abs=1),
    }
    assert web["checks"] == [] and web["copies"] is None and web["late"] is None
    db = by["db"]
    assert db["role"] == "standby" and db["state"] == "standby" and db["copies"] == 1
    assert db["checks"] == []  # everything its copies need is here
    old = by["old"]
    assert old["state"] == "unprotected"
    assert [(c["kind"], c["blocking"]) for c in old["checks"]] == [
        ("profiles", True),
        ("volumes-feature", False),  # not copied, but no bar to a takeover (review)
    ]
    # each project's replicators asked for by name (never an unqualified list URL)
    asked = {call.request.url.params["project"] for call in routes["replicators"].calls}
    assert asked == {"web", "db", "old"}
    assert routes["instances"].calls.last.request.url.params["project"] == "db"


@respx.mock
async def test_a_project_for_those_who_can_see_it(app, services):
    switch_on(services)
    mock_lxd()
    async with client(app) as c:
        await login(c, "pat", "patpw")
        assert (await c.get("/api/replication")).status_code == 403  # the overview: global roles
        web = (await c.get("/api/replication/projects/web")).json()
        assert web["role"] == "leader" and web["supported"] is True
        assert (await c.get("/api/replication/projects/db")).status_code == 404
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        none = (await c.get("/api/replication/projects/default")).json()
        assert none["state"] == "none" and none["role"] == "" and none["replicators"] == []


@respx.mock
async def test_reads_are_shared_for_a_few_seconds(services):
    routes = mock_lxd()
    now = [NOW]
    r = Replication(
        services.lxd, None, enabled=lambda: True, clock=lambda: NOW, ticks=lambda: now[0]
    )
    await r.read()
    await r.read()
    assert routes["projects"].call_count == 1
    now[0] += FRESH + 1
    await r.read()
    assert routes["projects"].call_count == 2
    assert routes["server"].call_count == 1  # supported once: it stays so
    r.forget()
    await r.read()
    assert routes["server"].call_count == 2


@respx.mock
async def test_unsupported_reads_nothing_else(services):
    routes = mock_lxd(ext=["clustering"])
    r = Replication(services.lxd, None, enabled=lambda: True, clock=lambda: NOW)
    assert await r.read() == {"supported": False, "links": [], "projects": [], "read_at": NOW}
    assert not routes["links"].called
    assert (await r.project("web"))["supported"] is False
    assert await Replication(None, None, enabled=lambda: True).supported() is False


@respx.mock
async def test_states():
    from mcui.replication.service import judge

    def p(*reps, role="leader"):
        out = {"role": role, "replicators": list(reps)}
        judge(out, NOW)
        return out

    def r(failed=False, at=NOW - 60, every=3600):
        return {"failed": failed, "last_success_at": at, "interval": every}

    assert p(r())["state"] == "ok"
    assert p(r(failed=True))["state"] == "failing"
    assert p(r(at=None))["state"] == "never"
    assert p(r(every=None))["state"] == "manual"
    assert p()["state"] == "unprotected"
    assert p(r(), role="standby")["state"] == "standby"
    two = p(r(at=NOW - 60), r(at=NOW - 7200, every=86400))
    assert two["last_good"] == NOW - 7200 and two["interval"] == 86400  # the oldest, the longest
    assert p(r(), r(at=None))["last_good"] is None
    # a manual replicator beside a scheduled one isn't late (review)
    mixed = p(r(at=NOW - 600), r(at=NOW - 3 * 86400, every=None))
    assert mixed["age"] == 600 and mixed["interval"] == 3600 and mixed["state"] == "ok"
    assert p(r(every=None, at=NOW - 86400))["age"] == 86400  # all manual: from them


# --- the standby's readiness ------------------------------------------------------------------


@respx.mock
async def test_what_a_standby_lacks(services):
    instances = copy.deepcopy(INSTANCES)
    devs = instances[0]["expanded_devices"]
    devs["eth1"] = {"type": "nic", "network": "gone-net"}
    devs["eth2"] = {"type": "nic", "network": "web-net", "ipv4.address": "10.9.0.5"}
    devs["eth3"] = {"type": "nic", "network": "v6-net", "ipv6.address": "2001:db8:1::5"}
    devs["eth4"] = {"type": "nic", "network": "auto-net", "ipv4.address": "10.2.0.5"}
    devs["eth5"] = {"type": "nic", "nictype": "bridged", "parent": "br0"}
    devs["eth6"] = {"type": "nic", "network": "web-net", "ipv4.address": "not-an-address"}
    devs["shared"] = {"type": "disk", "path": "/sh", "pool": "remote", "source": "custom/shared"}
    devs["snap"] = {"type": "disk", "path": "/x", "pool": "remote", "source": "data/snap0"}
    devs["far"] = {"type": "disk", "path": "/far", "pool": "local", "source": "v"}
    devs["host"] = {"type": "disk", "path": "/h", "source": "/srv/host"}
    instances.append(
        {"name": "c2", "profiles": ["default", "gpu"], "expanded_devices": {"eth1": devs["eth1"]}}
    )
    networks = [
        *NETWORKS,
        {"name": "v6-net", "config": {"ipv6.address": "2001:db8:2::1/64"}},
        {"name": "auto-net", "config": {"ipv4.address": "auto"}},
    ]
    routes = mock_lxd(instances=instances, networks=networks)
    copies, found = await readiness.standby_checks(services.lxd, "db")
    assert copies == 2
    assert [(f["kind"], f["name"], f["instances"]) for f in found] == [
        ("address", "v6-net:2001:db8:1::5", ["c1"]),
        ("address", "web-net:10.9.0.5", ["c1"]),
        ("network", "gone-net", ["c1", "c2"]),
        ("pool", "local", ["c1"]),
        ("profile", "gpu", ["c2"]),
        ("volume", "remote/shared", ["c1"]),
    ]
    assert "outside network web-net's subnet" in found[1]["text"]
    assert "shared by several" in found[5]["text"]
    assert routes["volumes"].call_count == 1  # each pool's volumes once
    for name in ("networks", "profiles", "volumes", "instances"):
        assert routes[name].calls.last.request.url.params["project"] == "db"


@respx.mock
async def test_a_standby_with_nothing_copied_yet(services):
    routes = mock_lxd(instances=[])
    assert await readiness.standby_checks(services.lxd, "db") == (0, [])
    assert not routes["networks"].called


@respx.mock
async def test_a_standby_that_cant_be_read_says_so(services):
    routes = mock_lxd()
    routes["networks"].mock(return_value=lxd_err("boom", 500))
    r = Replication(services.lxd, None, enabled=lambda: True, clock=lambda: NOW)
    db = next(p for p in (await r.read())["projects"] if p["project"] == "db")
    assert db["checks"][-1]["kind"] == "unread" and "boom" in db["checks"][-1]["text"]


# --- history and alerts -----------------------------------------------------------------------


class Metrics:
    def __init__(self, fail: bool = False) -> None:
        self.writes: list[tuple[int, list[Any]]] = []
        self.fail = fail

    async def write(self, ts: int, samples: list[Any]) -> int:
        if self.fail:
            raise OSError("disk full")
        self.writes.append((ts, samples))
        return len(samples)


@respx.mock
async def test_history_at_most_once_a_minute(services):
    mock_lxd()
    now = [NOW]
    m = Metrics()
    r = Replication(
        services.lxd, m, enabled=lambda: True, clock=lambda: now[0], ticks=lambda: now[0]
    )  # type: ignore[arg-type]
    await r.read()
    now[0] += FRESH + 1
    await r.read()  # read again, not written again
    assert len(m.writes) == 1
    ts, samples = m.writes[0]
    assert ts == int(NOW)
    assert [(s.name, dict(s.labels), round(s.value)) for s in samples] == [
        (AGE, {"project": "web"}, 600)
    ]
    now[0] += 61
    await r.read()
    assert len(m.writes) == 2
    r.metrics = Metrics(fail=True)  # type: ignore[assignment]
    now[0] += 61
    assert (await r.read())["supported"]  # a failed write never stops a read


def ctx_for(services, open_: dict[str, str] | None = None, **thresholds) -> Context:
    return Context(services, open_ or {}, {**DEFAULT_THRESHOLDS, **thresholds}, NOW)


@respx.mock
async def test_the_alerts(app, services):
    switch_on(services)
    mock_lxd(
        reps={
            "web": [rep(schedule="@hourly", ago=3 * 3600)],
            "db": [],
            "old": [],
        },
        instances=[{**INSTANCES[0], "profiles": ["default", "gpu"]}],
    )
    services.replication.clock = lambda: NOW
    found = {a.subject: a for a in await rules.replication(ctx_for(services))}
    assert sorted(found) == ["db:ready", "old:ready", "old:unprotected", "web:age"]
    age = found["web:age"]
    assert age.severity == "warning" and age.project == "web"
    assert age.title == "Project web's last good copy is 3 hours old"
    # the project's page, which every role that gets it can open (review)
    assert "due every 1 hour" in age.detail and age.link == "/projects/web#disaster-recovery"
    assert found["db:ready"].title == "Project db couldn't take over here as it is"
    assert "profile gpu" in found["db:ready"].detail
    assert (
        found["old:ready"].title == "Project old couldn't come back here after a failover as it is"
    )
    assert "LXD issue 19726" in found["old:ready"].detail
    assert found["old:unprotected"].severity == "info"


@respx.mock
async def test_age_levels_and_their_margin(app, services):
    switch_on(services)
    services.replication.clock = lambda: NOW

    async def age_alert(hours: float, open_: dict[str, str] | None = None):
        services.replication.forget()
        mock_lxd(reps={"web": [rep(schedule="@hourly", ago=hours * 3600)]})
        got = [
            a for a in await rules.replication(ctx_for(services, open_)) if a.subject == "web:age"
        ]
        return got[0].severity if got else None

    assert await age_alert(1.5) is None
    assert await age_alert(2) == "warning"
    assert await age_alert(4) == "critical"
    # an open alert steps down or clears only a quarter of the interval below its threshold
    assert await age_alert(3.9, {"replication:web:age": "critical"}) == "critical"
    assert await age_alert(3.7, {"replication:web:age": "critical"}) == "warning"
    assert await age_alert(1.8, {"replication:web:age": "warning"}) == "warning"
    assert await age_alert(1.7, {"replication:web:age": "warning"}) is None


@respx.mock
async def test_failing_copies(app, services):
    switch_on(services)
    services.replication.clock = lambda: NOW
    mock_lxd(reps={"web": [rep(status="Failed", schedule="@hourly"), rep("r2")]})
    found = {a.subject: a for a in await rules.replication(ctx_for(services))}
    assert found["web:copies"].severity == "warning"
    # LXD's warning says how much failed
    assert found["web:copies"].detail.startswith(
        "r1 to site-b: Replication of 1 out of 2 instances failed."
    )
    assert "web:age" not in found  # 10 minutes: fine


@respx.mock
async def test_a_projects_replicators_unread_never_stops_the_rest(app, services):
    switch_on(services)
    routes = mock_lxd()

    def replicators(request: httpx.Request) -> httpx.Response:
        p = request.url.params["project"]
        if p == "old":
            return lxd_err("not found", 404)
        return lxd_ok({"web": [rep(schedule="@hourly")]}.get(p, []))

    routes["replicators"].mock(side_effect=replicators)
    services.replication.clock = lambda: NOW
    v = await services.replication.read()
    by = {p["project"]: p for p in v["projects"]}
    assert by["web"]["state"] == "ok" and by["old"]["state"] == "unread"
    assert by["old"]["checks"][-1]["kind"] == "unread"
    ctx = ctx_for(services, {"replication:old:unprotected": "info"})
    found = {a.subject for a in await rules.replication(ctx)}
    assert "old:unprotected" not in found and "replication:old:" in ctx.unknown


@respx.mock
async def test_an_unread_standby_holds_its_open_alerts(app, services):
    """A failed readiness read leaves an open "not ready" alert as it is (review)."""
    switch_on(services)
    routes = mock_lxd()
    routes["instances"].mock(return_value=lxd_err("timeout", 500))
    services.replication.clock = lambda: NOW
    ctx = ctx_for(services, {"replication:db:ready": "warning"})
    found = {a.subject for a in await rules.replication(ctx)}
    assert "db:ready" not in found and "replication:db:" in ctx.unknown


@respx.mock
async def test_a_failed_read_is_said_again_not_retried_by_every_waiter(services):
    routes = mock_lxd()
    routes["projects"].mock(return_value=lxd_err("down", 500))
    now = [0.0]
    r = Replication(
        services.lxd, None, enabled=lambda: True, clock=lambda: NOW, ticks=lambda: now[0]
    )
    for _ in range(3):
        with pytest.raises(Exception, match="down"):
            await r.read()
    assert routes["projects"].call_count == 1
    now[0] += FRESH + 1
    routes["projects"].mock(return_value=lxd_ok(PROJECTS))
    assert (await r.read())["supported"]


@respx.mock
async def test_late_follows_the_thresholds_as_set(app, services):
    switch_on(services)
    mock_lxd(reps={"web": [rep(schedule="@hourly", ago=2.5 * 3600)]})
    services.replication.clock = lambda: NOW
    async with client(app) as c:
        await login(c, "admin", "adminpw")
        web = (await c.get("/api/replication/projects/web")).json()
        assert web["late"] == "warning"
        from mcui.alerts.service import THRESHOLDS_KEY

        services.store.set_setting(THRESHOLDS_KEY, {"replication": [3, 6]})
        assert (await c.get("/api/replication/projects/web")).json()["late"] is None
        services.store.set_setting(THRESHOLDS_KEY, {"replication": [1.5, 2]})
        assert (await c.get("/api/replication/projects/web")).json()["late"] == "critical"


def test_a_restricted_project_needs_its_snapshots():
    from mcui.replication.readiness import mark, settings_checks

    base = {"features.profiles": "true", "features.storage.volumes": "true"}
    assert settings_checks(base) == []
    found = mark(settings_checks({**base, "restricted": "true"}))
    assert [(c["kind"], c["blocking"]) for c in found] == [("snapshots", True)]
    assert settings_checks({**base, "restricted": "true", "restricted.snapshots": "allow"}) == []


@respx.mock
async def test_a_blocked_snapshots_alert_of_its_own(app, services):
    switch_on(services)
    blocked = [dict(PROJECTS[1], config={**PROJECTS[1]["config"], "restricted": "1"})]
    routes = mock_lxd(reps={"web": [rep(schedule="@hourly")]})
    routes["projects"].mock(return_value=lxd_ok(blocked))
    services.replication.clock = lambda: NOW
    found = {a.subject: a for a in await rules.replication(ctx_for(services))}
    assert found["web:snapshots"].title == "Project web can't be copied: its snapshots are blocked"
    assert "web:ready" not in found  # not called a takeover problem
