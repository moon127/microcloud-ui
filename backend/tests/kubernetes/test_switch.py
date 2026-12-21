"""Kubernetes in the app (D105): an admin's switch on the Settings page, off by default;
an experimental switch carried over once; off refused while a cluster exists."""

import httpx

from mcui.alerts import rules
from mcui.api.deps import CSRF_HEADER
from mcui.config import Settings
from mcui.kubernetes import switch
from mcui.main import create_app
from mcui.services import build_services
from tests.conftest import fast_store
from tests.kubernetes.test_k3s import FakeOps, finish, spec
from tests.test_api import client, login


def app_with(tmp_path, features=(), store=None):
    settings = Settings(
        server={"data_dir": str(tmp_path), "secure_cookies": False},
        experimental={"features": list(features)},
    )
    services = build_services(settings, store=store or fast_store())
    if services.store.get_user("admin") is None:
        services.store.add_user("admin", "adminpw", "admin")
        services.store.add_user("viewer", "viewerpw", "viewer")
    return create_app(services=services, static_dir=None), services


async def test_off_by_default_none_of_its_api(tmp_path):
    app, services = app_with(tmp_path)
    assert not switch.is_on(services) and not services.kubernetes.enabled()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        r = await c.get("/api/kubernetes/clusters")
        assert r.status_code == 404 and "switched off" in r.text  # before sign-in, too
        assert (await c.get("/api/health")).json()["kubernetes"] is False


async def test_the_experimental_switch_carried_over_once(tmp_path):
    store = fast_store()
    _, services = app_with(tmp_path, ["k3s"], store)
    assert switch.is_on(services) and services.kubernetes.enabled()
    # switched off on Settings since: the config line no longer turns it on
    store.set_setting(switch.KEY, False)
    _, again = app_with(tmp_path, ["k3s"], store)
    assert not switch.is_on(again)


async def test_on_wires_its_alerts(tmp_path, monkeypatch):
    _, services = app_with(tmp_path, ["k3s"])
    seen = []

    async def alerts(ctx):
        seen.append(ctx)
        return []

    monkeypatch.setattr(services.kubernetes, "alerts", alerts)

    class Ctx:
        unknown: set = set()

    Ctx.services = services
    assert await rules.kubernetes(Ctx()) == [] and seen
    # off: none of its alerts asked for
    services.store.set_setting(switch.KEY, False)
    seen.clear()
    assert await rules.kubernetes(Ctx()) == [] and not seen


async def test_switched_on_and_off_on_settings(tmp_path):
    app, services = app_with(tmp_path)
    k = services.kubernetes
    started = []

    async def start():
        started.append("start")

    async def pause():
        started.append("pause")

    k.start, k.pause = start, pause
    url = "/api/settings/kubernetes"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.put(url, json={"enabled": True}, headers=h)).status_code == 403
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        got = (await c.get(url)).json()
        assert (got["enabled"], got["clusters"]) == (False, [])
        r = await c.put(url, json={"enabled": True}, headers=h)
        assert (r.json()["enabled"], r.json()["clusters"]) == (True, [])
        assert started == ["start"] and k.enabled()
        assert (await c.get("/api/health")).json()["kubernetes"] is True
        assert (await c.get("/api/kubernetes/clusters")).status_code == 200  # no restart
        await c.put(url, json={"enabled": True}, headers=h)  # already: nothing again
        assert started == ["start"]
        # a cluster: can't be switched off
        k.ops = lambda: FakeOps()
        k.poll = 0
        await k.create("web", spec(1), "admin")
        await finish(k)
        r = await c.put(url, json={"enabled": False}, headers=h)
        assert r.status_code == 409 and "delete its clusters first (in web)" in r.text
        assert switch.is_on(services)
        k._set("web", state="ready")
        k.db.execute("DELETE FROM kube_clusters")
        r = await c.put(url, json={"enabled": False}, headers=h)
        assert r.json()["enabled"] is False and started == ["start", "pause"]
        assert not k.enabled()
        assert (await c.get("/api/kubernetes/clusters")).status_code == 404
    actions = [e["action"] for e in services.store.audit_entries()]
    assert actions.count("settings.kubernetes") == 2


async def test_pause_then_start_again(tmp_path):
    _, services = app_with(tmp_path, ["k3s"])
    k = services.kubernetes
    await k.start()
    assert k._lbs_task is not None and not k._lbs_task.done()
    await k.pause()
    assert k._lbs_task is None and k._access_loop is None
    await k.start()
    assert not k._lbs_task.done()
    await k.aclose()


async def test_switched_off_while_a_cluster_is_being_checked(tmp_path):
    """Off lands while create checks LXD: nothing is made (review)."""
    import asyncio

    import pytest

    from mcui.kubernetes.service import Problem

    _, services = app_with(tmp_path, ["k3s"])
    k = services.kubernetes
    gate = asyncio.Event()
    ops = FakeOps()
    real = ops.members

    async def slow_members(*a, **kw):
        await gate.wait()
        return await real(*a, **kw)

    ops.members = slow_members
    k.ops = lambda: ops
    making = asyncio.create_task(k.create("web", spec(1), "admin"))
    await asyncio.sleep(0)
    services.store.set_setting(switch.KEY, False)  # as the PUT does, rows still empty
    gate.set()
    with pytest.raises(Problem, match="switched off"):
        await making
    assert k.row("web") is None


async def test_clusters_left_turn_it_on_at_the_first_start(tmp_path):
    """The config line taken out with clusters left (before 0.6.0): on, not stranded."""
    store = fast_store()
    _, first = app_with(tmp_path, ["k3s"], store)
    k = first.kubernetes
    k.ops = lambda: FakeOps()
    k.poll = 0
    await k.create("web", spec(1), "admin")
    await finish(k)
    store.set_setting(switch.KEY, None)  # as if never carried over
    _, again = app_with(tmp_path, [], store)
    assert switch.is_on(again)


async def test_off_and_on_at_once_leave_one_set_of_loops(tmp_path):
    import asyncio

    app, services = app_with(tmp_path, ["k3s"])
    k = services.kubernetes
    await k.start()
    url = "/api/settings/kubernetes"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        off, on = await asyncio.gather(
            c.put(url, json={"enabled": False}, headers=h),
            c.put(url, json={"enabled": True}, headers=h),
        )
        assert off.status_code == on.status_code == 200
    assert switch.is_on(services)
    assert k._lbs_task is not None and not k._lbs_task.done()
    await k.pause()
    assert k._lbs_task is None and k._access_loop is None
    await k.aclose()


async def test_its_alert_rule_carried_over_once(tmp_path):
    """Its alerts' rule moves from "experimental" to "kubernetes": switched off or left
    out of a channel there, so here (once)."""
    from mcui.alerts.service import DISABLED_KEY
    from mcui.notify.store import NotifyStore

    store = fast_store()
    store.set_setting(DISABLED_KEY, ["experimental", "host_fs"])
    ch = NotifyStore(store.db, lambda: 0.0)
    a = ch.add({"name": "a", "kind": "ntfy", "config": {"exclude_rules": ["experimental"]}}, "x")
    b = ch.add({"name": "b", "kind": "ntfy", "config": {"exclude_rules": []}}, "x")
    app_with(tmp_path, [], store)
    # Ceph maintenance's alerts came under "experimental" too (D111): they move the same way
    assert store.get_setting(DISABLED_KEY) == [
        "experimental",
        "host_fs",
        "kubernetes",
        "ceph_maintenance",
    ]
    assert ch.channel(a)["config"]["exclude_rules"] == [
        "experimental",
        "kubernetes",
        "ceph_maintenance",
    ]
    assert ch.channel(b)["config"]["exclude_rules"] == []
    # once: switched back on since, it stays so
    store.set_setting(DISABLED_KEY, ["experimental"])
    app_with(tmp_path, [], store)
    assert store.get_setting(DISABLED_KEY) == ["experimental"]


async def test_open_alerts_keep_their_place_and_ack(tmp_path):
    """Its open alerts move to the new rule acknowledged as they were (review)."""
    store = fast_store()
    app_with(tmp_path, [], store)  # the alerts table made
    store.set_setting(switch.RULES_MOVED, None)
    store.db.execute(
        "INSERT INTO alerts (key, rule, severity, title, detail, subject, link, fired_at, "
        "last_seen, ack_by, ack_at) VALUES ('experimental:k3s:upgrade-stopped:web', "
        "'experimental', 'warning', 't', 'd', 'k3s:upgrade-stopped:web', '/', 1, 1, 'ann', 2)"
    )
    app_with(tmp_path, [], store)
    row = store.db.execute("SELECT key, rule, ack_by FROM alerts").fetchone()
    assert tuple(row) == ("kubernetes:k3s:upgrade-stopped:web", "kubernetes", "ann")


async def test_rules_off_in_the_config_file_are_said(tmp_path, caplog):
    settings = Settings(
        server={"data_dir": str(tmp_path), "secure_cookies": False},
        alerts={"disabled": ["experimental"]},
    )
    services = build_services(settings, store=fast_store())
    create_app(services=services, static_dir=None)
    assert 'add "kubernetes" to keep them off' in caplog.text


async def test_a_failing_kubernetes_never_stops_the_rest_closing(tmp_path, monkeypatch):
    _, services = app_with(tmp_path)
    closed = []

    async def boom():
        raise RuntimeError("database is locked")

    monkeypatch.setattr(services.kubernetes, "aclose", boom)
    if services.notifier is not None:
        real = services.notifier.aclose

        async def notifier_close():
            closed.append("notifier")
            await real()

        monkeypatch.setattr(services.notifier, "aclose", notifier_close)
    await services.aclose()
    assert services.notifier is None or closed == ["notifier"]


async def test_template_categories(tmp_path):
    """D116: an admin hides template categories; the setting keeps the hidden ones (a
    category a release adds shows), and the gallery's cards say which are hidden."""
    from mcui.kubernetes.templates import CATEGORIES

    app, services = app_with(tmp_path, ["k3s"])
    url = "/api/settings/kubernetes/template-categories"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.put(url, json={"hidden": ["games"]}, headers=h)).status_code == 403
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        cats = (await c.get("/api/settings/kubernetes")).json()["categories"]
        assert [x["id"] for x in cats] == list(CATEGORIES)  # the gallery's order
        assert not any(x["hidden"] for x in cats)  # all shown at first
        media = next(x for x in cats if x["id"] == "media")
        from mcui.kubernetes.templates import catalogue

        count = sum(t.category == "media" for t in catalogue().values())
        assert (media["name"], media["templates"]) == ("Media", count) and count >= 3
        r = await c.put(url, json={"hidden": ["media", "games", "media"]}, headers=h)
        assert [x["id"] for x in r.json()["categories"] if x["hidden"]] == ["media", "games"]
        r = await c.put(url, json={"hidden": ["toys"]}, headers=h)
        assert r.status_code == 400 and "no category toys" in r.text
        assert switch.hidden_categories(services) == ["media", "games"]
        # one a later release dropped is left out, not an error
        services.store.set_setting(switch.HIDDEN, ["games", "gone"])
        assert switch.hidden_categories(services) == ["games"]
    entries = [
        e for e in services.store.audit_entries() if e["action"] == "settings.template-categories"
    ]
    assert len(entries) == 1
