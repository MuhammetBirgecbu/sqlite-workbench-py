"""Main application window (skeleton, filled in by later milestones)."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QMainWindow

from sqlite_workbench import APP_NAME


class MainWindow(QMainWindow):
    """Top-level window that hosts the tabs, docks, menus and toolbar."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1100, 720)
        self.setCentralWidget(QLabel("Open or create a database to get started."))

    def open_database(self, path: str) -> None:
        """Open the database file at ``path`` (implemented in a later milestone)."""
        self.statusBar().showMessage(f"Opening {path} is not implemented yet.")
