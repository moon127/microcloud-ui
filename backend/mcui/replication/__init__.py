"""Disaster recovery between two MicroClouds (D114), on LXD 6.10's cluster links and
replicators: which projects are protected, how fresh their copies are, whether the standby
could take over, and (later phases) linking, protecting, failover and failback. A beta,
switched on by an admin on Settings. Design: docs/dev/DR-DESIGN.md; guide:
docs/DISASTER-RECOVERY.md."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Depends, HTTPException

from mcui.api.deps import ServicesDep
from mcui.replication import actions, failover, links, peer_api, switch, tables
from mcui.replication.api import router
from mcui.replication.peers import PeerStore
from mcui.replication.service import Replication

if TYPE_CHECKING:
    from mcui.services import Services

__all__ = ["ON", "ROUTERS", "router", "setup", "switch"]

# its routers that answer only when it's on: the pages', the links', and the paired app's
ROUTERS = [router, links.router, peer_api.router, actions.router, failover.router]


def setup(services: Services) -> None:
    """Made at every start; it reads LXD only when switched on."""
    tables.migrate(services.store.db)
    r = Replication(services.lxd, services.metrics, enabled=lambda: switch.is_on(services))
    r.peers = PeerStore(services.store.db)
    services.replication = r


async def _on(services: ServicesDep) -> None:
    """Off: none of its API."""
    if not switch.is_on(services):
        raise HTTPException(404, "Disaster recovery is switched off (Settings → Features (beta))")


ON = [Depends(_on)]
