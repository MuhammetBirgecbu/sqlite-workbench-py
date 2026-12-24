"""Read-only model for the result grid of the Execute SQL tab."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt

from sqlite_workbench.models.formatting import as_bytes, cell_data, format_scalar_text, is_numeric_value

Index = QModelIndex | QPersistentModelIndex


class ResultModel(QAbstractTableModel):
    """Shows a fixed list of rows (the result of a query)."""

    def __init__(self, columns: list[str] | None = None, rows: list[tuple[Any, ...]] | None = None) -> None:
        super().__init__()
        self._columns = columns or []
        self._rows = rows or []

    def set_result(self, columns: list[str], rows: list[tuple[Any, ...]]) -> None:
        """Replace the shown result."""
        self.beginResetModel()
        self._columns, self._rows = columns, rows
        self.endResetModel()

    @property
    def columns(self) -> list[str]:
        """Column names of the result."""
        return self._columns

    def column_values(self, column: int) -> list[Any]:
        """All values of one column (used by the plot dock)."""
        return [row[column] for row in self._rows]

    def raw_value(self, row: int, column: int) -> Any:
        """The unformatted value of a cell."""
        return self._rows[row][column]

    def rowCount(self, parent: Index = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: Index = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._columns)

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        return cell_data(self._rows[index.row()][index.column()], role)

    def headerData(self, section: int, orientation: Qt.Orientation,  # noqa: N802
                   role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return self._columns[section] if section < len(self._columns) else None
        return section + 1

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        """Sort in memory; NULLs first, numbers before text, like SQLite does."""
        if not 0 <= column < len(self._columns):
            return  # -1 = keep the order the query returned

        def key(row: tuple[Any, ...]) -> tuple[int, Any]:
            value = row[column]
            if value is None:
                return (0, 0)
            if isinstance(value, bool):
                return (1, int(value))
            if is_numeric_value(value):
                return (1, value)
            raw = as_bytes(value)
            if raw is not None:
                return (3, raw)
            return (2, value if isinstance(value, str) else format_scalar_text(value))

        self.layoutAboutToBeChanged.emit()
        self._rows.sort(key=key, reverse=order == Qt.SortOrder.DescendingOrder)
        self.layoutChanged.emit()
