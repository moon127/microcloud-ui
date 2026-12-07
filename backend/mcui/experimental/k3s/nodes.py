"""What a k3s cluster's nodes are made of (D102): their VMs, the k3s and CSI setup, the
scripts run in them. Pure functions; ``service`` does the doing.

Found in the live spike (docs/experimental/k3s.md): nodes need ``migration.stateful``
off (MicroCloud turns it on server-wide, and LXD then refuses the CSI driver's
shared-filesystem disks) and DevLXD volume management on. Secrets (the join token, the
CSI driver's token) never appear in a command, which the Operations page shows: they're
pushed as files.
"""

from __future__ import annotations

import ipaddress
import json
import re
import shlex
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

# k3s releases we install, checked against the release's own checksums
VERSION = re.compile(r"^v1\.(\d{2})\.(\d{1,3})\+k3s(\d{1,2})$")
DEFAULT_VERSION = "v1.37.2+k3s1"
MIN_MINOR = 31  # the LXD CSI driver's oldest Kubernetes
CSI_CHART = "oci://ghcr.io/canonical/charts/lxd-csi-driver"
CSI_VERSION = "v0.0.8"
IMAGE = {
    "type": "image",
    "alias": "24.04",
    "server": "https://cloud-images.ubuntu.com/releases",
    "protocol": "simplestreams",
    "mode": "pull",
}
CLUSTER_KEY = "user.mcui.k3s"  # on each node: the cluster it belongs to
NAME = re.compile(r"^[a-z][a-z0-9-]{0,22}[a-z0-9]$")  # a cluster; its nodes add "-1"...
CONFIG_FILE = "/etc/rancher/k3s/config.yaml"  # holds the join token: pushed, mode 0600
CSI_TOKEN_FILE = "/root/.mcui-csi-token"  # noqa: S105 - a path, pushed then removed
RESOLV_FILE = "/etc/rancher/k3s/resolv.conf"  # the node DNS servers only, for CoreDNS


@dataclass(frozen=True)
class Size:
    cpu: int
    memory_gib: int
    disk_gib: int


PRESETS = {"small": Size(2, 4, 20), "medium": Size(4, 8, 50), "large": Size(8, 16, 100)}


def version_key(version: str) -> tuple[int, int, int]:
    """(minor, patch, k3s revision), to compare releases."""
    m = VERSION.match(version)
    if not m:
        raise ValueError(f"not a k3s release: {version}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def upgrades(current: str, releases: Iterable[str]) -> list[str]:
    """What ``current`` may be upgraded to, from the channels' releases: the newest of its
    own minor, and the newest of the next minor; never skipping a minor, as Kubernetes
    asks."""
    try:
        now = version_key(current)
    except ValueError:
        return []
    out = []
    for minor in (now[0], now[0] + 1):
        newer = []
        for r in set(releases):
            try:
                key = version_key(check_version(r))
            except ValueError:
                continue
            if key[0] == minor and key > now:
                newer.append((key, r))
        if newer:
            out.append(max(newer)[1])
    return out


def check_version(version: str) -> str:
    m = VERSION.match(version)
    if not m:
        raise ValueError(f"not a k3s release: {version}")
    if int(m.group(1)) < MIN_MINOR:
        raise ValueError(f"Kubernetes 1.{MIN_MINOR} or newer is needed (the LXD CSI driver's)")
    return version


def node_name(cluster: str, i: int) -> str:
    return f"{cluster}-{i}"


def vm(cluster: str, i: int, size: Size, pool: str, network: str) -> dict[str, object]:
    return {
        "name": node_name(cluster, i),
        "type": "virtual-machine",
        "source": IMAGE,
        "config": {
            "limits.cpu": str(size.cpu),
            "limits.memory": f"{size.memory_gib}GiB",
            # the CSI driver's disks are shared filesystems, refused on a stateful VM
            "migration.stateful": "false",
            "security.devlxd.management.volumes": "true",
            CLUSTER_KEY: cluster,
        },
        "devices": {
            "root": {"type": "disk", "path": "/", "pool": pool, "size": f"{size.disk_gib}GiB"},
            "eth0": {"type": "nic", "network": network, "name": "eth0"},
        },
        "start": True,
    }


def server_config(
    name: str,
    token: str,
    sans: list[str],
    join: str | None = None,
    own_dns: bool = False,
    agent_token: str = "",
) -> str:
    """k3s's config file (YAML; JSON is YAML). ``join``: the first server's address."""
    cfg: dict[str, object] = {
        "token": token,
        "node-name": name,
        "disable": ["servicelb"],  # the app makes OVN load balancers instead
        "tls-san": sans,
        "write-kubeconfig-mode": "0600",
    }
    if own_dns:
        # the pods' too: else k3s gives CoreDNS systemd's full list, the DHCP servers
        # included (D102 review)
        cfg["resolv-conf"] = RESOLV_FILE
    if agent_token:  # workers join with this: never able to join as a server (K5g)
        cfg["agent-token"] = agent_token
    if join:
        cfg["server"] = f"https://{join}:6443"
    else:
        cfg["cluster-init"] = True  # embedded etcd, so one node can grow to three
    return json.dumps(cfg, indent=2) + "\n"


def agent_config(name: str, token: str, join: str, own_dns: bool = False) -> str:
    """A worker's (a k3s agent, K5g): the cluster's token and a server to join."""
    cfg: dict[str, object] = {"token": token, "node-name": name, "server": f"https://{join}:6443"}
    if own_dns:
        cfg["resolv-conf"] = RESOLV_FILE
    return json.dumps(cfg, indent=2) + "\n"


# k3s's own unit for a server (as its install.sh writes it), written here rather than
# running install.sh from a tag, which nothing checks (D102 review)
UNIT = """[Unit]
Description=Lightweight Kubernetes
Documentation=https://k3s.io
Wants=network-online.target
After=network-online.target

[Install]
WantedBy=multi-user.target

[Service]
Type=notify
KillMode=process
Delegate=yes
LimitNOFILE=1048576
LimitNPROC=infinity
LimitCORE=infinity
TasksMax=infinity
TimeoutStartSec=0
Restart=always
RestartSec=5s
ExecStartPre=-/sbin/modprobe br_netfilter
ExecStartPre=-/sbin/modprobe overlay
ExecStart=/usr/local/bin/k3s server
"""


# a worker's: as install.sh writes it for an agent, Type=exec (an agent may not notify
# systemd it's ready; with notify, enable --now would wait for ever: review)
AGENT_UNIT = UNIT.replace("Type=notify", "Type=exec").replace("k3s server", "k3s agent")


def install_script(version: str, upgrade: bool = False, agent: bool = False) -> str:
    """Install k3s ``version`` for the VM's architecture: the binary, checked against the
    release's sha256sums (from the same release: it guards against a damaged download,
    not a compromised release), and k3s's systemd unit. The config file is in place.
    ``upgrade``: k3s is running, restart it on the new binary (its pods keep running)."""
    check_version(version)
    tag = version.replace("+", "%2B")
    base = f"https://github.com/k3s-io/k3s/releases/download/{tag}"
    return f"""set -euo pipefail
case "$(uname -m)" in
  x86_64) arch=amd64; bin=k3s ;;
  aarch64) arch=arm64; bin=k3s-arm64 ;;
  *) echo "k3s: $(uname -m) isn't supported here" >&2; exit 1 ;;
esac
cd "$(mktemp -d)"
get() {{
  for i in 1 2 3 4 5; do curl -fsSL --retry 3 -o "$1" "$2" && return 0; sleep 5; done
  return 1
}}
get "$bin" "{base}/$bin"
get sums "{base}/sha256sum-$arch.txt"
grep -E " $bin\\$" sums | sha256sum -c -
install -m 0755 "$bin" /usr/local/bin/k3s
for t in kubectl crictl ctr; do ln -sf k3s /usr/local/bin/$t; done
cat > /etc/systemd/system/k3s.service <<'UNIT'
{AGENT_UNIT if agent else UNIT}UNIT
systemctl daemon-reload
{"systemctl restart k3s" if upgrade else "systemctl enable --now k3s"}
"""


def snapshot_name(version: str) -> str:
    """The etcd snapshot taken before upgrading to ``version`` (letters, digits, -)."""
    return "mcui-before-" + re.sub(r"[^a-z0-9]+", "-", check_version(version).lower())


SNAPSHOTS = "/var/lib/rancher/k3s/server/db/snapshots"


def snapshot_script(version: str) -> str:
    """An etcd snapshot, kept on the node; prints its file's name, which k3s makes
    ``<name>-<node>-<unix time>``."""
    name = snapshot_name(version)
    save = f"k3s etcd-snapshot save --name {name} >/dev/null"
    return f"set -e\n{save}\nls -1t {SNAPSHOTS} | grep -m1 '^{name}-'"


# a snapshot's file name as k3s makes them (``<name>-<node>-<unix time>``, maybe .zip)
SNAPSHOT_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,250}")
MANUAL_SNAPSHOT = "mcui-manual"


def save_snapshot_script(name: str = MANUAL_SNAPSHOT) -> str:
    """An etcd snapshot taken now, kept on the node; prints its file's name."""
    if not re.fullmatch(r"[a-z0-9-]{1,60}", name):
        raise ValueError(f"not a snapshot name: {name!r}")
    return (
        f"set -e\nk3s etcd-snapshot save --name {name} >/dev/null\n"
        f"ls -1t {SNAPSHOTS} | grep -m1 '^{name}-'"
    )


def list_snapshots_script() -> str:
    """The node's etcd snapshots: ``name<TAB>bytes<TAB>unix time`` a line (none: no
    lines). Read from the disk, not the API: a cluster to restore may not answer."""
    return (
        f"[ -d {SNAPSHOTS} ] || exit 0\n"
        f"find {SNAPSHOTS} -maxdepth 1 -type f -printf '%f\\t%s\\t%T@\\n'"
    )


def parse_snapshots(out: str) -> list[dict[str, Any]]:
    """``list_snapshots_script``'s lines, newest first; odd lines skipped."""
    rows = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 3 or not SNAPSHOT_FILE.fullmatch(parts[0]):
            continue
        try:
            size, at = int(parts[1]), int(float(parts[2]))
        except ValueError:
            continue
        name = parts[0]
        kind = (
            "upgrade"
            if name.startswith("mcui-before-")
            else "manual"
            if name.startswith(MANUAL_SNAPSHOT + "-")
            else "scheduled"
            if name.startswith("etcd-snapshot-")
            else "other"
        )
        rows.append({"name": name, "size": size, "time": at, "kind": kind})
    return sorted(rows, key=lambda r: (r["time"], r["name"]), reverse=True)


STOP = "systemctl stop k3s"


def reset_script(snapshot: str) -> str:
    """On the first server, k3s stopped: etcd reset to one member from ``snapshot`` (k3s
    keeps the old data as db/etcd-old-<time>), then k3s started again (not waited for:
    Ready is asked of Kubernetes). k3s says it's done with "has been reset"; its exit
    status after a reset differs between releases, so that's what's checked."""
    if not SNAPSHOT_FILE.fullmatch(snapshot):
        raise ValueError(f"not a snapshot: {snapshot!r}")
    path = shlex.quote(f"{SNAPSHOTS}/{snapshot}")
    return f"""set -uo pipefail
test -f {path} || {{ echo "no snapshot {snapshot} here" >&2; exit 2; }}
systemctl stop k3s
log=$(mktemp)
timeout 900 k3s server --cluster-reset --cluster-reset-restore-path={path} >"$log" 2>&1
rc=$?
if [ $rc -ne 0 ] && ! grep -q 'has been reset' "$log"; then
  tail -n 20 "$log" >&2; rm -f "$log"; exit $rc
fi
rm -f "$log"
systemctl start --no-block k3s
"""


def forget_passwords_script(names: list[str]) -> str:
    """k3s's node-password Secrets for these nodes deleted: each sets its own again when
    it next registers (after a restore, the snapshot's may not be theirs)."""
    secrets = " ".join(shlex.quote(f"{n}.node-password.k3s") for n in names)
    return f"k3s kubectl -n kube-system delete secret --ignore-not-found {secrets}"


IS_ACTIVE = "systemctl is-active k3s"
# a worker's k3s restarted after a restore (no binary change: not an upgrade)
RESTART_AGENT = "systemctl restart --no-block k3s"


# where another server's etcd data goes before it joins again: one kept, the older removed
OLD_ETCD = "/var/lib/rancher/k3s/server/db/etcd-before-restore"


def rejoin_script() -> str:
    """On another server, after the first's reset: its etcd data moved aside (it would
    hold the old membership), then k3s started: it joins the first again, as when added
    (its config names the first). Its snapshots stay where they are."""
    db = "/var/lib/rancher/k3s/server/db"
    return f"""set -euo pipefail
systemctl stop k3s || true
rm -rf {OLD_ETCD}
if [ -d {db}/etcd ]; then mv {db}/etcd {OLD_ETCD}; fi
systemctl start --no-block k3s
"""


def drain_script(node: str) -> str:
    """Move a node's pods elsewhere before it restarts; undone by ``uncordon``."""
    return (
        f"k3s kubectl drain {shlex.quote(node)} --ignore-daemonsets --delete-emptydir-data "
        "--timeout=300s"
    )


def delete_node_script(node: str) -> str:
    """Take a node out of Kubernetes (its VM goes next)."""
    n = shlex.quote(node)
    return f"set -eu; k3s kubectl delete node {n} --ignore-not-found --wait=true --timeout=120s"


def uncordon_script(node: str) -> str:
    return f"k3s kubectl uncordon {shlex.quote(node)}"


def check_ip(value: str) -> str:
    """A plain IPv4 or IPv6 address. ``ipaddress`` also takes an IPv6 scope ID with any
    text after the "%" (a quote, ``$(…)``), and these values reach shell scripts and
    URLs: refused (D102 review)."""
    ip = ipaddress.ip_address(value.strip())
    if isinstance(ip, ipaddress.IPv6Address) and ip.scope_id is not None:
        raise ValueError(f"{value.strip()!r}: no scope IDs, please")
    return str(ip)


def check_dns(servers: list[str]) -> list[str]:
    out = [check_ip(s) for s in servers]
    if len(out) > 3:
        raise ValueError("at most three DNS servers")
    return out


def dns_script(servers: list[str]) -> str:
    """The nodes' DNS (systemd-resolved), which k3s's image pulls and CoreDNS follow."""
    checked = check_dns(servers)
    listed = shlex.quote(" ".join(checked))  # checked, and quoted all the same
    lines = shlex.quote("".join(f"nameserver {s}\n" for s in checked))
    return (
        "set -eu; mkdir -p /etc/systemd/resolved.conf.d /etc/rancher/k3s; "
        f"printf '[Resolve]\\nDNS=%s\\nDomains=~.\\n' {listed} "
        "> /etc/systemd/resolved.conf.d/mcui.conf; systemctl restart systemd-resolved; "
        f"printf '%s' {lines} > {RESOLV_FILE}"
    )


def csi_manifests(pools: list[tuple[str, str]]) -> str:
    """The LXD CSI driver (through k3s's Helm controller, so no Helm needed) and a
    StorageClass per Ceph pool: ``ceph`` (RBD, the default) and ``cephfs`` (shared)."""
    docs: list[dict[str, object]] = [
        {
            "apiVersion": "helm.cattle.io/v1",
            "kind": "HelmChart",
            "metadata": {"name": "lxd-csi-driver", "namespace": "kube-system"},
            "spec": {
                "chart": CSI_CHART,
                "version": CSI_VERSION,
                "targetNamespace": "lxd-csi",
                "createNamespace": True,
                "valuesContent": "snapshotter:\n  enabled: true\n",
            },
        }
    ]
    seen = set()
    for pool, driver in pools:
        cls = {"ceph": "ceph", "cephfs": "cephfs"}.get(driver)
        if cls is None or cls in seen:
            continue
        seen.add(cls)
        meta: dict[str, object] = {"name": cls}
        if cls == "ceph":
            meta["annotations"] = {"storageclass.kubernetes.io/is-default-class": "true"}
        docs.append(
            {
                "apiVersion": "storage.k8s.io/v1",
                "kind": "StorageClass",
                "metadata": meta,
                "provisioner": "lxd.csi.canonical.com",
                "parameters": {"storagePool": pool},
                "volumeBindingMode": "WaitForFirstConsumer",
                "allowVolumeExpansion": True,
                "reclaimPolicy": "Delete",
            }
        )
    return json.dumps({"apiVersion": "v1", "kind": "List", "items": docs})


def local_class(pool: str) -> dict[str, object]:
    """The ``local`` StorageClass (K5a): volumes on a local LXD pool, made on the member
    where the pod's node runs (the CSI driver sets the topology), so it binds when a pod
    is scheduled."""
    return {
        "apiVersion": "storage.k8s.io/v1",
        "kind": "StorageClass",
        "metadata": {"name": "local", "labels": {"app.kubernetes.io/managed-by": "microcloud-ui"}},
        "provisioner": "lxd.csi.canonical.com",
        "parameters": {"storagePool": pool},
        "volumeBindingMode": "WaitForFirstConsumer",
        "allowVolumeExpansion": True,
        "reclaimPolicy": "Delete",
    }


CSI_SCRIPT = f"""set -eu
trap 'rm -f {CSI_TOKEN_FILE}' EXIT  # the token goes even if a step fails (D102 review)
k3s kubectl create namespace lxd-csi --dry-run=client -o yaml | k3s kubectl apply -f -
k3s kubectl -n lxd-csi create secret generic lxd-csi-secret --from-file=token={CSI_TOKEN_FILE} \\
  --dry-run=client -o yaml | k3s kubectl apply -f -
rm -f {CSI_TOKEN_FILE}
k3s kubectl apply -f /root/.mcui-csi.json
k3s kubectl patch storageclass local-path \\
  -p '{{"metadata":{{"annotations":{{"storageclass.kubernetes.io/is-default-class":"false"}}}}}}' \\
  >/dev/null 2>&1 || true
"""


def kubeconfig(text: str, server: str) -> str:
    """k3s's admin kubeconfig, pointed at ``server`` (it says 127.0.0.1)."""
    host = check_ip(server)
    host = f"[{host}]" if ":" in host else host
    return re.sub(r"server: https://[^\s]+", lambda _: f"server: https://{host}:6443", text)


def ready_nodes(nodes_json: str) -> dict[str, dict[str, str]]:
    """``kubectl get nodes -o json`` as {name: {ready, version, roles}}."""
    out: dict[str, dict[str, str]] = {}
    for item in json.loads(nodes_json).get("items", []):
        conds = {
            c.get("type"): c.get("status") for c in item.get("status", {}).get("conditions", [])
        }
        labels = item.get("metadata", {}).get("labels", {})
        roles = sorted(
            k.rsplit("/", 1)[-1] for k in labels if k.startswith("node-role.kubernetes.io/")
        )
        out[item["metadata"]["name"]] = {
            "ready": "yes" if conds.get("Ready") == "True" else "no",
            "version": item.get("status", {}).get("nodeInfo", {}).get("kubeletVersion", ""),
            "roles": ",".join(roles),
        }
    return out
