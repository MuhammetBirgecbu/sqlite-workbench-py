"""Registry of supported remote SQL database drivers."""

from __future__ import annotations

from sqlite_workbench.core.drivers.base import DEFAULT_PORTS, ConnectParams, Driver
from sqlite_workbench.core.drivers.mysql import MySqlDriver
from sqlite_workbench.core.drivers.postgres import PostgresDriver

DRIVERS: dict[str, type[Driver]] = {
    "postgresql": PostgresDriver,
    "mysql": MySqlDriver,
    "mariadb": MySqlDriver,
}


def create_driver(kind: str) -> Driver:
    """Instantiate a :class:`Driver` for ``kind`` (``postgresql``, ``mysql``, ``mariadb``)."""
    cls = DRIVERS.get(kind.lower())
    if cls is None:
        raise ValueError(f"Unsupported database engine: {kind!r}")
    return cls()


__all__ = [
    "ConnectParams",
    "DEFAULT_PORTS",
    "DRIVERS",
    "Driver",
    "MySqlDriver",
    "PostgresDriver",
    "create_driver",
]
