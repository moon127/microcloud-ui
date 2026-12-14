"""Is a project ready to take over here? (D114) What its instances need that this cloud
lacks: worked out on the standby from the copies themselves (they carry their config), so
nothing crosses between the two apps. On the leader, only what the project's own settings
say (LXD's limits the guide names)."""

from __future__ import annotations

import ipaddress
from typing import Any
from urllib.parse import unquote, urlsplit

from mcui.lxd.client import LXDClient


def name_of(url: str) -> str:
    """The last part of an LXD URL, without its query: "/1.0/networks/a%20b?project=p"."""
    return unquote(urlsplit(url).path.rsplit("/", 1)[-1])


def is_true(value: str | None) -> bool:
    """As LXD reads a boolean: "true", "1", "yes", "on" (review)."""
    return (value or "").lower() in ("true", "1", "yes", "on")


def snapshots_blocked(config: dict[str, str]) -> bool:
    """Restricted with snapshots blocked: every copy fails, as a copy snapshots each
    instance first (live, 2026-12-14)."""
    return is_true(config.get("restricted")) and config.get("restricted.snapshots") != "allow"


# what would stop a takeover or a failback (the page's "Not ready" and the alert agree)
BLOCKING = {"profiles", "network", "pool", "profile", "volume", "address"}


def unread(e: Exception) -> dict[str, Any]:
    return {
        "kind": "unread",
        "name": "",
        "instances": [],
        "text": f"not read: {e}",
        "blocking": False,
    }


def mark(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each check says whether it blocks: a takeover or failback (BLOCKING), or every
    copy (snapshots; its own alert)."""
    for c in checks:
        c.setdefault("blocking", c["kind"] in BLOCKING or c["kind"] == "snapshots")
    return checks


def settings_checks(config: dict[str, str]) -> list[dict[str, Any]]:
    """What the project's own settings mean for replication, on either side."""
    out = []
    if config.get("features.profiles") != "true":
        out.append(
            {
                "kind": "profiles",
                "name": "",
                "instances": [],
                "text": "uses the default project's profiles: LXD can't bring the instances "
                "back after a failover unless the project has its own (LXD issue 19726)",
            }
        )
    if snapshots_blocked(config):
        out.append(
            {
                "kind": "snapshots",
                "name": "",
                "instances": [],
                "text": "is restricted with snapshots blocked, so every copy fails (a copy "
                "snapshots each instance first): allow them (restricted.snapshots=allow)",
            }
        )
    if config.get("features.storage.volumes") != "true":
        out.append(
            {
                "kind": "volumes-feature",
                "name": "",
                "instances": [],
                "text": "keeps its volumes in the default project, so they aren't copied",
            }
        )
    return out


def fits(address: str, cidr: str) -> bool | None:
    """Whether a fixed address is inside a network's subnet (its ``ipv4.address`` or
    ``ipv6.address``); None when it can't say."""
    if not address or not cidr or cidr in ("none", "auto"):
        return None
    try:
        return ipaddress.ip_address(address) in ipaddress.ip_interface(cidr).network
    except ValueError:
        return None


def _fits(address: str, network: dict[str, Any], family: str) -> bool | None:
    return fits(address, (network.get("config") or {}).get(f"{family}.address") or "")


class _Found:
    def __init__(self) -> None:
        self.by: dict[tuple[str, str], dict[str, Any]] = {}

    def add(self, kind: str, name: str, instance: str, text: str) -> None:
        row = self.by.setdefault(
            (kind, name), {"kind": kind, "name": name, "instances": [], "text": text}
        )
        if instance not in row["instances"]:
            row["instances"].append(instance)

    def rows(self) -> list[dict[str, Any]]:
        return sorted(self.by.values(), key=lambda r: (r["kind"], r["name"]))


async def standby_checks(lxd: LXDClient, project: str) -> tuple[int, list[dict[str, Any]]]:
    """(how many instances have been copied here, what they need that's missing)."""
    instances = await lxd.get("/1.0/instances", project=project, recursion="1") or []
    if not instances:
        return 0, []
    networks = {
        n["name"]: n for n in await lxd.get("/1.0/networks", project=project, recursion="1") or []
    }
    pools = {name_of(u) for u in await lxd.get("/1.0/storage-pools") or []}
    profiles = {name_of(u) for u in await lxd.get("/1.0/profiles", project=project) or []}
    volumes: dict[str, set[str]] = {}
    found = _Found()

    async def custom(pool: str) -> set[str]:
        if pool not in volumes:
            urls = await lxd.get(f"/1.0/storage-pools/{pool}/volumes/custom", project=project)
            volumes[pool] = {name_of(u) for u in urls or []}
        return volumes[pool]

    for inst in instances:
        name = inst["name"]
        for p in inst.get("profiles") or []:
            if p not in profiles:
                found.add("profile", p, name, f"profile {p} isn't in the project here")
        for dev in (inst.get("expanded_devices") or {}).values():
            kind = dev.get("type")
            if kind == "nic" and dev.get("network"):
                net = dev["network"]
                if net not in networks:
                    found.add("network", net, name, f"network {net} doesn't exist here")
                    continue
                for family in ("ipv4", "ipv6"):
                    addr = dev.get(f"{family}.address")
                    if addr and _fits(addr, networks[net], family) is False:
                        found.add(
                            "address",
                            f"{net}:{addr}",
                            name,
                            f"fixed address {addr} is outside network {net}'s subnet here",
                        )
            elif kind == "disk" and dev.get("pool"):
                pool = dev["pool"]
                if pool not in pools:
                    found.add("pool", pool, name, f"storage pool {pool} doesn't exist here")
                    continue
                source = dev.get("source") or ""
                if dev.get("path") != "/" and source:
                    vol = source.removeprefix("custom/")
                    if "/" not in vol and vol not in await custom(pool):
                        found.add(
                            "volume",
                            f"{pool}/{vol}",
                            name,
                            f"volume {vol} on {pool} isn't here (volumes shared by several "
                            "instances aren't copied)",
                        )
    return len(instances), found.rows()
