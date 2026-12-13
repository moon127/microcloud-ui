"""How full claims are (D112): the kubelet's summary, sizes from the claims, history, the
estimate of when one fills, the alert and an app's own volumes."""

import pytest

from mcui.alerts.rules import Context
from mcui.config import DEFAULT_THRESHOLDS
from mcui.kubernetes import claimusage as cu
from mcui.metrics.store import QueryResult, SeriesData
from tests.kubernetes.test_k3s import FakeOps
from tests.kubernetes.test_stacks import k8s, stacks  # noqa: F401
from tests.kubernetes.test_upgrade import k3s_with, ready

GIB = 2**30


def vol(claim, used, ns="shop", inodes=5):
    v = {"name": "data", "capacityBytes": 144 * GIB, "availableBytes": 1, "inodesUsed": inodes}
    if claim:
        v["pvcRef"] = {"name": claim, "namespace": ns}
    if used is not None:
        v["usedBytes"] = used
    return v


def summary(*vols):
    return {
        "node": {"nodeName": "dev-1"},
        "pods": [{"podRef": {"name": "p"}, "volume": list(vols)}],
    }


def test_a_nodes_summary():
    s = summary(vol("db-data", 100), vol(None, 9), vol("raw", None))  # a token, a block claim
    s["pods"].append({"volume": [vol("db-data", 300)]})  # mounted twice: the largest
    assert cu.from_summary(s) == {("shop", "db-data"): {"used": 300, "inodes": 5}}
    assert cu.from_summary({}) == {}
    a = {("shop", "x"): {"used": 1, "inodes": 0}}
    b = {("shop", "x"): {"used": 4, "inodes": 1}, ("shop", "y"): {"used": 2, "inodes": 0}}
    assert cu.merge([a, b]) == b  # two nodes: the largest of each
    assert cu.merge([b, a])[("shop", "x")]["used"] == 4


def test_the_size_is_the_claims_not_the_kubelets():
    """A cephfs claim's capacityBytes is the whole CephFS (seen live): the claim says."""
    claims = [
        {"namespace": "shop", "name": "fs", "capacity_gib": 1.0, "size_gib": 1.0, "share": ""},
        {"namespace": "shop", "name": "new", "capacity_gib": 0, "size_gib": 2.0, "share": ""},
        {"namespace": "shop", "name": "idle", "capacity_gib": 5.0, "size_gib": 5.0, "share": ""},
        {"namespace": "shop", "name": "nas", "capacity_gib": 0, "size_gib": 0, "share": "smb"},
        {"namespace": "shop", "name": "raw", "capacity_gib": 1, "size_gib": 1, "block": True},
    ]
    used = {
        ("shop", "fs"): {"used": GIB * 9 // 10, "inodes": 1},
        ("shop", "new"): {"used": GIB, "inodes": 1},
        ("shop", "nas"): {"used": 5, "inodes": 1},
        ("shop", "raw"): {"used": 5, "inodes": 1},
    }
    by = {c["name"]: c for c in cu.apply(claims, used)}
    assert by["fs"]["used_pct"] == 90.0 and by["fs"]["size_bytes"] == GIB and by["fs"]["mounted"]
    assert by["new"]["used_pct"] == 50.0  # not yet bound to its size: what it asks for
    assert by["idle"]["used_bytes"] is None and not by["idle"]["mounted"]
    assert by["nas"]["used_pct"] is None  # a share: not ours to measure
    assert by["raw"]["used_pct"] is None  # a raw block claim: never measured
    out = cu.samples("lab", claims)
    assert {(s.name, s.labels["claim"], s.value) for s in out} == {
        (cu.USED, "fs", float(GIB * 9 // 10)),
        (cu.SIZE, "fs", float(GIB)),
        (cu.USED, "new", float(GIB)),
        (cu.SIZE, "new", float(2 * GIB)),
    }
    assert all(s.labels["project"] == "lab" and s.labels["namespace"] == "shop" for s in out)


def test_when_a_claim_fills():
    now = 10 * 86400.0
    day = 86400
    # 1 GiB a day, from 2 GiB, for two days (every 4 h): 10 GiB fills in 6 days
    growing = [(int(now - 2 * day + h * 3600 * 4), 2 * GIB + h * GIB / 6) for h in range(13)]
    assert cu.full_in_days(growing, 10 * GIB, now) == pytest.approx(6.0, abs=0.1)
    flat = [(t, 3 * GIB) for t, _ in growing]
    assert cu.full_in_days(flat, 10 * GIB, now) is None  # not growing
    shrinking = [(t, 9 * GIB - v / 10) for t, v in growing]
    assert cu.full_in_days(shrinking, 10 * GIB, now) is None
    assert cu.full_in_days(growing[-6:], 10 * GIB, now) is None  # under a day's history
    assert cu.full_in_days(growing, 10_000 * GIB, now) is None  # years off: not said
    assert cu.full_in_days(growing, 4 * GIB, now) == 0.0  # already full
    assert cu.full_in_days(growing, 0, now) is None
    same_time = [(int(now), float(i)) for i in range(20)]
    assert cu.full_in_days(same_time, GIB, now + 2 * day) is None  # older than a week


def test_where_a_workload_mounts_its_claims():
    spec = {
        "volumes": [
            {"name": "d", "persistentVolumeClaim": {"claimName": "web-data"}},
            {"name": "tmp", "emptyDir": {}},
        ],
        "initContainers": [{"name": "init", "volumeMounts": [{"name": "d", "mountPath": "/i"}]}],
        "containers": [
            {
                "name": "web",
                "volumeMounts": [
                    {"name": "d", "mountPath": "/data", "readOnly": True},
                    {"name": "tmp", "mountPath": "/scratch"},
                    {"name": "data", "mountPath": "/var/lib/db"},
                ],
            }
        ],
    }
    spec["containers"].append(
        {"name": "raw", "volumeDevices": [{"name": "d", "devicePath": "/dev/xvda"}]}
    )
    sts = {"spec": {"volumeClaimTemplates": [{"metadata": {"name": "data"}}]}}
    claims, templates = cu.mounts(sts, spec)
    assert claims == {
        "web-data": [
            {"container": "init", "path": "/i", "read_only": False, "device": False},
            {"container": "web", "path": "/data", "read_only": True, "device": False},
            {"container": "raw", "path": "/dev/xvda", "read_only": False, "device": True},
        ]
    }
    # a template kept apart: it never takes a claim that only shares its name (review)
    assert templates == {
        "data": [{"container": "web", "path": "/var/lib/db", "read_only": False, "device": False}]
    }
    assert cu.mounts({}, {}) == ({}, {})


def _cluster(k8s, used=40 * 2**20):  # noqa: F811
    k8s.objects["/api/v1/namespaces/shop"] = {
        "metadata": {"name": "shop", "labels": {"app.kubernetes.io/managed-by": "microcloud-ui"}}
    }
    k8s.objects["/api/v1/nodes/dev-1"] = {"metadata": {"name": "dev-1"}}
    k8s.objects["/api/v1/nodes/dev-2"] = {"metadata": {"name": "dev-2"}}
    k8s.objects["/api/v1/nodes/dev-1/proxy/stats/summary"] = summary(vol("web-data", used))
    k8s.missing.add("/nodes/dev-2/proxy")  # a node not answering: the others still count
    k8s.objects["/api/v1/namespaces/shop/persistentvolumeclaims/web-data"] = {
        "metadata": {"name": "web-data", "namespace": "shop"},
        "spec": {
            "storageClassName": "ceph",
            "volumeName": "pvc-1234",
            "resources": {"requests": {"storage": "1Gi"}},
        },
        "status": {"phase": "Bound", "capacity": {"storage": "1Gi"}},
    }
    k8s.objects["/api/v1/namespaces/shop/persistentvolumeclaims/other"] = {
        "metadata": {"name": "other", "namespace": "shop"},
        "spec": {"storageClassName": "ceph", "resources": {"requests": {"storage": "2Gi"}}},
        "status": {"phase": "Bound", "capacity": {"storage": "2Gi"}},
    }
    k8s.objects["/api/v1/namespaces/shop/pods/web-1"] = {
        "metadata": {
            "name": "web-1",
            "namespace": "shop",
            "labels": {"app.kubernetes.io/name": "web"},
        },
        "spec": {"volumes": [{"name": "d", "persistentVolumeClaim": {"claimName": "web-data"}}]},
    }


async def test_the_storage_page_says_how_full(k8s, stacks):  # noqa: F811
    _cluster(k8s)
    got = await stacks.storage("lab")
    by = {c["name"]: c for c in got["claims"]}
    assert by["web-data"]["used_pct"] == pytest.approx(3.9) and by["web-data"]["mounted"]
    assert by["web-data"]["volume"] == "csi-1234"
    assert by["other"]["used_bytes"] is None  # no pod mounts it
    summaries = [p for m, p in k8s.calls if p.endswith("/stats/summary")]
    assert summaries == [
        "/api/v1/nodes/dev-1/proxy/stats/summary",
        "/api/v1/nodes/dev-2/proxy/stats/summary",
    ]
    await stacks.storage("lab")  # within a minute: no node read again
    assert len([p for _, p in k8s.calls if p.endswith("/stats/summary")]) == 2
    rows, partial = await stacks.claims_round("lab")  # the history's read: always fresh
    assert len([p for _, p in k8s.calls if p.endswith("/stats/summary")]) == 4
    assert {r["name"] for r in rows} == {"web-data", "other"}
    assert partial  # dev-2 didn't answer: its claims are unknown, not unmounted
    await stacks.forget("lab")  # the cluster gone: what its nodes said too (review)
    assert "lab" not in stacks._claim_use


async def test_one_read_for_all_and_no_long_wait(k8s, stacks, monkeypatch):  # noqa: F811
    """Viewers polling share one read of the nodes; a node that hangs is given up on."""
    import asyncio

    from mcui.kubernetes.kube import Kube

    _cluster(k8s)
    k8s.missing.clear()
    monkeypatch.setattr(cu, "NODE_WAIT", 0.05)
    real_get = Kube.get

    async def get(self, path, **params):
        if "dev-2/proxy" in path:
            await asyncio.sleep(5)  # a node that hangs
        return await real_get(self, path, **params)

    monkeypatch.setattr(Kube, "get", get)
    a, b = await asyncio.wait_for(
        asyncio.gather(stacks.storage("lab"), stacks.storage("lab")), timeout=2
    )
    assert [p for _, p in k8s.calls if p.endswith("/stats/summary")] == [
        "/api/v1/nodes/dev-1/proxy/stats/summary"
    ]  # one read for both; dev-2 given up on
    assert a["claims"][0]["used_pct"] == b["claims"][0]["used_pct"]
    assert stacks._claim_use["lab"][2] is True  # partial


async def test_the_node_list_failing_says_nothing_measured(k8s, stacks):  # noqa: F811
    _cluster(k8s)
    k8s.missing.add("/api/v1/nodes")
    got = await stacks.storage("lab")
    assert all(c["used_bytes"] is None for c in got["claims"])


async def test_an_apps_own_volumes(k8s, stacks):  # noqa: F811
    _cluster(k8s)
    web = {
        "kind": "Deployment",
        "metadata": {"name": "web"},
        "spec": {
            "template": {
                "spec": {
                    "volumes": [{"name": "d", "persistentVolumeClaim": {"claimName": "web-data"}}],
                    "containers": [
                        {"name": "web", "volumeMounts": [{"name": "d", "mountPath": "/srv"}]}
                    ],
                }
            }
        },
    }
    k8s.objects["/apis/apps/v1/namespaces/shop/deployments/web"] = web
    kube = stacks._kube("lab")
    out = await stacks._app_volumes("lab", kube, "shop", "web", web)
    assert [(v["name"], v["mounts"], v["used_pct"]) for v in out] == [
        (
            "web-data",
            [{"container": "web", "path": "/srv", "read_only": False, "device": False}],
            pytest.approx(3.9),
        )
    ]
    # a StatefulSet's replicas' claims, from its template
    k8s.objects["/api/v1/namespaces/shop/persistentvolumeclaims/data-db-0"] = {
        "metadata": {"name": "data-db-0", "namespace": "shop"},
        "spec": {"storageClassName": "ceph", "resources": {"requests": {"storage": "1Gi"}}},
        "status": {"phase": "Bound", "capacity": {"storage": "1Gi"}},
    }
    db = {
        "kind": "StatefulSet",
        "metadata": {"name": "db"},
        "spec": {
            "volumeClaimTemplates": [{"metadata": {"name": "data"}}],
            "template": {
                "spec": {
                    "containers": [
                        {
                            "name": "db",
                            "volumeMounts": [{"name": "data", "mountPath": "/var/lib/db"}],
                        }
                    ]
                }
            },
        },
    }
    k8s.objects["/api/v1/namespaces/shop/persistentvolumeclaims/data"] = {
        "metadata": {"name": "data", "namespace": "shop"},  # another claim named as the template
        "spec": {"storageClassName": "ceph", "resources": {"requests": {"storage": "1Gi"}}},
        "status": {"phase": "Bound", "capacity": {"storage": "1Gi"}},
    }
    k8s.objects["/api/v1/namespaces/shop/persistentvolumeclaims/web-data-web-0"] = {
        "metadata": {"name": "web-data-web-0", "namespace": "shop"},
        "spec": {"storageClassName": "ceph", "resources": {"requests": {"storage": "1Gi"}}},
        "status": {"phase": "Bound", "capacity": {"storage": "1Gi"}},
    }
    out = await stacks._app_volumes("lab", kube, "shop", "db", db)
    assert [(v["name"], v["mounts"][0]["path"]) for v in out] == [("data-db-0", "/var/lib/db")]
    # and a Deployment's claim never takes a <claim>-<app>-<n> one (review)
    out = await stacks._app_volumes("lab", kube, "shop", "web", web)
    assert [v["name"] for v in out] == ["web-data"]
    plain = {
        "kind": "Deployment",
        "metadata": {"name": "plain"},
        "spec": {"template": {"spec": {}}},
    }
    assert await stacks._app_volumes("lab", kube, "shop", "plain", plain) == []


class Store:
    def __init__(self, points):
        self.points = points
        self.written = []

    async def query(self, name, match, start, end, **kw):
        if match.get("claim") == "broken":
            raise RuntimeError("store down")
        pts = self.points if name == cu.USED and match.get("claim") == "web-data" else []
        return QueryResult(
            name, "gauge", 60, "value", [SeriesData(dict(match), pts)] if pts else []
        )

    async def write(self, at, samples):
        self.written.append((at, samples))
        return len(samples)


async def test_the_loop_the_alert_and_the_estimate(monkeypatch):
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k, 1)
    end = 20 * 86400
    k.clock = lambda: end
    rows = [
        {
            "namespace": "shop",
            "name": "web-data",
            "managed": True,
            "used_by": ["web"],
            "share": "",
            "size_bytes": 10 * GIB,
            "used_bytes": 9 * GIB,
            "used_pct": 90.0,
            "volume": "csi-1",
        },
        {
            "namespace": "shop",
            "name": "full",
            "managed": True,
            "used_by": ["a", "b"],
            "share": "",
            "size_bytes": GIB,
            "used_bytes": GIB,
            "used_pct": 97.0,
        },
        {
            "namespace": "tools",
            "name": "ok",
            "managed": False,
            "used_by": [],
            "share": "",
            "size_bytes": GIB,
            "used_bytes": 1,
            "used_pct": 0.0,
        },
        {
            "namespace": "shop",
            "name": "idle",
            "managed": True,
            "used_by": [],
            "share": "",
            "size_bytes": GIB,
            "used_bytes": None,
            "used_pct": None,
        },
        {
            "namespace": "shop",
            "name": "raw",
            "managed": True,
            "used_by": [],
            "block": True,
            "share": "",
            "size_bytes": GIB,
            "used_bytes": None,
            "used_pct": None,
        },
    ]
    partial = False

    async def claims_round(project):
        return rows, partial

    monkeypatch.setattr(k.stacks, "claims_round", claims_round)
    assert await k.claims_once() == 0  # no store: kept for the alert all the same
    assert k.claims_now["web"] == rows
    store = Store([(end - 2 * 86400 + h * 4 * 3600, 5 * GIB + h * GIB / 6) for h in range(13)])
    k.metric_store = store
    assert await k.claims_once() == 6  # three mounted claims, used and size each
    ctx = Context(None, {}, dict(DEFAULT_THRESHOLDS))
    found = {a.subject: a for a in await k.claim_alerts(ctx)}
    assert set(found) == {"k3s:claim:web:shop:web-data", "k3s:claim:web:shop:full"}
    assert ctx.unknown == set()
    warn, crit = found["k3s:claim:web:shop:web-data"], found["k3s:claim:web:shop:full"]
    assert (
        warn.severity == "warning" and warn.rule == "kubernetes_claims" and "90% full" in warn.title
    )
    assert warn.link == "/kubernetes/web/apps/shop/web" and warn.project == "web"
    assert "10.0 GiB, used by web" in warn.detail
    assert crit.severity == "critical" and crit.link == "/kubernetes/web/storage"  # two apps
    quiet = Context(None, {}, {**DEFAULT_THRESHOLDS, "kubernetes_claims": (98, 99)})
    assert await k.claim_alerts(quiet) == []
    # a node didn't answer: its unmeasured claims are held, not cleared (review)
    partial = True
    await k.claims_once()
    ctx = Context(None, {}, dict(DEFAULT_THRESHOLDS))
    await k.claim_alerts(ctx)
    assert ctx.unknown == {"kubernetes_claims:k3s:claim:web:shop:idle"}  # not the raw one
    # the estimate, from the history, once per read
    est = await k.claim_estimates(
        "web", "shop", [dict(rows[0]), dict(rows[3]), {**rows[1], "name": "broken"}]
    )
    # the history reached 7 of 10 GiB, growing a GiB a day
    assert est[0]["full_in_days"] == pytest.approx(3.0, abs=0.2)
    assert est[1]["full_in_days"] is None and est[2]["full_in_days"] is None
    store.points = []  # within the read's 5 minutes: not asked again
    again = await k.claim_estimates("web", "shop", [dict(rows[0])])
    assert again[0]["full_in_days"] == pytest.approx(3.0, abs=0.2)
    # a failing write never stops the loop; the figures are still kept (review)

    async def broken_write(at, samples):
        raise RuntimeError("database is locked")

    store.write = broken_write
    rows[0] = {**rows[0], "used_pct": 50.0}
    await k.claims_once()
    assert k.claims_now["web"][0]["used_pct"] == 50.0

    # a read failing keeps the last figures; once they're old, held as unknown
    async def broken(project):
        raise RuntimeError("API down")

    monkeypatch.setattr(k.stacks, "claims_round", broken)
    await k.claims_once()
    assert k.claims_now["web"] == rows
    k.clock = lambda: end + 3 * cu.EVERY
    ctx = Context(None, {}, dict(DEFAULT_THRESHOLDS))
    assert await k.claim_alerts(ctx) == []
    assert ctx.unknown == {"kubernetes_claims:k3s:claim:web:"}
    # a volume names its claim while the cluster is live
    assert k.claim_of_volume("web", "csi-1")["claim"] == "web-data"
    assert k.claim_of_volume("web", "pool-vol") is None
    assert k.claim_of_volume("web", "csi-unknown") is None
    k._set("web", state="deleting")  # not live: nothing said of it at once (review)
    assert k.claim_of_volume("web", "csi-1") is None
    assert await k.claim_alerts(Context(None, {}, dict(DEFAULT_THRESHOLDS))) == []
    await k.claims_once()
    assert k.claims_now == {} and k._estimates == {}


async def test_the_rule(monkeypatch):
    from mcui.alerts import rules

    class K:
        on = True

        def enabled(self):
            return self.on

        async def claim_alerts(self, ctx):
            return ["full"]

    class S:
        kubernetes = K()

    ctx = Context(S(), {}, dict(DEFAULT_THRESHOLDS))
    assert await rules.kubernetes_claims(ctx) == ["full"]
    S.kubernetes.on = False
    assert await rules.kubernetes_claims(ctx) == []
    assert DEFAULT_THRESHOLDS["kubernetes_claims"] == (85, 95)


def test_the_pages_say_filling_at_the_alerts_levels():
    from types import SimpleNamespace

    from mcui.kubernetes.apps_api import _claim_levels

    alerts = SimpleNamespace(thresholds=lambda: {"kubernetes_claims": (70.0, 80.0)})
    assert _claim_levels(SimpleNamespace(alerts=alerts)) == [70.0, 80.0]
    assert _claim_levels(SimpleNamespace(alerts=None)) == [85.0, 95.0]
