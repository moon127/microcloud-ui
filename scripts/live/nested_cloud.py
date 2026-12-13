"""MicroClouds in VMs inside the test project (owner, 2026-12-13: "yes to all 3", D113), for
the tests that change a whole cluster, and for disaster recovery between two clouds.
Nested KVM works on the members (``nested_kvm_probe.py``), so they can run VMs too.

    .venv/bin/python scripts/live/nested_cloud.py up --listen <an agreed uplink address> \
        --out <a private folder, outside the repo> [--cloud nested|dr]
    .venv/bin/python scripts/live/nested_cloud.py status [--cloud …]
    .venv/bin/python scripts/live/nested_cloud.py down [--cloud …]

Two kinds (``--cloud``), one up at a time (they share the project's raised limits):

- ``nested`` (the default): one MicroCloud of three VMs ``mcui-test-nested-1..3``, one on
  each member, MicroCeph on a 20 GiB block volume each, for the cluster-wide tests
  (``nested_cluster_tests.py``);
- ``dr``: two separate one-VM MicroClouds, ``mcui-test-dra-1`` (A) and ``mcui-test-drb-1``
  (B), on different members, with local storage on a 20 GiB block volume each, for the
  disaster-recovery tests (``dr_tests.py``): back up on A, lose A, restore on B.

``up`` makes, as MicroCloud 3.4.1's docs do it (install.md, initialize.md):

- each kind's two OVN networks, NATed, never routed, with documentation addresses: the
  members' (``mcui-test-nested``, 198.51.100.0/24; ``mcui-test-dr``, 192.0.2.0/24) and, on
  a second NIC, their OVN uplink (``…-up``, 203.0.113.0/24);
- the VMs: 2 vCPU, 5 GiB, a 20 GiB root, the storage volume;
- the snaps (LXD 6/stable, MicroCeph tentacle, MicroOVN 26.03, MicroCloud 3/stable), then
  ``microcloud preseed`` with a fixed initiator address (no multicast);
- a network forward from ``--listen`` (an address of the uplink's agreed for tests, never
  in the repo) to each VM's LXD API (8443, 8444, …) and, for ``nested``, each Ceph
  manager's metrics (9283, 9284, 9285), with Ceph's ``prometheus`` module enabled;
- per cloud, a client and a metrics certificate made on the Mac in ``--out`` (``dr``: its
  ``a/`` and ``b/``), trusted by its LXD, with its cluster certificate and a config for a
  scratch app.

The test project's limits are raised for as long as it's up, and the old ones kept on the
project (``user.mcui-<cloud>``) for ``down`` to put back. Ceph's fullness is checked before
and watched during ``up``; over 87.5%, it stops and takes everything down. ``down`` removes
the forward, the VMs, their volumes, the networks and the images pulled, then puts the
limits back. Instances inside get no internet through the uplink (the outer OVN port only
passes the VM's own addresses); the VMs themselves do, for snaps and images.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import secrets
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    PROJECT,
    Guard,
    ceph_guard,
    delete_images,
    delete_instance,
    images,
    members,
    wait_guarded,
)
from lxd_api import exec_, req, wait  # noqa: E402

UPSUB = "203.0.113"  # the uplink networks' (documentation range)


@dataclass(frozen=True)
class Cloud:
    """One kind of nested set-up: its networks, its clusters (each a list of VM names), how
    they store, and what the project needs raised."""

    key: str
    net: str
    subnet: str
    clusters: tuple[tuple[str, ...], ...]
    ceph: bool
    limits: dict[str, str]

    @property
    def upnet(self) -> str:
        return f"{self.net}-up"

    @property
    def vms(self) -> list[str]:
        return [vm for c in self.clusters for vm in c]

    @property
    def state(self) -> str:
        return f"user.mcui-{self.key}"

    def addr(self, vm: str) -> str:
        return f"{self.subnet}.{11 + self.vms.index(vm)}"

    def port(self, vm: str, base: int = 8443) -> int:
        """``vm``'s forwarded port for ``base`` (its LXD API, or a Ceph manager's 9283)."""
        return base + self.vms.index(vm)

    def folder(self, out: Path, cluster: tuple[str, ...]) -> Path:
        """Where one cluster's credentials and app config go."""
        if len(self.clusters) == 1:
            return out
        return out / "ab"[self.clusters.index(cluster)]


NESTED = Cloud(
    key="nested",
    net="mcui-test-nested",
    subnet="198.51.100",
    clusters=(("mcui-test-nested-1", "mcui-test-nested-2", "mcui-test-nested-3"),),
    ceph=True,
    limits={
        "limits.virtual-machines": "3",
        "limits.instances": "3",
        "limits.cpu": "6",
        "limits.memory": "16GiB",
        "limits.disk": "130GiB",
    },
)
DR = Cloud(
    key="dr",
    net="mcui-test-dr",
    subnet="192.0.2",
    clusters=(("mcui-test-dra-1",), ("mcui-test-drb-1",)),
    ceph=False,
    limits={
        "limits.virtual-machines": "2",
        "limits.instances": "2",
        "limits.cpu": "4",
        "limits.memory": "11GiB",
        "limits.disk": "90GiB",
    },
)
CLOUDS = {c.key: c for c in (NESTED, DR)}

# the nested cloud's, as nested_cluster_tests.py uses them
NET, STATE, VMS = NESTED.net, NESTED.state, NESTED.vms

IMAGE = {
    "type": "image",
    "alias": "24.04",
    "server": "https://cloud-images.ubuntu.com/releases",
    "protocol": "simplestreams",
    "mode": "pull",
}
SNAPS = """
snap install lxd --channel=6/stable --cohort=+ &&
snap install microceph --channel=tentacle/stable --cohort=+ &&
snap install microovn --channel=26.03/stable --cohort=+ &&
snap install microcloud --channel=3/stable --cohort=+ &&
snap refresh --hold lxd microceph microovn microcloud
"""
# the second NIC is the OVN uplink: up, with no address (requirements.md)
NETPLAN = """cat > /etc/netplan/99-microcloud.yaml <<'EOF'
network:
  version: 2
  ethernets:
    enp6s0:
      accept-ra: false
      dhcp4: false
      link-local: []
EOF
chmod 600 /etc/netplan/99-microcloud.yaml && netplan apply"""
guard = Guard()  # the Ceph guard's, while ``up`` runs


def say(*a: object) -> None:
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def run(vm: str, cmd: str, what: str) -> str:
    rc, out, err = exec_(vm, cmd)
    if rc != 0:
        raise SystemExit(f"{vm}: {what} failed ({rc}): {(err or out)[-800:]}")
    return out


def check_stop() -> None:
    guard.check()


def project() -> dict[str, str]:
    return dict(req("GET", f"/1.0/projects/{PROJECT}")["metadata"]["config"])


def set_project(config: dict[str, str]) -> None:
    p = req("GET", f"/1.0/projects/{PROJECT}")["metadata"]
    body = {"config": config, "description": p.get("description", "")}
    req("PUT", f"/1.0/projects/{PROJECT}", json=body)


def up(cloud: Cloud, listen: str, out: Path) -> None:
    if out.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        raise SystemExit("--out must be outside the repository: it holds keys and a config")
    config = project()
    if any(c.state in config for c in CLOUDS.values()):
        raise SystemExit("one is up already (or a run stopped halfway): `down` it first")
    out.mkdir(parents=True, exist_ok=True)
    out.chmod(0o700)
    keep = images()
    global guard
    with ceph_guard() as guard:
        before = project()
        state = {k: before.get(k) for k in cloud.limits} | {"images": sorted(keep)}
        set_project(before | cloud.limits | {cloud.state: json.dumps(state)})
        say("limits raised:", ", ".join(f"{k}={v}" for k, v in cloud.limits.items()))
        try:
            build(cloud, listen, out)
        except BaseException:
            say("failed: taking it down")
            down(cloud)
            raise


def build(cloud: Cloud, listen: str, out: Path) -> None:
    for name, sub in ((cloud.net, cloud.subnet), (cloud.upnet, UPSUB)):
        config = {
            "network": "UPLINK",
            "ipv4.address": f"{sub}.1/24",
            "ipv4.nat": "true",
            "ipv4.dhcp.ranges": f"{sub}.50-{sub}.99",
            "ipv6.address": "none",
        }
        wait(req("POST", "/1.0/networks", json={"name": name, "type": "ovn", "config": config}))
    say("networks", cloud.net, cloud.upnet)
    hosts = [m["server_name"] for m in members()]
    if len(hosts) < max(len(c) for c in cloud.clusters) or len(hosts) < len(cloud.clusters):
        raise SystemExit(f"{len(hosts)} members: too few for one VM on each")  # (review)
    disk = "osd" if cloud.ceph else "local"
    for i, vm in enumerate(cloud.vms):
        check_stop()
        vol = {"name": f"{vm}-{disk}", "content_type": "block", "config": {"size": "20GiB"}}
        wait(req("POST", f"/1.0/storage-pools/remote/volumes/custom?project={PROJECT}", json=vol))
        devices = {
            "root": {"type": "disk", "path": "/", "pool": "remote", "size": "20GiB"},
            "eth0": {"type": "nic", "network": cloud.net, "ipv4.address": cloud.addr(vm)},
            "eth1": {"type": "nic", "network": cloud.upnet},
            disk: {"type": "disk", "pool": "remote", "source": f"{vm}-{disk}"},
        }
        body = {
            "name": vm,
            "type": "virtual-machine",
            "source": IMAGE,
            "config": {"limits.cpu": "2", "limits.memory": "5GiB"},
            "devices": devices,
        }
        target = hosts[i % len(hosts)]  # one per member
        create = req("POST", f"/1.0/instances?project={PROJECT}&target={target}", json=body)
        wait_guarded(create, guard)
        wait(req("PUT", f"/1.0/instances/{vm}/state?project={PROJECT}", json={"action": "start"}))
        say("VM", vm, "on a member, at", cloud.addr(vm))
    for vm in cloud.vms:
        for _ in range(60):
            check_stop()
            try:
                if exec_(vm, "systemctl is-system-running --wait >/dev/null; true")[0] == 0:
                    break
            except SystemExit:
                pass
            time.sleep(5)
        else:
            raise SystemExit(f"{vm}: the agent never answered")
    say("agents up; netplan and snaps")

    def prepare(vm: str) -> None:
        run(vm, NETPLAN, "netplan")
        run(vm, SNAPS, "snap install")

    with ThreadPoolExecutor(len(cloud.vms)) as pool:
        list(pool.map(prepare, cloud.vms))
    check_stop()
    for n, cluster in enumerate(cloud.clusters):
        form(cloud, cluster, n)
    expose(cloud, listen, out)


def form(cloud: Cloud, cluster: tuple[str, ...], n: int) -> None:
    """``microcloud preseed`` on the cluster's VMs at once; its own uplink range."""
    disk = "osd" if cloud.ceph else "local"
    found = {
        vm: run(vm, f"ls /dev/disk/by-id/ | grep -m1 'lxd_{disk}$'", "find the disk").strip()
        for vm in cluster
    }

    def storage(vm: str) -> dict[str, object]:
        path = f"/dev/disk/by-id/{found[vm]}"
        if cloud.ceph:
            return {"ceph": [{"path": path, "wipe": True}]}
        return {"local": {"path": path, "wipe": True}}

    first = 200 + 10 * n  # each cluster's OVN routers get their own addresses
    preseed: dict[str, object] = {
        # a fixed initiator, no multicast: MicroCloud then refuses lookup_subnet (live)
        "initiator_address": cloud.addr(cluster[0]),
        "session_passphrase": secrets.token_hex(12),
        "systems": [
            {
                "name": vm,
                "address": cloud.addr(vm),
                "ovn_uplink_interface": "enp6s0",
                "storage": storage(vm),
            }
            for vm in cluster
        ],
        "ovn": {
            "ipv4_gateway": f"{UPSUB}.1/24",
            "ipv4_range": f"{UPSUB}.{first}-{UPSUB}.{first + 9}",
        },
    }
    if cloud.ceph:
        preseed["ceph"] = {"cephfs": True}
    text = json.dumps(preseed)  # JSON is YAML
    say("microcloud preseed:", ", ".join(cluster))

    def join(vm: str) -> str:
        return run(vm, f"echo '{text}' | microcloud preseed", "microcloud preseed")

    # every member's own answer, not only the first failure: a joiner's error explains the
    # initiator's "hasn't reached out" (live)
    with ThreadPoolExecutor(len(cluster)) as pool:
        futures = {vm: pool.submit(join, vm) for vm in cluster}
    errors = [f"{vm}: {f.exception()}" for vm, f in futures.items() if f.exception()]
    if errors:
        raise SystemExit("microcloud preseed:\n" + "\n".join(errors))
    check_stop()
    listed = run(cluster[0], "lxc cluster list -f csv </dev/null", "lxc cluster list")
    if listed.count("ONLINE") != len(cluster):
        raise SystemExit(f"{cluster[0]}'s cluster isn't all online:\n{listed}")
    if cloud.ceph:
        # Ceph's metrics, as the app's docs have users do (CEPH-METRICS.md): off by default
        for _ in range(12):  # right after the preseed, no manager may have listed its modules
            if exec_(cluster[0], "microceph.ceph mgr module enable prometheus")[0] == 0:
                break
            time.sleep(5)
        else:
            raise SystemExit("couldn't enable Ceph's prometheus module")
    say(f"cluster of {cluster[0]}: {listed.count('ONLINE')} online")


def ports(cloud: Cloud) -> list[dict[str, str]]:
    """Each VM's LXD API (8443, 8444, …) and, with Ceph, its manager (9283, 9284, …)."""
    out = []
    for vm in cloud.vms:
        for base in (8443, 9283) if cloud.ceph else (8443,):
            out.append(
                {
                    "protocol": "tcp",
                    "listen_port": str(cloud.port(vm, base)),
                    "target_address": cloud.addr(vm),
                    "target_port": str(base),
                }
            )
    return out


PORTS = ports(NESTED)


def expose(cloud: Cloud, listen: str, out: Path) -> None:
    """The VMs' APIs (and Ceph metrics) on ``listen``; credentials for an app per cluster."""
    fwd = {"listen_address": listen, "ports": ports(cloud)}
    wait(req("POST", f"/1.0/networks/{cloud.net}/forwards", json=fwd))
    for cluster in cloud.clusters:
        folder = cloud.folder(out, cluster)
        folder.mkdir(mode=0o700, exist_ok=True)
        credentials(cloud, cluster, listen, folder)
        api = f"https://{listen}:{cloud.port(cluster[0])}"
        say(f"{cluster[0]}'s LXD API at {api}; its app's config in {folder}/config.toml")


def credentials(cloud: Cloud, cluster: tuple[str, ...], listen: str, folder: Path) -> None:
    first = cluster[0]
    for name, cn in (("client", "microcloud-ui"), ("metrics", "microcloud-ui-metrics")):
        subprocess.run(  # noqa: S603
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:secp384r1",  # noqa: S607
             "-nodes", "-days", "30", "-subj", f"/CN={cn}", "-keyout", str(folder / f"{name}.key"),
             "-out", str(folder / f"{name}.crt")],
            check=True, capture_output=True,
        )  # fmt: skip
        (folder / f"{name}.key").chmod(0o600)
        crt = (folder / f"{name}.crt").read_text()
        kind = " --type=metrics" if name == "metrics" else ""
        run(
            first,
            f"cat > /root/{name}.crt <<'EOF'\n{crt}EOF\n"
            f"lxc config trust add /root/{name}.crt{kind} </dev/null",
            "trust",
        )
    (folder / "lxd-cluster.crt").write_text(
        run(first, "cat /var/snap/lxd/common/lxd/cluster.crt", "cluster cert")
    )
    overrides = "\n".join(f'"{vm}" = "https://{listen}:{cloud.port(vm)}"' for vm in cluster)
    ceph = ""
    if cloud.ceph:
        mgrs = ", ".join(f'"http://{listen}:{cloud.port(vm, 9283)}"' for vm in cluster)
        ceph = f"\n[ceph]\nmgr_endpoints = [{mgrs}]\n"
    else:
        ceph = "\n[ceph]\nenabled = false\n"
    (folder / "config.toml").write_text(
        f"""# a scratch app against a nested MicroCloud (nested_cloud.py); start it with its own
# data directory: MCUI_SERVER__DATA_DIR=<dir> mcui --config <this> serve --port <port>
[server]
secure_cookies = false

[lxd]
endpoints   = ["https://{listen}:{cloud.port(first)}"]
server_cert = "{folder}/lxd-cluster.crt"
server_name = "{first}"
client_cert = "{folder}/client.crt"
client_key  = "{folder}/client.key"

[metrics]
cert = "{folder}/metrics.crt"
key  = "{folder}/metrics.key"

[metrics.member_overrides]
{overrides}
{ceph}"""
    )


def down(cloud: Cloud) -> None:
    config = project()
    if cloud.state not in config and not any(c.state in config for c in CLOUDS.values()):
        say(f"nothing of {cloud.key} is up; cleaning anything left all the same")
    elif cloud.state not in config:
        up_now = [c.key for c in CLOUDS.values() if c.state in config]
        raise SystemExit(
            f"{cloud.key} isn't up, {', '.join(up_now)} is: `down --cloud {up_now[0]}`"
        )
    state = json.loads(config.get(cloud.state, "{}"))
    with contextlib.suppress(SystemExit):
        for f in req("GET", f"/1.0/networks/{cloud.net}/forwards")["metadata"]:
            wait(req("DELETE", f"{f.split('?')[0]}"))
    disk = "osd" if cloud.ceph else "local"
    for vm in cloud.vms:
        delete_instance(vm)
        vols = req("GET", f"/1.0/storage-pools/remote/volumes/custom?project={PROJECT}")
        names = {u.split("?")[0].rsplit("/", 1)[1] for u in vols["metadata"]}
        if f"{vm}-{disk}" in names:
            path = f"/1.0/storage-pools/remote/volumes/custom/{vm}-{disk}?project={PROJECT}"
            wait(req("DELETE", path))
    nets = {u.split("?")[0] for u in req("GET", "/1.0/networks")["metadata"]}
    for name in (cloud.net, cloud.upnet):
        if f"/1.0/networks/{name}" in nets:
            wait(req("DELETE", f"/1.0/networks/{name}"))
    delete_images(set(state.get("images", [])) if state else images())
    if state:  # the limits as they were, the state key gone
        back = {k: v for k, v in config.items() if k != cloud.state and k not in cloud.limits}
        back |= {k: v for k, v in state.items() if k in cloud.limits and v is not None}
        set_project(back)
        say("limits put back")
    say("down: forward, VMs, volumes, networks and pulled images removed")


def status(cloud: Cloud) -> None:
    config = project()
    print("up" if cloud.state in config else "down", {k: config.get(k) for k in cloud.limits})
    got = req("GET", f"/1.0/instances?project={PROJECT}&recursion=1")["metadata"]
    for vm in cloud.vms:
        st = next((i for i in got if i["name"] == vm), None)
        print(vm, st["status"] if st else "absent", st.get("location") if st else "")


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("up")
    u.add_argument("--listen", required=True, help="an uplink address agreed for tests")
    u.add_argument("--out", required=True, type=Path, help="a private folder, outside the repo")
    for p in (u, sub.add_parser("down"), sub.add_parser("status")):
        p.add_argument("--cloud", choices=sorted(CLOUDS), default="nested")
    a = ap.parse_args()
    cloud = CLOUDS[a.cloud]
    if a.cmd == "up":
        up(cloud, a.listen, a.out)
    elif a.cmd == "down":
        down(cloud)
    else:
        status(cloud)
    return 0


if __name__ == "__main__":
    sys.exit(main())
