"""Kubernetes' tables out of experimental (D105): kube_*, an experimental install's
renamed once with its data, steps that only go on the end."""

import sqlite3

from mcui import experimental
from mcui.kubernetes import tables


def names(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_fresh():
    db = sqlite3.connect(":memory:")
    assert tables.migrate(db) == len(tables.STEPS)
    assert {f"kube_{t}" for t in tables.TABLES} <= names(db)
    assert not any(n.startswith("exp_k3s_") for n in names(db))
    assert tables.migrate(db) == len(tables.STEPS)  # again: nothing to do


def test_an_experimental_install_keeps_its_data():
    db = sqlite3.connect(":memory:", isolation_level=None)
    # as 0.5.x left it, one step short (a later step runs before the rename)
    experimental.tables(db, "k3s", tables.EXPERIMENTAL_STEPS[:-1])
    db.execute(
        "INSERT INTO exp_k3s_clusters (project, name, nodes, cpu, memory_gib, disk_gib, "
        "pool, network, version, state, created_by, created_at, updated_at) "
        "VALUES ('lab', 'dev', 1, 2, 4, 20, 'remote', 'ovn1', 'v1', 'ready', 'a', 0, 0)"
    )
    assert tables.migrate(db) == len(tables.STEPS)
    assert db.execute("SELECT name FROM kube_clusters").fetchall() == [("dev",)]
    cols = [r[1] for r in db.execute("PRAGMA table_info(kube_clusters)")]
    assert "agent_token" in cols  # the last experimental step ran first
    assert not any(n.startswith("exp_k3s_") for n in names(db))
    assert db.execute("SELECT * FROM experimental_versions WHERE name = 'k3s'").fetchall() == []
    assert db.execute(
        "SELECT version FROM component_versions WHERE name = 'kubernetes'"
    ).fetchone() == (len(tables.STEPS),)


def test_steps_mirror_the_released_ones():
    assert len(tables.STEPS) == len(tables.EXPERIMENTAL_STEPS)
    for old, new in zip(tables.EXPERIMENTAL_STEPS, tables.STEPS, strict=True):
        assert new == old.replace("exp_k3s_", "kube_")
