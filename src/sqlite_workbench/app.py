"""Application entry point: creates the QApplication and shows the main window."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from sqlite_workbench import APP_NAME, ORG_NAME, __version__


def main(argv: list[str] | None = None) -> int:
    """Start the GUI. An optional database path may be passed on the command line."""
    argv = list(sys.argv if argv is None else argv)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    app.setApplicationVersion(__version__)

    # Imported here so that ``--help``-style tooling can import this module cheaply.
    from sqlite_workbench.ui.main_window import MainWindow

    window = MainWindow()
    window.show()
    if len(argv) > 1:
        window.open_database(argv[1])
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
