"""Apply the light or dark theme (Fusion style + palette + a .qss stylesheet)."""

from __future__ import annotations

from importlib import resources

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

THEMES = ("light", "dark")


def _dark_palette() -> QPalette:
    palette = QPalette()
    base, window, text = QColor("#131f2e"), QColor("#182536"), QColor("#e3ecf6")
    roles = {
        QPalette.ColorRole.Window: window,
        QPalette.ColorRole.WindowText: text,
        QPalette.ColorRole.Base: base,
        QPalette.ColorRole.AlternateBase: QColor("#182536"),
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


def _light_palette() -> QPalette:
    palette = QPalette()
    for role, color in {
        "Window": "#f2f6fb", "WindowText": "#182c44", "Text": "#182c44",
        "Button": "#ffffff", "ButtonText": "#172d46", "Base": "#ffffff",
        "AlternateBase": "#f3f7fc", "PlaceholderText": "#596b7f",
        "Highlight": "#106e77", "HighlightedText": "#ffffff",
        "ToolTipBase": "#ffffff", "ToolTipText": "#182c44",
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#8493a6"))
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
    palette = _dark_palette() if theme == "dark" else _light_palette()
    app.setPalette(palette)
    app.setStyleSheet(load_stylesheet(theme))
    font = QFont(app.font())
    if font_size > 0:
        font.setPointSize(font_size)
    else:
        font.setPointSize(10)
    app.setFont(font)
