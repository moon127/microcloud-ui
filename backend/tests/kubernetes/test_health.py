"""A cluster's own health (D109): known k3s fixes, its charts failing, nodes running hot."""

import asyncio

from mcui.alerts.rules import Context
from mcui.config import DEFAULT_THRESHOLDS
from mcui.kubernetes import health
from mcui.kubernetes.kube import Kube, KubeError
from mcui.kubernetes.service import node_use
from mcui.metrics.store import QueryResult, SeriesData
from tests.kubernetes.test_k3s import FakeOps
from tests.kubernetes.test_stacks import API, KUBECONFIG, k8s  # noqa: F401
from tests.kubernetes.test_upgrade import k3s_with, ready

HC = "/apis/helm.cattle.io/v1/namespaces/kube-system/helmcharts"
CFG = "/apis/helm.cattle.io/v1/namespaces/kube-system/helmchartconfigs"


def chart(name, **spec):
    return {"metadata": {"name": name, "namespace": "kube-system"}, "spec": spec}


def release(name, rev, status, ns="kube-system"):
    return {
        "metadata": {
            "name": f"sh.helm.release.v1.{name}.v{rev}",
            "namespace": ns,
            "labels": {"owner": "helm", "name": name, "status": status, "version": str(rev)},
        }
    }


def kube():
    from mcui.kubernetes import kube as kube_mod

    return Kube(kube_mod.credentials(KUBECONFIG))


# k3s v1.37.3's packaged chart: takeOwnership + forceConflicts, Helm 4 refuses (k3s#15097)
BROKEN = {"takeOwnership": True, "forceConflicts": True, "failurePolicy": "retry"}


async def test_the_known_fix_comes_and_goes(k8s):  # noqa: F811
    k8s.objects[f"{HC}/gateway-api-crd"] = chart("gateway-api-crd", **BROKEN)
    k8s.objects[f"{HC}/traefik"] = chart("traefik", forceConflicts=True)  # no takeOwnership
    k8s.objects[f"{HC}/ssa"] = chart("ssa", serverSide="true", **BROKEN)  # SSA on: fine
    k8s.objects[f"{HC}/auto"] = chart("auto", serverSide="auto", **BROKEN)  # off: broken
    k = kube()
    done = await health.apply_fixes(k)
    assert sorted(d["chart"] for d in done) == ["auto", "gateway-api-crd"]
    assert all("15097" in d["link"] for d in done)
    cfg = k8s.objects[f"{CFG}/gateway-api-crd"]
    assert cfg["spec"] == {"forceConflicts": False, "failurePolicy": "retry"}
    assert cfg["metadata"]["annotations"][health.FIX_ANNOTATION] == "force-conflicts"
    assert f"{CFG}/traefik" not in k8s.objects and f"{CFG}/ssa" not in k8s.objects
    # again: nothing new made, still in place
    before = len(k8s.calls)
    assert await health.apply_fixes(k) == done
    assert not [c for c in k8s.calls[before:] if c[0] != "GET"]
    # k3s fixes its chart: the app's config goes
    k8s.objects[f"{HC}/gateway-api-crd"] = chart("gateway-api-crd", takeOwnership=True)
    del k8s.objects[f"{HC}/auto"]  # and a chart gone: its config goes too
    assert await health.apply_fixes(k) == []
    assert f"{CFG}/gateway-api-crd" not in k8s.objects and f"{CFG}/auto" not in k8s.objects
    await k.aclose()


async def test_someone_elses_config_keeps_the_rest(k8s):  # noqa: F811
    k8s.objects[f"{HC}/gateway-api-crd"] = chart("gateway-api-crd", **BROKEN)
    k8s.objects[f"{CFG}/gateway-api-crd"] = {
        "metadata": {"name": "gateway-api-crd", "namespace": "kube-system"},
        "spec": {"valuesContent": "a: 1\n"},
    }
    k = kube()
    assert len(await health.apply_fixes(k)) == 1
    cfg = k8s.objects[f"{CFG}/gateway-api-crd"]
    assert cfg["spec"] == {
        "valuesContent": "a: 1\n",
        "forceConflicts": False,
        "failurePolicy": "retry",
    }
    mark = cfg["metadata"]["annotations"][health.FIX_ANNOTATION]
    assert mark == "force-conflicts:fields=forceConflicts,failurePolicy"
    k8s.objects[f"{HC}/gateway-api-crd"] = chart("gateway-api-crd")  # fixed upstream
    assert await health.apply_fixes(k) == []
    cfg = k8s.objects[f"{CFG}/gateway-api-crd"]
    assert cfg["spec"] == {"valuesContent": "a: 1\n"}  # only the fields it added went
    assert health.FIX_ANNOTATION not in (cfg["metadata"].get("annotations") or {})
    # someone who set forceConflicts themselves is left alone
    k8s.objects[f"{HC}/gateway-api-crd"] = chart("gateway-api-crd", **BROKEN)
    cfg["spec"]["forceConflicts"] = True
    assert await health.apply_fixes(k) == []
    assert k8s.objects[f"{CFG}/gateway-api-crd"]["spec"]["forceConflicts"] is True
    await k.aclose()


async def test_the_fix_review_cases(k8s, monkeypatch):  # noqa: F811
    k = kube()
    # a chart installed here is its owner's: no fix, even when it has the pattern
    mine = chart("cache", **BROKEN)
    mine["metadata"]["labels"] = {"mcui/helm": "user"}
    k8s.objects[f"{HC}/cache"] = mine
    assert await health.apply_fixes(k) == [] and f"{CFG}/cache" not in k8s.objects
    # the chart's own failure policy is kept (the CRD's default, reinstall, uninstalls)
    k8s.objects[f"{HC}/gateway-api-crd"] = chart(
        "gateway-api-crd", **{**BROKEN, "failurePolicy": "abort"}
    )
    await health.apply_fixes(k)
    assert k8s.objects[f"{CFG}/gateway-api-crd"]["spec"]["failurePolicy"] == "abort"
    # someone adds values to the app's config: taking the fix away keeps them
    k8s.objects[f"{CFG}/gateway-api-crd"]["spec"]["valuesContent"] = "b: 2\n"
    k8s.objects[f"{HC}/gateway-api-crd"] = chart("gateway-api-crd")
    await health.apply_fixes(k)
    cfg = k8s.objects[f"{CFG}/gateway-api-crd"]
    assert cfg["spec"] == {"valuesContent": "b: 2\n"}
    assert health.FIX_ANNOTATION not in (cfg["metadata"].get("annotations") or {})
    # the chart gone (k3s dropped it): the app's config goes too
    k8s.objects[f"{HC}/gateway-api-crd"] = chart("gateway-api-crd", **BROKEN)
    del k8s.objects[f"{CFG}/gateway-api-crd"]
    await health.apply_fixes(k)
    del k8s.objects[f"{HC}/gateway-api-crd"]
    assert await health.apply_fixes(k) == [] and f"{CFG}/gateway-api-crd" not in k8s.objects
    # strict field validation asked for; a field this k3s doesn't keep is an error, not a
    # fix shown as in place
    k8s.objects[f"{HC}/gateway-api-crd"] = chart("gateway-api-crd", **BROKEN)
    real = k.request

    async def dropping(method, path, **kw):
        if method == "POST":
            assert kw["params"]["fieldValidation"] == "Strict"
            kw["body"] = {**kw["body"], "spec": {"failurePolicy": "retry"}}  # pruned
        return await real(method, path, **kw)

    monkeypatch.setattr(k, "request", dropping)
    try:
        await health.apply_fixes(k)
        raise AssertionError("expected an error")
    except KubeError as e:
        assert "didn't keep forceConflicts" in str(e)
    await k.aclose()


async def test_charts_failing_tracked(k8s):  # noqa: F811
    k8s.objects[f"{HC}/gateway-api-crd"] = chart("gateway-api-crd", **BROKEN)
    k8s.objects[f"{HC}/cert-manager"] = chart("cert-manager", targetNamespace="cert-manager")
    k8s.objects[f"{HC}/new"] = chart("new")  # not installed yet
    for rev, status in ((7438, "superseded"), (7439, "failed")):
        s = release("gateway-api-crd", rev, status)
        k8s.objects[f"/api/v1/namespaces/kube-system/secrets/{s['metadata']['name']}"] = s
    s = release("cert-manager", 3, "deployed", "cert-manager")
    k8s.objects[f"/api/v1/namespaces/cert-manager/secrets/{s['metadata']['name']}"] = s
    k = kube()
    states = {s["chart"]: s for s in await health.chart_states(k)}
    assert states["gateway-api-crd"] == {
        "chart": "gateway-api-crd",
        "namespace": "kube-system",
        "status": "failed",
        "revision": 7439,
    }
    assert states["cert-manager"]["status"] == "deployed" and states["new"]["status"] == ""
    key = "kube-system/gateway-api-crd"
    seen = health.track({}, list(states.values()), 1000.0)
    assert (
        list(seen) == [key] and seen[key].since == 1000.0 and seen[key].chart == "gateway-api-crd"
    )
    later = [{**states["gateway-api-crd"], "revision": 7480}]
    seen = health.track(seen, later, 1600.0)
    f = seen[key]
    assert (f.since, f.first_revision, f.revision) == (1000.0, 7439, 7480)
    assert health.track(seen, [{**later[0], "status": "deployed"}], 1700.0) == {}
    # one name in two namespaces is two (review)
    two = health.track({}, [later[0], {**later[0], "namespace": "tools"}], 1.0)
    assert sorted(two) == [key, "tools/gateway-api-crd"]
    # pending is shown only once stuck; failed at once (review)
    pend = health.track({}, [{**later[0], "status": "pending-upgrade"}], 1000.0)[key]
    assert not pend.shown(1000.0 + 60) and pend.shown(1000.0 + health.PENDING_FOR)
    assert seen[key].shown(1600.0)
    # one half failing leaves the other's answer
    k8s.missing.add("helmchartconfigs")
    out = await health.check(k, {}, 2000.0)
    assert "applying k3s fixes" in out["error"] and key in out["failing"]
    k8s.down = True
    out = await health.check(k, seen, 2000.0)
    assert "reading charts" in out["error"] and out["failing"] is seen
    await k.aclose()


async def test_a_chart_whose_install_job_failed(k8s):  # noqa: F811
    """A wrong repository or version: Helm never stores a release, the Job fails (review)."""
    k8s.objects[f"{HC}/broken"] = chart("broken", targetNamespace="tools")
    job = "/apis/batch/v1/namespaces/kube-system/jobs/helm-install-broken"
    k8s.objects[job] = {
        "metadata": {"name": "helm-install-broken", "namespace": "kube-system"},
        "status": {
            "failed": 1,
            "conditions": [{"type": "Failed", "status": "True", "reason": "BackoffLimitExceeded"}],
        },
    }
    k = kube()
    states = await health.chart_states(k)
    assert states == [{"chart": "broken", "namespace": "tools", "status": "failed", "revision": 0}]
    k8s.objects[job]["status"] = {"active": 1}  # installing: not failing
    assert (await health.chart_states(k))[0]["status"] == ""
    await k.aclose()


async def test_the_service_loop_status_and_alerts(k8s, monkeypatch):  # noqa: F811
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k, 1)
    k._set("web", kubeconfig=KUBECONFIG)
    k8s.objects[f"{HC}/gateway-api-crd"] = chart("gateway-api-crd", **BROKEN)
    s = release("gateway-api-crd", 40, "failed")
    k8s.objects[f"/api/v1/namespaces/kube-system/secrets/{s['metadata']['name']}"] = s
    now = [10_000.0]
    k.clock = lambda: now[0]
    await k.health_once()
    view = k.health_view("web")
    assert view["fixes"][0]["chart"] == "gateway-api-crd" and view["error"] == ""
    assert view["failing"][0]["chart"] == "gateway-api-crd" and view["failing"][0]["attempts"] == 0
    assert view["failing"][0]["namespace"] == "kube-system"
    assert (await k.status("web"))["health"] == view
    ctx = Context(None, {}, dict(DEFAULT_THRESHOLDS))
    assert not [a for a in await k.alerts(ctx) if "chart" in a.subject]  # not long enough
    now[0] += health.FAILING_FOR + 60
    s = release("gateway-api-crd", 52, "failed")
    k8s.objects[f"/api/v1/namespaces/kube-system/secrets/{s['metadata']['name']}"] = s
    await k.health_once()
    found = [a for a in await k.alerts(ctx) if "chart" in a.subject]
    assert len(found) == 1 and found[0].severity == "warning"
    assert found[0].subject == "k3s:chart:web:kube-system/gateway-api-crd"
    assert "tried 12 times" in found[0].detail and found[0].project == "web"
    # after an app restart: until it's looked again, its open alerts stay as they are;
    # then one still failing stays open though our clock started again (review)
    from mcui.kubernetes.service import K3s

    fresh = K3s(k.store, lambda: ops, poll=0, http=k.http)  # the same database, restarted
    fresh.clock = k.clock
    ctx2 = Context(None, {found[0].key: "warning"}, dict(DEFAULT_THRESHOLDS))
    assert not [a for a in await fresh.alerts(ctx2) if "chart" in a.subject]
    assert "kubernetes:k3s:chart:web:" in ctx2.unknown
    await fresh.health_once()
    ctx3 = Context(None, {found[0].key: "warning"}, dict(DEFAULT_THRESHOLDS))
    kept = [a for a in await fresh.alerts(ctx3) if "chart" in a.subject]
    assert [a.key for a in kept] == [found[0].key] and not ctx3.unknown
    assert not [
        a
        for a in await fresh.alerts(Context(None, {}, dict(DEFAULT_THRESHOLDS)))
        if "chart" in a.subject
    ]
    await fresh.aclose()
    # a cluster that isn't live is forgotten; one whose API fails keeps what it knew
    k8s.down = True
    await k.health_once()
    assert "can't be reached" in k.health_view("web")["error"] or k.health_view("web")["error"]
    assert k.health_view("web")["failing"]
    k._set("web", state="deleting")
    await k.health_once()
    assert k.health_view("web") == {"fixes": [], "failing": [], "error": ""}

    async def boom(*a, **kw):
        raise KubeError("timed out")

    k._set("web", state="ready")
    monkeypatch.setattr(health, "check", boom)
    await k.health_once()  # never stops the loop
    assert k.health_view("web")["error"] == "timed out"
    await k.start()
    assert k._health_task is not None and not k._health_task.done()
    await k.pause()
    assert k._health_task is None
    await k.aclose()
    await asyncio.sleep(0)


class Store:
    """Answers each metric's query from fixed series."""

    def __init__(self, data):
        self.data = data

    async def query(self, name, match, start, end, **kw):
        return QueryResult(name, "gauge", 30, kw.get("fn", "raw"), self.data.get(name, []))


def flat(name, value, start, end, step=30):
    return SeriesData({"name": name}, [(t, value) for t in range(start, end + 1, step)])


async def test_node_use_and_its_alerts():
    end = 100_000
    store = Store(
        {
            "mcui_instance_cpu_busy_seconds_total": [
                flat("dev-1", 1.8, end - 3600, end),  # 90% of 2 CPUs
                flat("dev-2", 0.4, end - 3600, end),  # 20%
                flat("dev-3", 2.0, end - 600, end),  # only 10 minutes: not judged
            ],
            "mcui_instance_cpus": [
                flat(n, 2, end - 3600, end) for n in ("dev-1", "dev-2", "dev-3")
            ],
            "mcui_instance_memory_used_bytes": [
                flat("dev-1", 1.0, end - 900, end),
                flat("dev-2", 3.9, end - 900, end),  # 97.5%
            ],
            "lxd_memory_MemTotal_bytes": [flat(n, 4.0, end - 900, end) for n in ("dev-1", "dev-2")],
        }
    )
    use = await node_use(store, "web", {"dev-1", "dev-2", "dev-3", "gone"}, end)
    assert use["dev-1"][0] == 90.0 and use["dev-1"][1] == 25.0
    assert use["dev-2"] == (20.0, 97.5)
    assert "dev-3" not in use and "gone" not in use
    # a VM that stopped 20 minutes ago isn't judged on its past (review)
    stale = Store(
        {
            "mcui_instance_cpu_busy_seconds_total": [flat("old", 1.8, end - 3600, end - 1200)],
            "mcui_instance_cpus": [flat("old", 2, end - 3600, end)],
        }
    )
    assert await node_use(stale, "web", {"old"}, end) == {}

    ops = FakeOps()
    k, _ = k3s_with(ops)
    assert await k.node_alerts(Context(None, {}, dict(DEFAULT_THRESHOLDS))) == []  # no store
    await ready(k, 1)
    k.metric_store = store
    k.clock = lambda: end
    k._set("web", node_names="dev-1,dev-2,dev-3")
    found = {a.subject: a for a in await k.node_alerts(Context(None, {}, dict(DEFAULT_THRESHOLDS)))}
    assert set(found) == {"k3s:node:web:dev-1:cpu", "k3s:node:web:dev-2:memory"}
    cpu, mem = found["k3s:node:web:dev-1:cpu"], found["k3s:node:web:dev-2:memory"]
    assert cpu.severity == "warning" and cpu.rule == "kubernetes_nodes" and "90%" in cpu.title
    assert "another worker node or a bigger size" in cpu.detail and cpu.project == "web"
    assert mem.severity == "critical" and mem.data == {"value": 97.5, "kind": "memory"}
    # thresholds from Settings are used; a cluster not live isn't judged
    quiet = Context(None, {}, {**DEFAULT_THRESHOLDS, "kubernetes_nodes": (98, 99)})
    assert await k.node_alerts(quiet) == []
    k._set("web", state="deleting")
    assert await k.node_alerts(Context(None, {}, dict(DEFAULT_THRESHOLDS))) == []


async def test_the_rules(monkeypatch):
    from mcui.alerts import rules

    class K:
        on = True

        def enabled(self):
            return self.on

        async def node_alerts(self, ctx):
            return ["hot"]

    class S:
        kubernetes = K()

    ctx = Context(S(), {}, dict(DEFAULT_THRESHOLDS))
    assert await rules.kubernetes_nodes(ctx) == ["hot"]
    S.kubernetes.on = False
    assert await rules.kubernetes_nodes(ctx) == []
    assert rules.RULES["kubernetes_nodes"][1] == 0
    assert DEFAULT_THRESHOLDS["kubernetes_nodes"] == (85, 95)
    assert API  # the fake's base, for the fixtures
