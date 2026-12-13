"""What one app tells its paired app (D114, R2): for the projects whose ``replica.cluster``
names that pair's LXD link, each project's role and ``features.*``, its instances (their
profiles and what their devices use: networks with fixed addresses, pools, custom
volumes), its profiles in full (for "Accept as a standby"), and the networks and storage
pools there are. Nothing about any other project. Profiles go whole (devices and config,
cloud-init included, which the copied instances carry anyway): the other side is trusted
with what runs there after a failover."""

from __future__ import annotations

import asyncio
from typing import Any

from mcui.lxd.client import LXDClient
from mcui.replication.readiness import name_of

FEATURES = (
    "features.profiles",
    "features.storage.volumes",
    "features.networks",
    "features.images",
    "features.storage.buckets",
    "features.networks.zones",
)


def needs(devices: dict[str, dict[str, str]]) -> dict[str, Any]:
    """What an instance's devices use that the other side must have by name."""
    nets, pools, vols = [], [], []
    for dev in devices.values():
        if dev.get("type") == "nic" and dev.get("network"):
            nets.append(
                {
                    "name": dev["network"],
                    "ipv4": dev.get("ipv4.address", ""),
                    "ipv6": dev.get("ipv6.address", ""),
                }
            )
        elif dev.get("type") == "disk" and dev.get("pool"):
            pools.append(dev["pool"])
            source = (dev.get("source") or "").removeprefix("custom/")
            if dev.get("path") != "/" and source and "/" not in source:
                vols.append({"pool": dev["pool"], "name": source})
    return {"networks": nets, "pools": sorted(set(pools)), "volumes": vols}


def _subnets(net: dict[str, Any]) -> dict[str, str]:
    c = net.get("config") or {}
    return {"ipv4": c.get("ipv4.address", ""), "ipv6": c.get("ipv6.address", "")}


async def build(lxd: LXDClient, link: str) -> dict[str, Any]:
    projects = await lxd.get("/1.0/projects", recursion="1") or []
    mine = [p for p in projects if (p.get("config") or {}).get("replica.cluster") == link]
    pools = sorted(name_of(u) for u in await lxd.get("/1.0/storage-pools") or [])

    async def one(pr: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        name = pr["name"]
        config = pr.get("config") or {}
        insts, profs, nets = await asyncio.gather(
            lxd.get("/1.0/instances", project=name, recursion="1"),
            lxd.get("/1.0/profiles", project=name, recursion="1"),
            lxd.get("/1.0/networks", project=name, recursion="1"),
        )
        return name, {
            "role": pr.get("replica_mode") or "",
            "features": {k: config[k] for k in FEATURES if k in config},
            "instances": [
                {
                    "name": i["name"],
                    "status": str(i.get("status") or ""),  # failing back: stopped there?
                    "profiles": list(i.get("profiles") or []),
                    "needs": needs(i.get("expanded_devices") or {}),
                }
                for i in insts or []
            ],
            "profiles": [
                {
                    "name": p["name"],
                    "description": p.get("description", ""),
                    # the copies use the standby's profiles of these names: their config too
                    # (nesting, limits, cloud-init), or a failed-over instance changes (review)
                    "config": p.get("config") or {},
                    "devices": p.get("devices") or {},
                }
                for p in profs or []
            ],
            "networks": {n["name"]: _subnets(n) for n in nets or []},
        }

    found = await asyncio.gather(*(one(p) for p in mine))
    return {"link": link, "pools": pools, "projects": dict(found)}
