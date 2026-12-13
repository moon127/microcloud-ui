"""A cluster's storage (D102, K5b): its claims, what uses each and its LXD volume; growing
one; snapshots of a claim (CSI VolumeSnapshots through the LXD CSI driver, which makes LXD
volume snapshots) and restoring one to a new claim.

Reading covers every namespace but Kubernetes' own; changes are only in stacks the app
made, as for apps. A claim's LXD volume is ``csi-<its PV's uuid, without dashes>``.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from mcui.kubernetes import shares
from mcui.kubernetes.kube import Kube, KubeError, name

SNAP = "/apis/snapshot.storage.k8s.io/v1"
SNAP_CLASS = "lxd"  # the app's VolumeSnapshotClass (the chart makes none)
# its source's size, class and access, kept on a snapshot when it's taken: the LXD CSI
# driver gives no restoreSize, and a restore asking for less never provisions (review)
SOURCE = "mcui/source"
SYSTEM = ("kube-system", "kube-public", "kube-node-lease", "lxd-csi")
MAX_GIB = 4096
DRIVER = "lxd.csi.canonical.com"
UNITS = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40, "Pi": 2**50, "Ei": 2**60,
         "n": 10**-9, "u": 10**-6, "m": 10**-3, "k": 10**3, "M": 10**6, "G": 10**9,
         "T": 10**12, "P": 10**15, "E": 10**18, "": 1}  # fmt: skip
# a number, then a suffix or an exponent (``12e6``, as Kubernetes keeps some) (review)
QUANTITY = re.compile(
    # n and u: metrics-server gives CPU in nanocores ("1029842n"; K5m review)
    r"^([0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:([KMGTPE]i|[numkMGTPE])|[eE]([+-]?[0-9]+))?$"
)


def quantity(q: str) -> float:
    """A Kubernetes quantity (``10Gi``, ``5G``, ``512Mi``, ``12e9``, ``250m``) as a number
    (bytes, cores); 0 if it isn't one."""
    m = QUANTITY.match(q.strip()) if q else None
    if not m:
        return 0.0
    scale = 10.0 ** int(m.group(3)) if m.group(3) else UNITS[m.group(2) or ""]
    return float(m.group(1)) * scale


def gib(q: str) -> float:
    """A Kubernetes quantity in GiB; 0 if it isn't one."""
    return quantity(q) / 2**30


def lxd_volume(pv: str) -> str:
    """The LXD custom volume the CSI driver made for a PersistentVolume."""
    return "csi-" + pv.removeprefix("pvc-").replace("-", "") if pv.startswith("pvc-") else ""


def snapshot_class() -> dict[str, Any]:
    return {
        "apiVersion": "snapshot.storage.k8s.io/v1",
        "kind": "VolumeSnapshotClass",
        "metadata": {
            "name": SNAP_CLASS,
            "labels": {"app.kubernetes.io/managed-by": "microcloud-ui"},
        },
        "driver": DRIVER,
        "deletionPolicy": "Delete",
    }


async def _items(k: Kube, path: str) -> list[dict[str, Any]]:
    return list((await k.get(path)).get("items") or [])


async def ours(k: Kube) -> set[str]:
    """The namespaces the app made (its stacks)."""
    return {
        str((n.get("metadata") or {}).get("name"))
        for n in await _items(k, "/api/v1/namespaces")
        if ((n.get("metadata") or {}).get("labels") or {}).get("app.kubernetes.io/managed-by")
        == "microcloud-ui"
    }


def _source(s: dict[str, Any]) -> dict[str, Any]:
    ann = ((s.get("metadata") or {}).get("annotations") or {}).get(SOURCE)
    try:
        got = json.loads(ann) if ann else {}
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


async def snapshots(k: Kube) -> list[dict[str, Any]] | None:
    """Every VolumeSnapshot; None if the cluster has no snapshot support (no CRDs)."""
    try:
        items = await _items(k, f"{SNAP}/volumesnapshots")
    except KubeError as e:
        if e.status == 404:
            return None
        raise
    mine = await ours(k) if items else set()
    out = []
    for s in items:
        meta, spec, st = s.get("metadata") or {}, s.get("spec") or {}, s.get("status") or {}
        if meta.get("namespace") in SYSTEM:
            continue
        err = (st.get("error") or {}).get("message", "")
        src = _source(s)
        out.append(
            {
                "namespace": meta.get("namespace"),
                "name": meta.get("name"),
                "managed": meta.get("namespace") in mine,  # changes only in its stacks (review)
                "claim": (spec.get("source") or {}).get("persistentVolumeClaimName") or "",
                "ready": bool(st.get("readyToUse")) and not meta.get("deletionTimestamp"),
                "deleting": bool(meta.get("deletionTimestamp")),
                "size_gib": gib(str(st.get("restoreSize") or "")) or float(src.get("size_gib", 0)),
                "created": st.get("creationTime") or meta.get("creationTimestamp", ""),
                "error": str(err),
            }
        )
    return sorted(out, key=lambda x: (str(x["namespace"]), str(x["created"])))


async def claims(
    k: Kube, apps_of: dict[tuple[str, str], set[str]] | None = None, namespace: str = ""
) -> list[dict[str, Any]]:
    """Every claim outside Kubernetes' own namespaces (or in ``namespace`` only): its
    size, class, state, the pods (by app) using it, and ``apps_of``'s apps (scaled to
    none, say), its LXD volume, whether it's in a stack the app made, and its snapshots'
    count."""
    where = f"/api/v1/namespaces/{name(namespace)}" if namespace else "/api/v1"
    nss = {
        str((n.get("metadata") or {}).get("name")): (n.get("metadata") or {}).get("labels") or {}
        for n in await _items(k, "/api/v1/namespaces")
    }
    users: dict[tuple[str, str], set[str]] = {}
    for p in await _items(k, f"{where}/pods"):
        meta = p.get("metadata") or {}
        app = ((meta.get("labels") or {}).get("app.kubernetes.io/name")) or meta.get("name")
        for v in (p.get("spec") or {}).get("volumes") or []:
            c = (v.get("persistentVolumeClaim") or {}).get("claimName")
            if c:
                users.setdefault((str(meta.get("namespace")), str(c)), set()).add(str(app))
    for key, names in (apps_of or {}).items():
        users.setdefault(key, set()).update(names)
    out = []
    for c in await _items(k, f"{where}/persistentvolumeclaims"):
        meta, spec, st = c.get("metadata") or {}, c.get("spec") or {}, c.get("status") or {}
        ns = str(meta.get("namespace"))
        if ns in SYSTEM:
            continue
        conds = {str(x.get("type")) for x in st.get("conditions") or []}
        failed = _resize_error(c)
        req = gib(str(((spec.get("resources") or {}).get("requests") or {}).get("storage", "")))
        has = gib(str((st.get("capacity") or {}).get("storage", "")))
        out.append(
            {
                "namespace": ns,
                "name": meta.get("name"),
                "managed": nss.get(ns, {}).get("app.kubernetes.io/managed-by") == "microcloud-ui",
                "class": spec.get("storageClassName", ""),
                "access": list(spec.get("accessModes") or []),
                # a raw block device, not a filesystem: never measured (D112)
                "block": spec.get("volumeMode") == "Block",
                "phase": st.get("phase", ""),
                "size_gib": req,
                "capacity_gib": has,
                # asked for more than it has: being grown (or the filesystem waits for a pod)
                "growing": bool(has and req > has)
                or bool(conds & {"Resizing", "FileSystemResizePending"}),
                "error": failed,
                "used_by": sorted(users.get((ns, str(meta.get("name"))), set())),
                "volume": ""
                if shares.is_share(c)
                else lxd_volume(str(spec.get("volumeName") or "")),
                # a network share (K5c): what it mounts, not a size
                "share": shares.is_share(c),
                "source": str((meta.get("annotations") or {}).get(shares.SOURCE, "")),
                "cluster_share": shares.origin(c),
            }
        )
    return sorted(out, key=lambda x: (not x["managed"], str(x["namespace"]), str(x["name"])))


async def _snapshots_of(k: Kube, ns: str, claim: str) -> list[str]:
    try:
        items = await _items(k, f"{SNAP}/namespaces/{name(ns)}/volumesnapshots")
    except KubeError as e:
        if e.status == 404:
            return []
        raise
    return sorted(
        str((s.get("metadata") or {}).get("name"))
        for s in items
        if ((s.get("spec") or {}).get("source") or {}).get("persistentVolumeClaimName") == claim
    )


RESIZE_ERRORS = ("ControllerResizeError", "NodeResizeError")


def _resize_error(c: dict[str, Any]) -> str:
    """Why growing it failed (a full pool, the project's disk limit), if it did (review)."""
    for x in (c.get("status") or {}).get("conditions") or []:
        if x.get("type") in RESIZE_ERRORS and x.get("status") == "True":
            return str(x.get("message") or x.get("type"))
    return ""


async def delete_snapshots_of(k: Kube, ns: str, claim: str) -> None:
    """A claim's snapshots, before the claim itself goes (LXD deletes a volume's
    snapshots with it: they'd be left listed, unable to restore)."""
    for snap in await _snapshots_of(k, ns, claim):
        await k.delete(f"{SNAP}/namespaces/{name(ns)}/volumesnapshots/{name(snap, label=False)}")


def _claim_path(ns: str, claim: str) -> str:
    return f"/api/v1/namespaces/{name(ns)}/persistentvolumeclaims/{name(claim, label=False)}"


async def grow(k: Kube, ns: str, claim: str, size_gib: int) -> None:
    """A claim asks for more: the CSI driver grows its LXD volume, and the filesystem
    (online, or when a pod next mounts it). Never smaller (Kubernetes can't)."""
    pvc = await k.get(_claim_path(ns, claim))
    if shares.is_share(pvc):
        raise KubeError(f"{claim} is a network share: its size is the server's", 409)
    if (pvc.get("status") or {}).get("phase") != "Bound":  # Kubernetes refuses it (review)
        raise KubeError(f"{claim} isn't bound to a volume yet: an app must use it first", 409)
    spec = pvc.get("spec") or {}
    now = gib(str(((spec.get("resources") or {}).get("requests") or {}).get("storage", "")))
    if _resize_error(pvc):  # a grow that failed: retried, at any size above what it has
        now = gib(str(((pvc.get("status") or {}).get("capacity") or {}).get("storage", "")))
    if not now < size_gib <= MAX_GIB:
        raise KubeError(f"{claim} is {now:g} GiB: give a larger size, at most {MAX_GIB}", 400)
    cls = str(spec.get("storageClassName") or "")
    if cls:
        sc = await k.get(f"/apis/storage.k8s.io/v1/storageclasses/{name(cls, label=False)}")
        if not sc.get("allowVolumeExpansion"):
            raise KubeError(f"its storage class {cls} doesn't allow growing", 409)
    patch = {"spec": {"resources": {"requests": {"storage": f"{size_gib}Gi"}}}}
    await k.patch(_claim_path(ns, claim), patch)


async def snapshot(k: Kube, ns: str, claim: str, snap: str) -> None:
    """A snapshot of a bound claim, named ``snap``, through the app's snapshot class."""
    pvc = await k.get(_claim_path(ns, claim))
    if shares.is_share(pvc):
        raise KubeError(f"{claim} is a network share: snapshot it on its server", 409)
    if (pvc.get("status") or {}).get("phase") != "Bound":
        raise KubeError(f"{claim} isn't bound to a volume yet", 409)
    cls = str((pvc.get("spec") or {}).get("storageClassName") or "")
    if cls:  # only LXD's volumes have LXD snapshots (k3s's local-path, say, hasn't) (review)
        sc = await k.get(f"/apis/storage.k8s.io/v1/storageclasses/{name(cls, label=False)}")
        if sc.get("provisioner") != DRIVER:
            raise KubeError(f"{claim} isn't an LXD volume ({cls}): no snapshots", 409)
    try:
        have = await k.get(f"{SNAP}/volumesnapshotclasses/{SNAP_CLASS}")
        if have.get("driver") != DRIVER:
            raise KubeError(f"the cluster's snapshot class {SNAP_CLASS} isn't LXD's", 409)
    except KubeError as e:
        if e.status != 404:
            raise
        try:
            await k.create(f"{SNAP}/volumesnapshotclasses", snapshot_class())
        except KubeError as e2:
            if e2.status == 404:  # no CRDs: the CSI driver's snapshotter isn't installed
                raise KubeError("the cluster has no snapshot support", 409) from e2
            if e2.status != 409:  # made meanwhile is fine
                raise
    spec = pvc.get("spec") or {}
    source = {
        "size_gib": gib(
            str(((spec.get("resources") or {}).get("requests") or {}).get("storage", ""))
        ),
        "class": cls,
        "access": list(spec.get("accessModes") or []),
    }
    body = {
        "apiVersion": "snapshot.storage.k8s.io/v1",
        "kind": "VolumeSnapshot",
        "metadata": {
            "name": snap,
            "namespace": ns,
            "labels": {"app.kubernetes.io/managed-by": "microcloud-ui"},
            "annotations": {SOURCE: json.dumps(source, sort_keys=True)},
        },
        "spec": {
            "volumeSnapshotClassName": SNAP_CLASS,
            "source": {"persistentVolumeClaimName": claim},
        },
    }
    try:
        await k.create(f"{SNAP}/namespaces/{name(ns)}/volumesnapshots", body)
    except KubeError as e:
        if e.status == 409:
            raise KubeError(f"{ns} has a snapshot {snap} already", 409) from e
        raise


async def restore(k: Kube, ns: str, snap: str, claim: str) -> None:
    """A new claim from a ready snapshot: its source's class and access, the snapshot's
    size (an app can then use it as an existing claim). Never over an existing claim."""
    s = await k.get(f"{SNAP}/namespaces/{name(ns)}/volumesnapshots/{name(snap, label=False)}")
    st = s.get("status") or {}
    if not st.get("readyToUse"):
        raise KubeError(f"snapshot {snap} isn't ready yet", 409)
    if (s.get("metadata") or {}).get("deletionTimestamp"):
        raise KubeError(f"snapshot {snap} is being deleted", 409)
    source = ((s.get("spec") or {}).get("source") or {}).get("persistentVolumeClaimName")
    if not source:
        raise KubeError(f"snapshot {snap} isn't of a claim: restore it with kubectl", 409)
    kept = _source(s)  # as it was when taken (the app's snapshots)
    try:
        src = (await k.get(_claim_path(ns, str(source)))).get("spec") or {}
    except KubeError as e:
        if e.status != 404:
            raise
        src = {}
    if not kept and not src:  # its class and size unknown: not guessed (review)
        raise KubeError(f"its claim {source} is gone: restore it with kubectl", 409)
    cls = str(kept.get("class") or src.get("storageClassName") or "")
    access = kept.get("access") or src.get("accessModes") or []
    had = gib(str(((src.get("resources") or {}).get("requests") or {}).get("storage", "")))
    # never less than the snapshot's volume: the driver refuses a smaller one (review)
    size = max(gib(str(st.get("restoreSize") or "")), float(kept.get("size_gib") or 0), had) or 1
    body: dict[str, Any] = {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {
            "name": claim,
            "namespace": ns,
            "labels": {"app.kubernetes.io/managed-by": "microcloud-ui"},
            "annotations": {"mcui/restored-from": snap},
        },
        "spec": {
            "accessModes": access,
            "resources": {"requests": {"storage": f"{max(1, math.ceil(size))}Gi"}},
            "dataSource": {
                "apiGroup": "snapshot.storage.k8s.io",
                "kind": "VolumeSnapshot",
                "name": snap,
            },
        },
    }
    if cls:
        body["spec"]["storageClassName"] = cls
    try:
        await k.create(f"/api/v1/namespaces/{name(ns)}/persistentvolumeclaims", body)
    except KubeError as e:
        if e.status == 409:
            raise KubeError(f"{ns} has a claim {claim} already", 409) from e
        raise


async def delete_snapshot(k: Kube, ns: str, snap: str) -> None:
    """Never while a claim restored from it waits for its data: the classes bind on first
    use, so the copy is made only when an app mounts it (review)."""
    for c in await _items(k, f"/api/v1/namespaces/{name(ns)}/persistentvolumeclaims"):
        src = (c.get("spec") or {}).get("dataSource") or {}
        waiting = (c.get("status") or {}).get("phase") != "Bound"
        if src.get("kind") == "VolumeSnapshot" and src.get("name") == snap and waiting:
            who = (c.get("metadata") or {}).get("name")
            raise KubeError(
                f"claim {who} is restored from it once an app uses it: use or delete that "
                "claim first",
                409,
            )
    await k.delete(f"{SNAP}/namespaces/{name(ns)}/volumesnapshots/{name(snap, label=False)}")


async def delete_claim(k: Kube, ns: str, claim: str, shares_too: bool = False) -> None:
    """A claim no pod uses (one kept from a deleted app, say), and its LXD volume."""
    for p in await _items(k, f"/api/v1/namespaces/{name(ns)}/pods"):
        for v in (p.get("spec") or {}).get("volumes") or []:
            if (v.get("persistentVolumeClaim") or {}).get("claimName") == claim:
                who = (p.get("metadata") or {}).get("name")
                raise KubeError(f"pod {who} uses {claim}: delete or change its app first", 409)
    try:
        pvc: dict[str, Any] | None = await k.get(_claim_path(ns, claim))
    except KubeError as e:
        if e.status != 404:
            raise
        pvc = None  # gone already: a share's volume may still be left (a retry; review)
    kind = await shares.verified(k, pvc) if pvc else ""
    # a copy of one of the cluster's shares: anyone managing the stack (K5c part 3)
    copy = bool(kind and pvc and shares.origin(pvc))
    if (kind or (pvc and shares.is_share(pvc))) and not shares_too and not copy:
        raise KubeError(f"{claim} is a network share: cluster admins remove those", 409)
    snaps = [] if kind else await _snapshots_of(k, ns, claim)
    if snaps:  # they'd go with its LXD volume, leaving snapshots that can't restore (review)
        raise KubeError(f"{claim} has snapshots ({', '.join(snaps)}): delete them first", 409)
    vol = str(((pvc or {}).get("spec") or {}).get("volumeName") or shares.pv_name(ns, claim))
    if pvc is not None:
        await k.delete(_claim_path(ns, claim))
    if kind or (pvc is None and (shares_too or await _copy_left(k, ns, claim, vol))):
        await delete_share_volume(k, ns, claim, vol)


async def _copy_left(k: Kube, ns: str, claim: str, vol: str) -> bool:
    """A copy of one of the cluster's shares whose claim went but not its volume (a
    delete cut short): whoever manages the stack finishes it (review)."""
    try:
        pv = await k.get(f"/api/v1/persistentvolumes/{name(vol, label=False)}")
    except KubeError as e:
        if e.status != 404:
            raise
        return False
    return shares.ours(pv, ns, claim) and bool(shares.origin(pv))


async def delete_share_volume(k: Kube, ns: str, claim: str, vol: str) -> None:
    """A share's volume, if it's one the app made for this claim, and its credentials;
    the data on the server is never touched (``Retain``, no driver call)."""
    path = f"/api/v1/persistentvolumes/{name(vol, label=False)}"
    try:
        pv = await k.get(path)
    except KubeError as e:
        if e.status != 404:
            raise
        return
    if not shares.ours(pv, ns, claim):
        return
    await k.delete(path)
    if ((pv.get("metadata") or {}).get("labels") or {}).get(shares.LABEL) == "smb":
        secret = name(shares.secret_name(claim), label=False)
        await k.delete(f"/api/v1/namespaces/{name(ns)}/secrets/{secret}")
