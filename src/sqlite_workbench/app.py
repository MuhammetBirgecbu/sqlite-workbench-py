"""Application entry point: creates the QApplication and shows the main window."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from sqlite_workbench import APP_NAME, ORG_NAME, __version__


def main(argv: list[str] | None = None) -> int:
    """Start the GUI. An optional database path may be passed on the command line."""
    argv = list(sys.argv if argv is None else argv)
    if sys.platform == "win32":
        from ctypes import windll
        windll.shell32.SetCurrentProcessExplicitAppUserModelID("SQLiteWorkbench.Desktop")
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    app.setApplicationVersion(__version__)

    # Imported here so that tools can import this module without loading the whole UI.
    from sqlite_workbench.utils.i18n import configure
    configure(app)
    from sqlite_workbench.ui.main_window import MainWindow
    from sqlite_workbench.utils.settings import Settings
    from sqlite_workbench.utils.themes import apply_theme

    settings = Settings()
    apply_theme(app, settings.theme, settings.font_size)
    window = MainWindow(settings)
    window.show()
    if len(argv) > 1:
        window.open_database(argv[1])
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
