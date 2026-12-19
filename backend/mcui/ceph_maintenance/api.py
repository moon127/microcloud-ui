"""Ceph maintenance's API (D110, D111): ``/api/ceph/maintenance``."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, HTTPException
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from mcui.api.deps import AdminDep, ClusterReadDep, ServicesDep
from mcui.ceph_maintenance import actions as ac
from mcui.ceph_maintenance import alerts as al
from mcui.ceph_maintenance import capacity as cp
from mcui.ceph_maintenance import health as hc
from mcui.ceph_maintenance import noout as no
from mcui.ceph_maintenance import tables
from mcui.ceph_maintenance.ceph import (
    ACT_CAPS,
    CAPS,
    Ceph,
    CephError,
    NotSetUp,
    act_keyring_path,
    custom_command,
    keyring_path,
    mon_addresses,
    read_key,
)

if TYPE_CHECKING:
    from mcui.services import Services

router = APIRouter(prefix="/api/ceph/maintenance")
FRESH = 10  # seconds a status answer is reused: every reader shares one run (review)
FRESH_CAPACITY = 60  # space changes slowly, and it takes eight ceph runs


class Shared:
    """The last answer, and one run at a time to make it: every reader within ``FRESH``
    seconds gets the same one."""

    def __init__(self, fresh: float = FRESH) -> None:
        self.lock = asyncio.Lock()
        self.fresh = fresh
        self.at = 0.0
        self.value: dict[str, Any] | None = None
        self.generation = 0  # bumped by forget(): an answer begun before isn't kept (review)

    async def get(self, make: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
        async with self.lock:
            # a failed answer is kept only briefly: the fix (a key, a port) shows soon (review)
            fresh = min(self.fresh, FRESH) if self.value and self.value.get("error") else self.fresh
            if self.value is None or time.monotonic() - self.at >= fresh:
                gen = self.generation
                value = await make()
                if gen != self.generation:  # an action ran meanwhile: give it, keep none
                    return value
                self.value = value
                self.at = time.monotonic()
            return self.value


@dataclass
class Care:
    """Ceph maintenance's state while it's on: its ceph runner and the shared answers."""

    ceph: Ceph
    status: Shared = field(default_factory=Shared)
    health: Shared = field(default_factory=Shared)
    capacity: Shared = field(default_factory=lambda: Shared(FRESH_CAPACITY))
    osds: Shared = field(default_factory=Shared)  # osd tree and dump, for members (U1.1)
    act: Ceph | None = None  # the actions' key (C4)
    acting: asyncio.Lock = field(default_factory=asyncio.Lock)  # one action at a time
    db: Any = None  # the app's database: the actions' history
    enabled: Callable[[], bool] = lambda: True  # its Settings switch (D111)
    watch: al.Watch = field(default_factory=al.Watch)  # since when Ceph can't be read (C5)

    async def alerts(self, ctx: Any) -> list[Any]:
        """Ceph maintenance's alerts (C5), for its own rule: from the shared capacity
        answer (no ceph runs of their own beyond its once a minute) and the history."""
        return await al.alerts(
            capacity=lambda: self.capacity.get(lambda: _capacity(self.ceph)),
            db=self.db,
            watch=self.watch,
            unknown=ctx.unknown,
            opened=ctx.open,
        )

    def forget(self) -> None:
        """After a change: every reader asks Ceph again."""
        for s in (self.status, self.health, self.capacity, self.osds):
            s.value = None
            s.generation += 1


def make(services: Services) -> Care:
    def mons() -> list[str]:
        c = services.collector
        last = c.ceph_last if c is not None else None
        if last is None or not last.ok:
            return []
        return mon_addresses([s.labels for s in last.exposition.by_name("ceph_mon_metadata")])

    tables.migrate(services.store.db)  # ceph_actions, renamed from exp_cephcare_actions once
    return Care(Ceph(mons), act=Ceph(mons, keyring=act_keyring_path), db=services.store.db)


def _care(services: Services) -> Care:
    care = services.ceph_maintenance
    if not isinstance(care, Care):  # pragma: no cover - setup() always made one
        raise HTTPException(503, "Ceph maintenance isn't available")
    return care


@router.get("/status")
async def status(_: ClusterReadDep, services: ServicesDep) -> dict[str, Any]:
    """What Ceph maintenance needs and whether it has it: the command, the key, the monitors, and
    one ``ceph status`` through them. The key's secret is never sent. Answers for
    ``FRESH`` seconds are shared, so readers never start more ceph processes than one."""
    care = _care(services)
    return await care.status.get(lambda: _status(care.ceph))


@router.get("/health")
async def health(_: ClusterReadDep, services: ServicesDep) -> dict[str, Any]:
    """Ceph's health checks, each explained (what it means, why it matters, what to do),
    and what Ceph is doing now. ``error`` says why there's nothing, e.g. no key yet."""
    care = _care(services)
    return await care.health.get(lambda: _health(care.ceph))


async def _health(ceph: Ceph) -> dict[str, Any]:
    try:
        detail = await ceph.run("health", "detail")
    except CephError as e:
        return {"error": str(e), **hc.health(None, None)}
    try:  # the checks are the main part: keep them if only the status fails (review)
        st = await ceph.run("status")
    except CephError as e:
        return {"error": str(e), **hc.health(detail, None)}
    return {"error": "", **hc.health(detail, st)}


async def _status(ceph: Ceph) -> dict[str, Any]:
    path = keyring_path()
    out: dict[str, Any] = {
        "command": "ceph (replaced for development)" if custom_command() else "ceph",
        "caps": CAPS,  # what the key should be allowed: the page's set-up command uses it
        "keyring": {"path": str(path) if path else "", "ok": False, "client": "", "problem": ""},
        "client_version": "",
        "mons": len(ceph._mons()),
        "connected": False,
        "error": "",
        "cluster": None,
    }
    try:
        key = read_key(path)
        out["keyring"].update(ok=True, client=key.client)
    except NotSetUp as e:
        out["keyring"]["problem"] = str(e)
    try:
        out["client_version"] = await ceph.version()
    except CephError as e:
        out["error"] = str(e)
        return out
    if not out["keyring"]["ok"]:
        return out
    try:
        st = await ceph.run("status")
        versions = await ceph.run("versions")
    except CephError as e:
        out["error"] = str(e)
        return out
    out["connected"] = True
    out["cluster"] = {
        "fsid": str((st or {}).get("fsid") or ""),
        "health": str(((st or {}).get("health") or {}).get("status") or ""),
        "versions": sorted(((versions or {}).get("overall") or {}).keys()),
    }
    return out


@router.get("/capacity")
async def capacity(_: ClusterReadDep, services: ServicesDep) -> dict[str, Any]:
    """Where the space goes and why one disk fills first: every disk against its fair
    share, what still fits before the first warning, space a member can't use, what a
    failed disk would do, and the balancer's view, each in plain words. Shared for
    ``FRESH_CAPACITY`` seconds."""
    care = _care(services)
    answer = await care.capacity.get(lambda: _capacity(care.ceph))
    return ac.with_history(answer, services.store.db, acting=_actions_key()["ok"])


# what C2 reads; the optional ones may fail (a module off, an older Ceph): without them the
# page says less, but still says the rest. The PGs are only the main pool's (review: all of
# a big cluster's would be tens of MB every minute).
NEEDED = (
    ("osd", "df", "tree"),
    ("df", "detail"),
    ("osd", "dump"),
    ("osd", "crush", "rule", "dump"),
)
OPTIONAL = (
    ("balancer", "status"),
    ("osd", "pool", "autoscale-status"),
    ("config", "get", "mgr", "mgr/balancer/upmap_max_deviation"),
)


async def _all(ceph: Ceph, runs: list[tuple[str, ...]], optional: bool) -> list[Any]:
    """Run them (two at a time, the runner's limit). A needed one failing cancels the rest,
    so they don't hold the slots status and health share (review); an optional one
    failing gives None."""

    async def one(args: tuple[str, ...]) -> Any:
        try:
            return await ceph.run(*args)
        except NotSetUp:
            raise
        except CephError:
            if optional:
                return None
            raise

    try:
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(one(a)) for a in runs]
    except* CephError as eg:
        raise eg.exceptions[0] from None
    return [t.result() for t in tasks]


async def _capacity(ceph: Ceph) -> dict[str, Any]:
    try:
        needed = await _all(ceph, list(NEEDED), optional=False)
        pool = cp.main_pool(needed[1])
        more = await _all(
            ceph, [*OPTIONAL, *([("pg", "ls-by-pool", pool)] if pool else [])], optional=True
        )
    except CephError as e:
        return {"error": str(e), **cp.capacity(*([None] * 8))}
    pgs = more[3] if len(more) > 3 else None
    tree, df, dump, rules = needed
    balancer, autoscale, deviation = more[:3]
    return {"error": "", **cp.capacity(tree, df, dump, rules, balancer, autoscale, deviation, pgs)}


class RunAction(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{16}$")  # a suggestion's id: the server finds it again


def _actions_key() -> dict[str, Any]:
    path = act_keyring_path()
    out = {"path": str(path) if path else "", "ok": False, "client": "", "problem": ""}
    try:
        out.update(ok=True, client=read_key(path).client)
    except NotSetUp as e:
        out["problem"] = str(e)
    return out


@router.get("/actions")
async def actions(_: AdminDep, services: ServicesDep) -> dict[str, Any]:
    """Whether actions are allowed here (the actions' key is in place), the rights that
    key should have, and the last actions with their undo. Cluster admins only."""
    _care(services)  # its tables exist
    return {
        "key": _actions_key(),
        "caps": ACT_CAPS,
        "history": ac.history(services.store.db),
    }


@router.post("/actions")
async def run_action(body: RunAction, session: AdminDep, services: ServicesDep) -> dict[str, Any]:
    """Run a suggestion's commands with the actions' key: the one with this id in a fresh
    answer, if the cluster is calm. 409 says why not."""
    care = _care(services)
    key = _actions_key()
    if not key["ok"] or care.act is None:
        raise HTTPException(409, f"actions aren't allowed here: {key['problem']}")
    async with care.acting:
        if not care.enabled():  # switched off while this waited its turn (review)
            raise HTTPException(
                404, "Ceph maintenance is switched off (Settings → Features (beta))"
            )
        try:
            done = await ac.run(
                db=services.store.db,
                audit=services.store.audit,
                act=care.act,
                read=care.ceph,
                fresh=lambda: _capacity(care.ceph),
                username=session.user.username,
                sid=body.id,
            )
        except ac.Refused as e:
            raise HTTPException(409, str(e)) from e
        finally:
            care.forget()
    return done


@router.post("/actions/{action_id}/undo")
async def undo_action(
    action_id: Annotated[int, PathParam(ge=1, le=2**62)], session: AdminDep, services: ServicesDep
) -> dict[str, Any]:
    """Run an action's undo, with no calm check: backing out works halfway through."""
    care = _care(services)
    key = _actions_key()
    if not key["ok"] or care.act is None:
        raise HTTPException(409, f"actions aren't allowed here: {key['problem']}")
    async with care.acting:
        if not care.enabled():  # switched off while this waited its turn (review)
            raise HTTPException(
                404, "Ceph maintenance is switched off (Settings → Features (beta))"
            )
        try:
            done = await ac.undo(
                db=services.store.db,
                audit=services.store.audit,
                act=care.act,
                username=session.user.username,
                action_id=action_id,
            )
        except ac.Refused as e:
            raise HTTPException(409, str(e)) from e
        finally:
            care.forget()
    return done


HostName = Annotated[str, PathParam(pattern=no.HOST.pattern)]


async def _osds(ceph: Ceph) -> dict[str, Any]:
    """``osd tree`` and ``osd dump``, read once for every member page (review)."""
    try:
        tree, dump = await asyncio.gather(ceph.run("osd", "tree"), ceph.run("osd", "dump"))
    except CephError as e:
        return {"error": str(e)}
    return {"error": "", "tree": tree, "dump": dump}


@router.get("/members/{host}")
async def member(host: HostName, _: ClusterReadDep, services: ServicesDep) -> dict[str, Any]:
    """Ceph's side of a member's maintenance (D115, U1.1): whether it's a Ceph host, its
    disks, whether ``noout`` is set on them, the commands to do it by hand, and whether
    the app may do it (the actions' key is in place). ``error`` says why it can't tell."""
    care = _care(services)
    can_run = bool(_actions_key()["ok"] and care.act is not None)
    got = await care.osds.get(lambda: _osds(care.ceph))
    if got["error"]:
        return {**no.member(host, None, None), "error": got["error"], "can_run": can_run}
    return {**no.member(host, got["tree"], got["dump"]), "error": "", "can_run": can_run}


class Noout(BaseModel):
    on: bool


@router.post("/members/{host}/noout")
async def set_noout(
    host: HostName, body: Noout, session: AdminDep, services: ServicesDep
) -> dict[str, Any]:
    """Set or unset ``noout`` on one host's disks, with the actions' key. 409 says why not
    (no actions' key, or one without this right yet)."""
    care = _care(services)
    key = _actions_key()
    if not key["ok"] or care.act is None:
        raise HTTPException(409, f"actions aren't allowed here: {key['problem']}")
    verb = "set-group" if body.on else "unset-group"
    detail = {"on": body.on}
    async with care.acting:
        if not care.enabled():  # switched off while this waited its turn
            raise HTTPException(
                404, "Ceph maintenance is switched off (Settings → Features (beta))"
            )
        try:
            tree, dump = await asyncio.gather(
                care.ceph.run("osd", "tree"), care.ceph.run("osd", "dump")
            )
        except CephError as e:
            raise HTTPException(502, f"Couldn't read Ceph: {e}") from e
        # unsetting is allowed for a host no longer in the tree but still flagged (review)
        flagged = host in no.flags(dump)[0]
        if host not in no.hosts(tree) and not (flagged and not body.on):
            raise HTTPException(404, f"{host} has no Ceph disks")
        try:
            said = await care.act.do("osd", verb, "noout", host)
        except CephError as e:
            services.store.audit(
                session.user.username,
                "ceph.noout",
                host,
                ok=False,
                detail={**detail, "error": str(e)},
            )
            if e.code == "EACCES":
                raise HTTPException(
                    409,
                    "The actions' key can't set noout yet: give it the newer rights "
                    "(Ceph maintenance's guide, Update the key's rights), or run "
                    f"`{no.commands(host)['set' if body.on else 'unset']}` on a member",
                ) from e
            raise HTTPException(502, f"Ceph refused: {e}") from e
        finally:
            care.forget()
    services.store.audit(session.user.username, "ceph.noout", host, ok=True, detail=detail)
    return {"host": host, "noout": body.on, "said": said}
