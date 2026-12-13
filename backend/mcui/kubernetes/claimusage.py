"""How full each claim is (D112): from each node's kubelet summary (``/stats/summary``,
through the API's node proxy, as pod usage, D107).

The LXD CSI driver reports a mounted filesystem claim's used bytes and inodes. Its
*size* comes from the claim itself (``status.capacity``, else what it asks for), never
the kubelet's ``capacityBytes``: for a ``cephfs`` claim that's the whole CephFS (seen
live: 134 GiB for a 1 GiB claim, which LXD still holds to 1 GiB as a quota). A claim no
running pod mounts has no figure (LXD gives none either: ``ceph`` volumes' state needs
``ceph.rbd.du``; ``cephfs`` reports its quota as used), nor has a raw block claim (the
driver reports only its size).

**History** (graphs, the estimate): every ``EVERY`` seconds, for each cluster that's up
while Kubernetes is on, two gauges go to the app's metric store: ``mcui_claim_used_bytes``
and ``mcui_claim_size_bytes``, labelled with the LXD ``project``, the ``namespace`` and the
``claim``. Kubernetes' own namespaces are left out, as on the Storage page.
"""

from __future__ import annotations

import time
from typing import Any

from mcui.metrics.store import Point, Sample

EVERY = 300  # seconds between history reads (the kubelet refreshes them about once a minute)
FRESH = 60  # seconds a read is reused by the pages
NODE_WAIT = 5.0  # seconds a node's kubelet is given (a page never waits on a dead one long)
USED = "mcui_claim_used_bytes"
SIZE = "mcui_claim_size_bytes"
WEEK = 7 * 86400
MIN_SPAN = 86400  # an estimate needs a day of history at least
MIN_POINTS = 12
HORIZON = 365  # days: further off than this isn't worth saying

Key = tuple[str, str]  # (namespace, claim)


def from_summary(summary: dict[str, Any]) -> dict[Key, dict[str, int]]:
    """A node's claims, as its kubelet sees them: used bytes and inodes per mounted claim.
    A claim mounted by several pods (ReadWriteMany) is one filesystem: its largest figure
    is kept. Raw block claims (no ``usedBytes``) are left out."""
    out: dict[Key, dict[str, int]] = {}
    for pod in summary.get("pods") or []:
        for v in pod.get("volume") or []:
            ref = v.get("pvcRef") or {}
            if not ref.get("name") or v.get("usedBytes") is None:
                continue
            key = (str(ref.get("namespace") or ""), str(ref["name"]))
            used = int(v.get("usedBytes") or 0)
            inodes = int(v.get("inodesUsed") or 0)
            have = out.get(key)
            if have is None or used > have["used"]:
                out[key] = {"used": used, "inodes": inodes}
    return out


def merge(nodes: list[dict[Key, dict[str, int]]]) -> dict[Key, dict[str, int]]:
    """Every node's claims as one: a claim mounted on two nodes (ReadWriteMany) keeps its
    largest figure."""
    out: dict[Key, dict[str, int]] = {}
    for found in nodes:
        for key, v in found.items():
            if key not in out or v["used"] > out[key]["used"]:
                out[key] = v
    return out


def size_bytes(claim: dict[str, Any]) -> int:
    """The claim's size: what it has (``capacity_gib``), else what it asks for."""
    gib = float(claim.get("capacity_gib") or 0) or float(claim.get("size_gib") or 0)
    return int(gib * 2**30)


def apply(claims: list[dict[str, Any]], used: dict[Key, dict[str, int]]) -> list[dict[str, Any]]:
    """The Storage page's claims with how full each is: ``used_bytes`` and ``used_pct``
    (None when no running pod mounts it, or it's a raw block claim, or a share), and
    ``mounted`` (measured now)."""
    for c in claims:
        measured = not c.get("share") and not c.get("block")
        got = used.get((str(c["namespace"]), str(c["name"]))) if measured else None
        size = size_bytes(c)
        c["size_bytes"] = size
        c["mounted"] = got is not None
        c["used_bytes"] = got["used"] if got else None
        c["used_pct"] = round(100 * got["used"] / size, 1) if got and size else None
    return claims


def samples(project: str, claims: list[dict[str, Any]]) -> list[Sample]:
    """History for the mounted claims: used and size."""
    out: list[Sample] = []
    for c in claims:
        if c.get("used_bytes") is None:
            continue
        labels = {"project": project, "namespace": str(c["namespace"]), "claim": str(c["name"])}
        out.append(Sample(USED, labels, float(c["used_bytes"])))
        out.append(Sample(SIZE, labels, float(c["size_bytes"])))
    return out


def full_in_days(points: list[Point], size: int, now: float | None = None) -> float | None:
    """When the claim fills at the rate it has grown over the last week: a straight line
    through its used bytes (least squares), in days from now. None when it isn't growing,
    there's under a day of history, or it's more than ``HORIZON`` days off."""
    now = time.time() if now is None else now
    pts = [(t, v) for t, v in points if t >= now - WEEK]
    if len(pts) < MIN_POINTS or pts[-1][0] - pts[0][0] < MIN_SPAN or size <= 0:
        return None
    n = len(pts)
    mt = sum(t for t, _ in pts) / n
    mv = sum(v for _, v in pts) / n
    var = sum((t - mt) ** 2 for t, _ in pts)  # never 0: the points span a day
    slope = sum((t - mt) * (v - mv) for t, v in pts) / var  # bytes a second
    if slope <= 0:
        return None
    last = pts[-1][1]
    if last >= size:
        return 0.0
    days = (size - last) / slope / 86400
    return round(days, 1) if days <= HORIZON else None


Mounts = dict[str, list[dict[str, Any]]]


def mounts(workload: dict[str, Any], pod_spec: dict[str, Any]) -> tuple[Mounts, Mounts]:
    """Where a workload's containers use each claim: ``(claims, templates)``, each a name
    -> [{container, path, read_only, device}]. ``claims`` are named in its pod volumes;
    ``templates`` are a StatefulSet's ``volumeClaimTemplates``, whose replicas' claims are
    ``<template>-<app>-<n>`` (kept apart, so a template never takes a claim of its name).
    A raw block claim (``volumeDevices``) is listed with ``device``: its path is the
    device's."""
    vols: dict[str, str] = {}
    for v in pod_spec.get("volumes") or []:
        c = (v.get("persistentVolumeClaim") or {}).get("claimName")
        if c:
            vols[str(v.get("name"))] = str(c)
    templates = {
        str((t.get("metadata") or {}).get("name"))
        for t in ((workload.get("spec") or {}).get("volumeClaimTemplates") or [])
    }
    claims: Mounts = {}
    tpl: Mounts = {}
    for ct in [*(pod_spec.get("initContainers") or []), *(pod_spec.get("containers") or [])]:
        uses = [(m, False) for m in ct.get("volumeMounts") or []]
        uses += [(m, True) for m in ct.get("volumeDevices") or []]
        for m, device in uses:
            name = str(m.get("name"))
            entry = {
                "container": str(ct.get("name")),
                "path": str(m.get("devicePath") if device else m.get("mountPath")),
                "read_only": bool(m.get("readOnly")),
                "device": device,
            }
            if name in vols:
                claims.setdefault(vols[name], []).append(entry)
            elif name in templates:
                tpl.setdefault(name, []).append(entry)
    return claims, tpl
