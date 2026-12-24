"""Abstract driver interface and masked connection parameters for remote engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from sqlite_workbench.core.connection import CursorLike
from sqlite_workbench.core.dialects import Dialect
from sqlite_workbench.core.schema import Schema

DEFAULT_PORTS: dict[str, int] = {
    "postgresql": 5432,
    "mysql": 3306,
    "mariadb": 3306,
}


@dataclass
class ConnectParams:
    """Connection parameters for a remote SQL server.

    ``password`` is excluded from the generated ``repr`` and explicitly masked
    so credentials never leak into logs, tracebacks, or debug output.
    """

    kind: str
    host: str = "localhost"
    port: int = 5432
    database: str = ""
    user: str = ""
    password: str = field(default="", repr=False)
    ssl_mode: str = "prefer"  # disable | prefer | require | verify-full
    connect_timeout: int = 10
    statement_timeout_ms: int = 0
    read_only: bool = True
    schema: str | None = None

    def __repr__(self) -> str:
        masked = "***" if self.password else ""
        return (
            f"ConnectParams(kind={self.kind!r}, host={self.host!r}, port={self.port!r}, "
            f"database={self.database!r}, user={self.user!r}, password={masked!r}, "
            f"ssl_mode={self.ssl_mode!r}, read_only={self.read_only!r}, schema={self.schema!r})"
        )

    @property
    def display_name(self) -> str:
        """Readable ``user@host:port/database`` label without password."""
        auth = f"{self.user}@" if self.user else ""
        suffix = f"/{self.database}" if self.database else ""
        return f"{auth}{self.host}:{self.port}{suffix}"

    @classmethod
    def from_dsn(cls, dsn: str, read_only: bool = False) -> ConnectParams:
        """Parse a ``postgresql://`` or ``mysql://`` / ``mariadb://`` URL."""
        parsed = urlsplit(dsn)
        scheme = parsed.scheme.lower().split("+", 1)[0]
        if scheme in ("postgres", "postgresql"):
            kind = "postgresql"
        elif scheme in ("mysql", "mariadb"):
            kind = scheme
        else:
            raise ValueError(f"Unsupported database URL scheme: {parsed.scheme!r}")

        query = parse_qs(parsed.query)
        ssl_mode = (
            query.get("sslmode", query.get("ssl_mode", ["prefer"]))[0]
        )
        schema = query.get("schema", [None])[0]
        timeout_raw = query.get("connect_timeout", ["10"])[0]
        return cls(
            kind=kind,
            host=parsed.hostname or "localhost",
            port=parsed.port or DEFAULT_PORTS[kind],
            database=unquote(parsed.path.lstrip("/")),
            user=unquote(parsed.username or ""),
            password=unquote(parsed.password or ""),
            ssl_mode=ssl_mode,
            connect_timeout=int(timeout_raw),
            read_only=read_only,
            schema=schema,
        )


class Driver(ABC):
    """Low-level engine driver running in SQL autocommit mode.

    Transaction boundaries (``BEGIN``, ``SAVEPOINT``, ``COMMIT``, ``ROLLBACK``)
    are managed explicitly by :class:`~sqlite_workbench.core.remote.RemoteDatabase`
    so plain ``SELECT`` and catalog queries never leave idle transactions open.
    """

    dialect: Dialect
    supports_schemas: bool = False
    ddl_auto_commits: bool = False

    @property
    @abstractmethod
    def is_open(self) -> bool:
        """True while the underlying network connection is open."""

    @abstractmethod
    def connect(self, params: ConnectParams) -> None:
        """Open a connection using ``params``."""

    @abstractmethod
    def close(self) -> None:
        """Close the connection if open."""

    @abstractmethod
    def execute(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = ()
    ) -> CursorLike:
        """Execute a single SQL statement and return a DB-API cursor."""

    def begin(self, read_only: bool = False) -> None:
        """Start an explicit transaction."""
        self.execute("BEGIN READ ONLY" if read_only else "BEGIN")

    def commit(self) -> None:
        """Commit the current explicit transaction."""
        self.execute("COMMIT")

    def rollback(self) -> None:
        """Roll back the current explicit transaction."""
        self.execute("ROLLBACK")

    @abstractmethod
    def cancel(self) -> None:
        """Cancel an in-flight query from another thread (best effort)."""

    @abstractmethod
    def server_version(self) -> str:
        """Human-readable server name and version."""

    def list_schemas(self) -> list[str]:
        """Available schemas/namespaces (only meaningful when ``supports_schemas``)."""
        return []

    def estimate_row_count(self, table: str, schema: str | None = None) -> int | None:
        """Return a fast catalog estimate for ``table``, or ``None`` if unavailable."""
        return None

    def set_schema(self, schema: str) -> None:
        """Switch the active default schema/namespace."""

    @abstractmethod
    def load_schema(self, schema: str | None = None) -> Schema:
        """Introspect tables, views, columns, keys, indexes, and triggers."""
