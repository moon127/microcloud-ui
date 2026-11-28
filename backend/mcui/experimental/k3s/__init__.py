"""Kubernetes clusters with k3s (experimental feature ``k3s``, D102). Guide and plan:
docs/experimental/k3s.md."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcui.experimental.k3s.api import make, router

if TYPE_CHECKING:
    from mcui.services import Services

__all__ = ["router", "setup"]


def setup(services: Services) -> None:
    services.experimental["k3s"] = make(services)
