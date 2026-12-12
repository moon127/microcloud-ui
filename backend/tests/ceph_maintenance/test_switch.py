"""Ceph maintenance on or off (D111): an admin's switch on Settings, off by default, as
Kubernetes' (D105); refused off while it has the balancer paused or an action stopped."""

from __future__ import annotations

import asyncio
import json

from mcui.alerts import rules
from mcui.alerts.rules import Context
from mcui.ceph_maintenance import actions, switch
from mcui.ceph_maintenance import alerts as al
from tests.ceph_maintenance.test_actions import _balancer, _client, _setup, _suggestions
from tests.ceph_maintenance.test_ceph import _app, fake  # noqa: F401 - fixture

BASE = "/api/ceph/maintenance"
SETTING = "/api/settings/ceph-maintenance"


async def test_off_by_default_and_then_nothing_of_it(fake, tmp_path):  # noqa: F811
    _setup(tmp_path)
    app = _app(tmp_path, on=False)
    async with _client(app) as c:
        assert (await c.get("/api/health")).json()["ceph_maintenance"] is False
        for path in ("/status", "/health", "/capacity", "/actions"):
            r = await c.get(BASE + path)
            assert r.status_code == 404 and "switched off" in r.json()["detail"]
        assert (await c.get(SETTING)).json() == {"enabled": False, "locked": ""}
    ctx = Context(services=app.state.services, open={}, thresholds={})
    assert await rules.ceph_maintenance(ctx) == []  # no alerts, no reads
    assert fake.calls() == []


async def test_switched_on_and_off_by_an_admin(fake, tmp_path):  # noqa: F811
    _setup(tmp_path)
    app = _app(tmp_path, on=False)
    async with _client(app) as c:
        r = (await c.put(SETTING, json={"enabled": True})).json()
        assert r == {"enabled": True, "locked": ""}
        assert (await c.get("/api/health")).json()["ceph_maintenance"] is True
        assert (await c.get(BASE + "/capacity")).status_code == 200
        assert (await c.put(SETTING, json={"enabled": True})).json()["enabled"] is True  # again
        assert (await c.put(SETTING, json={"enabled": False})).json()["enabled"] is False
        assert (await c.get(BASE + "/capacity")).status_code == 404
    audit = [
        e
        for e in app.state.services.store.audit_entries()
        if e["action"] == "settings.ceph-maintenance"
    ]
    assert [e["detail"]["enabled"] for e in audit] == [False, True]
    async with _client(app, "pat", "patpw") as c:
        assert (await c.get(SETTING)).status_code == 403
        assert (await c.put(SETTING, json={"enabled": True})).status_code == 403


async def test_not_off_while_it_has_the_balancer_paused_or_an_action_stopped(fake, tmp_path):  # noqa: F811
    _setup(tmp_path)
    app = _app(tmp_path)
    async with _client(app) as c:
        pause = next(s for s in await _suggestions(c) if s["kind"] == "balancer-pause")
        assert (await c.post(f"{BASE}/actions", json={"id": pause["id"]})).status_code == 200
        _balancer(tmp_path, active=False)
        view = (await c.get(SETTING)).json()
        assert view["enabled"] and view["locked"].startswith("it has the balancer turned off")
        r = await c.put(SETTING, json={"enabled": False})
        assert r.status_code == 409 and "undo that action first" in r.json()["detail"]
        assert (await c.post(f"{BASE}/actions/1/undo")).status_code == 200
        db = app.state.services.store.db
        db.execute(
            "INSERT INTO ceph_actions (at, username, kind, title, commands, undo, results,"
            " ok) VALUES (1, 'a', 'move-pgs', 'Move 3 PGs', '[]', '[]', ?, 0)",
            (
                json.dumps(
                    [{"line": "a", "ok": True, "said": ""}, {"line": "b", "ok": False, "said": ""}]
                ),
            ),
        )
        r = await c.put(SETTING, json={"enabled": False})
        assert (
            r.status_code == 409 and "an action stopped partway (Move 3 PGs)" in r.json()["detail"]
        )


async def test_the_experimental_switch_carries_over_once(fake, tmp_path, caplog):  # noqa: F811
    app = _app(tmp_path, on=False, features=["cephcare"])  # the old config line
    async with _client(app) as c:
        assert (await c.get("/api/health")).json()["ceph_maintenance"] is True
    assert "take cephcare out of the config" in caplog.text
    store = app.state.services.store
    store.set_setting(switch.KEY, False)
    switch.carry_over(app.state.services)  # once only: switched off stays off
    assert store.get_setting(switch.KEY) is False


async def test_its_alerts_move_to_their_own_rule_once(fake, tmp_path):  # noqa: F811
    from mcui.alerts.service import DISABLED_KEY
    from mcui.alerts.store import Alert, AlertStore

    _setup(tmp_path)
    app = _app(tmp_path, on=False)
    services = app.state.services
    store = services.store
    alerts = AlertStore(store.db, lambda: 1.0)
    alerts.fire(
        Alert(
            "experimental", "cephcare:room", "warning", "About 1 GiB…", "d", "/ceph-care#cc-space"
        )
    )
    alerts.fire(Alert("experimental", "other:thing", "info", "t", "d"))
    store.set_setting(switch.RULES_MOVED, None)
    store.set_setting(DISABLED_KEY, ["experimental"])
    switch.move_rule(services)
    keys = {a["key"] for a in alerts.open().values()}
    assert keys == {"ceph_maintenance:room", "experimental:other:thing"}  # only its own
    assert store.get_setting(DISABLED_KEY) == ["experimental", "ceph_maintenance"]
    switch.move_rule(services)  # once
    assert store.get_setting(DISABLED_KEY) == ["experimental", "ceph_maintenance"]


def _row(db, title, results, ok, undo_results=None, kind="move-pgs"):
    db.execute(
        "INSERT INTO ceph_actions (at, username, kind, title, commands, undo, results,"
        " ok, undo_results) VALUES (1, 'a', ?, ?, '[]', '[\"u\"]', ?, ?, ?)",
        (
            kind,
            title,
            json.dumps([{"line": x, "ok": y, "said": ""} for x, y in results]),
            ok,
            None if undo_results is None else json.dumps(undo_results),
        ),
    )


async def test_an_action_waiting_its_turn_doesnt_run_once_switched_off(fake, tmp_path):  # noqa: F811
    _setup(tmp_path)
    app = _app(tmp_path)
    care = app.state.services.ceph_maintenance
    async with _client(app) as c:
        pause = next(s for s in await _suggestions(c) if s["kind"] == "balancer-pause")
        await care.acting.acquire()  # another action running
        try:
            waiting = asyncio.create_task(c.post(f"{BASE}/actions", json={"id": pause["id"]}))
            waiting_undo = asyncio.create_task(c.post(f"{BASE}/actions/1/undo"))
            await asyncio.sleep(0.05)
            app.state.services.store.set_setting(switch.KEY, False)  # switched off meanwhile
        finally:
            care.acting.release()
        r, u = await waiting, await waiting_undo
    assert r.status_code == 404 and u.status_code == 404
    assert not [a for a in fake.calls() if "balancer" in a and "off" in a]


async def test_one_rule_for_the_alert_and_the_switch(fake, tmp_path):  # noqa: F811
    from mcui.alerts.store import AlertStore

    _setup(tmp_path)
    app = _app(tmp_path)
    db = app.state.services.store.db
    _row(db, "Move 3 PGs", [("a", True), ("b", False)], 0)
    assert "an action stopped partway (Move 3 PGs)" in actions.unfinished(db)
    assert [a.key for a in al._stopped(db)] == ["ceph_maintenance:stopped:1"]
    # its alert acknowledged, as the alert says after finishing by hand: no longer held
    alerts = AlertStore(db, lambda: 1.0)
    alerts.fire(al._stopped(db)[0])
    alerts.acknowledge(next(iter(alerts.open().values()))["id"], "admin")
    assert actions.unfinished(db) == ""
    # without the actions' key there's no Undo, so nothing is held (review)
    _row(db, "Move 2 PGs", [("a", True), ("b", False)], 0)
    assert actions.unfinished(db)
    assert actions.unfinished(db, can_undo=False) == ""
    # an action run after it: dealt with, for both
    _row(db, "Tolerance", [("c", True)], 1, kind="deviation")
    assert actions.unfinished(db) == "" and al._stopped(db) == []


async def test_without_the_actions_key_it_can_be_switched_off(fake, tmp_path):  # noqa: F811
    _setup(tmp_path, actions_key=False)
    app = _app(tmp_path)
    _row(app.state.services.store.db, "Pause", [("off", True)], 1, kind="balancer-pause")
    async with _client(app) as c:
        assert (await c.get(SETTING)).json() == {"enabled": True, "locked": ""}
        assert (await c.put(SETTING, json={"enabled": False})).json()["enabled"] is False


async def test_a_retried_undo_that_ran_nothing_keeps_the_half_done_one(fake, tmp_path):  # noqa: F811
    _setup(tmp_path)
    app = _app(tmp_path)
    db = app.state.services.store.db
    async with _client(app) as c:
        on = [s for s in await _suggestions(c) if s["kind"] == "balancer-pause"][0]
        assert (await c.post(f"{BASE}/actions", json={"id": on["id"]})).json()["ok"]
        half = [{"line": "x", "ok": True, "said": ""}, {"line": "y", "ok": False, "said": ""}]
        db.execute("UPDATE ceph_actions SET undo_results = ?", (json.dumps(half),))
        (tmp_path / "do_balancer_on.txt").write_text("FAIL")  # the retry fails at once
        r = (await c.post(f"{BASE}/actions/1/undo")).json()
    assert r["undo_results"] == half
    assert "undo that action first" in actions.unfinished(db)


async def test_carried_over_on_when_it_has_something_to_undo(fake, tmp_path):  # noqa: F811
    _setup(tmp_path)
    app = _app(tmp_path, on=False)
    services = app.state.services
    _row(services.store.db, "Pause", [("off", True)], 1, kind="balancer-pause")
    services.store.set_setting(switch.KEY, None)  # first start with 0.7.0, no config line
    switch.carry_over(services)
    assert services.store.get_setting(switch.KEY) is True


async def test_an_install_from_0_6_5_starts_with_its_history_and_its_pause(fake, tmp_path):  # noqa: F811
    """The whole upgrade at start: the experimental table renamed with its rows, then the
    switch carried over on (its pause still to undo, though the config line is gone)."""
    from mcui import experimental
    from mcui.ceph_maintenance import tables
    from tests.ceph_maintenance.test_ceph import fast_store

    _setup(tmp_path)
    store = fast_store()
    experimental.tables(store.db, "cephcare", tables.EXPERIMENTAL_STEPS)
    store.db.execute(
        "INSERT INTO exp_cephcare_actions (at, username, kind, title, commands, undo, results,"
        " ok) VALUES (1, 'admin', 'balancer-pause', 'Pause the balancer', '[]', '[\"u\"]',"
        ' \'[{"line": "off", "ok": true, "said": ""}]\', 1)'
    )
    app = _app(tmp_path, on=False, store=store)
    async with _client(app) as c:
        assert (await c.get("/api/health")).json()["ceph_maintenance"] is True
        history = (await c.get(f"{BASE}/actions")).json()["history"]
        assert [(a["id"], a["title"]) for a in history] == [(1, "Pause the balancer")]
        assert (await c.get(SETTING)).json()["locked"].startswith("it has the balancer")
    names = {r[0] for r in store.db.execute("SELECT name FROM sqlite_master")}
    assert "ceph_actions" in names and "exp_cephcare_actions" not in names
