"""Tests for the SQL executor, row filters, PRAGMA editing and maintenance tools."""

from __future__ import annotations

import pytest

from sqlite_workbench.core import pragmas, tools
from sqlite_workbench.core.database import Database, PendingChangesError
from sqlite_workbench.core.executor import execute_script
from sqlite_workbench.core.filters import build_where, filter_condition


def test_execute_script_reports_each_statement(db: Database) -> None:
    results = list(execute_script(db, "UPDATE people SET age = 1; SELECT name FROM people;"))
    assert results[0].rows_affected == 3
    assert results[1].columns == ["name"] and len(results[1].rows) == 3
    assert "rows returned" in results[1].message()
    assert db.has_unsaved_changes


def test_execute_script_stops_at_first_error(db: Database) -> None:
    results = list(execute_script(db, "SELECT 1; SELECT * FROM missing; SELECT 3;"))
    assert len(results) == 2
    assert not results[1].ok and "no such table" in results[1].error


@pytest.mark.parametrize(
    ("text", "sql", "params"),
    [
        ("ada", '"name" LIKE ? ESCAPE \'\\\'', ["%ada%"]),
        ("=Ada", '"name" = ?', ["Ada"]),
        (">40", '"name" > ?', [40]),
        ("!=x", '"name" <> ?', ["x"]),
        ("1~5", '"name" BETWEEN ? AND ?', [1, 5]),
        ("NULL", '"name" IS NULL', []),
        ("50%", '"name" LIKE ? ESCAPE \'\\\'', ["%50\\%%"]),
    ],
)
def test_filter_condition(text: str, sql: str, params: list) -> None:
    assert filter_condition("name", text) == (sql, params)


def test_filters_work_on_real_data(db: Database) -> None:
    where, params = build_where({"age": ">40", "name": "u"})
    assert db.query(f"SELECT name FROM people{where}", params) == [("Linus",)]
    assert build_where({"age": "  "}) == ("", [])


def test_read_and_write_pragmas(db: Database) -> None:
    values = pragmas.read_all(db)
    assert values["foreign_keys"] is True
    pragmas.write_pragma(db, "user_version", 7)
    db.commit()
    assert pragmas.read_pragma(db, "user_version") == 7
    pragmas.write_pragma(db, "foreign_keys", False)
    assert pragmas.read_pragma(db, "foreign_keys") is False


def test_pragma_validation(db: Database) -> None:
    with pytest.raises(ValueError):
        pragmas.write_pragma(db, "journal_mode", "SOMETIMES")
    with pytest.raises(ValueError):
        pragmas.write_pragma(db, "page_count", 5)
    db.execute("DELETE FROM people")
    with pytest.raises(PendingChangesError):
        pragmas.write_pragma(db, "foreign_keys", False)


def test_tools(file_db: Database) -> None:
    assert tools.integrity_check(file_db) == ["ok"]
    assert tools.foreign_key_check(file_db) == []
    tools.optimize(file_db)
    file_db.execute("DELETE FROM customers WHERE id NOT IN (SELECT customer_id FROM orders)")
    with pytest.raises(PendingChangesError):
        tools.compact_database(file_db)
    file_db.commit()
    before, after = tools.compact_database(file_db)
    assert after <= before
