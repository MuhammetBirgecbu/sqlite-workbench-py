"""Unit tests for SQL dialects, DatabaseLike protocol, Capabilities, and dialect-aware models."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt

from sqlite_workbench.core.connection import (
    SQLITE_CAPS,
    Capabilities,
    CursorLike,
    DatabaseLike,
    LogListener,
    remote_caps,
)
from sqlite_workbench.core.database import Database
from sqlite_workbench.core.dialects import (
    DIALECTS,
    MYSQL_DIALECT,
    POSTGRES_DIALECT,
    SQLITE_DIALECT,
    Dialect,
)
from sqlite_workbench.core.exporters import export_csv, export_json
from sqlite_workbench.core.filters import build_where, filter_condition
from sqlite_workbench.core.schema import Column, Schema, SchemaObject
from sqlite_workbench.models.table_model import TableModel


def test_dialect_quoting_and_helpers() -> None:
    assert SQLITE_DIALECT.quote_identifier('user"name') == '"user""name"'
    assert POSTGRES_DIALECT.quote_identifier('user"name') == '"user""name"'
    assert MYSQL_DIALECT.quote_identifier("user`name") == "`user``name`"

    assert POSTGRES_DIALECT.qualified("public", "orders") == '"public"."orders"'
    assert POSTGRES_DIALECT.qualified(None, "orders") == '"orders"'
    assert MYSQL_DIALECT.qualified("shop", "orders") == "`shop`.`orders`"

    assert SQLITE_DIALECT.limit_offset() == "LIMIT ? OFFSET ?"
    assert POSTGRES_DIALECT.limit_offset() == "LIMIT %s OFFSET %s"
    assert MYSQL_DIALECT.limit_offset() == "LIMIT %s OFFSET %s"

    assert SQLITE_DIALECT.contains_expr('"title"') == """CAST("title" AS TEXT) LIKE ? ESCAPE '\\'"""
    assert SQLITE_DIALECT.contains_param("50%_a") == "%50\\%\\_a%"
    assert POSTGRES_DIALECT.contains_param("50%_a") == "50%_a"
    assert POSTGRES_DIALECT.contains_expr('"title"') == 'strpos(lower(CAST("title" AS TEXT)), lower(%s)) > 0'
    assert MYSQL_DIALECT.contains_expr("`title`") == "LOCATE(lower(%s), lower(CAST(`title` AS CHAR))) > 0"

    assert DIALECTS["mariadb"] is MYSQL_DIALECT


def test_dialect_like_escaping() -> None:
    assert SQLITE_DIALECT.escape_like(r"100%_a\b") == r"100\%\_a\\b"
    assert POSTGRES_DIALECT.escape_like(r"100%_a\b") == r"100\%\_a\\b"
    assert MYSQL_DIALECT.escape_like("100%_a|b") == "100|%|_a||b"

    assert SQLITE_DIALECT.like_expr('"name"') == "\"name\" LIKE ? ESCAPE '\\'"
    assert POSTGRES_DIALECT.like_expr('"name"') == "\"name\" LIKE %s ESCAPE '\\'"
    assert MYSQL_DIALECT.like_expr("`name`") == "`name` LIKE %s ESCAPE '|'"


def test_filters_across_dialects() -> None:
    filters = {
        "name": r"a%b_c\d|e",
        "age": "18~30",
        "role": "!=admin",
        "deleted_at": "NULL",
        "bio": "''",
    }

    sq_where, sq_params = build_where(filters, dialect=SQLITE_DIALECT)
    assert sq_where == (
        " WHERE \"name\" LIKE ? ESCAPE '\\'"
        ' AND "age" BETWEEN ? AND ?'
        ' AND "role" <> ?'
        ' AND "deleted_at" IS NULL'
        " AND \"bio\" = ''"
    )
    assert sq_params == [r"%a\%b\_c\\d|e%", 18, 30, "admin"]

    pg_where, pg_params = build_where(filters, dialect=POSTGRES_DIALECT)
    assert pg_where == (
        " WHERE \"name\" LIKE %s ESCAPE '\\'"
        ' AND "age" BETWEEN %s AND %s'
        ' AND "role" <> %s'
        ' AND "deleted_at" IS NULL'
        " AND \"bio\" = ''"
    )
    assert pg_params == [r"%a\%b\_c\\d|e%", 18, 30, "admin"]

    my_where, my_params = build_where(filters, dialect=MYSQL_DIALECT)
    assert my_where == (
        " WHERE `name` LIKE %s ESCAPE '|'"
        " AND `age` BETWEEN %s AND %s"
        " AND `role` <> %s"
        " AND `deleted_at` IS NULL"
        " AND `bio` = ''"
    )
    assert my_params == [r"%a|%b|_c\d||e%", 18, 30, "admin"]

    assert filter_condition("score", ">=4.5", dialect=POSTGRES_DIALECT) == ('"score" >= %s', [4.5])
    assert filter_condition("note", "NOT NULL", dialect=MYSQL_DIALECT) == ("`note` IS NOT NULL", [])


def test_sqlite_database_satisfies_protocol(db: Database, file_db: Database) -> None:
    assert isinstance(db, DatabaseLike)
    assert db.dialect is SQLITE_DIALECT
    assert db.capabilities == SQLITE_CAPS
    assert db.display_name == ":memory:"
    schema = db.load_schema()
    assert any(t.name == "people" for t in schema.tables)

    assert file_db.display_name == str(file_db.path)
    closed = Database()
    assert closed.display_name == ""


def test_remote_capabilities_helper() -> None:
    ro_pg = remote_caps(read_only=True, schemas=True)
    assert not ro_pg.edit_rows
    assert not ro_pg.alter_table
    assert not ro_pg.pragmas
    assert ro_pg.schemas
    assert not ro_pg.transactions

    rw_mysql = remote_caps(read_only=False, schemas=False)
    assert not rw_mysql.edit_rows
    assert not rw_mysql.schemas
    assert rw_mysql.transactions


class _FakeCursor:
    def __init__(self, columns: list[str], rows: list[tuple[Any, ...]]) -> None:
        self.description = [(c,) for c in columns]
        self.rowcount = len(rows)
        self._rows = list(rows)
        self._pos = 0

    def fetchone(self) -> tuple[Any, ...] | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[tuple[Any, ...]]:
        rows = self._rows[self._pos:]
        self._pos = len(self._rows)
        return rows

    def fetchmany(self, size: int = 100) -> list[tuple[Any, ...]]:
        batch = self._rows[self._pos:self._pos + size]
        self._pos += len(batch)
        return batch

    def close(self) -> None:
        pass


class _FakeRemoteDb:
    """Minimal non-SQLite DatabaseLike implementation to verify dialect plumbing."""

    def __init__(self, dialect: Dialect) -> None:
        self.dialect = dialect
        self.read_only = False
        self.capabilities: Capabilities = remote_caps(read_only=False, schemas=dialect.name == "postgresql")
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self._rows = [(1, "Ada", 36), (2, "Alan", 41)]

    @property
    def is_open(self) -> bool:
        return True

    @property
    def has_unsaved_changes(self) -> bool:
        return False

    @property
    def display_name(self) -> str:
        return f"{self.dialect.name}://demo"

    def execute(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = (), source: str = "app"
    ) -> CursorLike:
        tup = tuple(params) if not isinstance(params, dict) else tuple(params.values())
        self.executed.append((sql, tup))
        if "count(*)" in sql.lower():
            return _FakeCursor(["count"], [(len(self._rows),)])
        return _FakeCursor(["id", "name", "age"], self._rows)

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        return self.execute(sql, params).fetchall()

    def query_value(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = self.execute(sql, params).fetchone()
        return row[0] if row else None

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass

    def add_log_listener(self, listener: LogListener) -> None:
        pass

    def add_change_listener(self, listener: Callable[[], None]) -> None:
        pass

    def load_schema(self) -> Schema:
        cols = [
            Column(0, "id", "INTEGER", True, None, 1),
            Column(1, "name", "VARCHAR", True, None, 0),
            Column(2, "age", "INTEGER", False, None, 0),
        ]
        return Schema(tables=[SchemaObject("table", "people", "people", None, cols)])


def test_table_model_and_exporters_with_non_sqlite_dialects(tmp_path: Path) -> None:
    for dialect, q in ((POSTGRES_DIALECT, '"'), (MYSQL_DIALECT, "`")):
        fake = _FakeRemoteDb(dialect)
        assert isinstance(fake, DatabaseLike)

        model = TableModel(fake)
        model.set_table("people")
        assert not model.editable
        assert model.rowCount() == 2
        assert model.raw_value(0, 1) == "Ada"

        fake.executed.clear()
        model.set_filter(1, "Ad")
        model.search_all("36")
        model.sort(2, Qt.SortOrder.DescendingOrder)

        last_sql, last_params = fake.executed[-1]
        assert f"FROM {q}people{q}" in last_sql
        assert f"ORDER BY {q}age{q} DESC, {q}id{q} LIMIT %s OFFSET %s" in last_sql
        assert "%s" in last_sql and "?" not in last_sql
        assert last_params[-2:] == (TableModel.CHUNK_SIZE, 0)

        csv_path = tmp_path / f"people_{dialect.name}.csv"
        json_path = tmp_path / f"people_{dialect.name}.json"
        assert export_csv(fake, "people", csv_path) == 2
        assert export_json(fake, ["people"], json_path) == 2
        assert json.loads(json_path.read_text(encoding="utf-8"))[0]["name"] == "Ada"
