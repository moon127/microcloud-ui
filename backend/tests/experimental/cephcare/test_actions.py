"""Ceph care C4 (D110): actions, run with the actions' own key. The commands, the key's
rights, the calm check, the cool-down and undo ran for real in a lab MicroCeph; here,
the rules: who, what, when, and what's kept."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from mcui import experimental
from mcui.experimental.cephcare import actions as ac
from mcui.experimental.cephcare import api
from tests.experimental.cephcare.test_capacity import _recorded
from tests.experimental.cephcare.test_ceph import KEY, _app, fake  # noqa: F401 - fixture
from tests.test_api import login

CLEAN = {
    "pg_ready": True,
    "pg_summary": {"num_pg_by_state": [{"name": "active+clean", "num": 193}]},
}
BASE = "/api/experimental/cephcare"


def _balancer(tmp_path: Path, active: bool) -> None:
    """The fake cluster's balancer, as `balancer status` answers."""
    f = tmp_path / "balancer_status.json"
    b = json.loads(f.read_text())
    b["active"] = active
    f.write_text(json.dumps(b))


def _setup(tmp_path: Path, actions_key: bool = True, pgstat: dict | None = None) -> None:
    _recorded(tmp_path, "real")  # balancer on and done, tolerance 1: pause, then moves
    (tmp_path / "pg_stat.json").write_text(json.dumps(CLEAN if pgstat is None else pgstat))
    if actions_key:
        k = tmp_path / "etc" / "ceph" / "mcui-act.keyring"
        k.write_text(KEY.replace("client.mcui", "client.mcui-act"))
        k.chmod(0o600)


@contextlib.asynccontextmanager
async def _client(app, user="admin", pw="adminpw"):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        c.headers["X-CSRF-Token"] = await login(c, user, pw)
        yield c


@pytest.fixture(autouse=True)
def no_cool(monkeypatch):
    monkeypatch.setattr(ac, "COOL", 0)


async def _suggestions(c) -> list[dict]:
    return (await c.get(f"{BASE}/capacity")).json()["suggestions"]


async def test_run_and_undo_a_pause_then_moves(fake, tmp_path):  # noqa: F811
    _setup(tmp_path)
    app = _app(tmp_path)
    async with _client(app) as c:
        a = (await c.get(f"{BASE}/actions")).json()
        assert a["key"]["ok"] and a["key"]["client"] == "client.mcui-act" and a["history"] == []
        assert 'allow command "osd pg-upmap-items"' in a["caps"]
        sug = await _suggestions(c)
        pause = next(s for s in sug if s["kind"] == "balancer-pause")
        move_on = next(s for s in sug if s["kind"] == "move-pgs")
        assert not move_on["runnable"]  # not while the balancer is on (review)
        r = await c.post(f"{BASE}/actions", json={"id": pause["id"]})
        assert (
            r.status_code == 200
            and r.json()["ok"]
            and r.json()["results"][0]["said"] == "done balancer off"
        )
        _balancer(tmp_path, active=False)
        # Ceph care paused it: "turn it on" isn't offered (it would undo the moves)
        sug = await _suggestions(c)
        assert "balancer-on" not in [s["kind"] for s in sug]
        move = next(s for s in sug if s["kind"] == "move-pgs")
        done = (await c.post(f"{BASE}/actions", json={"id": move["id"]})).json()
        assert done["ok"] and len(done["results"]) == 3
        assert all(x["said"].startswith("done osd pg-upmap-items 1.") for x in done["results"])
        hist = (await c.get(f"{BASE}/actions")).json()["history"]
        assert [h["kind"] for h in hist] == ["move-pgs", "balancer-pause"]
        # the pause can't be undone before the moves after it (review)
        r = await c.post(f"{BASE}/actions/{hist[1]['id']}/undo")
        assert r.status_code == 409 and r.json()["detail"].startswith("undo the later action first")
        u = (await c.post(f"{BASE}/actions/{done['id']}/undo")).json()
        assert u["undone_by"] == "admin" and all(
            x["said"].startswith("done osd rm-pg-upmap-items") for x in u["undo_results"]
        )
        assert (await c.post(f"{BASE}/actions/{done['id']}/undo")).json()[
            "detail"
        ] == "already undone"
    ran = [
        " ".join(a[a.index("--connect-timeout") + 2 :])
        for a in fake.calls()
        if "--format" not in a and a != ["--version"]
    ]
    assert ran[0] == "balancer off" and ran[1].startswith("osd pg-upmap-items")
    # every change ran with the actions' key, never the read-only one
    for a in fake.calls():
        if "--format" not in a and a != ["--version"]:
            assert a[a.index("-n") + 1] == "client.mcui-act"
    audit = app.state.services.store.audit_entries()
    assert [e["action"] for e in audit[:3]] == [
        "cephcare.undo",
        "cephcare.action",
        "cephcare.action",
    ]
    assert audit[1]["detail"]["title"].startswith("Move 3 of lxd_remote")


@pytest.mark.parametrize(
    ("pgstat", "osd", "why"),
    [
        (
            {
                "pg_summary": {
                    "num_pg_by_state": [
                        {"name": "active+clean", "num": 190},
                        {"name": "active+remapped+backfilling", "num": 3},
                    ]
                }
            },
            None,
            "not every placement group is active+clean (3 active+remapped+backfilling)",
        ),
        ({}, None, "couldn't read the placement groups' states"),
        (None, "down", "is down or out"),
        (None, "full", "at or past backfillfull"),
    ],
)
async def test_only_when_the_cluster_is_calm(fake, tmp_path, pgstat, osd, why):  # noqa: F811
    _setup(tmp_path, pgstat=pgstat)
    if osd:
        tree = json.loads((tmp_path / "osd_df_tree.json").read_text())
        n = next(n for n in tree["nodes"] if n["name"] == "osd.6")
        if osd == "down":  # the map says who's up
            dump = json.loads((tmp_path / "osd_dump.json").read_text())
            next(o for o in dump["osds"] if o["osd"] == 6)["up"] = 0
            (tmp_path / "osd_dump.json").write_text(json.dumps(dump))
        else:
            n["kb_used"] = n["kb"] * 0.91
        (tmp_path / "osd_df_tree.json").write_text(json.dumps(tree))
    app = _app(tmp_path)
    async with _client(app) as c:
        sug = await _suggestions(c)
        runnable = [s for s in sug if s["runnable"]]
        if not runnable:  # a down or full disk already stops the moves being suggested
            assert osd
            return
        r = await c.post(f"{BASE}/actions", json={"id": runnable[0]["id"]})
        assert r.status_code == 409 and why in r.json()["detail"]
    assert not [a for a in fake.calls() if "--format" not in a and a != ["--version"]]


async def test_refusals(fake, tmp_path, monkeypatch):  # noqa: F811
    _setup(tmp_path)
    app = _app(tmp_path)
    async with _client(app) as c:
        sug = await _suggestions(c)
        assert (
            (await c.post(f"{BASE}/actions", json={"id": "0123456789abcdef"}))
            .json()["detail"]
            .startswith("that suggestion isn't there")
        )
        assert (await c.post(f"{BASE}/actions", json={"id": "x; rm -rf /"})).status_code == 422
        by_hand = next(s for s in sug if not s["runnable"])
        assert (await c.post(f"{BASE}/actions", json={"id": by_hand["id"]})).json()[
            "detail"
        ] == "that suggestion is one to do by hand"
        assert (await c.post(f"{BASE}/actions/999/undo")).json()["detail"] == "no such action"
        # the cool-down
        pause = next(s for s in sug if s["kind"] == "balancer-pause")
        assert (await c.post(f"{BASE}/actions", json={"id": pause["id"]})).status_code == 200
        monkeypatch.setattr(ac, "COOL", 30)
        move = next(s for s in await _suggestions(c) if s["kind"] == "move-pgs")
        r = await c.post(f"{BASE}/actions", json={"id": move["id"]})
        assert r.status_code == 409 and "give Ceph 30 s" in r.json()["detail"]
    # cluster readers who aren't admins: nothing of it
    store = app.state.services.store
    store.add_user("viewer", "viewerpw", "viewer")
    async with _client(app, "viewer", "viewerpw") as c:
        assert (await c.get(f"{BASE}/actions")).status_code == 403
        assert (await c.post(f"{BASE}/actions", json={"id": pause["id"]})).status_code == 403
        assert (await c.post(f"{BASE}/actions/1/undo")).status_code == 403


async def test_no_actions_without_their_key(fake, tmp_path):  # noqa: F811
    _setup(tmp_path, actions_key=False)
    app = _app(tmp_path)
    async with _client(app) as c:
        a = (await c.get(f"{BASE}/actions")).json()
        assert not a["key"]["ok"] and "no key at" in a["key"]["problem"]
        sug = await _suggestions(c)
        r = await c.post(f"{BASE}/actions", json={"id": sug[0]["id"]})
        assert r.status_code == 409 and r.json()["detail"].startswith("actions aren't allowed here")
        assert (await c.post(f"{BASE}/actions/1/undo")).status_code == 409


async def test_a_failed_line_stops_the_rest(fake, tmp_path):  # noqa: F811
    _setup(tmp_path)
    (tmp_path / "do_balancer_off.txt").write_text("FAIL")
    app = _app(tmp_path)
    async with _client(app) as c:
        pause = next(s for s in await _suggestions(c) if s["kind"] == "balancer-pause")
        d = (await c.post(f"{BASE}/actions", json={"id": pause["id"]})).json()
        assert not d["ok"] and d["results"] == [
            {
                "line": "sudo microceph.ceph balancer off",
                "ok": False,
                "said": "Error EACCES: access denied",
            }
        ]
        assert (await c.post(f"{BASE}/actions/{d['id']}/undo")).json()[
            "detail"
        ] == "nothing of it ran, so there's nothing to undo"
    assert app.state.services.store.audit_entries()[0]["ok"] is False


def test_only_the_lines_an_action_may_run():
    ok = [
        "osd pg-upmap-items 1.1f 2 9",
        "osd pg-upmap-items 5.b 3 6 4 1",
        "osd rm-pg-upmap-items 1.5",
        "balancer on",
        "balancer off",
        "balancer mode upmap",
        "config set mgr mgr/balancer/upmap_max_deviation 1",
        "config rm mgr mgr/balancer/upmap_max_deviation",
    ]
    for line in ok:
        assert ac.args_of(ac.PREFIX + line) == line.split(" ")
    bad = [
        "sudo microceph disk add /dev/sdX",
        "sudo microceph.ceph osd set noout",
        "sudo microceph.ceph osd pg-upmap-items 1.0;reboot 2 9",
        "sudo microceph.ceph osd pg-upmap-items 1.0 2",
        "sudo microceph.ceph balancer optimize x",
        "sudo microceph.ceph config set mgr mgr/balancer/mode none",
        "sudo microceph.ceph balancer mode upmap ",
        "ceph balancer on",
    ]
    for line in bad:
        with pytest.raises(ac.Refused):
            ac.args_of(line)


def test_undo_with_nothing_to_undo_and_odd_states():
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    experimental.tables(db, "cephcare", ac.TABLE_STEPS)
    db.execute(
        "INSERT INTO exp_cephcare_actions (at, username, kind, title, commands, undo, results, ok)"
        " VALUES (1, 'a', 'x', 't', '[]', '[]', '[]', 1)"
    )
    import asyncio

    with pytest.raises(ac.Refused, match="no undo"):
        asyncio.run(ac.undo(db=db, audit=print, act=None, username="a", action_id=1))  # type: ignore[arg-type]
    assert ac.calm({"error": "boom"}, None) == "couldn't read Ceph: boom"
    assert ac.calm(
        {"ratios": {}, "hosts": []}, {"pg_summary": {"num_pg_by_state": "x"}}
    ).startswith("couldn't read")
    assert not ac.paused(db)
    assert ac.with_history({"suggestions": [{"kind": "balancer-on"}]}, db)["suggestions"] == [
        {"kind": "balancer-on"}
    ]
    assert api.FRESH > 0


async def test_moves_wait_for_the_balancer_to_be_off(fake, tmp_path):  # noqa: F811
    """Review: the server ran a move with the balancer still on, which removes it."""
    _setup(tmp_path)
    app = _app(tmp_path)
    async with _client(app) as c:
        move = next(s for s in await _suggestions(c) if s["kind"] == "move-pgs")
        assert not move["runnable"]
        r = await c.post(f"{BASE}/actions", json={"id": move["id"]})
        assert r.status_code == 409


def test_the_server_checks_the_balancer_itself():
    """Even a runnable move is refused while Ceph says the balancer is on."""
    import asyncio

    async def fresh():
        return {
            "suggestions": [
                {"id": "a" * 16, "kind": "move-pgs", "runnable": True, "commands": [], "undo": []}
            ],
            "balancer": {"active": True},
        }

    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    experimental.tables(db, "cephcare", ac.TABLE_STEPS)
    with pytest.raises(ac.Refused, match="the balancer is on"):
        asyncio.run(
            ac.run(db=db, audit=print, act=None, read=None, fresh=fresh, username="a", sid="a" * 16)  # type: ignore[arg-type]
        )


async def test_undo_only_what_ran_and_the_cool_down_after_an_undo(fake, tmp_path, monkeypatch):  # noqa: F811
    _setup(tmp_path)
    _balancer(tmp_path, active=False)  # off already: moves can run
    app = _app(tmp_path)
    async with _client(app) as c:
        move = next(s for s in await _suggestions(c) if s["kind"] == "move-pgs")
        second = move["commands"][1].split()[4]
        (tmp_path / f"do_osd_pg-upmap-items_{second}_2_9.txt").write_text("FAIL")
        d = (await c.post(f"{BASE}/actions", json={"id": move["id"]})).json()
        assert not d["ok"] and [x["ok"] for x in d["results"]] == [True, False]
        u = (await c.post(f"{BASE}/actions/{d['id']}/undo")).json()
        # only the move that ran is undone, not the ones that never happened (review)
        assert [x["line"] for x in u["undo_results"]] == [move["undo"][0]]
        monkeypatch.setattr(ac, "COOL", 30)
        again = next(s for s in await _suggestions(c) if s["kind"] == "move-pgs")
        r = await c.post(f"{BASE}/actions", json={"id": again["id"]})
        assert r.status_code == 409 and "give Ceph 30 s" in r.json()["detail"]  # the undo counts
        assert (await c.post(f"{BASE}/actions/99999999999999999999/undo")).status_code == 422


async def test_what_ran_is_kept_whatever_happens(fake, tmp_path, monkeypatch):  # noqa: F811
    """Review: an exception after a line had run left no row, no undo and no audit."""
    from mcui.experimental.cephcare.ceph import Ceph

    _setup(tmp_path)
    _balancer(tmp_path, active=False)
    real = Ceph.do
    calls = {"n": 0}

    async def flaky(self, *args):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("Too many open files")
        return await real(self, *args)

    monkeypatch.setattr(Ceph, "do", flaky)
    app = _app(tmp_path)
    async with _client(app) as c:
        move = next(s for s in await _suggestions(c) if s["kind"] == "move-pgs")
        d = (await c.post(f"{BASE}/actions", json={"id": move["id"]})).json()
    assert [x["ok"] for x in d["results"]] == [True, False]
    assert d["results"][1]["said"] == "OSError: Too many open files"
    assert app.state.services.store.audit_entries()[0]["action"] == "cephcare.action"


async def test_without_the_actions_key_turning_the_balancer_on_is_offered(fake, tmp_path):  # noqa: F811
    """Review: a pause left behind when the key was removed hid "turn it on" for good."""
    _setup(tmp_path)
    app = _app(tmp_path)
    async with _client(app) as c:
        pause = next(s for s in await _suggestions(c) if s["kind"] == "balancer-pause")
        assert (await c.post(f"{BASE}/actions", json={"id": pause["id"]})).status_code == 200
        _balancer(tmp_path, active=False)
        app.state.services.experimental["cephcare"].forget()
        assert "balancer-on" not in [s["kind"] for s in await _suggestions(c)]
        (tmp_path / "etc" / "ceph" / "mcui-act.keyring").unlink()
        app.state.services.experimental["cephcare"].forget()
        assert "balancer-on" in [s["kind"] for s in await _suggestions(c)]


def test_scrubbing_is_calm():
    answer = {"ratios": {"backfillfull": 0.9}, "hosts": []}
    st = {
        "pg_summary": {
            "num_pg_by_state": [
                {"name": "active+clean", "num": 9},
                {"name": "active+clean+scrubbing+deep", "num": 1},
                {"name": "active+clean+snaptrim", "num": 1},
            ]
        }
    }
    assert ac.calm(answer, st) == ""
    st["pg_summary"]["num_pg_by_state"].append({"name": "active+clean+remapped", "num": 1})
    assert "1 active+clean+remapped" in ac.calm(answer, st)


async def test_an_answer_begun_before_an_action_isnt_kept():
    """Review: a read running across an action kept its old answer for a minute."""
    import asyncio

    shared = api.Shared(60)
    gate = asyncio.Event()

    async def slow():
        await gate.wait()
        return {"old": True}

    task = asyncio.create_task(shared.get(slow))
    await asyncio.sleep(0)
    shared.value, shared.generation = None, shared.generation + 1  # forget(), mid-read
    gate.set()
    assert await task == {"old": True} and shared.value is None
