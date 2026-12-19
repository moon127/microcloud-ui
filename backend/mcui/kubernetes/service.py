"""k3s clusters (D102): one per LXD project, made and removed in the background.

Making one: the project's low-level key (LXD's volatile-key check, see the guide), the
node VMs (spread over members), their DNS if asked, the API's load balancer, k3s on the
first node then the others, the LXD CSI driver with a DevLXD identity for this project
only, and the kubeconfig. Each step is shown as it runs; a failure stops there and says
why, and the cluster can then be deleted (which cleans up whatever was made).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import json
import logging
import re
import secrets
import sqlite3
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import httpx
import yaml

from mcui.alerts.store import Alert
from mcui.auth import policy
from mcui.kubernetes import (
    addresses,
    certs,
    claimusage,
    dnstest,
    health,
    helm,
    images,
    kube,
    kubeaccess,
    lbs,
    nodes,
    podusage,
    shares,
    tables,
    web,
)
from mcui.kubernetes.kube import Kube, KubeError
from mcui.kubernetes.nodes import Size
from mcui.kubernetes.ops import LOCAL_DRIVERS, Ops, lan_ipv4
from mcui.kubernetes.stacks import Problem as StackProblem
from mcui.kubernetes.stacks import Stacks, viewer_stacks
from mcui.lxd.client import LXDError

log = logging.getLogger(__name__)

SECRET_COLUMNS = ("token", "kubeconfig", "dns_key_secret", "agent_token")
LOWLEVEL = "restricted.virtual-machines.lowlevel"


def too_old(missing: list[str]) -> str:
    """Why this LXD can't have clusters: ``missing`` extensions, said for people."""
    return (
        "This LXD is too old for Kubernetes clusters: they need LXD 6.6 or newer (MicroCloud "
        f"3.4 LTS) for their volumes. Missing: {', '.join(missing)}"
    )


RESTRICTED_REFUSAL = (
    "project {project} is restricted. A k3s cluster's volumes need an LXD fix first: "
    "LXD refuses the key a volume attach writes unless low-level options are allowed, "
    "which in a restricted project would open a way to the host (see the k3s guide). "
    "Use an unrestricted project for now."
)
API_PORT = 6443
CHANNELS_URL = "https://update.k3s.io/v1-release/channels"
LIVE = ("ready", "upgrading", "growing")  # its API answers: apps, checks, addresses
MAX_NODES = 10  # servers and workers (K5g)
UPDATES_EVERY = 6 * 3600  # apps' images checked for newer ones (K5d)
UPDATES_GAP = 60  # Check now: not again within this
UPDATES_TIMEOUT = 300.0  # a whole check
ACCESS_EVERY = 60.0  # per-user kubeconfigs' accounts checked against people's roles (K5f)
ACCESS_TICK = 15.0  # how often the loop looks for a check due
# never a viewer's, whatever labels say: the cluster's own and the app's (K5f review)
SYSTEM_NAMESPACES = frozenset(
    {"kube-system", "kube-public", "kube-node-lease", "lxd-csi", "cert-manager", "mcui-users"}
)
MANAGED = "app.kubernetes.io/managed-by=microcloud-ui"
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # an index can be megabytes
AUTO = "auto"  # the API address to pick from the uplink's pools when the cluster is made
PICK_TRIES = 5  # something outside the app may take the one picked first
IMAGE_RACE = "UNIQUE constraint failed: images"  # LXD's parallel pulls of one image
USES = ("api", "services")  # what a pool is for: clusters' APIs; Services (K4)
IN_USE = "overlaps with another network or NIC"  # LXD's refusal of an address in use


@dataclass
class Acme:
    """Let's Encrypt settings as given (K4b-2)."""

    email: str = ""
    server: str = "staging"
    http: bool = False
    dns_server: str = ""
    dns_zone: str = ""
    dns_key_name: str = ""
    dns_key_alg: str = "hmac-sha256"
    dns_key_secret: str = ""  # write-only; empty keeps the one set
    shared: bool = False  # DNS-01 in the MicroCloud's zone, a key made here (K4b-3)
    wildcard: bool = False  # *.zone from Let's Encrypt as Traefik's default


def _new_secret() -> str:
    """A TSIG key's secret: 256 random bits, base64 (as tsig-keygen makes them)."""
    return base64.b64encode(secrets.token_bytes(32)).decode()


def _dns_server(text: str) -> str:
    """``host:port`` as cert-manager takes it ([v6]:port); '' for none. An address or a
    name, port 53 unless given (review)."""
    text = text.strip().lower()
    if not text:
        return ""
    host, port = text, "53"
    try:
        ip = ipaddress.ip_address(text)  # a bare address, IPv6 too
    except ValueError:
        ip = None
        m = re.fullmatch(r"\[([0-9a-f:.]+)\](?::(\d+))?|([^:\[\]]+)(?::(\d+))?", text)
        if not m:
            raise Problem(f"{text!r} isn't a DNS server (an address or name, :port)") from None
        host, port = (
            (m.group(1), m.group(2) or "53") if m.group(1) else (m.group(3), m.group(4) or "53")
        )
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            if not web.domain_ok(host):
                raise Problem(f"{text!r} isn't a DNS server (an address or name, :port)") from None
    if not 1 <= int(port) <= 65535:
        raise Problem(f"{text!r}: a port is 1 to 65535")
    host = str(ip) if ip else host
    return f"[{host}]:{port}" if ip and ip.version == 6 else f"{host}:{port}"


async def _local_users(k: Kube) -> list[str]:
    """What uses the ``local`` class: claims, and StatefulSets whose replicas would make
    claims on it (scaled to 0, say) (K5a review)."""
    used = [
        f"claim {m.get('namespace')}/{m.get('name')}"
        for c in (await k.get("/api/v1/persistentvolumeclaims")).get("items") or []
        if (c.get("spec") or {}).get("storageClassName") == "local"
        for m in [c.get("metadata") or {}]
    ]
    for x in (await k.get("/apis/apps/v1/statefulsets")).get("items") or []:
        tmpl = (x.get("spec") or {}).get("volumeClaimTemplates") or []
        if any((t.get("spec") or {}).get("storageClassName") == "local" for t in tmpl):
            m = x.get("metadata") or {}
            used.append(f"StatefulSet {m.get('namespace')}/{m.get('name')}")
    return sorted(used)


class Problem(Exception):
    """Why a cluster can't be made (or a step failed): said to the user as it is."""


@dataclass
class Spec:
    name: str
    nodes: int
    size: Size
    pool: str
    network: str
    version: str
    dns: list[str] = field(default_factory=list)
    api_address: str = ""


async def node_use(
    store: Any, project: str, names: set[str], end: int
) -> dict[str, tuple[float | None, float | None]]:
    """Each node VM's CPU (% of its CPUs, the last hour's average) and memory (% used,
    the last 15 minutes' average), from the app's own instance metrics (K5j). A figure
    needs half its window covered, so a VM just started or stopped isn't judged on a
    few minutes."""
    m = {"project": project}
    q = store.query
    busy, cpus, used, total = (
        await q("mcui_instance_cpu_busy_seconds_total", m, end - 3600, end, fn="rate", by=["name"]),
        await q("mcui_instance_cpus", m, end - 3600, end, by=["name"]),
        await q("mcui_instance_memory_used_bytes", m, end - 900, end, by=["name"]),
        await q("lxd_memory_MemTotal_bytes", m, end - 900, end, by=["name"]),
    )

    def series(res: Any) -> dict[str, list[tuple[float, float]]]:
        return {s.labels.get("name", ""): s.points for s in res.series if s.points}

    def mean(points: list[tuple[float, float]], window: int) -> float | None:
        # half the window covered, and recent: a VM stopped isn't judged on its past
        if not points or points[-1][0] - points[0][0] < window / 2 or end - points[-1][0] > 90:
            return None
        return sum(v for _, v in points) / len(points)

    b, c, u, t = series(busy), series(cpus), series(used), series(total)
    out: dict[str, tuple[float | None, float | None]] = {}
    for vm in names:
        cpu = mem = None
        n = c.get(vm, [])
        if (avg := mean(b.get(vm, []), 3600)) is not None and n and n[-1][1] > 0:
            cpu = 100 * avg / n[-1][1]
        tot = t.get(vm, [])
        if (avg := mean(u.get(vm, []), 900)) is not None and tot and tot[-1][1] > 0:
            mem = 100 * avg / tot[-1][1]
        if cpu is not None or mem is not None:
            out[vm] = (cpu, mem)
    return out


class K3s:
    def __init__(
        self,
        store: Any,
        ops: Callable[[], Ops | None],
        clock: Callable[[], float] = time.time,
        poll: float = 5.0,
        deadlines: dict[str, float] | None = None,
        http: Any = None,
    ) -> None:
        self.store = store
        self.http = http  # for k3s's release channels
        self._channels: dict[str, Any] = {"at": None, "data": {}}  # at: monotonic
        self._channels_lock = asyncio.Lock()
        self._refresh: asyncio.Task[Any] | None = None
        self.ops = ops
        self.clock = clock
        self.poll = poll
        self.deadlines = {"ready": 900.0, "csi": 900.0, **(deadlines or {})}
        self.tasks: dict[str, asyncio.Task[None]] = {}
        self._status: dict[str, tuple[float, dict[str, Any]]] = {}
        self._pick_lock = asyncio.Lock()
        self.stacks = Stacks(self._apps_kubeconfig, store.audit)
        # image update checks (K5d): the last per project, and the one going
        # its own client (no cookies or connections shared with OIDC sign-in; review)
        self._registry_http = httpx.AsyncClient(timeout=10, follow_redirects=False)
        self.registry = images.Registry(self._registry_http)
        self._updates: dict[str, dict[str, Any]] = {}
        self._forgot: dict[tuple[str, str], float] = {}  # (project, stack/app) -> when
        # per-user kubeconfigs (K5f): when each project's accounts were last checked
        self._access_at: dict[str, float] = {}
        self._access_task: dict[str, asyncio.Task[None]] = {}
        self._snapping: set[str] = set()  # an etcd snapshot being taken (K5l review)
        # whether it's switched on (D105): set by the app; a K3s on its own is
        self.enabled: Callable[[], bool] = lambda: True
        self.switching = asyncio.Lock()  # one switch on or off at a time (review)
        # what pods use (K5m): written to the app's metric store when it has one
        self.metric_store: Any = None
        self._usage_task: asyncio.Task[None] | None = None
        self._claims_task: asyncio.Task[None] | None = None
        # each live cluster's claims as last read, with how full they are (D112), and
        # (when read, a node didn't answer)
        self.claims_now: dict[str, list[dict[str, Any]]] = {}
        self._claims_read: dict[str, tuple[float, bool]] = {}
        # when each claim fills, as last worked out: (at, days) (review)
        self._estimates: dict[tuple[str, str, str], tuple[float, float | None]] = {}
        self._usage_rates = podusage.Rates()
        # a cluster's own health (D109): known k3s fixes applied, its charts failing
        self._health: dict[str, dict[str, Any]] = {}
        self._health_task: asyncio.Task[None] | None = None
        # a restore's own calls to the API (its accounts), the cluster not live yet
        self._restore_api: set[str] = set()
        self._access_locks: dict[str, asyncio.Lock] = {}
        self._access_loop: asyncio.Task[None] | None = None
        self._updating: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self.lbs = lbs.Controller(self)  # Services' MicroCloud addresses (K4a)
        self.stacks.changed = self.lbs.kick
        self._lbs_task: asyncio.Task[None] | None = None
        tables.migrate(self.db)  # kube_*, renamed from exp_k3s_* once (D105)
        # a job a restart cut short can't be resumed: say so, so it can be deleted
        self.db.execute(
            "UPDATE kube_clusters SET state = 'failed', "
            "error = 'interrupted by a restart: delete it and make it again' "
            "WHERE state IN ('creating', 'deleting')"
        )
        # adding nodes cut short (K5g): the cluster works; a node may be half made
        self.db.execute(
            "UPDATE kube_clusters SET state = 'ready', "
            "error = 'changing its nodes (' || step || ') was interrupted by a restart: "
            "check the nodes; a worker can be removed and added again', step = '' "
            "WHERE state = 'growing'"
        )
        # a restore cut short (K5l): k3s may be stopped on some servers; restoring again
        # starts from there
        self.db.execute(
            "UPDATE kube_clusters SET state = 'ready', "
            "error = 'restoring etcd (' || step || ') was interrupted by a restart: k3s may "
            "be stopped on some servers. Restore again (the same snapshot is still there)', "
            "step = '' WHERE state = 'restoring'"
        )
        # an upgrade cut short leaves a working cluster, some nodes maybe on the new version
        self.db.execute(
            "UPDATE kube_clusters SET state = 'ready', step = '', "
            "error = 'an upgrade was interrupted by a restart: check the nodes'' versions "
            "and upgrade again (which also puts every node back behind the API''s load "
            "balancer)' WHERE state = 'upgrading'"
        )

    @property
    def db(self) -> Any:
        return self.store.db

    async def start(self) -> None:
        """With the app (Services.start), or switched on: Services' load balancers looked
        after, kubeconfigs checked. Twice is once (D105 review)."""
        if self._lbs_task is None or self._lbs_task.done():
            self._lbs_task = asyncio.create_task(self.lbs.run())
        if self._access_loop is None or self._access_loop.done():
            self._access_loop = asyncio.create_task(self.access_loop())  # K5f
        if self.metric_store is not None and (self._usage_task is None or self._usage_task.done()):
            self._usage_task = asyncio.create_task(self.usage_loop())  # K5m
        if self._health_task is None or self._health_task.done():
            self._health_task = asyncio.create_task(self.health_loop())  # D109
        if self._claims_task is None or self._claims_task.done():
            self._claims_task = asyncio.create_task(self.claims_loop())  # D112

    async def pause(self) -> None:
        """Switched off (D105): its background work stopped, ready to start again."""
        lbs, access, usage = self._lbs_task, self._access_loop, self._usage_task
        hl, cl = self._health_task, self._claims_task
        self._lbs_task = self._access_loop = self._usage_task = self._health_task = None
        self._claims_task = None
        self._health.clear()  # switched on again: looked at afresh (review)
        self.claims_now.clear()
        self._claims_read.clear()
        for task in (lbs, access, usage, hl, cl, *self._access_task.values()):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        self._access_task.clear()
        for t in list(self._updating.values()):
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._updating.clear()
        await self.stacks.aclose()  # its clients are made again when next needed

    async def aclose(self) -> None:
        for task in (
            self._lbs_task,
            self._access_loop,
            self._usage_task,
            self._health_task,
            self._claims_task,
        ):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        for t in self._updating.values():
            t.cancel()
        for t in self._updating.values():
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        await self.stacks.aclose()
        await self._registry_http.aclose()

    async def _lbs_now(self, project: str) -> None:
        """Services' load balancers brought up to date now (nodes in or out), never failing
        what called it: the background pass tries again."""
        try:
            await self.lbs.sync(project)
        except Exception as e:  # noqa: BLE001
            log.warning("k3s addresses in %s: %s", project, e)

    def _ops(self) -> Ops:
        ops = self.ops()
        if ops is None:
            raise Problem("LXD is not configured")
        return ops

    # --- records ----------------------------------------------------------------------

    def row(self, project: str, *, with_secrets: bool = False) -> dict[str, Any] | None:
        cur = self.db.execute("SELECT * FROM kube_clusters WHERE project = ?", (project,))
        r = cur.fetchone()
        if r is None:
            return None
        out = dict(zip([c[0] for c in cur.description], r, strict=True))
        out["dns"] = [d for d in out["dns"].split(",") if d]
        out["node_names"] = [n for n in out["node_names"].split(",") if n]
        out["agent_names"] = [n for n in out["agent_names"].split(",") if n]
        if not with_secrets:
            for c in SECRET_COLUMNS:
                out[c + "_set"] = bool(out.pop(c))
        return out

    def rows(self) -> list[dict[str, Any]]:
        cur = self.db.execute("SELECT project FROM kube_clusters ORDER BY project")
        return [r for (p,) in cur.fetchall() if (r := self.row(p)) is not None]

    def _set(self, project: str, **values: Any) -> None:
        values["updated_at"] = self.clock()
        cols = ", ".join(f"{k} = ?" for k in values)
        self.db.execute(
            f"UPDATE kube_clusters SET {cols} WHERE project = ?",  # noqa: S608 - our keys
            (*values.values(), project),
        )

    # --- making one -------------------------------------------------------------------

    async def check(self, project: str, spec: Spec) -> list[str]:
        """Refuse what can't work, before anything is made; returns the members to use."""
        ops = self._ops()
        if not nodes.NAME.match(spec.name):
            raise Problem("a name is 2 to 24 lower-case letters, digits and -")
        if spec.nodes not in (1, 3):
            raise Problem("a cluster has one node (development) or three (high availability)")
        try:
            nodes.check_version(spec.version)
            nodes.check_dns(spec.dns)
        except ValueError as e:
            raise Problem(str(e)) from e
        if self.row(project) is not None:
            raise Problem(f"project {project} has a cluster already: one per project")
        if missing := await ops.missing_extensions():
            raise Problem(too_old(missing))
        config = await ops.project_config(project)
        if config.get("restricted") == "true":
            raise Problem(RESTRICTED_REFUSAL.format(project=project))
        if config.get("features.storage.volumes") != "true":
            # else its volumes would be default's, shared with other projects (D102 review)
            raise Problem(
                f"project {project} shares the default project's storage volumes "
                "(features.storage.volumes is off): a cluster needs its own"
            )
        pools = dict(await ops.pools())
        if spec.pool not in pools:
            raise Problem(f"no storage pool {spec.pool}")
        nets = dict(await ops.networks(project))
        if spec.network not in nets:
            raise Problem(f"no network {spec.network} in project {project}")
        if spec.api_address == AUTO:
            if nets[spec.network] != "ovn":
                raise Problem("the API's address needs an OVN network (a load balancer)")
            got, why = await self.next_address(project, spec.network)
            if got is None:
                raise Problem(f"no load balancer address for the API: {why}")
        elif spec.api_address:
            try:
                spec.api_address = nodes.check_ip(spec.api_address)
            except ValueError as e:
                raise Problem(f"{spec.api_address} isn't an address") from e
            if nets[spec.network] != "ovn":
                raise Problem("the API's address needs an OVN network (a load balancer)")
        members = await ops.members()
        if spec.nodes == 3 and members and len(members) < 3:
            raise Problem(
                f"high availability needs three cluster members online; {len(members)} are"
            )
        return members

    async def create(self, project: str, spec: Spec, user: str) -> dict[str, Any]:
        members = await self.check(project, spec)
        # switched off while it was checked: nothing made (no await from here to the
        # insert, so off and a new cluster can't both happen: D105 review)
        if not self.enabled():
            raise Problem("Kubernetes was switched off (Settings → Features (beta))")
        now = self.clock()
        try:
            self._insert(project, spec, user, now)
        except sqlite3.IntegrityError as e:  # two at once: the other got there first
            raise Problem(f"project {project} has a cluster already: one per project") from e
        self.store.audit(
            user,
            "k3s.create",
            project,
            detail={"name": spec.name, "nodes": spec.nodes, "version": spec.version},
        )
        self._start(project, self._build(project, members), "create")
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        return row

    def _insert(self, project: str, spec: Spec, user: str, now: float) -> None:
        self.db.execute(
            "INSERT INTO kube_clusters (project, name, nodes, cpu, memory_gib, disk_gib, "
            "pool, network, version, dns, api_address, state, step, token, node_names, "
            "created_by, created_at, updated_at, agent_token) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                project,
                spec.name,
                spec.nodes,
                spec.size.cpu,
                spec.size.memory_gib,
                spec.size.disk_gib,
                spec.pool,
                spec.network,
                spec.version,
                ",".join(spec.dns),
                spec.api_address,
                "creating",
                "starting",
                secrets.token_hex(32),
                # the nodes it makes, by name: only these are its (a user.* tag can be set
                # by anyone who edits the project, D102 review)
                ",".join(nodes.node_name(spec.name, i + 1) for i in range(spec.nodes)),
                user,
                now,
                now,
                secrets.token_hex(32),
            ),
        )

    def _start(self, project: str, job: Awaitable[None], what: str) -> None:
        async def run() -> None:
            try:
                await job
            except Exception as e:  # noqa: BLE001 - every failure is shown on the cluster
                log.warning("k3s %s in %s failed: %s", what, project, e)
                if self.row(project) is not None:
                    self._set(project, state="failed", error=str(e)[:2000])

        self.tasks[project] = asyncio.create_task(run())

    async def _build(self, project: str, members: list[str]) -> None:
        ops = self._ops()
        row = self.row(project, with_secrets=True)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        size = nodes.Size(row["cpu"], row["memory_gib"], row["disk_gib"])
        names = [nodes.node_name(row["name"], i + 1) for i in range(row["nodes"])]

        def step(text: str) -> None:
            self._set(project, step=text)

        step("allowing the CSI driver's volume attach (LXD's volatile-key check)")
        config = await ops.project_config(project)
        if config.get("restricted") == "true":  # made restricted since the check
            raise Problem(RESTRICTED_REFUSAL.format(project=project))
        if config.get(LOWLEVEL) != "allow":
            await ops.set_project_key(project, LOWLEVEL, "allow")
            self._set(project, lowlevel_set=1)

        step(f"making {len(names)} VM{'s' if len(names) > 1 else ''}")
        targets: list[str | None] = [
            members[i % len(members)] if members else None for i in range(len(names))
        ]
        if len(names) == 1:
            targets = [None]  # LXD's own pick

        async def make(i: int) -> None:
            body = nodes.vm(row["name"], i + 1, size, row["pool"], row["network"])
            try:
                await ops.create_vm(project, body, targets[i])
            except LXDError as e:
                # another create elsewhere pulled the image at the same moment: the
                # record is there now, so once more takes it (D102 review)
                if IMAGE_RACE not in str(e):
                    raise
                await ops.create_vm(project, body, targets[i])

        # the first alone: it pulls the image into the project, and LXD fails parallel
        # pulls of one image ("UNIQUE constraint failed: images…", live, three nodes)
        await make(0)
        await _all(make(i) for i in range(1, len(names)))

        step("waiting for the VMs to boot")
        await _all(ops.wait_agent(project, n) for n in names)
        addrs: dict[str, str] = {}
        for n in names:
            a = await ops.address(project, n)
            if not a:
                raise Problem(f"{n} has no IPv4 address")
            addrs[n] = a

        if row["dns"]:
            step("setting the nodes' DNS")
            for n in names:
                await self._run(ops, project, n, nodes.dns_script(row["dns"]), "setting DNS")

        if row["api_address"] == AUTO:
            step("the API's load balancer, on its pools' next free address")
            row["api_address"] = await self._auto_lb(ops, project, row["network"], addrs)
        elif row["api_address"]:
            step(f"the API's load balancer on {row['api_address']}")
            listen = row["api_address"]
            if not await self._create_lb(ops, project, row["network"], listen, addrs):
                raise Problem(f"{listen} is in use already: delete this cluster, pick another")

        sans = [a for a in [row["api_address"], *addrs.values()] if a]
        first = names[0]
        for n in names:
            step(f"installing k3s {row['version']} on {n}")
            join = None if n == first else addrs[first]
            await self._run(ops, project, n, "mkdir -p /etc/rancher/k3s", "preparing k3s")
            await ops.push(
                project,
                n,
                nodes.CONFIG_FILE,
                nodes.server_config(
                    n,
                    row["token"],
                    sans,
                    join,
                    own_dns=bool(row["dns"]),
                    agent_token=row["agent_token"],
                ),
                "0600",
            )
            await self._run(
                ops, project, n, nodes.install_script(row["version"]), "installing k3s", 1200
            )
            if n == first:
                await self._wait_ready(ops, project, first, [first])

        step("waiting for every node to be Ready")
        await self._wait_ready(ops, project, first, names)

        step("installing the LXD CSI driver (Ceph volumes)")
        token = await ops.csi_token(project)
        await ops.push(project, first, nodes.CSI_TOKEN_FILE, token, "0600")
        del token
        await ops.push(
            project, first, "/root/.mcui-csi.json", nodes.csi_manifests(await ops.pools()), "0600"
        )
        await self._run(ops, project, first, nodes.CSI_SCRIPT, "installing the CSI driver")
        note = ""
        if not await self._wait_csi(ops, project, first):
            note = (
                "The CSI driver isn't running yet (its images may still be downloading): "
                "volumes will work once it is."
            )

        step("fetching the kubeconfig")
        raw = await ops.pull(project, first, "/etc/rancher/k3s/k3s.yaml")
        server = row["api_address"] or addrs[first]
        self._set(
            project, kubeconfig=nodes.kubeconfig(raw, server), state="ready", step="", note=note
        )

    async def _create_lb(
        self, ops: Ops, project: str, network: str, listen: str, backends: dict[str, str]
    ) -> bool:
        """The API's load balancer on ``listen``; ``False`` if LXD refused the address as in
        use. Its address is recorded first, so a delete removes it even if the app stopped
        before LXD answered; and cleared on that refusal, so a delete never removes someone
        else's (D102 review)."""
        self._set(project, lb_address=listen)
        try:
            await ops.create_lb(project, network, listen, backends, API_PORT)
        except LXDError as e:
            if IN_USE not in str(e):
                raise
            self._set(project, lb_address="")
            return False
        return True

    async def _auto_lb(self, ops: Ops, project: str, network: str, backends: dict[str, str]) -> str:
        """A load balancer on the first free address of the uplink's API pools; the next one
        if LXD says it's in use. One pick at a time: LXD doesn't serialise them, and two
        networks' load balancers could otherwise share an address (D102 review)."""
        tried: set[str] = set()
        async with self._pick_lock:
            for _ in range(PICK_TRIES):
                listen, why = await self.next_address(project, network, "api", tried)
                if listen is None:
                    raise Problem(f"no load balancer address for the API: {why}")
                if await self._create_lb(ops, project, network, listen, backends):
                    self._set(project, api_address=listen)
                    return listen
                tried.add(listen)
        raise Problem(f"the load balancer addresses tried were all in use: {sorted(tried)}")

    # --- load balancer address pools --------------------------------------------------

    def pools(
        self,
        uplink: str | None = None,
        *,
        network: tuple[str, str] | None = None,
        every: bool = False,
    ) -> list[dict[str, Any]]:
        """Uplink pools (of ``uplink``), or a network's (``(project, name)``, K4c), or
        ``every`` pool."""
        q = (
            "SELECT id, uplink, first, last, use, project, created_by, network, net_project "
            "FROM kube_pools"
        )
        args: tuple[str, ...] = ()
        if network is not None:
            q += " WHERE net_project = ? AND network = ?"
            args = network
        elif not every:
            q += " WHERE network = ''"
            if uplink is not None:
                q += " AND uplink = ?"
                args = (uplink,)
        cur = self.db.execute(q + " ORDER BY id", args)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    async def _uplink(self, ops: Ops, name: str, cache: dict[str, Any]) -> addresses.Uplink:
        """The uplink ``name`` (once per ``cache``); a Problem if it isn't one."""
        if "configs" not in cache:
            cache["configs"] = dict(await ops.uplinks())
        config = cache["configs"].get(name)
        if config is None:
            raise Problem(f"{name} isn't a physical uplink network: type an address instead")
        try:
            return addresses.Uplink.of(name, config)
        except ValueError as e:  # a value LXD took that Python's parser doesn't
            raise Problem(f"uplink {name}'s IPv4 settings can't be read: {e}") from e

    async def _used(self, ops: Ops, uplink: str, cache: dict[str, Any]) -> list[Any]:
        key = "used:" + uplink
        if key not in cache:
            cache[key] = await ops.used_addresses(uplink)
        return list(cache[key])

    def _pool_error(self, up: addresses.Uplink, pool: dict[str, Any]) -> str:
        """Why a stored pool no longer fits its uplink (it changed since), or ''."""
        others = [
            (addresses.address(p["first"]), addresses.address(p["last"]))
            for p in self.pools(up.name)
            if p["id"] != pool["id"]
        ]
        try:
            lo, hi = addresses.address(pool["first"]), addresses.address(pool["last"])
            addresses.check_pool(up, lo, hi, others)
        except ValueError as e:
            return str(e)
        return ""

    async def uplinks(self) -> list[dict[str, Any]]:
        """Each uplink with its pools and their next free addresses; pools of an uplink
        that's gone too, so they can be removed."""
        ops = self._ops()
        cache: dict[str, Any] = {}
        out = []
        names = [n for n, _ in await ops.uplinks()]
        for name in names:
            item: dict[str, Any] = {"name": name, "missing": False, "error": "", "pools": []}
            try:
                up = await self._uplink(ops, name, cache)
            except Problem as e:
                item["error"] = str(e)
                item["pools"] = [{**p, "next": None, "error": ""} for p in self.pools(name)]
                out.append(item)
                continue
            item.update(
                gateway=str(up.gateway or ""),
                subnet=str(up.subnet or ""),
                ovn_ranges=cache["configs"][name].get("ipv4.ovn.ranges", ""),
                routes=", ".join(map(str, up.routes)),
                bgp=up.bgp,
            )
            used = await self._used(ops, name, cache)
            for p in self.pools(name):
                error = self._pool_error(up, p)
                lo, hi = addresses.address(p["first"]), addresses.address(p["last"])
                nxt = None if error else addresses.pick(lo, hi, used)
                item["pools"].append({**p, "next": nxt, "error": error})
            out.append(item)
        gone = sorted({p["uplink"] for p in self.pools()} - set(names))
        for name in gone:
            out.append(
                {
                    "name": name,
                    "missing": True,
                    "error": "this uplink is gone",
                    "pools": [{**p, "next": None, "error": ""} for p in self.pools(name)],
                }
            )
        return out

    async def add_pool(
        self, uplink: str, text: str, use: str, project: str, user: str
    ) -> dict[str, Any]:
        ops = self._ops()
        up = await self._uplink(ops, uplink, {})
        if use not in USES:
            raise Problem(f"a pool is for {' or '.join(USES)}")
        if project:
            try:
                await ops.project_config(project)
            except LXDError as e:
                raise Problem(f"no project {project}") from e
        others = [
            (addresses.address(p["first"]), addresses.address(p["last"]))
            for p in self.pools(uplink)
        ]
        try:
            lo, hi = addresses.parse_pool(up, text)
            addresses.check_pool(up, lo, hi, others)
        except ValueError as e:
            raise Problem(str(e)) from e
        cur = self.db.execute(
            "INSERT INTO kube_pools (uplink, first, last, use, project, created_by, "
            "created_at) VALUES (?,?,?,?,?,?,?)",
            (uplink, str(lo), str(hi), use, project, user, self.clock()),
        )
        detail = {"uplink": uplink, "pool": f"{lo}-{hi}", "use": use, "project": project}
        self.store.audit(user, "k3s.pool.add", project or None, detail=detail)
        return {"id": cur.lastrowid, **detail}

    def delete_pool(self, pool_id: int, user: str) -> None:
        found = [p for p in self.pools(every=True) if p["id"] == pool_id]
        if not found:
            raise Problem(f"no pool {pool_id}")
        p = found[0]
        self.db.execute("DELETE FROM kube_pools WHERE id = ?", (pool_id,))
        detail = {"uplink": p["uplink"], "pool": f"{p['first']}-{p['last']}", "use": p["use"]}
        if p["network"]:
            detail["network"] = f"{p['net_project']}/{p['network']}"
        self.store.audit(user, "k3s.pool.delete", p["project"] or None, detail=detail)

    async def next_address(
        self,
        project: str,
        network: str,
        use: str = "api",
        skip: Iterable[str] = (),
        cache: dict[str, Any] | None = None,
    ) -> tuple[str | None, str]:
        """The first free address for ``use`` on ``network``'s uplink: the project's own
        pools first, then shared ones. (address, '') or (None, why not)."""
        ops = self._ops()
        cache = {} if cache is None else cache
        got, note = await self._from_network(ops, project, network, use, skip, cache)
        if got:
            return got, ""
        uplink = await ops.uplink_of(project, network)
        up = await self._uplink(ops, uplink, cache)
        pools = [p for p in self.pools(uplink) if p["use"] == use]
        pools = [p for p in pools if p["project"] == project] + [
            p for p in pools if not p["project"]
        ]
        if not pools:
            return (
                None,
                f"uplink {uplink} has no {use} pool (cluster admins: the Kubernetes page)" + note,
            )
        used = await self._used(ops, uplink, cache)
        used += [ipaddress.IPv4Network(s) for s in skip]
        for p in pools:
            if self._pool_error(up, p):
                continue
            got = addresses.pick(addresses.address(p["first"]), addresses.address(p["last"]), used)
            if got:
                return got, ""
        return None, f"uplink {uplink}'s {use} pools have no free address" + note

    async def set_web(
        self, project: str, enabled: bool, address: str, ca_domain: str, user: str
    ) -> None:
        """The cluster's web address (Traefik on a MicroCloud address) and its CA (K4b)."""
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        address, ca_domain = address.strip(), ca_domain.strip().lower().rstrip(".")
        if not enabled:  # off: what was set stays, for switching on again (review)
            address, ca_domain = row["web_address"], row["ca_domain"]
        if ca_domain != row["ca_domain"] and row["ca_domain"] and row["state"] in LIVE:
            # a new CA wouldn't re-sign what the old one signed, under the old domain (review)
            used = await web.in_use(self.stacks.client(project))
            if used:
                raise Problem(
                    f"apps use the cluster's CA ({', '.join(used)}): give them no HTTPS or a "
                    "certificate of yours first"
                )
        if address and enabled:
            why = await self.in_pool(project, row["network"], "services", address)
            if why:
                raise Problem(why)
        if ca_domain and not web.domain_ok(ca_domain):
            raise Problem(f"{ca_domain!r} isn't a domain name (e.g. lab.internal)")
        full = self.row(project, with_secrets=True) or row
        await self._default_kept(project, full, {"web": int(enabled), "ca_domain": ca_domain})
        self._set(project, web=int(enabled), web_address=address, ca_domain=ca_domain)
        detail = {"web": enabled, "address": address, "ca_domain": ca_domain}
        self.store.audit(user, "k3s.web", project, detail=detail)
        self.lbs.kick()

    async def set_acme(self, project: str, acme: Acme, user: str) -> None:
        """Let's Encrypt for the cluster (K4b-2): its account, HTTP-01, DNS-01 through
        RFC2136. A TSIG secret left empty keeps the one set."""
        row = self.row(project, with_secrets=True)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        email = acme.email.strip()
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise Problem(f"{email!r} isn't an email address")
        if acme.server not in web.ACME_SERVERS:
            raise Problem(f"the server is {' or '.join(web.ACME_SERVERS)}")
        zone = acme.dns_zone.strip().lower().rstrip(".")
        key_name = acme.dns_key_name.strip().lower().rstrip(".")
        server = _dns_server(acme.dns_server)  # Problem if it isn't one
        # as pasted from a key file: spaces, newlines, quotes and its ';' (review)
        given = re.sub(r"[\s\"';]", "", acme.dns_key_secret)
        # a key made here isn't carried over to a key of yours (review)
        secret = given or (row["dns_key_secret"] if server and not row["dns_shared"] else "")
        alg = acme.dns_key_alg
        if acme.shared:  # the MicroCloud's zone: its own subdomain and key (K4b-3)
            shared = self.dns_default()
            if shared is None and row["dns_shared"] and row["dns_zone"]:
                # the MicroCloud's zone cleared since: what the cluster has stays (review)
                shared = {
                    "server": row["dns_server"],
                    "zone": row["dns_zone"].split(".", 1)[1],
                    "alg": row["dns_key_alg"],
                }
            if shared is None:
                raise Problem(
                    "the MicroCloud has no DNS zone for clusters (cluster admins: the "
                    "Kubernetes page)"
                )
            zone = f"{row['name']}.{shared['zone']}"
            taken = self.db.execute(
                "SELECT project FROM kube_clusters WHERE dns_zone = ? AND project != ?",
                (zone, project),
            ).fetchone()
            if taken:
                raise Problem(
                    f"{zone} is project {taken[0]}'s cluster's: use a zone and key of your "
                    "own for one of them"
                )
            server, alg = shared["server"], shared["alg"]
            same = (
                row["dns_shared"]
                and row["dns_zone"] == zone
                and row["dns_key_alg"] == alg
                and row["dns_key_secret"]
            )
            # a new key has a new name: never one an old grant in bind9 still knows (review)
            key_name = row["dns_key_name"] if same else f"k3s-{row['name']}-{secrets.token_hex(3)}"
            secret = row["dns_key_secret"] if same else _new_secret()
            if not same:
                detail = {"key": key_name, "zone": zone, "was": row["dns_key_name"] or ""}
                self.store.audit(user, "k3s.dns.key-made", project, detail=detail)
        elif server and (shared := self.dns_default()) and web.under(zone, shared["zone"]):
            # the MicroCloud's zone is for its keys: no squatting a cluster's subdomain (review)
            raise Problem(f"{zone} is in the MicroCloud's zone: use it, not a key of yours")
        if server:
            if not web.domain_ok(zone):
                raise Problem(f"{zone!r} isn't a zone (e.g. apps.example.com)")
            if not re.fullmatch(r"[a-z0-9_]([a-z0-9_.-]{0,250}[a-z0-9_])?", key_name):
                raise Problem(f"{key_name!r} isn't a TSIG key name")
            if alg not in web.TSIG_ALGORITHMS:
                raise Problem(f"the key's algorithm is {' or '.join(web.TSIG_ALGORITHMS)}")
            if not secret:
                raise Problem("the TSIG key's secret (base64, as in its key file) is needed")
            try:
                base64.b64decode(secret, validate=True)
            except ValueError:
                raise Problem("the TSIG key's secret isn't base64 (as in its key file)") from None
        else:
            zone = key_name = secret = ""
        await self._default_kept(
            project,
            row,
            {
                "acme_wildcard": int(acme.wildcard and bool(server)),
                "dns_zone": zone,
                "acme_http": int(acme.http),
                "dns_server": server,
                "dns_key_name": key_name,
            },
        )
        self._set(
            project,
            acme_email=email,
            acme_server=acme.server,
            acme_http=int(acme.http),
            dns_server=server,
            dns_zone=zone,
            dns_key_name=key_name,
            dns_key_alg=alg,
            dns_key_secret=secret,
            dns_shared=int(acme.shared and bool(server)),
            acme_wildcard=int(acme.wildcard and bool(server)),
        )
        detail = {
            "email": email,
            "server": acme.server,
            "http01": acme.http,
            "dns01": f"{zone} via {server}" if server else "",
            "shared": acme.shared,
            "wildcard": acme.wildcard and bool(server),
        }
        self.store.audit(user, "k3s.acme", project, detail=detail)  # never the secret
        # stuck certificates start afresh once the pass has applied the new issuer (lbs)
        self.lbs.kick()

    # --- the MicroCloud's DNS zone for clusters (K4b-3) ---------------------------------

    async def _default_kept(
        self, project: str, row: dict[str, Any], changes: dict[str, Any]
    ) -> None:
        """Refuse a change of what Traefik's default certificate covers while apps are
        served it (HTTPS "default"): their names would no longer match (review)."""
        before = web.default_zone(row)
        after = web.default_zone({**row, **changes})
        if before == after or not before or row["state"] not in LIVE:
            return
        try:
            apps_on = await web.on_default(self.stacks.client(project))
        except Exception:  # noqa: BLE001 - an unreachable cluster: nothing to check against
            return
        if apps_on:
            raise Problem(
                f"apps use the cluster's default certificate (*.{before}): "
                f"{', '.join(apps_on)}; give them another HTTPS first"
            )

    def dns_default(self) -> dict[str, Any] | None:
        cur = self.db.execute("SELECT server, zone, alg, updated_by FROM kube_dns")
        r = cur.fetchone()
        return dict(zip([c[0] for c in cur.description], r, strict=True)) if r else None

    def set_dns_default(self, server: str, zone: str, alg: str, user: str) -> None:
        """Where clusters' DNS-01 goes by default: a DNS server and a zone, each cluster a
        subdomain of it ('' server: none)."""
        server = _dns_server(server)
        if not server:
            self.db.execute("DELETE FROM kube_dns")
            self.store.audit(user, "k3s.dns", None, detail={"server": ""})
            return
        zone = zone.strip().lower().rstrip(".")
        if not web.domain_ok(zone):
            raise Problem(f"{zone!r} isn't a zone (e.g. k3s.example.com)")
        if alg not in web.TSIG_ALGORITHMS:
            raise Problem(f"the keys' algorithm is {' or '.join(web.TSIG_ALGORITHMS)}")
        self.db.execute(
            "INSERT INTO kube_dns (id, server, zone, alg, updated_by, updated_at) "
            "VALUES (1,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET server = excluded.server, "
            "zone = excluded.zone, alg = excluded.alg, updated_by = excluded.updated_by, "
            "updated_at = excluded.updated_at",
            (server, zone, alg, user, self.clock()),
        )
        detail = {"server": server, "zone": zone, "alg": alg}
        self.store.audit(user, "k3s.dns", None, detail=detail)

    def bind_lines(self, project: str) -> str:
        """What a cluster's key needs in bind9 (K4b-3): the key, and its right to write TXT
        records under the cluster's subdomain only. It holds the secret: for cluster
        admins, who run the DNS server."""
        row = self.row(project, with_secrets=True)
        if row is None or not row["dns_shared"] or not row["dns_key_secret"]:
            raise Problem("the cluster doesn't use the MicroCloud's DNS zone")
        parent = row["dns_zone"].split(".", 1)[1]  # the zone it was made in (review)
        key = row["dns_key_name"]
        return (
            f'key "{key}." {{\n    algorithm {row["dns_key_alg"]};\n'
            f'    secret "{row["dns_key_secret"]}";\n}};\n\n'
            f'# in zone "{parent}"\'s update-policy {{ ... }};\n'
            f"grant {key}. subdomain {row['dns_zone']}. TXT;\n\n"
            f"# and remove any earlier k3s-{row['name']}-* key and its grant: a key made\n"
            "# before (another zone, a re-made cluster) must not keep its rights.\n"
        )

    def _web_again(self, project: str) -> None:
        """The web objects applied again on the next pass (the cluster's wildcard made
        again after a retry deleted it)."""
        self.lbs.state(project).web_at = 0.0
        if project in self.lbs.states:
            self.lbs.states[project].web_at = 0.0

    async def certificates(self, project: str) -> list[dict[str, Any]]:
        """The cluster's certificates, each with what it's waiting on (K4b-4)."""
        return await certs.listed(self.stacks.client(project))

    async def retry_certificate(self, project: str, ns: str, name: str, user: str) -> list[str]:
        """Start one again now, skipping cert-manager's back-off (K4b-4)."""
        gone = await certs.retry(self.stacks.client(project), ns, name)
        self._web_again(project)
        self.lbs.kick()
        detail = {"namespace": ns, "certificate": name, "removed": gone}
        self.store.audit(user, "k3s.certificate.retry", project, detail=detail)
        return gone

    async def test_dns_key(self, project: str) -> dict[str, Any]:
        """The cluster's DNS-01 key tried against its DNS server (K4b-4)."""
        row = self.row(project, with_secrets=True)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        if not web.dns_on(row):
            raise Problem("the cluster has no DNS-01 set up")
        detail = {"server": row["dns_server"], "zone": row["dns_zone"], "key": row["dns_key_name"]}
        self.store.audit(None, "k3s.dns.test", project, detail=detail)
        # from inside the cluster, where cert-manager runs: the same way to the server
        return await dnstest.test_key(
            self.stacks.client(project),
            row["dns_server"],
            row["dns_zone"],
            row["dns_key_name"],
            row["dns_key_alg"],
            row["dns_key_secret"],
        )

    async def local_pools(self) -> list[str]:
        """The LXD pools the ``local`` class can use: local drivers only (K5a)."""
        ops = self._ops()
        return sorted(n for n, d in await ops.pools() if d in LOCAL_DRIVERS)

    async def set_local_pool(self, project: str, pool: str, user: str) -> None:
        """The cluster's ``local`` StorageClass on a local LXD pool (ZFS, LVM, btrfs, dir):
        one copy of the data, on the member that runs the node (K5a). '' removes it. A
        StorageClass's pool can't change in place: another pool remakes it, and either is
        refused while claims or StatefulSets use it; a ``local`` class made otherwise is
        never touched (review)."""
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        if row["state"] not in LIVE:
            raise Problem(f"the cluster is {row['state']}: storage waits until it's ready")
        pool = pool.strip()
        if pool:
            drivers = dict(await self._ops().pools())
            if pool not in drivers:
                raise Problem(f"no LXD storage pool {pool}")
            if drivers[pool] not in LOCAL_DRIVERS:
                raise Problem(
                    f"{pool} is {drivers[pool]}, not local ({', '.join(LOCAL_DRIVERS)}): its "
                    "data is replicated already"
                )
        k = self.stacks.client(project)
        path = "/apis/storage.k8s.io/v1/storageclasses/local"
        try:
            now: dict[str, Any] | None = await k.get(path)
        except KubeError as e:
            if e.status != 404:
                raise
            now = None
        if now is not None:
            labels = (now.get("metadata") or {}).get("labels") or {}
            if labels.get("app.kubernetes.io/managed-by") != "microcloud-ui":
                raise Problem("the cluster has a StorageClass local the app didn't make")
            if (now.get("parameters") or {}).get("storagePool") != pool:
                used = await _local_users(k)
                if used:
                    raise Problem(f"the local class is in use: {', '.join(used)}")
                await k.delete(path)
                now = None
        if pool and now is None:
            await k.create("/apis/storage.k8s.io/v1/storageclasses", nodes.local_class(pool))
        self._set(project, local_pool=pool)
        self.store.audit(user, "k3s.storage", project, detail={"local_pool": pool})

    # --- the cluster's network shares (K5c part 3) -------------------------------------

    def cluster_shares(self, project: str) -> list[dict[str, Any]]:
        """Its shares as the page shows them: never the password."""
        cur = self.db.execute(
            "SELECT * FROM kube_shares WHERE project = ? ORDER BY name", (project,)
        )
        cols = [c[0] for c in cur.description]
        out = []
        for r in cur.fetchall():
            d = dict(zip(cols, r, strict=True))
            d["read_only"] = bool(d["read_only"])
            d["password_set"] = bool(d.pop("password"))
            d["source"] = shares.source(self._share_of(d))
            d.pop("project")
            out.append(d)
        return out

    @staticmethod
    def _share_of(d: dict[str, Any]) -> shares.Share:
        return shares.Share(
            name=d["name"],
            kind=d["kind"],
            server=d["server"],
            path=d["path"],
            read_only=bool(d["read_only"]),
            nfs_version=d["nfs_version"],
            uid=int(d["uid"]),
            gid=int(d["gid"]),
        )

    def cluster_share(
        self, project: str, name: str
    ) -> tuple[shares.Share, tuple[str, str, str] | None] | None:
        """The share and its SMB account (None for NFS), or None if there's none."""
        cur = self.db.execute(
            "SELECT * FROM kube_shares WHERE project = ? AND name = ?", (project, name)
        )
        r = cur.fetchone()
        if r is None:
            return None
        d = dict(zip([c[0] for c in cur.description], r, strict=True))
        creds = (d["username"], d["password"], d["domain"]) if d["kind"] == "smb" else None
        return self._share_of(d), creds

    def _cluster_of(self, project: str) -> None:
        if self.row(project) is None:
            raise StackProblem(f"project {project} has no cluster", 404)

    def add_cluster_share(
        self,
        project: str,
        share: shares.Share,
        credentials: tuple[str, str, str] | None,
        user: str,
    ) -> None:
        """A share the cluster's stacks can use; nothing is mounted until one does."""
        self._cluster_of(project)
        shares.check(share)
        if share.kind == "smb":
            if credentials is None:
                raise ValueError("an SMB share needs a username and password")
            shares.check_credentials(*credentials)
        username, password, domain = (
            credentials
            if share.kind == "smb" and credentials
            else (
                "",
                "",
                "",
            )
        )
        now = self.clock()
        try:
            self.db.execute(
                "INSERT INTO kube_shares (project, name, kind, server, path, read_only, "
                "nfs_version, uid, gid, username, password, domain, created_by, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    project,
                    share.name,
                    share.kind,
                    share.server,
                    share.path,
                    int(share.read_only),
                    share.nfs_version,
                    share.uid,
                    share.gid,
                    username,
                    password,
                    domain,
                    user,
                    now,
                    now,
                ),
            )
        except sqlite3.IntegrityError as e:
            raise StackProblem(f"the cluster has a share {share.name} already") from e
        detail = {"share": share.name, "kind": share.kind, "source": shares.source(share)}
        self.store.audit(user, "k3s.share.add", project, detail=detail)

    async def set_cluster_share_credentials(
        self, project: str, name: str, credentials: tuple[str, str, str], user: str
    ) -> list[str]:
        """An SMB share's new account, saved and given to every stack's copy (used the
        next time each is mounted). Returns the stacks it couldn't reach, if any (the
        account is saved: setting it again tries them again)."""
        got = self.cluster_share(project, name)
        if got is None:
            raise StackProblem(f"the cluster has no share {name}", 404)
        if got[0].kind != "smb":
            raise StackProblem(f"{name} is NFS: it has no account")
        shares.check_credentials(*credentials)
        self.db.execute(
            "UPDATE kube_shares SET username = ?, password = ?, domain = ?, updated_at = ? "
            "WHERE project = ? AND name = ?",
            (*credentials, self.clock(), project, name),
        )
        self.store.audit(user, "k3s.share.credentials", project, detail={"share": name})
        try:
            copies = await self.stacks.cluster_share_claims(project, name)
        except (StackProblem, KubeError) as e:  # saved: said, not an error (review)
            log.warning("k3s share %s in %s: %s", name, project, e)
            return ["every stack"]
        missed = []
        for stack, claim in copies:
            try:
                await self.stacks.set_share_credentials(project, stack, claim, credentials, user)
            except (StackProblem, KubeError) as e:
                log.warning("k3s share %s in %s/%s: %s", name, project, stack, e)
                missed.append(stack)
        return missed

    async def delete_cluster_share(self, project: str, name: str, user: str) -> None:
        """Only once no stack has a claim of it (the data on the server is never touched)."""
        if self.cluster_share(project, name) is None:
            raise StackProblem(f"the cluster has no share {name}", 404)
        used = await self.stacks.cluster_share_claims(project, name)
        if used:
            raise StackProblem(
                f"{name} is in {', '.join(s for s, _ in used)}: remove it from "
                f"{'that stack' if len(used) == 1 else 'those stacks'} first (Volumes page)"
            )
        self.db.execute("DELETE FROM kube_shares WHERE project = ? AND name = ?", (project, name))
        self.store.audit(user, "k3s.share.delete", project, detail={"share": name})

    async def use_cluster_share(self, project: str, stack: str, name: str, user: str) -> bool:
        """The cluster's share as the stack's claim of the same name (the stack made if
        new); False if the stack has it already."""
        got = self.cluster_share(project, name)
        if got is None:
            raise StackProblem(f"the cluster has no share {name}", 404)
        share, creds = got
        return await self.stacks.add_share(project, stack, share, creds, user, origin=name)

    async def ca_certificate(self, project: str) -> str:
        return await web.ca_certificate(self.stacks.client(project))

    async def _network(
        self, ops: Ops, project: str, name: str, cache: dict[str, Any]
    ) -> addresses.Network | None:
        """The OVN network ``name`` as seen from ``project`` (K4c); None if it isn't one."""
        if "ovn" not in cache:
            cache["ovn"] = await ops.ovn_networks()
        home = await ops.network_home(project)
        for p, n, config in cache["ovn"]:
            if (p, n) == (home, name):
                try:
                    return addresses.Network.of(n, p, config)
                except ValueError:
                    return None
        return None

    def _network_pools(
        self, net: addresses.Network, use: str, project: str
    ) -> list[dict[str, Any]]:
        pools = [p for p in self.pools(network=(net.project, net.name)) if p["use"] == use]
        return [p for p in pools if p["project"] == project] + [
            p for p in pools if not p["project"]
        ]

    async def _from_network(
        self,
        ops: Ops,
        project: str,
        network: str,
        use: str,
        skip: Iterable[str],
        cache: dict[str, Any],
    ) -> tuple[str | None, str]:
        """The first free address of the network's own pools for ``use`` (K4c), only on a
        routed network: on a NAT'd one it would be reachable from inside it only."""
        net = await self._network(ops, project, network, cache)
        if net is None:
            return None, ""
        pools = self._network_pools(net, use, project)
        if not pools:
            return None, ""
        if net.nat:
            return None, f" ({network}'s own pools aren't used: it's NAT'd, ipv4.nat)"
        used = await ops.network_used(network) + [ipaddress.IPv4Network(s) for s in skip]
        others = [(addresses.address(p["first"]), addresses.address(p["last"])) for p in pools]
        unfit = 0
        for lo, hi in others:
            try:
                addresses.check_network_pool(net, lo, hi, [o for o in others if o != (lo, hi)])
            except ValueError:
                unfit += 1  # the network changed since: shown on the page
                continue
            got = addresses.pick(lo, hi, used)
            if got:
                return got, ""
        if unfit:
            return None, (
                f" ({unfit} of {network}'s own {use} pools no longer fit it: see the "
                "Kubernetes page)"
            )
        return None, f" ({network}'s own {use} pools have no free address)"

    async def networks(self) -> list[dict[str, Any]]:
        """Each OVN network with its pools and their next free addresses (K4c)."""
        ops = self._ops()
        out = []
        for project, name, config in await ops.ovn_networks():
            item: dict[str, Any] = {"project": project, "name": name, "error": "", "pools": []}
            try:
                net = addresses.Network.of(name, project, config)
            except ValueError as e:
                item["error"] = f"its IPv4 settings can't be read: {e}"
                out.append(item)
                continue
            item.update(
                subnet=str(net.subnet or ""),
                router=str(net.router or ""),
                nat=net.nat,
                dhcp=net.dhcp,
                dhcp_ranges=config.get("ipv4.dhcp.ranges", ""),
                uplink=config.get("network", ""),
                suggest=addresses.suggest(net),
            )
            pools = self.pools(network=(project, name))
            used = await ops.network_used(name) if pools else []
            for p in pools:
                lo, hi = addresses.address(p["first"]), addresses.address(p["last"])
                others = [
                    (addresses.address(o["first"]), addresses.address(o["last"]))
                    for o in pools
                    if o["id"] != p["id"]
                ]
                try:
                    addresses.check_network_pool(net, lo, hi, others)
                    error, nxt = "", addresses.pick(lo, hi, used)
                except ValueError as e:
                    error, nxt = str(e), None
                item["pools"].append({**p, "next": nxt, "error": error})
            out.append(item)
        live = {(o["project"], o["name"]) for o in out}
        gone = sorted(
            {(p["net_project"], p["network"]) for p in self.pools(every=True) if p["network"]}
            - live
        )
        for project, name in gone:  # their pools can still be deleted (review)
            pools = self.pools(network=(project, name))
            out.append(
                {
                    "project": project,
                    "name": name,
                    "error": "this network is gone",
                    "missing": True,
                    "pools": [{**p, "next": None, "error": ""} for p in pools],
                }
            )
        return out

    async def add_network_pool(
        self, net_project: str, network: str, text: str, use: str, project: str, user: str
    ) -> dict[str, Any]:
        ops = self._ops()
        if use not in USES:
            raise Problem(f"a pool is for {' or '.join(USES)}")
        found = [
            (p, n, c) for p, n, c in await ops.ovn_networks() if (p, n) == (net_project, network)
        ]
        if not found:
            raise Problem(f"no OVN network {network} in project {net_project}")
        try:
            net = addresses.Network.of(*found[0])
        except ValueError as e:
            raise Problem(f"{network}'s IPv4 settings can't be read: {e}") from e
        if project:
            try:
                home = await ops.network_home(project)
            except LXDError as e:
                raise Problem(f"no project {project}") from e
            if home != net_project:  # its clusters can't be on this network (review)
                raise Problem(
                    f"project {project}'s clusters can't use {network}: their networks are {home}'s"
                )
        others = [
            (addresses.address(p["first"]), addresses.address(p["last"]))
            for p in self.pools(network=(net_project, network))
        ]
        try:
            lo, hi = addresses.parse_network_pool(net, text)
            addresses.check_network_pool(net, lo, hi, others)
        except ValueError as e:
            raise Problem(str(e)) from e
        cur = self.db.execute(
            "INSERT INTO kube_pools (uplink, first, last, use, project, created_by, "
            "created_at, network, net_project) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                found[0][2].get("network", ""),
                str(lo),
                str(hi),
                use,
                project,
                user,
                self.clock(),
                network,
                net_project,
            ),
        )
        detail = {
            "network": f"{net_project}/{network}",
            "pool": f"{lo}-{hi}",
            "use": use,
            "project": project,
        }
        self.store.audit(user, "k3s.pool.add", project or None, detail=detail)
        return {"id": cur.lastrowid, **detail}

    async def in_pool(self, project: str, network: str, use: str, address: str) -> str:
        """'' if ``address`` is in one of ``use``'s pools the project may take from on the
        network's uplink; else why not. An asked-for address stays inside what cluster
        admins set aside (K4a)."""
        try:
            wanted = addresses.address(address)
        except ValueError:
            return f"{address!r} isn't an IPv4 address"
        net = await self._network(self._ops(), project, network, {})
        if net is not None and not net.nat:
            pools = self._network_pools(net, use, project)
            spans = [(addresses.address(p["first"]), addresses.address(p["last"])) for p in pools]
            for lo, hi in spans:
                if lo <= wanted <= hi:
                    try:  # still fits the network (its DHCP ranges may have grown, review)
                        addresses.check_network_pool(
                            net, lo, hi, [o for o in spans if o != (lo, hi)]
                        )
                    except ValueError as e:
                        return f"{address}'s pool no longer fits {network}: {e}"
                    return ""
        uplink = await self._ops().uplink_of(project, network)
        for p in self.pools(uplink):
            if p["use"] != use or p["project"] not in ("", project):
                continue
            if addresses.address(p["first"]) <= wanted <= addresses.address(p["last"]):
                return ""
        return f"{address} isn't in a {use} pool of uplink {uplink} for this project"

    async def _run(
        self, ops: Ops, project: str, node: str, script: str, what: str, timeout: float = 900
    ) -> str:
        rc, out, err = await ops.exec(project, node, script, timeout)
        if rc != 0:
            tail = (err or out).strip()[-600:]
            raise Problem(f"{what} on {node} failed (exit {rc}): {tail}")
        return out

    async def _kube_nodes(
        self, ops: Ops, project: str, node: str, timeout: float = 120
    ) -> dict[str, dict[str, str]]:
        rc, out, _ = await ops.exec(project, node, "k3s kubectl get nodes -o json", timeout)
        if rc != 0:
            return {}
        try:
            return nodes.ready_nodes(out)
        except (ValueError, KeyError, AttributeError, TypeError):  # odd JSON: not Ready
            return {}

    async def _ours(self, ops: Ops, project: str, row: dict[str, Any]) -> list[dict[str, Any]]:
        """The cluster's node VMs: the names it made, still tagged as its."""
        return [i for i in await ops.nodes(project, row["name"]) if i["name"] in row["node_names"]]

    async def _volumes(self, ops: Ops, project: str, row: dict[str, Any]) -> set[str] | None:
        """The LXD volumes of the cluster's PersistentVolumes (the driver names a PV
        pvc-<uuid>'s volume csi-<uuid without dashes>), or None if the cluster can't say."""
        running = [
            i["name"] for i in await self._ours(ops, project, row) if i.get("status") == "Running"
        ]
        out = None
        for node in running:  # any one that answers (D102 review)
            try:
                rc, text, _ = await ops.exec(project, node, "k3s kubectl get pv -o json", 60)
            except LXDError:  # its agent not up (a cluster that failed early)
                continue
            if rc == 0:
                out = text
                break
        if out is None:
            return None
        try:
            items = json.loads(out).get("items", [])
            return {
                "csi-" + str(pv["metadata"]["name"]).removeprefix("pvc-").replace("-", "")
                for pv in items
                if (pv.get("spec", {}).get("csi") or {}).get("driver") == "lxd.csi.canonical.com"
            }
        except (ValueError, KeyError, AttributeError, TypeError):
            return None

    async def _wait_ready(
        self, ops: Ops, project: str, via: str, names: list[str], version: str = ""
    ) -> None:
        end = self.clock() + self.deadlines["ready"]
        while True:
            seen = await self._kube_nodes(ops, project, via)
            waiting = [
                n
                for n in names
                if seen.get(n, {}).get("ready") != "yes"
                or (version and seen.get(n, {}).get("version") != version)
            ]
            if not waiting:
                return
            if self.clock() > end:
                on = f" on {version}" if version else ""
                raise Problem(f"not Ready{on} in time: {', '.join(waiting)}")
            await asyncio.sleep(self.poll)

    async def _wait_csi(self, ops: Ops, project: str, via: str) -> bool:
        end = self.clock() + self.deadlines["csi"]
        while True:
            rc, out, _ = await ops.exec(
                project, via, "k3s kubectl -n lxd-csi get pods -o json", 120
            )
            if rc == 0:
                try:
                    pods = json.loads(out).get("items", [])
                except ValueError:
                    pods = []
                if pods and all(p.get("status", {}).get("phase") == "Running" for p in pods):
                    return True
            if self.clock() > end:
                return False
            await asyncio.sleep(self.poll)

    # --- removing one -----------------------------------------------------------------

    async def delete(self, project: str, keep_volumes: bool, user: str) -> None:
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        if (
            row["state"] in ("creating", "deleting", "upgrading", "growing", "restoring")
            and project in self.tasks
            and not self.tasks[project].done()
        ):
            raise Problem(f"the cluster is {row['state']}: wait for it to finish")
        self._set(project, state="deleting", step="starting", error="")
        self._updates.pop(project, None)  # a cluster made again starts afresh (review)
        if (t := self._updating.pop(project, None)) is not None:
            t.cancel()
        self.store.audit(
            user, "k3s.delete", project, detail={"name": row["name"], "keep_volumes": keep_volumes}
        )
        self._start(project, self._remove(project, keep_volumes), "delete")

    async def _remove(self, project: str, keep_volumes: bool) -> None:
        ops = self._ops()
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")

        def step(text: str) -> None:
            self._set(project, step=text)

        theirs: set[str] | None = set()
        if not keep_volumes:
            # only its own PersistentVolumes' volumes, asked before its nodes go: never
            # every csi-* in the project, which may hold a kept one (D102 review)
            step("listing the cluster's volumes")
            theirs = await self._volumes(ops, project, row)
        step("removing its Services' load balancers")
        await self.lbs.remove_all(ops, project, row["network"])
        if row["lb_address"]:  # only one it made (or was making)
            step("removing the API's load balancer")
            await ops.delete_lb(project, row["network"], row["lb_address"])
        step("deleting the node VMs")
        for inst in await self._ours(ops, project, row):
            await ops.delete_vm(project, inst["name"])
        step("removing the CSI driver's identity")
        await ops.delete_csi_identity(project)
        if theirs is None:
            log.warning("k3s in %s: volumes kept, the cluster couldn't list them", project)
            self.store.audit(None, "k3s.volumes-kept", project, detail={"why": "not listed"})
        elif theirs:
            step("deleting the cluster's volumes")
            for pool, vol, member in await ops.csi_volumes(project):
                if vol in theirs:
                    await ops.delete_volume(project, pool, vol, member)
        if row["lowlevel_set"]:
            step("putting the project's low-level setting back")
            await ops.set_project_key(project, LOWLEVEL, None)
        # its shares first: a crash between leaves none for a new cluster to inherit (review)
        self.db.execute("DELETE FROM kube_shares WHERE project = ?", (project,))
        self.db.execute("DELETE FROM kube_kubeconfigs WHERE project = ?", (project,))
        self.db.execute("DELETE FROM kube_clusters WHERE project = ?", (project,))
        self._status.pop(project, None)
        await self.stacks.forget(project)  # its API client goes too
        self._drop_claims(project)  # its claims no longer named or alerted on (review)

    # --- adding and removing nodes (K5g) ------------------------------------------------

    async def add_nodes(self, project: str, kind: str, user: str) -> None:
        """A worker (a k3s agent), or servers to make three (high availability; two
        would be worse than one for etcd's quorum). Made in the background."""
        ops = self._ops()
        if kind not in ("agent", "servers"):
            raise Problem("add a worker, or servers to make three")
        if self.row(project) is None:
            raise Problem(f"project {project} has no cluster")
        members = await ops.members()
        # read again after the await: the checks hold when the job starts (review)
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        names = row["node_names"]
        n_servers = len(servers(row))
        add = 1 if kind == "agent" else 3 - n_servers
        if kind == "servers" and add <= 0:
            raise Problem("high availability is three servers: this cluster has them already")
        if len(names) + add > MAX_NODES:
            raise Problem(f"a cluster here has at most {MAX_NODES} nodes")
        if kind == "servers" and members and len(members) < 3:
            raise Problem(
                f"high availability needs three cluster members online; {len(members)} are"
            )
        if row["state"] != "ready" or project in self._busy():
            raise Problem("the cluster is busy: add nodes when it's ready")
        taken = {_index(row["name"], n) for n in names}
        new: list[str] = []
        i = 1
        while len(new) < add:
            if i not in taken:
                new.append(nodes.node_name(row["name"], i))
            i += 1
        agents = [*row["agent_names"], *new] if kind == "agent" else row["agent_names"]
        # recorded first: a node half made is still the cluster's (deleted with it); the
        # server count only once they've joined
        self._set(
            project,
            state="growing",
            step="starting",
            error="",
            note="",
            node_names=",".join([*names, *new]),
            agent_names=",".join(agents),
        )
        self.store.audit(user, "k3s.nodes.add", project, detail={"kind": kind, "nodes": new})
        self._start(project, self._grow(project, new, kind == "agent", members), "add nodes")

    async def _grow(self, project: str, new: list[str], agent: bool, members: list[str]) -> None:
        ops = self._ops()
        row = self.row(project, with_secrets=True)
        if row is None:
            raise Problem(f"project {project} has no cluster")

        def step(text: str) -> None:
            self._set(project, step=text)

        made: list[str] = []
        joined: list[str] = []
        before = [n for n in servers(row) if n not in new]  # its servers until now
        try:
            size = nodes.Size(row["cpu"], row["memory_gib"], row["disk_gib"])
            ours = await self._ours(ops, project, row)
            where = {str(i["name"]): str(i.get("location") or "") for i in ours}
            # servers on members without one (etcd's three apart; review), workers on
            # the members with the fewest of its nodes
            olds = servers(row) if not agent else list(where)  # new ones left out below
            placed = [where.get(n, "") for n in olds if n not in new]
            first = servers(row)[0]
            for n in new:
                step(f"making {n}")
                target = None
                if members:
                    target = min(members, key=lambda m: (placed.count(m), members.index(m)))
                    if not agent and target in placed:
                        raise Problem("three servers need three members without one: there aren't")
                    placed.append(target)
                i = _index(row["name"], n)
                body = nodes.vm(row["name"], i, size, row["pool"], row["network"])
                await ops.create_vm(project, body, target)
                made.append(n)
            step("waiting for the VMs to boot")
            await _all(ops.wait_agent(project, n) for n in new)
            addrs: dict[str, str] = {}
            for n in [*servers(row), *new]:
                a = await ops.address(project, n)
                if not a:
                    raise Problem(f"{n} has no IPv4 address")
                addrs[n] = a
            if row["dns"]:
                step("setting the nodes' DNS")
                for n in new:
                    await self._run(ops, project, n, nodes.dns_script(row["dns"]), "setting DNS")
            sans = [a for a in [row["api_address"], *addrs.values()] if a]
            for n in new:
                step(f"installing k3s {row['version']} on {n}")
                await self._run(ops, project, n, "mkdir -p /etc/rancher/k3s", "preparing k3s")
                config = (
                    nodes.agent_config(
                        n,
                        row["agent_token"] or row["token"],
                        addrs[first],
                        own_dns=bool(row["dns"]),
                    )
                    if agent
                    else nodes.server_config(
                        n,
                        row["token"],
                        sans,
                        addrs[first],
                        own_dns=bool(row["dns"]),
                        agent_token=row["agent_token"],
                    )
                )
                await ops.push(project, n, nodes.CONFIG_FILE, config, "0600")
                await self._run(
                    ops,
                    project,
                    n,
                    nodes.install_script(row["version"], agent=agent),
                    "installing k3s",
                    1200,
                )
                step(f"waiting for {n} to be Ready")
                await self._wait_ready(ops, project, first, [n])  # asked of a server
                joined.append(n)
                if not agent:
                    self._set(project, nodes=len(before) + len(joined))
            if not agent and row["lb_address"]:
                step("putting the new servers behind the API's load balancer")
                await ops.lb_add_backends(
                    project,
                    row["network"],
                    row["lb_address"],
                    API_PORT,
                    {n: addrs[n] for n in new},
                )
                await self._lb_all(ops, project, self.row(project) or row)
            what = "worker" if agent else "servers"
            self._set(project, state="ready", step="", note=f"Added {what} {', '.join(new)}.")
            await self._lbs_now(project)  # Services' addresses: the new nodes too
        except Exception as e:  # noqa: BLE001 - the cluster still works: said on it
            if not isinstance(e, (Problem, LXDError)):
                log.exception("k3s adding nodes in %s", project)
            # a node whose VM was never made isn't the cluster's (nothing could remove it)
            gone = [n for n in new if n not in made]
            now = self.row(project) or row
            keep = [n for n in now["node_names"] if n not in gone]
            if agent:
                fix = "remove the worker and add it again"
            elif len(before) + len(joined) == 2:
                fix = (
                    "two servers are less safe than one (either lost stops it): add the third "
                    "(Make it highly available) once the cause is fixed"
                )
            else:
                fix = "add them again (Make it highly available) once the cause is fixed"
            # servers that never joined go (their VMs too): they'd block upgrades
            if not agent:
                for n in [n for n in made if n not in joined]:
                    with contextlib.suppress(LXDError):
                        await ops.delete_vm(project, n)
                    keep.remove(n)
            self._set(
                project,
                state="ready",
                step="",
                node_names=",".join(keep),
                agent_names=",".join(n for n in now["agent_names"] if n in keep),
                error=f"adding {', '.join(new)} failed: {e}. The rest of the cluster works; {fix}",
            )
        finally:
            self._status.pop(project, None)

    async def remove_node(self, project: str, node: str, user: str) -> None:
        """A worker drained, taken out of Kubernetes and its VM deleted. Servers stay
        (etcd's membership is k3s's to change: by hand)."""
        self._ops()  # LXD configured
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        if node not in row["agent_names"]:
            raise Problem(f"{node} isn't one of the cluster's workers (servers stay)")
        if row["state"] != "ready" or project in self._busy():
            raise Problem("the cluster is busy: remove it when it's ready")
        self._set(project, state="growing", step=f"removing {node}", error="", note="")
        self.store.audit(user, "k3s.nodes.remove", project, detail={"node": node})
        self._start(project, self._shrink(project, node), "remove a node")

    async def _shrink(self, project: str, node: str) -> None:
        ops = self._ops()
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")

        def step(text: str) -> None:
            self._set(project, step=text)

        cordoned = False
        try:
            ours = {str(i["name"]): i for i in await self._ours(ops, project, row)}
            via = await self._server_up(row, ours)
            known = await self._kube_nodes(ops, project, via) if via else {}
            if known.get(node, {}).get("ready") == "yes":  # drained only if it can be
                step(f"draining {node}")
                cordoned = True
                await self._run(ops, project, via, nodes.drain_script(node), f"draining {node}")
                await self._lbs_now(project)  # out of Services' addresses before it goes
            if via:
                step(f"taking {node} out of Kubernetes")
                await self._run(
                    ops, project, via, nodes.delete_node_script(node), f"removing {node}"
                )
            if node in ours:  # a VM never made, or gone already: nothing to delete
                step(f"deleting {node}'s VM")
                await ops.delete_vm(project, node)
            now = self.row(project) or row
            self._set(
                project,
                state="ready",
                step="",
                note=f"Removed worker {node}.",
                node_names=",".join(n for n in now["node_names"] if n != node),
                agent_names=",".join(n for n in now["agent_names"] if n != node),
            )
            await self._lbs_now(project)
        except Exception as e:  # noqa: BLE001 - the cluster still works: said on it
            if not isinstance(e, (Problem, LXDError)):
                log.exception("k3s removing %s in %s", node, project)
            left = ""
            if cordoned:  # put back, as an upgrade does (review)
                with contextlib.suppress(Exception):
                    await self._uncordon(ops, project, node, via=servers(row)[0])
                left = f" {node} is schedulable again."
            self._set(project, state="ready", step="", error=f"removing {node} failed: {e}.{left}")
        finally:
            self._status.pop(project, None)

    async def _server_up(self, row: dict[str, Any], ours: dict[str, dict[str, Any]]) -> str:
        """A running server to ask kubectl of (a worker has no kubeconfig); "" none."""
        for n in servers(row):
            if (ours.get(n) or {}).get("status") == "Running":
                return n
        return ""

    # --- upgrading one ----------------------------------------------------------------

    def _stale(self) -> bool:
        at = self._channels["at"]
        return self.http is not None and (at is None or time.monotonic() - at > 3600)

    def cached_channels(self) -> dict[str, str]:
        data = dict(self._channels["data"]) or {"stable": nodes.DEFAULT_VERSION}
        return {k: v for k, v in data.items() if _usable(v)}

    async def channels(self) -> dict[str, str]:
        """k3s's release channels (stable, latest, one per minor): asked hourly, one ask
        at a time; on a failure or an empty answer, again in five minutes, the last
        answer (or the default) meanwhile."""
        if self._stale():
            async with self._channels_lock:
                if self._stale():
                    await self._fetch_channels()
        return self.cached_channels()

    async def _fetch_channels(self) -> None:
        c = self._channels
        try:
            r = await self.http.get(CHANNELS_URL, timeout=10)
            if r.status_code != 200:
                raise ValueError(f"HTTP {r.status_code}")
            data = {
                ch["name"]: ch["latest"]
                for ch in r.json().get("data", [])
                if isinstance(ch, dict) and nodes.VERSION.match(str(ch.get("latest", "")))
            }
            if not data:
                raise ValueError("no releases")
            c.update(at=time.monotonic(), data=data)
        except (httpx.HTTPError, ValueError, AttributeError) as e:
            log.info("k3s release channels: %s", e)
            c["at"] = time.monotonic() - 3300

    def _offers(self, row: dict[str, Any], releases: dict[str, str]) -> list[str]:
        """What ``row``'s cluster may go to: after a partial upgrade, only its target."""
        if row["state"] != "ready":
            return []
        if row["upgrade_to"]:
            return [row["upgrade_to"]]
        return nodes.upgrades(row["version"], releases.values())

    async def upgrade(self, project: str, version: str, user: str) -> None:
        ops = self._ops()
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        releases = await self.channels()
        # the newest a node runs: never below it (D102 review)
        names = row["node_names"]
        seen = await self._kube_nodes(ops, project, names[0], timeout=20) if names else {}
        # no await from here to the start: the checks hold when the job starts (review)
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        if row["state"] != "ready" or project in self._busy():
            raise Problem("the cluster is busy: upgrade it when it's ready")
        offered = self._offers(row, releases)
        if version not in offered:
            raise Problem(
                f"{version} isn't an upgrade for {row['version']}: "
                f"{', '.join(offered) or 'none available'} (one minor at a time)"
            )
        for n, info in seen.items():
            if _key(info.get("version", "")) > nodes.version_key(version):
                raise Problem(f"{n} runs {info['version']} already: it can't go back")
        self._set(
            project,
            state="upgrading",
            step="starting the upgrade",
            error="",
            note="",
            upgrade_to=version,
        )
        self._status.pop(project, None)
        self.store.audit(
            user, "k3s.upgrade", project, detail={"from": row["version"], "to": version}
        )
        self._start(project, self._upgrade(project, version), "upgrade")

    def _busy(self) -> set[str]:
        """Projects with a job running, or a snapshot being taken (a restore or upgrade
        stopping k3s would break it: K5l review)."""
        return {p for p, t in self.tasks.items() if not t.done()} | self._snapping

    async def _upgrade(self, project: str, version: str) -> None:
        """Snapshot, then each node in turn: drain (with others to take its pods), the new
        binary, Ready on the new version, uncordon. Stops at the first node that doesn't
        come back, saying which; the cluster stays ready either way, with no node left
        cordoned that the app can uncordon."""
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        # servers first, then workers (Kubernetes' version skew: agents never ahead)
        names = [*servers(row), *row["agent_names"]]
        many = len(names) > 1

        def step(text: str) -> None:
            self._set(project, step=text)

        current, snapshot, lb_ok = "", "", True
        try:
            ops = self._ops()
            step(f"taking an etcd snapshot ({nodes.snapshot_name(version)})")
            out = await self._run(
                ops, project, names[0], nodes.snapshot_script(version), "the etcd snapshot"
            )
            snapshot = out.strip().splitlines()[-1] if out.strip() else nodes.snapshot_name(version)
            seen = await self._kube_nodes(ops, project, names[0])
            for n in names:
                now = seen.get(n, {}).get("version", "")
                via = n if n not in row["agent_names"] else servers(row)[0]
                if now == version:  # done by an earlier upgrade, maybe left cordoned
                    if many:
                        await self._uncordon(ops, project, n, via=via)
                    continue
                if _key(now) > nodes.version_key(version):
                    raise Problem(f"{n} runs {now}: it can't go back to {version}")
                current = n
                drained = out_of_lb = False
                try:
                    others_up = [m for m in servers(row) if m != n]
                    if many and row["lb_address"] and n not in row["agent_names"] and others_up:
                        # the API's load balancer has no health checks: it would send
                        # requests to the restarting node (live: 6 s of refusals)
                        step(f"taking {n} out of the API's load balancer")
                        out_of_lb = True
                        others = [m for m in servers(row) if m != n]
                        await ops.lb_targets(
                            project, row["network"], row["lb_address"], API_PORT, others
                        )
                    if many:
                        step(f"draining {n}")
                        drained = True
                        await self._run(ops, project, via, nodes.drain_script(n), f"draining {n}")
                        await self._lbs_now(project)  # cordoned: out of Services' too
                    step(f"upgrading {n} to {version}")
                    await self._run(
                        ops,
                        project,
                        n,
                        nodes.install_script(version, upgrade=True, agent=n in row["agent_names"]),
                        f"upgrading k3s on {n}",
                        1200,
                    )
                    step(f"waiting for {n} to be Ready on {version}")
                    await self._wait_ready(ops, project, via, [n], version=version)
                finally:
                    if drained:  # uncordoned whatever happened (D102 review)
                        await self._uncordon(ops, project, n, via=via)
                        await self._lbs_now(project)
                    if out_of_lb:  # and back in the load balancer
                        await self._lb_all(ops, project, row)
            if many and row["lb_address"]:  # one a restart cut short left out, too
                lb_ok = await self._lb_all(ops, project, row)
        except Exception as e:
            if not isinstance(e, (Problem, LXDError)):
                log.exception("k3s upgrade in %s", project)
            log.warning("k3s upgrade in %s stopped at %s: %s", project, current or "-", e)
            if not snapshot:
                error = f"the etcd snapshot before the upgrade to {version} failed: {e}. "
                error += "Nothing was changed"
                self._set(project, state="ready", step="", error=error, upgrade_to="")
                return
            self._set(
                project,
                state="ready",
                step="",
                error=f"the upgrade to {version} stopped at {current or 'the start'}: {e}. "
                f"Nodes before it run {version}, the rest {row['version']}: upgrade to "
                f"{version} again to carry on. The etcd snapshot from before is {snapshot} "
                f"on {names[0]}",
            )
            return
        finally:
            self._status.pop(project, None)
        self._set(
            project,
            version=version,
            state="ready",
            step="",
            upgrade_to="",
            note=f"Upgraded to {version}. The etcd snapshot from before is {snapshot} on "
            f"{names[0]} (/var/lib/rancher/k3s/server/db/snapshots)."
            + (
                ""
                if lb_ok
                else " The API's load balancer couldn't be set back to every node: check "
                "its port 6443 on the Networks page."
            ),
        )

    # --- etcd snapshots and restoring one (K5l) -----------------------------------------

    def _first(self, project: str, *, ready: bool = True) -> tuple[dict[str, Any], str]:
        """The cluster and its first server, where snapshots are listed, taken and
        restored: its config starts etcd (``cluster-init``), the others join it."""
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        if ready and (row["state"] != "ready" or project in self._busy()):
            raise Problem(f"the cluster is {row['state']}: wait for it to be ready")
        first = servers(row)[:1]
        if not first:
            raise Problem("the cluster has no servers")
        return row, first[0]

    async def snapshots(self, project: str) -> dict[str, Any]:
        """The etcd snapshots on the first server, newest first (from its disk: a
        cluster that needs restoring may not answer)."""
        row, first = self._first(project, ready=False)
        if row["state"] not in ("ready", "restoring"):
            return {"node": first, "snapshots": []}
        out = await self._run(
            self._ops(), project, first, nodes.list_snapshots_script(), "listing snapshots", 60
        )
        return {"node": first, "snapshots": nodes.parse_snapshots(out)}

    async def take_snapshot(self, project: str, user: str) -> str:
        """An etcd snapshot now, on the first server; its file's name."""
        _, first = self._first(project)
        self._snapping.add(project)
        try:
            out = await self._run(
                self._ops(), project, first, nodes.save_snapshot_script(), "the etcd snapshot", 300
            )
        finally:
            self._snapping.discard(project)
        name = out.strip().splitlines()[-1] if out.strip() else nodes.MANUAL_SNAPSHOT
        self.store.audit(user, "k3s.snapshot", project, detail={"snapshot": name})
        return name

    async def restore(self, project: str, snapshot: str, user: str) -> None:
        """Put the cluster back as ``snapshot`` had it (in the background)."""
        _, first = self._first(project)
        have = await self.snapshots(project)
        if snapshot not in {s["name"] for s in have["snapshots"]}:
            raise Problem(f"{first} has no snapshot {snapshot}")
        row, _ = self._first(project)  # no await from here to the start (review)
        self._set(project, state="restoring", step="starting the restore", error="", note="")
        self._status.pop(project, None)
        self.store.audit(user, "k3s.restore", project, detail={"snapshot": snapshot, "node": first})
        self._start(project, self._restore(project, snapshot), "restore")

    async def _restore(self, project: str, snapshot: str) -> None:
        """k3s's way for embedded etcd: k3s stopped on every server; on the first, etcd
        reset to one member from the snapshot and k3s started; on the others, their old
        etcd data moved aside and k3s started, so they join it again, one at a time.
        Then the workers restarted (their kubelets register again), stray nodes of the
        cluster's naming removed, and the kubeconfig accounts put back as the app has
        them (review)."""
        row = self.row(project)
        if row is None:
            return
        srv = servers(row)
        first, others = srv[0], srv[1:]
        workers = list(row["agent_names"])

        def step(text: str) -> None:
            self._set(project, step=text)

        ops = self._ops()
        late: list[str] = []
        try:
            for n in srv:
                step(f"stopping k3s on {n}")
                await self._run(ops, project, n, nodes.STOP, "stopping k3s", 300)
            step(f"restoring {snapshot} on {first}")
            await self._run(ops, project, first, nodes.reset_script(snapshot), "the restore", 1200)
            step(f"waiting for k3s on {first}")
            await self._wait_active(ops, project, first)
            await self._wait_ready(ops, project, first, [first])
            # kubeconfig accounts as the app has them now, as soon as the API answers: one
            # revoked since (or a person's whose user was made again) comes back with its
            # old UID, and its old tokens would work again; roles changed since bound
            # again now (review)
            step("checking the kubeconfig accounts")
            self._restore_api.add(project)
            try:
                dropped = await self._reconcile_accounts(project)
                await self._check_access(project)
            finally:
                self._restore_api.discard(project)
            self._access_at[project] = self.clock()
            # the snapshot's node passwords: a node made again since under the same name
            # (a worker removed and added) has a new one, and k3s would refuse it (review)
            if others or workers:
                await self._run(
                    ops,
                    project,
                    first,
                    nodes.forget_passwords_script([*others, *workers]),
                    "the nodes' passwords",
                )
            for n in others:  # one at a time: etcd adds one member at a time (review)
                step(f"{n} joining again")
                await self._run(ops, project, n, nodes.rejoin_script(), f"{n} joining", 300)
                # its Ready may be the snapshot's: k3s active (notify: after it joined) is
                # what's waited for, then Ready (review)
                await self._wait_active(ops, project, n)
                await self._wait_ready(ops, project, first, [n])
            # workers: restarted, so a kubelet the snapshot doesn't know registers again
            # (its pods keep running: KillMode=process); one that doesn't come back is
            # said, not a failure (review)
            for n in workers:
                step(f"restarting k3s on worker {n}")
                try:
                    await self._run(ops, project, n, nodes.RESTART_AGENT, f"restarting {n}", 300)
                    await self._wait_active(ops, project, n)
                    await self._wait_ready(ops, project, first, [n])
                except (Problem, LXDError) as e:
                    log.warning("k3s restore in %s: worker %s: %s", project, n, e)
                    late.append(n)
            step("removing nodes the cluster no longer has")
            seen = await self._kube_nodes(ops, project, first)
            ours = {*row["node_names"], *workers}
            # only the app's own naming: a node joined by hand is left alone (review)
            mine = re.compile(rf"{re.escape(row['name'])}-\d+")
            gone = sorted(n for n in seen if n not in ours and mine.fullmatch(n))
            for n in gone:
                await self._run(
                    ops, project, first, nodes.delete_node_script(n), f"removing node {n}"
                )
        except Exception as e:
            if not isinstance(e, (Problem, LXDError)):
                log.exception("k3s restore in %s", project)
            log.warning("k3s restore in %s: %s", project, e)
            self._set(
                project,
                state="ready",
                step="",
                error=f"restoring {snapshot} failed: {e}. k3s may be stopped on some "
                "servers: restore again, or another snapshot",
            )
            return
        finally:
            self._status.pop(project, None)
        self._set(
            project,
            state="ready",
            step="",
            note=f"Restored etcd from {snapshot}: Kubernetes is as it was then. What was "
            "made in it since is gone (apps, Services, claims and their volumes' "
            "records); kubeconfigs made since stop working (get a new one); LXD volumes "
            "made since are left on the Volumes page."
            + (f" Removed from Kubernetes: {', '.join(gone)}." if gone else "")
            + (
                f" Kubeconfig accounts revoked since were revoked again: {', '.join(dropped)}."
                if dropped
                else ""
            )
            + (
                f" Not back yet: worker {', '.join(late)} (remove it and add it again if it "
                "stays out)."
                if late
                else ""
            ),
        )
        await self._lbs_now(project)

    async def _wait_active(self, ops: Ops, project: str, node: str) -> None:
        """k3s active on ``node``: a server's unit (Type=notify) only once it has started
        and joined etcd, so a restored Ready condition isn't taken for it (review)."""
        end = self.clock() + self.deadlines["ready"]
        while True:
            rc, out, _ = await ops.exec(project, node, nodes.IS_ACTIVE, 60)
            if rc == 0 and out.strip() == "active":
                return
            if self.clock() > end:
                raise Problem(f"k3s on {node} isn't running ({out.strip() or 'no answer'})")
            await asyncio.sleep(self.poll)

    async def _reconcile_accounts(self, project: str) -> list[str]:
        """Every kubeconfig account in the cluster that isn't a current record's (the
        same username and person) deleted, with its bindings: what a restore brought
        back. Which were."""
        rows = {r["username"]: r["person"] for r in self.kubeconfig_rows(project)}
        dropped: list[str] = []

        async def go(k: Kube) -> None:
            ns = kubeaccess.NAMESPACE
            try:
                got = await k.get(f"/api/v1/namespaces/{ns}/serviceaccounts")
            except KubeError as e:
                if e.status == 404:  # no kubeconfigs ever made
                    return
                raise
            for sa in got.get("items") or []:
                meta = sa.get("metadata") or {}
                name = str(meta.get("name") or "")
                if not name.startswith("u-"):
                    continue  # the namespace's default account
                ann = meta.get("annotations") or {}
                user = ann.get(kubeaccess.USER_ANNOTATION)
                if user and kubeaccess.account(user) == name:
                    if user in rows and rows[user] == ann.get(kubeaccess.PERSON):
                        continue
                    await self._unbind(k, user)
                else:  # not as the app makes them: the account, and its admin binding
                    await k.delete(f"/api/v1/namespaces/{ns}/serviceaccounts/{name}")
                    await k.delete(
                        f"/apis/rbac.authorization.k8s.io/v1/clusterrolebindings/mcui-{name}"
                    )
                dropped.append(str(user or name))

        async with self._access_lock(project):
            await self.stacks._call(project, go)
        return dropped

    async def _lb_all(self, ops: Ops, project: str, row: dict[str, Any]) -> bool:
        """Every node behind the API's load balancer again (best effort, logged); whether
        it worked."""
        try:
            await ops.lb_targets(project, row["network"], row["lb_address"], API_PORT, servers(row))
        except LXDError as e:
            log.warning("k3s in %s: the API's load balancer: %s", project, e)
            return False
        return True

    async def _uncordon(self, ops: Ops, project: str, node: str, via: str = "") -> None:
        """Best effort: a node that can't be reached now is said so by the error. Asked of
        ``via`` (a server) for a worker: it has no kubeconfig (review)."""
        try:
            await ops.exec(project, via or node, nodes.uncordon_script(node), 120)
        except LXDError as e:
            log.warning("k3s in %s: uncordoning %s: %s", project, node, e)

    async def alerts(self, ctx: Any) -> list[Alert]:
        """For the core rule ``kubernetes`` (D105; D103): an info alert for each cluster
        with a newer k3s, open until it's upgraded (through the upgrade, so it doesn't
        clear and come back); and a warning for one whose upgrade stopped part-way. From
        the releases known, asked for in the background: the alert round never waits on
        update.k3s.io (D102 review)."""
        rows = self.rows()
        if not rows:
            return []
        self._refresh_channels()
        out_images = []
        for row in rows:  # images checked in the background too (K5d)
            self._updates_due(row["project"])
            if a := self._update_alert(row["project"]):
                out_images.append(a)
        releases = self.cached_channels()
        out = []
        for row in rows:
            p = row["project"]
            target = row["upgrade_to"]
            offers = [target] if target else nodes.upgrades(row["version"], releases.values())
            if offers and row["state"] in LIVE:
                out.append(
                    Alert(
                        rule="kubernetes",
                        subject=f"k3s:{p}",
                        severity="info",
                        title=f"k3s {offers[-1]} available for {p}'s cluster",
                        detail=f"Cluster {row['name']} in {p} runs {row['version']}; it can be "
                        f"upgraded to {', '.join(offers)} (Kubernetes page).",
                        link=f"/kubernetes/{p}",
                        project=p,
                        data={"version": row["version"], "upgrades": offers},
                    )
                )
            if target and row["state"] == "ready":
                out.append(
                    Alert(
                        rule="kubernetes",
                        subject=f"k3s:upgrade-stopped:{p}",
                        severity="warning",
                        title=f"The k3s upgrade of {p}'s cluster to {target} stopped part-way",
                        detail="Some nodes run the new version, some the old: upgrade to "
                        f"{target} again to carry on. {row['error']}"[:1000],
                        link=f"/kubernetes/{p}?tab=maintenance",
                        project=p,
                    )
                )
        for row in rows:  # its own charts failing (D109)
            p = row["project"]
            if p not in self._health:  # not looked at since the app started: its open
                if ctx is not None:  # ones stay (review)
                    ctx.unknown.add(f"kubernetes:k3s:chart:{p}:")
                continue
            for f in self.health_view(p)["failing"]:
                subject = f"k3s:chart:{p}:{f['namespace']}/{f['chart']}"
                # one already open stays while the chart fails, however recent our first
                # sighting (an app restart starts the clock again; review)
                young = self.clock() - f["since"] < health.FAILING_FOR
                if young and f"kubernetes:{subject}" not in getattr(ctx, "open", {}):
                    continue
                tried = f" (Helm has tried {f['attempts']} times since)" if f["attempts"] else ""
                out.append(
                    Alert(
                        rule="kubernetes",
                        subject=subject,
                        severity="warning",
                        title=f"Chart {f['chart']} in {p}'s cluster keeps failing",
                        detail=f"Its Helm release has been {f['status']} for "
                        f"{int((self.clock() - f['since']) // 60)} minutes{tried}. k3s retries "
                        "a failing chart at once, which loads the cluster's nodes. Its reason "
                        "is on the cluster's Helm charts list (Kubernetes guide: "
                        "troubleshooting).",
                        link=f"/kubernetes/{p}?tab=apps",
                        project=p,
                        data={"chart": f["chart"], "status": f["status"]},
                    )
                )
        return out + out_images

    async def node_alerts(self, ctx: Any) -> list[Alert]:
        """For the core rule ``kubernetes_nodes`` (D109): a node VM running hot, its CPU
        over the last hour on average, or its memory over the last 15 minutes, against
        the rule's thresholds (% of what the VM was given). From the app's own metrics of
        LXD's instances (K5j): none collected, nothing said."""
        store = self.metric_store
        if store is None:
            return []
        end = int(self.clock())
        out = []
        for row in self.rows():
            if row["state"] not in LIVE:
                continue
            p = row["project"]
            names = set(row["node_names"])
            use = await node_use(store, p, names, end)
            for vm, (cpu, mem) in sorted(use.items()):
                for kind, value, span in (("cpu", cpu, "an hour"), ("memory", mem, "15 minutes")):
                    if value is None:
                        continue
                    key = f"kubernetes_nodes:k3s:node:{p}:{vm}:{kind}"
                    sev = ctx.level("kubernetes_nodes", key, value)
                    if sev is None:
                        continue
                    what = "CPU" if kind == "cpu" else "memory"
                    out.append(
                        Alert(
                            rule="kubernetes_nodes",
                            subject=f"k3s:node:{p}:{vm}:{kind}",
                            severity=sev,
                            title=f"Node {vm} of {p}'s cluster: {what} at {value:.0f}%",
                            detail=f"Its {what} has averaged {value:.0f}% of what the VM has "
                            f"over the last {span}. The cluster may need another worker node "
                            "or a bigger size, or an app is using more than it should (What "
                            "pods use, on the cluster's page).",
                            link=f"/kubernetes/{p}",
                            project=p,
                            data={"value": round(value, 1), "kind": kind},
                        )
                    )
        return out

    # --- per-user kubeconfigs (K5f) -----------------------------------------------------

    @staticmethod
    def kube_role(user: Any, project: str) -> str | None:
        """What a person's kubeconfig may do in ``project``'s cluster: everything for
        cluster admins only (a project user's manage right needs a restricted project,
        which a cluster's isn't: D81; review), ``view`` in the stacks for anyone else who
        sees it."""
        if user.role == "admin":
            return kubeaccess.ADMIN
        if policy.allowed(user, project, "read"):
            return kubeaccess.VIEW
        return None

    def kubeconfig_rows(self, project: str, username: str | None = None) -> list[dict[str, Any]]:
        sql = (
            "SELECT username, person, role, issued_at, expires_at FROM kube_kubeconfigs "
            "WHERE project = ?"
        )
        args: tuple[Any, ...] = (project,)
        if username is not None:
            sql += " AND username = ?"
            args += (username,)
        cur = self.db.execute(sql + " ORDER BY username", args)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    def person(self, username: str) -> str:
        """Who a username is now: its id and when it was made (an id can be used again
        once the last user is deleted; review). "" for none."""
        r = self.db.execute(
            "SELECT id, created_at FROM users WHERE username = ?", (username,)
        ).fetchone()
        return f"{r[0]}:{r[1]!r}" if r else ""

    def _access_lock(self, project: str) -> asyncio.Lock:
        return self._access_locks.setdefault(project, asyncio.Lock())

    async def user_kubeconfig(self, project: str, user: Any, days: int) -> str:
        """A kubeconfig of ``user``'s own: their account made (or bound again to their
        role now) and a token for it, valid ``days``. Recorded first, so an account made
        is always one the check and Revoke know of (review)."""
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        role = self.kube_role(user, project)
        if role is None:
            raise Problem(f"{user.username} can't see {project}")
        if not 1 <= days <= kubeaccess.MAX_DAYS:
            raise Problem(f"a kubeconfig lasts 1 to {kubeaccess.MAX_DAYS} days")
        creds = kube.credentials(self.kubeconfig(project))

        who = self.person(user.username)
        async with self._access_lock(project):
            had = self.kubeconfig_rows(project, user.username)

            async def go(k: Kube) -> str:
                if had and had[0]["person"] != who:  # another person of that name
                    await self._unbind(k, user.username)
                await self._bind(k, user.username, who, role)
                sa = kubeaccess.account(user.username)
                got = await k.request(
                    "POST",
                    f"/api/v1/namespaces/{kubeaccess.NAMESPACE}/serviceaccounts/{sa}/token",
                    body=kubeaccess.token_request(days),
                )
                token = str(((got or {}).get("status") or {}).get("token") or "")
                if not token:
                    raise KubeError("the cluster gave no token", 502)
                return token

            now = self.clock()
            keep = had[0]["expires_at"] if had and had[0]["person"] == who else 0.0
            # the longest of theirs: a shorter one doesn't cut an older one short (review)
            self.db.execute(
                "INSERT OR REPLACE INTO kube_kubeconfigs (project, username, person, "
                "role, issued_at, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                (project, user.username, who, role, now, max(keep, now + days * 86400)),
            )
            token = await self.stacks._call(project, go)
        self.store.audit(
            user.username, "k3s.kubeconfig.mine", project, detail={"role": role, "days": days}
        )
        return kubeaccess.kubeconfig(creds.server, creds.ca, row["name"], user.username, token)

    async def _bind(self, k: Kube, username: str, person: str, role: str) -> None:
        """Their account, and its bindings as ``role`` says (and no others)."""
        ns = f"/api/v1/namespaces/{kubeaccess.NAMESPACE}"
        try:
            await k.get(ns)
        except KubeError as e:
            if e.status != 404:
                raise
            with contextlib.suppress(KubeError):  # made meanwhile: fine
                await k.create("/api/v1/namespaces", kubeaccess.namespace())
        sa = kubeaccess.account(username)
        try:
            have = await k.get(f"{ns}/serviceaccounts/{sa}")
            whose = ((have.get("metadata") or {}).get("annotations") or {}).get(
                kubeaccess.USER_ANNOTATION
            )
            if whose not in (None, username):  # never another's account (review)
                raise KubeError(f"the account for {username} is {whose}'s", 409)
        except KubeError as e:
            if e.status != 404:
                raise
        await k.apply(
            f"{ns}/serviceaccounts/{sa}", kubeaccess.service_account(username, person, role)
        )
        crb = f"/apis/rbac.authorization.k8s.io/v1/clusterrolebindings/mcui-{sa}"
        stacks = await self._stack_names(k)
        if role == kubeaccess.ADMIN:
            await k.apply(crb, kubeaccess.cluster_binding(username))
        else:
            await k.delete(crb)
        for stack in await self._bound_stacks(k, username):
            if role == kubeaccess.ADMIN or stack not in stacks:
                await k.delete(_rb_path(stack, sa))
        if role == kubeaccess.VIEW:
            for stack in stacks:
                try:
                    await k.apply(_rb_path(stack, sa), kubeaccess.view_binding(username, stack))
                except KubeError as e:  # one stack going meanwhile: the rest still (review)
                    log.info("k3s kubeconfig of %s in %s: %s", username, stack, e)

    async def _stack_names(self, k: Kube) -> list[str]:
        """The app's stacks: namespaces it made (its label and Pod Security baseline), not
        being deleted, never the cluster's own, whatever their labels say (review)."""
        items = (await k.get("/api/v1/namespaces", labelSelector=MANAGED)).get("items") or []
        return sorted(viewer_stacks(items))

    async def _bound_stacks(self, k: Kube, username: str) -> list[str]:
        sel = f"{kubeaccess.USER_LABEL}={kubeaccess.account(username)}"
        items = (
            await k.get("/apis/rbac.authorization.k8s.io/v1/rolebindings", labelSelector=sel)
        ).get("items") or []
        return [str((b.get("metadata") or {}).get("namespace")) for b in items]

    async def revoke_kubeconfig(self, project: str, username: str, by: str) -> None:
        """Their account deleted: every token for it stops working (within seconds: the
        API server caches a token's check briefly). Works with no record too."""
        if self.row(project) is None:
            raise Problem(f"project {project} has no cluster")
        async with self._access_lock(project):
            await self._revoke(project, username)
        self.store.audit(by, "k3s.kubeconfig.revoke", project, detail={"user": username})

    async def _revoke(self, project: str, username: str) -> None:
        async def go(k: Kube) -> None:
            await self._unbind(k, username)

        await self.stacks._call(project, go)
        self.db.execute(
            "DELETE FROM kube_kubeconfigs WHERE project = ? AND username = ?",
            (project, username),
        )

    async def _unbind(self, k: Kube, username: str) -> None:
        sa = kubeaccess.account(username)
        await k.delete(f"/api/v1/namespaces/{kubeaccess.NAMESPACE}/serviceaccounts/{sa}")
        await k.delete(f"/apis/rbac.authorization.k8s.io/v1/clusterrolebindings/mcui-{sa}")
        for stack in await self._bound_stacks(k, username):
            await k.delete(_rb_path(stack, sa))

    async def usage_loop(self) -> None:
        """What pods use, written every ``podusage.EVERY`` seconds for each cluster that's
        up (K5m); never ends quietly."""
        while True:
            await self.usage_once()
            await asyncio.sleep(podusage.EVERY)

    async def usage_once(self) -> int:
        """One read of every live cluster's pods; samples written."""
        written = 0
        live = {r["project"] for r in self.rows() if r["state"] in LIVE}
        # rates of clusters gone or not live: forgotten (review)
        for key in [k for k in self._usage_rates.last if k[0] not in live]:
            del self._usage_rates.last[key]
        for row in self.rows():
            if row["project"] not in live:
                continue
            try:
                # one slow cluster never holds the others' round up for long (review)
                found = await asyncio.wait_for(
                    self.stacks.usage_round(row["project"], self._usage_rates, self.clock()),
                    timeout=podusage.EVERY - 5,
                )
                if found:
                    written += await self.metric_store.write(int(self.clock()), found)
            except Exception as e:  # noqa: BLE001 - one cluster never stops the rest
                log.info("k3s pod usage in %s: %s", row["project"], e)
        return written

    async def claims_loop(self) -> None:
        """How full each claim is, every ``claimusage.EVERY`` seconds for each cluster
        that's up (D112): kept for the alert, written for the graphs; never ends quietly."""
        while True:
            await self.claims_once()
            await asyncio.sleep(claimusage.EVERY)

    def _drop_claims(self, project: str) -> None:
        self.claims_now.pop(project, None)
        self._claims_read.pop(project, None)
        for key in [k for k in self._estimates if k[0] == project]:
            del self._estimates[key]

    def _live_projects(self) -> set[str]:
        return {r["project"] for r in self.rows() if r["state"] in LIVE}

    async def claims_once(self) -> int:
        """One read of every live cluster's claims; samples written. A cluster that can't
        be read keeps its last figures (its alerts are held, not cleared, then said to be
        unknown once they're old); a failed write never stops the loop (review)."""
        written = 0
        live = self._live_projects()
        for gone in [p for p in self.claims_now if p not in live]:
            self._drop_claims(gone)
        for p in sorted(live):
            try:
                rows, partial = await asyncio.wait_for(
                    self.stacks.claims_round(p), timeout=claimusage.EVERY - 5
                )
                self.claims_now[p] = rows
                self._claims_read[p] = (self.clock(), partial)
                found = claimusage.samples(p, rows)
                if found and self.metric_store is not None:
                    written += await self.metric_store.write(int(self.clock()), found)
            except Exception as e:  # noqa: BLE001 - one cluster never stops the rest
                log.info("k3s claim usage in %s: %s", p, e)
        return written

    async def claim_alerts(self, ctx: Any) -> list[Alert]:
        """For the core rule ``kubernetes_claims`` (D112): a claim at the rule's
        thresholds (% of its size), from the last read. Linked to its app, else the
        cluster's Storage page. Read too long ago, or a claim not seen because its node
        didn't answer: held as unknown, neither raised nor cleared (review)."""
        out = []
        live = self._live_projects()
        now = self.clock()
        for p, rows in sorted(self.claims_now.items()):
            if p not in live:
                continue
            at, partial = self._claims_read.get(p, (0.0, False))
            if now - at > 2 * claimusage.EVERY:
                ctx.unknown.add(f"kubernetes_claims:k3s:claim:{p}:")
                continue
            for c in rows:
                subject = f"k3s:claim:{p}:{c['namespace']}:{c['name']}"
                pct = c.get("used_pct")
                if pct is None:
                    if partial and not c.get("share") and not c.get("block"):
                        ctx.unknown.add(f"kubernetes_claims:{subject}")
                    continue
                sev = ctx.level("kubernetes_claims", f"kubernetes_claims:{subject}", pct)
                if sev is None:
                    continue
                users = list(c.get("used_by") or [])
                link = (
                    f"/kubernetes/{p}/apps/{c['namespace']}/{users[0]}"
                    if c.get("managed") and len(users) == 1
                    else f"/kubernetes/{p}/storage"
                )
                gib = c["size_bytes"] / 2**30
                out.append(
                    Alert(
                        rule="kubernetes_claims",
                        subject=subject,
                        severity=sev,
                        title=f"Claim {c['namespace']}/{c['name']} in {p}'s cluster is "
                        f"{pct:.0f}% full",
                        detail=f"It has {gib:.1f} GiB"
                        + (f", used by {', '.join(users)}" if users else "")
                        + ". Grow it before it fills: the app's writes fail when it's full "
                        "(the app's page, Storage, or the cluster's Volumes page).",
                        link=link,
                        project=p,
                        data={"value": pct},
                    )
                )
        return out

    def claim_of_volume(self, project: str, volume: str) -> dict[str, Any] | None:
        """The Kubernetes claim an LXD ``csi-…`` volume holds (D112), from the last read:
        its cluster's project, namespace, claim and apps; None when it isn't one, its
        cluster is gone or Kubernetes is off."""
        if (
            not volume.startswith("csi-")
            or not self.enabled()
            or project not in self._live_projects()
        ):
            return None
        for c in self.claims_now.get(project) or []:
            if c.get("volume") == volume:
                return {
                    "project": project,
                    "namespace": c["namespace"],
                    "claim": c["name"],
                    "apps": list(c.get("used_by") or []),
                    "managed": bool(c.get("managed")),
                }
        return None

    async def claim_estimates(
        self, project: str, namespace: str, rows: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Each mounted claim's ``full_in_days``: when it fills at last week's rate (D112),
        from the history; None without enough of it. Worked out once per history read
        (the page polls every few seconds; review)."""
        store = self.metric_store
        end = int(self.clock())
        for c in rows:
            c["full_in_days"] = None
            if store is None or c.get("used_bytes") is None:
                continue
            key = (project, namespace, str(c["name"]))
            hit = self._estimates.get(key)
            if hit and end - hit[0] < claimusage.EVERY:
                c["full_in_days"] = hit[1]
                continue
            match = {"project": project, "namespace": namespace, "claim": str(c["name"])}
            try:
                got = await store.query(claimusage.USED, match, end - claimusage.WEEK, end)
            except Exception as e:  # noqa: BLE001 - the page still shows the rest
                log.info("k3s claim history in %s: %s", project, e)
                continue
            points = [pt for sd in got.series for pt in sd.points]
            days = claimusage.full_in_days(sorted(points), c["size_bytes"], end)
            self._estimates[key] = (end, days)
            c["full_in_days"] = days
        return rows

    async def health_loop(self) -> None:
        """Each live cluster's own health, every ``health.EVERY`` seconds (D109): known
        k3s fixes applied, its charts' releases watched. Never ends quietly."""
        while True:
            await self.health_once()
            await asyncio.sleep(health.EVERY)

    async def health_once(self) -> None:
        """One look at every live cluster; one failing never stops the others."""
        live = {r["project"] for r in self.rows() if r["state"] in LIVE}
        for gone in [p for p in self._health if p not in live]:
            del self._health[gone]
        for p in sorted(live):
            seen = (self._health.get(p) or {}).get("failing") or {}
            try:
                self._health[p] = await asyncio.wait_for(
                    health.check(self.stacks.client(p), seen, self.clock()),
                    timeout=health.EVERY - 5,
                )
            except Exception as e:  # noqa: BLE001 - one cluster never stops the rest
                log.info("k3s health in %s: %s", p, e)
                self._health[p] = {
                    **(self._health.get(p) or {}),
                    "error": str(e) or type(e).__name__,
                }

    def health_view(self, project: str) -> dict[str, Any]:
        """For the cluster's page: fixes in place, charts failing (and since when)."""
        h = self._health.get(project) or {}
        failing = h.get("failing") or {}
        now = self.clock()
        return {
            "fixes": h.get("fixes") or [],
            # failed at once; pending (an ordinary install or upgrade) only once it's
            # stuck (review)
            "failing": [
                {
                    "chart": f.chart,
                    "namespace": f.namespace,
                    "status": f.status,
                    "revision": f.revision,
                    "since": f.since,
                    "attempts": max(0, f.revision - f.first_revision),
                }
                for _, f in sorted(failing.items())
                if f.shown(now)
            ],
            "error": h.get("error") or "",
        }

    async def access_loop(self) -> None:
        """Every cluster's kubeconfigs checked against people's roles, on its own loop:
        not with the alerts, which can be switched off (review)."""
        while True:
            try:
                for row in self.rows():
                    self._access_due(row["project"])
            except Exception:  # never ends quietly: revocations depend on it (review)
                log.exception("Kubernetes kubeconfig checks")
            await asyncio.sleep(ACCESS_TICK)

    def _access_due(self, project: str) -> None:
        """Check the project's kubeconfigs in the background, every ``ACCESS_EVERY``."""
        row = self.row(project)
        if row is None or row["state"] not in LIVE:
            return
        if not self.kubeconfig_rows(project):
            return
        if self.clock() - self._access_at.get(project, 0.0) < ACCESS_EVERY:
            return
        if (t := self._access_task.get(project)) is None or t.done():
            self._access_at[project] = self.clock()
            self._access_task[project] = asyncio.create_task(self._check_access(project))

    async def _check_access(self, project: str) -> None:
        """Each kubeconfig's person: gone (or another of that name), no longer seeing
        the project, or expired, and their account goes; their role changed, or a new
        stack, and it's bound again. Revocations first, each row on its own: one that
        fails stops no other (review)."""
        rows = self.kubeconfig_rows(project)
        keep = []
        for r in rows:
            user = self.store.get_user(r["username"])
            same = user is not None and self.person(r["username"]) == r["person"]
            role = self.kube_role(user, project) if same else None
            if role is None or r["expires_at"] < self.clock():
                try:
                    async with self._access_lock(project):
                        await self._revoke(project, r["username"])
                    self.store.audit(
                        "microcloud-ui",
                        "k3s.kubeconfig.revoke",
                        project,
                        detail={"user": r["username"], "why": "role or expiry"},
                    )
                except Exception as e:  # noqa: BLE001 - tried again next time; never lost
                    log.warning("k3s kubeconfig of %s in %s: %s", r["username"], project, e)
            else:
                keep.append((r, user, role))
        for r, user, role in keep:
            try:
                async with self._access_lock(project):
                    if not self.kubeconfig_rows(project, r["username"]):
                        continue  # revoked meanwhile: not made again (review)

                    async def go(k: Kube, u: Any = user, to: str = role) -> None:
                        await self._bind(k, u.username, self.person(u.username), to)

                    await self.stacks._call(project, go)
                    if role != r["role"]:
                        self.db.execute(
                            "UPDATE kube_kubeconfigs SET role = ? WHERE project = ? AND "
                            "username = ?",
                            (role, project, r["username"]),
                        )
            except Exception as e:  # noqa: BLE001 - tried again next time; never lost
                log.warning("k3s kubeconfig of %s in %s: %s", r["username"], project, e)

    # --- image updates (K5d) -------------------------------------------------------------

    def updates(self, project: str) -> dict[str, Any]:
        """The last check of the project's apps' images (``at`` 0: none yet); a new one
        started in the background when it's due."""
        self._updates_due(project)
        return self._updates.get(project) or {"at": 0, "apps": {}, "error": ""}

    def update_of(self, project: str, stack: str, app: str) -> dict[str, Any] | None:
        got: dict[str, Any] | None = (
            (self._updates.get(project) or {}).get("apps", {}).get(f"{stack}/{app}")
        )
        return got

    def forget_update(self, project: str, stack: str, app: str) -> None:
        """An app's image changed or pulled again: its last check no longer says."""
        (self._updates.get(project) or {}).get("apps", {}).pop(f"{stack}/{app}", None)
        # and a check running now doesn't bring the old image's answer back (review)
        self._forgot[(project, f"{stack}/{app}")] = self.clock()

    def _updates_due(self, project: str) -> None:
        row = self.row(project)
        hit = self._updates.get(project)
        if row is None or row["state"] not in LIVE:
            return
        if hit and self.clock() - hit["at"] < UPDATES_EVERY:
            return
        if (t := self._updating.get(project)) is None or t.done():
            self._updating[project] = asyncio.create_task(self._check_updates(project))

    async def check_updates(self, project: str) -> dict[str, Any]:
        """Check now (one at a time per project; not again within a minute)."""
        if self.row(project) is None:
            raise Problem(f"project {project} has no cluster")
        hit = self._updates.get(project)
        if hit and self.clock() - hit["at"] < UPDATES_GAP:
            return hit
        if (t := self._updating.get(project)) is None or t.done():
            t = self._updating[project] = asyncio.create_task(self._check_updates(project))
        return await asyncio.shield(t)

    async def _check_updates(self, project: str) -> dict[str, Any]:
        """Every app's image asked once per image (and credentials), a few at a time. It
        always ends with a result (its error, if any), so the six hours count from it and
        a failing check isn't started again on every look (review)."""
        started = self.clock()
        before = self._updates.get(project) or {"apps": {}}
        try:
            async with asyncio.timeout(UPDATES_TIMEOUT):
                result = await self._check_images(project)
            error = ""
        except (StackProblem, Problem) as e:
            result, error = dict(before["apps"]), str(e)
        except TimeoutError:
            result, error = dict(before["apps"]), f"the check took over {UPDATES_TIMEOUT:.0f} s"
        except Exception as e:  # noqa: BLE001 - said, never lost in a task (review)
            log.warning("k3s image check in %s: %s", project, e)
            result, error = dict(before["apps"]), f"the check failed ({type(e).__name__})"
        for key in list(result):  # changed while it ran: its answer is the old image's
            if self._forgot.get((project, key), -1.0) >= started:
                result.pop(key)
        out = {"at": self.clock(), "apps": result, "error": error}
        self._updates[project] = out
        return out

    async def _check_images(self, project: str) -> dict[str, dict[str, Any]]:
        items = await self.stacks.images(project)
        gate = asyncio.Semaphore(4)

        def key(it: dict[str, Any]) -> tuple[str, str]:
            return it["image"], images.who(it["creds"])

        async def ask(image: str, creds: tuple[str, str] | None) -> dict[str, Any]:
            async with gate:
                return await images.remote(self.registry, image, creds)

        asked: dict[tuple[str, str], tuple[str, tuple[str, str] | None]] = {}
        for it in items:
            asked.setdefault(key(it), (it["image"], it["creds"]))
        answers = await asyncio.gather(*(ask(*a) for a in asked.values()))
        found = dict(zip(asked, answers, strict=True))
        return {
            f"{it['stack']}/{it['app']}": {
                **images.verdict(found[key(it)], it["running"]),
                "image": it["image"],
                "kind": it["kind"],
                "pulls_always": it["pulls_always"],
            }
            for it in items
        }

    async def helm_versions(self, repo: str, chart: str) -> list[str]:
        """A chart's versions, from its repository's index.yaml (K5e): https, to an address
        that can be a repository, capped, no redirects to elsewhere unchecked."""
        try:
            url = helm.repo_url(repo) + "/index.yaml"
        except ValueError as e:
            raise Problem(str(e)) from e
        try:
            r, body, _ = await self.registry._send(
                "GET", url, {"accept": "application/x-yaml, text/yaml, */*"}, None, helm.MAX_INDEX
            )
        except images.RegistryError as e:
            raise Problem(f"the repository: {e}") from e
        if r.status_code != 200:
            raise Problem(f"the repository's index.yaml: HTTP {r.status_code}")

        def read() -> list[str]:  # off the event loop, both (review)
            return helm.versions(yaml.load(body, Loader=_YAML_LOADER), chart)  # noqa: S506

        try:
            return await asyncio.to_thread(read)
        except (yaml.YAMLError, ValueError) as e:
            raise Problem(str(e).splitlines()[0][:300]) from e

    def _update_alert(self, project: str) -> Alert | None:
        """An info alert while apps have a newer build or version in their major; a new
        major is said on the app's page only (a database's needs an upgrade step)."""
        apps_ = (self._updates.get(project) or {}).get("apps") or {}
        # a job that ran once isn't one to update (it would run again; review)
        due = {
            k: v
            for k, v in sorted(apps_.items())
            if (v["state"] == "rebuilt" or v["newer"]) and v.get("kind") != "job"
        }
        if not due:
            return None
        lines = [
            f"{k}: {v['image']} " + (f"-> {v['newer']}" if v["newer"] else "has a new build")
            for k, v in list(due.items())[:5]
        ]
        more = f" and {len(due) - 5} more" if len(due) > 5 else ""
        return Alert(
            rule="kubernetes",
            subject=f"k3s:images:{project}",
            severity="info",
            title=f"Newer images for {len(due)} app{'s' if len(due) > 1 else ''} in "
            f"{project}'s cluster",
            detail=("; ".join(lines) + more)[:1000],
            link=f"/kubernetes/{project}?tab=apps",
            project=project,
            data={"apps": sorted(due)},
        )

    def _refresh_channels(self) -> None:
        """Ask for the release channels in the background, if due."""
        if self._stale() and (self._refresh is None or self._refresh.done()):
            self._refresh = asyncio.create_task(self.channels())

    # --- looking at one ---------------------------------------------------------------

    async def status(self, project: str) -> dict[str, Any] | None:
        row = self.row(project)
        if row is None:
            return None
        hit = self._status.get(project)
        if hit and self.clock() - hit[0] < 15:
            live = hit[1]
        else:
            live = await self._live(project, row)
            self._status[project] = (self.clock(), live)
        self._refresh_channels()  # a page never waits on update.k3s.io (review)
        seen = self.lbs.state(project)
        shared = self.dns_default()
        web_state = {
            # the subdomain it'd have in the MicroCloud's zone (K4b-3), for the form
            "dns_shared_zone": f"{row['name']}.{shared['zone']}" if shared else "",
            "default_zone": web.default_zone(self.row(project, with_secrets=True) or row),
            "acme_state": seen.acme_state,
            "web_step": seen.web_step,
            "web_error": seen.web_error,
            # its settings applied and the CA made: its certificate can be downloaded
            "web_ready": bool(row["web"])
            and seen.web_key == web.key(self.row(project, with_secrets=True) or row)
            and not seen.web_step,
        }
        return {
            **row,
            **live,
            **web_state,
            "upgrades": self._offers(row, self.cached_channels()),
            "health": self.health_view(project),
        }

    async def _live(self, project: str, row: dict[str, Any]) -> dict[str, Any]:
        ops = self.ops()
        if ops is None:
            return {"nodes_live": []}
        try:
            insts = await self._ours(ops, project, row)
        except LXDError as e:
            return {"nodes_live": [], "live_error": str(e)}
        kube: dict[str, dict[str, str]] = {}
        # a running server: a worker has no kubeconfig to ask (K5g review)
        running = [
            i["name"]
            for i in insts
            if i.get("status") == "Running" and i["name"] not in row["agent_names"]
        ]
        if running and row["state"] in LIVE:
            # short: a page waits on it (D102 review)
            kube = await self._kube_nodes(ops, project, running[0], timeout=20)
        out = []
        for i in sorted(insts, key=lambda i: str(i["name"])):
            k = kube.get(i["name"], {})
            out.append(
                {
                    "name": i["name"],
                    "status": i.get("status"),
                    "location": i.get("location"),
                    "address": _ipv4(i),
                    "ready": k.get("ready", ""),
                    "version": k.get("version", ""),
                    "roles": k.get("roles", ""),
                }
            )
        return {"nodes_live": out}

    def _apps_kubeconfig(self, project: str) -> str:
        """For the apps (K3a): a cluster that's ready, or being upgraded."""
        row = self.row(project)
        if row is None:
            raise Problem(f"project {project} has no cluster")
        if row["state"] not in LIVE and project not in self._restore_api:
            raise Problem(f"the cluster is {row['state']}: its apps wait until it's ready")
        return self.kubeconfig(project)

    def kubeconfig(self, project: str) -> str:
        row = self.row(project, with_secrets=True)
        if row is None or not row["kubeconfig"]:
            raise Problem("no kubeconfig yet: the cluster isn't ready")
        return str(row["kubeconfig"])


def servers(row: dict[str, Any]) -> list[str]:
    """Its k3s servers (the control plane), not its workers."""
    return [n for n in row["node_names"] if n not in row["agent_names"]]


def _index(cluster: str, node: str) -> int:
    """A node's number (``apps-3``: 3)."""
    try:
        return int(node[len(cluster) + 1 :])
    except ValueError:
        return 0


def _rb_path(stack: str, sa: str) -> str:
    return (
        f"/apis/rbac.authorization.k8s.io/v1/namespaces/{kube.name(stack)}/rolebindings/mcui-{sa}"
    )


def _key(version: str) -> tuple[int, int, int]:
    """A release's order; (0, 0, 0) for anything else."""
    try:
        return nodes.version_key(version)
    except ValueError:
        return (0, 0, 0)


def _usable(version: str) -> bool:
    try:
        nodes.check_version(version)
    except ValueError:
        return False
    return True


def _ipv4(inst: dict[str, Any]) -> str:
    return lan_ipv4(((inst.get("state") or {}).get("network")) or {})


async def _all(jobs: Iterable[Awaitable[None]]) -> None:
    """Run ``jobs`` together and wait for every one, then raise the first failure: a
    failed VM mustn't leave its siblings still being made unseen (D102 review)."""
    results = await asyncio.gather(*jobs, return_exceptions=True)
    for r in results:
        if isinstance(r, BaseException):
            raise r
