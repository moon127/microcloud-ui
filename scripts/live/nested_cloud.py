"""A MicroCloud of three VMs inside the test project, for the tests that change a whole
cluster (owner, 2026-12-13: "yes to all 3", D113): evacuate and restore, members going
offline, Ceph manager failover, projects, warnings, upgrades. Nested KVM works on the
members (``nested_kvm_probe.py``), so it can run VMs too.

    .venv/bin/python scripts/live/nested_cloud.py up --listen <an agreed uplink address> \
        --out <a private folder for the app's credentials>
    .venv/bin/python scripts/live/nested_cloud.py status
    .venv/bin/python scripts/live/nested_cloud.py down

``up`` makes, as MicroCloud 3.4.1's docs do it (install.md, initialize.md):

- two OVN networks, NATed, never routed, with documentation addresses:
  ``mcui-test-nested`` (198.51.100.0/24) for the members' traffic, and
  ``mcui-test-nested-up`` (203.0.113.0/24) on a second NIC, their OVN uplink;
- three VMs ``mcui-test-nested-1..3``, one on each member, 2 vCPU, 5 GiB, a 20 GiB root,
  and a 20 GiB block volume each for MicroCeph;
- the snaps (LXD 6/stable, MicroCeph tentacle, MicroOVN 26.03, MicroCloud 3/stable), then
  ``microcloud preseed`` on all three at once, with a fixed initiator address (no
  multicast);
- a network forward from ``--listen`` (an address of the uplink's agreed for tests, never
  in the repo) to each member's LXD API (8443, 8444, 8445) and Ceph manager metrics (9283,
  9284, 9285), and Ceph's ``prometheus`` module enabled;
- a client and a metrics certificate made on the Mac in ``--out`` and trusted by the nested
  LXD, with its cluster certificate and a config fragment for a scratch app.

The test project's limits are raised for as long as it's up, and the old ones kept on the
project (``user.mcui-nested``) for ``down`` to put back. Ceph's fullness is checked before
and watched during ``up``; over 87.5%, it stops and takes everything down. ``down``
removes the forward, the VMs, their volumes, the network and the images pulled, then puts
the limits back. Nested instances get no internet through the uplink (the outer OVN port
only passes the VM's own addresses); the members themselves do, for snaps and images.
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

# in the default project (mcui-test has no networks of its own): the members' network, and
# a second for their OVN uplink (two NICs on one OVN network clash on DNS names: live)
NET = "mcui-test-nested"
UPNET = "mcui-test-nested-up"
UPSUB = "203.0.113"  # documentation range too
VMS = [f"mcui-test-nested-{i}" for i in (1, 2, 3)]
SUBNET = "198.51.100"  # documentation range, NATed behind the network's own router
ADDR = {vm: f"{SUBNET}.{11 + i}" for i, vm in enumerate(VMS)}
STATE = "user.mcui-nested"  # on the project: the limits to put back
LIMITS = {
    "limits.virtual-machines": "3",
    "limits.instances": "3",
    "limits.cpu": "6",
    "limits.memory": "16GiB",
    "limits.disk": "130GiB",
}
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
    req(
        "PUT",
        f"/1.0/projects/{PROJECT}",
        json={"config": config, "description": p.get("description", "")},
    )


def up(listen: str, out: Path) -> None:
    if out.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        raise SystemExit("--out must be outside the repository: it holds keys and a config")
    if STATE in project():
        raise SystemExit("it's up already (or a run stopped halfway): `nested_cloud.py down` first")
    out.mkdir(parents=True, exist_ok=True)
    out.chmod(0o700)
    keep = images()
    global guard
    with ceph_guard() as guard:
        before = project()
        set_project(
            before
            | LIMITS
            | {STATE: json.dumps({k: before.get(k) for k in LIMITS} | {"images": sorted(keep)})}
        )
        say("limits raised:", ", ".join(f"{k}={v}" for k, v in LIMITS.items()))
        try:
            build(listen, out)
        except BaseException:
            say("failed: taking it down")
            down()
            raise


def build(listen: str, out: Path) -> None:
    for name, sub in ((NET, SUBNET), (UPNET, UPSUB)):
        config = {
            "network": "UPLINK",
            "ipv4.address": f"{sub}.1/24",
            "ipv4.nat": "true",
            "ipv4.dhcp.ranges": f"{sub}.50-{sub}.99",
            "ipv6.address": "none",
        }
        wait(req("POST", "/1.0/networks", json={"name": name, "type": "ovn", "config": config}))
    say("networks", NET, UPNET)
    hosts = [m["server_name"] for m in members()][:3]
    for vm, host in zip(VMS, hosts, strict=True):
        check_stop()
        osd = {"name": f"{vm}-osd", "content_type": "block", "config": {"size": "20GiB"}}
        wait(req("POST", f"/1.0/storage-pools/remote/volumes/custom?project={PROJECT}", json=osd))
        wait_guarded(
            req(
                "POST",
                f"/1.0/instances?project={PROJECT}&target={host}",
                json={
                    "name": vm,
                    "type": "virtual-machine",
                    "source": IMAGE,
                    "config": {"limits.cpu": "2", "limits.memory": "5GiB"},
                    "devices": {
                        "root": {"type": "disk", "path": "/", "pool": "remote", "size": "20GiB"},
                        "eth0": {"type": "nic", "network": NET, "ipv4.address": ADDR[vm]},
                        "eth1": {"type": "nic", "network": UPNET},
                        "osd": {"type": "disk", "pool": "remote", "source": f"{vm}-osd"},
                    },
                },
            ),
            guard,
        )
        wait(req("PUT", f"/1.0/instances/{vm}/state?project={PROJECT}", json={"action": "start"}))
        say("VM", vm, "on a member, at", ADDR[vm])
    for vm in VMS:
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
    say("agents up; netplan and snaps on all three")

    def prepare(vm: str) -> None:
        run(vm, NETPLAN, "netplan")
        run(vm, SNAPS, "snap install")

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(prepare, VMS))
    check_stop()
    osd = {
        vm: run(vm, "ls /dev/disk/by-id/ | grep -m1 'lxd_osd$'", "find the OSD disk").strip()
        for vm in VMS
    }
    preseed = {
        # a fixed initiator, no multicast: MicroCloud then refuses lookup_subnet (live)
        "initiator_address": ADDR[VMS[0]],
        "session_passphrase": secrets.token_hex(12),
        "systems": [
            {
                "name": vm,
                "address": ADDR[vm],
                "ovn_uplink_interface": "enp6s0",
                "storage": {"ceph": [{"path": f"/dev/disk/by-id/{osd[vm]}", "wipe": True}]},
            }
            for vm in VMS
        ],
        "ceph": {"cephfs": True},
        "ovn": {"ipv4_gateway": f"{UPSUB}.1/24", "ipv4_range": f"{UPSUB}.200-{UPSUB}.220"},
    }
    text = json.dumps(preseed)  # JSON is YAML
    say("microcloud preseed on all three")

    def join(vm: str) -> str:
        return run(vm, f"echo '{text}' | microcloud preseed", "microcloud preseed")

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(join, VMS))
    check_stop()
    cluster = run(VMS[0], "lxc cluster list -f csv </dev/null", "lxc cluster list")
    if cluster.count("ONLINE") != 3:
        raise SystemExit(f"the nested cluster isn't three members online:\n{cluster}")
    # Ceph's metrics, as the app's docs have users do (CEPH-METRICS.md): off by default
    for _ in range(12):  # right after the preseed, no manager may have listed its modules
        if exec_(VMS[0], "microceph.ceph mgr module enable prometheus")[0] == 0:
            break
        time.sleep(5)
    else:
        raise SystemExit("couldn't enable Ceph's prometheus module")
    say("nested cluster:", cluster.count("ONLINE"), "members online;",
        run(VMS[0], "microceph status | head -3 | tr '\\n' ' '", "microceph status"))  # fmt: skip
    expose(listen, out)


# the first member's LXD API and Ceph metrics; each member's API on a port of its own, for
# the per-member metrics scrape (the app's [metrics] member_overrides)
PORTS = [
    {"protocol": "tcp", "listen_port": "8443", "target_address": ADDR[VMS[0]]},
    {"protocol": "tcp", "listen_port": "9283", "target_address": ADDR[VMS[0]]},
] + [
    # the other members' LXD APIs (the per-member metrics scrape) and Ceph managers (the
    # app follows a failover: the active one moves)
    {
        "protocol": "tcp",
        "listen_port": str(port + n),
        "target_address": ADDR[vm],
        "target_port": str(port),
    }
    for n, vm in ((1, VMS[1]), (2, VMS[2]))
    for port in (8443, 9283)
]


def expose(listen: str, out: Path) -> None:
    """The nested LXD API and Ceph metrics on ``listen``; credentials for an app in ``out``."""
    wait(
        req(
            "POST",
            f"/1.0/networks/{NET}/forwards",
            json={
                "listen_address": listen,
                "ports": PORTS,
            },
        )
    )
    for name, cn in (("client", "microcloud-ui"), ("metrics", "microcloud-ui-metrics")):
        subprocess.run(  # noqa: S603
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:secp384r1",  # noqa: S607
             "-nodes", "-days", "30", "-subj", f"/CN={cn}", "-keyout", str(out / f"{name}.key"),
             "-out", str(out / f"{name}.crt")],
            check=True, capture_output=True,
        )  # fmt: skip
        (out / f"{name}.key").chmod(0o600)
        crt = (out / f"{name}.crt").read_text()
        kind = " --type=metrics" if name == "metrics" else ""
        run(
            VMS[0],
            f"cat > /root/{name}.crt <<'EOF'\n{crt}EOF\n"
            f"lxc config trust add /root/{name}.crt{kind} </dev/null",
            "trust",
        )
    (out / "lxd-cluster.crt").write_text(
        run(VMS[0], "cat /var/snap/lxd/common/lxd/cluster.crt", "cluster cert")
    )
    (out / "config.toml").write_text(
        f"""# a scratch app against the nested MicroCloud (nested_cloud.py); start it with its own
# data directory: MCUI_SERVER__DATA_DIR=<dir> mcui --config <this> serve --port 8014
[server]
secure_cookies = false

[lxd]
endpoints   = ["https://{listen}:8443"]
server_cert = "{out}/lxd-cluster.crt"
server_name = "{VMS[0]}"
client_cert = "{out}/client.crt"
client_key  = "{out}/client.key"

[metrics]
cert = "{out}/metrics.crt"
key  = "{out}/metrics.key"

[metrics.member_overrides]
"{VMS[0]}" = "https://{listen}:8443"
"{VMS[1]}" = "https://{listen}:8444"
"{VMS[2]}" = "https://{listen}:8445"

[ceph]
mgr_endpoints = ["http://{listen}:9283", "http://{listen}:9284", "http://{listen}:9285"]
"""
    )
    say(f"up: the nested LXD API at https://{listen}:8443; an app's config in {out}/config.toml")


def down() -> None:
    config = project()
    state = json.loads(config.get(STATE, "{}"))
    with contextlib.suppress(SystemExit):
        for f in req("GET", f"/1.0/networks/{NET}/forwards")["metadata"]:
            wait(req("DELETE", f"{f.split('?')[0]}"))
    for vm in VMS:
        delete_instance(vm)
        vols = {
            u.split("?")[0].rsplit("/", 1)[1]
            for u in req("GET", f"/1.0/storage-pools/remote/volumes/custom?project={PROJECT}")[
                "metadata"
            ]
        }
        if f"{vm}-osd" in vols:
            wait(
                req(
                    "DELETE", f"/1.0/storage-pools/remote/volumes/custom/{vm}-osd?project={PROJECT}"
                )
            )
    nets = {u.split("?")[0] for u in req("GET", "/1.0/networks")["metadata"]}
    for name in (NET, UPNET):
        if f"/1.0/networks/{name}" in nets:
            wait(req("DELETE", f"/1.0/networks/{name}"))
    delete_images(set(state.get("images", [])) if state else images())
    if state:  # the limits as they were, the state key gone
        back = {k: v for k, v in config.items() if k != STATE and k not in LIMITS}
        back |= {k: v for k, v in state.items() if k in LIMITS and v is not None}
        set_project(back)
        say("limits put back")
    say("down: forward, VMs, volumes, network and pulled images removed")


def status() -> None:
    config = project()
    print("up" if STATE in config else "down", {k: config.get(k) for k in LIMITS})
    for vm in VMS:
        got = req("GET", f"/1.0/instances?project={PROJECT}&recursion=1")["metadata"]
        st = next((i for i in got if i["name"] == vm), None)
        print(vm, st["status"] if st else "absent", st.get("location") if st else "")


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("up")
    u.add_argument("--listen", required=True, help="an uplink address agreed for tests")
    u.add_argument(
        "--out", required=True, type=Path, help="a private folder for the app's credentials"
    )
    sub.add_parser("down")
    sub.add_parser("status")
    a = ap.parse_args()
    if a.cmd == "up":
        up(a.listen, a.out)
    elif a.cmd == "down":
        down()
    else:
        status()
    return 0


if __name__ == "__main__":
    sys.exit(main())
