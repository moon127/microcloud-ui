"""Ceph care's API (D110): ``/api/experimental/cephcare``."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter

from mcui.api.deps import ClusterReadDep, ServicesDep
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


class Status:
    """The last status, and one run at a time to make it."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.at = 0.0
        self.value: dict[str, Any] | None = None


@dataclass
class Care:
    """Ceph care's state while it's on: its ceph runner and the shared status."""

    ceph: Ceph
    status: Status = field(default_factory=Status)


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
    cache = care.status
    async with cache.lock:
        if cache.value is None or time.monotonic() - cache.at >= FRESH:
            cache.value = await _status(care.ceph)
            cache.at = time.monotonic()
        return cache.value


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
