"""Objects shared by all parts of the user interface."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from sqlite_workbench.core.connection import DatabaseLike
from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.drivers import ConnectParams, Driver
from sqlite_workbench.core.remote import RemoteDatabase
from sqlite_workbench.core.schema import Schema
from sqlite_workbench.utils.connections import ConnectionProfile, ConnectionStore
from sqlite_workbench.utils.settings import Settings
from sqlite_workbench.ui.worker import RemoteWorker


class AppContext(QObject):
    """Holds the active connection (SQLite or remote), settings, profiles, and cached schema.

    The core layer has no Qt code, so it reports events through plain
    callbacks; this class turns them into Qt signals that widgets connect to.
    """

    state_changed = Signal()
    """A database was opened/closed or the unsaved-changes state changed."""
    connection_changed = Signal()
    """The active ``ctx.db`` backend object changed (SQLite <-> remote)."""
    schema_changed = Signal()
    """Tables, views, indexes or triggers changed (``schema`` is up to date)."""
    data_changed = Signal()
    """Rows were changed outside the Browse Data grid (e.g. by executed SQL)."""
    sql_logged = Signal(str, str)
    """``(sql, source)`` for every statement sent to the active database."""
    settings_changed = Signal()
    """Preferences were changed (theme, fonts, NULL text, ...)."""

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__()
        self.settings = settings or Settings()
        self.connections = ConnectionStore(self.settings._qs)
        self.sqlite_db = Database()
        self.remote_db = RemoteDatabase()
        self.db: DatabaseLike = self.sqlite_db
        self.active_profile: ConnectionProfile | None = None
        self.schema: Schema | None = None
        self.worker = RemoteWorker(self)
        for backend in (self.sqlite_db, self.remote_db):
            backend.add_log_listener(lambda sql, src, b=backend: b is self.db and self.sql_logged.emit(sql, src))
            backend.add_change_listener(lambda b=backend: b is self.db and self.state_changed.emit())

    @property
    def is_remote(self) -> bool:
        """True when the active connection is a remote SQL server."""
        return self.db is self.remote_db and self.remote_db.is_open

    @property
    def server_summary(self) -> str:
        """Short status-bar text describing the active remote connection."""
        if not self.is_remote:
            return ""
        try:
            ver = self.remote_db.server_version()
        except DatabaseError:
            ver = self.remote_db.dialect.name
        return f"{ver} · {self.remote_db.display_name}"

    def use_sqlite(self) -> Database:
        """Switch the active backend back to SQLite (closing any remote connection)."""
        self.worker.shutdown()
        if self.remote_db.is_open:
            self.remote_db.close()
        changed = self.db is not self.sqlite_db or self.active_profile is not None
        self.db = self.sqlite_db
        self.active_profile = None
        if changed:
            self.connection_changed.emit()
            self.state_changed.emit()
        return self.sqlite_db

    def connect_remote(
        self,
        profile: ConnectionProfile | None,
        params: ConnectParams,
        driver: Driver | None = None,
    ) -> None:
        """Close any local SQLite database and connect to a remote SQL server."""
        if self.sqlite_db.is_open:
            self.sqlite_db.close()
        self.remote_db.connect(params, driver=driver)
        self.db = self.remote_db
        self.active_profile = profile
        self.connection_changed.emit()
        self.state_changed.emit()

    def refresh_schema(self) -> None:
        """Re-read the schema and notify all widgets."""
        try:
            self.schema = self.db.load_schema() if self.db.is_open else None
        except DatabaseError:
            self.schema = None
        self.schema_changed.emit()

    def table_and_view_names(self) -> list[str]:
        """Names of all tables and views from the cached schema."""
        if self.schema is None:
            return []
        return [obj.name for obj in self.schema.tables + self.schema.views]
