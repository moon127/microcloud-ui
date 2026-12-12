"""Ceph maintenance's table out of experimental (D111): ceph_actions, an experimental
install's renamed once with its history, steps that only go on the end."""

import sqlite3

import pytest

from mcui import experimental
from mcui.ceph_maintenance import tables


def names(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_fresh():
    db = sqlite3.connect(":memory:", isolation_level=None)
    assert tables.migrate(db) == len(tables.STEPS)
    assert "ceph_actions" in names(db) and "exp_cephcare_actions" not in names(db)
    assert tables.migrate(db) == len(tables.STEPS)  # again: nothing to do


def test_an_experimental_install_keeps_its_history():
    db = sqlite3.connect(":memory:", isolation_level=None)
    # as an early 0.6.x edge build left it, one step short (it runs before the rename)
    experimental.tables(db, "cephcare", tables.EXPERIMENTAL_STEPS[:-1])
    db.execute(
        "INSERT INTO exp_cephcare_actions (at, username, kind, title, commands, undo, "
        "results, ok) VALUES (1, 'admin', 'balancer-pause', 'Pause', '[]', '[]', '[]', 1)"
    )
    assert tables.migrate(db) == len(tables.STEPS)
    assert db.execute("SELECT id, title, undo_at FROM ceph_actions").fetchall() == [
        (1, "Pause", None)  # its id kept (alerts name it), and the last step ran first
    ]
    assert "exp_cephcare_actions" not in names(db)
    assert (
        db.execute("SELECT * FROM experimental_versions WHERE name = 'cephcare'").fetchall() == []
    )
    assert db.execute(
        "SELECT version FROM component_versions WHERE name = 'ceph_maintenance'"
    ).fetchone() == (len(tables.STEPS),)


def test_a_failed_step_leaves_it_as_it_was(monkeypatch):
    db = sqlite3.connect(":memory:", isolation_level=None)
    monkeypatch.setattr(tables, "STEPS", [*tables.STEPS, "ALTER TABLE nowhere ADD COLUMN x"])
    with pytest.raises(sqlite3.Error):
        tables.migrate(db)
    assert not db.in_transaction
    assert db.execute(
        "SELECT version FROM component_versions WHERE name = 'ceph_maintenance'"
    ).fetchone() == (len(tables.EXPERIMENTAL_STEPS),)


def test_steps_mirror_the_released_ones():
    assert len(tables.STEPS) == len(tables.EXPERIMENTAL_STEPS)
    for old, new in zip(tables.EXPERIMENTAL_STEPS, tables.STEPS, strict=True):
        assert new == old.replace("exp_cephcare_actions", "ceph_actions")


def test_ids_never_come_back_after_the_rename():
    """Alerts name actions by id and undo goes newest first: the AUTOINCREMENT sequence
    moves with the table, so a deleted newest id isn't given out again (review)."""
    db = sqlite3.connect(":memory:", isolation_level=None)
    experimental.tables(db, "cephcare", tables.EXPERIMENTAL_STEPS)
    for i in range(3):
        db.execute(
            "INSERT INTO exp_cephcare_actions (at, username, kind, title, commands, undo, "
            "results, ok) VALUES (?, 'admin', 'deviation', 't', '[]', '[]', '[]', 1)",
            (i,),
        )
    db.execute("DELETE FROM exp_cephcare_actions WHERE id = 3")
    tables.migrate(db)
    db.execute(
        "INSERT INTO ceph_actions (at, username, kind, title, commands, undo, results, ok) "
        "VALUES (9, 'admin', 'deviation', 't', '[]', '[]', '[]', 1)"
    )
    assert db.execute("SELECT MAX(id) FROM ceph_actions").fetchone() == (4,)
    seq = dict(db.execute("SELECT name, seq FROM sqlite_sequence").fetchall())
    assert seq.get("ceph_actions") == 4 and "exp_cephcare_actions" not in seq
