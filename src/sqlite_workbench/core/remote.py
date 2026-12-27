"""RemoteDatabase: wraps a :class:`Driver` with Write/Revert and auto-savepoint semantics."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from sqlite_workbench.core.connection import Capabilities, CursorLike, LogListener, remote_caps
from sqlite_workbench.core.database import (
    SOURCE_APP,
    DatabaseError,
    NoDatabaseError,
    PendingChangesError,
    ReadOnlyError,
)
from sqlite_workbench.core.dialects import POSTGRES_DIALECT, Dialect
from sqlite_workbench.core.drivers import ConnectParams, Driver, create_driver
from sqlite_workbench.core.schema import Schema
from sqlite_workbench.core.sqlutils import remote_words

_READ_ONLY_KEYWORDS = {"SELECT", "EXPLAIN", "VALUES", "SHOW", "DESCRIBE", "DESC"}
_BEGIN_KEYWORDS = {"BEGIN", "START"}
_COMMIT_KEYWORDS = {"COMMIT", "END"}
_ROLLBACK_KEYWORDS = {"ROLLBACK"}
_SAVEPOINT_KEYWORDS = {"SAVEPOINT", "RELEASE"}
_DDL_KEYWORDS = {"CREATE", "ALTER", "DROP", "TRUNCATE", "RENAME"}
_AUTO_SAVEPOINT = "_sw_auto_sp"
# Words that may stand between EXPLAIN and the explained statement.
_EXPLAIN_OPTIONS = {
    "ANALYZE", "ANALYSE", "VERBOSE", "COSTS", "SETTINGS", "GENERIC_PLAN", "BUFFERS", "SERIALIZE",
    "WAL", "TIMING", "SUMMARY", "MEMORY", "FORMAT", "TEXT", "XML", "JSON", "YAML", "TREE",
    "TRADITIONAL", "EXTENDED", "PARTITIONS", "TRUE", "FALSE", "ON", "OFF", "NONE", "BINARY",
}


def remote_keyword(sql: str, dialect: str) -> str:
    """First keyword of a remote statement in upper case ('' if there is none)."""
    return next(remote_words(sql, dialect), "")


def is_remote_write_sql(sql: str, dialect: str = "postgresql") -> bool:
    """Return True if ``sql`` may modify data or schema on a remote SQL server.

    A SELECT that calls a function with side effects cannot be recognized by its text.
    """
    keyword = remote_keyword(sql, dialect)
    if keyword in ("SELECT", "WITH", "EXPLAIN"):
        return _query_writes(list(remote_words(sql, dialect)), dialect)
    if not keyword or keyword in _READ_ONLY_KEYWORDS:
        return False
    if keyword in (_BEGIN_KEYWORDS | _COMMIT_KEYWORDS | _ROLLBACK_KEYWORDS | _SAVEPOINT_KEYWORDS):
        return False
    return keyword != "SET"


def _query_writes(words: list[str], dialect: str) -> bool:
    """Decide for statements that usually only read (SELECT, WITH, EXPLAIN)."""
    if words[0] == "EXPLAIN":
        # Plain EXPLAIN only plans; EXPLAIN ANALYZE really runs the statement.
        start = 1
        while start < len(words) and words[start] in _EXPLAIN_OPTIONS:
            start += 1
        analyzed = bool({"ANALYZE", "ANALYSE"} & set(words[1:start]))
        return analyzed and start < len(words) and _query_writes(words[start:], dialect)
    if words[0] not in ("SELECT", "WITH"):
        return words[0] not in _READ_ONLY_KEYWORDS
    # PostgreSQL's SELECT INTO creates a table; MySQL's fills variables or writes a file.
    writing = {"OUTFILE", "DUMPFILE"} if dialect == "mysql" else {"INTO"}
    if words[0] == "WITH":
        writing |= {"INSERT", "UPDATE", "DELETE", "MERGE"}
    return bool(writing & set(words))


class RemoteDatabase:
    """Implements :class:`~sqlite_workbench.core.connection.DatabaseLike` for remote servers."""

    def __init__(self, driver: Driver | None = None) -> None:
        self._driver: Driver | None = driver
        self.params: ConnectParams | None = None
        self.read_only: bool = True
        self.dialect: Dialect = driver.dialect if driver is not None else POSTGRES_DIALECT
        self.capabilities: Capabilities = remote_caps(
            read_only=True,
            schemas=driver.supports_schemas if driver is not None else False,
        )
        self.current_schema: str | None = None
        self._in_transaction: bool = False
        self._server_version: str | None = None
        self._log_listeners: list[LogListener] = []
        self._change_listeners: list[Callable[[], None]] = []

    # ------------------------------------------------------------ connection
    @property
    def is_open(self) -> bool:
        return self._driver is not None and self._driver.is_open

    @property
    def driver(self) -> Driver:
        if self._driver is None or not self._driver.is_open:
            raise NoDatabaseError("No remote database is connected.")
        return self._driver

    @property
    def display_name(self) -> str:
        if not self.is_open or self.params is None:
            return ""
        return self.params.display_name

    @property
    def has_unsaved_changes(self) -> bool:
        return self.is_open and self._in_transaction

    @staticmethod
    def open_driver(params: ConnectParams, driver: Driver | None = None) -> tuple[Driver, str]:
        """Connect a driver and return it with the server version (safe on any thread)."""
        drv = driver or create_driver(params.kind)
        try:
            drv.connect(params)
            return drv, drv.server_version()
        except Exception as exc:
            try:
                drv.close()
            except Exception:
                pass
            raise DatabaseError(f"Could not connect to {params.display_name}: {exc}") from exc

    def connect(self, params: ConnectParams, driver: Driver | None = None) -> None:
        """Open a remote connection. An existing one is closed only if this succeeds."""
        self.attach(*self.open_driver(params, driver), params)

    def attach(self, drv: Driver, version: str, params: ConnectParams) -> None:
        """Use a driver connected by :meth:`open_driver` as the active connection."""
        self.close()
        self._driver = drv
        self._server_version = version
        self.params = params
        self.read_only = params.read_only
        self.dialect = drv.dialect
        self.capabilities = remote_caps(read_only=params.read_only, schemas=drv.supports_schemas)
        self.current_schema = (params.schema or "public") if drv.supports_schemas else None
        self._in_transaction = False
        self._notify_change()

    def close(self, discard_changes: bool = True) -> None:
        if self._driver is None:
            return
        try:
            if self._driver.is_open and self._in_transaction and discard_changes:
                try:
                    self._driver.rollback()
                except Exception:
                    pass
        finally:
            try:
                self._driver.close()
            finally:
                self._driver = None
                self.params = None
                self._server_version = None
                self._in_transaction = False
                self.current_schema = None
                self._notify_change()

    # ------------------------------------------------------------- listeners
    def add_log_listener(self, listener: LogListener) -> None:
        self._log_listeners.append(listener)

    def add_change_listener(self, listener: Callable[[], None]) -> None:
        self._change_listeners.append(listener)

    def _log(self, sql: str, source: str) -> None:
        for listener in self._log_listeners:
            listener(sql, source)

    def _notify_change(self) -> None:
        for listener in self._change_listeners:
            listener()

    # ----------------------------------------------------------- transactions
    def begin(self) -> None:
        if self.read_only:
            raise ReadOnlyError("The connection is opened in read-only mode.")
        if not self._in_transaction:
            self._log("BEGIN", SOURCE_APP)
            try:
                self.driver.begin(read_only=False)
            except Exception as exc:
                raise DatabaseError(str(exc)) from exc
            self._in_transaction = True
            self._notify_change()

    def commit(self) -> None:
        if self._in_transaction:
            self._log("COMMIT", SOURCE_APP)
            try:
                self.driver.commit()
            except Exception as exc:
                raise DatabaseError(str(exc)) from exc
            self._in_transaction = False
            self._notify_change()

    def rollback(self) -> None:
        if self._in_transaction:
            self._log("ROLLBACK", SOURCE_APP)
            try:
                self.driver.rollback()
            except Exception as exc:
                raise DatabaseError(str(exc)) from exc
            self._in_transaction = False
            self._notify_change()

    def cancel(self) -> None:
        """Cancel an in-flight query on the remote server."""
        if self._driver is not None:
            self._driver.cancel()

    # --------------------------------------------------------------- schemas
    def server_version(self) -> str:
        """Server name and version, asked once per connection.

        The status bar shows it after every change, which must never wait for a query.
        """
        if self._server_version is None:
            try:
                self._server_version = self.driver.server_version()
            except Exception as exc:
                raise DatabaseError(str(exc)) from exc
        return self._server_version

    def list_schemas(self) -> list[str]:
        try:
            return self.driver.list_schemas()
        except Exception as exc:
            raise DatabaseError(str(exc)) from exc

    def set_schema(self, schema: str) -> None:
        if self._in_transaction:
            raise PendingChangesError("Write or revert pending changes before switching schema.")
        try:
            self.driver.set_schema(schema)
        except Exception as exc:
            raise DatabaseError(str(exc)) from exc
        self.current_schema = schema
        self._notify_change()

    def load_schema(self) -> Schema:
        try:
            return self.driver.load_schema(self.current_schema)
        except Exception as exc:
            raise DatabaseError(str(exc)) from exc

    def estimate_row_count(self, table: str) -> int | None:
        """Return a fast catalog row-count estimate when supported by the server."""
        try:
            return self.driver.estimate_row_count(table, self.current_schema)
        except Exception:
            return None

    # -------------------------------------------------------------- execution
    def execute(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = (), source: str = SOURCE_APP
    ) -> CursorLike:
        drv = self.driver
        keyword = remote_keyword(sql, self.dialect.name)
        was_open = self._in_transaction
        is_write = is_remote_write_sql(sql, self.dialect.name)

        if self.read_only and (is_write or keyword in (_BEGIN_KEYWORDS | _COMMIT_KEYWORDS)):
            raise ReadOnlyError("The connection is opened in read-only mode.")

        if keyword in _BEGIN_KEYWORDS:
            self._log(sql, source)
            try:
                cursor = drv.execute(sql, params)
            except Exception as exc:
                raise DatabaseError(str(exc)) from exc
            if not self._in_transaction:
                self._in_transaction = True
                self._notify_change()
            return cursor

        if keyword in _COMMIT_KEYWORDS:
            self._log(sql, source)
            try:
                cursor = drv.execute(sql, params)
            except Exception as exc:
                raise DatabaseError(str(exc)) from exc
            if self._in_transaction:
                self._in_transaction = False
                self._notify_change()
            return cursor

        if keyword in _ROLLBACK_KEYWORDS:
            self._log(sql, source)
            is_to_savepoint = "TO" in remote_words(sql, self.dialect.name)
            try:
                cursor = drv.execute(sql, params)
            except Exception as exc:
                raise DatabaseError(str(exc)) from exc
            if self._in_transaction and not is_to_savepoint:
                self._in_transaction = False
                self._notify_change()
            return cursor

        if is_write and not self._in_transaction:
            self.begin()

        # Protect already-open transactions (especially PostgreSQL, which aborts the
        # entire transaction on any statement error) using an automatic savepoint.
        use_savepoint = self._in_transaction and was_open and keyword not in _SAVEPOINT_KEYWORDS
        if use_savepoint and not (drv.ddl_auto_commits and keyword in _DDL_KEYWORDS):
            drv.execute(f"SAVEPOINT {_AUTO_SAVEPOINT}")
        else:
            use_savepoint = False

        self._log(sql, source)
        try:
            cursor = drv.execute(sql, params)
        except Exception as exc:
            if use_savepoint:
                try:
                    drv.execute(f"ROLLBACK TO SAVEPOINT {_AUTO_SAVEPOINT}")
                    drv.execute(f"RELEASE SAVEPOINT {_AUTO_SAVEPOINT}")
                except Exception:
                    pass
            elif not was_open and self._in_transaction:
                try:
                    drv.rollback()
                except Exception:
                    pass
                self._in_transaction = False
                self._notify_change()
            raise DatabaseError(str(exc)) from exc

        if use_savepoint:
            try:
                drv.execute(f"RELEASE SAVEPOINT {_AUTO_SAVEPOINT}")
            except Exception:
                pass

        # MySQL/MariaDB implicitly commit open transactions whenever DDL succeeds.
        if drv.ddl_auto_commits and keyword in _DDL_KEYWORDS and self._in_transaction:
            self._in_transaction = False
            self._notify_change()

        return cursor

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        return [tuple(r) for r in self.execute(sql, params).fetchall()]

    def query_value(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = self.execute(sql, params).fetchone()
        return row[0] if row else None
