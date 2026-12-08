"""Experimental features (D101): developed on main, shipped switched off, and either
adopted into the app or removed whole.

Each feature lives in its own package, ``mcui.experimental.<name>``, with its tests in
``tests/experimental/<name>/``, its pages in ``frontend/src/experimental/<name>/`` and
its guide in ``docs/experimental/<name>.md``. The rest of the app reaches it only through
the lists below, one line per feature marked ``experimental: <name>``, so
``scripts/experimental.py remove <name>`` can take it out. Nothing outside its package
imports from it (``tests/test_experimental.py`` checks, and CI runs everything with every
feature stripped).

A feature's package may have:

- ``router``: a FastAPI ``APIRouter``, mounted only when the feature is on, so a build
  with it off has none of its routes;
- ``setup(services)``: run once at start when it's on (its tables: ``tables`` below).

Its tables are named ``exp_<name>_*`` and versioned on their own (never the app's schema
version, so turning a feature off or removing it never strands a database). It adds no
columns to the app's own tables. When a feature is removed its name goes in ``WITHDRAWN``,
and its tables are dropped at the next start.

Switched on in the config file: ``[experimental] features = ["<name>"]``.
"""

from __future__ import annotations

import importlib
import logging
import re
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fastapi import FastAPI

    from mcui.services import Services

log = logging.getLogger(__name__)

# letters and digits only: with "_" in names, "foo"'s tables (exp_foo_*) would take in
# "foo_bar"'s (D101 review)
NAME = re.compile(r"[a-z][a-z0-9]{1,30}")


@dataclass(frozen=True)
class Feature:
    name: str  # also its package, its tables' prefix and its config switch
    title: str  # shown in the UI, marked experimental


# the features there are; each line marked so scripts/experimental.py can take it out
_LISTED: list[Feature] = [
    # Feature("example", "An example"),  # experimental: example
    Feature("cephcare", "Ceph care"),  # experimental: cephcare
]
FEATURES: dict[str, Feature] = {f.name: f for f in _LISTED}

# removed features: their tables are dropped on start (keep names here for good)
WITHDRAWN: list[str] = [
    # withdrawn features go here
]

# features now part of the app: a config still naming one is fine (keep names for good)
ADOPTED: list[str] = ["k3s"]  # Kubernetes, 0.6.0 (D105)


def retired(name: str) -> bool:
    """Gone from the list, withdrawn or adopted: a config naming it still starts, with a
    warning, so an upgrade never stops a server that had it on (D101 review)."""
    return name in WITHDRAWN or name in ADOPTED


def enabled(names: list[str]) -> list[Feature]:
    return [FEATURES[n] for n in names if n in FEATURES]


def load(feature: Feature) -> Any:
    """The feature's package, imported only when it's on (and its dependencies with it)."""
    return importlib.import_module(f"{__name__}.{feature.name}")


def mount(app: FastAPI, services: Services) -> list[str]:
    """Set up and mount the features switched on; returns their names."""
    on = enabled(services.settings.experimental.features)
    for f in on:
        module = load(f)
        if setup := getattr(module, "setup", None):
            setup(services)
        if router := getattr(module, "router", None):
            app.include_router(router)
        log.warning("experimental feature on: %s (%s)", f.name, f.title)
    return [f.name for f in on]


def tables(db: sqlite3.Connection, name: str, steps: list[str]) -> int:
    """Bring a feature's tables up to date: ``steps[i]`` is the SQL that takes them from
    version i to i + 1, run once each. Returns the version now."""
    if not NAME.fullmatch(name):
        raise ValueError(f"not a feature name: {name}")
    db.execute(
        "CREATE TABLE IF NOT EXISTS experimental_versions "
        "(name TEXT PRIMARY KEY, version INTEGER NOT NULL)"
    )
    row = db.execute("SELECT version FROM experimental_versions WHERE name = ?", (name,))
    found = row.fetchone()
    have = found[0] if found else 0
    for i, sql in enumerate(steps[have:], start=have):
        # the step and its version together, or neither: a step half done would fail
        # again at every start (D101 review). ``name`` is checked above, ``i`` an int.
        try:
            db.executescript(
                f"BEGIN;\n{sql};\n"
                "INSERT INTO experimental_versions (name, version) "
                f"VALUES ('{name}', {i + 1}) "
                "ON CONFLICT(name) DO UPDATE SET version = excluded.version;\nCOMMIT;"
            )
        except sqlite3.Error:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    return max(have, len(steps))


def drop_withdrawn(db: sqlite3.Connection, withdrawn: list[str] | None = None) -> list[str]:
    """Drop the tables of features that were removed; returns the tables dropped."""
    dropped = []
    for name in WITHDRAWN if withdrawn is None else withdrawn:
        if not NAME.fullmatch(name):
            continue
        # GLOB: case-sensitive, and "_" is itself (LIKE takes it for any character)
        rows = db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name GLOB ?",
            (f"exp_{name}_*",),
        ).fetchall()
        for (table,) in rows:
            db.execute('DROP TABLE IF EXISTS "{}"'.format(table.replace('"', '""')))
            dropped.append(table)
        has_versions = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'experimental_versions'"
        ).fetchone()
        if has_versions:
            db.execute("DELETE FROM experimental_versions WHERE name = ?", (name,))
    return dropped
