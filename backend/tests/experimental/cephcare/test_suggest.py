"""Ceph care C3 (D110): suggestions with their commands. The commands were run for real in
a lab MicroCeph with three members of two disks each (moves, kept moves, undo; the
balancer removing hand-made moves when on): here, what's suggested and when."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcui.experimental.cephcare import capacity as cp
from mcui.experimental.cephcare import suggest as sg
from tests.experimental.cephcare.test_capacity import GIB, NAMES, build

FIX = Path(__file__).parent / "fixtures"
C = sg.CEPH


def answers(src: str) -> list:
    return [json.loads((FIX / f"cap_{src}_{n}.json").read_text()) for n in NAMES]


def kinds(r: dict) -> list[str]:
    return [s["kind"] for s in r["suggestions"]]


def moves(r: dict) -> list[dict]:
    return [s for s in r["suggestions"] if s["kind"] == "move-pgs"]


def test_move_commands_keep_the_moves_already_there():
    # nothing there: add the move; undo clears it
    assert sg.move_command("1.5", [], 2, 9) == (
        f"{C} osd pg-upmap-items 1.5 2 9",
        f"{C} osd rm-pg-upmap-items 1.5",
    )
    # a move on another member is kept beside the new one, and put back by the undo
    assert sg.move_command("5.b", [(3, 6)], 4, 1) == (
        f"{C} osd pg-upmap-items 5.b 3 6 4 1",
        f"{C} osd pg-upmap-items 5.b 3 6",
    )
    # a copy moved onto the disk earlier is moved on by that pair instead
    assert sg.move_command("1.7", [(3, 2), (5, 6)], 2, 9) == (
        f"{C} osd pg-upmap-items 1.7 3 9 5 6",
        f"{C} osd pg-upmap-items 1.7 3 2 5 6",
    )
    # …and when that sends it back where it came from, the earlier move just goes
    assert sg.move_command("5.1", [(1, 4)], 4, 1) == (
        f"{C} osd rm-pg-upmap-items 5.1",
        f"{C} osd pg-upmap-items 5.1 1 4",
    )


def test_only_plain_pg_ids_reach_a_command():
    """Review: the lines are pasted into a root shell."""
    bad = ["1.0;$(curl x|sh)", "1.0\nrm -rf /", "1.0 9 9", "1.`id`", "².1", "1.0x", "1"]
    pgs = {"pg_stats": [{"pgid": b, "state": "active+clean", "up": [1]} for b in bad]}
    pgs["pg_stats"] += [{"pgid": "1.1f", "state": "active+clean", "up": [1, True, "x", 2]}]
    [p] = sg.pgs_of(pgs, 1)
    assert p.pgid == "1.1f" and p.up == [1, 2]


def test_odd_answers_for_pgs_and_moves():
    pgs = {
        "pg_stats": [
            {"pgid": "1.0", "state": "active+clean", "up": [1], "stat_sum": {"num_bytes": 10**400}},
            {
                "pgid": "1.1",
                "state": "active+clean",
                "up": [1],
                "stat_sum": {"num_bytes": float("inf")},
            },
            {"pgid": "1.2", "state": "active+clean", "up": [1], "stat_sum": {"num_bytes": -5}},
            "junk",
            {"pgid": "2.0", "up": [1]},
        ]
    }
    assert [p.bytes for p in sg.pgs_of(pgs, 1)] == [0.0, 0.0, 0.0]
    items, skip = sg.upmaps(
        {
            "pg_upmap_items": [
                {"pgid": "1.0", "mappings": [{"from": 1, "to": "x"}, {"from": 2, "to": 3}]},
                {"pgid": "1.3", "mappings": [{"from": 2, "to": 3}]},
            ],
            "pg_upmap": [{"pgid": "1.1"}],
        }
    )
    # a pair that can't be read: the PG is left alone, or the undo would lose it (review)
    assert items["1.3"] == [(2, 3)] and skip == {"1.0", "1.1"}
    assert sg.pgs_of(None, 1) == [] and sg.upmaps(None) == ({}, set())


def test_the_real_cluster_turn_the_balancer_off_then_move():
    r = cp.capacity(*answers("real"))
    assert kinds(r) == ["balancer-pause", "move-pgs", "failure-room", "use-spare"]
    pause, move = r["suggestions"][:2]
    assert pause["title"] == "Turn the balancer off, to move PGs by hand"
    assert pause["commands"] == [f"{C} balancer off"] and pause["undo"] == [f"{C} balancer on"]
    assert "for every pool" in pause["effect"]
    assert move["title"] == "Move 3 of lxd_remote's PGs from osd.2 to osd.9 on node-2"
    assert all(
        c.startswith(f"{C} osd pg-upmap-items 1.") and c.endswith(" 2 9") for c in move["commands"]
    )
    assert all(u.startswith(f"{C} osd rm-pg-upmap-items 1.") for u in move["undo"])
    assert "osd.2 from 84.4% to about 77.6%" in move["effect"]
    assert "never has a copy fewer" in move["effect"]
    assert (
        move["before"].startswith("Turn the balancer off first") and "Right now" in move["before"]
    )
    room = r["suggestions"][2]
    assert "Free about 179 GiB of stored data" in room["effect"]
    assert (
        "a new disk of at least" in room["effect"] and "sudo microceph disk list" in room["before"]
    )
    assert room["commands"] == [sg.DISK_ADD] and room["undo"] == []
    assert "112 GiB to node-1 and 112 GiB to node-2" in r["suggestions"][3]["effect"]


def test_the_lab_tightens_the_balancer_first():
    """The lab's balancer stops at 5 PGs from its target: that first, no moves by hand."""
    r = cp.capacity(*answers("lab3"))
    assert kinds(r) == ["deviation", "failure-room", "use-spare"]
    d = r["suggestions"][0]
    assert d["commands"] == [f"{C} config set mgr mgr/balancer/upmap_max_deviation 1"]
    assert d["undo"] == [f"{C} config set mgr mgr/balancer/upmap_max_deviation 5"]  # as it was


def test_the_lab_once_the_balancer_can_do_no_more():
    a = answers("lab3")
    a[6] = 1
    r = cp.capacity(*a)
    assert kinds(r)[0] == "balancer-pause"
    pgids = [c.split()[4] for m in moves(r) for c in m["commands"]]
    assert pgids and len(pgids) == len(set(pgids))  # never the same PG twice
    # moves on another member's disks aren't "counted above"
    assert not any("counting the moves above" in m["effect"] for m in moves(r))


def _two_disks(balancer: dict | None, deviation: int = 1, **kw) -> list:
    """Three members of two disks: one small disk carrying more than its share; 3 GiB PGs."""
    a = build(
        {
            "m1": [(1, 100, 80), (4, 50, 45)],
            "m2": [(2, 100, 60), (5, 50, 30)],
            "m3": [(3, 100, 60), (6, 50, 30)],
        },
        balancer=balancer,
        **kw,
    )
    acting = [[4 if i < 18 else 1, 2 if i % 3 else 5, 3 if i % 3 else 6] for i in range(32)]
    a[7] = {
        "pg_stats": [
            {
                "pgid": f"1.{i:x}",
                "state": "active+clean",
                "up": up,
                "stat_sum": {"num_bytes": 3 * GIB},
            }
            for i, up in enumerate(acting)
        ]
    }
    a[6] = deviation
    return a


STUCK = {"active": True, "no_optimization_needed": True, "mode": "upmap"}


def test_one_step_at_a_time_with_the_balancer():
    working = {"active": True, "mode": "upmap", "optimize_result": "Optimization plan created"}
    r = cp.capacity(*_two_disks(working))
    assert moves(r) == [] and "balancer-pause" not in kinds(r)  # it's doing it itself
    # off: turn it on, or (one or the other) keep it off and move by hand: one turned off
    # to move PGs by hand looks the same, and its moves must stay on offer (C4's lab run)
    r = cp.capacity(*_two_disks({"active": False, "mode": "crush-compat"}))
    assert kinds(r)[:2] == ["balancer-on", "move-pgs"]
    assert "one or the other" in r["suggestions"][0]["why"]
    assert r["suggestions"][1]["before"].startswith("Leave the balancer off")
    assert r["suggestions"][0]["commands"] == [f"{C} balancer mode upmap", f"{C} balancer on"]
    assert r["suggestions"][0]["undo"] == [f"{C} balancer off", f"{C} balancer mode crush-compat"]
    # on, stuck, but still tolerant: tighten it first
    r = cp.capacity(*_two_disks(STUCK, deviation=5))
    assert kinds(r)[0] == "deviation" and moves(r) == []
    # on, stuck, as close as it goes: turn it off, then move by hand
    r = cp.capacity(*_two_disks(STUCK))
    assert kinds(r)[:2] == ["balancer-pause", "move-pgs"]
    # its status unread (a failed run): no balancer advice and no moves (review)
    r = cp.capacity(*_two_disks({}))
    assert moves(r) == [] and not {"balancer-on", "deviation", "balancer-pause"} & set(kinds(r))


def test_no_moves_while_pgs_are_changing_or_a_disk_is_down():
    a = _two_disks(STUCK)
    a[2]["pools"][0] |= {"pg_num": 32, "pg_num_target": 16}  # a merge under way (review)
    assert moves(cp.capacity(*a)) == []
    a = _two_disks(STUCK)
    a[5] = [{"pool_id": 1, "pg_num_ideal": 64, "would_adjust": True}]
    assert moves(cp.capacity(*a)) == []
    r = cp.capacity(*_two_disks(STUCK, down=(6,)))
    # a member looks smaller than it is: no moves, no sizes to add (review)
    assert not {"move-pgs", "failure-room", "use-spare"} & set(kinds(r))


def test_no_moves_where_they_dont_apply():
    a = _two_disks(STUCK)
    a[2]["pools"][0]["type"] = 3  # erasure coded: shards, not copies
    assert moves(cp.capacity(*a)) == []
    a = _two_disks(STUCK)
    a[2]["pg_upmap"] = [{"pgid": f"1.{i:x}"} for i in range(32)]  # whole mappings: left alone
    assert moves(cp.capacity(*a)) == []
    # four members of one disk each: no member to move within; a tolerant working balancer
    # can be asked to even them out more closely
    r = cp.capacity(*build({f"m{i}": [(i, 100, 80 if i == 1 else 40)] for i in range(1, 5)}))
    assert kinds(r) == ["deviation"]


def test_moves_on_one_member_count_each_other():
    """Review: two full disks each planned as if alone, overfilling the one taking it."""
    a = build(
        {
            "m1": [(1, 100, 82), (2, 100, 82), (3, 100, 40), (4, 100, 60)],
            "m2": [(5, 400, 264)],
            "m3": [(6, 400, 264)],
        },
        balancer=STUCK,
    )
    pgs = []
    for i in range(80):
        first = [1] * 22 + [2] * 22 + [3] * 18 + [4] * 18
        pgs.append(
            {
                "pgid": f"1.{i:x}",
                "state": "active+clean",
                "up": [first[i], 5, 6],
                "stat_sum": {"num_bytes": 3 * GIB},
            }
        )
    a[7] = {"pg_stats": pgs}
    a[6] = 1
    r = cp.capacity(*a)
    onto: dict[str, float] = {}
    for m in moves(r):
        to = m["title"].split(" to ")[1].split(" on ")[0]
        onto[to] = onto.get(to, 0) + 3 * len(m["commands"])
    # osd.3 is 26 GiB under its share (66 of 264 on 400): never sent much more than that
    assert onto.get("osd.3", 0) <= 26 + 1.5
    assert any("(counting the moves above)" in m["effect"] for m in moves(r)[1:])


def test_the_taking_disk_is_never_pushed_past_nearfull():
    a = build(
        {"m1": [(1, 100, 92), (4, 100, 83)], "m2": [(2, 200, 175)], "m3": [(3, 200, 175)]},
        balancer=STUCK,
    )
    a[7] = {
        "pg_stats": [
            {
                "pgid": f"1.{i:x}",
                "state": "active+clean",
                "up": [1 if i < 17 else 4, 2, 3],
                "stat_sum": {"num_bytes": 5 * GIB},
            }
            for i in range(33)
        ]
    }
    a[6] = 1
    # osd.4 has 2 GiB of room below nearfull and each PG is 5 GiB: nothing is moved
    assert moves(cp.capacity(*a)) == []
    a[7]["pg_stats"] = [dict(p, stat_sum={"num_bytes": GIB}) for p in a[7]["pg_stats"]]
    [m] = moves(cp.capacity(*a))  # 1 GiB PGs: up to the room there is
    assert float(m["effect"].split(", osd.4 from ")[1].split("to about ")[1].split("%")[0]) < 85


def test_a_suggestion_moves_a_few_pgs_at_most(monkeypatch):
    monkeypatch.setattr(sg, "MAX_MOVES", 1)
    [move] = moves(cp.capacity(*_two_disks(STUCK)))
    assert len(move["commands"]) == 1 and len(move["undo"]) == 1


def test_a_line_that_isnt_a_plain_command_is_never_suggested(monkeypatch):
    monkeypatch.setattr(sg, "CEPH", "sudo microceph.ceph; reboot")
    monkeypatch.setattr(sg, "DISK_ADD", "sudo microceph disk add $(x)")
    assert cp.capacity(*_two_disks(STUCK))["suggestions"] == []


@pytest.mark.parametrize("line", ["sudo microceph.ceph osd pg-upmap-items 1.0 2 9", sg.DISK_ADD])
def test_the_commands_we_make_are_plain(line):
    assert sg.SAFE.fullmatch(line)
