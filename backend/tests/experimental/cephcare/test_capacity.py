"""Ceph care C2 (D110): where the space goes and why one disk fills first, from answers
recorded on a real cluster (three members of different sizes, three copies; scrubbed) and
a one-machine lab (a copy per disk), and from clusters built here for the other cases."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import httpx
import pytest

from mcui.experimental.cephcare import capacity as cp
from mcui.experimental.cephcare.api import NEEDED, OPTIONAL
from tests.experimental.cephcare.test_ceph import _app, fake  # noqa: F401 - fixture
from tests.test_api import login

FIX = Path(__file__).parent / "fixtures"
NAMES = (
    "osd_df_tree",
    "df_detail",
    "osd_dump",
    "osd_crush_rule",
    "balancer_status",
    "osd_pool_autoscale_status",
    "upmap_max_deviation",
    "pg_ls",
)
GIB = 1024**3


def answers(src: str) -> list:
    return [json.loads((FIX / f"cap_{src}_{n}.json").read_text()) for n in NAMES]


def kinds(r: dict) -> dict[str, dict]:
    return {f["kind"]: f for f in r["findings"]}


def osd(r: dict, name: str) -> dict:
    return next(o for h in r["hosts"] for o in h["osds"] if o["name"] == name)


def test_a_real_cluster_with_members_of_different_sizes():
    r = cp.capacity(*answers("real"))
    assert r["layout"] == {
        "pool": "lxd_remote",
        "copies": 3,
        "erasure": False,
        "domain": "host",
        "buckets": 3,
        "one_each": True,
    }
    k = kinds(r)
    # the fullest disk, and what still fits before the first warning
    assert k["fullest"]["osd"] == "osd.2" and "close to nearfull" in k["fullest"]["text"]
    assert r["headroom"]["first"] == "osd.2" and 0 < r["headroom"]["to_nearfull"] < 3 * GIB
    assert r["headroom"]["to_full"] == r["pools"][0]["max_avail"] > r["headroom"]["to_nearfull"]
    # node-3's extra can't be used by a pool with a copy on every member
    [u] = r["unusable"]
    assert u["host"] == "node-3" and 100 * GIB < u["bytes"] < 125 * GIB
    # osd.2 holds more than its share on its member: PGs and its reweight
    o2 = osd(r, "osd.2")
    assert o2["pool_pgs"] == 43 and o2["fair_pgs"] == pytest.approx(39.6, abs=0.1)
    assert o2["ratio"] > o2["fair_ratio"] + 0.05
    assert "43 of lxd_remote's placement groups" in k["uneven"]["text"]
    assert "reweight is 0.90" in k["uneven"]["text"]
    assert "reweight" not in k  # said once, on the uneven card
    # a failed disk's data has to fit on its member's other disk: it doesn't
    assert k["failure"]["level"] == "warning" and "every disk" in k["failure"]["text"]
    assert osd(r, "osd.4")["if_fails"] > 1
    # PGs of ~2.4 GiB are coarse next to a 112 GiB disk
    assert "2.4 GiB" in k["pg-size"]["text"] and "137" in k["pg-size"]["text"]
    # the balancer is on, says it's done, yet osd.2 is over: the reason given
    assert "osd.2 carries more PGs" in k["balancer"]["text"]
    assert r["balancer"] == {
        "known": True,
        "active": True,
        "mode": "upmap",
        "deviation": 1,
        "result": r["balancer"]["result"],
    }
    assert r["findings"][0]["level"] == "warning"  # the worst first
    assert json.dumps(r, allow_nan=False)


def test_a_lab_with_a_copy_per_disk():
    r = cp.capacity(*answers("lab"))
    assert r["layout"]["domain"] == "osd" and r["layout"]["one_each"]
    k = kinds(r)
    assert k["fullest"]["level"] == "ok" and "Every disk is as full" in k["fullest"]["text"]
    assert k["failure"]["title"] == "A failed disk's data has nowhere else to go"
    assert "within 5 PGs" in k["balancer"]["text"] and k["balancer"]["level"] == "ok"
    assert "uneven" not in k and "one-copy-each" not in k and "pg-size" not in k
    assert all(o["if_fails"] is None for h in r["hosts"] for o in h["osds"])


def build(
    hosts: dict[str, list[tuple[int, float, float]]],
    *,
    copies: int = 3,
    domain: str = "host",
    reweight: dict[int, float] | None = None,
    down: tuple[int, ...] = (),
    balancer: dict | None = None,
    autoscale: list | None = None,
    stray: list[tuple[int, float, float]] = (),
) -> list:
    """A cluster's answers: hosts of (osd id, size GiB, used GiB); one pool holding it all."""
    reweight = reweight or {}
    nodes, osds = [], []
    hid = -2
    for name, disks in hosts.items():
        nodes.append({"id": hid, "name": name, "type": "host", "children": [d[0] for d in disks]})
        hid -= 1
        for i, total, used in disks:
            nodes.append(_osd_node(i, total, used, reweight.get(i, 1.0), i in down))
            osds.append({"osd": i, "up": int(i not in down), "in": 1})
    for i, total, used in stray:
        nodes.append(_osd_node(i, total, used, 1.0, False))
        osds.append({"osd": i, "up": 1, "in": 1})
    every = [d for disks in hosts.values() for d in disks] + list(stray)
    total = sum(t for _, t, _ in every) * GIB
    used = sum(u for _, _, u in every) * GIB
    rule = 0 if domain == "host" else 1
    return [
        {"nodes": nodes},
        {
            "stats": {"total_bytes": total, "total_used_raw_bytes": used},
            "pools": [
                {
                    "id": 1,
                    "name": "data",
                    "stats": {"stored": used / copies, "bytes_used": used, "max_avail": 10 * GIB},
                }
            ],
        },
        {
            "nearfull_ratio": 0.85,
            "backfillfull_ratio": 0.9,
            "full_ratio": 0.95,
            "pools": [
                {
                    "pool": 1,
                    "pool_name": "data",
                    "size": copies,
                    "min_size": 2,
                    "crush_rule": rule,
                    "pg_num": 32,
                    "application_metadata": {"rbd": {}},
                }
            ],
            "osds": osds,
        },
        [
            {
                "rule_id": 0,
                "steps": [
                    {"op": "take"},
                    {"op": "chooseleaf_firstn", "type": "host"},
                    {"op": "emit"},
                ],
            },
            {
                "rule_id": 1,
                "steps": [{"op": "take"}, {"op": "choose_firstn", "type": "osd"}, {"op": "emit"}],
            },
        ],
        balancer
        if balancer is not None
        else {"active": True, "mode": "upmap", "optimize_result": "done"},
        autoscale or [],
        5,
        {"pg_stats": []},
    ]


def _osd_node(i: int, total: float, used: float, rw: float, down: bool) -> dict:
    return {
        "id": i,
        "name": f"osd.{i}",
        "type": "osd",
        "crush_weight": total / 1024,
        "reweight": rw,
        "kb": total * 1024 * 1024,
        "kb_used": used * 1024 * 1024,
        "pgs": 10,
        "status": "down" if down else "up",
        "device_class": "ssd",
    }


def test_more_members_than_copies_spreads_a_failed_disk():
    r = cp.capacity(
        *build(
            {f"m{i}": [(i, 100, 40)] for i in range(1, 5)},
            autoscale=[{"pool_id": 1, "pg_num_ideal": 64, "would_adjust": True}],
        )
    )
    k = kinds(r)
    assert not r["layout"]["one_each"] and r["unusable"] == []
    assert "one-copy-each" not in k
    assert k["failure"]["level"] == "ok" and "about 53.3% full" in k["failure"]["text"]
    assert osd(r, "osd.1")["if_fails"] == pytest.approx(160 / 300)
    assert "towards 64" in k["autoscale"]["text"]


def test_a_failed_disk_past_backfillfull_but_not_over():
    r = cp.capacity(*build({f"m{i}": [(i, 100, 70)] for i in range(1, 5)}))
    text = kinds(r)["failure"]["text"]
    assert "would end up about 93.3% full, past backfillfull" in text  # 70 + 70/3 each


@pytest.mark.parametrize(
    ("used", "level", "said"),
    [
        (96, "critical", "writes to the pools on it are stopped. Free space now"),
        (91, "critical", "at or past backfillfull"),
        (90, "critical", "Free space or add a disk now"),
        (85, "warning", "at or past nearfull"),
        (86, "warning", "past nearfull"),
        (81, "info", "close to nearfull"),
        (50, "ok", "well under nearfull"),
    ],
)
def test_the_fullest_disk_against_the_ratios(used, level, said):
    r = cp.capacity(*build({"m1": [(1, 100, used)], "m2": [(2, 100, 10)], "m3": [(3, 100, 10)]}))
    f = kinds(r)["fullest"]
    assert f["level"] == level and said in f["text"]


def test_too_few_members_a_one_disk_member_and_the_balancer_off():
    r = cp.capacity(
        *build({"m1": [(1, 100, 30)], "m2": [(2, 100, 30)]}, balancer={"active": False})
    )
    k = kinds(r)
    assert k["too-few"]["title"] == "Fewer members than copies"
    assert k["balancer"]["level"] == "warning"


def test_one_copy_per_member_with_equal_members_and_single_disks():
    r = cp.capacity(*build({f"m{i}": [(i, 100, 30)] for i in range(1, 4)}))
    k = kinds(r)
    assert k["one-copy-each"]["level"] == "ok" and r["unusable"] == []
    assert k["failure"]["title"] == "A failed disk's data has nowhere else to go"


def test_a_reweight_alone_a_down_disk_and_a_disk_outside_any_member():
    r = cp.capacity(
        *build(
            {f"m{i}": [(i, 100, 30), (i + 10, 100, 30)] for i in range(1, 5)},
            reweight={11: 0.8},
            down=(12,),
            stray=[(99, 100, 0)],
        )
    )
    k = kinds(r)
    assert k["reweight"]["osd"] == "osd.11" and "20.0% less" in k["reweight"]["text"]
    assert osd(r, "osd.12")["up"] is False and osd(r, "osd.12")["if_fails"] is None
    assert r["hosts"][-1]["name"] == "" and r["hosts"][-1]["osds"][0]["name"] == "osd.99"


@pytest.mark.parametrize(
    "bad",
    ["x", [1], {"nodes": "x"}, {"nodes": [{"type": "host", "children": [5]}, "junk"]}, None],
)
def test_any_json_from_ceph_is_taken(bad):
    r = cp.capacity(bad, bad, bad, bad, bad, bad, bad, bad)
    assert json.dumps(r, allow_nan=False)
    assert r["findings"] == [] or all(f["level"] for f in r["findings"])


def test_sizes_as_the_page_shows_them():
    assert [cp.size(x) for x in (0, 1023, 1536, 150 * GIB, -2 * GIB)] == [
        "0 B",
        "1023 B",
        "1.5 KiB",
        "150 GiB",
        "-2.0 GiB",
    ]


async def _capacity(app, user="admin", pw="adminpw"):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        await login(c, user, pw)
        return await c.get("/api/experimental/cephcare/capacity")


def _file(cmd: tuple[str, ...]) -> str:
    return "_".join(cmd).replace("/", "_") + ".json"  # as the fake ceph looks for it


def _recorded(tmp_path: Path, src: str, names=NAMES) -> None:
    pool = cp.main_pool(json.loads((FIX / f"cap_{src}_df_detail.json").read_text()))
    cmds = (*NEEDED, *OPTIONAL, ("pg", "ls-by-pool", pool))
    for cmd, name in zip(cmds, NAMES, strict=True):
        if name in names:
            shutil.copy(FIX / f"cap_{src}_{name}.json", tmp_path / _file(cmd))


async def test_capacity_api(fake, tmp_path):  # noqa: F811 - the fixture
    _recorded(tmp_path, "real")
    r = (await _capacity(_app(tmp_path))).json()
    assert r["error"] == "" and r["layout"]["pool"] == "lxd_remote"
    assert len(fake.calls()) == 8


async def test_capacity_without_the_optional_answers(fake, tmp_path):  # noqa: F811
    _recorded(tmp_path, "real", NAMES[:4])  # no balancer, autoscaler, deviation or PGs
    r = (await _capacity(_app(tmp_path))).json()
    assert r["error"] == "" and r["hosts"]
    k = kinds(r)
    assert "balancer" not in k and "pg-size" not in k and k["fullest"]["osd"] == "osd.2"


async def test_capacity_says_why_not(fake, tmp_path):  # noqa: F811
    fake.mode("denied")
    r = (await _capacity(_app(tmp_path))).json()
    assert "EACCES" in r["error"] and r["hosts"] == []
    assert (await _capacity(_app(tmp_path), "pat", "patpw")).status_code == 403


def demo_answers() -> list:
    """An invented cluster for the page's demo and screenshot, with the real one's story:
    three members of different sizes, a copy on each, and a small disk carrying three of
    the big pool's PGs more than its share (17 GiB each)."""
    per_host = {"node-1": {0: 21, 1: 43}, "node-2": {2: 24, 3: 40}, "node-3": {4: 32, 5: 32}}
    sizes = {0: 500, 1: 1000, 2: 500, 3: 1000, 4: 1000, 5: 1000}
    pg = 17 * GIB
    acting: list[list[int]] = [[] for _ in range(64)]
    for counts in per_host.values():
        i = 0
        for o, n in counts.items():
            for _ in range(n):
                acting[i].append(o)
                i += 1
    hosts = {
        h: [(o, sizes[o], n * 17 + 2) for o, n in counts.items()] for h, counts in per_host.items()
    }
    a = build(
        hosts,
        balancer={
            "active": True,
            "mode": "upmap",
            "optimize_result": "Unable to find further optimization, or pool(s) pg_num is "
            "decreasing, or distribution is already perfect",
        },
        autoscale=[{"pool_id": 1, "pg_autoscale_mode": "on", "pg_num_ideal": 128}],
    )
    a[1]["pools"][0]["name"] = a[2]["pools"][0]["pool_name"] = "lxd_remote"
    a[2]["pools"][0]["pg_num"] = 64
    a[1]["pools"][0]["stats"]["max_avail"] = 180 * GIB
    a[6] = 1
    a[7] = {
        "pg_stats": [
            {
                "pgid": f"1.{i:x}",
                "state": "active+clean",
                "acting": act,
                "stat_sum": {"num_bytes": pg},
            }
            for i, act in enumerate(acting)
        ]
    }
    return a


def test_the_frontends_demo_is_this_codes_answer():
    """The page's tests and screenshot use this answer. When the words change, regenerate
    it: ``json.dumps({"error": "", **cp.capacity(*demo_answers())}, indent=1)``."""
    path = Path(__file__).parents[4] / "frontend/src/experimental/cephcare/capacity.demo.json"
    assert json.loads(path.read_text()) == {"error": "", **cp.capacity(*demo_answers())}


def test_each_disk_taking_a_failed_disks_data_is_checked():
    """Review: the average of the takers hid one already full."""
    r = cp.capacity(
        *build(
            {"m1": [(1, 100, 88)], "m2": [(2, 100, 50)], "m3": [(3, 100, 50)], "m4": [(4, 100, 50)]}
        )
    )
    f = kinds(r)["failure"]
    assert (
        f["level"] == "warning" and "osd.1 would need more than it can hold" in f["text"]
    )  # 88 + 50/3
    assert osd(r, "osd.2")["fails_to"] == "osd.1" and osd(r, "osd.2")["if_fails"] > 0.9


def test_an_erasure_coded_pool():
    """Review: shards, not copies; the room counted at its real raw rate."""
    a = build({f"m{i}": [(i, 100, 30)] for i in range(1, 7)}, copies=6)
    a[2]["pools"][0]["type"] = 3
    a[5] = [{"pool_id": 1, "raw_used_rate": 1.5}]
    r = cp.capacity(*a)
    assert r["layout"]["erasure"] and r["pools"][0]["erasure"]
    text = kinds(r)["one-copy-each"]["text"]
    assert "erasure coded" in text and "6 shards" in text and "same amount" in text
    # each disk can take 55 GiB more raw before nearfull; 6 disks, 1.5 raw per byte
    assert r["headroom"]["to_nearfull"] == pytest.approx(6 * 55 * GIB / 1.5)


def test_racks_as_the_failure_domain():
    """Review: a rule spreading copies over racks groups disks by rack, not by disk."""
    a = build({f"h{i}": [(i, 100, 40 if i % 2 else 20)] for i in range(1, 7)})
    racks = [
        {"id": -100 - r, "name": f"rack{r}", "type": "rack", "children": [-2 - 2 * r, -3 - 2 * r]}
        for r in range(3)
    ]
    a[0]["nodes"] = racks + a[0]["nodes"]
    a[3][0]["steps"][1]["type"] = "rack"
    r = cp.capacity(*a)
    assert r["layout"]["domain"] == "rack" and r["layout"]["one_each"]
    assert kinds(r)["one-copy-each"]["title"] == "Every rack holds one copy"
    assert osd(r, "osd.1")["fails_to"] == "osd.2"  # its rack's other disk


def test_a_rule_taking_one_device_class():
    """Review: disks the rule can't use aren't counted as room or as failure takers."""
    a = build({f"m{i}": [(i, 100, 60)] for i in range(1, 4)} | {"m4": [(4, 1000, 0)]})
    a[0]["nodes"][-1]["device_class"] = "hdd"
    a[3][0]["steps"][0]["item_name"] = "default~ssd"
    a[0]["nodes"].insert(
        0, {"id": -1, "name": "default", "type": "root", "children": [-2, -3, -4, -5]}
    )
    r = cp.capacity(*a)
    assert r["layout"]["buckets"] == 3 and r["layout"]["one_each"]
    assert kinds(r)["failure"]["title"] == "A failed disk's data has nowhere else to go"
    assert osd(r, "osd.4")["fair_ratio"] == 0.0  # not the pool's: no share claimed


def test_a_new_disk_with_no_size_yet():
    """Review: it made the answer fail, and a failure isn't shared, so every poll reran."""
    r = cp.capacity(
        *build(
            {"m1": [(1, 100, 30)], "m2": [(2, 100, 30)], "m3": [(3, 100, 30)], "m4": [(4, 0, 0)]}
        )
    )
    assert json.dumps(r, allow_nan=False) and r["layout"]["buckets"] == 3


def test_odd_numbers_and_names_from_ceph():
    a = build({f"m{i}": [(i, 100, 30)] for i in range(1, 4)})
    a[0]["nodes"][1]["kb"] = 10**400  # too big for a float
    a[0]["nodes"][3]["kb"] = 1e306  # finite, but not once in bytes
    a[7] = {"pg_stats": [{"pgid": "².1", "acting": [1]}, {"pgid": "9" * 5000 + ".1"}]}
    r = cp.capacity(*a)
    assert json.dumps(r, allow_nan=False)
    assert osd(r, "osd.1")["total"] == 0 and osd(r, "osd.2")["total"] == 0


def test_a_disk_listed_twice_counts_once():
    a = build({"m1": [(1, 100, 30)], "m2": [(2, 100, 30)], "m3": [(3, 100, 30)]})
    a[0]["nodes"][0]["children"].append(2)
    a[0]["nodes"].append(dict(a[0]["nodes"][3]))
    r = cp.capacity(*a)
    assert sum(o["name"] == "osd.2" for h in r["hosts"] for o in h["osds"]) == 1


def test_no_room_to_the_first_warning_once_a_disk_is_past_it():
    """Review: it used to say "0 B more data … reaching nearfull"."""
    r = cp.capacity(*build({"m1": [(1, 100, 91)], "m2": [(2, 100, 50)], "m3": [(3, 100, 50)]}))
    assert r["headroom"]["first"] == "" and r["headroom"]["to_full"] == 10 * GIB
    assert "more data in" not in kinds(r)["fullest"]["text"]


def test_each_autoscale_finding_names_its_pool():
    a = build({f"m{i}": [(i, 100, 30)] for i in range(1, 4)})
    a[2]["pools"].append({**a[2]["pools"][0], "pool": 2, "pool_name": "other"})
    a[5] = [
        {"pool_id": 1, "pg_num_ideal": 64, "would_adjust": True},
        {"pool_id": 2, "pg_num_ideal": 8, "would_adjust": True},
    ]
    r = cp.capacity(*a)
    assert [f["pool"] for f in r["findings"] if f["kind"] == "autoscale"] == ["data", "other"]


async def test_a_failed_command_stops_the_others(fake, tmp_path):  # noqa: F811
    """Review: the rest kept running, holding the two ceph slots status and health share."""
    import time

    (tmp_path / _file(NEEDED[0])).write_text("FAIL")
    for cmd in NEEDED[1:]:
        (tmp_path / _file(cmd)).write_text("HANG")
    t = time.monotonic()
    r = (await _capacity(_app(tmp_path))).json()
    assert "failed" in r["error"] and time.monotonic() - t < 10


async def test_a_failed_answer_is_kept_only_briefly(fake, tmp_path, monkeypatch):  # noqa: F811
    from mcui.experimental.cephcare import api

    clock = [1000.0]
    monkeypatch.setattr(api.time, "monotonic", lambda: clock[0])
    fake.mode("denied")
    app = _app(tmp_path)
    assert (await _capacity(app)).json()["error"]
    fake.mode("ok")
    _recorded(tmp_path, "real")
    clock[0] += api.FRESH + 1  # well inside FRESH_CAPACITY, past FRESH
    assert (await _capacity(app)).json()["error"] == ""


def test_every_disk_past_backfillfull_is_named():
    r = cp.capacity(*build({"m1": [(1, 100, 93)], "m2": [(2, 100, 91)], "m3": [(3, 100, 20)]}))
    f = kinds(r)["fullest"]
    assert f["osd"] == "osd.1" and "Also at or past backfillfull: osd.2." in f["text"]
