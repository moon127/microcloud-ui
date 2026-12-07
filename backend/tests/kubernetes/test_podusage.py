"""What pods use (D107, K5m): the kubelet's metrics into history, the hot pods table."""

import pytest

from mcui.kubernetes import podusage
from mcui.kubernetes.kube import Kube, KubeError
from tests.kubernetes.test_k3s import svc  # noqa: F401
from tests.kubernetes.test_stacks import k8s, stacks  # noqa: F401

KUBELET = """# HELP pod_cpu_usage_seconds_total [STABLE] Cumulative cpu time
# TYPE pod_cpu_usage_seconds_total counter
pod_cpu_usage_seconds_total{namespace="shop",pod="web-7d4b9c6f5-x2kq9"} %s %s
pod_cpu_usage_seconds_total{namespace="kube-system",pod="coredns-1"} %s %s
pod_memory_working_set_bytes{namespace="shop",pod="web-7d4b9c6f5-x2kq9"} 2.5e+08 %s
pod_memory_working_set_bytes{namespace="kube-system",pod="coredns-1"} 4e+07 %s
pod_memory_working_set_bytes{namespace="kube-system",pod="metrics-server-1"} 3e+07 %s
node_cpu_usage_seconds_total 1234 %s
"""


def kubelet(web_cpu, dns_cpu, ms):
    return KUBELET % (web_cpu, ms, dns_cpu, ms, ms, ms, ms, ms)


def test_rates_from_the_kubelets_own_clock():
    r = podusage.Rates()
    key = ("lab", "shop", "web")
    assert r.rate(key, 10.0, 100.0) is None  # first: nothing to compare
    assert r.rate(key, 13.0, 130.0) == pytest.approx(0.1)  # 3 CPU seconds in 30 s
    assert r.rate(key, 1.0, 160.0) is None  # restarted: no false spike
    assert r.rate(key, 1.0, 160.0) is None  # no time passed
    r.forget_except("lab", set())
    assert r.last == {}


def test_samples_name_pods_in_stacks_only():
    rates = podusage.Rates()
    apps = {("shop", "web-7d4b9c6f5-x2kq9"): ("web", False)}
    first = podusage.node_samples(kubelet(10, 4, 100_000))
    out = podusage.samples("lab", first, apps, {"shop"}, rates, 100.0)
    assert {(s.name, s.labels["pod"]) for s in out} == {
        (podusage.MEMORY, "web-7d4b9c6f5-x2kq9"),
        (podusage.MEMORY, ""),  # kube-system: summed, no pod names
    }
    second = podusage.node_samples(kubelet(13, 4.6, 130_000))
    out = podusage.samples("lab", second, apps, {"shop"}, rates, 130.0)
    got = {(s.name, s.labels["namespace"], s.labels["app"], s.labels["pod"]): s.value for s in out}
    assert got[(podusage.CPU, "shop", "web", "web-7d4b9c6f5-x2kq9")] == pytest.approx(0.1)
    assert got[(podusage.CPU, "kube-system", "", "")] == pytest.approx(0.02)
    assert got[(podusage.MEMORY, "kube-system", "", "")] == 7e7  # coredns + metrics-server
    assert all(s.labels["project"] == "lab" for s in out)


def metric(ns, pod, cpu, mem):
    return {
        "metadata": {"namespace": ns, "name": pod},
        "containers": [{"usage": {"cpu": cpu, "memory": mem}}],
    }


def pod(ns, name, app="", req=None, lim=None, node="dev-1", restarts=0, ours=True):
    labels = {podusage.APP_LABEL: app} if app else {}
    if app and ours:  # the app's own workloads' pods carry its label
        labels[podusage.MANAGED_BY] = podusage.MANAGED_VALUE
    return {
        "metadata": {"namespace": ns, "name": name, "labels": labels},
        "spec": {
            "nodeName": node,
            "containers": [
                {"name": "c", "resources": {"requests": req or {}, "limits": lim or {}}}
            ],
        },
        "status": {"containerStatuses": [{"restartCount": restarts}]},
    }


def test_the_hot_pods_table():
    metrics = [
        metric("shop", "web-1", "750m", "470Mi"),
        metric("shop", "db-0", "50m", "100Mi"),
        metric("kube-system", "coredns-1", "5m", "20Mi"),
        metric("kube-system", "traefik-1", "15m", "40Mi"),
        metric("shop", "mon-grafana-1", "1029842n", "60Mi"),  # nanocores (review)
    ]
    pods = [
        pod(
            "shop",
            "web-1",
            "web",
            {"cpu": "500m", "memory": "256Mi"},
            {"memory": "512Mi"},
            restarts=3,
        ),
        pod("shop", "db-0", "db", {"cpu": "100m"}),
    ]
    got = podusage.table(metrics, pods, {"shop"})
    web, db, system, grafana = got["rows"]
    assert (web["pod"], web["app"], web["node"], web["restarts"]) == ("web-1", "web", "dev-1", 3)
    assert web["cpu"] == pytest.approx(0.75) and web["memory"] == 470 * 2**20
    assert web["over_cpu_request"] and web["near_memory_limit"]  # 470 of 512 MiB
    assert not db["over_cpu_request"] and not db["near_memory_limit"]  # no limit: no flag
    assert (system["namespace"], system["pod"], system["pods"]) == ("kube-system", "", 2)
    assert system["cpu"] == pytest.approx(0.02) and not system["node"]
    assert system["memory_limit"] == system["cpu_request"] == 0  # a total: figures only
    assert grafana["pod"] == "mon-grafana-1" and grafana["app"] == ""  # not the app's
    assert grafana["cpu"] == pytest.approx(0.00103, rel=1e-3)
    # only web's own pods, before the cut
    assert [r["pod"] for r in podusage.table(metrics, pods, {"shop"}, "web")["rows"]] == ["web-1"]


def test_a_limit_only_when_every_container_has_one():
    spec = {
        "containers": [
            {"name": "a", "resources": {"limits": {"memory": "100Mi"}}},
            {"name": "sidecar", "resources": {}},  # no limit: no one figure to set against
        ]
    }
    p = {"metadata": {"namespace": "shop", "name": "x"}, "spec": spec, "status": {}}
    got = podusage.table([metric("shop", "x", "1m", "95Mi")], [p], {"shop"})["rows"][0]
    assert got["memory_limit"] == 0 and not got["near_memory_limit"]


def test_either_sort_keeps_its_own_hottest(monkeypatch):
    monkeypatch.setattr(podusage, "MAX_ROWS", 2)
    metrics = [metric("shop", f"p{i}", f"{100 - i}m", "1Mi") for i in range(5)]
    metrics.append(metric("shop", "cold-but-big", "1m", "4Gi"))
    got = podusage.table(metrics, [], {"shop"})
    assert {r["pod"] for r in got["rows"]} == {"p0", "p1", "cold-but-big"}
    assert got["more"] == 3


def test_a_jobs_runs_are_one_series_per_app():
    """Each run is a new pod name: summed per app, not a new series each time (review)."""
    rates = podusage.Rates()
    found = {
        ("shop", "backup-29012345-bcdfg"): {"memory": 1e6},
        ("shop", "backup-29012346-x2k9z"): {"memory": 2e6},
    }
    apps = {k: ("backup", True) for k in found}
    out = podusage.samples("lab", found, apps, {"shop"}, rates, 1.0)
    assert [(s.labels["app"], s.labels["pod"], s.value) for s in out] == [("backup", "", 3e6)]


def test_where_pods_are_named_is_k5fs_rule():
    from mcui.kubernetes.stacks import viewer_stacks

    ok = {
        "app.kubernetes.io/managed-by": "microcloud-ui",
        "pod-security.kubernetes.io/enforce": "baseline",
    }
    nss = [
        {"metadata": {"name": "shop", "labels": ok}},
        {"metadata": {"name": "cert-manager", "labels": ok}},  # labelled by hand: never
        {
            "metadata": {
                "name": "loose",
                "labels": {"app.kubernetes.io/managed-by": "microcloud-ui"},
            }
        },
        {"metadata": {"name": "going", "labels": ok}, "status": {"phase": "Terminating"}},
    ]
    assert viewer_stacks(nss) == {"shop"}


async def test_now_from_metrics_server(k8s, stacks, monkeypatch):  # noqa: F811
    real = Kube.get

    async def get(self, path, **params):
        if path.startswith("/apis/metrics.k8s.io/"):
            if "broken" in path:
                raise KubeError("the server is currently unable to handle the request", 503)
            items = [metric("shop", "web-1", "250m", "100Mi"), metric("shop", "db-0", "1", "1Gi")]
            return {"items": [m for m in items if "/namespaces/" not in path or "/shop/" in path]}
        return await real(self, path, **params)

    monkeypatch.setattr(Kube, "get", get)
    k8s.objects["/api/v1/namespaces/shop"] = {
        "metadata": {
            "name": "shop",
            "labels": {
                "app.kubernetes.io/managed-by": "microcloud-ui",
                "pod-security.kubernetes.io/enforce": "baseline",
            },
        }
    }
    k8s.objects["/api/v1/namespaces/shop/pods/web-1"] = pod("shop", "web-1", "web")
    k8s.objects["/api/v1/namespaces/shop/pods/db-0"] = pod("shop", "db-0", "db")
    got = await stacks.pod_usage("lab")
    assert got["available"] and [r["pod"] for r in got["rows"]] == ["db-0", "web-1"]
    got = await stacks.pod_usage("lab", "shop", "web")
    assert [r["pod"] for r in got["rows"]] == ["web-1"]
    monkeypatch.setattr(
        Kube,
        "get",
        lambda self, path, **p: get(self, path.replace("v1beta1", "v1beta1/broken"), **p),
    )
    got = await stacks.pod_usage("lab")
    assert not got["available"] and "metrics-server" in got["why"]


async def test_a_round_reads_every_node(k8s, stacks, monkeypatch):  # noqa: F811
    k8s.objects["/api/v1/nodes/dev-1"] = {"metadata": {"name": "dev-1"}}
    k8s.objects["/api/v1/nodes/dev-2"] = {"metadata": {"name": "dev-2"}}
    k8s.objects["/api/v1/namespaces/shop"] = {
        "metadata": {
            "name": "shop",
            "labels": {
                "app.kubernetes.io/managed-by": "microcloud-ui",
                "pod-security.kubernetes.io/enforce": "baseline",
            },
        }
    }
    k8s.objects["/api/v1/namespaces/shop/pods/web-7d4b9c6f5-x2kq9"] = pod(
        "shop", "web-7d4b9c6f5-x2kq9", "web"
    )
    asked = []

    async def text(self, path, **params):
        asked.append(path)
        if "dev-2" in path:
            raise KubeError("node dev-2 not ready", 503)  # one down: the other still counts
        return kubelet(10, 4, 100_000)

    monkeypatch.setattr(Kube, "text", text)
    out = await stacks.usage_round("lab", podusage.Rates(), 100.0)
    assert asked == [
        "/api/v1/nodes/dev-1/proxy/metrics/resource",
        "/api/v1/nodes/dev-2/proxy/metrics/resource",
    ]
    web = [s for s in out if s.labels["pod"] == "web-7d4b9c6f5-x2kq9"]
    assert web and web[0].labels["app"] == "web"


async def test_the_loop_writes_and_stops_with_the_switch(monkeypatch):
    import asyncio

    from tests.kubernetes.test_k3s import FakeOps
    from tests.kubernetes.test_upgrade import k3s_with, ready

    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k, 1)

    class Store:
        def __init__(self):
            self.wrote = []

        async def write(self, ts, samples):
            self.wrote.append(list(samples))
            return len(self.wrote[-1])

    k.metric_store = Store()
    seen = []

    async def round_(project, rates, now):
        seen.append(project)
        if len(seen) == 1:
            raise KubeError("the cluster's API can't be reached")  # never stops the loop
        return [podusage.Sample(podusage.MEMORY, {"project": project}, 1.0)]

    monkeypatch.setattr(k.stacks, "usage_round", round_)
    assert await k.usage_once() == 0  # the first failed, said in the log
    assert await k.usage_once() == 1 and k.metric_store.wrote[-1][0].value == 1.0
    k._set("web", state="deleting")
    assert await k.usage_once() == 0  # not live: not asked
    await k.start()
    assert k._usage_task is not None and not k._usage_task.done()
    await k.pause()
    assert k._usage_task is None
    await k.aclose()
    await asyncio.sleep(0)


async def test_the_route(svc, k8s, monkeypatch):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.main import create_app
    from tests.kubernetes.test_k3s import FakeOps, finish, spec
    from tests.kubernetes.test_stacks import KUBECONFIG
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    k = svc.kubernetes
    k.ops = lambda: FakeOps()
    k.poll = 0
    await k.create("web", spec(1), "admin")
    await finish(k)
    k._set("web", kubeconfig=KUBECONFIG)
    real = Kube.get

    async def get(self, path, **params):
        if path.startswith("/apis/metrics.k8s.io/"):
            return {"items": []}
        return await real(self, path, **params)

    monkeypatch.setattr(Kube, "get", get)
    base = "/api/kubernetes/projects/web/pod-usage"
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        r = await c.get(base)
        assert r.status_code == 200 and r.json()["available"] is True
        assert (await c.get(f"{base}?stack=kube-system")).status_code == 404  # the cluster's own
        assert (await c.get(f"{base}?stack=Bad_Name")).status_code == 422
    assert CSRF_HEADER
