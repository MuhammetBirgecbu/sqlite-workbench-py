"""Editable, lazily loaded model for the Browse Data tab.

Only :attr:`TableModel.CHUNK_SIZE` rows are read at a time. Qt asks for more
through ``canFetchMore``/``fetchMore`` when the user scrolls down, so even
tables with millions of rows open instantly.

Every row is identified by its key: the ``rowid`` for normal tables, or the
primary key columns for ``WITHOUT ROWID`` tables. Views are read-only.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt, Signal

from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.filters import build_where
from sqlite_workbench.core.schema import (
    Column,
    has_rowid,
    object_type,
    primary_key_columns,
    table_columns,
)
from sqlite_workbench.core.sqlutils import quote_identifier
from sqlite_workbench.models.formatting import cell_data

Index = QModelIndex | QPersistentModelIndex


class TableModel(QAbstractTableModel):
    """Shows one table or view of the database."""

    CHUNK_SIZE = 1000

    modified = Signal()
    """Emitted after the model changed data in the database."""
    error = Signal(str)
    """Emitted with a message when a database operation failed."""

    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db
        self.table: str | None = None
        self.columns: list[Column] = []
        self.key_columns: list[str] = []  # ["_rowid_"] or the primary key columns
        self.editable = False
        self.search = ""
        self.filters: dict[str, str] = {}
        self.sort_column: int | None = None
        self.sort_order = Qt.SortOrder.AscendingOrder
        self._rows: list[list[Any]] = []
        self._keys: list[tuple[Any, ...]] = []
        self._last_key: Any = None
        self._revision = None
        self._rowid_table = False
        self._total = 0

    # ----------------------------------------------------------- loading
    def set_table(self, table: str | None) -> None:
        """Show ``table`` (None clears the model). Filters and sorting are reset."""
        self.table = table
        self._rowid_table = False
        self.filters = {}
        self.sort_column = None
        self.columns = []
        self.key_columns = []
        self.editable = False
        if table:
            self.columns = [c for c in table_columns(self.db, table)]
            is_table = object_type(self.db, table) == "table"
            if is_table and has_rowid(self.db, table):
                self._rowid_table = True
                occupied = {c.name.lower() for c in self.columns}
                self.key_columns = [k for k in ("_rowid_", "rowid", "oid") if k not in occupied][:1]
            elif is_table:
                self.key_columns = primary_key_columns(self.db, table)
            self.editable = bool(self.key_columns) and not self.db.read_only
        self.reload()

    def reload(self, recount: bool = True) -> None:
        """Re-read the row count (unless ``recount=False``) and the first chunk."""
        self.beginResetModel()
        previous_total = self._total
        self._rows, self._keys, self._last_key, self._total = [], [], None, 0
        if self.table:
            try:
                where, params = self._where()
                # data_version sees commits from other connections; total_changes sees ours.
                revision = (self.db.query_value("PRAGMA data_version"), self.db.connection.total_changes)
                if recount or revision != self._revision:
                    self._total = int(self.db.query_value(
                        f"SELECT count(*) FROM {quote_identifier(self.table)}{where}", params) or 0)
                else:
                    self._total = previous_total
                self._revision = revision
                self._fetch(self.CHUNK_SIZE)
            except DatabaseError as exc:
                self._total = 0
                self.error.emit(str(exc))
        self.endResetModel()

    def _where(self) -> tuple[str, list[Any]]:
        where, params = build_where({c: t for c, t in self.filters.items() if t.strip()})
        if self.search and self.columns:
            clauses = [f"instr(lower(CAST({quote_identifier(c.name)} AS TEXT)), lower(?)) > 0"
                       for c in self.columns]
            where += (" AND " if where else " WHERE ") + "(" + " OR ".join(clauses) + ")"
            params.extend([self.search] * len(clauses))
        return where, params

    def search_all(self, text: str) -> None:
        self.search = text
        self.reload()

    def _uses_keyset(self) -> bool:
        """True when paging can use ``rowid > last_key`` instead of ``OFFSET``."""
        return (
            self._rowid_table and self.sort_column is None
            and len(self.key_columns) == 1
            and self.key_columns[0] in ("_rowid_", "rowid", "oid")
        )

    @staticmethod
    def _key_sql(key: str) -> str:
        return key if key == "_rowid_" else quote_identifier(key)

    def _select_sql(self) -> tuple[str, list[Any]]:
        keys = ", ".join(self._key_sql(k) for k in self.key_columns)
        cols = ", ".join(quote_identifier(c.name) for c in self.columns)
        select_list = f"{keys}, {cols}" if keys else cols
        where, params = self._where()
        if self._uses_keyset():
            key_sql = self._key_sql(self.key_columns[0])
            if self._last_key is not None:
                where += (" AND " if where else " WHERE ") + f"{key_sql} > ?"
                params.append(self._last_key)
            sql = f"SELECT {select_list} FROM {quote_identifier(self.table or '')}{where}"
            return sql + f" ORDER BY {key_sql} ASC LIMIT ?", params
        sql = f"SELECT {select_list} FROM {quote_identifier(self.table or '')}{where}"
        if self.sort_column is not None and self.sort_column < len(self.columns):
            direction = "DESC" if self.sort_order == Qt.SortOrder.DescendingOrder else "ASC"
            sql += f" ORDER BY {quote_identifier(self.columns[self.sort_column].name)} {direction}"
        return sql + " LIMIT ? OFFSET ?", params

    def _fetch(self, count: int) -> int:
        """Append up to ``count`` more rows to the cache; returns how many were read."""
        sql, params = self._select_sql()
        use_keyset = self._uses_keyset()
        query_params = [*params, count] if use_keyset else [*params, count, len(self._rows)]
        rows = self.db.query(sql, query_params)
        n_keys = len(self.key_columns)
        for row in rows:
            self._keys.append(tuple(row[:n_keys]))
            self._rows.append(list(row[n_keys:]))
        if use_keyset and rows:
            self._last_key = rows[-1][0]
        return len(rows)

    def canFetchMore(self, parent: Index = QModelIndex()) -> bool:  # noqa: N802
        return not parent.isValid() and len(self._rows) < self._total

    def fetchMore(self, parent: Index = QModelIndex()) -> None:  # noqa: N802
        if parent.isValid():
            return
        start = len(self._rows)
        wanted = min(self.CHUNK_SIZE, self._total - start)
        if wanted <= 0:
            return
        self.beginInsertRows(QModelIndex(), start, start + wanted - 1)
        try:
            read = self._fetch(wanted)
        except DatabaseError as exc:
            read = 0
            self.error.emit(str(exc))
        if read < wanted:  # the table shrank meanwhile
            del self._rows[start + read:]
            del self._keys[start + read:]
            self._total = len(self._rows)
        self.endInsertRows()

    def ensure_loaded(self, row: int) -> None:
        """Load rows until ``row`` is in the cache (used by "Go to row")."""
        while len(self._rows) <= row and self.canFetchMore():
            self.fetchMore()

    @property
    def total_rows(self) -> int:
        """Number of rows matching the current filters."""
        return self._total

    # --------------------------------------------------------- Qt API
    def rowCount(self, parent: Index = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: Index = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or index.row() >= len(self._rows):
            return None
        return cell_data(self._rows[index.row()][index.column()], role)

    def headerData(self, section: int, orientation: Qt.Orientation,  # noqa: N802
                   role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if orientation == Qt.Orientation.Horizontal and section < len(self.columns):
            column = self.columns[section]
            if role == Qt.ItemDataRole.DisplayRole:
                return column.name
            if role == Qt.ItemDataRole.ToolTipRole:
                return f"{column.name} {column.type}".strip()
        elif orientation == Qt.Orientation.Vertical and role == Qt.ItemDataRole.DisplayRole:
            return section + 1
        return None

    def flags(self, index: Index) -> Qt.ItemFlag:
        flags = super().flags(index)
        if self.editable and index.isValid() and not self.columns[index.column()].hidden:
            # BLOBs are edited in the Edit Cell dock, not as text in the grid.
            if not isinstance(self._rows[index.row()][index.column()], bytes):
                flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index: Index, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:  # noqa: N802
        """Write an edited value to the database (inside the pending transaction)."""
        if role != Qt.ItemDataRole.EditRole or not index.isValid() or not self.editable:
            return False
        return self.set_value(index.row(), index.column(), value)

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        """Sort by a column using ``ORDER BY`` in the database (a negative column = unsorted)."""
        self.sort_column = column if 0 <= column < len(self.columns) else None
        self.sort_order = order
        self.reload(recount=False)

    # --------------------------------------------------------- editing
    def raw_value(self, row: int, column: int) -> Any:
        """The unformatted value of a cell."""
        return self._rows[row][column]

    def _key_where(self, row: int) -> tuple[str, list[Any]]:
        parts = [f"{k if k == '_rowid_' else quote_identifier(k)} = ?" for k in self.key_columns]
        return " AND ".join(parts), list(self._keys[row])

    def set_value(self, row: int, column: int, value: Any) -> bool:
        """Store ``value`` (str, number, bytes or None) in one cell."""
        if not self.editable:
            return False
        name = self.columns[column].name
        table = quote_identifier(self.table or "")
        where, params = self._key_where(row)
        try:
            keys = ", ".join(quote_identifier(k) for k in self.key_columns)
            with self.db.savepoint("edit_cell"):
                cursor = self.db.execute(
                    f"UPDATE {table} SET {quote_identifier(name)} = ? WHERE {where} RETURNING {keys}",
                    [value, *params])
                updated = cursor.fetchall()
                if len(updated) != 1:
                    raise DatabaseError("The selected row no longer has a unique identity.")
                key_changed = tuple(updated[0]) != tuple(self._keys[row])
                self._keys[row] = updated[0]
                where, params = self._key_where(row)
                cols = ", ".join(quote_identifier(c.name) for c in self.columns)
                fresh = self.db.query(f"SELECT {cols} FROM {table} WHERE {where}", params)
                if len(fresh) != 1:
                    raise DatabaseError("The edited row could not be found again.")
        except (DatabaseError, OverflowError) as exc:
            self.error.emit(str(exc))
            self.reload()
            return False
        if key_changed and self._uses_keyset():
            # Moving an already displayed row past the cursor would duplicate it.
            self.reload()
            self.modified.emit()
            return True
        self._rows[row] = list(fresh[0])
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.columns) - 1))
        self.modified.emit()
        return True

    def insert_record(self, values: dict[str, Any]) -> int | None:
        """Insert provided fields and let SQLite apply defaults to all omitted ones."""
        if not self.editable:
            raise DatabaseError("The selected table is read-only.")
        table = quote_identifier(self.table or "")
        names = ", ".join(quote_identifier(n) for n in values)
        placeholders = ", ".join("?" for _ in values)
        body = f"({names}) VALUES ({placeholders})" if values else "DEFAULT VALUES"
        keys = ", ".join(quote_identifier(k) for k in self.key_columns)
        with self.db.savepoint("new_record"):
            rows = self.db.query(f"INSERT INTO {table} {body} RETURNING {keys}", list(values.values()))
            if len(rows) != 1:
                raise DatabaseError("No row inserted.")
        self.reload()
        self.modified.emit()
        # A filtered or distant row may not be in the first page.
        return self._keys.index(rows[0]) if rows[0] in self._keys else None

    def insert_row(self) -> int | None:
        try:
            return self.insert_record({})
        except (DatabaseError, OverflowError) as exc:
            self.error.emit(str(exc))
            return None

    def delete_rows(self, rows: list[int]) -> bool:
        """Delete the given rows from the table."""
        if not self.editable or not rows:
            return False
        table = quote_identifier(self.table or "")
        try:
            with self.db.savepoint("delete_rows"):
                for row in sorted(set(rows)):
                    where, params = self._key_where(row)
                    self.db.execute(f"DELETE FROM {table} WHERE {where}", params)
        except DatabaseError as exc:
            self.error.emit(str(exc))
            return False
        self.reload()
        self.modified.emit()
        return True

    def duplicate_row(self, row: int) -> int | None:
        """Copy a row; the copy gets a new key. Returns the new row's index."""
        if not self.editable or self.key_columns != ["_rowid_"]:
            self.error.emit("Duplicating rows is only supported for tables with a rowid.")
            return None
        table = quote_identifier(self.table or "")
        # Leave out an INTEGER PRIMARY KEY so that SQLite assigns a new id.
        integer_pk = [c.name for c in self.columns if c.pk and c.type.upper() == "INTEGER"]
        copy = [c.name for c in self.columns if c.name not in integer_pk and not c.hidden]
        try:
            return self.insert_record({c.name: self.raw_value(row, i)
                                       for i, c in enumerate(self.columns) if c.name in copy})
        except (DatabaseError, OverflowError) as exc:
            self.error.emit(str(exc))
            return None

    def plot_rows(self, indices: list[int]) -> list[tuple]:
        """Fetch paired values in one query, including one overflow row."""
        if not self.table:
            return []
        fields = ", ".join(quote_identifier(self.columns[i].name) for i in indices)
        where, params = self._where()
        sql = f"SELECT {fields} FROM {quote_identifier(self.table)}{where}"
        if self.sort_column is not None:
            direction = "DESC" if self.sort_order == Qt.SortOrder.DescendingOrder else "ASC"
            sql += f" ORDER BY {quote_identifier(self.columns[self.sort_column].name)} {direction}"
        return self.db.query(sql + " LIMIT 10001", params)

    def column_values(self, column: int) -> list[Any]:
        """All values of one column for the current filter and sort order (for plotting)."""
        if not self.table:
            return []
        where, params = self._where()
        sql = f"SELECT {quote_identifier(self.columns[column].name)} FROM {quote_identifier(self.table)}{where}"
        if self.sort_column is not None:
            direction = "DESC" if self.sort_order == Qt.SortOrder.DescendingOrder else "ASC"
            sql += f" ORDER BY {quote_identifier(self.columns[self.sort_column].name)} {direction}"
        return [row[0] for row in self.db.query(sql, params)]

    def set_filter(self, column: int, text: str) -> None:
        """Change the filter text of one column and reload."""
        self.filters[self.columns[column].name] = text
        self.reload()
