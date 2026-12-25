"""Shared database connection protocol and feature capability flags."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from sqlite_workbench.core.dialects import Dialect

if TYPE_CHECKING:
    from sqlite_workbench.core.schema import Schema

LogListener = Callable[[str, str], None]


@dataclass(frozen=True)
class Capabilities:
    """Feature flags advertised by a database connection to the UI and models."""

    edit_rows: bool = True
    alter_table: bool = True
    pragmas: bool = True
    maintenance: bool = True
    sql_dump: bool = True
    csv_import: bool = True
    backup: bool = True
    schemas: bool = False
    transactions: bool = True


SQLITE_CAPS = Capabilities(
    edit_rows=True,
    alter_table=True,
    pragmas=True,
    maintenance=True,
    sql_dump=True,
    csv_import=True,
    backup=True,
    schemas=False,
    transactions=True,
)


def remote_caps(read_only: bool = True, schemas: bool = False) -> Capabilities:
    """Capabilities for remote connections (PostgreSQL, MySQL, MariaDB)."""
    return Capabilities(
        edit_rows=False,
        alter_table=False,
        pragmas=False,
        maintenance=False,
        sql_dump=False,
        csv_import=False,
        backup=False,
        schemas=schemas,
        transactions=not read_only,
    )


@runtime_checkable
class CursorLike(Protocol):
    """Minimal DB-API 2.0 cursor surface used across the core and UI."""

    @property
    def description(self) -> Sequence[Sequence[Any]] | None: ...

    @property
    def rowcount(self) -> int: ...

    def fetchone(self) -> Any: ...

    def fetchall(self) -> list[Any]: ...

    def fetchmany(self, size: int = ...) -> list[Any]: ...

    def close(self) -> Any: ...


@runtime_checkable
class DatabaseLike(Protocol):
    """Common interface implemented by both SQLite ``Database`` and ``RemoteDatabase``."""

    dialect: Dialect
    capabilities: Capabilities
    read_only: bool

    @property
    def is_open(self) -> bool: ...

    @property
    def has_unsaved_changes(self) -> bool: ...

    @property
    def display_name(self) -> str: ...

    def execute(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = (), source: str = "app"
    ) -> CursorLike: ...

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]: ...

    def query_value(self, sql: str, params: Sequence[Any] = ()) -> Any: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def close(self) -> None: ...

    def add_log_listener(self, listener: LogListener) -> None: ...

    def add_change_listener(self, listener: Callable[[], None]) -> None: ...

    def load_schema(self) -> Schema: ...
