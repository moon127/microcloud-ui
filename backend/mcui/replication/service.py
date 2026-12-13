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

from mcui.lxd.client import LXDClient, LXDError
from mcui.metrics.store import MetricStore, Sample
from mcui.replication import readiness
from mcui.replication.readiness import name_of
from mcui.replication.schedule import interval

log = logging.getLogger(__name__)

NEEDS = ("cluster_links", "replicators", "project_replica_mode")  # LXD 6.10+
FRESH = 15.0  # seconds a read is reused (pages and the alert round share it)
HISTORY_EVERY = 60.0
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
        self._lock = asyncio.Lock()
        self._view: dict[str, Any] | None = None
        self._at = 0.0
        self._written = 0.0
        self._supported: bool | None = None

    def forget(self) -> None:
        """Switched on or off: read afresh next time."""
        self._view = None
        self._supported = None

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
        """Links and protected projects, at most FRESH seconds old."""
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
