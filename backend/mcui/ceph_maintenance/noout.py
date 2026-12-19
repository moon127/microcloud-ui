"""Ceph's step in a member's maintenance (D115, U1.1): ``noout`` on one host's disks.

Evacuating a member moves its instances but not its Ceph disks: when the member goes down,
Ceph marks them out after ten minutes and starts copying their data elsewhere, which a
near-full cluster can't afford and a reboot doesn't need. ``osd set-group noout <host>``
stops that for that host's disks only, and ``osd unset-group`` lets Ceph heal again.

Read with the read-only key (``osd tree`` and ``osd dump`` under ``mon 'allow r'``; lab,
2026-12-19); set only with the actions' key, whose rights allow ``noout`` and no other flag
(``with flags=noout``: ``noin``, ``noout,noin`` and a cluster-wide ``osd set noout`` are
refused, lab)."""

from __future__ import annotations

import re
from typing import Any

HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
CEPH = "sudo microceph.ceph"


def hosts(tree: Any) -> dict[str, list[int]]:
    """Each CRUSH host and its OSDs' ids, from ``osd tree``."""
    nodes = tree.get("nodes") if isinstance(tree, dict) else None
    if not isinstance(nodes, list):
        return {}
    by_id = {n.get("id"): n for n in nodes if isinstance(n, dict)}
    out: dict[str, list[int]] = {}
    for n in nodes:
        if not isinstance(n, dict) or n.get("type") != "host" or not isinstance(n.get("name"), str):
            continue
        kids = n.get("children")
        kids = kids if isinstance(kids, list) else []
        out[n["name"]] = sorted(
            k for k in kids if isinstance(k, int) and (by_id.get(k) or {}).get("type") == "osd"
        )
    return out


def flags(dump: Any) -> tuple[dict[str, list[str]], list[str]]:
    """The flags set on CRUSH nodes (hosts), and the cluster's own, from ``osd dump``."""
    if not isinstance(dump, dict):
        return {}, []
    nodes = dump.get("crush_node_flags")
    node_flags = {
        k: [str(f) for f in v]
        for k, v in (nodes.items() if isinstance(nodes, dict) else [])
        if isinstance(k, str) and isinstance(v, list)
    }
    cluster = dump.get("flags")
    return node_flags, (cluster.split(",") if isinstance(cluster, str) and cluster else [])


def commands(host: str) -> dict[str, str]:
    """The same, to run by hand on any member."""
    return {
        "set": f"{CEPH} osd set-group noout {host}",
        "unset": f"{CEPH} osd unset-group noout {host}",
    }


def member(host: str, tree: Any, dump: Any) -> dict[str, Any]:
    """What the member page needs: is it a Ceph host, its disks, and is noout set."""
    all_hosts = hosts(tree)
    node_flags, cluster = flags(dump)
    return {
        "host": host,
        "known": host in all_hosts,
        "osds": all_hosts.get(host, []),
        "noout": "noout" in node_flags.get(host, []),
        "cluster_noout": "noout" in cluster,
        "commands": commands(host),
    }
