"""Ceph care's API (D110): ``/api/experimental/cephcare``."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter

from mcui.api.deps import ClusterReadDep, ServicesDep
from mcui.experimental.cephcare import health as hc
from mcui.experimental.cephcare.ceph import (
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


class Shared:
    """The last answer, and one run at a time to make it: every reader within ``FRESH``
    seconds gets the same one."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.at = 0.0
        self.value: dict[str, Any] | None = None

    async def get(self, make: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
        async with self.lock:
            if self.value is None or time.monotonic() - self.at >= FRESH:
                self.value = await make()
                self.at = time.monotonic()
            return self.value


@dataclass
class Care:
    """Ceph care's state while it's on: its ceph runner and the shared answers."""

    ceph: Ceph
    status: Shared = field(default_factory=Shared)
    health: Shared = field(default_factory=Shared)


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
