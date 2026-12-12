"""Ceph care C5 (D110): its alerts, through the experimental alert rule. The owner's
choice (2026-12-09): a disk at backfillfull (critical), little room before the first
warning, the balancer left off by Ceph care for a week, Ceph unreadable for 10 minutes,
an action stopped partway."""

from __future__ import annotations

import json
import sqlite3

import pytest

from mcui import experimental
from mcui.alerts.rules import Context
from mcui.alerts.rules import experimental as experimental_rule
from mcui.experimental.cephcare import actions as ac
from mcui.experimental.cephcare import alerts as al
from mcui.experimental.cephcare import capacity as cp
from tests.experimental.cephcare.test_actions import _setup
from tests.experimental.cephcare.test_capacity import build
from tests.experimental.cephcare.test_ceph import _app, fake  # noqa: F401 - fixture

T = 1_800_000_000.0


def _db():
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    experimental.tables(db, "cephcare", ac.TABLE_STEPS)
    return db


def _row(db, *, kind="move-pgs", at=T, ok=1, results=None, undone=None):
    db.execute(
        "INSERT INTO exp_cephcare_actions (at, username, kind, title, commands, undo, results, ok,"
        " undone_at) VALUES (?, 'admin', ?, 'Move 3 PGs', '[]', '[]', ?, ?, ?)",
        (at, kind, json.dumps(results or [{"line": "x", "ok": True, "said": ""}]), ok, undone),
    )


async def _alerts(answer, db=None, watch=None, now=T, unknown=None, opened=None, wait=5.0):
    async def capacity():
        if isinstance(answer, Exception):
            raise answer
        return answer

    return await al.alerts(
        capacity=capacity,
        db=db or _db(),
        watch=watch or al.Watch(),
        unknown=unknown if unknown is not None else set(),
        opened=opened,
        now=lambda: now,
        wait=wait,
    )


def keys(alerts) -> dict[str, str]:
    return {a.key: a.severity for a in alerts}


async def test_a_disk_at_backfillfull_is_critical():
    answer = cp.capacity(*build({"m1": [(1, 100, 91)], "m2": [(2, 100, 60)], "m3": [(3, 100, 60)]}))
    out = await _alerts(answer)
    assert keys(out)["experimental:cephcare:backfillfull:osd.1"] == "critical"
    a = next(a for a in out if "backfillfull" in a.key)
    assert a.title == "osd.1 on m1 is 91.0% full" and a.link == "/ceph-care#cc-space"
    assert "Free space or add a disk now" in a.detail
    # a down disk isn't counted (Ceph raises its own); none past 90%: nothing
    calm = cp.capacity(*build({"m1": [(1, 100, 50)], "m2": [(2, 100, 50)], "m3": [(3, 100, 50)]}))
    assert await _alerts(calm) == []


async def test_little_room_before_the_first_warning():
    near = cp.capacity(*build({f"m{i}": [(i, 100, 83)] for i in range(1, 4)}))
    [a] = [a for a in await _alerts(near) if a.key == "experimental:cephcare:room"]
    assert a.severity == "warning" and "before osd." in a.title and "under 5%" in a.detail
    roomy = cp.capacity(*build({f"m{i}": [(i, 100, 40)] for i in range(1, 4)}))
    assert "experimental:cephcare:room" not in keys(await _alerts(roomy))


async def test_the_real_cluster_is_close_to_its_first_warning(fake, tmp_path):  # noqa: F811
    """Through the app's experimental alert rule, on the owner's recorded cluster: about
    1.9 GiB before osd.2 reaches nearfull, of ~280 GiB in lxd_remote."""
    _setup(tmp_path)
    app = _app(tmp_path)
    ctx = Context(services=app.state.services, open={}, thresholds={})
    out = await experimental_rule(ctx)
    assert keys(out) == {"experimental:cephcare:room": "warning"}
    assert out[0].title.startswith("About 1.9 GiB more data before osd.2 reaches nearfull")


async def test_the_balancer_left_off_for_a_week():
    off = cp.capacity(
        *build({f"m{i}": [(i, 100, 40)] for i in range(1, 4)}, balancer={"active": False})
    )
    db = _db()
    _row(db, kind="balancer-pause", at=T - 6 * 86400)
    assert await _alerts(off, db) == []  # not yet a week
    [a] = await _alerts(off, db, now=T + 2 * 86400)
    assert (
        a.key == "experimental:cephcare:balancer-off"
        and a.title == "The balancer has been off for 8 days"
    )
    on = cp.capacity(*build({f"m{i}": [(i, 100, 40)] for i in range(1, 4)}))
    assert await _alerts(on, db, now=T + 2 * 86400) == []  # turned on by hand since
    db.execute("UPDATE exp_cephcare_actions SET undone_at = 1")
    assert await _alerts(off, db, now=T + 2 * 86400) == []


async def test_ceph_unreadable_for_ten_minutes():
    w = al.Watch()
    unknown: set[str] = set()
    bad = {"error": "Error EACCES: access denied"}
    assert await _alerts(bad, watch=w, now=T, unknown=unknown) == []
    # meanwhile, alerts needing a reading stay as they were
    assert {"experimental:cephcare:backfillfull:", "experimental:cephcare:room"} <= unknown
    [a] = await _alerts(bad, watch=w, now=T + 601)
    assert (
        a.key == "experimental:cephcare:unreadable" and "For 10 minutes: Error EACCES" in a.detail
    )
    good = cp.capacity(*build({f"m{i}": [(i, 100, 40)] for i in range(1, 4)}))
    assert await _alerts(good, watch=w, now=T + 700) == [] and w.failing_since is None


@pytest.mark.parametrize(
    ("results", "ok", "undone", "alerted"),
    [
        (
            [
                {"line": "a", "ok": True, "said": ""},
                {"line": "b", "ok": False, "said": "Error EACCES"},
            ],
            0,
            None,
            True,
        ),
        ([{"line": "a", "ok": False, "said": "no"}], 0, None, False),  # nothing of it ran
        (
            [{"line": "a", "ok": True, "said": ""}, {"line": "b", "ok": False, "said": "x"}],
            0,
            1.0,
            False,
        ),  # undone
        ([{"line": "a", "ok": True, "said": ""}], 1, None, False),  # done
    ],
)
async def test_an_action_stopped_partway(results, ok, undone, alerted):
    db = _db()
    _row(db, ok=ok, results=results, undone=undone)
    out = await _alerts({"error": "down"}, db)  # needs no reading
    assert ("experimental:cephcare:stopped:1" in keys(out)) is alerted
    if alerted:
        assert (
            "then b failed (Error EACCES)" in out[0].detail
            and out[0].link == "/ceph-care#cc-actions"
        )
        assert "acknowledge this alert" in out[0].detail


def _three(used: float) -> dict:
    return cp.capacity(*build({"m1": [(1, 100, used)], "m2": [(2, 100, 50)], "m3": [(3, 100, 50)]}))


async def test_an_open_alert_holds_a_little_past_its_line():
    """Review: a disk at 89.9–90.1% flapped: fired, resolved, fired, each sent out."""
    key = "experimental:cephcare:backfillfull:osd.1"
    assert key not in keys(await _alerts(_three(89.5)))
    assert key in keys(await _alerts(_three(89.5), opened={key: "critical"}))
    assert key not in keys(await _alerts(_three(88.5), opened={key: "critical"}))
    room = "experimental:cephcare:room"
    near = cp.capacity(*build({f"m{i}": [(i, 100, 80.2)] for i in range(1, 4)}))  # ~5.5% room
    assert room not in keys(await _alerts(near))
    assert room in keys(await _alerts(near, opened={room: "warning"}))


async def test_past_nearfull_the_room_alert_is_held_for_cephs_own():
    """Review: it resolved just as a disk reached nearfull, things having got worse."""
    unknown: set[str] = set()
    answer = cp.capacity(*build({f"m{i}": [(i, 100, 86 if i == 1 else 80)] for i in range(1, 4)}))
    out = await _alerts(answer, unknown=unknown)
    assert "experimental:cephcare:room" not in keys(out) and "experimental:cephcare:room" in unknown


async def test_at_full_the_words_say_writes_have_stopped():
    [a] = await _alerts(_three(96))
    assert a.severity == "critical" and "writes to the pools on it are stopped" in a.detail


async def test_unknowns_hold_alerts_across_a_restart_a_slow_ceph_and_an_unread_balancer():
    import asyncio

    # a restart: Ceph still unreadable, the 10 minutes start again, the open alert held
    unknown: set[str] = set()
    assert await _alerts({"error": "down"}, unknown=unknown) == []
    assert {"experimental:cephcare:unreadable", "experimental:cephcare:balancer-off"} <= unknown

    # Ceph slow to answer: no news, nothing judged, the round isn't held up
    async def slow():
        await asyncio.sleep(10)

    unknown = set()
    out = await al.alerts(capacity=slow, db=_db(), watch=al.Watch(), unknown=unknown, wait=0.01)
    assert out == [] and "experimental:cephcare:unreadable" in unknown
    # the balancer's status unread (an optional command): its alert neither fires nor clears
    db = _db()
    _row(db, kind="balancer-pause", at=T - 8 * 86400)
    a = build({f"m{i}": [(i, 100, 40)] for i in range(1, 4)})
    a[4] = None
    unknown = set()
    assert await _alerts(cp.capacity(*a), db, unknown=unknown) == []
    assert "experimental:cephcare:balancer-off" in unknown


async def test_a_failure_in_the_alerts_counts_as_not_reading_ceph():
    w = al.Watch()
    assert await _alerts(RuntimeError("bug"), watch=w) == [] and w.failing_since == T
    [a] = await _alerts(RuntimeError("bug"), watch=w, now=T + 601)
    assert "Ceph care's alerts failed: RuntimeError" in a.detail
    unknown: set[str] = set()
    assert await _alerts({"hosts": "odd", "ratios": {}}, unknown=unknown) == []  # an odd answer
    assert "experimental:cephcare:backfillfull:" in unknown


async def test_a_stopped_undo_and_one_dealt_with_since():
    db = _db()
    _row(db, ok=1, results=[{"line": "a", "ok": True, "said": ""}])
    undo = [{"line": "u1", "ok": True, "said": ""}, {"line": "u2", "ok": False, "said": "x" * 500}]
    db.execute("UPDATE exp_cephcare_actions SET undo_results = ?", (json.dumps(undo),))
    [a] = await _alerts({"error": "down"}, db)
    assert a.detail.startswith("Its undo ran; then u2 failed") and len(a.detail) < 400  # capped
    # an action run after it: it was dealt with, the alert clears
    _row(db, ok=1, results=[{"line": "b", "ok": True, "said": ""}])
    assert await _alerts({"error": "down"}, db) == []
