"""Disaster recovery's API (D114, phase R1: read-only): the linked MicroClouds and the
protected projects for global roles; one project's protection for anyone who can see it."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from mcui.api.deps import ClusterReadDep, ProjectReadDep, ServicesDep
from mcui.config import DEFAULT_THRESHOLDS
from mcui.replication.alerts import lateness
from mcui.replication.service import Replication

router = APIRouter(prefix="/api/replication")


def _service(services: Any) -> Replication:
    r: Replication | None = services.replication
    if r is None:  # pragma: no cover - always made
        raise HTTPException(503, "Disaster recovery isn't available")
    return r


def _late(services: Any, p: dict[str, Any]) -> dict[str, Any]:
    """With ``late``: how late its copies are against the alert's thresholds as set, so the
    page's badge and the alert agree (review)."""
    a = services.alerts
    thresholds = a.thresholds() if a is not None else dict(DEFAULT_THRESHOLDS)
    return {**p, "late": lateness(p, thresholds)}


@router.get("")
async def overview(_: ClusterReadDep, services: ServicesDep) -> dict[str, Any]:
    view = await _service(services).read()
    return {**view, "projects": [_late(services, p) for p in view["projects"]]}


@router.get("/projects/{project}")
async def project(project: str, _: ProjectReadDep, services: ServicesDep) -> dict[str, Any]:
    return _late(services, await _service(services).project(project))
