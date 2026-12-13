"""Disaster recovery between two MicroClouds (D114), on LXD 6.10's cluster links and
replicators: which projects are protected, how fresh their copies are, whether the standby
could take over, and (later phases) linking, protecting, failover and failback. A beta,
switched on by an admin on Settings. Design: docs/dev/DR-DESIGN.md; guide:
docs/DISASTER-RECOVERY.md."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Depends, HTTPException

from mcui.api.deps import ServicesDep
from mcui.replication import switch
from mcui.replication.api import router
from mcui.replication.service import Replication

if TYPE_CHECKING:
    from mcui.services import Services

__all__ = ["ON", "router", "setup", "switch"]


def setup(services: Services) -> None:
    """Made at every start; it reads LXD only when switched on."""
    services.replication = Replication(
        services.lxd, services.metrics, enabled=lambda: switch.is_on(services)
    )


async def _on(services: ServicesDep) -> None:
    """Off: none of its API."""
    if not switch.is_on(services):
        raise HTTPException(404, "Disaster recovery is switched off (Settings)")


ON = [Depends(_on)]
