"""Ceph care's actions (D110, C4): run a suggestion's commands, with the actions' own key.

Only an admin, only after a confirmation, only a suggestion the server finds again in a
fresh answer (the page sends its id, never commands), only when the cluster is calm
(every placement group active+clean, every disk up and in, none past backfillfull), and
every line checked again against what the actions' key is for. Each action is kept with
its undo and written to the audit log. Undo runs without the calm check: backing out
must work halfway through a move."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from mcui.experimental.cephcare import suggest
from mcui.experimental.cephcare.ceph import Ceph, CephError

TABLE_STEPS = [
    """CREATE TABLE exp_cephcare_actions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at REAL NOT NULL,
        username TEXT NOT NULL,
        kind TEXT NOT NULL,
        title TEXT NOT NULL,
        commands TEXT NOT NULL,
        undo TEXT NOT NULL,
        results TEXT NOT NULL,
        ok INTEGER NOT NULL,
        undone_at REAL,
        undone_by TEXT,
        undo_results TEXT
    )""",
    # when an undo was last tried (it counts for the cool-down, even if it failed; review)
    "ALTER TABLE exp_cephcare_actions ADD COLUMN undo_at REAL",
]

PREFIX = "sudo microceph.ceph "
PGID = r"\d{1,9}\.[0-9a-f]{1,8}"
OSD = r"\d{1,6}"
# each line an action may run, whole: what the actions' key allows, nothing more
LINES = [
    re.compile(rf"osd pg-upmap-items {PGID}( {OSD} {OSD}){{1,8}}", re.ASCII),
    re.compile(rf"osd rm-pg-upmap-items {PGID}", re.ASCII),
    re.compile(r"balancer (on|off)"),
    re.compile(r"balancer mode (upmap|crush-compat|read|upmap-read|none)"),
    re.compile(r"config set mgr mgr/balancer/upmap_max_deviation \d{1,3}", re.ASCII),
    re.compile(r"config rm mgr mgr/balancer/upmap_max_deviation"),
]
# routine alongside active+clean: a calm cluster still scrubs and trims snapshots (review)
ROUTINE = frozenset({"active", "clean", "scrubbing", "deep", "snaptrim", "snaptrim_wait"})


COOL = 30  # seconds after an action before the next: Ceph's PG states catch up (lab)


class Refused(Exception):
    """Not run: why, in a sentence for the page."""


def args_of(line: str) -> list[str]:
    """A suggestion's line as ceph's arguments, if it's one an action may run."""
    if not line.startswith(PREFIX):
        raise Refused(f"not a command an action runs: {line}")
    rest = line[len(PREFIX) :]
    if not any(p.fullmatch(rest) for p in LINES):
        raise Refused(f"not a command an action runs: {line}")
    return rest.split(" ")


def calm(answer: dict[str, Any], pgstat: Any) -> str:
    """Why the cluster isn't calm enough to change, or "" when it is."""
    if answer.get("error"):
        return f"couldn't read Ceph: {answer['error']}"
    summary = pgstat.get("pg_summary") if isinstance(pgstat, dict) else None
    states = summary.get("num_pg_by_state") if isinstance(summary, dict) else None
    if not isinstance(states, list) or not states:
        return "couldn't read the placement groups' states"

    def routine(name: Any) -> bool:
        words = set(str(name).split("+"))
        return {"active", "clean"} <= words <= ROUTINE

    busy = [s for s in states if isinstance(s, dict) and not routine(s.get("name"))]
    if busy:
        names = ", ".join(f"{s.get('num')} {s.get('name')}" for s in busy[:3])
        return f"not every placement group is active+clean ({names}): wait until it is"
    backfill = answer["ratios"]["backfillfull"]
    for h in answer["hosts"]:
        for o in h["osds"]:
            if not o["up"] or not o["in"]:
                return f"{o['name']} is down or out: bring it back first"
            if o["ratio"] >= backfill:
                return f"{o['name']} is at or past backfillfull: free space first"
    return ""


async def _run_lines(act: Ceph, lines: list[str], progress: list[dict[str, Any]]) -> bool:
    """Run them in order, each result appended to ``progress`` as it comes; stop at the
    first failure (the rest don't run). Anything going wrong is that line's failure, so
    what ran is always known (review)."""
    argss = [args_of(line) for line in lines]  # all checked before any runs
    for line, args in zip(lines, argss, strict=True):
        try:
            said = await act.do(*args)
        except CephError as e:
            progress.append({"line": line, "ok": False, "said": str(e)})
            return False
        except Exception as e:  # noqa: BLE001 - recorded, not swallowed: the action stops
            progress.append({"line": line, "ok": False, "said": f"{type(e).__name__}: {e}"})
            return False
        progress.append({"line": line, "ok": True, "said": said})
    return True


def row(r: Any) -> dict[str, Any]:
    return {
        "id": r["id"],
        "at": r["at"],
        "username": r["username"],
        "kind": r["kind"],
        "title": r["title"],
        "commands": json.loads(r["commands"]),
        "undo": json.loads(r["undo"]),
        "results": json.loads(r["results"]),
        "ok": bool(r["ok"]),
        "undone_at": r["undone_at"],
        "undone_by": r["undone_by"],
        "undo_results": json.loads(r["undo_results"]) if r["undo_results"] else None,
    }


def last_change(db: Any) -> float | None:
    """When Ceph care last changed something: an action, or an undo tried."""
    r = db.execute(
        "SELECT MAX(MAX(at), COALESCE(MAX(undo_at), 0)) FROM exp_cephcare_actions"
    ).fetchone()
    return r[0] if r and r[0] else None


def paused(db: Any) -> bool:
    """Ceph care turned the balancer off and that isn't undone: its undo is the way back."""
    r = db.execute(
        "SELECT 1 FROM exp_cephcare_actions WHERE kind = 'balancer-pause' AND ok = 1 "
        "AND undone_at IS NULL LIMIT 1"
    ).fetchone()
    return r is not None


def with_history(answer: dict[str, Any], db: Any, acting: bool = True) -> dict[str, Any]:
    """The answer as this cluster's history makes it: after Ceph care paused the balancer
    for moves by hand, "turn the balancer on" isn't offered (it would undo them; lab), its
    undo is. Only while actions are on (``acting``): without the actions' key there's no
    undo, and turning it on by hand must be on offer (review)."""
    if acting and paused(db) and answer.get("suggestions"):
        answer = {
            **answer,
            "suggestions": [s for s in answer["suggestions"] if s["kind"] != "balancer-on"],
        }
    return answer


def history(db: Any, limit: int = 20) -> list[dict[str, Any]]:
    return [
        row(r)
        for r in db.execute(
            "SELECT * FROM exp_cephcare_actions ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    ]


async def run(
    *, db: Any, audit: Any, act: Ceph, read: Ceph, fresh: Any, username: str, sid: str
) -> dict[str, Any]:
    """Run the suggestion ``sid`` from a fresh answer (``fresh()``), if all is calm."""
    last = last_change(db)
    if last is not None and 0 <= time.time() - last < COOL:
        raise Refused(
            f"the last change was {time.time() - last:.0f} s ago: give Ceph {COOL} s to show "
            "its effect, then look again"
        )
    answer = with_history(await fresh(), db)
    t = next((s for s in answer.get("suggestions", []) if s.get("id") == sid), None)
    if t is None:
        raise Refused("that suggestion isn't there any more: reload the page and look again")
    if not t.get("runnable") or t["kind"] not in suggest.RUNNABLE:
        raise Refused("that suggestion is one to do by hand")
    if t["kind"] == "move-pgs" and _d(answer.get("balancer")).get("active"):
        # it removes hand-made moves within a minute (lab): off first (review)
        raise Refused("the balancer is on: turn it off first (the suggestion above)")
    for line in [*t["commands"], *t["undo"]]:
        args_of(line)  # refuse before anything runs
    try:
        why = calm(answer, await read.run("pg", "stat"))
    except CephError as e:
        why = f"couldn't read the placement groups' states: {e}"
    if why:
        raise Refused(why)
    # the row first, then each line's result as it comes: whatever happens, what ran is
    # kept, with its undo, and audited (review)
    cur = db.execute(
        "INSERT INTO exp_cephcare_actions (at, username, kind, title, commands, undo, results,"
        " ok) VALUES (?,?,?,?,?,?,?,?)",
        (
            time.time(),
            username,
            t["kind"],
            t["title"],
            json.dumps(t["commands"]),
            json.dumps(t["undo"]),
            "[]",
            0,
        ),
    )
    n = cur.lastrowid
    progress: list[dict[str, Any]] = []
    ok = False
    try:
        ok = await _run_lines(act, t["commands"], progress)
    finally:
        db.execute(
            "UPDATE exp_cephcare_actions SET at = ?, results = ?, ok = ? WHERE id = ?",
            (time.time(), json.dumps(progress), int(ok), n),
        )
        audit(
            username,
            "cephcare.action",
            t["kind"],
            ok=ok,
            detail={"title": t["title"], "results": progress},
        )
    return row(db.execute("SELECT * FROM exp_cephcare_actions WHERE id = ?", (n,)).fetchone())


def _d(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


PAIRED = frozenset({"move-pgs"})  # each command has its own undo line, in the same place


async def undo(*, db: Any, audit: Any, act: Ceph, username: str, action_id: int) -> dict[str, Any]:
    """Run an action's undo: only the newest action not undone yet (an older one's undo
    would overwrite what came after it; review), and for moves only the lines whose move
    ran."""
    r = db.execute("SELECT * FROM exp_cephcare_actions WHERE id = ?", (action_id,)).fetchone()
    if r is None:
        raise Refused("no such action")
    if r["undone_at"] is not None:
        raise Refused("already undone")
    lines = json.loads(r["undo"])
    if not lines:
        raise Refused("this action has no undo")
    results = json.loads(r["results"])
    ran = [x for x in results if x.get("ok")]
    if not ran:
        raise Refused("nothing of it ran, so there's nothing to undo")
    for later in db.execute(
        "SELECT title, results FROM exp_cephcare_actions WHERE id > ? AND undone_at IS NULL "
        "ORDER BY id DESC",
        (action_id,),
    ).fetchall():
        if any(x.get("ok") for x in json.loads(later["results"])):
            raise Refused(f"undo the later action first: {later['title']}")
    if r["kind"] in PAIRED:  # results are in the commands' order: undo the ones that ran
        lines = [u for i, u in enumerate(lines) if i < len(results) and results[i].get("ok")]
    db.execute("UPDATE exp_cephcare_actions SET undo_at = ? WHERE id = ?", (time.time(), action_id))
    progress: list[dict[str, Any]] = []
    ok = False
    try:
        ok = await _run_lines(act, lines, progress)
    finally:
        db.execute(
            "UPDATE exp_cephcare_actions SET undone_at = ?, undone_by = ?, undo_results = ?, "
            "undo_at = ? WHERE id = ?",
            (
                time.time() if ok else None,
                username if ok else None,
                json.dumps(progress),
                time.time(),
                action_id,
            ),
        )
        audit(
            username,
            "cephcare.undo",
            r["kind"],
            ok=ok,
            detail={"title": r["title"], "results": progress},
        )
    return row(
        db.execute("SELECT * FROM exp_cephcare_actions WHERE id = ?", (action_id,)).fetchone()
    )
