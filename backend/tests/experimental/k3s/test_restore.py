"""etcd snapshots and restoring one (D102, K5l), against a fake LXD and k3s."""

import pytest

from mcui.api.deps import CSRF_HEADER
from mcui.experimental.k3s import kubeaccess, nodes
from mcui.experimental.k3s.service import Problem
from mcui.main import create_app
from tests.experimental.k3s.test_k3s import FakeOps, finish, spec, svc  # noqa: F401
from tests.experimental.k3s.test_stacks import KUBECONFIG, k8s  # noqa: F401
from tests.experimental.k3s.test_upgrade import k3s_with
from tests.experimental.k3s.test_upgrade import ready as _ready
from tests.test_api import client, login

NS = "/api/v1/namespaces/mcui-users"
RBAC = "/apis/rbac.authorization.k8s.io/v1"


async def ready(k, n=3):
    await _ready(k, n)
    k._set("web", kubeconfig=KUBECONFIG)  # the API asked through the fake (accounts)


FILES = [
    ("etcd-snapshot-dev-1-1795900000", 8_400_000, 1795900000),
    ("mcui-before-v1-37-4-k3s1-dev-1-1795934298", 8_500_000, 1795934298),
    ("mcui-manual-dev-1-1795940000.zip", 2_100_000, 1795940000),
]


def test_the_scripts():
    out = "".join(f"{n}\t{s}\t{t}.5\n" for n, s, t in FILES) + "bad line\n../x\t1\t2\n"
    got = nodes.parse_snapshots(out)
    assert [(s["name"], s["kind"]) for s in got] == [
        ("mcui-manual-dev-1-1795940000.zip", "manual"),
        ("mcui-before-v1-37-4-k3s1-dev-1-1795934298", "upgrade"),
        ("etcd-snapshot-dev-1-1795900000", "scheduled"),
    ]
    assert got[0]["size"] == 2_100_000 and got[0]["time"] == 1795940000
    reset = nodes.reset_script("etcd-snapshot-dev-1-1795900000")
    assert "--cluster-reset-restore-path=" in reset and "has been reset" in reset
    assert "systemctl start --no-block k3s" in reset
    for bad in ("../../etc/passwd", "a b", "x;reboot", ""):
        with pytest.raises(ValueError):
            nodes.reset_script(bad)
    with pytest.raises(ValueError):
        nodes.save_snapshot_script("Bad Name")
    assert "mv /var/lib/rancher/k3s/server/db/etcd " in nodes.rejoin_script()


async def test_restore_three_servers_and_a_worker(k8s):  # noqa: F811
    ops = FakeOps()
    k, store = k3s_with(ops)
    await ready(k)
    ops.snapshot_files["dev-1"] = FILES
    got = await k.snapshots("web")
    assert got["node"] == "dev-1" and len(got["snapshots"]) == 3
    k._set("web", agent_names="dev-4", node_names="dev-1,dev-2,dev-3,dev-4")
    ops.versions["dev-4"] = "v1.37.2+k3s1"
    ops.versions["dev-9"] = "v1.37.2+k3s1"  # removed since the snapshot: back in it
    with pytest.raises(Problem, match="no snapshot nope"):
        await k.restore("web", "nope", "alice")
    ops.ran.clear()
    await k.restore("web", FILES[0][0], "alice")
    assert k.row("web")["state"] == "restoring"
    with pytest.raises(Problem, match="restoring"):  # nothing else meanwhile
        await k.take_snapshot("web", "alice")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and row["error"] == "", row["error"]
    assert "Restored etcd from etcd-snapshot-dev-1" in row["note"] and "dev-9" in row["note"]
    steps = [(n, s.split("\n")[0][:40]) for n, s in ops.ran if "get nodes" not in s]
    stops = [n for n, s in ops.ran if s == "systemctl stop k3s"]
    assert stops == ["dev-1", "dev-2", "dev-3"]  # every server, never the worker
    reset = [n for n, s in ops.ran if "--cluster-reset" in s]
    rejoin = [n for n, s in ops.ran if "etcd-before-restore" in s]
    assert reset == ["dev-1"] and rejoin == ["dev-2", "dev-3"]
    order = [n for n, s in ops.ran if s == "systemctl stop k3s" or "--cluster-reset" in s]
    assert order[-1] == "dev-1" and len(order) == 4, steps  # all stopped before the reset
    at = {i: (n, s) for i, (n, s) in enumerate(ops.ran)}
    reset_i = next(i for i, (_, s) in at.items() if "--cluster-reset" in s)
    rejoins = [i for i, (_, s) in at.items() if "etcd-before-restore" in s]
    assert all(i > reset_i for i in rejoins)  # after the reset, one at a time
    # dev-2 waited for (k3s active) before dev-3 joins: etcd adds one member at a time
    dev2_active = next(
        i for i, (n, s) in at.items() if n == "dev-2" and s == nodes.IS_ACTIVE and i > rejoins[0]
    )
    assert rejoins[0] < dev2_active < rejoins[1]
    # the node passwords forgotten for every other node, the worker restarted
    pw = next(s for _, s in ops.ran if "node-password" in s)
    assert all(f"{n}.node-password.k3s" in pw for n in ("dev-2", "dev-3", "dev-4"))
    assert "dev-1.node-password" not in pw
    assert ("dev-4", nodes.RESTART_AGENT) in ops.ran
    assert any("delete node dev-9" in s for _, s in ops.ran)
    assert not any("delete node dev-4" in s for _, s in ops.ran)  # the worker stays
    entry = [e for e in store.audit_entries() if e["action"] == "k3s.restore"][0]
    assert entry["detail"]["snapshot"] == FILES[0][0]


async def test_a_failed_restore_says_so_and_can_be_tried_again(k8s):  # noqa: F811
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k, 1)
    ops.snapshot_files["dev-1"] = FILES
    ops.fail_reset = True
    await k.restore("web", FILES[1][0], "alice")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and "snapshot file is corrupt" in row["error"]
    assert "restore again" in row["error"]
    ops.fail_reset = False
    await k.restore("web", FILES[1][0], "alice")
    await finish(k)
    assert k.row("web")["error"] == "" and "Restored" in k.row("web")["note"]


async def test_take_one_now(k8s):  # noqa: F811
    ops = FakeOps()
    k, store = k3s_with(ops)
    await ready(k, 1)
    name = await k.take_snapshot("web", "alice")
    assert name.startswith("mcui-manual-dev-1-")
    assert [e for e in store.audit_entries() if e["action"] == "k3s.snapshot"]
    k._set("web", state="upgrading")
    with pytest.raises(Problem, match="upgrading"):
        await k.take_snapshot("web", "alice")
    assert (await k.snapshots("web"))["snapshots"] == []  # not listed while busy elsewhere


async def test_a_restart_during_a_restore(k8s):  # noqa: F811
    ops = FakeOps()
    k, store = k3s_with(ops)
    await ready(k, 1)
    k._set("web", state="restoring", step="stopping k3s on dev-1")
    from mcui.experimental.k3s.service import K3s

    k2 = K3s(store, lambda: ops, poll=0)
    row = k2.row("web")
    assert row["state"] == "ready" and "stopping k3s on dev-1" in row["error"]
    assert "Restore again" in row["error"]


async def test_the_routes(svc, k8s):  # noqa: F811
    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()
    ops.snapshot_files["dev-1"] = FILES
    k = svc.experimental["k3s"]
    k.ops = lambda: ops
    k.poll = 0
    await k.create("web", spec(1), "admin")
    await finish(k)
    k._set("web", kubeconfig=KUBECONFIG)
    base = "/api/experimental/k3s/projects/web/cluster"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get(f"{base}/snapshots")).status_code == 403
        r = await c.post(f"{base}/restore", json={"snapshot": FILES[0][0]}, headers=h)
        assert r.status_code == 403
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        got = (await c.get(f"{base}/snapshots")).json()
        assert got["snapshots"][0]["name"] == FILES[2][0]
        r = await c.post(f"{base}/restore", json={"snapshot": "../etc"}, headers=h)
        assert r.status_code == 422
        r = await c.post(f"{base}/snapshots", headers=h)
        assert r.json()["snapshot"].startswith("mcui-manual-")
        r = await c.post(f"{base}/restore", json={"snapshot": "gone"}, headers=h)
        assert r.status_code == 409 and "no snapshot gone" in r.text
        r = await c.post(f"{base}/restore", json={"snapshot": FILES[0][0]}, headers=h)
        assert r.json() == {"status": "restoring"}
        await finish(k)
    assert k.row("web")["state"] == "ready"


async def test_accounts_revoked_since_stay_revoked(k8s):  # noqa: F811
    """A restore brings back accounts revoked since, with their old UIDs: deleted again,
    with their bindings; a current one is kept (review)."""
    ops = FakeOps()
    k, store = k3s_with(ops)
    await ready(k, 1)
    ops.snapshot_files["dev-1"] = FILES
    store.add_user("alice", "alice-password-1", "admin")
    person = k.person("alice")
    k.db.execute(
        "INSERT INTO exp_k3s_kubeconfigs (project, username, person, role, issued_at, "
        "expires_at) VALUES (?, ?, ?, ?, ?, ?)",
        ("web", "alice", person, "cluster-admin", k.clock(), k.clock() + 86400),
    )
    for user, who in (("alice", person), ("bob", "9:1.0"), ("alice-old", "3:1.0")):
        sa = kubeaccess.account(user)
        k8s.objects[f"{NS}/serviceaccounts/{sa}"] = kubeaccess.service_account(
            user, who, "cluster-admin"
        )
        k8s.objects[f"{RBAC}/clusterrolebindings/mcui-{sa}"] = kubeaccess.cluster_binding(user)
    # alice's account made again by a new alice: the same name, another person
    k8s.objects[f"{NS}/serviceaccounts/{kubeaccess.account('carol')}"] = kubeaccess.service_account(
        "carol", "4:1.0", "view"
    )
    k8s.objects[f"{NS}/serviceaccounts/default"] = {"metadata": {"name": "default"}}
    await k.restore("web", FILES[0][0], "admin")
    await finish(k)
    row = k.row("web")
    assert row["error"] == "", row["error"]
    left = sorted(
        p.rsplit("/", 1)[1] for p in k8s.objects if p.startswith(f"{NS}/serviceaccounts/")
    )
    assert left == sorted(["default", kubeaccess.account("alice")])
    assert f"{RBAC}/clusterrolebindings/mcui-{kubeaccess.account('bob')}" not in k8s.objects
    assert f"{RBAC}/clusterrolebindings/mcui-{kubeaccess.account('alice')}" in k8s.objects
    assert "revoked again: " in row["note"] and "bob" in row["note"]


async def test_a_worker_that_stays_out_is_said(k8s):  # noqa: F811
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k, 1)
    ops.snapshot_files["dev-1"] = FILES
    k._set("web", agent_names="dev-2", node_names="dev-1,dev-2")
    ops.never_up.add("dev-2")
    k.deadlines["ready"] = 0
    await k.restore("web", FILES[0][0], "admin")
    await finish(k)
    row = k.row("web")
    assert row["error"] == "" and "Not back yet: worker dev-2" in row["note"]


async def test_a_node_joined_by_hand_is_left_alone(k8s):  # noqa: F811
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k, 1)
    ops.snapshot_files["dev-1"] = FILES
    ops.versions = {"dev-1": "v1.37.2+k3s1", "byhand": "v1.37.2+k3s1", "dev-7": "v1.37.2+k3s1"}
    await k.restore("web", FILES[0][0], "admin")
    await finish(k)
    deleted = [s for _, s in ops.ran if "delete node" in s]
    assert len(deleted) == 1 and "dev-7" in deleted[0]
