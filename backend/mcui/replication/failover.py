"""Disaster recovery's failover and failback (D114, R3), for cluster admins: each side does
its own part, guided by what both sides say, and nothing is done on the other side from
here. Each step asks the other side live (never the page's cached view) before it acts.

- **Take over** (a standby): promote it, then start its instances if asked. Refused while
  the other side answers that it's still live, or answers but can't say (its app is up),
  or doesn't hold the project, unless confirmed (``force``). LXD's promotion is forced
  when the other side is live or the admin confirmed (never against a standby); unforced,
  LXD itself refuses while it can reach a live other side, which is then asked to be
  confirmed too (the other app down, its LXD up).
- **Stand down** (a leader): its instances stopped, a last copy if it has a replicator,
  then demoted. A last copy is asked for only when the other side answers as a standby,
  checked before anything stops. A leader with no replicator (the side that took over)
  stands down only once told the other side has copied back (``copied_back``): otherwise
  what was written here since is lost.
- **Stop for hand-back** (a leader with no replicator, failing back): its instances
  stopped; it stays the leader so the other side can copy its data back.
- **Copy back** (a standby with a replicator: the original side, after a failover): the
  replicator in restore mode, pulling the leader's data here; only while the other side
  answers as the leader with its instances stopped, unless forced.

One step at a time per project (a second is refused). Every step is audited, including
how far a failed one got."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from mcui.api.audited import audited
from mcui.api.deps import AdminDep, ClusterReadDep, LXDDep, ServicesDep
from mcui.lxd import operations
from mcui.lxd.client import LXDClient, LXDError
from mcui.lxd.hostbrowser import created
from mcui.replication import peers
from mcui.replication.actions import _project, _replicators, one_step
from mcui.replication.service import check_inventory, running

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/replication/projects")

COPY_LIMIT = 6 * 3600.0  # a last copy, at most
STOP_SECONDS = 300  # a clean shutdown, at most, before the stop fails


@dataclass
class Other:
    """The other side, asked live."""

    role: str = ""  # leader, standby, none (protected there with no mode), absent, ""
    running: int | None = None
    answered: bool = False  # its app is up (even if it said something unusable)
    why: str = ""  # when it couldn't say
    instances: list[dict[str, Any]] = field(default_factory=list)


async def _other(services: Any, link: str, project: str) -> Other:
    r = services.replication
    p = r.peers.by_link(link) if link and r.peers is not None else None
    if p is None or p.state != "active":
        return Other(why=f"{link or 'the other side'} wasn't linked from microcloud-ui")
    try:
        got = check_inventory(
            await peers.call(
                p,
                "GET",
                "/api/replication/peer/inventory",
                clock=r.peers.clock,
                transport=r.transport,
                repin=lambda fp: r.peers.repin(p.id, fp),
            )
        )
    except peers.PeerError as e:
        return Other(answered=e.answered, why=str(e))
    there = got["projects"].get(project)
    if there is None:
        return Other(role="absent", answered=True)
    o = Other(
        role=there.get("role", "") or "none",
        running=running(there),
        answered=True,
        instances=there.get("instances") or [],
    )
    r.note_peer(project, o.role)
    return o


async def _bulk(lxd: LXDClient, project: str, action: str, force: bool = False) -> None:
    """Every instance of the project started or stopped, waited for."""
    st = await operations.start(
        lxd,
        "PUT",
        "/1.0/instances",
        params={"project": project},
        json={
            "state": {
                "action": action,
                "timeout": STOP_SECONDS if action == "stop" and not force else -1,
                "force": force,
                "stateful": False,
            }
        },
    )
    try:
        await operations.finished(lxd, st, limit=STOP_SECONDS + 300)
    except LXDError as e:
        if action == "stop" and not force:
            raise LXDError(f"{e} (an instance that won't shut down: stop them at once)") from e
        raise


async def _mode(lxd: LXDClient, project: str, mode: str, force: bool = False) -> None:
    params = {"force": "true"} if force else None
    st = await operations.start(
        lxd, "PUT", f"/1.0/projects/{project}/state", json={"replica_mode": mode}, params=params
    )
    await operations.finished(lxd, st)


async def _project_info(lxd: LXDClient, name: str) -> tuple[str, str]:
    pr = await lxd.get(f"/1.0/projects/{name}")
    return str(pr.get("replica_mode") or ""), (pr.get("config") or {}).get("replica.cluster", "")


def _audit(
    services: Any, session: Any, action: str, name: str, detail: dict[str, Any], ok: bool = True
) -> None:
    services.store.audit(session.user.username, action, name, ok=ok, detail=detail)
    services.replication.forget()


# --- take over --------------------------------------------------------------------------


class TakeOver(BaseModel):
    start: bool = True
    force: bool = False


COPY_AGE_AT_ONCE = 4  # snapshot reads at a time


@router.get("/{project}/copy-age")
async def copy_age(project: str, _: ClusterReadDep, lxd: LXDDep) -> dict[str, Any]:
    """How old this side's copy is, from what's here alone (D115, U1.2), for the take-over
    dialog, which must work with the other side gone. Each copy brings the instances'
    snapshots across with their creation times (seen in the DR rig, 2026-12-19), so the
    copy is as of the oldest of the instances' newest snapshots. ``unknown`` names
    instances with no snapshot here: never copied, or every snapshot expired (the standby
    prunes ``snapshots.expiry`` itself, rig): their age can't be told. Per instance, not
    ``recursion=2``: that also reads each instance's state, disk use included (review)."""
    name = _project(project)
    names = [
        str(i.get("name", ""))
        for i in await lxd.get("/1.0/instances", project=name, recursion="1") or []
        if isinstance(i, dict)
    ]
    gate = asyncio.Semaphore(COPY_AGE_AT_ONCE)

    async def newest(inst: str) -> float | None:
        async with gate:
            snaps = await lxd.get(f"/1.0/instances/{inst}/snapshots", project=name, recursion="1")
        times = [t for t in (created(s) for s in snaps or [] if isinstance(s, dict)) if t]
        return max(times) if times else None

    got = await asyncio.gather(*(newest(n) for n in names))
    known = [t for t in got if t is not None]
    as_of = min(known) if known else None
    return {
        "as_of": as_of,
        "age": max(0.0, time.time() - as_of) if as_of is not None else None,
        "instances": len(names),
        "unknown": sorted(n for n, t in zip(names, got, strict=True) if t is None),
    }


@router.post("/{project}/take-over")
async def take_over(
    project: str, body: TakeOver, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """This standby becomes the live copy."""
    name = _project(project)
    async with one_step(name):
        mode, link = await _project_info(lxd, name)
        if mode != "standby":
            raise HTTPException(409, f"{name} isn't a standby here")
        other = await _other(services, link, name)
        confirm = ""
        if other.role == "leader":
            confirm = (
                f"{link} answers and {name} is still live there: stand it down there for a "
                "planned switchover, or confirm only if it must not be used (both would be live)"
            )
        elif other.answered and other.role in ("", "absent"):
            confirm = (
                f"{link}'s microcloud-ui answers but can't say whether {name} is live there "
                f"({other.why or 'it holds no such project'}): its instances may still be "
                "running. Confirm only if they must not be used"
            )
        if confirm and not body.force:
            raise HTTPException(409, confirm)
        detail: dict[str, Any] = {
            "link": link,
            "force": body.force,
            "start": body.start,
            "other_side": other.role or other.why,
        }
        try:
            # LXD's promotion is forced when the other side is live, or when the admin
            # confirmed and the other side isn't a standby (its app down while its LXD,
            # still live, is reachable: LXD refuses unforced; docs review). Never forced
            # against a standby: no need, and no split brain.
            force_lxd = other.role == "leader" or (body.force and other.role != "standby")
            try:
                await _mode(lxd, name, "leader", force=force_lxd)
            except LXDError as e:
                if force_lxd or "force" not in str(e).lower():
                    raise
                # LXD reaches the other side and finds it live, though its app didn't
                # answer: asked to be confirmed, not a raw error (review)
                raise HTTPException(
                    409,
                    f"LXD on {link} still reports {name} live there ({e}), though its "
                    "microcloud-ui doesn't answer: confirm only if it must not be used",
                ) from e
        except LXDError as e:
            _audit(
                services,
                session,
                "replication.take-over",
                name,
                {**detail, "error": str(e)},
                ok=False,
            )
            raise
        detail["promoted"] = True
        warning = "Move your traffic to this MicroCloud's addresses: LXD doesn't."
        if body.start:
            try:
                await _bulk(lxd, name, "start")
            except LXDError as e:
                detail["start_error"] = str(e)
                warning = (
                    f"{name} is live here, but starting its instances failed: {e}. Start them "
                    "from the Instances page. " + warning
                )
        _audit(services, session, "replication.take-over", name, detail)
        services.replication.note_peer(name, other.role)
        return {"project": name, "started": body.start, "warning": warning}


# --- stand down -------------------------------------------------------------------------


class StandDown(BaseModel):
    last_copy: bool = True
    force_stop: bool = False
    # the side that took over: the other side has copied back (else what was written here
    # since the failover is lost)
    copied_back: bool = False


@router.post("/{project}/stand-down")
async def stand_down(
    project: str, body: StandDown, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """This leader stops being the live copy: stopped, a last copy (asked and possible),
    then demoted. Checked before anything stops."""
    name = _project(project)
    async with one_step(name):
        mode, link = await _project_info(lxd, name)
        if mode != "leader":
            raise HTTPException(409, f"{name} isn't the live copy here")
        reps = await _replicators(lxd, name)
        other = await _other(services, link, name)
        if not reps and other.role == "standby" and not body.copied_back:
            raise HTTPException(
                409,
                f"nothing is copied from here: stand {name} down only after {link} has "
                "copied back (Stop for hand-back here, then Copy back there), or what was "
                "written here since it took over is lost. Confirm it has copied back",
            )
        copy = body.last_copy and bool(reps)
        if copy and other.role != "standby":
            say = (
                f"{name} is live on {link} too: untick the last copy (it would be refused)"
                if other.role == "leader"
                else f"a last copy needs {link} to answer as a standby ({other.why or other.role})"
            )
            raise HTTPException(409, f"{say}. Nothing was stopped.")
        detail: dict[str, Any] = {
            "link": link,
            "last_copy": copy,
            "force_stop": body.force_stop,
            "copied_back": body.copied_back,
        }
        try:
            await _bulk(lxd, name, "stop", force=body.force_stop)
        except LXDError as e:
            _audit(
                services,
                session,
                "replication.stand-down",
                name,
                {**detail, "error": str(e)},
                ok=False,
            )
            raise
        detail["stopped"] = True
        if copy:
            st = await operations.start(
                lxd,
                "PUT",
                f"/1.0/replicators/{reps[0]['name']}/state",
                params={"project": name},
                json={"action": "start"},
            )
            try:
                await operations.finished(lxd, st, limit=COPY_LIMIT)
            except LXDError as e:
                still = "Running" in str(e)
                _audit(
                    services,
                    session,
                    "replication.stand-down",
                    name,
                    {**detail, "error": str(e)},
                    ok=False,
                )
                raise HTTPException(
                    409,
                    f"{name} is stopped but still the live copy here: "
                    + (
                        "the last copy is still running: stand down again once it's done"
                        if still
                        else f"the last copy failed ({e}). Fix it and stand down again, or "
                        "stand down without a last copy (what changed since the last good "
                        "copy is then lost)"
                    ),
                ) from e
            detail["copied"] = True
        try:
            await _mode(lxd, name, "standby")
        except LXDError as e:
            _audit(
                services,
                session,
                "replication.stand-down",
                name,
                {**detail, "error": str(e)},
                ok=False,
            )
            raise
        _audit(services, session, "replication.stand-down", name, detail)
        return {"project": name, "copied": copy}


# --- failing back -----------------------------------------------------------------------


class Stop(BaseModel):
    force_stop: bool = False


@router.post("/{project}/stop-for-hand-back")
async def stop_for_hand_back(
    project: str, body: Stop, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """The side that took over: its instances stopped, and it stays the leader so the
    other side can copy its data back."""
    name = _project(project)
    async with one_step(name):
        mode, link = await _project_info(lxd, name)
        if mode != "leader" or await _replicators(lxd, name):
            raise HTTPException(
                409,
                f"{name} hands back only as the side that took over (live, nothing copied "
                "from here)",
            )
        detail = {"link": link, "force_stop": body.force_stop}
        try:
            await _bulk(lxd, name, "stop", force=body.force_stop)
        except LXDError as e:
            _audit(
                services,
                session,
                "replication.stop-for-hand-back",
                name,
                {**detail, "error": str(e)},
                ok=False,
            )
            raise
        _audit(services, session, "replication.stop-for-hand-back", name, detail)
        return {"project": name}


class CopyBack(BaseModel):
    force: bool = False


@router.post("/{project}/copy-back")
async def copy_back(
    project: str, body: CopyBack, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """The original side: the live side's data copied back here (the replicator in restore
    mode), its operation for the page to follow. Checked live first: the other side must
    be the leader (LXD's rule) with its instances stopped (so the copy is consistent)."""
    name = _project(project)
    async with one_step(name):
        mode, link = await _project_info(lxd, name)
        reps = await _replicators(lxd, name)
        if mode != "standby" or not reps:
            raise HTTPException(
                409, f"{name} copies back only as a standby with its replicator (the original side)"
            )
        other = await _other(services, link, name)
        if other.role != "leader":
            raise HTTPException(
                409, f"{link} must be the live copy to copy back from ({other.role or other.why})"
            )
        if other.running != 0 and not body.force:
            raise HTTPException(
                409,
                f"{link}'s instances aren't known to be stopped "
                f"({'its app is older' if other.running is None else f'{other.running} running'}): "
                "Stop for hand-back there first, or confirm",
            )
        st = await audited(
            session,
            services.store,
            "replication.copy-back",
            name,
            operations.start(
                lxd,
                "PUT",
                f"/1.0/replicators/{reps[0]['name']}/state",
                params={"project": name},
                json={"action": "restore"},
            ),
            detail={"link": link, "force": body.force, "running_there": other.running},
        )
        services.replication.forget()
        return st.as_dict()
