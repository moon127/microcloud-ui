"""What pods use (D107, K5m): CPU and memory per pod, to find the ones running hot.

**History** (graphs): every ``EVERY`` seconds, for each cluster that's up while
Kubernetes is switched on, the app reads each node's kubelet resource metrics
(``/metrics/resource``, through the API's node proxy) and writes two gauges to its own
metric store: ``mcui_pod_cpu_cores`` (the rate of the pod's CPU seconds, worked out here
from the kubelet's own timestamps, so a pod coming or going makes no false spike) and
``mcui_pod_memory_bytes`` (its working set, what the kernel counts towards an
out-of-memory kill). Labels: the LXD ``project``, the ``namespace`` (stack), the
``app`` and the ``pod``. Pods are named only in the app's stacks, which every viewer may
read (K5f); elsewhere (the cluster's own namespaces, ones made with kubectl or Helm)
they're summed per namespace, with ``app`` and ``pod`` empty.

**Now** (the hot pods table): from metrics-server (k3s runs it), with each pod's requests
and limits from its spec (Kubernetes' own sum, as room for pods): a pod near its memory
limit risks being killed; one over its CPU request takes time other pods were promised.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mcui.kubernetes import capacity
from mcui.kubernetes.storage import quantity
from mcui.metrics.prom import parse
from mcui.metrics.store import Sample

EVERY = 30  # seconds between reads
CPU = "mcui_pod_cpu_cores"
MEMORY = "mcui_pod_memory_bytes"
APP_LABEL = "app.kubernetes.io/name"
MANAGED_BY, MANAGED_VALUE = "app.kubernetes.io/managed-by", "microcloud-ui"
HOT_MEMORY = 0.9  # of its limit: near an out-of-memory kill
MAX_ROWS = 200


@dataclass
class Rates:
    """The last CPU counter seen per pod, to work out the next rate."""

    last: dict[tuple[str, str, str], tuple[float, float]] = field(default_factory=dict)

    def rate(self, key: tuple[str, str, str], value: float, at: float) -> float | None:
        prev = self.last.get(key)
        self.last[key] = (value, at)
        if prev is None or at <= prev[1] or value < prev[0]:  # first, or restarted
            return None
        return (value - prev[0]) / (at - prev[1])

    def forget_except(self, project: str, seen: set[tuple[str, str, str]]) -> None:
        for key in [k for k in self.last if k[0] == project and k not in seen]:
            del self.last[key]


def node_samples(text: str) -> dict[tuple[str, str], dict[str, float]]:
    """A kubelet's ``/metrics/resource``: {(namespace, pod): {cpu, cpu_at, memory}}."""
    out: dict[tuple[str, str], dict[str, float]] = {}
    for s in parse(text).samples:
        ns, pod = s.labels.get("namespace"), s.labels.get("pod")
        if not ns or not pod:
            continue
        row = out.setdefault((ns, pod), {})
        if s.name == "pod_cpu_usage_seconds_total":
            row["cpu"] = s.value
            if s.timestamp_ms is not None:
                row["cpu_at"] = s.timestamp_ms / 1000
        elif s.name == "pod_memory_working_set_bytes":
            row["memory"] = s.value
    return out


def samples(
    project: str,
    found: dict[tuple[str, str], dict[str, float]],
    apps: dict[tuple[str, str], tuple[str, bool]],
    named: set[str],
    rates: Rates,
    now: float,
) -> list[Sample]:
    """The gauges to write: per pod in ``named`` namespaces, summed per namespace
    elsewhere. ``apps``: (namespace, pod) to (its app, whether a job's run made it): a
    job's pods are summed per app, as each run is a new pod name, and each name a new
    series kept for the store's retention (review)."""
    per: dict[tuple[str, str, str], dict[str, float]] = {}
    seen: set[tuple[str, str, str]] = set()
    for (ns, pod), row in found.items():
        key = (project, ns, pod)
        seen.add(key)
        cores = rates.rate(key, row["cpu"], row.get("cpu_at", now)) if "cpu" in row else None
        app, run = apps.get((ns, pod), ("", False))
        if ns not in named:
            out_key = (ns, "", "")
        elif run:
            out_key = (ns, app, "")
        else:
            out_key = (ns, app, pod)
        acc = per.setdefault(out_key, {})
        if cores is not None:
            acc["cpu"] = acc.get("cpu", 0.0) + cores
        if "memory" in row:
            acc["memory"] = acc.get("memory", 0.0) + row["memory"]
    rates.forget_except(project, seen)
    out = []
    for (ns, app, pod), acc in per.items():
        labels = {"project": project, "namespace": ns, "app": app, "pod": pod}
        if "cpu" in acc:
            out.append(Sample(CPU, labels, acc["cpu"]))
        if "memory" in acc:
            out.append(Sample(MEMORY, labels, acc["memory"]))
    return out


def app_of(pod: dict[str, Any]) -> str:
    """The app it belongs to: only the app's own workloads' pods (their label says so); a
    Helm chart's or kubectl's pods have no app here, whatever their name label (review)."""
    labels = (pod.get("metadata") or {}).get("labels") or {}
    if labels.get(MANAGED_BY) != MANAGED_VALUE:
        return ""
    return str(labels.get(APP_LABEL) or "")


def is_run(pod: dict[str, Any]) -> bool:
    """Made by a Job (a job's or a scheduled job's run): a new name every time."""
    return any(
        o.get("kind") == "Job" for o in (pod.get("metadata") or {}).get("ownerReferences") or []
    )


def _limited(spec: dict[str, Any]) -> dict[str, bool]:
    """Whether every container has a limit for CPU and for memory: else there's no one
    figure the pod's use can be set against (review)."""
    cs = spec.get("containers") or []
    pod_level = (spec.get("resources") or {}).get("limits") or {}
    return {
        r: bool(pod_level.get(r))
        or (bool(cs) and all(((c.get("resources") or {}).get("limits") or {}).get(r) for c in cs))
        for r in ("cpu", "memory")
    }


def table(
    metrics: list[dict[str, Any]],
    pods: list[dict[str, Any]],
    named: set[str],
    app: str = "",
) -> dict[str, Any]:
    """Now's use per pod (``named`` namespaces) or per namespace (elsewhere, figures only:
    no requests or limits to set a total against), hottest CPU first; ``app``: only its
    pods (before the cut, so a quiet app still shows: review)."""
    spec_of = {
        (
            str((p.get("metadata") or {}).get("namespace")),
            str((p.get("metadata") or {}).get("name")),
        ): p
        for p in pods
    }
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for m in metrics:
        meta = m.get("metadata") or {}
        ns, name = str(meta.get("namespace") or ""), str(meta.get("name") or "")
        cpu = sum(
            quantity(str((c.get("usage") or {}).get("cpu") or ""))
            for c in m.get("containers") or []
        )
        mem = sum(
            quantity(str((c.get("usage") or {}).get("memory") or ""))
            for c in m.get("containers") or []
        )
        pod = spec_of.get((ns, name)) or {}
        spec = pod.get("spec") or {}
        mine = ns in named
        if app and (not mine or app_of(pod) != app):
            continue
        req, lim = capacity.pod_needs(spec, "requests"), capacity.pod_needs(spec, "limits")
        limited = _limited(spec)
        if not mine:  # a namespace's total: figures only
            req = lim = {"cpu": 0.0, "memory": 0.0}
        lim = {r: v if limited[r] else 0.0 for r, v in lim.items()}
        key = (ns, name if mine else "")
        row = rows.setdefault(
            key,
            {
                "namespace": ns,
                "pod": name if mine else "",
                "app": app_of(pod) if mine else "",
                "node": str(spec.get("nodeName") or "") if mine else "",
                "pods": 0,
                "cpu": 0.0,
                "memory": 0.0,
                "cpu_request": 0.0,
                "cpu_limit": 0.0,
                "memory_request": 0.0,
                "memory_limit": 0.0,
                "restarts": 0,
            },
        )
        row["pods"] += 1
        row["cpu"] += cpu
        row["memory"] += mem
        row["cpu_request"] += req["cpu"]
        row["cpu_limit"] += lim["cpu"]
        row["memory_request"] += req["memory"]
        row["memory_limit"] += lim["memory"]
        row["restarts"] += sum(
            int(c.get("restartCount") or 0)
            for c in (pod.get("status") or {}).get("containerStatuses") or []
        )
    out = sorted(rows.values(), key=lambda r: (-r["cpu"], -r["memory"], r["namespace"], r["pod"]))
    # the top by CPU and the top by memory: either sort shows its own hottest (review)
    keep = {id(r) for r in out[:MAX_ROWS]}
    keep |= {id(r) for r in sorted(out, key=lambda r: -r["memory"])[:MAX_ROWS]}
    cut = [r for r in out if id(r) in keep]
    for r in cut:
        r["near_memory_limit"] = bool(
            r["pod"] and r["memory_limit"] and r["memory"] >= HOT_MEMORY * r["memory_limit"]
        )
        r["over_cpu_request"] = bool(r["pod"] and r["cpu_request"] and r["cpu"] > r["cpu_request"])
    return {"rows": cut, "more": len(out) - len(cut)}
