"""MicroCloud addresses for Services (D102, K4a): a Service of type LoadBalancer gets an
OVN load balancer on an address of the cluster's "services" pools (or the one it asks
for), its ports to every schedulable node's NodePort, and the address in its status.

It runs in the app, never in the cluster (LXD's credentials stay here). The load
balancers are LXD's: traffic never passes through the app, so while it's down they keep
working; only changes (a new Service, new ports, nodes) wait for it. Each is tagged with
its cluster and its Service's uid; one whose Service is gone is removed, but only when
the cluster's Services were listed: an unreachable cluster changes nothing.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from mcui.kubernetes import certs, web
from mcui.kubernetes.apps import ADDRESS_ANNOTATION, PUBLIC
from mcui.kubernetes.kube import KubeError
from mcui.lxd.client import LXDError

if TYPE_CHECKING:
    from mcui.kubernetes.ops import Ops
    from mcui.kubernetes.service import K3s

log = logging.getLogger(__name__)

TAG_CLUSTER = "user.mcui.k3s.cluster"
TAG_SERVICE = "user.mcui.k3s.service"  # namespace/name, for people reading LXD
TAG_UID = "user.mcui.k3s.uid"  # the Service's uid: a re-made one is a new one
# Traefik (kube-system) gets the cluster's web address with K4b, when asked for: not one
# of the services pool's addresses for every cluster unasked
SKIP_NAMESPACES = frozenset({"kube-system"})
INTERVAL = 15.0
PICK_TRIES = 5
IN_USE = ("overlaps with another network or NIC", "already exists")
# one cluster's share of the pools: any kubeconfig holder or chart can ask for addresses,
# and shared pools serve every project (review)
MAX_PER_CLUSTER = 32
NEXT_TTL = 30.0  # the next free address, for the pages: asked at most this often
# what to do about an address that's taken (review: say the way out)
LEAVE_EMPTY = "choose another, or leave it empty for the next free one"
HELD = 300.0  # an address chosen for a deploy, kept from the next one until its Service asks
WEB_AGAIN = 600.0  # the web objects applied again: one deleted through kubectl comes back


@dataclass
class Want:
    """A Service asking for a load balancer."""

    uid: str
    namespace: str
    name: str
    ports: list[tuple[str, int, int]]  # (tcp|udp, port, node port)
    requested: str = ""  # the address it asks for: annotation, else spec.loadBalancerIP
    current: str = ""  # the address in its status
    local: bool = False  # externalTrafficPolicy Local: only nodes with its pods
    why: str = ""  # why it can't have one

    @property
    def key(self) -> str:
        return f"{self.namespace}/{self.name}"


@dataclass
class State:
    """What the last pass found, for the pages."""

    at: float = 0.0
    error: str = ""  # the pass's own: the cluster or LXD couldn't be asked
    services: dict[str, dict[str, Any]] = field(default_factory=dict)  # by namespace/name
    web_key: str = ""  # the web settings last applied in full (web.key)
    web_step: str = ""  # where the web's objects got to ('' when in place, K4b)
    web_at: float = 0.0  # when they were last applied: again every WEB_AGAIN (review)
    web_error: str = ""
    acme_state: str = ""  # Let's Encrypt's account: '' ready, else why not (K4b-2)
    dns_sig: str = ""  # the DNS-01 settings last applied (K4b-4)


def wanted(items: list[dict[str, Any]], web_address: str | None = None) -> list[Want]:
    """The Services asking for a load balancer; Traefik's (the web address, K4b) only when
    ``web_address`` isn't None (the cluster's web is on): "" for the next free one."""
    out = []
    for s in items:
        meta, spec = s.get("metadata") or {}, s.get("spec") or {}
        traefik = (meta.get("namespace"), meta.get("name")) == (web.SYSTEM, web.TRAEFIK)
        if traefik and web_address is None:
            continue
        if spec.get("type") != "LoadBalancer" or (
            meta.get("namespace") in SKIP_NAMESPACES and not traefik
        ):
            continue
        if spec.get("loadBalancerClass"):  # someone else's controller
            continue
        ours = [
            p for p in spec.get("ports") or [] if str(p.get("protocol") or "TCP") in ("TCP", "UDP")
        ]
        why = ""
        if "IPv4" not in (spec.get("ipFamilies") or ["IPv4"]):
            why = "IPv6 only: MicroCloud addresses are IPv4"
        elif not ours:
            why = "no TCP or UDP ports"
        elif spec.get("allocateLoadBalancerNodePorts") is False or not all(
            p.get("nodePort") for p in ours
        ):
            why = "it needs NodePorts (allocateLoadBalancerNodePorts)"
        ingress = ((s.get("status") or {}).get("loadBalancer") or {}).get("ingress") or []
        out.append(
            Want(
                uid=str(meta.get("uid", "")),
                namespace=str(meta.get("namespace", "")),
                name=str(meta.get("name", "")),
                ports=[
                    (str(p.get("protocol") or "TCP").lower(), int(p["port"]), int(p["nodePort"]))
                    for p in ours
                    if p.get("nodePort")
                ],
                requested=(web_address or "")
                if traefik
                else str(
                    (meta.get("annotations") or {}).get(ADDRESS_ANNOTATION)
                    or spec.get("loadBalancerIP")
                    or ""
                ).strip(),
                current=str((ingress[0] or {}).get("ip") or "") if ingress else "",
                local=spec.get("externalTrafficPolicy") == "Local",
                why=why,
            )
        )
    return out


def targets(items: list[dict[str, Any]]) -> dict[str, str]:
    """The nodes traffic may go to: Ready and not cordoned (an upgrade's drain, or a
    person's), by name, with their internal addresses."""
    out = {}
    for n in items:
        meta, spec, status = n.get("metadata") or {}, n.get("spec") or {}, n.get("status") or {}
        if spec.get("unschedulable"):
            continue
        ready = any(
            c.get("type") == "Ready" and c.get("status") == "True"
            for c in status.get("conditions") or []
        )
        ip = next(
            (a["address"] for a in status.get("addresses") or [] if a.get("type") == "InternalIP"),
            "",
        )
        if ready and ip:
            out[str(meta.get("name"))] = ip
    return out


def pods_on(slices: list[dict[str, Any]]) -> dict[str, set[str]]:
    """namespace/service -> the nodes with a ready endpoint of it (EndpointSlices)."""
    out: dict[str, set[str]] = {}
    for sl in slices:
        meta = sl.get("metadata") or {}
        svc = (meta.get("labels") or {}).get("kubernetes.io/service-name")
        if not svc:
            continue
        nodes = out.setdefault(f"{meta.get('namespace')}/{svc}", set())
        for e in sl.get("endpoints") or []:
            if (e.get("conditions") or {}).get("ready") is not False and e.get("nodeName"):
                nodes.add(str(e["nodeName"]))
    return out


def body(cluster: str, want: Want, nodes: dict[str, str]) -> dict[str, Any]:
    """The load balancer's settings: a backend per node and port (each port has its own
    NodePort), and each listened-on port to its nodes' backends."""
    backends = []
    ports = []
    for i, (protocol, port, node_port) in enumerate(want.ports):
        names = []
        for node, ip in sorted(nodes.items()):
            name = f"{node}-{i}"
            backends.append({"name": name, "target_address": ip, "target_port": str(node_port)})
            names.append(name)
        ports.append(
            {
                "protocol": protocol,
                "listen_port": str(port),
                "target_backend": names,
                "description": f"{want.key} {port}/{protocol}",
            }
        )
    return {
        "description": f"k3s Service {want.key} (microcloud-ui)",
        "config": {TAG_CLUSTER: cluster, TAG_SERVICE: want.key, TAG_UID: want.uid},
        "backends": backends,
        "ports": ports,
    }


def same(lb: dict[str, Any], want: dict[str, Any]) -> bool:
    """Does the load balancer already send what ``want`` says, where it says?"""

    def backends(x: dict[str, Any]) -> set[tuple[str, str, str]]:
        return {
            (b["name"], b.get("target_address", ""), str(b.get("target_port", "")))
            for b in x.get("backends") or []
        }

    def ports(x: dict[str, Any]) -> set[tuple[str, str, tuple[str, ...]]]:
        return {
            (
                p.get("protocol", ""),
                str(p.get("listen_port", "")),
                tuple(sorted(p.get("target_backend") or [])),
            )
            for p in x.get("ports") or []
        }

    return backends(lb) == backends(want) and ports(lb) == ports(want)


def _tag(lb: dict[str, Any], key: str) -> str:
    return str((lb.get("config") or {}).get(key) or "")


class Controller:
    def __init__(
        self, k3s: K3s, interval: float = INTERVAL, clock: Callable[[], float] = time.time
    ) -> None:
        self.k3s = k3s
        self.interval = interval
        self.clock = clock
        self.states: dict[str, State] = {}
        self._wake = asyncio.Event()
        self._locks: dict[str, asyncio.Lock] = {}
        self._next: dict[str, tuple[float, tuple[str | None, str]]] = {}
        self._held: dict[str, dict[str, float]] = {}  # per cluster: address -> when chosen

    def kick(self) -> None:
        """Look again now (an app was deployed, changed or deleted)."""
        self._wake.set()

    async def run(self) -> None:
        while True:
            self._wake.clear()  # before the pass: a kick during it isn't lost (review)
            try:
                for row in self.k3s.rows():
                    if row["state"] in ("ready", "upgrading", "growing"):  # K5g
                        try:
                            await self.sync(row["project"])
                        except Exception as e:  # noqa: BLE001 - one cluster never stops the rest
                            log.warning("k3s addresses in %s: %s", row["project"], e)
            except Exception:  # never ends quietly (review)
                log.exception("k3s addresses")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), self.interval)

    def state(self, project: str) -> State:
        return self.states.get(project) or State()

    async def next_free(self, project: str, network: str) -> tuple[str | None, str]:
        """The services pools' next free address, for the pages: asked of LXD at most once
        in ``NEXT_TTL`` per cluster (every viewer's page asks; review)."""
        hit = self._next.get(project)
        if hit and time.monotonic() - hit[0] < NEXT_TTL:
            return hit[1]
        now = time.monotonic()  # not one just chosen for a deploy (review)
        held = [f"{a}/32" for a, t in self._held.get(project, {}).items() if now - t < HELD]
        got = await self.k3s.next_address(project, network, "services", skip=held)
        self._next[project] = (now, got)
        return got

    async def choose(
        self, project: str, network: str, hold: bool = True, skip: Iterable[str] = ()
    ) -> str | None:
        """An address for a deploy to name now (D116: a template's slots need it before
        its Service exists): asked of LXD, not the pages' cache, skipping those other
        Services ask for and those chosen for deploys in the last ``HELD`` seconds whose
        Service hasn't asked yet, so two quick deploys never pick the same one (review).
        A preview only looks (``hold=False``): held, its own deploy would skip it (live)."""
        async with self.k3s._pick_lock:
            now = time.monotonic()
            # the live record, pruned in place: a copy written back after the awaits below
            # would bring back a hold another step ended meanwhile (review)
            held = self._held.setdefault(project, {})
            for a in [a for a, t in held.items() if now - t >= HELD]:
                del held[a]
            try:
                services = (await self.k3s.stacks.client(project).get("/api/v1/services")).get(
                    "items"
                ) or []
            except (KubeError, ValueError):
                services = []
            asked = {w.requested for w in wanted(services, None) if w.requested}
            got, _ = await self.k3s.next_address(  # skip: a template's own other addresses
                project, network, "services", skip=[f"{a}/32" for a in {*asked, *held, *skip}]
            )
            if got and hold:
                held[got] = now
            self._next.pop(project, None)  # the pages' next free has moved on
            return got

    async def taken(
        self,
        project: str,
        address: str,
        own: tuple[str, str],
        mine: Iterable[str] = (),
        web: str | None = None,
    ) -> str:
        """Why a deploy can't name ``address`` (owner, 2026-12-21: a typed address is
        checked too): another Service asks for it or has it, or another deploy chose it
        in the last ``HELD`` seconds. ``own``: the app's own Service (namespace, name);
        ``mine``: addresses this deploy chose itself. "" when it's free to ask for."""
        async with self.k3s._pick_lock:
            try:
                services = (await self.k3s.stacks.client(project).get("/api/v1/services")).get(
                    "items"
                ) or []
            except (KubeError, ValueError):
                services = []
            if web and address == web:  # Traefik's, left out of wanted() below (review)
                return f"{address} is the cluster's web address: {LEAVE_EMPTY}"
            # the web address on (``web`` not None): Traefik's Service counts too, by the
            # address asked for or the one it has, even when that was chosen for it (review)
            for w in wanted(services, web):
                if address not in (w.requested, w.current):
                    continue
                if (w.namespace, w.name) == own:  # the app's own: an edit keeps it, and
                    self._held.get(project, {}).pop(address, None)  # its hold is over
                    return ""
                app = w.name.removesuffix(PUBLIC) if w.name.endswith(PUBLIC) else w.name
                return f"{address} is another app's ({w.namespace}/{app}): {LEAVE_EMPTY}"
            when = self._held.get(project, {}).get(address)
            if when is not None and time.monotonic() - when < HELD and address not in mine:
                return f"{address} was just chosen for another deploy: {LEAVE_EMPTY}"
            return ""

    def release(self, project: str, address: str) -> None:
        """A deploy that chose ``address`` and made nothing gives it back (review: held, a
        retry on a one-address pool would find none free)."""
        self._held.get(project, {}).pop(address, None)

    def _lock(self, project: str) -> asyncio.Lock:
        return self._locks.setdefault(project, asyncio.Lock())

    async def sync(self, project: str) -> State:
        """One pass over a cluster's Services: made, changed, removed as they ask."""
        async with self._lock(project):
            return await self._sync(project)

    async def _sync(self, project: str) -> State:
        row = self.k3s.row(project)
        if row is None:
            self.states.pop(project, None)
            return State()
        state = self.states.setdefault(project, State())
        if row["state"] not in ("ready", "upgrading", "growing"):  # being deleted: hands off
            return state
        network = row["network"]
        try:
            k = self.k3s.stacks.client(project)
            services = (await k.get("/api/v1/services")).get("items") or []
            nodes = targets((await k.get("/api/v1/nodes")).get("items") or [])
            slices = await k.get("/apis/discovery.k8s.io/v1/endpointslices")
            ops = self.k3s._ops()
            lbs = await ops.load_balancers(project, network)
        except (KubeError, LXDError, ValueError) as e:  # changes nothing (see above)
            state.at, state.error = self.clock(), f"{type(e).__name__}: {e}"
            return state
        ours = {_tag(lb, TAG_UID): lb for lb in lbs if _tag(lb, TAG_CLUSTER) == project}
        wants = wanted(services, row["web_address"] if row.get("web") else None)
        held = self._held.get(project, {})
        for w in wants:  # a deploy's chosen address, now its Service's: no longer held
            held.pop(w.requested, None)
        on = pods_on(slices.get("items") or [])
        # gone first: a re-made Service asking for its old address finds it free (review)
        live = {w.uid for w in wants if not w.why}
        by_uid = {str((s.get("metadata") or {}).get("uid")): s for s in services}
        for uid in [u for u in ours if u not in live]:
            await self._delete(ops, project, network, ours.pop(uid))
            if svc := by_uid.get(uid):  # still there (web switched off): its address goes too
                meta = svc.get("metadata") or {}
                path = (
                    f"/api/v1/namespaces/{meta.get('namespace')}/services/{meta.get('name')}/status"
                )
                try:
                    await k.patch(path, {"status": {"loadBalancer": {"ingress": None}}})
                except KubeError as e:
                    log.warning("k3s in %s: clearing %s's address: %s", project, path, e)
        seen: dict[str, dict[str, Any]] = {}
        count = len(ours)
        for w in wants:
            these = (
                {n: ip for n, ip in nodes.items() if n in on.get(w.key, set())}
                if w.local
                else nodes
            )
            lb = ours.get(w.uid)
            if lb is None and not w.why and count >= MAX_PER_CLUSTER:
                w.why = f"a cluster has at most {MAX_PER_CLUSTER} Services on addresses"
            seen[w.key] = await self._one(ops, k, project, network, w, these, lb)
            if lb is None and seen[w.key]["address"]:
                count += 1
        state.at, state.error, state.services = self.clock(), "", seen
        await self._web(k, self.k3s.row(project, with_secrets=True) or row, state)
        return state

    async def _web(self, k: Any, row: dict[str, Any], state: State) -> None:
        """The cluster's web objects (K4b): applied when its settings change, and until
        everything is in place (cert-manager takes a minute to start)."""
        want = web.key(row)
        fresh = self.clock() - state.web_at < WEB_AGAIN
        acme = web.acme_on(row) and bool(row.get("web"))
        if not acme:
            state.acme_state = ""  # off: nothing stale shown (review)
        if state.web_key == want and not state.web_step and fresh:
            if acme and state.acme_state:  # only its account looked at again (review)
                with contextlib.suppress(KubeError):
                    state.acme_state = await web.acme_state(k)
            return
        state.web_at = self.clock()
        try:
            state.web_step = await web.sync(k, row)
            state.web_error = ""
            if acme and not state.web_step:
                state.acme_state = await web.acme_state(k)
                sig = web.dns_signature(row)
                if state.dns_sig and sig != state.dns_sig:
                    # the new issuer is in place: what was stuck on the old zone or key
                    # starts afresh now, not after cert-manager's back-off (review)
                    await certs.retry_issuer(k, web.LETSENCRYPT)
                state.dns_sig = sig
        except Exception as e:  # noqa: BLE001 - said on the page; tried again next pass
            state.web_step, state.web_error = "", f"{type(e).__name__}: {e}"
            return
        state.web_key = want

    async def _one(
        self,
        ops: Ops,
        k: Any,
        project: str,
        network: str,
        w: Want,
        nodes: dict[str, str],
        lb: dict[str, Any] | None,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "namespace": w.namespace,
            "name": w.name,
            "ports": [f"{p}/{proto.upper()}" for proto, p, _ in w.ports],
            "address": lb["listen_address"] if lb else "",
            "error": w.why,
        }
        if w.why:
            return out
        if not nodes:
            out["error"] = (
                "no node has its pods ready (externalTrafficPolicy Local)"
                if w.local
                else "no node is ready to take its traffic"
            )
            return out
        want = body(project, w, nodes)
        try:
            if lb and w.requested and lb["listen_address"] != w.requested:
                # it asks for another now: made there first, the old one kept until then
                address, why = await self._place(ops, project, network, w, want)
                if not address:
                    out["error"] = f"kept on {lb['listen_address']}: {why}"
                    return out
                await self._delete(ops, project, network, lb)
            elif lb is None:
                address, why = await self._place(ops, project, network, w, want)
                if not address:
                    out["error"] = why
                    return out
            else:
                address = lb["listen_address"]
                if not same(lb, want):
                    await ops.put_load_balancer(project, network, address, want)
            out["address"] = address
            if w.current != address:
                path = f"/api/v1/namespaces/{w.namespace}/services/{w.name}/status"
                await k.patch(path, {"status": {"loadBalancer": {"ingress": [{"ip": address}]}}})
        except Exception as e:  # noqa: BLE001 - said for this Service; the others go on
            out["error"] = f"{type(e).__name__}: {e}"
        return out

    async def _place(
        self, ops: Ops, project: str, network: str, w: Want, want: dict[str, Any]
    ) -> tuple[str, str]:
        """Its load balancer on the address it asks for (in a services pool of the
        project's), else the next free one; one pick at a time, as for the API's."""
        self._next.pop(project, None)
        async with self.k3s._pick_lock:
            if w.requested:
                why = await self.k3s.in_pool(project, network, "services", w.requested)
                if why:
                    return "", why
                return (
                    (w.requested, "")
                    if await self._make(ops, project, network, w.requested, want)
                    else ("", f"{w.requested} is in use")
                )
            tried: set[str] = set()
            for _ in range(PICK_TRIES):
                address, why = await self.k3s.next_address(project, network, "services", tried)
                if address is None:
                    return "", why
                if await self._make(ops, project, network, address, want):
                    return address, ""
                tried.add(address)
        return "", f"the addresses tried were all in use: {sorted(tried)}"

    async def _make(
        self, ops: Ops, project: str, network: str, address: str, want: dict[str, Any]
    ) -> bool:
        try:
            await ops.make_load_balancer(project, network, {"listen_address": address, **want})
        except LXDError as e:
            if not any(t in str(e) for t in IN_USE):
                raise
            return False
        log.info("k3s in %s: %s on %s", project, want["config"][TAG_SERVICE], address)
        return True

    async def _delete(self, ops: Ops, project: str, network: str, lb: dict[str, Any]) -> None:
        self._next.pop(project, None)
        await ops.delete_lb(project, network, lb["listen_address"])
        log.info("k3s in %s: %s's load balancer removed", project, _tag(lb, TAG_SERVICE))

    async def remove_all(self, ops: Ops, project: str, network: str) -> None:
        """The cluster is going: each of its Services' load balancers too. Under the
        cluster's lock, so a pass can't make one meanwhile (review); a network that's
        gone has none."""
        async with self._lock(project):
            try:
                found = await ops.load_balancers(project, network)
            except LXDError as e:
                if e.status != 404:
                    raise
                found = []
            for lb in found:
                if _tag(lb, TAG_CLUSTER) == project:
                    await ops.delete_lb(project, network, lb["listen_address"])
            self.states.pop(project, None)
            self._next.pop(project, None)
