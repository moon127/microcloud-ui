"""A member's maintenance, Ceph's side (D115, U1.1): noout on one host's disks. Ceph's
answers and the key's rights (noout only, per host) were checked in the lab MicroCeph;
here, who may, what runs with which key, and what's said."""

from __future__ import annotations

import json
from pathlib import Path

from mcui.ceph_maintenance import noout as no
from tests.ceph_maintenance.test_actions import BASE, _client
from tests.ceph_maintenance.test_ceph import KEY, _app, fake  # noqa: F401 - fixture

TREE = {
    "nodes": [
        {"id": -1, "name": "default", "type": "root", "children": [-2, -3]},
        {"id": -2, "name": "node-1", "type": "host", "children": [1, 0]},
        {"id": -3, "name": "node-2", "type": "host", "children": [2]},
        {"id": 0, "name": "osd.0", "type": "osd"},
        {"id": 1, "name": "osd.1", "type": "osd"},
        {"id": 2, "name": "osd.2", "type": "osd"},
    ]
}


def _cluster(tmp_path: Path, flags: dict | None = None, act: bool = True) -> None:
    (tmp_path / "osd_tree.json").write_text(json.dumps(TREE))
    dump = {"flags": "sortbitwise", "crush_node_flags": flags or {}}
    (tmp_path / "osd_dump.json").write_text(json.dumps(dump))
    if act:
        k = tmp_path / "etc" / "ceph" / "mcui-act.keyring"
        k.write_text(KEY.replace("client.mcui", "client.mcui-act"))
        k.chmod(0o600)


def test_reading_the_tree_and_flags():
    assert no.hosts(TREE) == {"node-1": [0, 1], "node-2": [2]}
    assert no.hosts(None) == {} and no.hosts({"nodes": [{"type": "host", "name": 3}]}) == {}
    assert no.flags({"flags": "noout,sortbitwise", "crush_node_flags": {"node-1": ["noout"]}}) == (
        {"node-1": ["noout"]},
        ["noout", "sortbitwise"],
    )
    assert no.flags(None) == ({}, []) and no.flags({"crush_node_flags": []}) == ({}, [])
    m = no.member("node-9", TREE, {})
    assert not m["known"] and m["osds"] == [] and not m["noout"]
    assert m["commands"]["set"] == "sudo microceph.ceph osd set-group noout node-9"


async def test_a_member_s_disks_and_noout(fake, tmp_path):  # noqa: F811
    _cluster(tmp_path, {"node-1": ["noout"]})
    app = _app(tmp_path)
    async with _client(app, "admin", "adminpw") as c:
        r = (await c.get(f"{BASE}/members/node-1")).json()
        assert r["known"] and r["osds"] == [0, 1] and r["noout"] and r["can_run"]
        assert r["error"] == "" and not r["cluster_noout"]
        r = (await c.get(f"{BASE}/members/node-2")).json()
        assert r["known"] and not r["noout"]
        assert (await c.get(f"{BASE}/members/bad;name")).status_code == 422


async def test_setting_it_runs_with_the_actions_key_and_is_audited(fake, tmp_path):  # noqa: F811
    _cluster(tmp_path)
    app = _app(tmp_path)
    async with _client(app) as c:
        r = await c.post(f"{BASE}/members/node-2/noout", json={"on": True})
        assert r.status_code == 200 and r.json()["noout"] is True
        r = await c.post(f"{BASE}/members/node-2/noout", json={"on": False})
        assert r.status_code == 200
        # not a Ceph host: refused before anything runs
        r = await c.post(f"{BASE}/members/node-7/noout", json={"on": True})
        assert r.status_code == 404 and "no Ceph disks" in r.json()["detail"]
    changes = [a for a in fake.calls() if "--format" not in a and a != ["--version"]]
    ran = [" ".join(a[a.index("--connect-timeout") + 2 :]) for a in changes]
    assert ran == ["osd set-group noout node-2", "osd unset-group noout node-2"]
    assert all(a[a.index("-n") + 1] == "client.mcui-act" for a in changes)
    audit = app.state.services.store.audit_entries()
    assert [(e["action"], e["target"], e["detail"]["on"]) for e in audit[:2]] == [
        ("ceph.noout", "node-2", False),
        ("ceph.noout", "node-2", True),
    ]


async def test_an_older_actions_key_says_how_to_update_it(fake, tmp_path):  # noqa: F811
    _cluster(tmp_path)
    (tmp_path / "do_osd_set-group_noout_node-2.txt").write_text("FAIL")
    app = _app(tmp_path)
    async with _client(app) as c:
        r = await c.post(f"{BASE}/members/node-2/noout", json={"on": True})
    assert r.status_code == 409
    assert "Update the key's rights" in r.json()["detail"]
    assert "osd set-group noout node-2" in r.json()["detail"]
    e = app.state.services.store.audit_entries()[0]
    assert e["action"] == "ceph.noout" and e["ok"] is False


async def test_without_the_actions_key_or_as_a_viewer(fake, tmp_path):  # noqa: F811
    _cluster(tmp_path, act=False)
    app = _app(tmp_path)
    async with _client(app) as c:
        r = (await c.get(f"{BASE}/members/node-1")).json()
        assert r["known"] and not r["can_run"]
        r = await c.post(f"{BASE}/members/node-1/noout", json={"on": True})
        assert r.status_code == 409 and "actions aren't allowed" in r.json()["detail"]
    async with _client(app, "pat", "patpw") as c:
        assert (await c.post(f"{BASE}/members/node-1/noout", json={"on": True})).status_code == 403


async def test_ceph_unreadable(fake, tmp_path):  # noqa: F811
    _cluster(tmp_path)
    fake.mode("unreachable")
    app = _app(tmp_path)
    async with _client(app) as c:
        r = (await c.get(f"{BASE}/members/node-1")).json()
        assert r["error"] and not r["known"]
        r = await c.post(f"{BASE}/members/node-1/noout", json={"on": True})
        assert r.status_code == 502


async def test_a_read_failure_isn_t_blamed_on_the_actions_key(fake, tmp_path):  # noqa: F811
    """Review: an EACCES reading the tree (the read-only key) is "couldn't read Ceph", not
    "update the actions' key"; and an unset works for a host gone from the tree."""
    _cluster(tmp_path, {"node-gone": ["noout"]})
    (tmp_path / "osd_tree.json").write_text("FAIL")
    app = _app(tmp_path)
    async with _client(app) as c:
        r = await c.post(f"{BASE}/members/node-2/noout", json={"on": True})
        assert r.status_code == 502 and r.json()["detail"].startswith("Couldn't read Ceph")
        assert "Update the key's rights" not in r.json()["detail"]
        (tmp_path / "osd_tree.json").write_text(json.dumps(TREE))
        assert (
            await c.post(f"{BASE}/members/node-gone/noout", json={"on": False})
        ).status_code == 200
        r = await c.post(f"{BASE}/members/node-gone/noout", json={"on": True})
        assert r.status_code == 404


async def test_member_pages_share_one_read(fake, tmp_path):  # noqa: F811
    _cluster(tmp_path)
    app = _app(tmp_path)
    async with _client(app) as c:
        for host in ("node-1", "node-2", "node-1"):
            assert (await c.get(f"{BASE}/members/{host}")).json()["known"]
    reads = [a for a in fake.calls() if "--format" in a and "tree" in a]
    assert len(reads) == 1
