"""Ceph's health checks explained (D110, C1): what each warning means, why it matters and
what to do, from ``ceph health detail`` and ``ceph status``.

The words are ours; the codes, messages and details are Ceph's. A check we don't know is
shown with Ceph's own words and a link to Ceph's page for it."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

CEPH = "sudo microceph.ceph"
DOCS = "https://docs.ceph.com/en/latest/rados/operations/health-checks/"
CEPHFS_DOCS = "https://docs.ceph.com/en/latest/cephfs/health-messages/"
# where Ceph's page names a check differently (checked against docs.ceph.com, 2026-12-08);
# "" for checks it has no section for: the link goes to the top of the page
ANCHORS = {
    "OSD_HOST_DOWN": "osd-crush-type-down",
    "OSD_SLOW_PING_TIME_BACK": "",
    "OSD_SLOW_PING_TIME_FRONT": "",
    "BLUESTORE_SPILLOVER": "bluefs-spillover",
    "POOL_NEARFULL": "pool-near-full",
    "POOL_NO_REDUNDANCY": "",
    "POOL_TARGET_SIZE_RATIO_OVERCOMMITTED": "",
}
MAX_DETAIL = 50  # lines of Ceph's detail kept per check; the rest are counted


@dataclass(frozen=True)
class Explain:
    title: str
    meaning: str
    matters: str
    todo: str


_FULL_TODO = (
    "Free space (delete old snapshots, backups or unused volumes and images), or add a "
    "disk. If one disk is much fuller than the others, the data isn't spread evenly: the "
    f"balancer can even it out (check it's on: `{CEPH} balancer status`). Don't raise the "
    "ratios to make the warning go away (the one exception: briefly, to delete data when a "
    "disk is already full)."
)

CHECKS: dict[str, Explain] = {
    # disks (OSDs) and members
    "OSD_DOWN": Explain(
        "A disk (OSD) is down",
        "One or more of Ceph's disks stopped answering: the disk failed, its service "
        "stopped, or its member is down or cut off.",
        "Its data is still there in the other copies, but with one copy fewer. After "
        "10 minutes down Ceph marks it out and starts copying its data elsewhere, which "
        "fills the other disks.",
        f"Find its member with `{CEPH} osd tree down`, then check the member is up and the "
        "disk is there. On that member: `sudo snap services microceph` and `sudo snap logs "
        f"microceph.osd -n 100`. For planned maintenance, `{CEPH} osd set noout` run first "
        f"stops Ceph moving data while you work; `{CEPH} osd unset noout` afterwards, or a "
        "disk that really dies is never replaced by copies elsewhere.",
    ),
    "OSD_HOST_DOWN": Explain(
        "A member's disks are all down",
        "Every OSD on one machine stopped answering: usually the member itself is down, "
        "rebooting or cut off from the others.",
        "One copy of everything that member held is missing until it's back.",
        "Bring the member back, or check its network. The member's own page shows whether "
        "LXD still sees it.",
    ),
    "OSD_ORPHAN": Explain(
        "A disk is listed but belongs to no machine",
        "Ceph's map has an OSD that isn't placed under any host.",
        "Ceph won't put data on it.",
        "Usually left over from removing a disk by hand: remove it properly, or ask on "
        "MicroCeph's forum if unsure.",
    ),
    "OSD_NEARFULL": Explain(
        "A disk (OSD) is nearly full",
        "At least one disk has passed Ceph's nearfull ratio (85% unless changed).",
        "At the backfillfull ratio (90%) Ceph stops moving data onto it, and at the full "
        "ratio (95%) Ceph stops all writes to the pools that use it: instances on Ceph "
        "freeze.",
        _FULL_TODO,
    ),
    "OSD_BACKFILLFULL": Explain(
        "A disk is too full to take more data",
        "At least one disk has passed the backfillfull ratio (90% unless changed).",
        "Ceph won't move data onto it to recover or rebalance, so a failure elsewhere "
        "can't be fully repaired. Writes still work, but full (95%) is close.",
        _FULL_TODO,
    ),
    "OSD_FULL": Explain(
        "A disk is full: writes are stopped",
        "At least one disk has passed the full ratio (95% unless changed).",
        "Ceph has stopped writes to the pools on it, to protect the data. Instances on "
        "Ceph hang on writes until there's room.",
        "Free space now: delete snapshots, backups, unused volumes or images. As a last "
        f"resort, raise the ratio a little for long enough to delete (`{CEPH} osd "
        "set-full-ratio 0.96`), then set it back as soon as there's room: "
        f"`{CEPH} osd set-full-ratio 0.95`.",
    ),
    "OSD_OUT_OF_ORDER_FULL": Explain(
        "The full ratios are in the wrong order",
        "Ceph's nearfull, backfillfull and full ratios must rise in that order.",
        "Ceph's protections against filling up don't work as they should.",
        f"Check them with `{CEPH} osd dump | grep ratio` and set them back to the defaults: "
        f"`{CEPH} osd set-nearfull-ratio 0.85`, `{CEPH} osd set-backfillfull-ratio 0.90` "
        f"and `{CEPH} osd set-full-ratio 0.95`.",
    ),
    "OSDMAP_FLAGS": Explain(
        "A cluster flag is set",
        "Someone (or a tool) set a flag such as noout, norebalance or pause on the whole "
        "cluster, usually for maintenance.",
        "Flags change how Ceph heals: with noout a dead disk is never replaced by copies "
        "elsewhere; with pause nothing can read or write.",
        "If the maintenance is over, unset it, e.g. "
        f"`{CEPH} osd unset noout`. The flags set are in Ceph's message.",
    ),
    "OSD_FLAGS": Explain(
        "A flag is set on some disks",
        "Some OSDs, hosts or classes have their own flag (noout, noin, noup or nodown).",
        "Those disks won't be handled normally when they fail or come back.",
        "If they were for maintenance that's over, clear them with "
        f"`{CEPH} osd unset-group <flag> <osd or host>`.",
    ),
    "OSD_NO_DOWN_OUT_INTERVAL": Explain(
        "Dead disks are never marked out",
        "Ceph is set (`mon_osd_down_out_interval` = 0) never to copy a dead disk's data "
        "elsewhere by itself.",
        "Data stays with one copy fewer until someone acts.",
        f"Unless that's on purpose: `{CEPH} config rm mon mon_osd_down_out_interval`.",
    ),
    "OSD_SLOW_PING_TIME_BACK": Explain(
        "Slow network between disks",
        "OSDs are seeing slow heartbeats to each other (1 second or more).",
        "Replication slows everything down, and Ceph may think healthy disks are dead.",
        "Look at the network between the members named: a bad cable, a busy link or a wrong MTU.",
    ),
    "OSD_SLOW_PING_TIME_FRONT": Explain(
        "Slow network between disks",
        "OSDs are seeing slow heartbeats on the public network (1 second or more).",
        "Clients and replication slow down, and Ceph may think healthy disks are dead.",
        "Look at the network between the members named: a bad cable, a busy link or a wrong MTU.",
    ),
    "OSD_TOO_MANY_REPAIRS": Explain(
        "A disk needed many repairs",
        "Ceph has had to fix bad reads on an OSD more often than it should.",
        "The disk may be failing.",
        "Check the disk's health on its member (`sudo apt install smartmontools` if needed, "
        "then `sudo smartctl -a /dev/<disk>`) and plan to replace it.",
    ),
    "DEVICE_HEALTH": Explain(
        "A disk is expected to fail",
        "Ceph's device monitoring predicts a disk will fail soon.",
        "When it does, its data has one copy fewer until Ceph recovers.",
        "Plan to replace the disk. Ceph's message names it.",
    ),
    "DEVICE_HEALTH_IN_USE": Explain(
        "A disk expected to fail is still in use",
        "Ceph wanted to move data off a failing disk but couldn't yet.",
        "The data on it may be at risk when it fails.",
        "Wait for Ceph to move the data, or replace the disk when it has.",
    ),
    "DEVICE_HEALTH_TOOMANY": Explain(
        "Too many disks are expected to fail",
        "So many disks are predicted to fail that Ceph won't move data off all of them.",
        "Several failures close together can lose data.",
        "Replace the failing disks one at a time, letting Ceph recover between them.",
    ),
    "BLUESTORE_SPILLOVER": Explain(
        "A disk's metadata spilled onto the slow device",
        "An OSD with a separate fast device for its database ran out of room there.",
        "That OSD is slower.",
        "Usually harmless on MicroCloud's single-disk OSDs; otherwise a bigger DB device helps.",
    ),
    "BLUEFS_SPILLOVER": Explain(
        "A disk's metadata spilled onto the slow device",
        "An OSD with a separate fast device for its database ran out of room there.",
        "That OSD is slower.",
        "Usually harmless on MicroCloud's single-disk OSDs; otherwise a bigger DB device helps.",
    ),
    "BLUESTORE_SLOW_OP_ALERT": Explain(
        "A disk was slow",
        "An OSD had an operation that took too long inside its storage. By default one is "
        "enough (bluestore_slow_ops_warn_threshold 1), and the warning stays for a day "
        "after it (bluestore_slow_ops_warn_lifetime 86400 s).",
        "Once, after a burst of writes (new VMs, large images, a backup), it's usually "
        "nothing: it clears by itself a day later. Again and again on the same OSD, that "
        "disk may be struggling or failing.",
        f"`{CEPH} health detail` names the OSD while it shows. If it keeps coming back "
        "without heavy writes, check that disk (its SMART data, and the member's kernel "
        "log). To warn only after more slow operations and clear sooner: "
        f"`{CEPH} config set osd bluestore_slow_ops_warn_threshold 5` and "
        f"`{CEPH} config set osd bluestore_slow_ops_warn_lifetime 3600`.",
    ),
    "BLUESTORE_DISK_SIZE_MISMATCH": Explain(
        "A disk's size doesn't match",
        "An OSD's recorded size differs from its device.",
        "It may report space wrongly, or fail later.",
        "Ask on MicroCeph's forum before acting; the fix is to redeploy that OSD.",
    ),
    # placement groups (PGs)
    "PG_AVAILABILITY": Explain(
        "Some data can't be reached",
        "Some placement groups (PGs, the slices Ceph splits a pool's data into) aren't "
        "active: Ceph can't serve reads or writes for them, usually because too many of "
        "their disks are down.",
        "Instances whose data is in those PGs hang.",
        "Bring the down disks or members back first. Ceph's detail lists the PGs and their state.",
    ),
    "PG_DEGRADED": Explain(
        "Some data has fewer copies than it should",
        "Some placement groups are missing a copy, usually because a disk is down or data "
        "is still being copied after a change.",
        "The data is safe while the other copies last, but one more failure in the same "
        "PGs could make it unavailable or lose it.",
        "Usually Ceph fixes it itself: watch the recovery below. If a disk is down, bring "
        "it back or let Ceph mark it out.",
    ),
    "PG_RECOVERY_FULL": Explain(
        "Recovery is stuck: disks too full",
        "Ceph can't finish copying data because the disks it would copy to are full.",
        "Data stays with fewer copies.",
        _FULL_TODO,
    ),
    "PG_BACKFILL_FULL": Explain(
        "Rebalancing is stuck: disks too full",
        "Ceph can't move data where it belongs because the target disks are past backfillfull.",
        "Data stays in the wrong place, and may be one copy short.",
        _FULL_TODO,
    ),
    "PG_DAMAGED": Explain(
        "Some data is inconsistent",
        "Scrubbing found copies that don't match, or other damage.",
        "One copy is wrong; Ceph can usually repair it from the good ones.",
        "Ceph's detail names the PGs. If it says *unfound*, see the card on objects that "
        "can't be found instead, and don't repair. Otherwise see what differs first: "
        f"`{CEPH} rados list-inconsistent-obj <pg> --format=json-pretty`, then repair each "
        f"with `{CEPH} pg repair <pg>`. If the same disk keeps showing up, check it and plan "
        "to replace it.",
    ),
    "OSD_SCRUB_ERRORS": Explain(
        "Scrubbing found errors",
        "Ceph's regular check of the copies found ones that don't match.",
        "A copy is wrong or unreadable; it may mean a failing disk.",
        "Repair the PGs listed on the card for inconsistent data (Some data is "
        f"inconsistent), as it says: look first, then `{CEPH} pg repair <pg>`. Then check "
        "the disks.",
    ),
    "OBJECT_UNFOUND": Explain(
        "Some objects can't be found",
        "Ceph knows objects exist but can't find any copy of the latest version.",
        "Reads of those objects hang. Data may be lost if the disks that had them don't come back.",
        "Bring back every down disk first. Giving up on the objects can't be undone: ask "
        "on MicroCeph's forum before doing it.",
    ),
    "PG_NOT_SCRUBBED": Explain(
        "Some data hasn't been checked lately",
        "Placement groups are overdue for their light scrub.",
        "Problems on disk are found later.",
        "Usually the cluster is busy recovering, or scrubbing is turned off "
        "(noscrub). It catches up by itself once those end.",
    ),
    "PG_NOT_DEEP_SCRUBBED": Explain(
        "Some data hasn't been deep-checked lately",
        "Placement groups are overdue for their deep scrub, which reads every byte.",
        "Bit rot on a disk is found later.",
        "Usually the cluster is busy, or deep scrubbing is turned off (nodeep-scrub). "
        "It catches up by itself.",
    ),
    "PG_SLOW_SNAP_TRIMMING": Explain(
        "Deleted snapshots are freed slowly",
        "Ceph is behind on freeing the space of deleted snapshots.",
        "The space comes back later than expected.",
        "Usually wait; it's slow on a busy cluster.",
    ),
    "SLOW_OPS": Explain(
        "Requests are slow",
        "Some requests to Ceph have waited more than 30 seconds (unless changed); Ceph's "
        "message says how long the oldest has waited.",
        "Instances on Ceph feel stuck while it lasts.",
        "Often a slow or failing disk, a busy cluster during recovery, or the network. "
        "Ceph's message names the daemons involved.",
    ),
    # pools
    "POOL_NEARFULL": Explain(
        "A pool is nearly full",
        "A pool is near its quota, or the disks under it are nearly full.",
        "When it's full, writes to it stop.",
        _FULL_TODO,
    ),
    "POOL_FULL": Explain(
        "A pool is full: writes are stopped",
        "A pool reached its quota, or its disks are full.",
        "Writes to it stop until there's room.",
        f"Free space in it, or raise its quota if it has one (see it with `{CEPH} osd pool "
        f"get-quota <pool>`; change it with `{CEPH} osd pool set-quota <pool> max_bytes "
        "<bytes>`, 0 for none).",
    ),
    "POOL_NO_REDUNDANCY": Explain(
        "A pool keeps only one copy",
        "A pool's size is 1: its data exists once.",
        "Any disk failure loses data in that pool.",
        "Unless it's scratch data on purpose, keep more copies, but check first: each copy "
        f"needs as much room again as the pool uses (`{CEPH} df`), so 3 copies need three "
        "times its space, and Ceph needs that many members with disks (with fewer, the data "
        "stays a copy short). Then, e.g. with three members: "
        f"`{CEPH} osd pool set <pool> size 3` (or `size 2` with two). Ceph copies the data "
        "in the background, which adds load. On a one-machine cluster, size 1 may be on "
        "purpose.",
    ),
    "POOL_APP_NOT_ENABLED": Explain(
        "A pool isn't tagged for its use",
        "A pool with data has no application (rbd, cephfs or rgw) set.",
        "Nothing breaks; it's a guard against mistakes.",
        f"`{CEPH} osd pool application enable <pool> rbd` (or what it's used for).",
    ),
    "POOL_TOO_FEW_PGS": Explain(
        "A pool has too few placement groups",
        "The autoscaler thinks the pool should have more PGs for its data.",
        "Data is spread less evenly, so some disks fill first.",
        f"Turn the autoscaler on for it: `{CEPH} osd pool set <pool> pg_autoscale_mode on`. "
        "It moves data around: not while the disks are nearly full.",
    ),
    "POOL_TOO_MANY_PGS": Explain(
        "A pool has too many placement groups",
        "The autoscaler thinks the pool should have fewer PGs.",
        "Each PG costs memory and CPU on the OSDs.",
        f"Turn the autoscaler on for it: `{CEPH} osd pool set <pool> pg_autoscale_mode on`. "
        "It moves data around: not while the disks are nearly full.",
    ),
    "TOO_FEW_PGS": Explain(
        "Too few placement groups",
        "The cluster has fewer PGs per disk than it should.",
        "Data is spread less evenly.",
        f"Turn the autoscaler on for the pools: `{CEPH} osd pool set <pool> "
        "pg_autoscale_mode on`. It moves data around: not while the disks are nearly full.",
    ),
    "TOO_MANY_PGS": Explain(
        "Too many placement groups per disk",
        "Each OSD carries more PGs than Ceph's limit per disk (`mon_max_pg_per_osd`).",
        "OSDs use more memory, and Ceph may refuse new pools.",
        "Delete unused pools, add disks, or let the autoscaler lower big pools' PG counts "
        f"(`{CEPH} osd pool set <pool> pg_autoscale_mode on`; it moves data around).",
    ),
    "POOL_TARGET_SIZE_BYTES_OVERCOMMITTED": Explain(
        "Pools expect more than the cluster holds",
        "The pools' target sizes add up to more than the disks can store.",
        "The autoscaler's PG counts will be off.",
        f"Lower or remove the target sizes (`{CEPH} osd pool set <pool> target_size_bytes 0`).",
    ),
    "POOL_TARGET_SIZE_RATIO_OVERCOMMITTED": Explain(
        "Pools expect more than the cluster holds",
        "The pools' target ratios add up to more than the whole cluster.",
        "The autoscaler's PG counts will be off.",
        "Lower or remove the target ratios.",
    ),
    # monitors and managers
    "MON_DOWN": Explain(
        "A monitor is down",
        "One of Ceph's monitors (they keep the cluster's map; a MicroCloud runs one on "
        "each of its first three machines) isn't in the quorum.",
        "Ceph keeps working while most monitors are up; lose one more of three and the "
        "whole cluster stops.",
        "Check that member is up, and on it: `sudo snap services microceph` and "
        "`sudo snap logs microceph.mon -n 100`.",
    ),
    "MON_CLOCK_SKEW": Explain(
        "The members' clocks disagree",
        "A monitor's clock differs from the leader's by more than 0.05 seconds.",
        "Monitors may fall out of quorum.",
        "Check time sync on the members: `timedatectl` and `chronyc tracking` (or "
        "`systemctl status systemd-timesyncd`).",
    ),
    "MON_DISK_LOW": Explain(
        "A monitor's disk is low on space",
        "The disk holding a monitor's data is below 30% free.",
        "At 5% the monitor stops, and with it possibly the cluster.",
        "Free space on that member's root or /var/snap disk: old logs, snaps, images.",
    ),
    "MON_DISK_CRIT": Explain(
        "A monitor's disk is nearly full",
        "The disk holding a monitor's data is below 5% free.",
        "The monitor is about to stop.",
        "Free space on that member's disk now.",
    ),
    "MON_DISK_BIG": Explain(
        "A monitor's database is big",
        "A monitor's store passed 15 GiB.",
        "Usually after long recovery; it shrinks again when the cluster is healthy.",
        f"Get the cluster healthy; if it stays big, compact it (`{CEPH} tell mon.<name> compact`).",
    ),
    "MON_NETSPLIT": Explain(
        "Monitors can't all reach each other",
        "Some monitors can't talk to each other, though each is up.",
        "Quorum may flap.",
        "Look at the network between the members named.",
    ),
    "MGR_DOWN": Explain(
        "No Ceph manager is running",
        "No manager daemon is active.",
        "Metrics, the balancer and the autoscaler stop; this app's Ceph page goes empty, and "
        "Ceph maintenance can't find the monitors when it next starts.",
        "On the members: `sudo snap services microceph`, then where it's stopped: "
        "`sudo snap restart microceph.mgr`.",
    ),
    "MGR_MODULE_ERROR": Explain(
        "A Ceph manager module failed",
        "A module of the manager (e.g. prometheus, balancer) has an error.",
        "What that module does is off.",
        f"The message says which; often failing over the manager fixes it (`{CEPH} mgr fail`).",
    ),
    "MGR_MODULE_DEPENDENCY": Explain(
        "A Ceph manager module can't start",
        "A module is missing something it needs.",
        "What that module does is off.",
        "Usually a module MicroCeph doesn't use: disable it if you don't need it.",
    ),
    "RECENT_CRASH": Explain(
        "A Ceph daemon crashed recently",
        "A daemon (OSD, monitor, manager…) crashed in the last two weeks.",
        "It may have restarted fine, but repeated crashes mean a real problem.",
        f"See them with `{CEPH} crash ls` and `{CEPH} crash info <id>`. Once looked at, "
        f"`{CEPH} crash archive-all` clears the warning.",
    ),
    "RECENT_MGR_MODULE_CRASH": Explain(
        "A Ceph manager module crashed recently",
        "A module of the manager crashed in the last two weeks.",
        "Usually harmless, but it may have stopped what the module does.",
        f"See `{CEPH} crash ls`; `{CEPH} crash archive-all` clears it once looked at.",
    ),
    "AUTH_INSECURE_GLOBAL_ID_RECLAIM_ALLOWED": Explain(
        "Old clients' insecure reconnect is still allowed",
        "Monitors still let clients reconnect in an old, insecure way.",
        "A security weakness (CVE-2021-20288).",
        "Once all clients are updated: "
        f"`{CEPH} config set mon auth_allow_insecure_global_id_reclaim false`.",
    ),
    # CephFS
    "FS_DEGRADED": Explain(
        "A CephFS file system is degraded",
        "Some of a CephFS file system's metadata servers (MDS) are missing or failing.",
        "Reading or writing files in it may hang.",
        "Check the MDS services on the members (`sudo snap services microceph`).",
    ),
    "MDS_ALL_DOWN": Explain(
        "No CephFS metadata server is up",
        "Every MDS of a file system is down.",
        "The file system can't be used.",
        "`sudo snap start microceph.mds` on the members that run it "
        "(`sudo snap services microceph` shows which).",
    ),
    "FS_WITH_FAILED_MDS": Explain(
        "A CephFS metadata server failed",
        "A file system has a failed MDS rank.",
        "Parts of it can't be used.",
        "Check the MDS services and their logs.",
    ),
    "MDS_INSUFFICIENT_STANDBY": Explain(
        "No spare CephFS metadata server",
        "There are fewer standby MDS than the file system wants.",
        "If the active one fails, the file system stops until it's back.",
        "Run the MDS service on another member, or lower standby_count_wanted.",
    ),
    "MDS_SLOW_REQUEST": Explain(
        "CephFS requests are slow",
        "Metadata requests are taking more than 30 seconds.",
        "File operations hang.",
        "Often slow OSDs underneath; check SLOW_OPS and the disks.",
    ),
    "MDS_CACHE_OVERSIZED": Explain(
        "A CephFS metadata server uses too much memory",
        "An MDS's cache is well above its limit.",
        "It may slow down or be killed.",
        "Usually a client holding many files open; it settles by itself.",
    ),
}

PG_WORDS: dict[str, str] = {
    "active": "serving reads and writes",
    "clean": "every copy in place",
    "degraded": "a copy short",
    "undersized": "fewer disks than copies wanted",
    "remapped": "moving to other disks",
    "backfilling": "copying data to a new place",
    "backfill_wait": "waiting to copy data",
    "backfill_toofull": "can't copy: the target disk is too full",
    "recovering": "repairing missing copies",
    "recovery_wait": "waiting to repair",
    "recovery_toofull": "can't repair: the target disk is too full",
    "recovery_unfound": "can't repair: some objects not found",
    "backfill_unfound": "can't copy: some objects not found",
    "failed_repair": "repair failed",
    "snaptrim_error": "error freeing deleted snapshots",
    "peered": "has its disks, but too few to serve",
    "peering": "its disks agreeing on its state",
    "activating": "about to serve",
    "scrubbing": "being checked",
    "deep": "reading every byte",
    "inconsistent": "copies differ: needs repair",
    "repair": "being repaired",
    "stale": "no recent report from its main disk: the rest is the last known state",
    "down": "a disk it needs is down",
    "incomplete": "missing history: can't serve",
    "unknown": "state not known yet",
    "inactive": "not serving",
    "creating": "being created",
    "snaptrim": "freeing deleted snapshots",
    "snaptrim_wait": "waiting to free deleted snapshots",
    "premerge": "about to merge",
    "laggy": "slow to answer",
    "wait": "waiting on its peers",
    "forced_recovery": "repaired first",
    "forced_backfill": "copied first",
}


# states that are fine alongside active+clean: routine checks and freeing space
FINE = frozenset({"active", "clean", "scrubbing", "deep", "snaptrim", "snaptrim_wait"})


# the order to read them in, after errors: data out of reach or at risk, then what can
# become that, then the rest
URGENT = (
    "PG_AVAILABILITY",
    "OBJECT_UNFOUND",
    "OSD_FULL",
    "POOL_FULL",
    "MON_DOWN",
    "OSD_HOST_DOWN",
    "OSD_DOWN",
    "PG_DEGRADED",
    "PG_DAMAGED",
    "OSD_SCRUB_ERRORS",
    "PG_RECOVERY_FULL",
    "PG_BACKFILL_FULL",
    "OSD_BACKFILLFULL",
    "SLOW_OPS",
    "MON_DISK_CRIT",
    "OSD_NEARFULL",
    "POOL_NEARFULL",
    "POOL_NO_REDUNDANCY",
    "DEVICE_HEALTH_TOOMANY",
    "DEVICE_HEALTH",
    "RECENT_CRASH",
)


def _rank(code: str) -> int:
    return URGENT.index(code) if code in URGENT else len(URGENT)


def docs_url(code: str) -> str:
    """Ceph's own page on a check: CephFS's for the MDS_ and FS_ ones."""
    base = CEPHFS_DOCS if code.startswith(("MDS_", "FS_")) else DOCS
    anchor = ANCHORS.get(code, code.lower().replace("_", "-"))
    return base + ("#" + anchor if anchor else "")


def _severity(s: str) -> str:
    return "error" if s == "HEALTH_ERR" else "warning"


def explain_checks(health: Any) -> list[dict[str, Any]]:
    """The checks from ``ceph health detail``, each with our words: errors first, then by
    ``URGENT``, muted ones last."""
    out: list[dict[str, Any]] = []
    for code, c in _d(_d(health).get("checks")).items():
        if not isinstance(c, dict):
            continue
        summary = _d(c.get("summary"))
        detail = [str(d.get("message", "")) for d in _l(c.get("detail")) if isinstance(d, dict)]
        ex = CHECKS.get(code)
        out.append(
            {
                "code": str(code),
                "severity": _severity(str(c.get("severity", ""))),
                "summary": str(summary.get("message", "")),
                "detail": detail[:MAX_DETAIL],
                "more": max(0, len(detail) - MAX_DETAIL),
                "muted": bool(c.get("muted")),
                "known": ex is not None,
                "title": ex.title if ex else "",
                "meaning": ex.meaning if ex else "",
                "matters": ex.matters if ex else "",
                "todo": ex.todo if ex else "",
                "docs": docs_url(str(code)),
            }
        )
    out.sort(key=lambda c: (c["muted"], c["severity"] != "error", _rank(c["code"]), c["code"]))
    return out


def _d(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _l(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _num(v: Any) -> float:
    """A number from ceph's JSON; anything else (a bool, a string, NaN, Infinity) is 0."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return 0.0
    return float(v) if math.isfinite(v) else 0.0


def now(status: Any) -> dict[str, Any]:
    """What Ceph is doing right now, from ``ceph status``: disks, monitors, PG states (each
    word explained) and any recovery."""
    st = _d(status)
    osd = _d(st.get("osdmap"))
    pg = _d(st.get("pgmap"))
    mons = _d(st.get("monmap")).get("num_mons")
    states: list[dict[str, Any]] = []
    for s in _l(pg.get("pgs_by_state")):
        if not isinstance(s, dict):
            continue
        name = str(s.get("state_name", ""))
        words = [w for w in name.split("+") if w]
        states.append(
            {
                "state": name,
                "count": int(_num(s.get("count"))),
                "words": [{"word": w, "means": PG_WORDS.get(w, "")} for w in words],
                "ok": {"active", "clean"} <= set(words) <= FINE,
            }
        )
    states.sort(key=lambda s: (s["ok"], -s["count"]))
    keys = (
        "degraded_ratio",
        "misplaced_ratio",
        "recovering_bytes_per_sec",
        "recovering_objects_per_sec",
    )
    recovery = {k: _num(pg.get(k)) for k in keys}
    progress = [
        {"id": str(k), "message": str(e.get("message", "")), "progress": _num(e.get("progress"))}
        for k, e in _d(st.get("progress_events")).items()
        if isinstance(e, dict)
    ]
    return {
        "osds": {
            "total": int(_num(osd.get("num_osds"))),
            "up": int(_num(osd.get("num_up_osds"))),
            "in": int(_num(osd.get("num_in_osds"))),
        },
        "mons": {
            "total": int(_num(mons)),
            "quorum": len(_l(st.get("quorum_names"))),
        },
        "pgs": {"total": int(_num(pg.get("num_pgs"))), "states": states},
        "recovery": recovery,
        "progress": progress,
    }


def health(health_detail: Any, status: Any) -> dict[str, Any]:
    """Ceph's answers to ``health detail`` and ``status``, explained. Any JSON is taken:
    what isn't the expected shape counts as missing (review)."""
    h = _d(health_detail)
    return {
        "status": str(h.get("status") or ""),
        "checks": explain_checks(h),
        "now": now(status),
    }
