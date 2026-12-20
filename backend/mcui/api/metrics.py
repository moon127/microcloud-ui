"""Metric history API: names, series, range queries, top-N, collector status (MO-2..MO-8)."""

from __future__ import annotations

import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from mcui.api.deps import ClusterReadDep, LXDDep, ScopeDep, ServicesDep, project_feature
from mcui.lxd.client import LXDError
from mcui.metrics.store import RESOLUTIONS, Fn, MetricStore, SeriesData, aggregate
from mcui.metrics.top import TopMetric, top

router = APIRouter(prefix="/api/metrics")

MAX_RANGE = 400 * 86400


async def get_store(services: ServicesDep) -> MetricStore:
    if services.metrics is None:
        raise HTTPException(status_code=503, detail="metric history is not enabled")
    return services.metrics


StoreDep = Annotated[MetricStore, Depends(get_store)]


def parse_match(match: list[str]) -> dict[str, str]:
    out = {}
    for m in match:
        k, sep, v = m.partition("=")
        if not sep or not k:
            raise HTTPException(status_code=400, detail=f"match must be label=value: {m!r}")
        out[k] = v
    return out


def time_range(start: int | None, end: int | None, range_: int) -> tuple[int, int]:
    end = int(time.time()) if end is None else end
    start = end - range_ if start is None else start
    if start >= end or end - start > MAX_RANGE:
        raise HTTPException(status_code=400, detail="invalid time range")
    return start, end


Match = Annotated[list[str], Query(description="label=value, repeatable")]


@router.get("/names")
async def names(_: ScopeDep, store: StoreDep) -> list[dict[str, Any]]:
    return await store.names()


@router.get("/series")
async def series(
    scope: ScopeDep,
    store: StoreDep,
    name: str,
    match: Match = [],  # noqa: B006
) -> list[dict[str, str]]:
    found = [labels for _, labels, _ in await store.find_series(name, parse_match(match))]
    return (
        found if scope.everything else [lab for lab in found if scope.sees(lab.get("project", ""))]
    )


@router.get("/query")
async def query(
    scope: ScopeDep,
    store: StoreDep,
    name: str,
    match: Match = [],  # noqa: B006
    start: int | None = None,
    end: int | None = None,
    range: Annotated[int, Query(ge=60)] = 3600,  # noqa: A002
    fn: Fn = "value",
    res: int | None = None,
    by: Annotated[list[str] | None, Query(description="sum series by these labels")] = None,
) -> dict[str, Any]:
    if res is not None and res not in RESOLUTIONS:
        raise HTTPException(status_code=400, detail=f"res must be one of {RESOLUTIONS}")
    s, e = time_range(start, end, range)
    wanted = parse_match(match)
    if not scope.everything:
        # a sum over series (``by``) would mix other projects in before any filter, so a
        # project user's query must name one of their projects
        if "project" not in wanted:
            raise HTTPException(
                status_code=403, detail="a project user's query must match a project"
            )
        scope.require(wanted["project"])
    result = await store.query(name, wanted, s, e, fn=fn, res=res, by=by)
    return {**result.as_dict(), "start": s, "end": e}


@router.get("/top")
async def top_n(
    scope: ScopeDep,
    store: StoreDep,
    metric: TopMetric,
    range: Annotated[int, Query(ge=60)] = 3600,  # noqa: A002
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    project: str | None = None,
    member: str | None = None,
) -> dict[str, Any]:
    s, e = time_range(None, None, range)
    match = {k: v for k, v in (("project", project), ("member", member)) if v}
    if scope.everything:
        return await top(store, metric, s, e, limit, match)
    if project:
        scope.require(project)
        return await top(store, metric, s, e, limit, match)
    # across the user's projects: ask for more, keep theirs
    out = await top(store, metric, s, e, 1000, match)
    return {**out, "rows": scope.keep(out["rows"])[:limit]}


@router.get("/status")
async def status(_: ClusterReadDep, services: ServicesDep, store: StoreDep) -> dict[str, Any]:
    c = services.collector
    return {
        "collecting": bool(c and c.running),
        "jobs": c.status_dict() if c else {},
        "store": await store.stats(),
    }


@router.get("/network-traffic")
async def network_traffic(
    request: Request,
    scope: ScopeDep,
    services: ServicesDep,
    store: StoreDep,
    lxd: LXDDep,
    range: Annotated[int, Query(ge=60)] = 3600,  # noqa: A002
    res: int | None = None,
) -> dict[str, Any]:
    """Bytes/s per LXD network, summed from the NICs of instances on it (MO-8). A network
    is its owner's: the instance's project when it has its own networks
    (``features.networks``), otherwise ``default``, whose networks such projects share. A
    project's own network is labelled ``project/network``, so two projects' networks of the
    same name aren't summed into one (D115 review)."""
    if services.instances is None:  # pragma: no cover - store implies LXD is configured
        raise HTTPException(status_code=503, detail="LXD is not configured")
    if res is not None and res not in RESOLUTIONS:
        raise HTTPException(status_code=400, detail=f"res must be one of {RESOLUTIONS}")
    nics = await services.instances.nic_networks()
    owners: dict[str, str] = {}

    async def owner(project: str) -> str:
        if project not in owners:
            try:
                own = project != "default" and await project_feature(
                    request, lxd, project, "features.networks"
                )
            except LXDError:  # can't tell: as default's, as before
                own = False
            owners[project] = project if own else "default"
        return owners[project]

    s, e = time_range(None, None, range)
    out: dict[str, Any] = {"start": s, "end": e}
    for key, name in (
        ("rx", "lxd_network_receive_bytes_total"),
        ("tx", "lxd_network_transmit_bytes_total"),
    ):
        result = await store.query(name, None, s, e, fn="rate", res=res)
        mapped = []
        for series in result.series:
            lab = series.labels
            if not scope.sees(lab.get("project", "")):
                continue
            project = lab.get("project", "")
            hit = nics.get((project, lab.get("name", ""), lab.get("device", "")))
            if hit is not None:
                net, managed = hit
                # a parent (host interface, default's bridge) is nobody's own network (review)
                own = await owner(project) if managed else "default"
                label = net if own == "default" else f"{own}/{net}"
                mapped.append(SeriesData({"network": label}, series.points))
        step = result.resolution or services.settings.metrics.interval_seconds
        out["resolution"] = result.resolution
        out[key] = [
            {"labels": a.labels, "points": a.points} for a in aggregate(mapped, ["network"], step)
        ]
    return out
