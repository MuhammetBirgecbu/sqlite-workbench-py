"""Objects shared by all parts of the user interface."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.schema import Schema, load_schema
from sqlite_workbench.utils.settings import Settings


class AppContext(QObject):
    """Holds the open :class:`Database`, the settings and the cached schema.

    The core layer has no Qt code, so it reports events through plain
    callbacks; this class turns them into Qt signals that widgets connect to.
    """

    state_changed = Signal()
    """A database was opened/closed or the unsaved-changes state changed."""
    schema_changed = Signal()
    """Tables, views, indexes or triggers changed (``schema`` is up to date)."""
    data_changed = Signal()
    """Rows were changed outside the Browse Data grid (e.g. by executed SQL)."""
    sql_logged = Signal(str, str)
    """``(sql, source)`` for every statement sent to SQLite."""
    settings_changed = Signal()
    """Preferences were changed (theme, fonts, NULL text, ...)."""

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__()
        self.db = Database()
        self.settings = settings or Settings()
        self.schema: Schema | None = None
        self.db.add_log_listener(self.sql_logged.emit)
        self.db.add_change_listener(self.state_changed.emit)

    def refresh_schema(self) -> None:
        """Re-read the schema and notify all widgets."""
        try:
            self.schema = load_schema(self.db) if self.db.is_open else None
        except DatabaseError:
            self.schema = None
        self.schema_changed.emit()

    def table_and_view_names(self) -> list[str]:
        """Names of all tables and views from the cached schema."""
        if self.schema is None:
            return []
        return [obj.name for obj in self.schema.tables + self.schema.views]
