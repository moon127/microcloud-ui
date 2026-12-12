"""Ceph maintenance's table (D110, D111): ``ceph_actions``, the actions it ran and their
undos, with its own ordered steps, versioned in the app's ``component_versions`` table
(as Kubernetes' are, D105).

Before 0.7.0 it was the experimental feature ``cephcare``, its table
``exp_cephcare_actions`` versioned in ``experimental_versions`` (D101). An install from
then has it brought up to date with the steps it had (``EXPERIMENTAL_STEPS``, kept as
they were released), then renamed to ``ceph_actions`` and marked as at the same step, in
one transaction. The app's schema version went up with it, so an older microcloud-ui
refuses the database rather than lose the actions' history and their undo (back up
before upgrading).

Steps only ever go on the end of ``STEPS``.
"""

from __future__ import annotations

import sqlite3

from mcui import experimental

NAME = "ceph_maintenance"
FEATURE = "cephcare"  # its experimental name
OLD = "exp_cephcare_actions"
TABLE = "ceph_actions"

# the steps as released while experimental (never change these)
EXPERIMENTAL_STEPS = [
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

# the same steps under the app's name; new ones go on the end
STEPS: list[str] = [s.replace(OLD, TABLE) for s in EXPERIMENTAL_STEPS]


def _version(db: sqlite3.Connection) -> int:
    db.execute(
        "CREATE TABLE IF NOT EXISTS component_versions "
        "(name TEXT PRIMARY KEY, version INTEGER NOT NULL)"
    )
    row = db.execute("SELECT version FROM component_versions WHERE name = ?", (NAME,)).fetchone()
    return int(row[0]) if row else 0


def _exists(db: sqlite3.Connection, table: str) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
        is not None
    )


def _script(db: sqlite3.Connection, script: str) -> None:
    try:
        db.executescript(script)
    except sqlite3.Error:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def migrate(db: sqlite3.Connection) -> int:
    """Bring the table up to date; returns the step it's at."""
    have = _version(db)
    if have == 0 and _exists(db, OLD):
        # from an experimental install: up to date as it was, then renamed in one go
        experimental.tables(db, FEATURE, EXPERIMENTAL_STEPS)
        done = len(EXPERIMENTAL_STEPS)
        # our own constant names and an int: no outside text in it
        _script(
            db,
            f"BEGIN;\nALTER TABLE {OLD} RENAME TO {TABLE};\n"  # noqa: S608
            f"DELETE FROM experimental_versions WHERE name = '{FEATURE}';\n"
            f"INSERT INTO component_versions (name, version) VALUES ('{NAME}', {done});\n"
            "COMMIT;",
        )
        have = done
    for i, sql in enumerate(STEPS[have:], start=have):
        # the step and its version together, or neither (as experimental.tables)
        _script(
            db,
            f"BEGIN;\n{sql};\n"
            "INSERT INTO component_versions (name, version) "
            f"VALUES ('{NAME}', {i + 1}) "
            "ON CONFLICT(name) DO UPDATE SET version = excluded.version;\nCOMMIT;",
        )
    return max(have, len(STEPS))
