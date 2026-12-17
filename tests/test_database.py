"""Tests for opening files and for the write/revert transaction behaviour."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from sqlite_workbench.core.database import (
    Database,
    DatabaseError,
    PendingChangesError,
    ReadOnlyError,
    needs_transaction,
)


def test_changes_are_pending_until_commit(db: Database) -> None:
    db.execute("INSERT INTO people (name) VALUES ('Alan')")
    assert db.has_unsaved_changes
    db.commit()
    assert not db.has_unsaved_changes
    assert db.query_value("SELECT count(*) FROM people") == 4


def test_rollback_reverts_data_and_schema(db: Database) -> None:
    db.execute("DELETE FROM people")
    db.execute("CREATE TABLE extra (x)")
    db.rollback()
    assert db.query_value("SELECT count(*) FROM people") == 3
    assert db.query_value("SELECT count(*) FROM sqlite_master WHERE name = 'extra'") == 0


def test_select_does_not_start_transaction(db: Database) -> None:
    db.query("SELECT * FROM people")
    assert not db.has_unsaved_changes


def test_changes_survive_reopen_only_after_commit(tmp_path: Path) -> None:
    path = tmp_path / "t.db"
    database = Database()
    database.create(path)
    database.execute("CREATE TABLE t (x)")
    database.commit()
    database.execute("INSERT INTO t VALUES (1)")
    database.close()  # closing discards the uncommitted insert
    database.open(path)
    assert database.query_value("SELECT count(*) FROM t") == 0
    database.close()


def test_read_only_mode_blocks_writes(tmp_path: Path) -> None:
    path = tmp_path / "ro.db"
    sqlite3.connect(path).execute("CREATE TABLE t (x)").connection.commit()
    database = Database()
    database.open(path, read_only=True)
    assert database.read_only
    with pytest.raises(ReadOnlyError):
        database.execute("INSERT INTO t VALUES (1)")
    database.close()


def test_open_rejects_non_database_file(tmp_path: Path) -> None:
    path = tmp_path / "not_a_db.db"
    path.write_text("hello, this is plain text, definitely not SQLite" * 20)
    with pytest.raises(DatabaseError):
        Database().open(path)


def test_vacuum_requires_no_pending_changes(db: Database) -> None:
    db.execute("DELETE FROM people WHERE id = 1")
    with pytest.raises(PendingChangesError):
        db.execute("VACUUM")


def test_savepoint_rolls_back_only_its_block(db: Database) -> None:
    db.execute("INSERT INTO people (name) VALUES ('Kept')")
    with pytest.raises(DatabaseError):
        with db.savepoint("sp"):
            db.execute("INSERT INTO people (name) VALUES ('Dropped')")
            db.execute("INSERT INTO people (name) VALUES (NULL)")  # violates NOT NULL
    names = {row[0] for row in db.query("SELECT name FROM people")}
    assert "Kept" in names and "Dropped" not in names
    assert db.has_unsaved_changes


def test_log_listener_receives_statements(db: Database) -> None:
    seen: list[tuple[str, str]] = []
    db.add_log_listener(lambda sql, source: seen.append((sql, source)))
    db.execute("SELECT 1", source="user")
    assert ("SELECT 1", "user") in seen


def test_foreign_keys_are_restored_after_commit(db: Database) -> None:
    assert db.disable_foreign_keys_until_commit()
    assert db.query_value("PRAGMA foreign_keys") == 0
    db.execute("INSERT INTO people (name) VALUES ('x')")
    db.commit()
    assert db.query_value("PRAGMA foreign_keys") == 1


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT * FROM t", False),
        ("  select 1", False),
        ("INSERT INTO t VALUES (1)", True),
        ("PRAGMA user_version", False),
        ("PRAGMA user_version = 3", True),
        ("WITH x AS (SELECT 1) SELECT * FROM x", False),
        ("WITH x AS (SELECT 1) INSERT INTO t SELECT * FROM x", True),
        ("-- comment\nUPDATE t SET a = 1", True),
    ],
)
def test_needs_transaction(sql: str, expected: bool) -> None:
    assert needs_transaction(sql) is expected
