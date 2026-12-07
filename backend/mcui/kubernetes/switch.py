"""Kubernetes on or off (D105): an admin's switch on the Settings page, off by default.

Off, its API answers 404, its menu entry and pages aren't shown, and its background work
(Services' load balancers, kubeconfig checks, image checks) doesn't run. It can't be
switched off while a cluster exists: their apps' addresses and the kubeconfig checks
would stop being looked after. An install that had the experimental switch
(``[experimental] features = ["k3s"]``) has it on once, at the first start with this
version.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from mcui.api.deps import AdminDep, ServicesDep

if TYPE_CHECKING:
    from mcui.services import Services

log = logging.getLogger(__name__)

KEY = "kubernetes.enabled"
FEATURE = "k3s"  # its experimental name, and the alert hooks' key until dev3

router = APIRouter(prefix="/api/settings")


def is_on(services: Services) -> bool:
    return services.kubernetes is not None and services.store.get_setting(KEY) is True


def carry_over(services: Services) -> None:
    """The experimental switch, read once: never set here means it's taken from it; on
    too if there are clusters (the line taken out with clusters left: review)."""
    if services.store.get_setting(KEY) is None:
        k = services.kubernetes
        was = FEATURE in services.settings.experimental.features or bool(k and k.rows())
        services.store.set_setting(KEY, was)
        if was:
            log.warning(
                "Kubernetes (beta) switched on, as [experimental] features had it; it's on "
                "the Settings page now: take k3s out of the config"
            )


def hook(services: Services) -> None:
    """Its alerts and start/stop through the app's hooks for features (until dev3)."""
    services.experimental[FEATURE] = services.kubernetes


def unhook(services: Services) -> None:
    services.experimental.pop(FEATURE, None)


class Change(BaseModel):
    enabled: bool


def _view(services: Services) -> dict[str, Any]:
    k = services.kubernetes
    return {
        "enabled": is_on(services),
        "clusters": [r["project"] for r in k.rows()] if k is not None else [],
    }


@router.get("/kubernetes")
async def kubernetes_setting(_: AdminDep, services: ServicesDep) -> dict[str, Any]:
    return _view(services)


@router.put("/kubernetes")
async def change_kubernetes(
    body: Change, session: AdminDep, services: ServicesDep
) -> dict[str, Any]:
    k = services.kubernetes
    if k is None:  # pragma: no cover - always made
        raise HTTPException(503, "Kubernetes isn't available")
    async with k.switching:  # off and on at once can't leave loops untracked (review)
        was = is_on(services)
        if body.enabled == was:
            return _view(services)
        if body.enabled:
            services.store.set_setting(KEY, True)
            hook(services)
            await k.start()
        else:
            projects = [r["project"] for r in k.rows()]
            if projects:
                raise HTTPException(
                    409,
                    "delete its clusters first (in "
                    + ", ".join(projects)
                    + "): switched off, nothing would look after their addresses and "
                    "kubeconfigs",
                )
            if k._busy():  # a cluster being made, say: let it finish
                raise HTTPException(409, "a cluster job is running: try again when it's done")
            services.store.set_setting(KEY, False)  # a create checking now gives up
            unhook(services)
            await k.pause()
    services.store.audit(
        session.user.username, "settings.kubernetes", None, detail={"enabled": body.enabled}
    )
    return _view(services)
