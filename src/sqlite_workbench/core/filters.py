"""Turn the text typed in the Browse Data filter row into SQL ``WHERE`` conditions.

Supported filter syntax (same idea as the original application):

========== =================================
``abc``     column contains ``abc`` (LIKE)
``=abc``    column equals ``abc``
``<>abc``   column differs from ``abc`` (``!=`` works too)
``>5``      greater than (also ``<``, ``>=``, ``<=``)
``5~10``    between 5 and 10 (inclusive)
``NULL``    column is NULL (``NOT NULL`` for the opposite)
``''``      column is an empty string
========== =================================
"""

from __future__ import annotations

from typing import Any

from sqlite_workbench.core.sqlutils import quote_identifier

_OPERATORS = ("<>", "!=", ">=", "<=", "=", ">", "<")


def _number_or_text(value: str) -> Any:
    """Convert numeric text to int/float so comparisons work numerically."""
    try:
        return int(value)
    except ValueError:
        try:
            return float(value)
        except ValueError:
            return value


def filter_condition(column: str, text: str) -> tuple[str, list[Any]] | None:
    """Build ``(sql, params)`` for one column filter, or None for an empty filter."""
    text = text.strip()
    if not text:
        return None
    col = quote_identifier(column)
    upper = text.upper()
    if upper == "NULL":
        return f"{col} IS NULL", []
    if upper == "NOT NULL":
        return f"{col} IS NOT NULL", []
    if text == "''":
        return f"{col} = ''", []
    for op in _OPERATORS:
        if text.startswith(op) and len(text) > len(op):
            value = text[len(op):].strip()
            sql_op = "<>" if op == "!=" else op
            return f"{col} {sql_op} ?", [_number_or_text(value)]
    if "~" in text:
        low, _, high = text.partition("~")
        if low.strip() and high.strip():
            return f"{col} BETWEEN ? AND ?", [_number_or_text(low.strip()), _number_or_text(high.strip())]
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"{col} LIKE ? ESCAPE '\\'", [f"%{escaped}%"]


def build_where(filters: dict[str, str]) -> tuple[str, list[Any]]:
    """Combine all column filters with AND. Returns ``("", [])`` when nothing is filtered."""
    parts: list[str] = []
    params: list[Any] = []
    for column, text in filters.items():
        condition = filter_condition(column, text)
        if condition:
            parts.append(condition[0])
            params.extend(condition[1])
    if not parts:
        return "", []
    return " WHERE " + " AND ".join(parts), params
