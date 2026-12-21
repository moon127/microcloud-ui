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
import time
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from mcui.api.deps import AdminDep, ServicesDep
from mcui.kubernetes.templates import CATEGORIES, catalogue

if TYPE_CHECKING:
    from mcui.services import Services

log = logging.getLogger(__name__)

KEY = "kubernetes.enabled"
FEATURE = "k3s"  # its experimental name (the config line carried over once)
RULES_MOVED = "kubernetes.rules_moved"  # its alerts' rule carried over once (D105)
# the template categories an admin hid (D116): the hidden ones, so a new category shows
HIDDEN = "kubernetes.template_categories_hidden"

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


def move_rule(services: Services) -> None:
    """Its alerts had the rule "experimental" (D101); now "kubernetes". Once: where
    "experimental" was switched off, or left out of a channel, so is "kubernetes"."""
    from mcui.alerts.service import DISABLED_KEY
    from mcui.notify.store import NotifyStore

    store = services.store
    off = store.get_setting(DISABLED_KEY)
    # switched off in the config file only: the app doesn't rewrite it; said at every
    # start until it names kubernetes too (review)
    in_file = services.settings.alerts.disabled
    if off is None and "experimental" in in_file and "kubernetes" not in in_file:
        log.warning(
            '[alerts] disabled names "experimental", which Kubernetes\' alerts came under '
            'before 0.6.0: add "kubernetes" to keep them off'
        )
    if store.get_setting(RULES_MOVED):
        return
    if isinstance(off, list) and "experimental" in off and "kubernetes" not in off:
        store.set_setting(DISABLED_KEY, [*off, "kubernetes"])
    channels = NotifyStore(store.db, time.time)
    for ch in channels.channels(everyone=True):
        left_out = ch["config"].get("exclude_rules") or []
        if "experimental" in left_out and "kubernetes" not in left_out:
            ch["config"]["exclude_rules"] = [*left_out, "kubernetes"]
            channels.update(ch["id"], ch)
    # its open alerts move with it, acknowledged as they were: not cleared and fired
    # again, nor sent out twice (review)
    if store.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alerts'"
    ).fetchone():
        store.db.execute(
            "UPDATE alerts SET rule = 'kubernetes', key = 'kubernetes:' || subject "
            "WHERE rule = 'experimental' AND subject GLOB 'k3s:*' AND resolved_at IS NULL"
        )
    store.set_setting(RULES_MOVED, True)


class Change(BaseModel):
    enabled: bool


class Categories(BaseModel):
    hidden: list[str]


def hidden_categories(services: Services) -> list[str]:
    """The template categories hidden in the gallery (one a release dropped left out)."""
    got = services.store.get_setting(HIDDEN)
    return [c for c in CATEGORIES if isinstance(got, list) and c in got]


def _view(services: Services) -> dict[str, Any]:
    k = services.kubernetes
    return {
        "enabled": is_on(services),
        "clusters": [r["project"] for r in k.rows()] if k is not None else [],
        "categories": _categories(services),
    }


def _categories(services: Services) -> list[dict[str, Any]]:
    hidden = hidden_categories(services)
    count = {c: 0 for c in CATEGORIES}
    for t in catalogue().values():
        count[t.category] += 1
    return [
        {"id": c, "name": name, "hidden": c in hidden, "templates": count[c]}
        for c, name in CATEGORIES.items()
    ]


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
            await k.pause()
    services.store.audit(
        session.user.username, "settings.kubernetes", None, detail={"enabled": body.enabled}
    )
    return _view(services)


@router.put("/kubernetes/template-categories")
async def change_categories(
    body: Categories, session: AdminDep, services: ServicesDep
) -> dict[str, Any]:
    """Which template categories the gallery leaves out (D116): decluttering, not access
    control; deployed apps stay as they are."""
    if unknown := sorted(set(body.hidden) - set(CATEGORIES)):
        raise HTTPException(400, f"no category {unknown[0]}")
    hidden = [c for c in CATEGORIES if c in body.hidden]
    services.store.set_setting(HIDDEN, hidden)
    services.store.audit(
        session.user.username, "settings.template-categories", None, detail={"hidden": hidden}
    )
    return _view(services)
