"""Persistent user settings (stored by Qt in the registry / an ini file)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings

MAX_RECENT_FILES = 10


class Settings:
    """Typed access to the application's settings with sensible defaults."""

    def __init__(self, settings: QSettings | None = None) -> None:
        self._qs = settings or QSettings()

    # ----------------------------------------------------------- appearance
    @property
    def language(self) -> str:
        return str(self._qs.value("appearance/language", "tr"))

    @language.setter
    def language(self, value: str) -> None:
        self._qs.setValue("appearance/language", value)
        self._qs.sync()

    @property
    def theme(self) -> str:
        """``"light"`` or ``"dark"``."""
        return str(self._qs.value("appearance/theme", "light"))

    @theme.setter
    def theme(self, value: str) -> None:
        self._qs.setValue("appearance/theme", value)

    @property
    def font_size(self) -> int:
        """Application font size in points (0 = system default)."""
        return int(self._qs.value("appearance/font_size", 0))

    @font_size.setter
    def font_size(self, value: int) -> None:
        self._qs.setValue("appearance/font_size", int(value))

    @property
    def editor_font_size(self) -> int:
        """Font size of the SQL editor in points."""
        return int(self._qs.value("editor/font_size", 11))

    @editor_font_size.setter
    def editor_font_size(self, value: int) -> None:
        self._qs.setValue("editor/font_size", int(value))

    @property
    def null_text(self) -> str:
        """Text shown for NULL values in the data grids."""
        return str(self._qs.value("data/null_text", "NULL"))

    @null_text.setter
    def null_text(self, value: str) -> None:
        self._qs.setValue("data/null_text", value)

    # ---------------------------------------------------------------- paths
    @property
    def default_directory(self) -> str:
        """Folder offered first in file dialogs."""
        return str(self._qs.value("paths/default_directory", str(Path.home())))

    @default_directory.setter
    def default_directory(self, value: str) -> None:
        self._qs.setValue("paths/default_directory", value)

    @property
    def recent_files(self) -> list[str]:
        """Recently opened database files, newest first."""
        value = self._qs.value("paths/recent_files", [])
        if isinstance(value, str):  # QSettings returns a plain string for a one-item list
            value = [value]
        return [str(v) for v in (value or [])]

    def add_recent_file(self, path: str) -> None:
        """Move ``path`` to the top of the recent files list."""
        normalized = str(Path(path).resolve())
        files = [f for f in self.recent_files if Path(f).resolve() != Path(normalized)]
        files.insert(0, normalized)
        self._qs.setValue("paths/recent_files", files[:MAX_RECENT_FILES])

    def clear_recent_files(self) -> None:
        """Forget all recent files."""
        self._qs.setValue("paths/recent_files", [])

    @property
    def recent_connections(self) -> list[str]:
        """Recently opened remote connection profile IDs, newest first."""
        value = self._qs.value("connections/recent", [])
        if isinstance(value, str):
            value = [value]
        return [str(v) for v in (value or [])]

    def add_recent_connection(self, profile_id: str) -> None:
        ids = [i for i in self.recent_connections if i != profile_id]
        ids.insert(0, profile_id)
        self._qs.setValue("connections/recent", ids[:MAX_RECENT_FILES])

    def clear_recent_connections(self) -> None:
        self._qs.setValue("connections/recent", [])

    # --------------------------------------------------------------- window
    def window_state(self) -> tuple[QByteArray | None, QByteArray | None]:
        """Saved ``(geometry, dock/toolbar state)`` of the main window."""
        return self._qs.value("window/geometry"), self._qs.value("window/state")

    def save_window_state(self, geometry: QByteArray, state: QByteArray) -> None:
        """Remember the main window's geometry and dock layout."""
        self._qs.setValue("window/geometry", geometry)
        self._qs.setValue("window/state", state)
