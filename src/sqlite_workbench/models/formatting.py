"""How cell values are shown in the data grids (shared by all table models)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
import json
from typing import Any
from uuid import UUID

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


def as_bytes(value: Any) -> bytes | None:
    """Return ``bytes`` for binary values (``bytes``, ``bytearray``, ``memoryview``), else None."""
    if isinstance(value, bytes):
        return value
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    return None


def is_numeric_value(value: Any) -> bool:
    """True for int, float, and Decimal, excluding bool."""
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def format_scalar_text(value: Any) -> str:
    """Convert a non-NULL, non-binary scalar or JSON container to un-truncated text."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (Decimal, UUID, timedelta)):
        return str(value)
    return str(value)


def display_text(value: Any) -> str:
    """Short text for a cell: NULL marker, BLOB size or (truncated) text."""
    if value is None:
        return DisplayOptions.null_text
    raw = as_bytes(value)
    if raw is not None:
        return f"BLOB ({len(raw)} bytes)"
    text = format_scalar_text(value)
    if len(text) > MAX_DISPLAY_CHARS:
        return text[:MAX_DISPLAY_CHARS] + "…"
    return text.replace("\n", " ⏎ ") if "\n" in text else text


def cell_data(value: Any, role: int) -> Any:
    """Answer ``QAbstractItemModel.data`` for a raw cell value."""
    raw = as_bytes(value)
    is_blob = raw is not None
    if role == Qt.ItemDataRole.DisplayRole:
        return display_text(value)
    if role == Qt.ItemDataRole.EditRole:
        if value is None:
            return ""
        if raw is not None:
            return raw.hex()
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        return format_scalar_text(value)
    if role == Qt.ItemDataRole.UserRole:
        return raw if raw is not None else value
    if role == Qt.ItemDataRole.ForegroundRole:
        if value is None:
            return NULL_BRUSH
        if is_blob:
            return BLOB_BRUSH
    if role == Qt.ItemDataRole.FontRole and (value is None or is_blob):
        return _italic
    if role == Qt.ItemDataRole.TextAlignmentRole and is_numeric_value(value):
        return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    if role == Qt.ItemDataRole.ToolTipRole and not is_blob and value is not None:
        text = value if isinstance(value, str) else format_scalar_text(value)
        if len(text) > 80:
            return text[:2000]
    return None
