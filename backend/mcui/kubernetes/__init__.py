"""Kubernetes clusters with k3s (D102), part of the app since 0.6.0 (D105). Guide and
plan: docs/experimental/k3s.md (moving to docs/KUBERNETES.md)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Depends, HTTPException

from mcui.api.deps import ServicesDep
from mcui.kubernetes import switch
from mcui.kubernetes.api import make, router

if TYPE_CHECKING:
    from mcui.services import Services

__all__ = ["ON", "router", "setup", "switch"]


def setup(services: Services) -> None:
    """Made at every start (its tables kept up to date); its work runs only when it's
    switched on (D105)."""
    services.kubernetes = make(services)
    services.kubernetes.enabled = lambda: switch.is_on(services)
    switch.carry_over(services)
    if switch.is_on(services):
        switch.hook(services)


async def _on(services: ServicesDep) -> None:
    """Off: none of its API (D105)."""
    if not switch.is_on(services):
        raise HTTPException(404, "Kubernetes is switched off (Settings)")


# given when the app includes the router: a router's own dependencies are taken by each
# route as it's defined, so one added afterwards would reach none
ON = [Depends(_on)]
