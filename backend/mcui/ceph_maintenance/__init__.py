"""Ceph maintenance (D110, adopted D111): Ceph's warnings explained, where the space goes,
suggestions with their commands, actions (with a second key) and alerts. It runs
``ceph`` from ceph-common on the server with a key of its own. Part of the app since
0.7.0, as a beta switched on by an admin on Settings. Guide: docs/experimental/cephcare.md
(moving to docs/CEPH-MAINTENANCE.md, D111)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Depends, HTTPException

from mcui.api.deps import ServicesDep
from mcui.ceph_maintenance import switch
from mcui.ceph_maintenance.api import make, router

if TYPE_CHECKING:
    from mcui.services import Services

__all__ = ["ON", "router", "setup", "switch"]


def setup(services: Services) -> None:
    """Made at every start (its table kept up to date); it reads Ceph only when it's
    switched on (D111)."""
    care = make(services)
    care.enabled = lambda: switch.is_on(services)
    services.ceph_maintenance = care
    switch.carry_over(services)
    switch.move_rule(services)


async def _on(services: ServicesDep) -> None:
    """Off: none of its API (D111)."""
    if not switch.is_on(services):
        raise HTTPException(404, "Ceph maintenance is switched off (Settings)")


# given when the app includes the router (a router's own dependencies are taken by each
# route as it's defined, so one added afterwards would reach none)
ON = [Depends(_on)]
