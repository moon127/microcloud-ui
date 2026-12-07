"""Kubernetes' own view of a cluster's room (D102, K5k): what each node can give pods
(its allocatable CPU, memory and pod count) against what the pods on it ask for (their
requests, which the scheduler counts) and may take (their limits, which it doesn't), and
the pods it can't place anywhere.

A pod's request is Kubernetes' own sum: its containers and sidecars (init containers that
keep running), or its largest ordinary init container with the sidecars before it if
that's more, plus its runtime overhead; or its pod-level resources where it sets them.
Pods that have finished (Succeeded, Failed) hold nothing.
"""

from __future__ import annotations

from typing import Any

from mcui.experimental.k3s.storage import quantity

RESOURCES = ("cpu", "memory")
MAX_PENDING = 20  # the unplaceable pods named; the rest counted
PAGE = 500  # pods asked for at a time
MAX_PAGES = 20


def _get(c: dict[str, Any], what: str, r: str) -> float:
    return quantity(str(((c.get("resources") or {}).get(what) or {}).get(r) or ""))


def pod_needs(spec: dict[str, Any], what: str) -> dict[str, float]:
    """A pod's ``requests`` or ``limits`` of CPU (cores) and memory (bytes)."""
    out: dict[str, float] = {}
    pod_level = (spec.get("resources") or {}).get(what) or {}
    for r in RESOURCES:
        overhead = quantity(str((spec.get("overhead") or {}).get(r) or ""))
        if pod_level.get(r):  # the pod's own (pod-level resources): what's counted (review)
            out[r] = quantity(str(pod_level[r])) + overhead
            continue
        sidecars = 0.0
        init_peak = 0.0
        for c in spec.get("initContainers") or []:
            if c.get("restartPolicy") == "Always":  # a sidecar: runs alongside
                sidecars += _get(c, what, r)
            else:  # runs alone (with the sidecars started before it), then exits
                init_peak = max(init_peak, _get(c, what, r) + sidecars)
        regular = sum(_get(c, what, r) for c in spec.get("containers") or [])
        out[r] = max(regular + sidecars, init_peak) + overhead
    return out


def _holds(p: dict[str, Any]) -> bool:
    return (p.get("status") or {}).get("phase") not in ("Succeeded", "Failed")


def _ready(n: dict[str, Any]) -> bool:
    return any(
        c.get("type") == "Ready" and c.get("status") == "True"
        for c in (n.get("status") or {}).get("conditions") or []
    )


def _unplaceable(p: dict[str, Any]) -> str | None:
    """Why the scheduler can't place a pending pod (its message), or None."""
    if (p.get("spec") or {}).get("nodeName") or not _holds(p):
        return None
    for c in (p.get("status") or {}).get("conditions") or []:
        if (c.get("type"), c.get("status"), c.get("reason")) == (
            "PodScheduled",
            "False",
            "Unschedulable",
        ):
            return str(c.get("message") or "")[:500]
    return None


def summary(
    nodes: list[dict[str, Any]], pods: list[dict[str, Any]], named: set[str]
) -> dict[str, Any]:
    """Each node's allocatable, requests and limits, the totals, and the pods that can't be
    placed: named in ``named`` (the app's stacks, which viewers may read: K5f), counted
    elsewhere (review)."""
    rows: dict[str, dict[str, Any]] = {}
    for n in nodes:
        meta, status = n.get("metadata") or {}, n.get("status") or {}
        alloc = status.get("allocatable") or {}
        rows[str(meta.get("name") or "")] = {
            "name": str(meta.get("name") or ""),
            "ready": _ready(n),
            # cordoned (kubectl cordon, a drain): no new pods
            "schedulable": not (n.get("spec") or {}).get("unschedulable"),
            "cpu": quantity(str(alloc.get("cpu") or "")),
            "memory": quantity(str(alloc.get("memory") or "")),
            "pods_max": int(quantity(str(alloc.get("pods") or ""))),
            "cpu_requests": 0.0,
            "cpu_limits": 0.0,
            "memory_requests": 0.0,
            "memory_limits": 0.0,
            "pods": 0,
            # a container with no limit may take up to the node's all: limits can't be summed
            "unlimited": 0,
        }
    pending: list[dict[str, str]] = []
    elsewhere = 0
    for p in pods:
        meta, spec = p.get("metadata") or {}, p.get("spec") or {}
        why = _unplaceable(p)
        if why is not None:
            ns = str(meta.get("namespace") or "")
            if ns not in named:
                elsewhere += 1
            elif len(pending) < MAX_PENDING:
                pending.append({"namespace": ns, "name": str(meta.get("name") or ""), "why": why})
            continue
        row = rows.get(str(spec.get("nodeName") or ""))
        if row is None or not _holds(p):
            continue
        req, lim = pod_needs(spec, "requests"), pod_needs(spec, "limits")
        row["pods"] += 1
        row["cpu_requests"] += req["cpu"]
        row["memory_requests"] += req["memory"]
        row["cpu_limits"] += lim["cpu"]
        row["memory_limits"] += lim["memory"]
        if any(
            not ((c.get("resources") or {}).get("limits") or {}).get("memory")
            for c in spec.get("containers") or []
        ):
            row["unlimited"] += 1
    out = sorted(rows.values(), key=lambda r: r["name"])
    keys = ("cpu", "memory", "pods_max", "cpu_requests", "cpu_limits", "memory_requests",
            "memory_limits", "pods", "unlimited")  # fmt: skip
    total = {k: sum(r[k] for r in out if r["ready"] and r["schedulable"]) for k in keys}
    return {
        "nodes": out,
        # what new pods can use: Ready nodes not cordoned
        "total": total,
        "pending": pending,
        "pending_elsewhere": elsewhere,
        "pending_more": max(
            0, sum(1 for p in pods if _unplaceable(p) is not None) - len(pending) - elsewhere
        ),
    }
