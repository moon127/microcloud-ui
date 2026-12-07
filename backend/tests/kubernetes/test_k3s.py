"""k3s clusters (D102): what a node is made of, the create and delete jobs (against a fake
LXD), and the routes."""

import asyncio
import json
from ipaddress import ip_network

import httpx
import pytest
import respx

from mcui.api.deps import CSRF_HEADER
from mcui.config import Settings
from mcui.kubernetes import nodes
from mcui.kubernetes.service import K3s, Problem, Spec
from mcui.lxd.client import LXDError
from mcui.main import create_app
from mcui.services import build_services
from tests.conftest import fast_store
from tests.test_api import client, login, lxd_pair

SIZE = nodes.Size(2, 4, 20)


def nodes_json(versions):
    """``kubectl get nodes -o json`` for nodes on these versions."""
    return json.dumps(
        {
            "items": [
                {
                    "metadata": {
                        "name": n,
                        "labels": {"node-role.kubernetes.io/control-plane": "true"},
                    },
                    "status": {
                        "conditions": [{"type": "Ready", "status": "True"}],
                        "nodeInfo": {"kubeletVersion": v},
                    },
                }
                for n, v in versions.items()
            ]
        }
    )


NODES_JSON = nodes_json({n: "v1.37.2+k3s1" for n in ("dev-1", "dev-2", "dev-3")})


class FakeOps:
    """Stands in for ``Ops``: records what's done, answers like LXD and k3s would."""

    def __init__(self, members=("m1", "m2", "m3"), restricted=False, csi_runs=True):
        self.calls: list[tuple] = []
        self.config = {"features.storage.volumes": "true"}
        self.missing: list[str] = []  # LXD 6.6's extensions all there
        if restricted:
            self.config["restricted"] = "true"
        self.members_ = list(members)
        self.vms: dict[str, dict] = {}
        self.files: dict[tuple[str, str], tuple[str, str]] = {}
        self.scripts: list[str] = []
        self.fail_install = False
        self.csi_runs = csi_runs
        self.lbs: list[tuple] = []
        # two of the cluster's own, and one kept from an earlier cluster
        self.volumes = [("remote", "csi-abc"), ("remote-fs", "csi-def"), ("remote", "csi-old")]
        self.volumes.append(("local", "csi-loc"))  # a local pool's (K5a)
        self.pvs = ["pvc-a-bc", "pvc-d-ef", "pvc-l-oc"]
        self.identity = False
        self.uplink_config = {
            "ipv4.gateway": "198.51.100.1/24",
            "ipv4.ovn.ranges": "198.51.100.50-198.51.100.254",
            "ipv4.routes": "198.51.100.0/24,203.0.113.0/24",
            "bgp.peers.gw.address": "198.51.100.1",
        }
        # a forward, a router, a NIC's external route
        self.used = [ip_network("198.51.100.11/32"), ip_network("198.51.100.50/32")]
        self.used.append(ip_network("203.0.113.0/30"))
        self.lb_taken: set[str] = set()  # taken by someone else after the pick
        self.versions = {n: "v1.37.2+k3s1" for n in ("dev-1", "dev-2", "dev-3")}
        self.fail_drain: set[str] = set()
        self.fail_upgrade: set[str] = set()
        self.fail_snapshot = False
        self.pulling = False
        self.lb_history: list[list[str]] = []
        self.fail_lb_update = False
        self.cordoned: set[str] = set()
        self.ran: list[tuple[str, str]] = []  # (node, script)
        self.svc_lbs: dict[str, dict] = {}  # Services' load balancers (K4a), by address
        # OVN networks (K4c): (project, name, config); ovn1 is the clusters' (NAT'd)
        self.ovn = [
            (
                "default",
                "ovn1",
                {"ipv4.address": "10.1.0.1/24", "ipv4.nat": "true", "network": "UP"},
            )
        ]
        self.net_used: list = []
        self.features_networks = "false"
        self.fail_lbs_list = False
        self.fail_vm: set[str] = set()  # LXD refuses these VMs (a quota, say; K5g)
        # etcd snapshots on each node's disk (K5l): name, bytes, unix time
        self.snapshot_files: dict[str, list[tuple[str, int, int]]] = {}
        self.fail_reset = False
        self.stopped: set[str] = set()
        self.never_up: set[str] = set()  # k3s never comes back on these (K5l)
        self.no_kube: set[str] = set()  # workers: no kubeconfig, kubectl refused (K5g)

    async def uplink_of(self, project, network):
        return "UP"

    async def uplinks(self):
        return [("UP", dict(self.uplink_config))]

    async def used_addresses(self, uplink):
        taken = [lb[1] for lb in self.lbs] + list(self.svc_lbs)
        return self.used + [ip_network(a) for a in taken]

    async def project_config(self, project):
        return dict(self.config)

    async def missing_extensions(self):
        return list(self.missing)

    async def set_project_key(self, project, key, value):
        self.calls.append(("key", key, value))
        if value is None:
            self.config.pop(key, None)
        else:
            self.config[key] = value

    async def members(self):
        return self.members_

    async def pools(self):
        return [("remote", "ceph"), ("remote-fs", "cephfs"), ("local", "zfs")]

    async def networks(self, project):
        return [("ovn1", "ovn"), ("lxdbr0", "bridge")]

    async def nodes(self, project, cluster):
        # a VM someone tagged as the cluster's, which it didn't make
        spoof = [{"name": "evil", "status": "Running", "location": "m1", "state": {}}]
        return spoof + [
            {
                "name": n,
                "status": "Running",
                "location": v["target"],
                "state": {
                    "network": {
                        "eth0": {
                            "addresses": [{"family": "inet", "scope": "global", "address": v["ip"]}]
                        }
                    }
                },
            }
            for n, v in self.vms.items()
        ]

    async def create_vm(self, project, body, target):
        # LXD fails a second create while the first still pulls the image (live)
        if not self.vms and self.pulling:
            raise LXDError("Failed creating image record: UNIQUE constraint failed", 500)
        self.pulling = not self.vms
        await asyncio.sleep(0)
        self.pulling = False
        n = body["name"]
        if n in self.fail_vm:
            raise LXDError("Project limits.virtual-machines exceeded", 403)
        self.vms[n] = {"body": body, "target": target, "ip": f"192.0.2.{10 + len(self.vms)}"}
        self.calls.append(("vm", n, target))

    async def delete_vm(self, project, name):
        self.vms.pop(name)
        self.calls.append(("delete-vm", name))

    async def address(self, project, name):
        return self.vms[name]["ip"]

    async def wait_agent(self, project, name, timeout=600):
        self.calls.append(("boot", name))

    async def exec(self, project, name, script, timeout=900):
        self.scripts.append(script)
        self.ran.append((name, script))
        if name in self.no_kube and "k3s kubectl" in script:
            return 1, "", "The connection to the server localhost:8080 was refused"
        if "get nodes -o json" in script:
            return 0, nodes_json(self.versions), ""
        if "-printf" in script and "snapshots" in script:
            rows = self.snapshot_files.get(name, [])
            return 0, "".join(f"{n}\t{s}\t{t}.25\n" for n, s, t in rows), ""
        if "--cluster-reset" in script:
            if self.fail_reset:
                return 1, "", "etcd: snapshot file is corrupt"
            self.stopped.discard(name)
            return 0, "", ""
        if script == "systemctl is-active k3s":
            if name in self.stopped or name in self.never_up:
                return 3, "inactive\n", ""
            return 0, "active\n", ""
        if script == "systemctl stop k3s":
            self.stopped.add(name)
            return 0, "", ""
        if "etcd-before-restore" in script:
            self.stopped.discard(name)
            return 0, "", ""
        if "etcd-snapshot save" in script:
            if self.fail_snapshot:
                return 1, "", "etcd: no leader"
            return 0, script.split("--name ")[1].split()[0] + f"-{name}-1795934298\n", ""
        if "kubectl drain" in script:
            self.cordoned.add(name)
            if name in self.fail_drain:
                return 1, "", "cannot evict pod as it would violate the pod's disruption budget"
        if "kubectl uncordon" in script:
            self.cordoned.discard(name)
        if "systemctl restart k3s" in script and "releases/download" in script:  # an upgrade
            if name in self.fail_upgrade:
                return 1, "", "sha256sum: WARNING: 1 computed checksum did NOT match"
            tag = script.split("releases/download/", 1)[1].split("/", 1)[0]
            self.versions[name] = tag.replace("%2B", "+")
        if "get pv -o json" in script:
            items = [
                {"metadata": {"name": n}, "spec": {"csi": {"driver": "lxd.csi.canonical.com"}}}
                for n in self.pvs
            ]
            return 0, json.dumps({"items": items}), ""
        if "lxd-csi get pods" in script:
            phase = "Running" if self.csi_runs else "Pending"
            return 0, json.dumps({"items": [{"status": {"phase": phase}}]}), ""
        if "k3s.service" in script and self.fail_install:
            return 1, "", "curl: (6) Could not resolve host: github.com"
        return 0, "", ""

    async def push(self, project, name, path, content, mode):
        self.files[(name, path)] = (content, mode)

    async def pull(self, project, name, path):
        return "apiVersion: v1\nclusters:\n- cluster:\n    server: https://127.0.0.1:6443\n"

    async def csi_token(self, project):
        self.identity = True
        return "SECRET-CSI-TOKEN"

    async def delete_csi_identity(self, project):
        self.identity = False
        self.calls.append(("delete-identity",))

    async def csi_volumes(self, project):
        return [(p, n, "m1" if p == "local" else "") for p, n in self.volumes]

    async def delete_volume(self, project, pool, name, member=""):
        assert member == ("m1" if pool == "local" else "")  # a local pool's, on its member
        self.volumes.remove((pool, name))

    async def create_lb(self, project, network, listen, backends, port):
        await asyncio.sleep(0)  # another job may run meanwhile
        if listen in self.lb_taken or any(lb[1] == listen for lb in self.lbs):
            raise LXDError(f'Listen address "{listen}" overlaps with another network or NIC', 400)
        self.lbs.append((network, listen, dict(backends), port))

    async def lb_add_backends(self, project, network, listen, port, backends):
        self.calls.append(("lb-backends", sorted(backends)))
        for i, lb in enumerate(self.lbs):
            if lb[1] == listen:
                self.lbs[i] = (lb[0], lb[1], {**lb[2], **backends}, lb[3])

    async def lb_targets(self, project, network, listen, port, names):
        # as LXD's: only backends the load balancer has (review)
        known = next((set(lb[2]) for lb in self.lbs if lb[1] == listen), None)
        if known is not None:
            names = [n for n in names if n in known]
        self.lb_history.append(sorted(names))
        if self.fail_lb_update:
            raise LXDError("load balancer busy", 500)

    async def delete_lb(self, project, network, listen):
        self.lbs = [lb for lb in self.lbs if lb[1] != listen]
        self.svc_lbs.pop(listen, None)

    async def ovn_networks(self):
        return list(self.ovn)

    async def network_home(self, project):
        return project if self.features_networks == "true" else "default"

    async def network_used(self, network):
        return list(self.net_used) + [
            ip_network(a) for a in self.svc_lbs if ip_network(a).subnet_of(ip_network("10.0.0.0/8"))
        ]

    async def load_balancers(self, project, network):
        if self.fail_lbs_list:
            raise LXDError("LXD is busy", 503)
        return [{"listen_address": a, **b} for a, b in self.svc_lbs.items()]

    async def make_load_balancer(self, project, network, body):
        listen = body["listen_address"]
        taken = listen in self.lb_taken or any(lb[1] == listen for lb in self.lbs)
        if taken or listen in self.svc_lbs:
            raise LXDError(f'Listen address "{listen}" overlaps with another network or NIC', 400)
        self.svc_lbs[listen] = {k: v for k, v in body.items() if k != "listen_address"}

    async def put_load_balancer(self, project, network, listen, body):
        self.calls.append(("put-lb", listen))
        self.svc_lbs[listen] = dict(body)


def k3s_with(ops, **kw):
    store = fast_store()
    return K3s(store, lambda: ops, poll=0, **kw), store


def spec(n=1, **kw):
    kw = {"network": "ovn1", **kw}
    return Spec(name="dev", nodes=n, size=SIZE, pool="remote", version=nodes.DEFAULT_VERSION, **kw)


async def finish(k, project="web"):
    await k.tasks[project]


# --- what a node is made of -------------------------------------------------------------


def test_node_parts():
    body = nodes.vm("dev", 2, SIZE, "remote", "ovn1")
    assert body["name"] == "dev-2" and body["type"] == "virtual-machine"
    assert body["config"]["migration.stateful"] == "false"  # else no CSI disks (spike)
    assert body["config"]["security.devlxd.management.volumes"] == "true"
    assert body["devices"]["root"]["size"] == "20GiB"
    first = json.loads(nodes.server_config("dev-1", "tok", ["192.0.2.5"]))
    assert first["cluster-init"] is True and "server" not in first
    assert first["disable"] == ["servicelb"] and first["tls-san"] == ["192.0.2.5"]
    join = json.loads(nodes.server_config("dev-2", "tok", [], join="192.0.2.10"))
    assert join["server"] == "https://192.0.2.10:6443" and "cluster-init" not in join
    script = nodes.install_script("v1.37.2+k3s1")
    assert "download/v1.37.2%2Bk3s1/$bin" in script and "sha256sum -c" in script
    for bad in ("v1.30.1+k3s1", "1.37.2", "v1.37.2+k3s1; rm -rf /"):
        with pytest.raises(ValueError):
            nodes.check_version(bad)
    assert "DNS=%s\\nDomains=~.\\n' '192.0.2.53 1.1.1.1'" in nodes.dns_script(
        ["192.0.2.53", " 1.1.1.1"]
    )
    with pytest.raises(ValueError):
        nodes.dns_script(["1.1.1.1; reboot"])
    with pytest.raises(ValueError):
        nodes.check_dns(["1.1.1.1"] * 4)
    m = json.loads(nodes.csi_manifests([("remote", "ceph"), ("fs", "cephfs"), ("x", "zfs")]))
    kinds = [(d["kind"], d["metadata"]["name"]) for d in m["items"]]
    assert kinds == [
        ("HelmChart", "lxd-csi-driver"),
        ("StorageClass", "ceph"),
        ("StorageClass", "cephfs"),
    ]
    assert m["items"][0]["spec"]["version"] == nodes.CSI_VERSION
    assert m["items"][1]["parameters"] == {"storagePool": "remote"}
    assert "is-default-class" in json.dumps(m["items"][1]) and "is-default" not in json.dumps(
        m["items"][2]
    )
    k = nodes.kubeconfig("    server: https://127.0.0.1:6443\n", "192.0.2.9")
    assert k == "    server: https://192.0.2.9:6443\n"
    seen = nodes.ready_nodes(NODES_JSON)
    assert seen["dev-1"] == {"ready": "yes", "version": "v1.37.2+k3s1", "roles": "control-plane"}


# --- making and removing one ------------------------------------------------------------


async def test_making_and_removing_a_cluster():
    ops = FakeOps()
    k, store = k3s_with(ops)
    row = await k.create("web", spec(3, dns=["192.0.2.53"], api_address="192.0.2.200"), "admin")
    assert row["state"] == "creating" and "token" not in row and row["token_set"]
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready", row["error"]
    assert row["note"] == ""
    # three VMs on three members, the project's low-level key set (and noted)
    assert [c[2] for c in ops.calls if c[0] == "vm"] == ["m1", "m2", "m3"]
    assert ("key", "restricted.virtual-machines.lowlevel", "allow") in ops.calls and row[
        "lowlevel_set"
    ]
    # the API's load balancer to all three
    assert ops.lbs == [
        (
            "ovn1",
            "192.0.2.200",
            {"dev-1": "192.0.2.10", "dev-2": "192.0.2.11", "dev-3": "192.0.2.12"},
            6443,
        )
    ]
    # secrets only in pushed files (0600), never in a command
    token = k.row("web", with_secrets=True)["token"]
    cfg2, mode = ops.files[("dev-2", nodes.CONFIG_FILE)]
    assert mode == "0600" and token in cfg2 and "https://192.0.2.10:6443" in cfg2
    assert ops.files[("dev-1", nodes.CSI_TOKEN_FILE)] == ("SECRET-CSI-TOKEN", "0600")
    assert not any(token in s or "SECRET-CSI-TOKEN" in s for s in ops.scripts)
    assert sum("nameserver 192.0.2.53" in s for s in ops.scripts) == 3
    # the kubeconfig points at the API's address
    assert "server: https://192.0.2.200:6443" in k.kubeconfig("web")
    st = await k.status("web")
    assert [n["ready"] for n in st["nodes_live"]] == ["yes", "yes", "yes"]
    assert st["nodes_live"][0]["location"] == "m1" and "kubeconfig" not in st

    await k.delete("web", keep_volumes=True, user="admin")
    await finish(k)
    assert k.row("web") is None and ops.vms == {} and ops.lbs == [] and not ops.identity
    assert ("delete-vm", "evil") not in ops.calls  # tagged, but not one it made
    assert ops.volumes  # kept
    assert ("key", "restricted.virtual-machines.lowlevel", None) in ops.calls
    actions = [r["action"] for r in store.audit_entries()]
    assert "k3s.create" in actions and "k3s.delete" in actions


async def test_one_node_and_its_volumes_go():
    ops = FakeOps(members=())  # a standalone LXD
    ops.config["restricted.virtual-machines.lowlevel"] = "allow"  # already: left alone
    k, _ = k3s_with(ops)
    await k.create("web", spec(1), "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and not row["lowlevel_set"]
    assert ops.calls[0] == ("vm", "dev-1", None)
    assert "server: https://192.0.2.10:6443" in k.kubeconfig("web")  # the node, no LB
    await k.delete("web", keep_volumes=False, user="admin")
    await finish(k)
    # its own volumes only: the one kept from before stays (D102 review)
    assert ops.volumes == [("remote", "csi-old")]
    assert ops.config.get("restricted.virtual-machines.lowlevel") == "allow"


def old_lxd() -> "FakeOps":
    """LXD 5.21 (MicroCloud 2.x): no volumes through /dev/lxd (D108)."""
    ops = FakeOps()
    ops.missing = ["devlxd_volume_management", "auth_bearer_devlxd"]
    return ops


@pytest.mark.parametrize(
    ("ops", "kw", "says"),
    [
        (FakeOps(restricted=True), {}, "is restricted"),
        (old_lxd(), {}, "need LXD 6.6 or newer"),
        (FakeOps(members=("m1", "m2")), {"n": 3}, "three cluster members"),
        (FakeOps(), {"pool": "nope"}, "no storage pool"),
        (FakeOps(), {"network": "nope"}, "no network"),
        (FakeOps(), {"network": "lxdbr0", "api_address": "192.0.2.1"}, "needs an OVN network"),
        (FakeOps(), {"api_address": "not-an-ip"}, "isn't an address"),
        (FakeOps(), {"version": "v1.30.0+k3s1"}, "1.31 or newer"),
        (FakeOps(), {"name": "Bad_Name"}, "lower-case"),
        (FakeOps(), {"dns": ["8.8.8.8; reboot"]}, "does not appear"),
        # an IPv6 scope ID carries any text past ipaddress (D102 review)
        (FakeOps(), {"dns": ["fe80::1%';reboot;'"]}, "no scope IDs"),
        (FakeOps(), {"api_address": "fe80::1%$(id)"}, "isn't an address"),
    ],
)
async def test_refused_before_anything_is_made(ops, kw, says):
    k, _ = k3s_with(ops)
    n = kw.pop("n", 1)
    s = spec(n)
    for key, value in kw.items():
        setattr(s, key, value)
    with pytest.raises(Problem, match=says):
        await k.create("web", s, "admin")
    assert ops.vms == {} and k.row("web") is None


async def test_one_per_project_and_failures_say_why():
    ops = FakeOps()
    ops.fail_install = True
    k, _ = k3s_with(ops)
    await k.create("web", spec(1), "admin")
    with pytest.raises(Problem, match="has a cluster already"):
        await k.create("web", spec(1), "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "failed" and "Could not resolve host" in row["error"]
    with pytest.raises(Problem, match="isn't ready"):
        k.kubeconfig("web")
    # deleting a failed one cleans up what was made
    await k.delete("web", keep_volumes=False, user="admin")
    await finish(k)
    assert k.row("web") is None and ops.vms == {}
    with pytest.raises(Problem, match="no cluster"):
        await k.delete("web", keep_volumes=False, user="admin")


async def test_slow_csi_and_nodes():
    ops = FakeOps(csi_runs=False)
    clock = iter(range(0, 100000, 1000))
    k, _ = k3s_with(ops, deadlines={"csi": 1500})
    k.clock = lambda: next(clock)
    await k.create("web", spec(1), "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and "isn't running yet" in row["note"]
    # a node that never gets Ready
    ops2 = FakeOps()

    async def never(project, name, script, timeout=900):
        return 0, json.dumps({"items": []}), "" if "get nodes" in script else (0, "", "")

    ops2.exec = never
    clock2 = iter(range(0, 100000, 1000))
    k2, _ = k3s_with(ops2, deadlines={"ready": 1500})
    k2.clock = lambda: next(clock2)
    await k2.create("lab", spec(1), "admin")
    await finish(k2, "lab")
    assert "not Ready in time: dev-1" in k2.row("lab")["error"]


async def test_a_restart_stops_jobs_in_flight():
    ops = FakeOps()
    k, store = k3s_with(ops)
    gate = asyncio.Event()
    real = ops.wait_agent

    async def slow(project, name, timeout=600):
        await gate.wait()
        await real(project, name, timeout)

    ops.wait_agent = slow
    await k.create("web", spec(1), "admin")
    await asyncio.sleep(0)
    with pytest.raises(Problem, match="wait for it"):
        await k.delete("web", keep_volumes=False, user="admin")
    k.tasks["web"].cancel()
    again = K3s(store, lambda: ops)  # the app starting again
    assert "interrupted by a restart" in again.row("web")["error"]
    assert again.row("web")["state"] == "failed"
    assert again.ops() is ops and (await again.status("nope")) is None


# --- the routes -------------------------------------------------------------------------


@pytest.fixture
def svc(tmp_path):
    settings = Settings(
        server={"data_dir": str(tmp_path), "secure_cookies": False},
        experimental={"features": ["k3s"]},
    )
    s = build_services(settings, store=fast_store(), clients=lxd_pair())
    s.store.add_user("admin", "adminpw", "admin")
    s.store.add_user("viewer", "viewerpw", "viewer")
    return s


@respx.mock
async def test_routes(svc):
    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()
    k = svc.kubernetes
    k.ops = lambda: ops
    k.poll = 0
    respx.get("https://update.k3s.io/v1-release/channels").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"name": "stable", "latest": "v1.37.2+k3s1"},
                    {"name": "v1.30", "latest": "v1.30.9+k3s1"},  # too old for the CSI driver
                    {"name": "bad", "latest": "nope"},
                ]
            },
        )
    )
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        v = (await c.get("/api/kubernetes/versions")).json()
        assert v == {"default": "v1.37.2+k3s1", "channels": {"stable": "v1.37.2+k3s1"}}
        o = (await c.get("/api/kubernetes/projects/web/options")).json()
        assert o["networks"] == [
            {
                "name": "ovn1",
                "type": "ovn",
                "next_address": None,
                "next_note": "uplink UP has no api pool (cluster admins: the Kubernetes page)",
            },
            {"name": "lxdbr0", "type": "bridge", "next_address": None, "next_note": ""},
        ]
        assert o["members"] == 3 and not o["restricted"] and not o["has_cluster"]
        assert o["unsupported"] == ""
        assert o["presets"]["small"] == {"cpu": 2, "memory_gib": 4, "disk_gib": 20}
        # an LXD without volumes through /dev/lxd (5.21) is said in the form (D108)
        ops.missing = ["devlxd_volume_management"]
        o = (await c.get("/api/kubernetes/projects/web/options")).json()
        assert (
            "LXD 6.6 or newer" in o["unsupported"]
            and "devlxd_volume_management" in o["unsupported"]
        )
        ops.missing = []
        body = {"name": "dev", "nodes": 1, "pool": "remote", "network": "ovn1"}
        r = await c.post(
            "/api/kubernetes/projects/web/cluster",
            json={**body, "preset": "custom"},
            headers=h,
        )
        assert r.status_code == 400 and "custom size" in r.text
        r = await c.post(
            "/api/kubernetes/projects/web/cluster",
            json={**body, "preset": "custom", "cpu": 3, "memory_gib": 6, "disk_gib": 30},
            headers=h,
        )
        assert r.status_code == 200, r.text
        await k.tasks["web"]
        assert ops.vms["dev-1"]["body"]["config"]["limits.cpu"] == "3"
        r = await c.post("/api/kubernetes/projects/web/cluster", json=body, headers=h)
        assert r.status_code == 409 and "one per project" in r.text
        r = await c.get("/api/kubernetes/projects/web/cluster/kubeconfig")
        assert r.status_code == 200 and "192.0.2.10:6443" in r.text
        assert (
            r.headers["cache-control"] == "no-store"
            and "attachment" in r.headers["content-disposition"]
        )
        assert [c["project"] for c in (await c.get("/api/kubernetes/clusters")).json()] == ["web"]
        got = (await c.get("/api/kubernetes/projects/web/cluster")).json()["cluster"]
        assert got["state"] == "ready" and "kubeconfig" not in got and "token" not in got
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get("/api/kubernetes/projects/web/cluster")).status_code == 200
        assert (await c.get("/api/kubernetes/projects/web/cluster/kubeconfig")).status_code == 403
        r = await c.delete("/api/kubernetes/projects/web/cluster", headers=h)
        assert r.status_code == 403
        # the form's options tell of cluster-wide pools and members: manage only
        assert (await c.get("/api/kubernetes/projects/web/options")).status_code == 403
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.delete("/api/kubernetes/projects/web/cluster?keep_volumes=true", headers=h)
        assert r.json() == {"status": "deleting"}
        await k.tasks["web"]
        assert (await c.get("/api/kubernetes/projects/web/cluster")).json() == {"cluster": None}
        r = await c.delete("/api/kubernetes/projects/web/cluster", headers=h)
        assert r.status_code == 409
    actions = [e["action"] for e in svc.store.audit_entries()]
    assert "k3s.kubeconfig" in actions


# --- the review's fixes (D102) ----------------------------------------------------------


def test_scripts_take_no_shell_from_values():
    with pytest.raises(ValueError, match="scope IDs"):
        nodes.check_ip("fe80::1%eth0")
    assert nodes.check_ip(" 2001:db8::1 ") == "2001:db8::1"
    script = nodes.dns_script(["192.0.2.53", "2001:db8::53"])
    assert "printf '[Resolve]\\nDNS=%s\\nDomains=~.\\n' '192.0.2.53 2001:db8::53'" in script
    assert f"> {nodes.RESOLV_FILE}" in script and "'nameserver 192.0.2.53" in script
    # with its own DNS, the pods' CoreDNS gets those servers only
    assert (
        json.loads(nodes.server_config("a", "t", [], own_dns=True))["resolv-conf"]
        == nodes.RESOLV_FILE
    )
    assert "resolv-conf" not in json.loads(nodes.server_config("a", "t", []))
    assert "server: https://[2001:db8::1]:6443" in nodes.kubeconfig(
        "server: https://127.0.0.1:6443", "2001:db8::1"
    )
    with pytest.raises(ValueError):
        nodes.kubeconfig("server: x", "\\1")
    install = nodes.install_script("v1.37.2+k3s1")
    assert "aarch64) arch=arm64; bin=k3s-arm64" in install and "sha256sum-$arch.txt" in install
    assert "install.sh" not in install and "ExecStart=/usr/local/bin/k3s server" in install
    assert "trap 'rm -f " + nodes.CSI_TOKEN_FILE in nodes.CSI_SCRIPT


async def test_shares_default_volumes_refused():
    ops = FakeOps()
    ops.config.pop("features.storage.volumes")
    k, _ = k3s_with(ops)
    with pytest.raises(Problem, match="features.storage.volumes is off"):
        await k.create("web", spec(1), "admin")


async def test_made_restricted_meanwhile():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    real = ops.project_config
    calls = 0

    async def flips(project):
        nonlocal calls
        calls += 1
        out = await real(project)
        return {**out, "restricted": "true"} if calls > 1 else out

    ops.project_config = flips
    await k.create("web", spec(1), "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "failed" and "is restricted" in row["error"]
    assert ops.vms == {} and not row["lowlevel_set"]


async def test_a_failed_vm_waits_for_the_others():
    ops = FakeOps()
    done = []
    real = ops.create_vm

    async def create(project, body, target):
        if body["name"] == "dev-2":
            raise LXDError("no room on m2")
        await asyncio.sleep(0.01)
        await real(project, body, target)
        done.append(body["name"])

    ops.create_vm = create
    k, _ = k3s_with(ops)
    await k.create("web", spec(3), "admin")
    await finish(k)
    assert k.row("web")["error"] == "no room on m2"
    # the first alone, then dev-3 finished alongside dev-2 before it was marked failed
    assert done == ["dev-1", "dev-3"]
    await k.delete("web", keep_volumes=True, user="admin")
    await finish(k)
    assert ops.vms == {}  # so delete found and removed them


async def test_volumes_kept_when_the_cluster_cant_list_them():
    ops = FakeOps()
    k, store = k3s_with(ops)
    await k.create("web", spec(1), "admin")
    await finish(k)
    real = ops.exec

    async def no_pv(project, name, script, timeout=900):
        if "get pv" in script:
            return 1, "", "connection refused"
        return await real(project, name, script, timeout)

    ops.exec = no_pv
    await k.delete("web", keep_volumes=False, user="admin")
    await finish(k)
    assert len(ops.volumes) == 4
    assert "k3s.volumes-kept" in [e["action"] for e in store.audit_entries()]


async def test_two_creates_at_once_and_odd_json():
    ops = FakeOps()
    k, _ = k3s_with(ops)

    async def no_check(project, spec):  # the other passed its check first
        return []

    k.check = no_check
    k._insert("web", spec(1), "admin", 0)
    with pytest.raises(Problem, match="has a cluster already"):
        await k.create("web", spec(1), "admin")

    async def odd(project, name, script, timeout=900):
        return 0, json.dumps({"items": 5}), ""

    ops.exec = odd
    assert await k._kube_nodes(ops, "web", "dev-1") == {}


@respx.mock
async def test_versions_offline(svc):
    app = create_app(services=svc, static_dir=None)
    route = respx.get("https://update.k3s.io/v1-release/channels").mock(
        side_effect=httpx.ConnectError("offline")
    )
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        for _ in range(3):
            v = (await c.get("/api/kubernetes/versions")).json()
            assert v == {
                "default": nodes.DEFAULT_VERSION,
                "channels": {"stable": nodes.DEFAULT_VERSION},
            }
    assert route.call_count == 1  # not again on every form load (D102 review)


async def test_the_first_vm_alone_then_the_rest():
    """Parallel creates of one image's first VMs failed live (three nodes)."""
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await k.create("web", spec(3), "admin")
    await finish(k)
    assert k.row("web")["state"] == "ready", k.row("web")["error"]


async def test_deleting_one_whose_vms_cant_answer():
    """A cluster that failed early: its VM's agent isn't up to list volumes (live)."""
    ops = FakeOps()
    k, store = k3s_with(ops)
    await k.create("web", spec(1), "admin")
    await finish(k)

    async def no_agent(project, name, script, timeout=900):
        raise LXDError("LXD VM agent is not currently running", 400)

    ops.exec = no_agent
    await k.delete("web", False, "admin")
    await finish(k)
    assert k.row("web") is None and ops.vms == {}
    assert len(ops.volumes) == 4  # kept: it couldn't say which were its
    assert "k3s.volumes-kept" in [e["action"] for e in store.audit_entries()]


async def test_the_first_vm_failing_starts_no_others():
    ops = FakeOps()
    real = ops.create_vm

    async def create(project, body, target):
        if body["name"] == "dev-1":
            raise LXDError("Failed creating image record")
        await real(project, body, target)

    ops.create_vm = create
    k, _ = k3s_with(ops)
    await k.create("web", spec(3), "admin")
    await finish(k)
    assert k.row("web")["error"] == "Failed creating image record" and ops.vms == {}
    await k.delete("web", True, "admin")
    await finish(k)
    assert k.row("web") is None


async def test_an_image_race_elsewhere_is_tried_once_more():
    ops = FakeOps()
    real = ops.create_vm
    raced = []

    async def create(project, body, target):
        if not raced:
            raced.append(body["name"])
            raise LXDError("Failed saving main image record: UNIQUE constraint failed: images.x")
        await real(project, body, target)

    ops.create_vm = create
    k, _ = k3s_with(ops)
    await k.create("web", spec(1), "admin")
    await finish(k)
    assert k.row("web")["state"] == "ready" and list(ops.vms) == ["dev-1"]


async def test_volumes_listed_from_any_node_that_answers():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await k.create("web", spec(3), "admin")
    await finish(k)
    real = ops.exec

    async def first_down(project, name, script, timeout=900):
        if name == "dev-1":
            raise LXDError("LXD VM agent is not currently running", 400)
        return await real(project, name, script, timeout)

    ops.exec = first_down
    await k.delete("web", False, "admin")
    await finish(k)
    assert ops.volumes == [("remote", "csi-old")]  # its two went, via dev-2
