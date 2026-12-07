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
    assert not switch.is_on(services) and "k3s" not in services.experimental
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        r = await c.get("/api/kubernetes/clusters")
        assert r.status_code == 404 and "switched off" in r.text  # before sign-in, too
        assert (await c.get("/api/health")).json()["kubernetes"] is False


async def test_the_experimental_switch_carried_over_once(tmp_path):
    store = fast_store()
    _, services = app_with(tmp_path, ["k3s"], store)
    assert switch.is_on(services) and services.experimental["k3s"] is services.kubernetes
    # switched off on Settings since: the config line no longer turns it on
    store.set_setting(switch.KEY, False)
    _, again = app_with(tmp_path, ["k3s"], store)
    assert not switch.is_on(again) and "k3s" not in again.experimental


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
    assert await rules.experimental(Ctx()) == [] and seen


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
        assert (await c.get(url)).json() == {"enabled": False, "clusters": []}
        r = await c.put(url, json={"enabled": True}, headers=h)
        assert r.json() == {"enabled": True, "clusters": []}
        assert started == ["start"] and services.experimental["k3s"] is k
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
        k.db.execute("DELETE FROM exp_k3s_clusters")
        r = await c.put(url, json={"enabled": False}, headers=h)
        assert r.json()["enabled"] is False and started == ["start", "pause"]
        assert "k3s" not in services.experimental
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


async def test_the_alert_rule_survives_a_switch_mid_round(tmp_path, monkeypatch):
    _, services = app_with(tmp_path, ["k3s"])
    services.experimental["other"] = services.kubernetes

    async def alerts(ctx):
        switch.unhook(services)  # switched off while its alerts were asked
        return []

    monkeypatch.setattr(services.kubernetes, "alerts", alerts)

    class Ctx:
        unknown: set = set()

    Ctx.services = services
    assert await rules.experimental(Ctx()) == []
