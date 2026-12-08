"""Ceph care's API (D110): ``/api/experimental/cephcare``."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter

from mcui.api.deps import ClusterReadDep, ServicesDep
from mcui.experimental.cephcare import capacity as cp
from mcui.experimental.cephcare import health as hc
from mcui.experimental.cephcare.ceph import (
    CAPS,
    Ceph,
    CephError,
    NotSetUp,
    custom_command,
    keyring_path,
    mon_addresses,
    read_key,
)

if TYPE_CHECKING:
    from mcui.services import Services

router = APIRouter(prefix="/api/experimental/cephcare")
NAME = "cephcare"
FRESH = 10  # seconds a status answer is reused: every reader shares one run (review)
FRESH_CAPACITY = 60  # space changes slowly, and it takes eight ceph runs


class Shared:
    """The last answer, and one run at a time to make it: every reader within ``FRESH``
    seconds gets the same one."""

    def __init__(self, fresh: float = FRESH) -> None:
        self.lock = asyncio.Lock()
        self.fresh = fresh
        self.at = 0.0
        self.value: dict[str, Any] | None = None

    async def get(self, make: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
        async with self.lock:
            # a failed answer is kept only briefly: the fix (a key, a port) shows soon (review)
            fresh = min(self.fresh, FRESH) if self.value and self.value.get("error") else self.fresh
            if self.value is None or time.monotonic() - self.at >= fresh:
                self.value = await make()
                self.at = time.monotonic()
            return self.value


@dataclass
class Care:
    """Ceph care's state while it's on: its ceph runner and the shared answers."""

    ceph: Ceph
    status: Shared = field(default_factory=Shared)
    health: Shared = field(default_factory=Shared)
    capacity: Shared = field(default_factory=lambda: Shared(FRESH_CAPACITY))


def make(services: Services) -> Care:
    def mons() -> list[str]:
        c = services.collector
        last = c.ceph_last if c is not None else None
        if last is None or not last.ok:
            return []
        return mon_addresses([s.labels for s in last.exposition.by_name("ceph_mon_metadata")])

    return Care(Ceph(mons))


def _care(services: Services) -> Care:
    care = services.experimental.get(NAME)
    return care if isinstance(care, Care) else make(services)


@router.get("/status")
async def status(_: ClusterReadDep, services: ServicesDep) -> dict[str, Any]:
    """What Ceph care needs and whether it has it: the command, the key, the monitors, and
    one ``ceph status`` through them. The key's secret is never sent. Answers for
    ``FRESH`` seconds are shared, so readers never start more ceph processes than one."""
    care = _care(services)
    return await care.status.get(lambda: _status(care.ceph))


@router.get("/health")
async def health(_: ClusterReadDep, services: ServicesDep) -> dict[str, Any]:
    """Ceph's health checks, each explained (what it means, why it matters, what to do),
    and what Ceph is doing now. ``error`` says why there's nothing, e.g. no key yet."""
    care = _care(services)
    return await care.health.get(lambda: _health(care.ceph))


async def _health(ceph: Ceph) -> dict[str, Any]:
    try:
        detail = await ceph.run("health", "detail")
    except CephError as e:
        return {"error": str(e), **hc.health(None, None)}
    try:  # the checks are the main part: keep them if only the status fails (review)
        st = await ceph.run("status")
    except CephError as e:
        return {"error": str(e), **hc.health(detail, None)}
    return {"error": "", **hc.health(detail, st)}


async def _status(ceph: Ceph) -> dict[str, Any]:
    path = keyring_path()
    out: dict[str, Any] = {
        "command": "ceph (replaced for development)" if custom_command() else "ceph",
        "caps": CAPS,  # what the key should be allowed: the page's set-up command uses it
        "keyring": {"path": str(path) if path else "", "ok": False, "client": "", "problem": ""},
        "client_version": "",
        "mons": len(ceph._mons()),
        "connected": False,
        "error": "",
        "cluster": None,
    }
    try:
        key = read_key(path)
        out["keyring"].update(ok=True, client=key.client)
    except NotSetUp as e:
        out["keyring"]["problem"] = str(e)
    try:
        out["client_version"] = await ceph.version()
    except CephError as e:
        out["error"] = str(e)
        return out
    if not out["keyring"]["ok"]:
        return out
    try:
        st = await ceph.run("status")
        versions = await ceph.run("versions")
    except CephError as e:
        out["error"] = str(e)
        return out
    out["connected"] = True
    out["cluster"] = {
        "fsid": str((st or {}).get("fsid") or ""),
        "health": str(((st or {}).get("health") or {}).get("status") or ""),
        "versions": sorted(((versions or {}).get("overall") or {}).keys()),
    }
    return out


@router.get("/capacity")
async def capacity(_: ClusterReadDep, services: ServicesDep) -> dict[str, Any]:
    """Where the space goes and why one disk fills first: every disk against its fair
    share, what still fits before the first warning, space a member can't use, what a
    failed disk would do, and the balancer's view, each in plain words. Shared for
    ``FRESH_CAPACITY`` seconds."""
    care = _care(services)
    return await care.capacity.get(lambda: _capacity(care.ceph))


# what C2 reads; the optional ones may fail (a module off, an older Ceph): without them the
# page says less, but still says the rest. The PGs are only the main pool's (review: all of
# a big cluster's would be tens of MB every minute).
NEEDED = (
    ("osd", "df", "tree"),
    ("df", "detail"),
    ("osd", "dump"),
    ("osd", "crush", "rule", "dump"),
)
OPTIONAL = (
    ("balancer", "status"),
    ("osd", "pool", "autoscale-status"),
    ("config", "get", "mgr", "mgr/balancer/upmap_max_deviation"),
)


async def _all(ceph: Ceph, runs: list[tuple[str, ...]], optional: bool) -> list[Any]:
    """Run them (two at a time, the runner's limit). A needed one failing cancels the rest,
    so they don't hold the slots status and health share (review); an optional one
    failing gives None."""

    async def one(args: tuple[str, ...]) -> Any:
        try:
            return await ceph.run(*args)
        except NotSetUp:
            raise
        except CephError:
            if optional:
                return None
            raise

    try:
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(one(a)) for a in runs]
    except* CephError as eg:
        raise eg.exceptions[0] from None
    return [t.result() for t in tasks]


async def _capacity(ceph: Ceph) -> dict[str, Any]:
    try:
        needed = await _all(ceph, list(NEEDED), optional=False)
        pool = cp.main_pool(needed[1])
        more = await _all(
            ceph, [*OPTIONAL, *([("pg", "ls-by-pool", pool)] if pool else [])], optional=True
        )
    except CephError as e:
        return {"error": str(e), **cp.capacity(*([None] * 8))}
    pgs = more[3] if len(more) > 3 else None
    tree, df, dump, rules = needed
    balancer, autoscale, deviation = more[:3]
    return {"error": "", **cp.capacity(tree, df, dump, rules, balancer, autoscale, deviation, pgs)}
