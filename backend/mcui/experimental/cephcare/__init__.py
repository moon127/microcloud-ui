"""Ceph care (experimental feature ``cephcare``, D110): Ceph's warnings explained,
capacity and balance, suggestions and, with a key allowed to, actions. It runs ``ceph``
from ceph-common on the server with a key of its own. Guide: docs/experimental/cephcare.md."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcui.experimental.cephcare.api import NAME, make, router

if TYPE_CHECKING:
    from mcui.services import Services

__all__ = ["router", "setup"]


def setup(services: Services) -> None:
    services.experimental[NAME] = make(services)
