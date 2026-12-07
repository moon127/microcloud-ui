"""Kubernetes clusters with k3s (D102), part of the app since 0.6.0 (D105). Guide and
plan: docs/experimental/k3s.md (moving to docs/KUBERNETES.md)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcui.kubernetes.api import make, router

if TYPE_CHECKING:
    from mcui.services import Services

__all__ = ["router", "setup"]


def setup(services: Services) -> None:
    services.kubernetes = make(services)
    # until its own alert rule (D105, dev3): its alerts and start/stop still go through
    # the experimental features' hooks
    services.experimental["k3s"] = services.kubernetes
