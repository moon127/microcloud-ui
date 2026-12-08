"""Suggestions, with the commands to run (D110, C3): what would help the space and the
balance found by ``capacity``, as commands for a member, with what each changes, how to
undo it and what to check first. Ceph care never runs them: its key can only read.

One step at a time: while the balancer can still be told to even out the disks more
closely, that's the suggestion; only once it's done all it can (or is off) does the page
suggest moving placement groups by hand (``osd pg-upmap-items``) from a disk holding more
than its share to another disk on its member, with the balancer turned off first, since
it removes hand-made moves it disagrees with (seen in the lab, within a minute). A PG's
upmap list is replaced as a whole, so a suggestion keeps the moves already on it, and its
undo puts them back. Everything that ends up in a command is checked against an
allow-list: these lines are pasted into a root shell."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcui.experimental.cephcare.capacity import Bucket, Osd, Pool

CEPH = "sudo microceph.ceph"
MAX_MOVES = 10  # PGs moved by one suggestion: small steps
PGID = re.compile(r"(\d{1,9})\.([0-9a-f]{1,8})")  # a replicated pool's PG: <pool>.<hex>
SAFE = re.compile(r"sudo microceph(\.ceph)? [A-Za-z0-9 ._/=#-]+")  # what a command may hold
MODES = frozenset({"upmap", "crush-compat", "read", "upmap-read", "none"})
DISK_ADD = "sudo microceph disk add /dev/sdX"
DISK_NOTE = "Adding a disk moves data onto it for a while; it has no one-line undo."
DISK_BEFORE = (
    "Replace /dev/sdX with an empty disk on that member: `sudo microceph disk list` shows "
    "the ones it can use, and `lsblk` which is which; prefer its /dev/disk/by-id/ name. "
    "Everything on it is lost."
)


def _d(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _l(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10**6 else None


def _bytes(v: Any) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float):
        return 0.0
    try:
        f = float(v)
    except OverflowError:
        return 0.0
    return f if math.isfinite(f) and f > 0 else 0.0


@dataclass
class Pg:
    pgid: str
    up: list[int]
    clean: bool
    bytes: float


def pgs_of(pgs: Any, pool: int) -> list[Pg]:
    """The pool's PGs from ``pg ls-by-pool``: where each is (its up set) and its size.
    A PG whose id isn't ``<pool>.<hex>`` is left out: it would go into a command."""
    out = []
    for p in map(_d, _l(_d(pgs).get("pg_stats"))):
        pgid = str(p.get("pgid", ""))
        m = PGID.fullmatch(pgid)
        if not m or int(m.group(1)) != pool:
            continue
        up = [o for o in map(_int, _l(p.get("up") or p.get("acting"))) if o is not None]
        out.append(
            Pg(
                pgid=pgid,
                up=up,
                clean=set(str(p.get("state", "")).split("+")) == {"active", "clean"},
                bytes=_bytes(_d(p.get("stat_sum")).get("num_bytes")),
            )
        )
    return out


def upmaps(dump: Any) -> tuple[dict[str, list[tuple[int, int]]], set[str]]:
    """The moves already in the map: ``pg_upmap_items`` per PG, and PGs left alone (a
    whole ``pg_upmap``, or a pair that can't be read: a command would drop it)."""
    items: dict[str, list[tuple[int, int]]] = {}
    skip: set[str] = set()
    for it in map(_d, _l(_d(dump).get("pg_upmap_items"))):
        pgid = str(it.get("pgid", ""))
        pairs = []
        for m in map(_d, _l(it.get("mappings"))):
            f, t = _int(m.get("from")), _int(m.get("to"))
            if f is None or t is None:
                skip.add(pgid)
            else:
                pairs.append((f, t))
        items[pgid] = pairs
    skip |= {str(_d(u).get("pgid", "")) for u in _l(_d(dump).get("pg_upmap"))}
    return items, skip


def _changing(dump: Any) -> bool:
    """A pool's PG count is changing (a split or a merge under way): moves would pin PGs
    about to change, and the balancer's "nothing to do" may only mean that."""
    for p in map(_d, _l(_d(dump).get("pools"))):
        for a, b in (("pg_num", "pg_num_target"), ("pgp_num", "pgp_num_target")):
            if b in p and p.get(a) != p.get(b):
                return True
    return False


def _pairs(pairs: list[tuple[int, int]]) -> str:
    return " ".join(f"{f} {t}" for f, t in pairs)


def move_command(pgid: str, old: list[tuple[int, int]], src: int, dst: int) -> tuple[str, str]:
    """The command moving a PG's copy from ``src`` to ``dst``, keeping the moves already
    on it, and the command putting them back. Ceph applies the pairs one after another to
    the PG's set, so a pair that moved a copy onto ``src`` is changed to move it straight
    to ``dst`` (dropped if that's where it came from)."""
    new: list[tuple[int, int]] = []
    done = False
    for f, t in old:
        if t == src and not done:
            done = True
            if f != dst:
                new.append((f, dst))
        else:
            new.append((f, t))
    if not done:
        new.append((src, dst))
    do = (
        f"{CEPH} osd pg-upmap-items {pgid} {_pairs(new)}"
        if new
        else f"{CEPH} osd rm-pg-upmap-items {pgid}"
    )
    undo = (
        f"{CEPH} osd pg-upmap-items {pgid} {_pairs(old)}"
        if old
        else f"{CEPH} osd rm-pg-upmap-items {pgid}"
    )
    return do, undo


def _size(n: float) -> str:
    from mcui.experimental.cephcare.capacity import size

    return size(n)


def _pct(r: float) -> str:
    return f"{r * 100:.1f}%"


def _safe(t: dict[str, Any]) -> bool:
    """Every line to paste is a ``sudo microceph…`` command of plain words (review)."""
    return all(SAFE.fullmatch(c) for c in [*t["commands"], *t["undo"]])


def suggestions(
    *,
    main: Pool | None,
    domain: str,
    one_each: bool,
    buckets: list[Bucket],
    eligible: list[Osd],
    down: bool,
    pgs: Any,
    dump: Any,
    autoscale_busy: bool,
    balancer: dict[str, Any],
    deviation: int,
    near: float,
    backfill: float,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    ids = {o.id for o in eligible}
    place = "member" if domain == "host" else domain
    replicated = bool(main) and not (main and main.erasure)
    over_share = any(o.total and (o.used - o.fair) / o.total >= 0.02 for o in eligible)
    known = bool(balancer)  # unread (a failed run): no balancer advice, and no moves
    active = bool(balancer.get("active"))
    stuck = known and (
        bool(balancer.get("no_optimization_needed"))
        or "Unable to find further optimization" in str(balancer.get("optimize_result", ""))
    )
    changing = _changing(dump) or autoscale_busy
    layout = bool(main) and replicated and one_each and domain != "osd"

    # 1. the balancer first: on, then as close as it goes; only then by hand
    mode = str(balancer.get("mode") or "")
    if known and not active:
        out.append(
            {
                "kind": "balancer-on",
                "title": "Turn the balancer on",
                "why": "It evens out the data between disks by moving placement groups, a few "
                "at a time, and may do all that's needed. Or, if you turned it off to move "
                "PGs by hand, leave it off and use the suggestions below instead: one or the "
                "other.",
                "effect": "Data moves gradually towards an even spread; this page shows the "
                "result. It undoes hand-made moves it disagrees with.",
                "before": "Check every client is recent enough for its upmap mode: "
                f"`{CEPH} osd dump | grep require_min_compat_client` should say luminous or "
                "later; if not, ask before changing it.",
                "commands": [f"{CEPH} balancer mode upmap", f"{CEPH} balancer on"],
                "undo": [f"{CEPH} balancer off"]
                + ([f"{CEPH} balancer mode {mode}"] if mode in MODES and mode != "upmap" else []),
                "note": "",
            }
        )
    elif known and deviation > 1 and over_share:
        out.append(
            {
                "kind": "deviation",
                "title": "Let the balancer even out the disks more closely",
                "why": f"It stops once each disk is within {deviation} PGs of its target; with "
                "big PGs that leaves the disks several percent apart. Try this before moving "
                "PGs by hand.",
                "effect": "It moves a few more PGs in the background until each disk is within "
                "1 of its target.",
                "before": "",
                "commands": [f"{CEPH} config set mgr mgr/balancer/upmap_max_deviation 1"],
                "undo": [f"{CEPH} config set mgr mgr/balancer/upmap_max_deviation {deviation}"],
                "note": "Undoing it changes the setting only; data already moved stays.",
            }
        )

    # 2. by hand, within a member: only once the balancer can't, nothing is changing and
    # every disk is up
    # (with the balancer off, moving by hand is the other choice beside turning it on: one
    # turned off to move PGs by hand looks just the same; C4's lab run)
    tighten = any(t["kind"] == "deviation" for t in out)
    by_hand = known and (not active or stuck) and not tighten and not changing and not down
    if layout and main and by_hand:
        items, skip = upmaps(dump)
        pool_pgs = pgs_of(pgs, main.id)
        taken: set[str] = set()  # a PG in one suggestion only: each command sets its whole list
        planned: dict[int, float] = {}  # bytes already planned onto (+) or off (-) each disk
        for b in buckets:
            disks = [o for o in b.osds if o.id in ids and o.total > 0]

            def now(o: Osd) -> float:
                return o.used + planned.get(o.id, 0.0)

            for o in sorted(disks, key=lambda o: (o.used - o.fair) / o.total, reverse=True):
                if (now(o) - o.fair) / o.total < 0.02 or o.ratio < near - 0.10:
                    continue  # as the "more than its share" card: only disks near the first warning
                takers = [x for x in disks if x is not o and x.fair - now(x) > 0]
                if not takers:
                    continue
                x = max(takers, key=lambda x: x.fair - now(x))
                # no further than its share, and never past nearfull on the taking disk
                goal = min(now(o) - o.fair, x.fair - now(x), near * x.total - now(x))
                cands = sorted(
                    (
                        p
                        for p in pool_pgs
                        if p.clean
                        and o.id in p.up
                        and x.id not in p.up
                        and p.pgid not in skip
                        and p.pgid not in taken
                    ),
                    key=lambda p: -p.bytes,
                )
                picked: list[Pg] = []
                moved = 0.0
                for p in cands:
                    if len(picked) >= MAX_MOVES:
                        break
                    if (
                        p.bytes > 0
                        and moved + p.bytes <= goal + p.bytes / 2
                        and now(x) + moved + p.bytes < near * x.total
                    ):
                        picked.append(p)
                        moved += p.bytes
                if not picked:
                    continue
                cmds, undos = [], []
                for p in picked:
                    do, undo = move_command(p.pgid, items.get(p.pgid, []), o.id, x.id)
                    cmds.append(do)
                    undos.append(undo)
                o_before, x_before = now(o), now(x)
                t = {
                    "kind": "move-pgs",
                    "title": f"Move {len(picked)} of {main.name}'s PGs from {o.name} to "
                    f"{x.name} on {b.name}",
                    "why": f"{o.name} holds more than its share of {b.name}'s data and "
                    f"{x.name} less. Each line moves one placement group's copy between the "
                    f"two disks of {b.name}, so every {place} still holds one copy.",
                    "effect": f"About {_size(moved)} moves: {o.name} from "
                    f"{_pct(o_before / o.total)} "
                    f"to about {_pct((o_before - moved) / o.total)}, {x.name} from "
                    f"{_pct(x_before / x.total)} to about {_pct((x_before + moved) / x.total)}"
                    + (" (counting the moves above)" if {o.id, x.id} & set(planned) else "")
                    + ". Ceph copies it in the background and keeps the old copy in use until "
                    "the new one is complete, so the data never has a copy fewer; disk-heavy "
                    "instances may be slower meanwhile.",
                    "before": (
                        "Turn the balancer off first (the suggestion above), then "
                        if active
                        else "Leave the balancer off while these moves matter. "
                    )
                    + (
                        "reload this page, so the commands match the map as it is now. "
                        if active
                        else "Reload this page just before, so the commands match the map as it "
                        "is now. "
                    )
                    + "Run them when Right now shows every placement group active+clean and "
                    f"nothing recovering (`{CEPH} pg stat`). They can all go at once; to go "
                    "slower, run one and wait for active+clean before the next.",
                    "commands": cmds,
                    "undo": undos,
                    "note": "If a PG already had moves (by hand or by the balancer), the command "
                    "keeps them, and Undo restores them as they were when the page loaded. "
                    "Undoing copies the data back. If the balancer is turned on again, it may "
                    "undo these moves.",
                    "osd": o.name,
                }
                if not _safe(t):
                    continue
                taken.update(p.pgid for p in picked)
                planned[o.id] = planned.get(o.id, 0.0) - moved
                planned[x.id] = planned.get(x.id, 0.0) + moved
                out.append(t)
        if active and any(t["kind"] == "move-pgs" for t in out):
            out.insert(
                0,
                {
                    "kind": "balancer-pause",
                    "title": "Turn the balancer off, to move PGs by hand",
                    "why": "The balancer removes hand-made moves it disagrees with, usually "
                    "within a minute, and it says it has nothing more it can do here anyway.",
                    "effect": "The balancer stops moving data, for every pool, until you turn it "
                    "on again; Ceph shows no warning while it's off, so note that you did it. "
                    "The moves below stay.",
                    "before": "",
                    "commands": [f"{CEPH} balancer off"],
                    "undo": [f"{CEPH} balancer on"],
                    "note": "Turn it on again when the disks change, e.g. after adding one; it "
                    "may then undo hand-made moves.",
                },
            )

    # 3. room for a failed disk, and space a bigger member can't use (not while a disk is
    # down or out: its member looks smaller than it is)
    if layout and not down:
        short = []
        for b in buckets:
            disks = [o for o in b.osds if o.id in ids]
            if len(disks) < 2:
                continue
            biggest = max(disks, key=lambda o: o.total)
            left = b.total - biggest.total
            free = b.used - backfill * left
            if free > 0:
                short.append((b, free, b.used / backfill - left))
        if short:
            free = max(s[1] for s in short)
            disks_needed = ", ".join(
                f"a new disk of at least {_size(add)} on {b.name}" for b, _, add in short
            )
            out.append(
                {
                    "kind": "failure-room",
                    "title": "Make room for a failed disk",
                    "why": f"If a disk failed, its {place}'s other disks would have to take its "
                    "data, and on " + ", ".join(b.name for b, _, _ in short) + " they couldn't. "
                    "Nothing is wrong now: until you do this, a failed disk would leave some data "
                    "a copy short (still readable) until it's replaced.",
                    "effect": f"Free about {_size(free)} of stored data (every {place} holds a "
                    f"copy, so that frees as much on each), or add {disks_needed}, so its other "
                    "disks could take the biggest one's data. An estimate.",
                    "before": DISK_BEFORE,
                    "commands": [DISK_ADD],
                    "undo": [],
                    "note": DISK_NOTE,
                }
            )
        smallest = min((b.total for b in buckets), default=0.0)
        biggest_b = max((b.total for b in buckets), default=0.0)
        if biggest_b - smallest > 0.05 * biggest_b:
            adds = [
                (b, biggest_b - b.total) for b in buckets if biggest_b - b.total > 0.05 * biggest_b
            ]
            out.append(
                {
                    "kind": "use-spare",
                    "title": f"Use the bigger {place}'s spare space",
                    "why": f"Every {place} holds a copy, so the smallest sets the limit.",
                    "effect": "Add about "
                    + " and ".join(f"{_size(a)} to {b.name}" for b, a in adds)
                    + f" to match the biggest {place}; the pool can then use all of it. A disk "
                    "big enough for this and the one above covers both.",
                    "before": DISK_BEFORE,
                    "commands": [DISK_ADD],
                    "undo": [],
                    "note": DISK_NOTE,
                }
            )
    safe: list[dict[str, Any]] = [t for t in out if _safe(t)]
    for one in safe:
        # what the page sends back to run one (C4): the server finds it again by this, in
        # a fresh answer, so a stale or edited suggestion can't run
        one["id"] = suggestion_id(one)
        # moves only once the balancer is off: it removes them (lab; the server checks too)
        one["runnable"] = one["kind"] in RUNNABLE and not (one["kind"] == "move-pgs" and active)
    return safe


RUNNABLE = frozenset({"balancer-on", "deviation", "balancer-pause", "move-pgs"})


def suggestion_id(t: dict[str, Any]) -> str:
    import hashlib

    body = "\n".join([t["kind"], *t["commands"], "--", *t["undo"]])
    return hashlib.sha256(body.encode()).hexdigest()[:16]
