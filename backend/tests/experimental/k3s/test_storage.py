"""A cluster's storage page: claims, growing, snapshots and restoring (D102, K5b)."""

import pytest

from mcui.experimental.k3s import storage
from mcui.experimental.k3s.apps import AppSpec, Volume
from mcui.experimental.k3s.stacks import Problem
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_lbs import cluster  # noqa: F401
from tests.experimental.k3s.test_stacks import k8s  # noqa: F401

NS = "/api/v1/namespaces"
PVC = f"{NS}/shop/persistentvolumeclaims"
SNAPS = "/apis/snapshot.storage.k8s.io/v1/namespaces/shop/volumesnapshots"
OURS = {"app.kubernetes.io/managed-by": "microcloud-ui"}


def claim(ns, name, size="5Gi", cap="5Gi", cls="ceph", pv="pvc-12-34", phase="Bound"):
    return {
        "metadata": {"name": name, "namespace": ns},
        "spec": {
            "storageClassName": cls,
            "accessModes": ["ReadWriteOnce"],
            "resources": {"requests": {"storage": size}},
            "volumeName": pv,
        },
        "status": {"phase": phase, "capacity": {"storage": cap}},
    }


@pytest.fixture
def objects(k8s):  # noqa: F811
    o = k8s.objects
    o[f"{NS}/shop"] = {"metadata": {"name": "shop", "labels": OURS}}
    o[f"{NS}/other"] = {"metadata": {"name": "other"}}
    o[f"{NS}/kube-system"] = {"metadata": {"name": "kube-system"}}
    o[f"{PVC}/db-data"] = claim("shop", "db-data")
    o[f"{PVC}/old"] = claim("shop", "old", size="10Gi", cap="5Gi", pv="")
    o[f"{NS}/other/persistentvolumeclaims/x"] = claim("other", "x")
    o[f"{NS}/kube-system/persistentvolumeclaims/y"] = claim("kube-system", "y")
    o[f"{NS}/shop/pods/db-0"] = {
        "metadata": {
            "name": "db-0",
            "namespace": "shop",
            "labels": {"app.kubernetes.io/name": "db"},
        },
        "spec": {"volumes": [{"name": "d", "persistentVolumeClaim": {"claimName": "db-data"}}]},
    }
    o["/apis/storage.k8s.io/v1/storageclasses/ceph"] = {
        "allowVolumeExpansion": True,
        "provisioner": "lxd.csi.canonical.com",
    }
    o["/apis/storage.k8s.io/v1/storageclasses/fixed"] = {}
    return o


def test_quantities():
    assert storage.gib("10Gi") == 10 and storage.gib("512Mi") == 0.5
    assert storage.gib("2147483648e0") == 2 and storage.gib("1073741824000m") == 1
    assert storage.gib("1.5Gi") == 1.5 and storage.gib("1.2.3") == 0
    assert round(storage.gib("1G"), 3) == 0.931 and storage.gib("1Ti") == 1024
    assert storage.gib("") == 0 and storage.gib("lots") == 0
    assert storage.lxd_volume("pvc-12-34") == "csi-1234" and storage.lxd_volume("") == ""


async def test_listed(cluster, objects):  # noqa: F811
    k, _ = cluster
    got = await k.stacks.storage("web")
    by = {(c["namespace"], c["name"]): c for c in got["claims"]}
    assert set(by) == {("shop", "db-data"), ("shop", "old"), ("other", "x")}  # not Kubernetes'
    db = by[("shop", "db-data")]
    assert db["managed"] and db["used_by"] == ["db"] and db["volume"] == "csi-1234"
    assert db["size_gib"] == 5 and not db["growing"]
    assert by[("shop", "old")]["growing"] and by[("shop", "old")]["used_by"] == []
    assert not by[("other", "x")]["managed"]
    assert [c["name"] for c in got["claims"]][:2] == ["db-data", "old"]  # ours first
    assert got["snapshots"] == [] and got["snapshots_supported"]


async def test_no_snapshot_support(cluster, objects, k8s):  # noqa: F811
    k, _ = cluster
    k8s.missing = {"snapshot.storage.k8s.io"}
    got = await k.stacks.storage("web")
    assert got["snapshots"] == [] and not got["snapshots_supported"]
    with pytest.raises(Problem, match="no snapshot support"):
        await k.stacks.snapshot_claim("web", "shop", "db-data", "s1", "admin")


async def test_grow(cluster, objects):  # noqa: F811
    k, _ = cluster
    await k.stacks.grow_claim("web", "shop", "db-data", 8, "admin")
    assert objects[f"{PVC}/db-data"]["spec"]["resources"]["requests"]["storage"] == "8Gi"
    with pytest.raises(Problem, match="is 8 GiB: give a larger size"):
        await k.stacks.grow_claim("web", "shop", "db-data", 8, "admin")
    objects[f"{PVC}/db-data"]["spec"]["storageClassName"] = "fixed"
    with pytest.raises(Problem, match="fixed doesn't allow growing"):
        await k.stacks.grow_claim("web", "shop", "db-data", 9, "admin")
    with pytest.raises(Problem, match="wasn't made by microcloud-ui"):  # not our stack
        await k.stacks.grow_claim("web", "other", "x", 9, "admin")
    with pytest.raises(Problem, match="the cluster's own"):
        await k.stacks.grow_claim("web", "kube-system", "y", 9, "admin")
    assert "k3s.storage.grow" in [e["action"] for e in k.store.audit_entries()]


async def test_an_edit_keeps_a_grown_claim(cluster, objects):  # noqa: F811
    k, _ = cluster
    spec = AppSpec(stack="shop", name="db", image="postgres:17", volume=Volume(5, "/d"))
    await k.stacks.deploy("web", spec, {}, "admin")
    await k.stacks.grow_claim("web", "shop", "db-data", 12, "admin")
    # its form says so too: the edit form shows 12, and less is refused (review)
    assert (await k.stacks.app("web", "shop", "db"))["form"]["volume"]["size_gib"] == 12
    with pytest.raises(Problem, match="can grow, not shrink"):
        await k.stacks.update("web", spec, {}, "admin")
    grown = AppSpec(**{**spec.__dict__, "image": "postgres:18", "volume": Volume(12, "/d")})
    await k.stacks.update("web", grown, {}, "admin")
    assert objects[f"{PVC}/db-data"]["spec"]["resources"]["requests"]["storage"] == "12Gi"
    # an app's claim it doesn't own (an existing one) keeps its form as it was
    other = AppSpec(stack="shop", name="b", image="busybox", volume=Volume(1, "/d", "ceph", "old"))
    objects[f"{PVC}/old"]["status"]["phase"] = "Bound"
    objects[f"{PVC}/old"]["spec"]["resources"]["requests"]["storage"] = "5Gi"
    await k.stacks.deploy("web", other, {}, "admin")
    await k.stacks.grow_claim("web", "shop", "old", 7, "admin")
    assert (await k.stacks.app("web", "shop", "b"))["form"]["volume"]["size_gib"] == 1
    # the keep-what's-grown branch of an edit, for a claim grown otherwise (kubectl)
    objects[f"{PVC}/db-data"]["spec"]["resources"]["requests"]["storage"] = "20Gi"
    await k.stacks.update("web", grown, {}, "admin")
    assert objects[f"{PVC}/db-data"]["spec"]["resources"]["requests"]["storage"] == "20Gi"


async def test_snapshots_and_restore(cluster, objects):  # noqa: F811
    k, _ = cluster
    await k.stacks.snapshot_claim("web", "shop", "db-data", "db-1", "admin")
    cls = "/apis/snapshot.storage.k8s.io/v1/volumesnapshotclasses/lxd"
    assert objects[cls]["driver"] == "lxd.csi.canonical.com"  # made when first needed
    snap = objects[f"{SNAPS}/db-1"]
    assert snap["spec"] == {
        "volumeSnapshotClassName": "lxd",
        "source": {"persistentVolumeClaimName": "db-data"},
    }
    await k.stacks.snapshot_claim("web", "shop", "db-data", "db-2", "admin")  # the class kept
    with pytest.raises(Problem, match="has a snapshot db-1 already"):
        await k.stacks.snapshot_claim("web", "shop", "db-data", "db-1", "admin")
    objects[f"{PVC}/pending"] = claim("shop", "pending", phase="Pending")
    with pytest.raises(Problem, match="isn't bound"):
        await k.stacks.snapshot_claim("web", "shop", "pending", "p-1", "admin")
    with pytest.raises(ValueError):
        await k.stacks.snapshot_claim("web", "shop", "db-data", "Bad_Name", "admin")
    # listed; restored once ready
    snap["status"] = {"readyToUse": False, "error": {"message": "boom"}}
    [s1, _] = (await k.stacks.storage("web"))["snapshots"]
    assert s1["claim"] == "db-data" and not s1["ready"] and s1["error"] == "boom"
    with pytest.raises(Problem, match="isn't ready yet"):
        await k.stacks.restore_snapshot("web", "shop", "db-1", "db-copy", "admin")
    snap["status"] = {
        "readyToUse": True,
        "restoreSize": "4608Mi",
        "creationTime": "2026-11-30T10:00:00Z",
    }
    await k.stacks.restore_snapshot("web", "shop", "db-1", "db-copy", "admin")
    new = objects[f"{PVC}/db-copy"]
    assert new["spec"]["dataSource"] == {
        "apiGroup": "snapshot.storage.k8s.io",
        "kind": "VolumeSnapshot",
        "name": "db-1",
    }
    assert new["spec"]["resources"]["requests"]["storage"] == "5Gi"  # 4.5 rounded up
    assert new["spec"]["storageClassName"] == "ceph"
    with pytest.raises(Problem, match="has a claim db-copy already"):
        await k.stacks.restore_snapshot("web", "shop", "db-1", "db-copy", "admin")
    # the driver gives no restoreSize: the size kept on the snapshot when taken (review)
    snap["status"] = {"readyToUse": True}
    await k.stacks.restore_snapshot("web", "shop", "db-1", "db-copy3", "admin")
    assert objects[f"{PVC}/db-copy3"]["spec"]["resources"]["requests"]["storage"] == "5Gi"
    # its source gone: what was kept on it; without that, refused rather than guessed
    del objects[f"{PVC}/db-data"]
    await k.stacks.restore_snapshot("web", "shop", "db-1", "db-copy2", "admin")
    assert objects[f"{PVC}/db-copy2"]["spec"]["storageClassName"] == "ceph"
    bare = {
        "metadata": {"name": "db-9", "namespace": "shop"},
        "spec": {"source": {"persistentVolumeClaimName": "db-data"}},
        "status": {"readyToUse": True},
    }
    objects[f"{SNAPS}/db-9"] = bare
    with pytest.raises(Problem, match="its claim db-data is gone"):
        await k.stacks.restore_snapshot("web", "shop", "db-9", "x9", "admin")
    objects[f"{SNAPS}/db-9"] = {**bare, "spec": {"source": {}}}
    with pytest.raises(Problem, match="isn't of a claim"):
        await k.stacks.restore_snapshot("web", "shop", "db-9", "x9", "admin")
    objects[f"{SNAPS}/db-9"]["metadata"]["deletionTimestamp"] = "2026-11-30T10:00:00Z"
    with pytest.raises(Problem, match="being deleted"):
        await k.stacks.restore_snapshot("web", "shop", "db-9", "x9", "admin")
    listed = {x["name"]: x for x in (await k.stacks.storage("web"))["snapshots"]}
    assert listed["db-9"]["deleting"] and not listed["db-9"]["ready"]
    assert listed["db-1"]["size_gib"] == 5 and listed["db-1"]["managed"]
    # not while a claim restored from it waits for an app (classes bind on first use)
    with pytest.raises(Problem, match="claim db-copy is restored from it"):
        await k.stacks.delete_snapshot("web", "shop", "db-1", "admin")
    for c in ("db-copy", "db-copy2", "db-copy3"):
        objects[f"{PVC}/{c}"]["status"] = {"phase": "Bound"}
    await k.stacks.delete_snapshot("web", "shop", "db-1", "admin")
    assert f"{SNAPS}/db-1" not in objects


async def test_refusals(cluster, objects):  # noqa: F811
    k, _ = cluster
    objects[f"{PVC}/new"] = claim("shop", "new", phase="Pending")
    with pytest.raises(Problem, match="isn't bound to a volume yet"):
        await k.stacks.grow_claim("web", "shop", "new", 9, "admin")
    # a failed grow: said, and retried at any size above what it has
    objects[f"{PVC}/old"]["status"]["phase"] = "Bound"
    objects[f"{PVC}/old"]["status"]["conditions"] = [
        {"type": "ControllerResizeError", "status": "True", "message": "quota exceeded"}
    ]
    [old] = [c for c in (await k.stacks.storage("web"))["claims"] if c["name"] == "old"]
    assert old["error"] == "quota exceeded"
    await k.stacks.grow_claim("web", "shop", "old", 7, "admin")  # asked 10, has 5
    # not an LXD volume, or a snapshot class that isn't LXD's
    objects["/apis/storage.k8s.io/v1/storageclasses/local-path"] = {
        "provisioner": "rancher.io/local-path"
    }
    objects[f"{PVC}/lp"] = claim("shop", "lp", cls="local-path")
    with pytest.raises(Problem, match="isn't an LXD volume"):
        await k.stacks.snapshot_claim("web", "shop", "lp", "s", "admin")
    objects["/apis/snapshot.storage.k8s.io/v1/volumesnapshotclasses/lxd"] = {"driver": "other"}
    with pytest.raises(Problem, match="isn't LXD's"):
        await k.stacks.snapshot_claim("web", "shop", "db-data", "s", "admin")
    del objects["/apis/snapshot.storage.k8s.io/v1/volumesnapshotclasses/lxd"]
    # a claim with snapshots: refused, naming them
    del objects[f"{NS}/shop/pods/db-0"]
    await k.stacks.snapshot_claim("web", "shop", "db-data", "s1", "admin")
    with pytest.raises(Problem, match=r"has snapshots \(s1\): delete them first"):
        await k.stacks.delete_claim("web", "shop", "db-data", "admin")
    # an app's claims, used or not, say whose they are
    objects["/apis/apps/v1/namespaces/shop/deployments/db"] = {
        "metadata": {"name": "db"},
        "spec": {
            "template": {"spec": {"volumes": [{"persistentVolumeClaim": {"claimName": "db-data"}}]}}
        },
    }
    [dd] = [c for c in (await k.stacks.storage("web"))["claims"] if c["name"] == "db-data"]
    assert dd["used_by"] == ["db"]


async def test_an_apps_snapshots_go_with_it(cluster, objects):  # noqa: F811
    k, _ = cluster
    spec = AppSpec(stack="shop", name="db", image="postgres:17", volume=Volume(5, "/d"))
    await k.stacks.deploy("web", spec, {}, "admin")
    objects[f"{PVC}/db-data"]["metadata"]["labels"] = {"app.kubernetes.io/name": "db"}
    await k.stacks.snapshot_claim("web", "shop", "db-data", "s1", "admin")
    await k.stacks.delete("web", "shop", "db", True, "admin")  # kept: so are they
    assert f"{SNAPS}/s1" in objects
    await k.stacks.deploy("web", spec, {}, "admin")
    objects[f"{PVC}/db-data"]["metadata"]["labels"] = {"app.kubernetes.io/name": "db"}
    await k.stacks.delete("web", "shop", "db", False, "admin")
    assert f"{SNAPS}/s1" not in objects and f"{PVC}/db-data" not in objects


async def test_delete_a_claim(cluster, objects):  # noqa: F811
    k, _ = cluster
    with pytest.raises(Problem, match="pod db-0 uses db-data"):
        await k.stacks.delete_claim("web", "shop", "db-data", "admin")
    # an app scaled to none still has it
    objects["/apis/apps/v1/namespaces/shop/deployments/db"] = {
        "metadata": {"name": "db"},
        "spec": {
            "template": {"spec": {"volumes": [{"persistentVolumeClaim": {"claimName": "old"}}]}}
        },
    }
    with pytest.raises(Problem, match="db uses old"):
        await k.stacks.delete_claim("web", "shop", "old", "admin")
    del objects["/apis/apps/v1/namespaces/shop/deployments/db"]
    await k.stacks.delete_claim("web", "shop", "old", "admin")
    assert f"{PVC}/old" not in objects


async def test_routes(svc, k8s):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.main import create_app
    from tests.experimental.k3s.test_k3s import FakeOps, finish, spec
    from tests.experimental.k3s.test_stacks import KUBECONFIG
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    k = svc.experimental["k3s"]
    ops = FakeOps()
    k.ops = lambda: ops
    k.poll = 0
    o = k8s.objects
    o[f"{NS}/shop"] = {"metadata": {"name": "shop", "labels": OURS}}
    o[f"{PVC}/db-data"] = claim("shop", "db-data")
    o["/apis/storage.k8s.io/v1/storageclasses/ceph"] = {
        "allowVolumeExpansion": True,
        "provisioner": "lxd.csi.canonical.com",
    }
    base = "/api/experimental/k3s/projects/web"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        r = await c.get(f"{base}/storage")
        assert r.status_code == 200 and r.json()["claims"][0]["name"] == "db-data"
        r = await c.post(f"{base}/stacks/shop/claims/db-data/grow", json={"size_gib": 6}, headers=h)
        assert r.status_code == 200
        r = await c.post(f"{base}/stacks/shop/claims/db-data/grow", json={"size_gib": 6}, headers=h)
        assert r.status_code == 400
        r = await c.post(
            f"{base}/stacks/shop/claims/db-data/snapshots", json={"name": "s1"}, headers=h
        )
        assert r.status_code == 200
        o[f"{SNAPS}/s1"]["status"] = {"readyToUse": True, "restoreSize": "6Gi"}
        r = await c.post(
            f"{base}/stacks/shop/snapshots/s1/restore", json={"claim": "copy"}, headers=h
        )
        assert r.status_code == 200
        r = await c.delete(f"{base}/stacks/shop/snapshots/s1", headers=h)
        assert r.status_code == 409  # the restored claim waits for it
        o[f"{PVC}/copy"]["status"] = {"phase": "Bound"}
        assert (await c.delete(f"{base}/stacks/shop/snapshots/s1", headers=h)).status_code == 200
        assert (await c.delete(f"{base}/stacks/shop/claims/copy", headers=h)).status_code == 200
        r = await c.post(
            f"{base}/stacks/shop/claims/db-data/snapshots", json={"name": "Bad"}, headers=h
        )
        assert r.status_code == 422
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get(f"{base}/storage")).status_code == 200
        r = await c.post(f"{base}/stacks/shop/claims/db-data/grow", json={"size_gib": 9}, headers=h)
        assert r.status_code == 403
