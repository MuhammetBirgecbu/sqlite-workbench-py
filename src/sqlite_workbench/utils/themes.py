"""Apply the light or dark theme (Fusion style + palette + a .qss stylesheet)."""

from __future__ import annotations

from importlib import resources

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

THEMES = ("light", "dark")


def _dark_palette() -> QPalette:
    palette = QPalette()
    base, window, text = QColor(30, 30, 30), QColor(45, 45, 48), QColor(220, 220, 220)
    roles = {
        QPalette.ColorRole.Window: window,
        QPalette.ColorRole.WindowText: text,
        QPalette.ColorRole.Base: base,
        QPalette.ColorRole.AlternateBase: QColor(38, 38, 40),
        QPalette.ColorRole.ToolTipBase: window,
        QPalette.ColorRole.ToolTipText: text,
        QPalette.ColorRole.Text: text,
        QPalette.ColorRole.Button: window,
        QPalette.ColorRole.ButtonText: text,
        QPalette.ColorRole.BrightText: QColor(255, 80, 80),
        QPalette.ColorRole.Link: QColor(90, 160, 255),
        QPalette.ColorRole.Highlight: QColor(38, 79, 120),
        QPalette.ColorRole.HighlightedText: QColor(255, 255, 255),
        QPalette.ColorRole.PlaceholderText: QColor(130, 130, 130),
    }
    for role, color in roles.items():
        palette.setColor(role, color)
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(120, 120, 120))
    return palette


def load_stylesheet(theme: str) -> str:
    """Read ``resources/<theme>.qss`` from the installed package."""
    package = resources.files("sqlite_workbench") / "resources" / f"{theme}.qss"
    try:
        return package.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def apply_theme(app: QApplication, theme: str, font_size: int = 0) -> None:
    """Switch the whole application to ``theme`` and an optional font size."""
    theme = theme if theme in THEMES else "light"
    app.setStyle("Fusion")
    palette = _dark_palette() if theme == "dark" else app.style().standardPalette()
    app.setPalette(palette)
    app.setStyleSheet(load_stylesheet(theme))
    font = QFont(app.font())
    if font_size > 0:
        font.setPointSize(font_size)
    else:
        font.setPointSize(QFont().pointSize())
    app.setFont(font)
