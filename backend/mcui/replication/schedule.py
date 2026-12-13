"""How often a replicator's schedule runs (D114), to judge how old its last good copy may
be. LXD takes a cron line (five fields) or an alias such as ``@hourly``; several, comma
separated, as for snapshots. The interval is the longest gap between runs over five
weeks from a fixed start (not judged for rarer ones), or None for a schedule that can't be
read (no age alerts then)."""

from __future__ import annotations

import functools
from datetime import UTC, datetime, timedelta

ALIASES = {
    "@hourly": 3600,
    "@daily": 86400,
    "@midnight": 86400,
    "@weekly": 7 * 86400,
    "@monthly": 31 * 86400,
    "@annually": 366 * 86400,
    "@yearly": 366 * 86400,
}
RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))  # minute hour day month weekday (7: Sunday)
SPAN = 35 * 24 * 60  # five weeks of minutes: weekly and twice-monthly lines show their gaps
START = datetime(2026, 1, 5, tzinfo=UTC)  # a Monday


def _field(text: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in text.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
            if step < 1:
                raise ValueError(text)
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            x, y = part.split("-", 1)
            a, b = int(x), int(y)
        else:
            a = int(part)
            b = hi if step > 1 else a
        if a < lo or b > hi or a > b:
            raise ValueError(text)
        out.update(range(a, b + 1, step))
    return out


def _cron(line: str) -> tuple[tuple[set[int], ...], bool]:
    """The five fields' values, and whether the day and weekday are both restricted: as
    LXD's cron reader (robfig/cron), a field is unrestricted only when written ``*`` or
    ``?`` (so ``1-31`` with a weekday means either, review)."""
    parts = [("*" if p == "?" else p) for p in line.split()]
    if len(parts) != 5:
        raise ValueError(line)
    fields = [_field(p, lo, hi) for p, (lo, hi) in zip(parts, RANGES, strict=True)]
    fields[4] = {d % 7 for d in fields[4]}
    return tuple(fields), parts[2] != "*" and parts[4] != "*"


def _runs(fields: tuple[set[int], ...], either: bool) -> list[int]:
    """Minutes from START at which the line runs, over SPAN. As cron: when both the day
    of the month and the weekday are given, either matches."""
    minute, hour, day, month, weekday = fields
    out = []
    for m in range(SPAN):
        t = START + timedelta(minutes=m)
        if t.minute not in minute or t.hour not in hour or t.month not in month:
            continue
        on_day, on_weekday = t.day in day, (t.isoweekday() % 7) in weekday
        if (on_day or on_weekday) if either else (on_day and on_weekday):
            out.append(m)
    return out


def _one(line: str) -> int | None:
    if line.startswith("@"):
        if line not in ALIASES:
            raise ValueError(line)
        return ALIASES[line]
    runs = _runs(*_cron(line))
    if len(runs) < 2:  # monthly or rarer: not judged, rather than judged wrong (review)
        return None
    return max((b - a) * 60 for a, b in zip(runs, runs[1:], strict=False))


@functools.lru_cache(maxsize=64)
def interval(schedule: str) -> int | None:
    """Seconds between runs at most, or None: no schedule, or one that can't be read.
    Several schedules run as often as the most frequent of them, at least."""
    text = schedule.strip()
    if not text:
        return None
    # a cron line has commas of its own ("0,30 * * * *"): only aliases are split on them
    parts = [s.strip() for s in text.split(",") if s.strip()] if "@" in text else [text]
    try:
        known = [i for i in (_one(p) for p in parts) if i is not None]
    except ValueError:
        return None
    return min(known) if known else None
