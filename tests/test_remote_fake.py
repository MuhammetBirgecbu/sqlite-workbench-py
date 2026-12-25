"""Unit tests for ConnectParams, driver registry, and RemoteDatabase with a fake Driver."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from sqlite_workbench.core.connection import CursorLike, DatabaseLike
from sqlite_workbench.core.database import DatabaseError, PendingChangesError, ReadOnlyError
from sqlite_workbench.core.dialects import MYSQL_DIALECT, POSTGRES_DIALECT, Dialect
from sqlite_workbench.core.drivers import (
    ConnectParams,
    Driver,
    MySqlDriver,
    PostgresDriver,
    create_driver,
)
from sqlite_workbench.core.executor import execute_script
from sqlite_workbench.core.remote import RemoteDatabase
from sqlite_workbench.core.schema import Column, ForeignKey, Schema, SchemaObject


class _FakeCursor:
    def __init__(self, columns: list[str] | None = None, rows: list[tuple[Any, ...]] | None = None, rowcount: int = -1) -> None:
        self.description = [(c,) for c in columns] if columns is not None else None
        self._rows = list(rows or [])
        self.rowcount = len(self._rows) if columns is not None and rowcount == -1 else rowcount
        self._pos = 0

    def fetchone(self) -> tuple[Any, ...] | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[tuple[Any, ...]]:
        rest = self._rows[self._pos:]
        self._pos = len(self._rows)
        return rest

    def fetchmany(self, size: int = 100) -> list[tuple[Any, ...]]:
        batch = self._rows[self._pos:self._pos + size]
        self._pos += len(batch)
        return batch

    def close(self) -> None:
        pass


class FakeDriver(Driver):
    """In-memory fake SQL driver simulating PostgreSQL (aborts tx on error) or MySQL (DDL autocommit)."""

    def __init__(self, dialect: Dialect = POSTGRES_DIALECT, supports_schemas: bool = True, ddl_auto_commits: bool = False) -> None:
        self.dialect = dialect
        self.supports_schemas = supports_schemas
        self.ddl_auto_commits = ddl_auto_commits
        self._open = False
        self.history: list[str] = []
        self.active_schema = "public"
        self.tx_aborted = False
        self.items: list[str] = []
        self._committed_items: list[str] = []
        self._savepoints: dict[str, list[str]] = {}
        self.cancelled = False

    @property
    def is_open(self) -> bool:
        return self._open

    def connect(self, params: ConnectParams) -> None:
        if params.host == "unreachable.invalid":
            raise RuntimeError("connection timed out")
        self._open = True
        self.active_schema = params.schema or "public"

    def close(self) -> None:
        self._open = False

    def begin(self, read_only: bool = False) -> None:
        self.history.append("BEGIN READ ONLY" if read_only else "BEGIN")
        self.tx_aborted = False
        self._committed_items = list(self.items)

    def commit(self) -> None:
        self.history.append("COMMIT")
        self.tx_aborted = False
        self._committed_items = list(self.items)
        self._savepoints.clear()

    def rollback(self) -> None:
        self.history.append("ROLLBACK")
        self.tx_aborted = False
        self.items = list(self._committed_items)
        self._savepoints.clear()

    def cancel(self) -> None:
        self.cancelled = True

    def server_version(self) -> str:
        return "FakeSQL 16.0"

    def list_schemas(self) -> list[str]:
        return ["public", "analytics"] if self.supports_schemas else []

    def set_schema(self, schema: str) -> None:
        self.active_schema = schema
        self.history.append(f"SET_SCHEMA:{schema}")

    def load_schema(self, schema: str | None = None) -> Schema:
        cols = [
            Column(0, "id", "integer", True, None, 1),
            Column(1, "author_id", "integer", True, None, 0),
        ]
        fk = ForeignKey("authors", ["author_id"], ["id"], "NO ACTION", "CASCADE")
        return Schema(tables=[SchemaObject("table", "books", "books", None, cols, [fk])])

    def execute(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> CursorLike:
        self.history.append(sql)
        upper = sql.strip().upper()
        if upper.startswith("SAVEPOINT "):
            name = sql.strip().split()[1]
            self._savepoints[name] = list(self.items)
            return _FakeCursor(rowcount=0)
        if upper.startswith("ROLLBACK TO SAVEPOINT "):
            name = sql.strip().split()[3]
            self.items = list(self._savepoints[name])
            self.tx_aborted = False
            return _FakeCursor(rowcount=0)
        if upper.startswith("RELEASE SAVEPOINT "):
            name = sql.strip().split()[2]
            self._savepoints.pop(name, None)
            return _FakeCursor(rowcount=0)

        if self.tx_aborted:
            raise RuntimeError("current transaction is aborted, commands ignored until end of transaction block")

        if "FAIL" in upper:
            if not self.ddl_auto_commits:
                self.tx_aborted = True
            raise RuntimeError("simulated syntax or constraint error")

        if upper.startswith("INSERT"):
            val = str(params[0]) if params else sql
            self.items.append(val)
            return _FakeCursor(rowcount=1)
        if upper.startswith("CREATE") and self.ddl_auto_commits:
            self._committed_items = list(self.items)
            return _FakeCursor(rowcount=0)
        if upper.startswith("SELECT"):
            return _FakeCursor(["item"], [(x,) for x in self.items])
        return _FakeCursor(rowcount=0)


def test_connect_params_masks_password_and_parses_dsn() -> None:
    params = ConnectParams.from_dsn("postgresql://alice:TopSecret!@db.example.com:5433/warehouse?sslmode=require&schema=sales")
    assert params.kind == "postgresql"
    assert params.host == "db.example.com"
    assert params.port == 5433
    assert params.database == "warehouse"
    assert params.user == "alice"
    assert params.password == "TopSecret!"
    assert params.ssl_mode == "require"
    assert params.schema == "sales"
    assert "TopSecret!" not in repr(params)
    assert "TopSecret!" not in str(params)
    assert "TopSecret!" not in params.display_name
    assert params.display_name == "alice@db.example.com:5433/warehouse"

    mysql_params = ConnectParams.from_dsn("mariadb://bob:pw@127.0.0.1/shop", read_only=True)
    assert mysql_params.kind == "mariadb"
    assert mysql_params.port == 3306
    assert mysql_params.read_only is True


def test_driver_registry_instantiates_real_drivers() -> None:
    assert isinstance(create_driver("postgresql"), PostgresDriver)
    assert isinstance(create_driver("mysql"), MySqlDriver)
    assert isinstance(create_driver("mariadb"), MySqlDriver)
    with pytest.raises(ValueError):
        create_driver("oracle")


def test_remote_database_read_only_blocks_writes() -> None:
    drv = FakeDriver()
    rdb = RemoteDatabase()
    rdb.connect(ConnectParams(kind="postgresql", database="shop", user="u", read_only=True), driver=drv)
    assert isinstance(rdb, DatabaseLike)
    assert not rdb.capabilities.transactions
    assert rdb.query("SELECT 1") == []
    assert not rdb.has_unsaved_changes

    with pytest.raises(ReadOnlyError):
        rdb.execute("INSERT INTO items VALUES ('x')")
    assert not rdb.has_unsaved_changes


def test_postgres_auto_savepoint_preserves_earlier_changes_and_avoids_phantom_tx() -> None:
    drv = FakeDriver(dialect=POSTGRES_DIALECT, supports_schemas=True, ddl_auto_commits=False)
    rdb = RemoteDatabase()
    rdb.connect(ConnectParams(kind="postgresql", database="shop", user="u", read_only=False), driver=drv)

    # 1. Error on the very first statement must NOT leave a phantom dirty transaction
    with pytest.raises(DatabaseError):
        rdb.execute("INSERT FAIL")
    assert not rdb.has_unsaved_changes

    # 2. Successful write opens transaction; subsequent failing statement rolls back ONLY itself
    rdb.execute("INSERT INTO t VALUES (%s)", ("first",))
    assert rdb.has_unsaved_changes

    results = list(execute_script(rdb, "INSERT INTO t VALUES ('second'); SELECT FAIL;"))
    assert results[0].ok
    assert not results[1].ok

    # Transaction is still alive and healthy (not aborted!), containing 'first' and 'second'
    assert rdb.has_unsaved_changes
    assert len(rdb.query("SELECT * FROM t")) == 2

    rdb.rollback()
    assert not rdb.has_unsaved_changes
    assert rdb.query("SELECT * FROM t") == []


def test_mysql_ddl_implicit_commit_clears_dirty_flag() -> None:
    drv = FakeDriver(dialect=MYSQL_DIALECT, supports_schemas=False, ddl_auto_commits=True)
    rdb = RemoteDatabase()
    rdb.connect(ConnectParams(kind="mysql", database="shop", user="u", read_only=False), driver=drv)

    rdb.execute("INSERT INTO t VALUES (%s)", ("row1",))
    assert rdb.has_unsaved_changes

    # Running DDL on MySQL implicitly commits on the server, so dirty flag must reset
    rdb.execute("CREATE TABLE t2 (id INT)")
    assert not rdb.has_unsaved_changes


def test_remote_schema_switching_and_pending_changes_guard() -> None:
    drv = FakeDriver(dialect=POSTGRES_DIALECT, supports_schemas=True)
    rdb = RemoteDatabase()
    rdb.connect(ConnectParams(kind="postgresql", database="shop", user="u", read_only=False), driver=drv)

    assert rdb.current_schema == "public"
    assert rdb.list_schemas() == ["public", "analytics"]
    rdb.set_schema("analytics")
    assert rdb.current_schema == "analytics"

    rdb.execute("INSERT INTO t VALUES (%s)", ("pending",))
    with pytest.raises(PendingChangesError):
        rdb.set_schema("public")
    rdb.rollback()
    rdb.set_schema("public")
    assert rdb.current_schema == "public"
