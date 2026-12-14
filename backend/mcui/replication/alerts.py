"""The alert rule ``replication`` (D114): a protected project's copies failing, its last
good copy older than its schedule allows (the thresholds are multiples of the schedule's
interval: 2 and 4 by default), a project that couldn't take over or fail back as it is,
and a project live here with nothing copying it out (after a failover)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcui.alerts.store import Alert, Severity
from mcui.config import DEFAULT_THRESHOLDS

if TYPE_CHECKING:
    from mcui.alerts.rules import Context

RULE = "replication"
MARGIN = 0.25  # of the schedule's interval, before an open alert clears or steps down


def span(seconds: float) -> str:
    """'45 minutes', '3 hours', '2 days'."""
    s = int(seconds)
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if s >= size:
            n = s // size
            return f"{n} {word}{'' if n == 1 else 's'}"
    return f"{s} seconds"


def lateness(p: dict[str, Any], thresholds: dict[str, tuple[float, float]]) -> Severity | None:
    """How late a project's copies are against the thresholds (for the page's badge)."""
    if p.get("age") is None or not p.get("interval"):
        return None
    warn, crit = thresholds.get(RULE, DEFAULT_THRESHOLDS[RULE])
    ratio = p["age"] / p["interval"]
    return "critical" if ratio >= crit else "warning" if ratio >= warn else None


def _level(ctx: Context, key: str, ratio: float) -> Severity | None:
    warn, crit = ctx.thresholds.get(RULE, DEFAULT_THRESHOLDS[RULE])
    now = ctx.open.get(key)
    if ratio >= crit - (MARGIN if now == "critical" else 0.0):
        return "critical"
    return "warning" if ratio >= warn - (MARGIN if now else 0.0) else None


def project_alerts(ctx: Context, p: dict[str, Any]) -> list[Alert]:
    name = p["project"]
    # the project's own page: every role that gets the alert can open it (review)
    link = f"/projects/{name}#disaster-recovery"
    out: list[Alert] = []

    def alert(what: str, severity: Severity, title: str, detail: str) -> None:
        out.append(
            Alert(
                rule=RULE,
                subject=f"{name}:{what}",
                severity=severity,
                title=title,
                detail=detail,
                link=link,
                project=name,
                data={"state": p["state"]},
            )
        )

    reps = p["replicators"]
    if p["state"] == "failing":
        bad = [r for r in reps if r["failed"]]
        alert(
            "copies",
            "warning",
            f"Copies of project {name} are failing",
            "; ".join(
                f"{r['name']} to {r['link']}: {r['warning'] or r['last_run_status']}" for r in bad
            )
            + ". Data written since the last good copy would be lost in a failover.",
        )
    if p["age"] is not None and p["interval"]:
        key = f"{RULE}:{name}:age"
        sev = _level(ctx, key, p["age"] / p["interval"])
        if sev:
            alert(
                "age",
                sev,
                f"Project {name}'s last good copy is {span(p['age'])} old",
                f"Its copies are due every {span(p['interval'])}. A failover now would "
                f"lose what was written in the last {span(p['age'])}.",
            )
    if any(c["kind"] == "unread" for c in p["checks"]) or p["state"] == "unread":
        # not read this round: its open alerts stay as they are (review)
        ctx.unknown.add(f"{RULE}:{name}:")
    if any(c["kind"] == "snapshots" for c in p["checks"]):
        alert(
            "snapshots",
            "warning",
            f"Project {name} can't be copied: its snapshots are blocked",
            "It's restricted with restricted.snapshots blocked, and every copy snapshots each "
            "instance first, so copies fail (and failing back would too). Allow its snapshots "
            "under Restrictions, on both sides.",
        )
    blocking = [c for c in p["checks"] if c.get("blocking") and c["kind"] != "snapshots"]
    if blocking:
        where = "take over here" if p["role"] == "standby" else "come back here after a failover"
        alert(
            "ready",
            "warning",
            f"Project {name} couldn't {where} as it is",
            "; ".join(c["text"] for c in blocking),
        )
    peer = p.get("peer") or {}
    if peer.get("unreachable"):
        # not known while the other side doesn't answer: an open "live on both" stays (review)
        ctx.unknown.add(f"{RULE}:{name}:both-live")
    if p["role"] == "leader" and peer.get("role") == "leader":
        alert(
            "both-live",
            "critical",
            f"Project {name} is live on both MicroClouds",
            f"{peer.get('link') or 'The other side'} says it's live there too (split brain): "
            "each changes apart, and one side's changes will be lost. Stand down the one "
            "that shouldn't be live, after saving anything only it has.",
        )
    if p["state"] == "unprotected" and p["role"] == "leader":
        alert(
            "unprotected",
            "info",
            f"Project {name} is live here with nothing copying it",
            f"It's the leader for {p['link'] or 'its link'} but has no replicator here "
            "(as after a failover): until copies go the other way, it isn't protected.",
        )
    return out


async def alerts(ctx: Context, view: dict[str, Any]) -> list[Alert]:
    out: list[Alert] = []
    for p in view["projects"]:
        out += project_alerts(ctx, p)
    return out
