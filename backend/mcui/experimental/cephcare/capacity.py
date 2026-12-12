"""Where Ceph's space goes and why one disk fills first (D110, C2).

From ``osd df tree``, ``df detail``, ``osd dump``, ``osd crush rule dump``, ``balancer
status``, ``osd pool autoscale-status``, the balancer's ``upmap_max_deviation`` and the
main pool's ``pg ls-by-pool``: every disk against its fair share, what can still be
written before the first warning, space a member can never use, what a failed disk would
do, and the balancer's view, each in plain words.

The model follows the pool holding most data: its rule gives the failure domain (the
bucket type copies are spread over: host, rack, osd…), the root and the device class it
takes disks from. When there are as many domains as copies (or shards), each domain holds
one of each: MicroCloud's usual three members and three copies. Estimates say so; Ceph's
own number for the space left (``max_avail``) is passed on as it is. Data of pools on
other rules is counted with the main pool's (labelled an estimate; MicroCloud's pools
share one rule)."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from mcui.experimental.cephcare.suggest import suggestions

OVER = 9.99  # "would be full many times over": no room at all
ERASURE = 3  # a pool's type in ``osd dump``: 1 replicated, 3 erasure coded


def _d(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _l(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _num(v: Any) -> float:
    """A number from ceph's JSON; anything else (a bool, a string, NaN, Infinity, an int
    too big for a float) is 0."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return 0.0
    try:
        f = float(v)
    except OverflowError:
        return 0.0
    return f if math.isfinite(f) else 0.0


def size(n: float) -> str:
    """Bytes as the page shows them (KiB, MiB, GiB…; one decimal under 100)."""
    units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
    v, i = abs(n), 0
    while v >= 1024 and i < len(units) - 1:
        v /= 1024
        i += 1
    digits = 0 if i == 0 or v >= 100 else 1
    return f"{'-' if n < 0 else ''}{v:.{digits}f} {units[i]}"


def pct(r: float) -> str:
    return f"{r * 100:.1f}%"


@dataclass
class Osd:
    id: int
    name: str
    host: str
    total: float
    used: float
    weight: float  # crush weight: its size, as Ceph counts it
    reweight: float
    up: bool
    pgs: int
    device_class: str
    above: dict[str, str] = field(default_factory=dict)  # bucket type -> name, up the tree
    fair: float = 0.0  # bytes it would hold with the data spread by size
    pool_pgs: int = 0  # PGs of the main pool on it
    fair_pgs: float = 0.0
    if_fails: float | None = None  # how full the fullest disk taking its data would be
    fails_to: str = ""

    @property
    def ratio(self) -> float:
        return self.used / self.total if self.total else 0.0

    @property
    def active(self) -> bool:  # up and in: holding data
        return self.up and self.reweight > 0


@dataclass
class Bucket:
    """A group of disks: a member (host), or whatever the rule spreads copies over."""

    name: str
    osds: list[Osd] = field(default_factory=list)

    @property
    def total(self) -> float:
        return sum(o.total for o in self.osds if o.active)

    @property
    def used(self) -> float:
        return sum(o.used for o in self.osds if o.active)

    @property
    def weight(self) -> float:
        return sum(o.weight for o in self.osds if o.active)


@dataclass
class Pool:
    id: int
    name: str
    size: int
    min_size: int
    rule: int
    pg_num: int
    app: str
    erasure: bool = False
    stored: float = 0.0
    used: float = 0.0
    max_avail: float = 0.0
    quota: float = 0.0
    autoscale: str = ""
    pg_ideal: int = 0
    would_adjust: bool = False
    raw_rate: float = 0.0  # bytes on the disks per byte stored (3 for 3 copies)
    pg_bytes: list[float] = field(default_factory=list)

    @property
    def rate(self) -> float:
        """Raw bytes per byte of data: Ceph's own figure, else what it uses now, else
        the copies (right for replicated pools only)."""
        if self.raw_rate > 0:
            return self.raw_rate
        if self.stored > 0 and self.used > 0:
            return self.used / self.stored
        return float(max(self.size, 1))


@dataclass
class Rule:
    domain: str = "host"  # the bucket type each copy lands in a different one of
    root: str = ""  # the tree it takes disks from; "" for any
    device_class: str = ""  # "" for any


def _rules(dump: Any) -> dict[int, Rule]:
    """Each rule's failure domain (its last choose step's type), and the root and class
    of its take step (``default~ssd``)."""
    out = {}
    for r in map(_d, _l(dump)):
        rule = Rule(domain="")
        for st in map(_d, _l(r.get("steps"))):
            op = str(st.get("op", ""))
            if op == "take":
                root, _, cls = str(st.get("item_name", "")).partition("~")
                rule.root, rule.device_class = root, cls
            elif op.startswith("choose"):
                rule.domain = str(st.get("type", ""))
        rule.domain = rule.domain or "osd"
        out[int(_num(r.get("rule_id")))] = rule
    return out


def _osds(tree: Any, dump: Any) -> tuple[list[Bucket], list[Osd]]:
    """Every disk, with the buckets above it, and the members (hosts) holding them."""
    nodes = [_d(n) for n in _l(_d(tree).get("nodes"))]
    by_id = {n.get("id"): n for n in nodes if isinstance(n.get("id"), int)}
    parent: dict[Any, Any] = {}
    for n in nodes:
        for c in _l(n.get("children")):
            parent.setdefault(c, n.get("id"))
    up = {int(_num(o.get("osd"))): bool(o.get("up")) for o in map(_d, _l(_d(dump).get("osds")))}
    osds: list[Osd] = []
    seen: set[int] = set()
    for n in nodes:
        if n.get("type") != "osd":
            continue
        oid = int(_num(n.get("id")))
        if oid in seen:  # listed twice (a custom map): count it once
            continue
        seen.add(oid)
        above: dict[str, str] = {}
        p, hops = parent.get(n.get("id")), 0
        while p is not None and p in by_id and hops < 32:
            b = by_id[p]
            above.setdefault(str(b.get("type", "")), str(b.get("name", "")))
            p, hops = parent.get(p), hops + 1
        osds.append(
            Osd(
                id=oid,
                name=str(n.get("name") or f"osd.{oid}"),
                host=above.get("host", ""),
                total=_num(_num(n.get("kb")) * 1024),
                used=_num(_num(n.get("kb_used")) * 1024),
                weight=_num(n.get("crush_weight")),
                reweight=_num(n.get("reweight")),
                up=up.get(oid, n.get("status") == "up"),
                pgs=int(_num(n.get("pgs"))),
                device_class=str(n.get("device_class") or ""),
                above=above,
            )
        )
    hosts: dict[str, Bucket] = {}
    for o in sorted(osds, key=lambda o: o.id):
        hosts.setdefault(o.host, Bucket(o.host)).osds.append(o)
    # members in the tree's order, disks outside any member last
    order = [str(n.get("name", "")) for n in nodes if n.get("type") == "host"]
    out = [hosts[h] for h in order if h in hosts] + ([hosts[""]] if "" in hosts else [])
    return out, osds


def _pools(dump: Any, df: Any, autoscale: Any, pgs: Any) -> list[Pool]:
    stats = {int(_num(p.get("id"))): _d(p.get("stats")) for p in map(_d, _l(_d(df).get("pools")))}
    auto = {int(_num(a.get("pool_id"))): a for a in map(_d, _l(autoscale))}
    out = []
    for p in map(_d, _l(_d(dump).get("pools"))):
        pid = int(_num(p.get("pool")))
        s, a = stats.get(pid, {}), auto.get(pid, {})
        out.append(
            Pool(
                id=pid,
                name=str(p.get("pool_name", "")),
                size=int(_num(p.get("size"))),
                min_size=int(_num(p.get("min_size"))),
                rule=int(_num(p.get("crush_rule"))),
                pg_num=int(_num(p.get("pg_num"))),
                app=",".join(sorted(_d(p.get("application_metadata")))),
                erasure=_num(p.get("type")) == ERASURE,
                stored=_num(s.get("stored")),
                used=_num(s.get("bytes_used")),
                max_avail=_num(s.get("max_avail")),
                quota=_num(s.get("quota_bytes")),
                autoscale=str(a.get("pg_autoscale_mode", "")),
                pg_ideal=int(_num(a.get("pg_num_ideal"))),
                would_adjust=bool(a.get("would_adjust")),
                raw_rate=_num(a.get("raw_used_rate")),
            )
        )
    by_id = {p.id: p for p in out}
    for pg in map(_d, _l(_d(pgs).get("pg_stats"))):
        pool = by_id.get(_pool_of(pg))
        if pool:
            pool.pg_bytes.append(_num(_d(pg.get("stat_sum")).get("num_bytes")))
    return out


def _pool_of(pg: dict[str, Any]) -> int:
    """The pool a PG belongs to (``1.2f`` is pool 1), or -1."""
    head = str(pg.get("pgid", "")).split(".")[0]
    return int(head) if head.isascii() and head.isdigit() and len(head) < 10 else -1


def _pool_pgs_per_osd(pgs: Any, pool: int) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for pg in map(_d, _l(_d(pgs).get("pg_stats"))):
        if _pool_of(pg) == pool:
            for o in _l(pg.get("acting")):
                if isinstance(o, int) and not isinstance(o, bool) and o >= 0:
                    out[o] += 1
    return out


def main_pool(df: Any) -> str:
    """The pool holding most data, from ``df detail``: whose PGs to list."""
    pools = [_d(p) for p in _l(_d(df).get("pools"))]
    best = max(pools, key=lambda p: _num(_d(p.get("stats")).get("stored")), default=None)
    return str(best.get("name", "")) if best else ""


def _finding(level: str, kind: str, title: str, text: str, **more: Any) -> dict[str, Any]:
    return {"level": level, "kind": kind, "title": title, "text": text, **more}


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def capacity(
    tree: Any,
    df: Any,
    dump: Any,
    rules: Any,
    balancer: Any,
    autoscale: Any,
    deviation: Any,
    pgs: Any,
) -> dict[str, Any]:
    """Ceph's answers, explained: see the module's docstring."""
    d = _d(dump)
    near = _num(d.get("nearfull_ratio")) or 0.85
    backfill = _num(d.get("backfillfull_ratio")) or 0.90
    full = _num(d.get("full_ratio")) or 0.95
    hosts, osds = _osds(tree, dump)
    active = [o for o in osds if o.active]
    pools = _pools(dump, df, autoscale, pgs)
    stats = _d(_d(df).get("stats"))
    total = _num(stats.get("total_bytes")) or sum(o.total for o in active)
    used = _num(stats.get("total_used_raw_bytes")) or sum(o.used for o in active)
    main = max(pools, key=lambda p: p.stored, default=None)
    findings: list[dict[str, Any]] = []

    # how the main pool lays out its data: over which disks, in which domains
    rule = _rules(rules).get(main.rule, Rule()) if main else Rule()
    domain = rule.domain
    copies = main.size if main else 0
    word, one = ("shards", "shard") if main and main.erasure else ("copies", "copy")
    place = "member" if domain == "host" else domain
    eligible = [
        o
        for o in active
        if (not rule.root or rule.root in o.above.values())
        and (not rule.device_class or o.device_class == rule.device_class)
    ] or active  # a tree that doesn't say: every disk
    groups: dict[str, Bucket] = {}
    for o in eligible:
        key = o.name if domain == "osd" else o.above.get(domain, "")
        if key:
            groups.setdefault(key, Bucket(key)).osds.append(o)
    buckets = [b for b in groups.values() if b.total > 0]
    n = len(buckets)
    one_each = bool(main) and n > 0 and n == copies
    used_e = sum(o.used for o in eligible)
    in_bucket = {o.id: b for b in buckets for o in b.osds}

    # each disk's fair share by size: within its domain when each holds one of everything
    for o in active:
        o.fair = o.used  # disks the main pool doesn't use: no claim either way
    for o in eligible:
        b = in_bucket.get(o.id)
        if one_each and b and domain != "osd":
            o.fair = b.used * o.weight / b.weight if b.weight else 0.0
        elif not one_each:
            w = sum(x.weight for x in eligible)
            o.fair = used_e * o.weight / w if w else 0.0
    if main:
        per_osd = _pool_pgs_per_osd(pgs, main.id)
        w_all = sum(x.weight for x in eligible)
        for o in osds:
            o.pool_pgs = per_osd.get(o.id, 0)
        for o in eligible:
            b = in_bucket.get(o.id)
            if one_each and b:
                o.fair_pgs = main.pg_num * o.weight / b.weight if b.weight else 0.0
            elif not one_each:
                o.fair_pgs = main.pg_num * copies * o.weight / w_all if w_all else 0.0

    # the fullest disk, and how much more data reaches the first warning
    fullest = max(active, key=lambda o: o.ratio, default=None)
    headroom: dict[str, Any] = {"to_nearfull": 0.0, "first": "", "to_full": 0.0, "pool": ""}
    if main:
        headroom.update(to_full=main.max_avail, pool=main.name)
    if main and eligible and used_e > 0 and all(o.ratio < near for o in eligible):
        best, first = math.inf, None
        for o in eligible:
            share = o.used / used_e
            if share > 0 and (raw := (near * o.total - o.used) / share) < best:
                best, first = raw, o
        if first:
            headroom.update(to_nearfull=best / main.rate, first=first.name)
    if fullest:
        r = fullest.ratio
        where = f"{fullest.name} on {fullest.host}" if fullest.host else fullest.name
        # ok well under nearfull, info within 5 points of it, warning from nearfull, critical
        # from backfillfull: early enough to act before full, where writes to its pools stop
        # (owner, 2026-12-08). At the ratio counts (Ceph's own check is strictly above):
        # erring early.
        if r >= full:
            level, said = (
                "critical",
                f"at or past the full ratio ({pct(full)}): writes to the pools on it are "
                "stopped. Free space now: delete snapshots, backups, unused volumes or images "
                "(see the Health section's card for the last resort)",
            )
        elif r >= backfill:
            level, said = (
                "critical",
                f"at or past backfillfull ({pct(backfill)}): Ceph no longer copies data onto it, "
                "and "
                f"at the full ratio ({pct(full)}) writes to the pools on it stop. Free space or "
                "add a disk now",
            )
        elif r >= near:
            level, said = "warning", f"at or past nearfull ({pct(near)})"
        elif r >= near - 0.05:
            level, said = "info", f"close to nearfull ({pct(near)})"
        else:
            level, said = "ok", f"well under nearfull ({pct(near)})"
        more = ""
        if main and headroom["first"]:
            more = (
                f" About {size(headroom['to_nearfull'])} more data in {main.name} takes "
                f"{headroom['first']} to nearfull, the first warning (an estimate: new data "
                f"spread the way the current data is). Ceph's own figure for what fits before "
                f"the first disk is full is {size(main.max_avail)}; don't plan on all of it."
            )
        others = [o.name for o in active if o is not fullest and o.ratio >= backfill]
        if others:
            more += f" Also at or past backfillfull: {', '.join(others)}."
        lo = min(active, key=lambda o: o.ratio)
        spread = (
            f"The disks range from {pct(lo.ratio)} ({lo.name}) to {pct(r)}"
            if round(lo.ratio, 3) != round(r, 3)
            else "Every disk is as full"
        )
        findings.append(
            _finding(
                level,
                "fullest",
                f"The fullest disk is {where}, at {pct(r)}",
                f"That's {said}. {spread}; all together they're "
                f"{pct(used / total if total else 0)} used, counting every copy." + more,
                osd=fullest.name,
            )
        )

    # one copy (or shard) per domain: the smallest one sets what's usable
    unusable: list[dict[str, Any]] = []
    if one_each and main and domain != "osd":
        smallest = min(b.total for b in buckets)
        for b in buckets:
            extra = b.total - smallest
            if extra > 0.05 * b.total:
                unusable.append({"host": b.name, "bytes": extra})
        if main.erasure:
            text = (
                f"{main.name} is erasure coded: it keeps its data as {copies} shards, one on "
                f"each of the {n} {place}s, so every {place} holds the same amount, whatever "
                "the size of its disks."
            )
        else:
            text = (
                f"{main.name} keeps {copies} copies, one on each of the {n} {place}s, so every "
                f"{place} holds the same data, whatever the size of its disks."
            )
        if unusable:
            names = ", ".join(f"{u['host']} ({size(u['bytes'])})" for u in unusable)
            findings.append(
                _finding(
                    "info",
                    "one-copy-each",
                    f"Bigger {place}s can't use all their space",
                    text + f" The smallest {place} sets the limit: the extra on {names} can't be "
                    f"filled by this pool, so those {place}s' disks look emptier than the "
                    "others. That's expected, not a fault. Adding a disk to a smaller "
                    f"{place}, or adding a {place}, lets this pool use more of it.",
                )
            )
        else:
            findings.append(_finding("ok", "one-copy-each", f"Every {place} holds one {one}", text))
    elif main and n < copies:
        findings.append(
            _finding(
                "warning",
                "too-few",
                f"Fewer {place}s than {word}",
                f"{main.name} wants {copies} {word} on different {place}s but there "
                f"{_plural(n, 'is', 'are')} only {n}: all of its data stays short of them.",
            )
        )

    # disks near the first warning holding more than their share
    for o in sorted(eligible, key=lambda o: o.used - o.fair, reverse=True):
        if o.total <= 0 or (o.used - o.fair) / o.total < 0.02 or o.ratio < near - 0.10:
            continue
        b = in_bucket.get(o.id)
        whose = (
            f"its share of {b.name}'s data" if one_each and b and domain != "osd" else "its share"
        )
        text = (
            f"{o.name} holds {size(o.used - o.fair)} more than {whose} (shared out by disk "
            f"size): {pct(o.ratio)} full, where an even spread would make it "
            f"{pct(o.fair / o.total)}."
        )
        if main and main.pg_bytes and o.fair_pgs:
            avg = sum(main.pg_bytes) / len(main.pg_bytes)
            text += (
                f" It carries {o.pool_pgs} of {main.name}'s placement groups (PGs) where its "
                f"size calls for about {o.fair_pgs:.0f}; each is about {size(avg)}, so a few "
                "extra make a big difference."
            )
        if 0 < o.reweight < 1:
            text += (
                f" Its reweight is {o.reweight:.2f}: someone told Ceph to put "
                f"{pct(1 - o.reweight)} less on it than its size suggests."
            )
        findings.append(
            _finding(
                "critical" if o.ratio >= backfill else "warning" if o.ratio >= near else "info",
                "uneven",
                f"{o.name} holds more than its share",
                text,
                osd=o.name,
            )
        )

    # reweights elsewhere
    for o in active:
        if 0 < o.reweight < 1 and not any(
            f.get("osd") == o.name and f["kind"] == "uneven" for f in findings
        ):
            findings.append(
                _finding(
                    "info",
                    "reweight",
                    f"{o.name} is reweighted to {o.reweight:.2f}",
                    f"Someone told Ceph to put {pct(1 - o.reweight)} less on it than its size "
                    "suggests (a quick way to ease a full disk).",
                    osd=o.name,
                )
            )

    # PGs big next to small disks: data moves a PG at a time
    if main and main.pg_bytes and eligible:
        avg = sum(main.pg_bytes) / len(main.pg_bytes)
        small = min((o for o in eligible if o.total), key=lambda o: o.total, default=None)
        if small and avg / small.total >= 0.01:
            lo_pg, hi_pg = size(min(main.pg_bytes)), size(max(main.pg_bytes))
            findings.append(
                _finding(
                    "info",
                    "pg-size",
                    f"{main.name}'s placement groups are big for the smallest disk",
                    f"Each of its {main.pg_num} PGs holds about {size(avg)}"
                    + (f" (from {lo_pg} to {hi_pg})" if lo_pg != hi_pg else "")
                    + f", {pct(avg / small.total)} of {small.name}. Ceph places and moves data "
                    "a whole PG at a time, so each disk's fill moves in steps about that big. "
                    "More PGs make each one smaller"
                    + (
                        f": Ceph's autoscaler would pick {main.pg_ideal}, but only changes a "
                        "pool's PG count by itself when it's off by a factor of three (by "
                        "default)"
                        if main.pg_ideal and main.pg_ideal != main.pg_num
                        else ""
                    )
                    + ". Changing it by hand moves a lot of data.",
                )
            )

    # a failed disk: where its data would go, and how full the fullest taker would be
    for o in eligible:
        b = in_bucket.get(o.id)
        if one_each:
            takers = [x for x in (b.osds if b and domain != "osd" else []) if x is not o]
        else:
            takers = [x for x in eligible if x is not o]
        w = sum(x.weight for x in takers)
        if not takers or w <= 0:
            continue  # nowhere to go: it stays a copy short; nothing fills
        worst, after = None, -1.0
        for x in takers:
            a = (x.used + o.used * x.weight / w) / x.total if x.total else OVER
            if a > after:
                worst, after = x, a
        o.if_fails, o.fails_to = min(after, OVER), worst.name if worst else ""
    counted = [o for o in eligible if o.if_fails is not None]
    bad = [o for o in counted if o.if_fails is not None and o.if_fails >= backfill]
    where = f"the other disks on its {place}" if one_each else "the other disks"
    if bad:
        worst_o = max(bad, key=lambda o: o.if_fails or 0.0)
        a = worst_o.if_fails or 0.0
        how = (
            f"{worst_o.fails_to} would need more than it can hold"
            if a >= 1
            else f"{worst_o.fails_to} would end up about {pct(a)} full, past backfillfull"
        )
        rest = [o.name for o in bad if o is not worst_o]
        also = (
            " The same is true of every disk."
            if len(bad) == len(eligible) and len(bad) > 1
            else (f" The same goes for {', '.join(rest)}." if rest else "")
        )
        findings.append(
            _finding(
                "warning",
                "failure",
                "A failed disk's data wouldn't fit",
                f"If {worst_o.name} failed, Ceph would copy its data to {where} once it marks "
                f"the disk out (normally after 10 minutes): {how}. Ceph stops copying onto a "
                f"disk at backfillfull ({pct(backfill)}), so the data would stay a copy short "
                "until the disk is replaced or space is freed, and the disks taking it would "
                f"be left at about backfillfull, with little room before the full ratio "
                f"({pct(full)}), where Ceph stops writes.{also} Nothing is lost while every "
                "disk works; if one fails, replace it promptly. To be ready for a failure, "
                f"add a disk to that {place} or free space. (An estimate.)",
            )
        )
    elif eligible and not counted:
        findings.append(
            _finding(
                "info",
                "failure",
                "A failed disk's data has nowhere else to go",
                (
                    "Each disk holds one copy"
                    if domain == "osd"
                    else f"Each {place} holds one copy on a single disk"
                )
                + ", so a failed disk's data has nowhere else to go: it stays a copy short "
                "until the disk is back or replaced, and nothing else fills up. That's safe "
                "while the other copies are fine.",
            )
        )
    elif counted:
        worst_o = max(counted, key=lambda o: o.if_fails or 0.0)
        findings.append(
            _finding(
                "ok",
                "failure",
                "A failed disk's data would fit",
                f"If {worst_o.name} failed (the worst case), {worst_o.fails_to} would end up "
                f"about {pct(worst_o.if_fails or 0.0)} full once Ceph copied its data back: "
                f"under backfillfull ({pct(backfill)}). An estimate.",
            )
        )

    # the balancer
    b_ = _d(balancer)
    dev = int(_num(deviation))
    if b_:
        if not b_.get("active"):
            findings.append(
                _finding(
                    "warning",
                    "balancer",
                    "The balancer is off",
                    "Ceph's balancer evens out the data between disks by moving placement "
                    "groups. It's off, so nothing evens it out.",
                )
            )
        else:
            stuck = [
                o
                for o in eligible
                if o.fair_pgs
                and o.pool_pgs - o.fair_pgs > max(dev, 1) + 0.5
                and o.ratio >= near - 0.10
            ]
            text = (
                "It's on"
                + (
                    f", and stops once each disk is within {dev} "
                    f"{_plural(dev, 'PG', 'PGs')} of its target"
                    if dev
                    else ""
                )
                + f'. Ceph\'s own words: "{b_.get("optimize_result") or "nothing"}".'
            )
            if stuck and one_each and unusable:
                text += (
                    " Yet "
                    + ", ".join(o.name for o in stuck)
                    + _plural(len(stuck), " carries", " carry")
                    + f" more PGs than {_plural(len(stuck), 'its', 'their')} share on "
                    f"{_plural(len(stuck), 'its', 'their')} {place}. The balancer works out each "
                    "disk's target from the sizes of all the disks (times any reweight), but "
                    f"with one copy per {place}, {place}s of different sizes can't all meet "
                    "those targets, which can leave it with nothing it can do. Turning it off "
                    "and on won't change that."
                )
            findings.append(_finding("info" if stuck else "ok", "balancer", "The balancer", text))

    # the autoscaler
    for p in pools:
        if p.would_adjust:
            findings.append(
                _finding(
                    "info",
                    "autoscale",
                    f"The autoscaler wants to change {p.name}'s PGs",
                    f"From {p.pg_num} towards {p.pg_ideal}: it will move data while it does.",
                    pool=p.name,
                )
            )

    tips = suggestions(
        main=main,
        domain=domain,
        one_each=one_each,
        buckets=buckets,
        eligible=eligible,
        down=any(o.weight > 0 and not o.active for o in osds),
        pgs=pgs,
        dump=dump,
        autoscale_busy=bool(main and main.would_adjust),
        balancer=b_,
        deviation=dev,
        near=near,
        backfill=backfill,
    )
    order = {"critical": 0, "warning": 1, "info": 2, "ok": 3}
    findings.sort(key=lambda f: order.get(f["level"], 9))
    return {
        "ratios": {"nearfull": near, "backfillfull": backfill, "full": full},
        "raw": {"total": total, "used": used},
        "layout": {
            "pool": main.name if main else "",
            "copies": copies,
            "erasure": bool(main and main.erasure),
            "domain": domain,
            "buckets": n,
            "one_each": one_each,
        },
        "headroom": headroom,
        "unusable": unusable,
        "findings": findings,
        "hosts": [
            {"name": h.name, "total": h.total, "used": h.used, "osds": [_osd(o) for o in h.osds]}
            for h in hosts
        ],
        "pools": [
            {
                "name": p.name,
                "app": p.app,
                "copies": p.size,
                "min_copies": p.min_size,
                "erasure": p.erasure,
                "stored": p.stored,
                "used": p.used,
                "max_avail": p.max_avail,
                "quota": p.quota,
                "pgs": p.pg_num,
                "pg_ideal": p.pg_ideal,
                "autoscale": p.autoscale,
                "pg_bytes": sum(p.pg_bytes) / len(p.pg_bytes) if p.pg_bytes else 0.0,
            }
            for p in sorted(pools, key=lambda p: -p.stored)
        ],
        "suggestions": tips,
        "balancer": {
            "known": bool(b_),  # its status read this time (an optional command)
            "active": bool(b_.get("active")),
            "mode": str(b_.get("mode") or ""),
            "deviation": dev,
            "result": str(b_.get("optimize_result") or ""),
        },
    }


def _osd(o: Osd) -> dict[str, Any]:
    return {
        "id": o.id,
        "name": o.name,
        "total": o.total,
        "used": o.used,
        "ratio": o.ratio,
        "fair_ratio": o.fair / o.total if o.total else 0.0,
        "up": o.up,
        "in": o.reweight > 0,
        "reweight": o.reweight,
        "weight": o.weight,
        "pgs": o.pgs,
        "pool_pgs": o.pool_pgs,
        "fair_pgs": o.fair_pgs,
        "device_class": o.device_class,
        "if_fails": o.if_fails,
        "fails_to": o.fails_to,
    }
