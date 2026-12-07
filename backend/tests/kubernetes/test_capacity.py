"""Kubernetes' view of the nodes' room (D102, K5k)."""

from __future__ import annotations

import pytest

from mcui.kubernetes import capacity
from mcui.kubernetes.storage import gib, quantity
from tests.kubernetes.test_stacks import k8s, stacks  # noqa: F401

GI = 2**30


@pytest.mark.parametrize(
    ("q", "value"),
    [
        ("250m", 0.25),
        ("2", 2.0),
        ("1.5", 1.5),
        ("512Mi", 512 * 2**20),
        ("1G", 1e9),
        ("12e9", 12e9),
        ("3906252Ki", 3906252 * 1024),
        ("", 0.0),
        ("lots", 0.0),
    ],
)
def test_quantity(q, value):
    assert quantity(q) == pytest.approx(value)


def test_gib_unchanged():
    assert gib("10Gi") == 10 and gib("x") == 0


def c(req=None, lim=None, **extra):
    return {"name": "c", "resources": {"requests": req or {}, "limits": lim or {}}, **extra}


def test_a_pods_request_is_kubernetes_sum():
    spec = {
        "containers": [c({"cpu": "100m", "memory": "128Mi"}), c({"cpu": "200m"})],
        "initContainers": [
            c({"cpu": "50m", "memory": "64Mi"}, restartPolicy="Always"),  # a sidecar
            c({"cpu": "1", "memory": "64Mi"}),  # runs alone: its peak, with the sidecar
        ],
        "overhead": {"cpu": "10m"},
    }
    got = capacity.pod_needs(spec, "requests")
    assert got["cpu"] == pytest.approx(1.05 + 0.01)  # the init's 1 + the sidecar's 0.05
    assert got["memory"] == pytest.approx((128 + 64) * 2**20)  # containers + sidecar
    assert capacity.pod_needs({}, "limits") == {"cpu": 0.0, "memory": 0.0}
    # pod-level resources: the pod's own figure is what's counted (review)
    pod = {**spec, "resources": {"requests": {"cpu": "2"}}}
    assert capacity.pod_needs(pod, "requests")["cpu"] == pytest.approx(2.01)  # + overhead
    assert capacity.pod_needs(pod, "requests")["memory"] == got["memory"]  # not set: summed


def node(name, cpu="2", memory="3906252Ki", pods="110", ready="True", cordoned=False):
    return {
        "metadata": {"name": name},
        "spec": {"unschedulable": True} if cordoned else {},
        "status": {
            "allocatable": {"cpu": cpu, "memory": memory, "pods": pods},
            "conditions": [{"type": "Ready", "status": ready}],
        },
    }


def pod(name, on="", ns="shop", phase="Running", req=None, lim=None, why=None):
    status = {"phase": phase}
    if why:
        status["conditions"] = [
            {"type": "PodScheduled", "status": "False", "reason": "Unschedulable", "message": why}
        ]
    return {
        "metadata": {"name": name, "namespace": ns},
        "spec": {"nodeName": on, "containers": [c(req, lim)]} if on else {"containers": [c(req)]},
        "status": status,
    }


def test_summary():
    nodes = [node("n1"), node("n2", ready="False"), node("n3", cordoned=True)]
    pods = [
        pod("a", "n1", req={"cpu": "500m", "memory": "1Gi"}, lim={"cpu": "1", "memory": "2Gi"}),
        pod("b", "n1", req={"cpu": "250m"}),  # no memory limit: may take the node's all
        pod("done", "n1", phase="Succeeded", req={"cpu": "4"}),  # finished: holds nothing
        pod("c", "n3", req={"cpu": "1"}),
        pod("stuck", why="0/3 nodes are available: 3 Insufficient cpu."),
        pod("sys", ns="kube-system", why="0/3 nodes are available"),
        pod("cm", ns="cert-manager", why="0/3 nodes are available"),  # not a stack: counted
        pod("waiting", phase="Pending"),  # not yet scheduled, not refused: not counted
    ]
    got = capacity.summary(nodes, pods, {"shop"})
    n1, n2, n3 = got["nodes"]
    assert (n1["cpu"], n1["memory"], n1["pods_max"]) == (2.0, 3906252 * 1024, 110)
    assert n1["cpu_requests"] == pytest.approx(0.75) and n1["memory_requests"] == GI
    assert n1["cpu_limits"] == 1.0 and n1["memory_limits"] == 2 * GI
    assert n1["pods"] == 2 and n1["unlimited"] == 1
    assert not n2["ready"] and not n3["schedulable"] and n3["cpu_requests"] == 1.0
    # what new pods can use: Ready nodes that aren't cordoned
    assert got["total"]["cpu"] == 2.0 and got["total"]["cpu_requests"] == pytest.approx(0.75)
    assert got["pending"] == [
        {
            "namespace": "shop",
            "name": "stuck",
            "why": "0/3 nodes are available: 3 Insufficient cpu.",
        }
    ]
    assert got["pending_elsewhere"] == 2 and got["pending_more"] == 0  # named in stacks only


async def test_pods_in_pages(k8s, stacks, monkeypatch):  # noqa: F811
    """Asked for in pages, following ``continue`` (a body has a size cap: review)."""
    from mcui.kubernetes.kube import Kube

    pages = {
        "": {"metadata": {"continue": "p2"}, "items": [pod("a", "n1", req={"cpu": "1"})]},
        "p2": {"metadata": {}, "items": [pod("b", "n1", req={"cpu": "1"})]},
    }
    k8s.objects["/api/v1/nodes/n1"] = node("n1")
    seen = []
    real = Kube.get

    async def get(self, path, **params):
        if path == "/api/v1/pods":
            seen.append(params)
            return pages[params.get("continue", "")]
        return await real(self, path, **params)

    monkeypatch.setattr(Kube, "get", get)
    got = await stacks.capacity("lab")
    assert got["nodes"][0]["pods"] == 2 and len(seen) == 2
    assert seen[0]["limit"] == str(capacity.PAGE) and seen[1]["continue"] == "p2"


def test_many_unplaceable_pods_are_counted():
    pods = [pod(f"p{i}", why="no room") for i in range(capacity.MAX_PENDING + 3)]
    got = capacity.summary([node("n1")], pods, {"shop"})
    assert len(got["pending"]) == capacity.MAX_PENDING and got["pending_more"] == 3


async def test_from_the_cluster(k8s, stacks):  # noqa: F811
    k8s.objects["/api/v1/nodes/dev-1"] = node("dev-1")
    k8s.objects["/api/v1/namespaces/shop/pods/web-1"] = pod("web-1", "dev-1", req={"cpu": "1"})
    k8s.objects["/api/v1/namespaces/kube-system/pods/dns"] = pod(
        "dns", "dev-1", ns="kube-system", req={"cpu": "100m", "memory": "70Mi"}
    )
    k8s.objects["/api/v1/namespaces/shop"] = {
        "metadata": {
            "name": "shop",
            "labels": {
                "app.kubernetes.io/managed-by": "microcloud-ui",
                "pod-security.kubernetes.io/enforce": "baseline",
            },
        }
    }
    k8s.objects["/api/v1/namespaces/byhand"] = {"metadata": {"name": "byhand", "labels": {}}}
    k8s.objects["/api/v1/namespaces/shop/pods/big"] = pod("big", why="no room")
    k8s.objects["/api/v1/namespaces/byhand/pods/big2"] = pod("big2", ns="byhand", why="no room")
    got = await stacks.capacity("lab")
    [n] = got["nodes"]
    assert n["pods"] == 2 and n["cpu_requests"] == pytest.approx(1.1)  # system pods count
    assert [p["name"] for p in got["pending"]] == ["big"] and got["pending_elsewhere"] == 1
    assert ("GET", "/api/v1/pods") in k8s.calls
