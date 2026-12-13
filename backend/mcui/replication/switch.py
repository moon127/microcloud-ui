"""Disaster recovery on or off (D114): an admin's switch on the Settings page, off by
default, as Kubernetes' and Ceph maintenance's (D105, D111). Off, its API answers 404, its
page isn't shown, and it reads nothing from LXD: no alerts, no history. It can be switched
off at any time (LXD keeps copying on its own; the app only stops watching), and on only
when LXD has cluster links and replicators (LXD 6.10, MicroCloud 3.4)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from mcui.api.deps import AdminDep, ServicesDep
from mcui.lxd.client import LXDError

if TYPE_CHECKING:
    from mcui.services import Services

KEY = "replication.enabled"
UNSUPPORTED = (
    "LXD here has no cluster links or replicators: they need LXD 6.10 or later (MicroCloud 3.4)"
)

router = APIRouter(prefix="/api/settings")


def is_on(services: Services) -> bool:
    return services.replication is not None and services.store.get_setting(KEY) is True


class Change(BaseModel):
    enabled: bool


async def _supported(services: Services) -> bool | None:
    """None when LXD can't be asked now."""
    try:
        return bool(await services.replication.supported())
    except LXDError:
        return None


async def _view(services: Services) -> dict[str, Any]:
    return {"enabled": is_on(services), "supported": await _supported(services)}


@router.get("/replication")
async def replication_setting(_: AdminDep, services: ServicesDep) -> dict[str, Any]:
    return await _view(services)


@router.put("/replication")
async def change_replication(
    body: Change, session: AdminDep, services: ServicesDep
) -> dict[str, Any]:
    r = services.replication
    if r is None:  # pragma: no cover - always made
        raise HTTPException(503, "Disaster recovery isn't available")
    if body.enabled == is_on(services):
        return await _view(services)
    if body.enabled:
        ok = await _supported(services)
        if ok is None:
            raise HTTPException(503, "LXD can't be reached to check it has replicators")
        if not ok:
            raise HTTPException(409, UNSUPPORTED)
    services.store.set_setting(KEY, body.enabled)
    r.forget()
    services.store.audit(
        session.user.username, "settings.replication", None, detail={"enabled": body.enabled}
    )
    return await _view(services)
