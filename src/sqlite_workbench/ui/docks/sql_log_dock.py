"""The "SQL Log" dock: statements sent to SQLite by the user or by the application."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core.database import SOURCE_APP, SOURCE_USER
from sqlite_workbench.ui.context import AppContext

MAX_ENTRIES = 5000


class SqlLogDock(QDockWidget):
    """Keeps two logs and shows the one chosen in "Submitted by"."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(ui_text("SQL Log"), parent)
        self.setObjectName("SqlLogDock")
        self._logs: dict[str, list[str]] = {SOURCE_USER: [], SOURCE_APP: []}
        self.source_combo = QComboBox()
        self.source_combo.addItem(ui_text("User"), SOURCE_USER)
        self.source_combo.addItem(ui_text("Application"), SOURCE_APP)
        self.source_combo.currentIndexChanged.connect(self._show_current)
        clear = QPushButton(ui_text("Clear"))
        clear.clicked.connect(self.clear)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(MAX_ENTRIES * 3)

        top = QHBoxLayout()
        top.addWidget(QLabel(ui_text("Submitted by:")))
        top.addWidget(self.source_combo)
        top.addStretch()
        top.addWidget(clear)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(top)
        layout.addWidget(self.text)
        self.setWidget(container)
        ctx.sql_logged.connect(self.add_entry)

    def add_entry(self, sql: str, source: str) -> None:
        """Store one statement and show it if its log is selected."""
        entries = self._logs.setdefault(source, [])
        entry = sql.strip()
        if not entry.endswith(";"):
            entry += ";"
        entries.append(entry)
        if len(entries) > MAX_ENTRIES:
            del entries[: len(entries) - MAX_ENTRIES]
        if self.source_combo.currentData() == source:
            self.text.appendPlainText(entry)

    def _show_current(self) -> None:
        self.text.setPlainText("\n".join(self._logs.get(self.source_combo.currentData(), [])))
        self.text.verticalScrollBar().setValue(self.text.verticalScrollBar().maximum())

    def clear(self) -> None:
        """Empty the log that is currently shown."""
        self._logs[self.source_combo.currentData()] = []
        self.text.clear()
