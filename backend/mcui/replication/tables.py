"""Disaster recovery's table (D114, R2): ``replication_peers``, the pairing of each LXD
cluster link with the other MicroCloud's microcloud-ui, versioned in the app's
``component_versions`` table (as Kubernetes' and Ceph maintenance's are). Steps only ever
go on the end of ``STEPS``."""

from __future__ import annotations

import sqlite3

NAME = "replication"

STEPS: list[str] = [
    """CREATE TABLE replication_peers (
        id TEXT PRIMARY KEY,            -- the pairing's id, in every signed request
        link TEXT NOT NULL UNIQUE,      -- this side's LXD cluster link to the other cloud
        secret TEXT NOT NULL,           -- the shared key (hex): the code's until paired
        peer_url TEXT NOT NULL,         -- the other app's address ('' until it says hello)
        peer_fp TEXT NOT NULL,          -- its TLS certificate's SHA-256, when pinned
        state TEXT NOT NULL,            -- pending (code shown) or active
        created_at REAL NOT NULL,
        created_by TEXT NOT NULL,
        role TEXT NOT NULL              -- this side's: maker (of the code) or joiner
    )""",
]


def _version(db: sqlite3.Connection) -> int:
    db.execute(
        "CREATE TABLE IF NOT EXISTS component_versions "
        "(name TEXT PRIMARY KEY, version INTEGER NOT NULL)"
    )
    row = db.execute("SELECT version FROM component_versions WHERE name = ?", (NAME,)).fetchone()
    return int(row[0]) if row else 0


def migrate(db: sqlite3.Connection) -> int:
    """Bring the table up to date; returns the step it's at."""
    have = _version(db)
    for i, sql in enumerate(STEPS[have:], start=have):
        try:  # the step and its version together, or neither
            db.executescript(
                f"BEGIN;\n{sql};\n"
                "INSERT INTO component_versions (name, version) "
                f"VALUES ('{NAME}', {i + 1}) "
                "ON CONFLICT(name) DO UPDATE SET version = excluded.version;\nCOMMIT;"
            )
        except sqlite3.Error:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    return len(STEPS)
