"""How cell values are shown in the data grids (shared by all table models)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont

MAX_DISPLAY_CHARS = 500
NULL_BRUSH = QBrush(QColor(150, 150, 150))
BLOB_BRUSH = QBrush(QColor(120, 120, 200))

_italic = QFont()
_italic.setItalic(True)


class DisplayOptions:
    """Options the user can change in the Preferences dialog."""

    null_text: str = "NULL"


def display_text(value: Any) -> str:
    """Short text for a cell: NULL marker, BLOB size or (truncated) text."""
    if value is None:
        return DisplayOptions.null_text
    if isinstance(value, bytes):
        return f"BLOB ({len(value)} bytes)"
    text = str(value)
    if len(text) > MAX_DISPLAY_CHARS:
        return text[:MAX_DISPLAY_CHARS] + "…"
    return text.replace("\n", " ⏎ ") if "\n" in text else text


def cell_data(value: Any, role: int) -> Any:
    """Answer ``QAbstractItemModel.data`` for a raw cell value."""
    if role == Qt.ItemDataRole.DisplayRole:
        return display_text(value)
    if role == Qt.ItemDataRole.EditRole:
        return "" if value is None else (value if not isinstance(value, bytes) else value.hex())
    if role == Qt.ItemDataRole.UserRole:
        return value
    if role == Qt.ItemDataRole.ForegroundRole:
        if value is None:
            return NULL_BRUSH
        if isinstance(value, bytes):
            return BLOB_BRUSH
    if role == Qt.ItemDataRole.FontRole and (value is None or isinstance(value, bytes)):
        return _italic
    if role == Qt.ItemDataRole.TextAlignmentRole and isinstance(value, (int, float)):
        return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    if role == Qt.ItemDataRole.ToolTipRole and isinstance(value, str) and len(value) > 80:
        return value[:2000]
    return None
