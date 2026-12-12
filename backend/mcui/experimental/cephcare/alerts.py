"""Ceph care's alerts (D110, C5), through the experimental rule: only what the app's own
Ceph alerts (from the mgr's metrics) can't see. The owner's choice (2026-12-09):

1. a disk at or past backfillfull: critical (Ceph says only HEALTH_WARN);
2. little room before the first warning: data that fits before a disk reaches nearfull
   is under 5% of the main pool's data;
4. Ceph care turned the balancer off a week ago or more and it's still off;
5. Ceph care can't read Ceph for 10 minutes or more;
6. an action, or its undo, stopped partway (some lines ran) and nothing came after it.

(A failed disk's data not fitting is left out: it's a standing risk, on the page.)
Keys are ``experimental:cephcare:<what>[:<which>]``. What can't be judged this round
(Ceph unreadable or slow, the balancer's status unread, a disk past nearfull for the
room) goes into ``unknown``, so an open alert neither clears nor fires again. An open
alert clears only a little past its line (``margin``), so it doesn't flap (review)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

from mcui.alerts.store import Alert
from mcui.experimental.cephcare.capacity import size

RULE = "experimental"
PREFIX = "cephcare"
ROOM = 0.05  # alert 2: under this share of the main pool's data fits before nearfull
ROOM_CLEAR = 0.06  # …and an open one clears only at this
DISK_CLEAR = 0.01  # alert 1 clears only this far below backfillfull
PAUSED = 7 * 86400  # alert 4: the balancer off this long, after Ceph care turned it off
UNREADABLE = 600  # alert 5: Ceph unreadable this long
WAIT = 5.0  # seconds a round waits for Ceph's answer: never holding up the other alerts
TEXT = 200  # Ceph's words in an alert (it goes to chat and mail): this many characters
LINK = "/ceph-care"


def _key(what: str) -> str:
    return f"{RULE}:{PREFIX}:{what}"


def _alert(what: str, severity: str, title: str, detail: str, anchor: str = "") -> Alert:
    return Alert(
        RULE,
        f"{PREFIX}:{what}",
        severity,  # type: ignore[arg-type]
        title,
        detail,
        LINK + (f"#{anchor}" if anchor else ""),
    )


def _short(text: Any) -> str:
    t = " ".join(str(text).split())
    return t if len(t) <= TEXT else t[: TEXT - 1] + "…"


class Watch:
    """Since when Ceph care can't read Ceph (kept in memory: after a restart the alert
    is held, not cleared, until 10 minutes have passed again)."""

    def __init__(self) -> None:
        self.failing_since: float | None = None


def _readings(answer: dict[str, Any], opened: dict[str, str], unknown: set[str]) -> list[Alert]:
    """1, 2 and 4: what needs a reading of Ceph."""
    out: list[Alert] = []
    ratios = answer.get("ratios") or {}
    near = float(ratios.get("nearfull") or 0.85)
    backfill = float(ratios.get("backfillfull") or 0.90)
    full = float(ratios.get("full") or 0.95)
    past_near = False
    for h in answer.get("hosts") or []:
        for o in h.get("osds") or []:
            if not (o.get("up") and o.get("in")):
                continue
            r = float(o.get("ratio") or 0)
            past_near = past_near or r >= near
            what = f"backfillfull:{o['name']}"
            line = backfill - (DISK_CLEAR if _key(what) in opened else 0.0)
            if r < line:
                continue
            where = f"{o['name']} on {h['name']}" if h.get("name") else o["name"]
            if r >= full:
                said = (
                    f"At or past the full ratio ({full * 100:.0f}%): writes to the pools on it "
                    "are stopped. Free space now: delete snapshots, backups, unused volumes or "
                    "images."
                )
            else:
                said = (
                    f"At or past backfillfull ({backfill * 100:.0f}%): Ceph no longer copies "
                    f"data onto it, and at the full ratio ({full * 100:.0f}%) writes to the "
                    "pools on it stop. Free space or add a disk now."
                )
            out.append(
                _alert(what, "critical", f"{where} is {r * 100:.1f}% full", said, "cc-space")
            )

    # 2. room before the first warning; once a disk is past nearfull, Ceph's own warning
    # takes over and an open one is held, not cleared ("resolved" as things got worse)
    head = answer.get("headroom") or {}
    main = next((p for p in answer.get("pools") or [] if p.get("name") == head.get("pool")), None)
    if past_near:
        unknown.add(_key("room"))
    elif head.get("first") and main and main.get("stored", 0) > 0:
        room = float(head.get("to_nearfull") or 0)
        share = ROOM_CLEAR if _key("room") in opened else ROOM
        if room < share * main["stored"]:
            out.append(
                _alert(
                    "room",
                    "warning",
                    f"About {size(room)} more data before {head['first']} reaches nearfull",
                    f"That's under {ROOM * 100:.0f}% of the {size(main['stored'])} in "
                    f"{main['name']}: Ceph's first warning comes soon. Free space, add a "
                    "disk, or see Ceph care's suggestions. (An estimate.)",
                    "cc-space",
                )
            )
    return out


def _balancer(answer: dict[str, Any], db: Any, t: float, unknown: set[str]) -> list[Alert]:
    """4. Ceph care's pause, a week on: only when Ceph's balancer status was read."""
    bal = answer.get("balancer") or {}
    if not bal.get("known", True):
        unknown.add(_key("balancer-off"))  # its status unread this round: no judgement
        return []
    if bal.get("active"):
        return []
    r = db.execute(
        "SELECT at FROM exp_cephcare_actions WHERE kind = 'balancer-pause' AND ok = 1 "
        "AND undone_at IS NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if r is None or t - r["at"] < PAUSED:
        return []
    days = int((t - r["at"]) // 86400)
    return [
        _alert(
            "balancer-off",
            "warning",
            f"The balancer has been off for {days} days",
            "Ceph care turned it off to move placement groups by hand, and Ceph gives no "
            "warning while it's off. Undo that action when the moves no longer matter (e.g. "
            "after adding a disk).",
            "cc-actions",
        )
    ]


def _stopped(db: Any) -> list[Alert]:
    """6. An action, or its undo, that stopped partway, and nothing ran after it (an
    action after it means it was dealt with, by hand or otherwise; review)."""
    out: list[Alert] = []
    rows = db.execute(
        "SELECT id, title, results, ok, undo_results FROM exp_cephcare_actions "
        "WHERE undone_at IS NULL ORDER BY id"
    ).fetchall()
    last_ran = max(
        (r["id"] for r in rows if any(x.get("ok") for x in json.loads(r["results"] or "[]"))),
        default=0,
    )
    for r in rows:
        results = json.loads(r["results"] or "[]")
        undo = json.loads(r["undo_results"] or "null")
        if undo and any(x.get("ok") for x in undo) and not all(x.get("ok") for x in undo):
            what, lines = "Its undo", undo  # an undo half done
        elif not r["ok"] and any(x.get("ok") for x in results):
            what, lines = "Some of its commands", results
        else:
            continue
        if r["id"] < last_ran:
            continue  # something ran after it
        failed: dict[str, Any] = next((x for x in lines if not x.get("ok")), {})
        out.append(
            _alert(
                f"stopped:{r['id']}",
                "warning",
                f"A Ceph care action stopped partway: {r['title']}",
                f"{what} ran; then {_short(failed.get('line', 'one'))} failed "
                f"({_short(failed.get('said', ''))}). Undo it from Ceph care's Actions, or "
                "finish it by hand and acknowledge this alert.",
                "cc-actions",
            )
        )
    return out


async def alerts(
    *,
    capacity: Callable[[], Awaitable[dict[str, Any]]],
    db: Any,
    watch: Watch,
    unknown: set[str],
    opened: dict[str, str] | None = None,
    now: Callable[[], float] = time.time,
    wait: float = WAIT,
) -> list[Alert]:
    out: list[Alert] = []
    opened = opened or {}
    t = now()
    reading = {_key("backfillfull:"), _key("room"), _key("balancer-off")}
    try:
        # shielded: a slow Ceph finishes in the background and the next round uses it
        answer = await asyncio.wait_for(asyncio.shield(asyncio.ensure_future(capacity())), wait)
    except TimeoutError:
        answer = None  # no news this round: everything stays as it was
        unknown.update(reading | {_key("unreadable")})
    except Exception as e:  # noqa: BLE001 - counted as not reading Ceph, so it's alerted
        answer = {"error": f"Ceph care's alerts failed: {type(e).__name__}"}

    if answer is not None and answer.get("error"):
        watch.failing_since = watch.failing_since or t
        unknown.update(reading)  # can't judge them: they stay as they were
        if t - watch.failing_since >= UNREADABLE:
            mins = int((t - watch.failing_since) // 60)
            out.append(
                _alert(
                    "unreadable",
                    "warning",
                    "Ceph care can't read Ceph",
                    f"For {mins} minutes: {_short(answer['error'])}. Its other alerts can't "
                    "see changes meanwhile; the page says what's missing.",
                    "cc-connection",
                )
            )
        else:
            unknown.add(_key("unreadable"))  # e.g. after a restart: held, not cleared
    elif answer is not None:
        watch.failing_since = None
        try:
            out += _readings(answer, opened, unknown)
            out += _balancer(answer, db, t, unknown)
        except Exception:  # noqa: BLE001 - an odd answer: hold these, keep the rest
            unknown.update(reading)
    out += _stopped(db)  # needs no reading
    return out
