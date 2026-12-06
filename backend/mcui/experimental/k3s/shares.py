"""Network shares as claims (D102, K5c): an NFS export or an SMB share on the LAN, mounted by
the node a pod runs on, through the Kubernetes project's CSI drivers for NFS and SMB
(installed in kube-system the first time a share of that kind is added; their node
plugins carry their own mount tools, so the nodes need nothing).

Shares are defined once per cluster (K5c part 3, owner 2026-12-06): a record in the app
(server, path, read-only, an SMB account), from which each stack that uses one gets its
own claim of the same name (a volume binds to one claim), labelled ``mcui/cluster-share``;
the account's changes reach every stack's copy. A share added straight to one stack (no
record) still works, for one-off cases.

A share is a PersistentVolume made for it (``Retain``: nothing here ever deletes data on
the server) bound to a claim of the stack, labelled ``mcui/share``; read-only unless
asked. An SMB share's credentials are a Secret beside the claim, write-only. Several apps
may use one share; it can't be grown or snapshotted (it isn't an LXD volume).
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
from dataclasses import dataclass
from typing import Any, Literal

from mcui.experimental.k3s.kube import Kube, KubeError, name

NFS_DRIVER = "nfs.csi.k8s.io"
SMB_DRIVER = "smb.csi.k8s.io"
# each chart from its release tag, not the repo index (whose links are to master: a
# version there doesn't fix the file; review)
TGZ = "https://raw.githubusercontent.com/kubernetes-csi/{0}/v{1}/charts/v{1}/{0}-{1}.tgz"
NFS_CHART = ("csi-driver-nfs", "4.13.6")
SMB_CHART = ("csi-driver-smb", "1.20.4")
LABEL = "mcui/share"
ORIGIN = "mcui/cluster-share"  # a stack's claim made from the cluster's share of that name
SOURCE = "mcui/share-source"  # what the claim mounts, for the Volumes page
NFS_VERSIONS = ("4.2", "4.1", "4.0", "3")
OURS = {"app.kubernetes.io/managed-by": "microcloud-ui"}
SIZE = "1Ti"  # nominal: a share has no size Kubernetes knows; never shown as one

# a host name or an address; a path or share name without spaces, commas, quotes or
# anything a mount command could read as options (they reach mount helpers)
LABEL_RE = r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
HOST = re.compile(rf"^(?=.{{1,253}}$){LABEL_RE}(\.{LABEL_RE})*$")
PATH = re.compile(r"^/[A-Za-z0-9._/@+-]{0,1023}$")
SHARE = re.compile(r"^[A-Za-z0-9._$@+-][A-Za-z0-9._$@+ -]{0,79}(/[A-Za-z0-9._@+-]{1,255})*$")
USER = re.compile(r"^[A-Za-z0-9._@$+-]{1,104}$")
DOMAIN = re.compile(r"^[A-Za-z0-9.-]{0,253}$")


@dataclass
class Share:
    name: str  # the claim's name in the stack
    kind: Literal["nfs", "smb"]
    server: str
    path: str  # NFS: the export's path; SMB: the share, optionally /sub/folders
    read_only: bool = True
    nfs_version: str = "4.1"
    uid: int = 1000  # SMB: whose files they appear to be (SMB has no Unix owners)
    gid: int = 1000


def _host(server: str) -> str:
    server = server.strip()
    try:
        addr: ipaddress.IPv4Address | ipaddress.IPv6Address | None = ipaddress.ip_address(server)
    except ValueError:
        addr = None
    if addr is None and (not HOST.match(server) or ".." in server):
        raise ValueError(f"{server!r} isn't a host name or address")
    if addr is not None and addr.version == 6:  # brackets the drivers may not take
        raise ValueError("an IPv6 server: give its host name")
    if addr is not None and (
        addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified
    ):
        raise ValueError(f"{server} isn't a server the nodes can reach")
    return server


def check(s: Share) -> None:
    """ValueError for anything the form gets wrong."""
    name(s.name, "claim name", label=False)
    if s.kind not in ("nfs", "smb"):
        raise ValueError("a share is NFS or SMB")
    s.server = _host(s.server)
    if s.kind == "nfs":
        if not PATH.match(s.path) or "/../" in f"{s.path}/":
            raise ValueError(f"{s.path!r} isn't an export's path (e.g. /volume1/media)")
        if s.nfs_version not in NFS_VERSIONS:
            raise ValueError(f"NFS {' or '.join(NFS_VERSIONS)}")
    else:
        s.path = s.path.strip("/")
        if not SHARE.match(s.path) or ".." in s.path.split("/"):
            raise ValueError(f"{s.path!r} isn't a share's name (e.g. media, or media/films)")
        for v in (s.uid, s.gid):
            if not 0 <= v <= 2**31 - 1:
                raise ValueError("a user or group id is 0 or more")


def source(s: Share) -> str:
    """As people write it: ``server:/path`` or ``//server/share``."""
    if s.kind == "nfs":
        return f"{s.server}:{s.path}"
    return f"//{s.server}/{s.path}"


def annotation(s: Share) -> str:
    """What a share's claim says it mounts (``SOURCE``)."""
    return source(s) + (" (read-only)" if s.read_only else "")


def check_credentials(username: str, password: str, domain: str) -> None:
    if not USER.match(username):
        raise ValueError("a username: letters, digits and . _ @ $ + -")
    if not password or len(password) > 256 or "\n" in password or "\x00" in password:
        raise ValueError("a password, on one line")
    if password != password.strip():  # the SMB driver trims it: it would never match (review)
        raise ValueError("a password can't start or end with a space")
    if not DOMAIN.match(domain):
        raise ValueError(f"{domain!r} isn't a domain")


def chart(kind: str) -> dict[str, Any]:
    """The kind's CSI driver, through k3s's Helm controller (as cert-manager)."""
    chart_name, version = NFS_CHART if kind == "nfs" else SMB_CHART
    return {
        "apiVersion": "helm.cattle.io/v1",
        "kind": "HelmChart",
        "metadata": {"name": chart_name, "namespace": "kube-system", "labels": OURS},
        "spec": {"chart": TGZ.format(chart_name, version), "targetNamespace": "kube-system"},
    }


def pv_name(stack: str, claim: str) -> str:
    """Unique per stack and claim: ``a-b``/``c`` and ``a``/``b-c`` differ (review)."""
    tag = hashlib.sha256(f"{stack}/{claim}".encode()).hexdigest()[:8]
    return f"mcui-share-{stack}-{claim}"[:230].rstrip("-.") + f"-{tag}"


def secret_name(claim: str) -> str:
    return f"{claim}-smb"[:253]


def objects(stack: str, s: Share, origin: str = "") -> tuple[dict[str, Any], dict[str, Any]]:
    """The PersistentVolume and its claim; ``origin``: the cluster's share it's made from."""
    labels = {**OURS, LABEL: s.kind, **({ORIGIN: origin} if origin else {})}
    access = "ReadOnlyMany" if s.read_only else "ReadWriteMany"
    if s.kind == "nfs":
        csi: dict[str, Any] = {
            "driver": NFS_DRIVER,
            "volumeHandle": f"{s.server}#{s.path}#{stack}#{s.name}",
            "volumeAttributes": {"server": s.server, "share": s.path},
        }
        options = [f"nfsvers={s.nfs_version}"]
    else:
        csi = {
            "driver": SMB_DRIVER,
            "volumeHandle": f"{s.server}/{s.path}#{stack}#{s.name}",
            "volumeAttributes": {"source": f"//{s.server}/{s.path}"},
            "nodeStageSecretRef": {"name": secret_name(s.name), "namespace": stack},
        }
        # SMB has no Unix owners: everything appears as the app's user (review: the
        # templates' apps run as particular users)
        options = [
            f"uid={s.uid}",
            f"gid={s.gid}",
            "dir_mode=0775",
            "file_mode=0664",
            "mfsymlinks",
            "noserverino",
        ]
    if s.read_only:
        csi["readOnly"] = True
        options.append("ro")
    pv = {
        "apiVersion": "v1",
        "kind": "PersistentVolume",
        "metadata": {"name": pv_name(stack, s.name), "labels": labels},
        "spec": {
            "capacity": {"storage": SIZE},
            "accessModes": [access],
            "persistentVolumeReclaimPolicy": "Retain",
            "storageClassName": "",
            "mountOptions": options,
            "csi": csi,
            "claimRef": {"namespace": stack, "name": s.name},
        },
    }
    pvc = {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {
            "name": s.name,
            "namespace": stack,
            "labels": labels,
            "annotations": {SOURCE: annotation(s)},
        },
        "spec": {
            "accessModes": [access],
            "storageClassName": "",
            "volumeName": pv_name(stack, s.name),
            "resources": {"requests": {"storage": SIZE}},
        },
    }
    return pv, pvc


def secret(stack: str, claim: str, username: str, password: str, domain: str) -> dict[str, Any]:
    data = {"username": username, "password": password}
    if domain:
        data["domain"] = domain
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {
            "name": secret_name(claim),
            "namespace": stack,
            "labels": {**OURS, LABEL: "smb"},
        },
        "type": "Opaque",
        "stringData": data,
    }


def is_share(pvc: dict[str, Any]) -> str:
    """'nfs' or 'smb' for a share's claim (by its label), else ''."""
    return str(((pvc.get("metadata") or {}).get("labels") or {}).get(LABEL) or "")


def origin(pvc: dict[str, Any]) -> str:
    """The cluster's share a stack's claim was made from (by its label), else ''."""
    return str(((pvc.get("metadata") or {}).get("labels") or {}).get(ORIGIN) or "")


def ours(pv: dict[str, Any], stack: str, claim: str) -> bool:
    """Is ``pv`` a share volume the app made for this claim? Not a label anyone with the
    kubeconfig could add to an LXD volume's claim (review)."""
    meta, spec = pv.get("metadata") or {}, pv.get("spec") or {}
    ref = spec.get("claimRef") or {}
    return (
        (meta.get("labels") or {}).get(LABEL) in ("nfs", "smb")
        and (spec.get("csi") or {}).get("driver") in (NFS_DRIVER, SMB_DRIVER)
        and (ref.get("namespace"), ref.get("name")) == (stack, claim)
    )


async def verified(k: Kube, pvc: dict[str, Any]) -> str:
    """``is_share``, checked against its volume: '' unless the claim is labelled a share
    and bound to (or naming) a share volume the app made for it."""
    kind = is_share(pvc)
    meta = pvc.get("metadata") or {}
    vol = str((pvc.get("spec") or {}).get("volumeName") or "")
    if not kind or not vol:
        return ""
    try:
        pv = await k.get(f"/api/v1/persistentvolumes/{name(vol, label=False)}")
    except (KubeError, ValueError):
        return ""
    return kind if ours(pv, str(meta.get("namespace")), str(meta.get("name"))) else ""
