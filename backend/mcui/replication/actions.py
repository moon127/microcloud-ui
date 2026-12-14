"""Disaster recovery's actions (D114, R2), for cluster admins: protect a project towards a
linked MicroCloud, accept a linked leader's project as a standby here, make it the leader
once the other side has accepted, copy now, change the schedule, stop protecting. Each is
audited. The link's group gets ``can_view`` and ``operator`` on the protected project only
(the R2 spike: what a push and a promotion need), and loses them on Unprotect."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from mcui.api.audited import audited
from mcui.api.deps import AdminDep, ClusterReadDep, LXDDep, ServicesDep
from mcui.lxd import operations
from mcui.lxd.client import LXDClient, LXDError
from mcui.replication import peers
from mcui.replication.inventory import FEATURES
from mcui.replication.links import group_of
from mcui.replication.readiness import snapshots_blocked
from mcui.replication.schedule import ALIASES, interval
from mcui.replication.service import check_inventory

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/replication")

_LOCKS: dict[str, asyncio.Lock] = {}
_BUSY: dict[str, asyncio.Lock] = {}


@contextlib.asynccontextmanager
async def one_step(project: str) -> AsyncIterator[None]:
    """One failover step at a time per project (review: a retry after a proxy's timeout
    ran a second copy, or demoted mid-copy)."""
    lock = _BUSY.setdefault(project, asyncio.Lock())
    if lock.locked():
        raise HTTPException(409, f"a step is already running for {project}: wait for it")
    async with lock:
        yield


def link_lock(link: str) -> asyncio.Lock:
    """One change at a time to a link's group: its permissions are read and written whole
    (review: a protect and an unprotect at once could lose a revocation)."""
    return _LOCKS.setdefault(link, asyncio.Lock())


async def _exists(lxd: LXDClient, path: str) -> bool:
    try:
        await lxd.get(path)
    except LXDError as e:
        if e.status == 404:
            return False
        raise
    return True


GRANTS = ("can_view", "operator")
# restriction values that open a route to the host (as the Restrictions form marks them):
# restricting on protect refuses while any is left in place (review: "restricted" would
# then not confine it)
DEVICES = (
    "disk",
    "nic",
    "gpu",
    "usb",
    "pci",
    "infiniband",
    "unix-char",
    "unix-block",
    "unix-hotplug",
    "proxy",
)
HOST_VALUES = {
    "restricted.containers.privilege": {"allow"},
    "restricted.containers.nesting": {"allow"},
    "restricted.containers.lowlevel": {"allow"},
    "restricted.virtual-machines.lowlevel": {"allow"},
    "restricted.containers.interception": {"full"},
    **{f"restricted.devices.{d}": {"allow"} for d in DEVICES},
}


def host_routes(config: dict[str, str]) -> list[str]:
    """The project's restriction keys that would open a route to the host, as the page's
    Restrictions form reads them: disks allowed only count with no host paths to confine
    them (review: the page and this disagreed)."""
    out = []
    for k, v in config.items():
        if k == "restricted.devices.disk" and config.get("restricted.devices.disk.paths"):
            continue
        if str(v) in HOST_VALUES.get(k, set()) or (k.startswith("restricted.idmap.") and v):
            out.append(k)
    return sorted(out)


PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")


def replicator_name(link: str) -> str:
    return f"to-{link}"


def _project(name: str) -> str:
    if not PROJECT.fullmatch(name):
        raise HTTPException(422, "not a project name")
    return name


def _schedule(text: str) -> str:
    s = text.strip()
    if s and interval(s) is None and s not in ALIASES:
        raise HTTPException(
            422, "a schedule is @hourly, @daily, a cron line such as 0 */6 * * *, or empty"
        )
    return s


def _pairing(services: Any, link: str) -> peers.Pairing:
    p = services.replication.peers.by_link(link)
    if p is None or p.state != "active" or not p.peer_url:
        raise HTTPException(
            409, f"{link} isn't linked from this microcloud-ui: link the two on this page first"
        )
    result: peers.Pairing = p
    return result


async def _permissions(lxd: LXDClient, link: str, project: str, give: bool) -> None:
    """The other side's rights on one project here: given or taken away."""
    group = group_of(link)
    try:
        g = await lxd.get(f"/1.0/auth/groups/{group}")
    except LXDError as e:
        if e.status == 404 and not give:
            return
        raise
    url = f"/1.0/projects/{project}"
    keep = [p for p in g.get("permissions") or [] if p.get("url") != url]
    if give:
        keep += [{"entity_type": "project", "url": url, "entitlement": e} for e in GRANTS]
    await lxd.query(
        "PUT",
        f"/1.0/auth/groups/{group}",
        json={"description": g.get("description", ""), "permissions": keep},
    )


async def _set_cluster(lxd: LXDClient, project: str, link: str) -> None:
    """``replica.cluster`` alone set ("" unsets it): a PATCH, never the whole config."""
    await lxd.query("PATCH", f"/1.0/projects/{project}", json={"config": {"replica.cluster": link}})


async def _set_mode(lxd: LXDClient, project: str, mode: str, force: bool = False) -> None:
    params = {"force": "true"} if force else None
    await operations.run(
        lxd, "PUT", f"/1.0/projects/{project}/state", json={"replica_mode": mode}, params=params
    )


async def _peer_inventory(services: Any, link: str) -> dict[str, Any]:
    p = _pairing(services, link)
    r = services.replication
    try:
        got = await peers.call(
            p,
            "GET",
            "/api/replication/peer/inventory",
            clock=r.peers.clock,
            transport=r.transport,
            repin=lambda fp: r.peers.repin(p.id, fp),
        )
        return check_inventory(got)
    except peers.PeerError as e:
        raise HTTPException(502, f"The microcloud-ui linked as {link}: {e}") from e


# --- protect (the leader's side) ----------------------------------------------------------


class Protect(BaseModel):
    link: str
    schedule: str = "@hourly"
    # restrict the project first (restricted, with its snapshots allowed: replication needs
    # them), so the other side's rights stay inside it (owner, 2026-12-14: option 3)
    restrict: bool = False


RESTRICT = {"restricted": "true", "restricted.snapshots": "allow"}


@router.post("/projects/{project}/protect")
async def protect(
    project: str, body: Protect, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """This side's half: the link named on the project, a replicator on the schedule, and
    the other side's rights on it. The other side then accepts it as a standby; then
    ``activate`` makes this the leader and makes the first copy."""
    name = _project(project)
    async with one_step(name):  # two protects at once undid each other (review)
        return await _protect(name, body, session, lxd, services)


async def _protect(
    name: str, body: Protect, session: Any, lxd: LXDClient, services: Any
) -> dict[str, Any]:
    schedule = _schedule(body.schedule)
    _pairing(services, body.link)
    pr = await lxd.get(f"/1.0/projects/{name}")
    config = pr.get("config") or {}
    if pr.get("replica_mode") or config.get("replica.cluster"):
        raise HTTPException(409, f"{name} already takes part in replication")
    if config.get("features.profiles") != "true":
        raise HTTPException(
            409,
            f"{name} uses the default project's profiles: LXD couldn't bring it back after "
            "a failover. Move its instances to a project with its own profiles first.",
        )
    if snapshots_blocked(config) and not body.restrict:
        raise HTTPException(
            409,
            f"{name} is restricted with snapshots blocked: every copy would fail (a copy "
            "snapshots each instance first). Allow its snapshots (restricted.snapshots=allow) "
            "first (or tick restrict, which allows them)",
        )
    if config.get("features.storage.volumes") != "true":
        raise HTTPException(
            409,
            f"{name} keeps its volumes in the default project, so they wouldn't be "
            "copied. Move its instances to a project with its own volumes first.",
        )
    rep = replicator_name(body.link)
    target = name
    detail: dict[str, Any] = {"link": body.link, "schedule": schedule, "restrict": body.restrict}
    done: list[str] = []
    before = {k: config.get(k, "") for k in RESTRICT}
    if body.restrict:
        open_ = host_routes(config)
        if open_:
            raise HTTPException(
                409,
                f"{name} would still reach the hosts once restricted: {', '.join(open_)} "
                "allow it. Block them under Restrictions first, or protect it without "
                "restricting it",
            )
    if body.restrict and before != RESTRICT:
        try:
            # LXD refuses while instances use what the restriction forbids: said as it is
            await lxd.query("PATCH", f"/1.0/projects/{name}", json={"config": RESTRICT})
        except LXDError as e:
            services.store.audit(
                session.user.username,
                "replication.protect",
                target,
                ok=False,
                detail={**detail, "error": str(e)},
            )
            if e.status != 400:
                raise
            raise HTTPException(
                409,
                f"{name} can't be restricted as it is: {e}. Change those instances, or "
                "protect it without restricting it",
            ) from e
        detail["restricted_before"] = before
        done.append("restricted")
    try:
        async with link_lock(body.link):
            await _permissions(lxd, body.link, name, give=True)
        done.append("rights")
        await _set_cluster(lxd, name, body.link)
        done.append("cluster")
        rconf = {"cluster": body.link, **({"schedule": schedule} if schedule else {})}
        await lxd.query(
            "POST",
            "/1.0/replicators",
            params={"project": name},
            json={"name": rep, "description": "made by microcloud-ui", "config": rconf},
        )
    except LXDError as e:
        # undone in reverse, so a retry starts clean (review)
        for what in reversed(done):
            try:
                if what == "restricted":  # as it was
                    await lxd.query("PATCH", f"/1.0/projects/{name}", json={"config": before})
                elif what == "cluster":
                    await _set_cluster(lxd, name, "")
                else:
                    async with link_lock(body.link):
                        await _permissions(lxd, body.link, name, give=False)
            except LXDError as undo:
                log.warning("undoing protect of %s: %s: %s", name, what, undo)
        services.store.audit(
            session.user.username,
            "replication.protect",
            target,
            ok=False,
            detail={**detail, "error": str(e)},
        )
        raise
    services.store.audit(session.user.username, "replication.protect", target, detail=detail)
    services.replication.forget()
    return {"project": name, "replicator": rep, "next": "accept on the other side"}


@router.post("/projects/{project}/activate")
async def activate(
    project: str, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """Once the other side holds the project as a standby: this side the leader, and the
    first copy started (its operation for the page to follow)."""
    name = _project(project)
    pr = await lxd.get(f"/1.0/projects/{name}")
    link = (pr.get("config") or {}).get("replica.cluster", "")
    if not link:
        raise HTTPException(409, f"{name} isn't protected: protect it first")
    inv = await _peer_inventory(services, link)
    there = (inv.get("projects") or {}).get(name)
    if not there or there.get("role") != "standby":
        raise HTTPException(
            409, f"{link} doesn't hold {name} as a standby yet: accept it there first"
        )
    reps = await _replicators(lxd, name)
    if not reps:
        raise HTTPException(409, f"{name} has no replicator: protect it again")
    if pr.get("replica_mode") != "leader":
        await audited(
            session,
            services.store,
            "replication.promote",
            name,
            operations.run(
                lxd, "PUT", f"/1.0/projects/{name}/state", json={"replica_mode": "leader"}
            ),
        )
    rep = reps[0]["name"]
    st = await audited(
        session,
        services.store,
        "replication.copy",
        name,
        operations.start(
            lxd,
            "PUT",
            f"/1.0/replicators/{rep}/state",
            params={"project": name},
            json={"action": "start"},
        ),
    )
    services.replication.forget()
    return st.as_dict()


# --- accept (the standby's side) ------------------------------------------------------------


@router.get("/offers")
async def offers(_: ClusterReadDep, services: ServicesDep) -> list[dict[str, Any]]:
    """Projects a linked microcloud-ui protects towards this one, not yet here."""
    view = await services.replication.read()
    return list(view.get("offers") or [])


class Accept(BaseModel):
    link: str
    project: str


@router.post("/offers/accept")
async def accept(
    body: Accept, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """The project made here as a standby of the linked one: the same name and
    ``features.*``, its profiles copied (as the other side has them), the other side's
    rights on it, then demoted. Profiles LXD refuses (a device on a network or pool this
    side lacks) are said, not fatal: the readiness check shows the gap."""
    name = _project(body.project)
    inv = await _peer_inventory(services, body.link)
    there = inv["projects"].get(name)
    if not there or there.get("role") == "standby":
        raise HTTPException(404, f"{body.link} doesn't protect a project {name} towards here")
    if await _exists(lxd, f"/1.0/projects/{name}"):
        raise HTTPException(409, f"a project {name} exists here already")
    profiles = there.get("profiles") or []
    for prof in profiles:
        if not isinstance(prof.get("name"), str) or not PROJECT.fullmatch(prof["name"]):
            raise HTTPException(502, f"{body.link} sent a profile name that isn't one")
    # never the peer's word on these: without them, profile writes would land in this
    # cloud's default project (review), and its volumes wouldn't be copied
    features = {k: v for k, v in (there.get("features") or {}).items() if k in FEATURES}
    features.update({"features.profiles": "true", "features.storage.volumes": "true"})
    problems: list[str] = []
    made: list[str] = []
    detail: dict[str, Any] = {"link": body.link}
    try:
        await lxd.query(
            "POST",
            "/1.0/projects",
            json={
                "name": name,
                "description": f"standby of {body.link}'s {name} (microcloud-ui)",
                "config": {**features, "replica.cluster": body.link},
            },
        )
        made.append("project")
        own = (await lxd.get(f"/1.0/projects/{name}")).get("config") or {}
        if own.get("features.profiles") != "true":  # pragma: no cover - LXD keeps what it's given
            raise HTTPException(502, f"LXD made {name} without its own profiles: not copying them")
        for prof in profiles:
            put = {
                "description": str(prof.get("description", "")),
                "config": prof.get("config") or {},
                "devices": prof.get("devices") or {},
            }
            try:
                if prof["name"] == "default":
                    await lxd.query(
                        "PUT", "/1.0/profiles/default", params={"project": name}, json=put
                    )
                else:
                    await lxd.query(
                        "POST",
                        "/1.0/profiles",
                        params={"project": name},
                        json={"name": prof["name"], **put},
                    )
                    made.append("profile:" + prof["name"])
            except LXDError as e:
                problems.append(f"profile {prof['name']}: {e}")
        async with link_lock(body.link):
            await _permissions(lxd, body.link, name, give=True)
        made.append("rights")
        await _set_mode(lxd, name, "standby")
    except (LXDError, HTTPException) as e:
        await _undo_accept(lxd, body.link, name, made)
        services.store.audit(
            session.user.username,
            "replication.accept",
            name,
            ok=False,
            detail={**detail, "error": str(getattr(e, "detail", e))},
        )
        raise
    services.store.audit(
        session.user.username,
        "replication.accept",
        name,
        detail={**detail, "profiles_refused": problems},
    )
    services.replication.forget()
    return {"project": name, "link": body.link, "problems": problems}


async def _undo_accept(lxd: LXDClient, link: str, name: str, made: list[str]) -> None:
    """What a failed accept made, undone in reverse: the project was new and empty."""
    for what in reversed(made):
        try:
            if what == "rights":
                async with link_lock(link):
                    await _permissions(lxd, link, name, give=False)
            elif what.startswith("profile:"):
                await lxd.query("DELETE", f"/1.0/profiles/{what[8:]}", params={"project": name})
            elif what == "project":
                await lxd.query("DELETE", f"/1.0/projects/{name}")
        except LXDError as e:  # said, and the rest still tried
            log.warning("undoing accept of %s: %s: %s", name, what, e)


# --- copy now, the schedule, unprotect ------------------------------------------------------


async def _replicators(lxd: LXDClient, project: str) -> list[dict[str, Any]]:
    reps: list[dict[str, Any]] = (
        await lxd.get("/1.0/replicators", project=project, recursion="1") or []
    )
    return reps


@router.post("/projects/{project}/copy")
async def copy_now(
    project: str, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """Run the project's replicator now (its operation for the page to follow)."""
    name = _project(project)
    reps = await _replicators(lxd, name)
    if not reps:
        raise HTTPException(409, f"{name} has no replicator here: it's copied from the other side")
    st = await audited(
        session,
        services.store,
        "replication.copy",
        name,
        operations.start(
            lxd,
            "PUT",
            f"/1.0/replicators/{reps[0]['name']}/state",
            params={"project": name},
            json={"action": "start"},
        ),
    )
    services.replication.forget()
    return st.as_dict()


class Schedule(BaseModel):
    replicator: str
    schedule: str


@router.put("/projects/{project}/schedule")
async def set_schedule(
    project: str, body: Schedule, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    name = _project(project)
    schedule = _schedule(body.schedule)
    rep = next((r for r in await _replicators(lxd, name) if r["name"] == body.replicator), None)
    if rep is None:
        raise HTTPException(404, f"no replicator {body.replicator} in {name}")
    config = {k: v for k, v in (rep.get("config") or {}).items() if k != "schedule"}
    if schedule:
        config["schedule"] = schedule
    await lxd.query(
        "PUT",
        f"/1.0/replicators/{rep['name']}",
        params={"project": name},
        json={"description": rep.get("description", ""), "config": config},
    )
    services.store.audit(
        session.user.username,
        "replication.schedule",
        name,
        detail={"replicator": rep["name"], "schedule": schedule},
    )
    services.replication.forget()
    return {"project": name, "replicator": rep["name"], "schedule": schedule}


@router.post("/projects/{project}/unprotect")
async def unprotect(
    project: str, session: AdminDep, lxd: LXDDep, services: ServicesDep
) -> dict[str, Any]:
    """Stop protecting it from this side: its replicators deleted, its replica mode
    cleared (forced on a standby, as LXD asks: it drops the record of who copies into it),
    the link's name taken off it and the other side's rights on it taken away. Its
    instances stay. The other side stops on its own page."""
    name = _project(project)
    pr = await lxd.get(f"/1.0/projects/{name}")
    config = dict(pr.get("config") or {})
    link = config.get("replica.cluster", "")
    if not link and not pr.get("replica_mode"):
        raise HTTPException(409, f"{name} isn't taking part in replication")
    try:
        for r in await _replicators(lxd, name):
            await lxd.query("DELETE", f"/1.0/replicators/{r['name']}", params={"project": name})
        if pr.get("replica_mode"):
            await _set_mode(lxd, name, "", force=pr.get("replica_mode") == "standby")
        if link:
            await _set_cluster(lxd, name, "")
            async with link_lock(link):
                await _permissions(lxd, link, name, give=False)
    except LXDError as e:
        services.store.audit(
            session.user.username,
            "replication.unprotect",
            name,
            ok=False,
            detail={"link": link, "error": str(e)},
        )
        raise
    services.store.audit(
        session.user.username, "replication.unprotect", name, detail={"link": link}
    )
    services.replication.forget()
    return {"project": name}
