"""Tests for keyset pagination in TableModel."""

from __future__ import annotations

from PySide6.QtCore import Qt

from sqlite_workbench.core.database import Database
from sqlite_workbench.models.table_model import TableModel


def test_keyset_pagination_used_on_unsorted_rowid_table(db: Database) -> None:
    db.execute("CREATE TABLE big (id INTEGER PRIMARY KEY, label TEXT)")
    db.executemany("INSERT INTO big (id, label) VALUES (?, ?)", [(i, f"row-{i}") for i in range(1, 2501)])

    logged: list[str] = []
    db.add_log_listener(lambda sql, _src: logged.append(sql))

    model = TableModel(db)
    model.set_table("big")
    assert model.rowCount() == 1000
    assert model.total_rows == 2500

    logged.clear()
    model.fetchMore()
    model.fetchMore()

    select_logs = [sql for sql in logged if sql.startswith("SELECT")]
    assert len(select_logs) == 2
    assert all("_rowid_ > ?" in sql and "OFFSET" not in sql for sql in select_logs)
    ids = [model.raw_value(i, 0) for i in range(model.rowCount())]
    assert ids == list(range(1, 2501))


def test_keyset_pagination_with_filter(db: Database) -> None:
    db.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, grp TEXT)")
    db.executemany(
        "INSERT INTO items (id, grp) VALUES (?, ?)",
        [(i, "A" if i % 2 == 0 else "B") for i in range(1, 2501)],
    )

    logged: list[str] = []
    db.add_log_listener(lambda sql, _src: logged.append(sql))

    model = TableModel(db)
    model.set_table("items")
    model.set_filter(1, "=A")
    assert model.total_rows == 1250
    assert model.rowCount() == 1000

    logged.clear()
    model.fetchMore()
    assert any("_rowid_ > ?" in sql and "OFFSET" not in sql for sql in logged)
    ids = [model.raw_value(i, 0) for i in range(model.rowCount())]
    assert ids == [i for i in range(1, 2501) if i % 2 == 0]


def test_fallback_to_offset_when_sorted_or_without_rowid(db: Database) -> None:
    db.execute("CREATE TABLE kv (k INTEGER, v TEXT, PRIMARY KEY (k)) WITHOUT ROWID")
    db.executemany("INSERT INTO kv (k, v) VALUES (?, ?)", [(i, f"v{i}") for i in range(1, 1501)])

    logged: list[str] = []
    db.add_log_listener(lambda sql, _src: logged.append(sql))

    model = TableModel(db)
    model.set_table("kv")
    logged.clear()
    model.fetchMore()
    assert any("OFFSET" in sql for sql in logged)
    assert model.rowCount() == 1500

    db.execute("CREATE TABLE sortable (id INTEGER PRIMARY KEY, val INTEGER)")
    db.executemany("INSERT INTO sortable (id, val) VALUES (?, ?)", [(i, 1501 - i) for i in range(1, 1501)])
    model.set_table("sortable")
    model.sort(1, Qt.SortOrder.AscendingOrder)
    logged.clear()
    model.fetchMore()
    assert any("OFFSET" in sql for sql in logged)
    vals = [model.raw_value(i, 1) for i in range(model.rowCount())]
    assert vals == list(range(1, 1501))


def test_keyset_does_not_skip_rows_after_editing_last_pk(db: Database) -> None:
    db.execute("CREATE TABLE pk_edit (id INTEGER PRIMARY KEY, name TEXT)")
    db.executemany("INSERT INTO pk_edit (id, name) VALUES (?, ?)", [(i, f"n{i}") for i in range(1, 1005)])

    model = TableModel(db)
    model.set_table("pk_edit")
    assert model.rowCount() == 1000
    assert model.set_value(999, 0, 5000)

    model.fetchMore()
    ids = [model.raw_value(i, 0) for i in range(model.rowCount())]
    assert 1001 in ids and 1002 in ids and 1003 in ids and 1004 in ids
    assert 5000 in ids
