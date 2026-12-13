"""What's protected and how fresh its copies are (D114): LXD's cluster links, the projects
taking part in replication (``replica_mode``, ``replica.cluster``), their replicators, and
on a standby whether it's ready to take over. Read when asked (pages, the alert round),
reused for a few seconds; the age of each protected project's last good copy is written
to the metric store at most once a minute, for its graph."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx

from mcui.lxd.client import LXDClient, LXDError
from mcui.metrics.store import MetricStore, Sample
from mcui.replication import readiness
from mcui.replication.inventory import needs
from mcui.replication.peers import PeerError, PeerStore
from mcui.replication.peers import call as peer_call
from mcui.replication.readiness import name_of
from mcui.replication.schedule import interval

log = logging.getLogger(__name__)

NEEDS = ("cluster_links", "replicators", "project_replica_mode")  # LXD 6.10+
FRESH = 15.0  # seconds a read is reused (pages and the alert round share it)
HISTORY_EVERY = 60.0
PEER_FRESH = 60.0  # seconds the paired apps' inventories are reused
PEER_DEADLINE = 12.0  # a whole call to a paired app, at most
AGE = "mcui_replication_age_seconds"  # the last good copy's age, per project
# LXD 6.10.3's last_run_status, seen live: "Completed", "Failed" (DR rig, 2026-12-13);
# only a failure word counts as failing, so a new success word never raises alarms
FAILED_RUNS = {"failed", "failure", "error", "cancelled"}


def when(text: str | None) -> float | None:
    """An LXD time as seconds, or None for none (LXD's zero time is "never")."""
    if not text or text.startswith("0001-01-01"):
        return None
    # nanoseconds: Python 3.12 reads at most six digits of a fraction
    text = re.sub(r"(\.\d{6})\d+", r"\1", text).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _replicator(r: dict[str, Any]) -> dict[str, Any]:
    config = r.get("config") or {}
    status = str(r.get("last_run_status") or "")
    schedule = str(config.get("schedule") or "")
    return {
        "name": r.get("name", ""),
        "link": config.get("cluster", ""),
        "schedule": schedule,
        "interval": interval(schedule),
        "last_run_at": when(r.get("last_run_at")),
        "last_run_status": status,
        "failed": status.lower() in FAILED_RUNS,
        "warning": "",  # LXD's warning for its last failed run, if any
        "last_success_at": when(r.get("last_success_at")),
        "oldest_snapshot_at": when(r.get("last_success_oldest_snapshot_at")),
    }


def judge(p: dict[str, Any], now: float) -> None:
    """A protected project's state from its replicators, set on it: ``last_good`` (the
    newest copy every replicator has made: the oldest of their last successes), its
    ``age``, the schedule's ``interval`` and ``state``:
    ok, failing, never (not copied yet), manual (no schedule), unprotected (live here with
    nothing copying it out), standby."""
    reps = p["replicators"]
    p["last_good"] = p["age"] = p["interval"] = None
    if p["role"] == "standby":
        p["state"] = "standby"
        return
    if not reps:
        p["state"] = "unprotected"
        return
    # age and lateness from the scheduled replicators (review: a manual one beside them,
    # run now and then, isn't late); from all of them when none has a schedule
    timed = [r for r in reps if r["interval"]] or reps
    goods = [r["last_success_at"] for r in timed]
    if None not in goods:
        p["last_good"] = min(g for g in goods if g is not None)
        p["age"] = max(0.0, now - p["last_good"])
    intervals = [r["interval"] for r in timed if r["interval"]]
    p["interval"] = max(intervals) if intervals else None
    if any(r["failed"] for r in reps):
        p["state"] = "failing"
    elif p["last_good"] is None:
        p["state"] = "never"
    elif p["interval"] is None:
        p["state"] = "manual"
    else:
        p["state"] = "ok"


async def missing(
    lxd: LXDClient, project: str, there: dict[str, Any], inv: dict[str, Any]
) -> list[dict[str, Any]]:
    """This leader's instances that aren't on the standby, each with what the standby
    lacks for it (as LXD refuses to copy those, live 2026-12-13); none found means LXD
    didn't say and nothing obvious is missing (not copied yet, or another reason)."""
    copied = {i["name"] for i in there.get("instances") or []}
    profiles = {p["name"] for p in there.get("profiles") or []}
    nets: dict[str, dict[str, str]] = there.get("networks") or {}
    pools = set(inv.get("pools") or [])
    out = []
    for inst in await lxd.get("/1.0/instances", project=project, recursion="1") or []:
        if inst["name"] in copied:
            continue
        reasons = [
            f"profile {p} isn't in the project there"
            for p in inst.get("profiles") or []
            if p not in profiles
        ]
        need = needs(inst.get("expanded_devices") or {})
        for n in need["networks"]:
            if n["name"] not in nets:
                reasons.append(f"network {n['name']} doesn't exist there")
                continue
            for fam in ("ipv4", "ipv6"):
                fits = readiness.fits(n[fam], nets[n["name"]].get(fam, ""))
                if n[fam] and fits is False:
                    reasons.append(
                        f"fixed address {n[fam]} is outside network {n['name']}'s subnet there"
                    )
        reasons += [
            f"storage pool {p} doesn't exist there" for p in need["pools"] if p not in pools
        ]
        out.append({"instance": inst["name"], "reasons": sorted(set(reasons))})
    return out


def running(there: dict[str, Any] | None) -> int | None:
    """How many of the other side's instances of a project are running (or frozen), or
    None when it doesn't say (an older app): never "stopped" on no evidence."""
    insts = (there or {}).get("instances") or []
    if any("status" not in i for i in insts):
        return None
    return sum(1 for i in insts if i.get("status") in ("Running", "Frozen"))


def check_inventory(inv: dict[str, Any]) -> dict[str, Any]:
    """A paired app's inventory, its shape checked (review: an odd answer from the other
    side must never break this side's pages)."""
    projects = inv.get("projects")
    if not isinstance(projects, dict) or not isinstance(inv.get("pools", []), list):
        raise PeerError("its inventory isn't shaped as expected")
    for name, p in projects.items():
        ok = (
            isinstance(name, str)
            and isinstance(p, dict)
            and isinstance(p.get("role", ""), str)
            and isinstance(p.get("instances", []), list)
            and all(
                isinstance(i, dict) and isinstance(i.get("name"), str)
                for i in p.get("instances", [])
            )
            and isinstance(p.get("profiles", []), list)
            and all(
                isinstance(x, dict) and isinstance(x.get("name"), str)
                for x in p.get("profiles", [])
            )
            and isinstance(p.get("networks", {}), dict)
            and isinstance(p.get("features", {}), dict)
        )
        if not ok:
            raise PeerError(f"its inventory of {str(name)[:40]!r} isn't shaped as expected")
    return inv


class Replication:
    def __init__(
        self,
        lxd: LXDClient | None,
        metrics: MetricStore | None,
        enabled: Callable[[], bool],
        clock: Callable[[], float] = time.time,
        ticks: Callable[[], float] = time.monotonic,
    ) -> None:
        self.lxd = lxd
        self.metrics = metrics
        self.enabled = enabled
        self.clock = clock
        self.ticks = ticks  # freshness, which a wall-clock step mustn't upset (review)
        self._failed: tuple[float, Exception] | None = None
        self._peer_task: asyncio.Task[None] | None = None
        self._peer_at = -PEER_FRESH  # never refreshed
        self._peer_state: dict[str, Any] = {"seen": {}, "offers": [], "projects": {}}
        self.peers: PeerStore | None = None  # the pairings with other apps (R2), from setup
        self.transport: httpx.AsyncBaseTransport | None = None  # for tests: the peer's app
        self._lock = asyncio.Lock()
        self._view: dict[str, Any] | None = None
        self._at = 0.0
        self._written = 0.0
        self._supported: bool | None = None

    def forget(self) -> None:
        """Switched on or off, or changed from the app: read afresh next time."""
        self._view = None
        self._supported = None
        self._peer_at = -PEER_FRESH

    async def supported(self) -> bool:
        """LXD has cluster links, replicators and replica modes (6.10, MicroCloud 3.4).
        Once yes, it stays yes; no is asked again (an upgrade)."""
        if self._supported:
            return True
        if self.lxd is None:
            return False
        info = await self.lxd.get("/1.0")
        have = set(info.get("api_extensions") or [])
        self._supported = all(x in have for x in NEEDS)
        return self._supported

    async def read(self) -> dict[str, Any]:
        """Links and protected projects, at most FRESH seconds old, with what the paired
        apps last said (refreshed in the background)."""
        view = await self._base()
        self._kick()
        return self._enrich(view)

    async def _base(self) -> dict[str, Any]:
        async with self._lock:
            tick, now = self.ticks(), self.clock()
            if self._view is not None and tick - self._at < FRESH:
                return self._view
            # a failed read is said again for FRESH seconds rather than retried by every
            # waiter in turn (review)
            if self._failed is not None and tick - self._failed[0] < FRESH:
                raise self._failed[1]
            try:
                view = await self._read(now)
            except Exception as e:
                self._failed = (tick, e)
                raise
            self._view, self._at, self._failed = view, tick, None
        await self._history(view, tick, now)
        return view

    async def _read(self, now: float) -> dict[str, Any]:
        if not await self.supported():
            return {"supported": False, "links": [], "projects": [], "read_at": now}
        assert self.lxd is not None  # noqa: S101 - supported() says so
        lxd = self.lxd
        links_raw, projects_raw, warnings = await asyncio.gather(
            lxd.get("/1.0/cluster/links", recursion="1"),
            lxd.get("/1.0/projects", recursion="1"),
            lxd.get("/1.0/warnings", recursion="1"),
        )
        # LXD's "Replicator run failed" warnings, by replicator URL: the only place it says
        # how much of a run failed ("Replication of 1 out of 2 instances failed", live)
        said = {
            w.get("entity_url", ""): str(w.get("last_message") or "")
            for w in warnings or []
            if w.get("type") == "Replicator run failed" and w.get("status") != "resolved"
        }
        projects = []
        for pr in projects_raw or []:
            config = pr.get("config") or {}
            mode = str(pr.get("replica_mode") or "")
            link = config.get("replica.cluster", "")
            if mode not in ("leader", "standby") and not link:
                continue
            projects.append(
                {
                    "project": pr["name"],
                    "role": mode if mode in ("leader", "standby") else "",
                    "link": link,
                    "config": config,
                }
            )

        async def one(p: dict[str, Any]) -> dict[str, Any]:
            config = p.pop("config")
            checks = readiness.settings_checks(config)
            p["copies"] = None
            try:
                reps = await lxd.get("/1.0/replicators", project=p["project"], recursion="1")
            except LXDError as e:  # one project never stops the rest (review)
                log.info("replicators of %s: %s", p["project"], e)
                reps = None
                checks.append(readiness.unread(e))
            p["replicators"] = [_replicator(r) for r in reps or []]
            for r in p["replicators"]:
                if r["failed"]:
                    r["warning"] = said.get(
                        f"/1.0/replicators/{r['name']}?project={p['project']}", ""
                    )
            judge(p, now)
            if reps is None and p["role"] != "standby":
                p["state"] = "unread"
            if p["role"] == "standby":
                try:
                    p["copies"], found = await readiness.standby_checks(lxd, p["project"])
                    checks += found
                except Exception as e:  # noqa: BLE001 - one project never stops the rest
                    log.info("replication readiness of %s: %s", p["project"], e)
                    checks.append(readiness.unread(e))
            p["checks"] = readiness.mark(checks)
            return p

        found = await asyncio.gather(*(one(p) for p in projects))
        links = []
        for ln in links_raw or []:
            used = ln.get("used_by") or []
            addresses = (ln.get("config") or {}).get("volatile.addresses", "")
            links.append(
                {
                    "name": ln.get("name", ""),
                    "description": ln.get("description", ""),
                    "type": ln.get("type", ""),
                    "addresses": [a for a in addresses.split(",") if a],
                    "projects": sorted(name_of(u) for u in used if u.startswith("/1.0/projects/")),
                    "replicators": sum(1 for u in used if u.startswith("/1.0/replicators/")),
                }
            )
        return {
            "supported": True,
            "links": sorted(links, key=lambda x: x["name"]),
            "projects": sorted(found, key=lambda x: x["project"]),
            "read_at": now,
        }

    # --- the paired apps (R2): fetched in the background, never inside a read ---------

    def _kick(self) -> None:
        """Start a refresh of the paired apps' inventories if they're stale and none runs:
        a page or the alert round never waits on another site (review: a site that's
        down is exactly when the page is wanted)."""
        if self.peers is None or (self._peer_task is not None and not self._peer_task.done()):
            return
        if self.ticks() - self._peer_at < PEER_FRESH:
            return
        self._peer_task = asyncio.create_task(self.refresh_peers())

    async def refresh_peers(self) -> None:
        """Each paired app's inventory, what each leader here is missing there, and the
        projects offered to accept here; kept for the next reads."""
        self._peer_at = self.ticks()
        try:
            self._peer_state = await self._peers()
        except Exception as e:  # noqa: BLE001 - a background refresh never ends badly
            log.info("replication peers: %s", e)

    def _enrich(self, view: dict[str, Any]) -> dict[str, Any]:
        """The view with the last peer refresh in it (copies: the cached view stays)."""
        st = self._peer_state
        if not view.get("supported") or (not st["seen"] and not self._pairs()):
            return view
        projects = []
        for p in view["projects"]:
            extra = st["projects"].get(p["project"])
            projects.append({**p, **extra} if extra and p.get("link") == extra["link"] else p)
        return {**view, "projects": projects, "peers": st["seen"], "offers": st["offers"]}

    def note_peer(self, project: str, role: str) -> None:
        """What a step just learnt live about the other side's role for a project, kept
        until the next refresh (review: a cached "leader" after a switchover raised a
        false "live on both")."""
        extra = self._peer_state["projects"].get(project)
        if extra is not None:
            peer = {k: v for k, v in extra["peer"].items() if k != "unreachable"}
            extra["peer"] = {**peer, "role": role}

    def _pairs(self) -> list[Any]:
        if self.peers is None:
            return []
        return [p for p in self.peers.all() if p.state == "active" and p.peer_url]

    async def _peers(self) -> dict[str, Any]:
        lxd = self.lxd
        pairs = self._pairs()
        empty: dict[str, Any] = {"seen": {}, "offers": [], "projects": {}}
        if lxd is None or not pairs:
            return empty
        store = self.peers
        assert store is not None  # noqa: S101 - _pairs says so

        async def one(p: Any) -> tuple[str, dict[str, Any] | None, str]:
            def repin(fp: str) -> None:
                store.repin(p.id, fp)

            try:
                got = await asyncio.wait_for(
                    peer_call(
                        p,
                        "GET",
                        "/api/replication/peer/inventory",
                        clock=store.clock,
                        transport=self.transport,
                        repin=repin,
                    ),
                    timeout=PEER_DEADLINE,
                )
                return p.link, check_inventory(got), ""
            except TimeoutError:
                return p.link, None, f"no answer within {PEER_DEADLINE:.0f} s"
            except PeerError as e:
                return p.link, None, str(e)
            except Exception as e:  # noqa: BLE001 - a peer's odd answer is its error, said
                return p.link, None, f"its answer wasn't understood ({type(e).__name__})"

        results = await asyncio.gather(*(one(p) for p in pairs))
        projects_raw = await lxd.get("/1.0/projects", recursion="1") or []
        local = {pr["name"]: pr for pr in projects_raw}
        seen: dict[str, Any] = {}
        offers: list[dict[str, Any]] = []
        extras: dict[str, dict[str, Any]] = {}
        out: dict[str, Any] = {"seen": seen, "offers": offers, "projects": extras}
        for link, inv, err in results:
            seen[link] = {"state": "error" if inv is None else "ok", "error": err}
            if inv is None:
                # its projects here still say so: the take-over dialog then says "doesn't
                # answer", not "isn't linked" (docs review)
                for name, pr in local.items():
                    if (pr.get("config") or {}).get("replica.cluster") == link:
                        extras[name] = {
                            "link": link,
                            # no error text: it names the other app's address, and project
                            # users read this (review); cluster roles have it in "peers"
                            "peer": {
                                "link": link,
                                "role": "",
                                "running": None,
                                "unreachable": True,
                            },
                        }
                continue
            for name, there in inv["projects"].items():
                if there.get("role") != "standby" and name not in local:
                    offers.append({"link": link, "project": name, "role": there.get("role", "")})
            for name, pr in local.items():
                if (pr.get("config") or {}).get("replica.cluster") != link:
                    continue
                there = inv["projects"].get(name)
                extra: dict[str, Any] = {
                    "link": link,
                    "peer": {
                        "link": link,
                        # "" is kept for "doesn't answer": an answering side with no mode is "none"
                        "role": (there.get("role", "") or "none") if there else "absent",
                        # failing back: the copy back waits for the other side to stop
                        "running": running(there),
                    },
                }
                if pr.get("replica_mode") == "leader" and there is not None:
                    try:
                        extra["missing"] = await missing(lxd, name, there, inv)
                    except Exception as e:  # noqa: BLE001 - said, never stops the rest
                        log.info("missing copies of %s: %s", name, e)
                extras[name] = extra
        return out

    async def project(self, name: str) -> dict[str, Any]:
        """One project's protection (role "" and state "none" when it isn't protected)."""
        view = await self.read()
        for p in view["projects"]:
            if p["project"] == name:
                return {"supported": view["supported"], **p}
        return {
            "supported": view["supported"],
            "project": name,
            "role": "",
            "link": "",
            "replicators": [],
            "state": "none",
            "last_good": None,
            "age": None,
            "interval": None,
            "copies": None,
            "checks": [],
        }

    async def _history(self, view: dict[str, Any], tick: float, now: float) -> None:
        if self.metrics is None or (self._written and tick - self._written < HISTORY_EVERY):
            return
        self._written = tick
        samples = [
            Sample(AGE, {"project": p["project"]}, p["age"])
            for p in view["projects"]
            if p["age"] is not None
        ]
        if samples:
            try:
                await self.metrics.write(int(now), samples)
            except Exception as e:  # noqa: BLE001 - history never stops a read
                log.info("replication history: %s", e)
