"""Ceph maintenance C1 (D110): Ceph's health checks explained, from answers recorded on a real
cluster (healthy) and a one-node lab cluster made unhealthy on purpose (scrubbed)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import httpx
import pytest

from mcui.ceph_maintenance import health as hc
from tests.ceph_maintenance.test_ceph import _app, fake  # noqa: F401 - fixture
from tests.test_api import login

FIX = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text())


def explained(state: str) -> dict:
    return hc.health(load(f"{state}_health_detail"), load(f"{state}_status"))


def test_a_healthy_cluster():
    h = explained("real")
    assert h["status"] == "HEALTH_OK" and h["checks"] == []
    now = h["now"]
    assert now["osds"]["up"] == now["osds"]["in"] == now["osds"]["total"] > 0
    assert now["mons"] == {"total": 3, "quorum": 3}
    assert [s["state"] for s in now["pgs"]["states"]] == ["active+clean"]
    assert now["pgs"]["states"][0]["ok"] and now["pgs"]["total"] == now["pgs"]["states"][0]["count"]


def test_warnings_are_explained():
    h = explained("lab_warn")
    by = {c["code"]: c for c in h["checks"]}
    assert set(by) == {"OSDMAP_FLAGS", "OSD_NEARFULL", "POOL_NEARFULL", "POOL_NO_REDUNDANCY"}
    near = by["OSD_NEARFULL"]
    assert near["known"] and near["severity"] == "warning"
    assert near["title"] == "A disk (OSD) is nearly full"
    assert "95%" in near["matters"] and "balancer" in near["todo"]
    assert near["detail"] == ["osd.1 is near full", "osd.2 is near full", "osd.3 is near full"]
    assert near["docs"].endswith("health-checks/#osd-nearfull")
    assert "osd unset noout" in by["OSDMAP_FLAGS"]["todo"]


def test_down_disk_degraded_data_muted_and_crashed():
    h = explained("lab_down")
    codes = [c["code"] for c in h["checks"]]
    # data at risk first, then what can become that, the rest, and the muted one last
    assert codes == [
        "OSD_DOWN",
        "PG_DEGRADED",
        "OSD_NEARFULL",
        "POOL_NEARFULL",
        "POOL_NO_REDUNDANCY",
        "RECENT_CRASH",
        "OSDMAP_FLAGS",
        "POOL_APP_NOT_ENABLED",
    ]
    assert h["checks"][-1]["muted"]
    now = h["now"]
    assert now["osds"] == {"total": 3, "up": 2, "in": 3}
    states = {s["state"]: s for s in now["pgs"]["states"]}
    bad = states["active+undersized+degraded"]
    assert not bad["ok"]
    assert {"word": "degraded", "means": "a copy short"} in bad["words"]
    assert states["active+clean"]["ok"]
    assert now["pgs"]["states"][-1]["ok"]  # the healthy ones last
    assert now["recovery"]["degraded_ratio"] > 0


def test_full_is_an_error_and_comes_first():
    h = explained("lab_full")
    assert h["status"] == "HEALTH_ERR"
    first = h["checks"][0]
    assert first["code"] == "OSD_FULL" and first["severity"] == "error"
    assert "writes" in first["matters"]


def test_unknown_checks_long_details_and_odd_answers():
    detail = {"message": "x"}
    h = hc.health(
        {
            "status": "HEALTH_WARN",
            "checks": {
                "NEW_THING": {
                    "severity": "HEALTH_WARN",
                    "summary": {"message": "something new"},
                    "detail": [detail] * (hc.MAX_DETAIL + 7),
                },
                "BAD": "not a dict",
            },
        },
        {"pgmap": {"pgs_by_state": ["junk", {"state_name": "active+clean+weird", "count": True}]}},
    )
    [c] = h["checks"]
    assert not c["known"] and c["title"] == "" and c["summary"] == "something new"
    assert len(c["detail"]) == hc.MAX_DETAIL and c["more"] == 7
    assert c["docs"].endswith("#new-thing")
    [s] = h["now"]["pgs"]["states"]
    assert s["count"] == 0 and not s["ok"]  # a bool isn't a count; an unknown word isn't fine
    assert {"word": "weird", "means": ""} in s["words"]
    assert hc.health(None, None) == {
        "status": "",
        "checks": [],
        "now": {
            "osds": {"total": 0, "up": 0, "in": 0},
            "mons": {"total": 0, "quorum": 0},
            "pgs": {"total": 0, "states": []},
            "recovery": dict.fromkeys(
                (
                    "degraded_ratio",
                    "misplaced_ratio",
                    "recovering_bytes_per_sec",
                    "recovering_objects_per_sec",
                ),
                0.0,
            ),
            "progress": [],
        },
    }


def test_progress_events():
    now = hc.now({"progress_events": {"a": {"message": "Rebalancing", "progress": 0.4}, "b": 1}})
    assert now["progress"] == [{"id": "a", "message": "Rebalancing", "progress": 0.4}]


def test_every_explanation_is_filled_in():
    for code, ex in hc.CHECKS.items():
        assert code.isupper() and all((ex.title, ex.meaning, ex.matters, ex.todo)), code
        assert ex.todo.count("`") % 2 == 0, code  # commands close their backticks


async def _health(app, user="admin", pw="adminpw"):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        await login(c, user, pw)
        return await c.get("/api/ceph/maintenance/health")


async def test_health_api(fake, tmp_path):  # noqa: F811 - the fixture
    shutil.copy(FIX / "lab_down_health_detail.json", tmp_path / "health_detail.json")
    shutil.copy(FIX / "lab_down_status.json", tmp_path / "status.json")
    r = (await _health(_app(tmp_path))).json()
    assert r["error"] == "" and r["status"] == "HEALTH_WARN"
    assert "OSD_DOWN" in [c["code"] for c in r["checks"]]
    assert r["now"]["osds"]["up"] == 2


async def test_health_api_says_why_not(fake, tmp_path):  # noqa: F811
    fake.mode("denied")
    r = (await _health(_app(tmp_path))).json()
    assert "EACCES" in r["error"] and r["checks"] == [] and r["status"] == ""


async def test_health_needs_a_cluster_role(fake, tmp_path):  # noqa: F811
    assert (await _health(_app(tmp_path), "pat", "patpw")).status_code == 403


def demo() -> dict:
    """The lab's down disk as the demo shows it: on a cluster of three monitors, like the
    rest of the demo (the lab has one; review)."""
    st = load("lab_down_status")
    st["monmap"]["num_mons"] = 3
    st["quorum_names"] = ["node-1", "node-2", "node-3"]
    return {"error": "", **hc.health(load("lab_down_health_detail"), st)}


def test_the_frontends_demo_is_this_codes_answer():
    """The page's tests and screenshot use this answer. When the words change, regenerate
    it: ``json.dumps(demo(), indent=1)`` into that file."""
    path = Path(__file__).parents[3] / "frontend/src/pages/ceph/health.demo.json"
    assert json.loads(path.read_text()) == demo()


@pytest.mark.parametrize(
    ("detail", "status"),
    [
        ("x", None),
        ([1], [1]),
        ({"checks": []}, {"osdmap": [], "pgmap": "x", "monmap": 3}),
        ({"checks": {"A": {"summary": "s", "detail": 3}}}, {"progress_events": []}),
        (None, {"pgmap": {"num_pgs": float("inf"), "degraded_ratio": float("nan")}}),
        (None, {"pgmap": {"pgs_by_state": {"a": 1}}, "quorum_names": "abc"}),
    ],
)
def test_any_json_from_ceph_is_taken(detail, status):
    """Review: an odd answer used to raise, a 500 never shared, so every poll ran ceph."""
    h = hc.health(detail, status)
    assert json.dumps(h, allow_nan=False)  # what the API can send
    assert h["now"]["pgs"]["total"] == 0 and h["now"]["recovery"]["degraded_ratio"] == 0
    assert all(c["summary"] == "" and c["detail"] == [] for c in h["checks"])


def test_links_to_cephs_pages():
    assert hc.docs_url("OSD_DOWN") == hc.DOCS + "#osd-down"
    assert hc.docs_url("OSD_HOST_DOWN") == hc.DOCS + "#osd-crush-type-down"
    assert hc.docs_url("POOL_NO_REDUNDANCY") == hc.DOCS  # no section for it there
    assert hc.docs_url("MDS_ALL_DOWN") == hc.CEPHFS_DOCS + "#mds-all-down"
    assert set(hc.ANCHORS) <= set(hc.CHECKS)


async def test_health_keeps_the_checks_when_only_the_status_fails(fake, tmp_path):  # noqa: F811
    shutil.copy(FIX / "lab_down_health_detail.json", tmp_path / "health_detail.json")
    (tmp_path / "status.json").write_text("not json")
    r = (await _health(_app(tmp_path))).json()
    assert "OSD_DOWN" in [c["code"] for c in r["checks"]] and r["status"] == "HEALTH_WARN"
    assert r["error"] and r["now"]["osds"]["total"] == 0


def test_a_slow_disk_warning_says_how_long_it_lasts():
    """Owner, 2026-12-22: one slow operation raises it for a day by default; usually a
    burst of writes, a disk to check only when it keeps coming back, and the two settings
    that make it less jumpy (left to the owner to run)."""
    e = hc.CHECKS["BLUESTORE_SLOW_OP_ALERT"]
    assert "one is enough" in e.meaning and "stays for a day" in e.meaning
    assert "burst of writes" in e.matters and "again and again" in e.matters.lower()
    assert "health detail" in e.todo
    assert "bluestore_slow_ops_warn_threshold 5" in e.todo
    assert "bluestore_slow_ops_warn_lifetime 3600" in e.todo
