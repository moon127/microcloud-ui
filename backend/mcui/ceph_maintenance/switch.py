"""Ceph maintenance on or off (D111): an admin's switch on the Settings page, off by
default, as Kubernetes' (D105).

Off, its API answers 404, its tab isn't shown, and it reads nothing from Ceph: no
background reads, no alerts. It can't be switched off while it has the balancer paused
or an action stopped partway: off, there's no Undo. An install that had the experimental
switch (``[experimental] features = ["cephcare"]``) has it on once, at the first start
with this version. Actions still need the second key (its presence is their opt-in).
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from mcui.api.deps import AdminDep, ServicesDep
from mcui.ceph_maintenance import actions
from mcui.ceph_maintenance.api import _actions_key

if TYPE_CHECKING:
    from mcui.services import Services

log = logging.getLogger(__name__)

KEY = "ceph_maintenance.enabled"
FEATURE = "cephcare"  # its experimental name (the config line carried over once)
RULE = "ceph_maintenance"
RULES_MOVED = "ceph_maintenance.rules_moved"  # its alerts' rule carried over once

router = APIRouter(prefix="/api/settings")


def is_on(services: Services) -> bool:
    return services.ceph_maintenance is not None and services.store.get_setting(KEY) is True


def _held(services: Services) -> str:
    """Why it can't be switched off now, if it can't: something only its Undo puts back,
    while it can undo (the actions' key there)."""
    c = services.ceph_maintenance
    can_undo = c is not None and c.act is not None and bool(_actions_key()["ok"])
    return actions.unfinished(services.store.db, can_undo=can_undo)


def carry_over(services: Services) -> None:
    """The experimental switch, read once: never set here means it's taken from it; on
    too if it has something to undo (the line taken out with a pause left: review)."""
    if services.store.get_setting(KEY) is None:
        was = FEATURE in services.settings.experimental.features or bool(
            actions.unfinished(services.store.db)
        )
        services.store.set_setting(KEY, was)
        if was:
            log.warning(
                "Ceph maintenance (beta) switched on, as [experimental] features had "
                "cephcare; it's on the Settings page now: take cephcare out of the config"
            )


def move_rule(services: Services) -> None:
    """Its alerts had the rule "experimental" (D110); now "ceph_maintenance". Once: where
    "experimental" was switched off, or left out of a channel, so is this; its open alerts
    move with it, acknowledged as they were (as Kubernetes' did, D105)."""
    from mcui.alerts.service import DISABLED_KEY
    from mcui.notify.store import NotifyStore

    store = services.store
    off = store.get_setting(DISABLED_KEY)
    in_file = services.settings.alerts.disabled
    if off is None and "experimental" in in_file and RULE not in in_file:
        log.warning(
            '[alerts] disabled names "experimental", which Ceph care\'s alerts came under '
            'before 0.7.0: add "ceph_maintenance" to keep them off'
        )
    if store.get_setting(RULES_MOVED):
        return
    if isinstance(off, list) and "experimental" in off and RULE not in off:
        store.set_setting(DISABLED_KEY, [*off, RULE])
    channels = NotifyStore(store.db, time.time)
    for ch in channels.channels(everyone=True):
        left_out = ch["config"].get("exclude_rules") or []
        if "experimental" in left_out and RULE not in left_out:
            ch["config"]["exclude_rules"] = [*left_out, RULE]
            channels.update(ch["id"], ch)
    if store.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alerts'"
    ).fetchone():
        store.db.execute(
            "UPDATE alerts SET rule = ?, subject = substr(subject, 10), "
            "key = ? || ':' || substr(subject, 10) "
            "WHERE rule = 'experimental' AND subject GLOB 'cephcare:*' AND resolved_at IS NULL",
            (RULE, RULE),
        )
    store.set_setting(RULES_MOVED, True)


class Change(BaseModel):
    enabled: bool


def _view(services: Services) -> dict[str, Any]:
    on = is_on(services)
    return {
        "enabled": on,
        # why it can't be switched off now, if it can't
        "locked": _held(services) if on else "",
    }


@router.get("/ceph-maintenance")
async def ceph_maintenance_setting(_: AdminDep, services: ServicesDep) -> dict[str, Any]:
    return _view(services)


@router.put("/ceph-maintenance")
async def change_ceph_maintenance(
    body: Change, session: AdminDep, services: ServicesDep
) -> dict[str, Any]:
    c = services.ceph_maintenance
    if c is None:  # pragma: no cover - always made
        raise HTTPException(503, "Ceph maintenance isn't available")
    async with c.acting:  # not while an action runs, nor two switches at once
        if body.enabled == is_on(services):
            return _view(services)
        if not body.enabled:
            why = _held(services)
            if why:
                raise HTTPException(409, f"Ceph maintenance can't be switched off: {why}")
        services.store.set_setting(KEY, body.enabled)
        c.forget()
    services.store.audit(
        session.user.username, "settings.ceph-maintenance", None, detail={"enabled": body.enabled}
    )
    return _view(services)
