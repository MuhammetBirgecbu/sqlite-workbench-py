"""Editable, lazily loaded model for the Browse Data tab.

Only :attr:`TableModel.CHUNK_SIZE` rows are read at a time. Qt asks for more
through ``canFetchMore``/``fetchMore`` when the user scrolls down, so even
tables with millions of rows open instantly.

Every row is identified by its key: the ``rowid`` for normal tables, or the
primary key columns for ``WITHOUT ROWID`` tables. Views are read-only.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt, Signal

from sqlite_workbench.core.connection import DatabaseLike
from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.filters import build_where
from sqlite_workbench.core.schema import (
    Column,
    has_rowid,
    object_type,
    primary_key_columns,
    table_columns,
)
from sqlite_workbench.models.formatting import cell_data

Index = QModelIndex | QPersistentModelIndex


class TableModel(QAbstractTableModel):
    """Shows one table or view of the database."""

    CHUNK_SIZE = 1000

    modified = Signal()
    """Emitted after the model changed data in the database."""
    error = Signal(str)
    """Emitted with a message when a database operation failed."""
    loading_changed = Signal(bool)
    """Emitted when an asynchronous remote load starts (True) or finishes (False)."""
    total_changed = Signal()
    """The number of rows became known more precisely while paging."""

    def __init__(self, db: DatabaseLike) -> None:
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
        self.unfiltered_rows = 0
        self.total_is_estimated = False
        self._async_submit: Callable[..., None] | None = None
        self._call: Callable[[Callable[[], Any]], Any] = lambda fn: fn()
        self._load_gen = 0
        self._reset_paging()

    def set_async_submit(self, submit: Callable[..., None] | None,
                         call: Callable[[Callable[[], Any]], Any] | None = None) -> None:
        """Enable (or disable) background loading of rows.

        ``call`` runs a function that uses the connection and waits for its result.
        """
        self._async_submit = submit
        self._call = call or (lambda fn: fn())
        if submit is None:
            self._load_gen += 1

    def _quote(self, name: str) -> str:
        return self.db.dialect.quote_identifier(name)

    # ----------------------------------------------------------- loading
    def set_table(self, table: str | None, columns: list[Column] | None = None) -> None:
        """Show ``table`` (None clears the model). Filters and sorting are reset.

        When ``columns`` is provided (e.g. from ``ctx.schema``), remote engines skip
        re-running ``load_schema()`` on every table switch.
        """
        self.table = table
        self._rowid_table = False
        self.filters = {}
        self.sort_column = None
        self.columns = []
        self.key_columns = []
        self.editable = False
        if table:
            if isinstance(self.db, Database):
                self.columns = list(columns) if columns is not None else [c for c in table_columns(self.db, table)]
                is_table = object_type(self.db, table) == "table"
                if is_table and has_rowid(self.db, table):
                    self._rowid_table = True
                    occupied = {c.name.lower() for c in self.columns}
                    self.key_columns = [k for k in ("_rowid_", "rowid", "oid") if k not in occupied][:1]
                elif is_table:
                    self.key_columns = primary_key_columns(self.db, table)
            elif columns is not None:
                self.columns = list(columns)
            else:
                obj = self.db.load_schema().find(table)
                self.columns = list(obj.columns) if obj else []
            self.editable = (
                bool(self.key_columns)
                and not self.db.read_only
                and self.db.capabilities.edit_rows
            )
        self.reload()

    def reload(self, recount: bool = True) -> None:
        """Keep local keyset paging separate from remote, asynchronous queries."""
        self._load_gen += 1
        self._reset_paging()
        if isinstance(self.db, Database):
            self.total_is_estimated = False
            self._reload_local(recount)
            return
        self._reload_remote()

    def _reload_local(self, recount: bool = True) -> None:
        """Re-read the row count (unless ``recount=False``) and the first chunk."""
        self.beginResetModel()
        previous_total = self._total
        self._rows, self._keys, self._last_key, self._total = [], [], None, 0
        if self.table:
            try:
                where, params = self._where()
                # data_version sees commits from other connections; total_changes sees ours.
                revision = (self.db.query_value("PRAGMA data_version"), self.db.connection.total_changes)
                page = self._read_page(self.CHUNK_SIZE)
                if where and len(page) < self.CHUNK_SIZE:
                    self._total = len(page)  # everything that matches: no second full scan
                elif recount or revision != self._revision:
                    self._total = int(self.db.query_value(
                        f"SELECT count(*) FROM {self._quote(self.table)}{where}", params) or 0)
                else:
                    self._total = previous_total
                self._revision = revision
                self._store(page)
                if not where:
                    self.unfiltered_rows = self._total
            except DatabaseError as exc:
                self._total = 0
                self.error.emit(str(exc))
        self.endResetModel()

    def _reload_remote(self) -> None:
        gen = self._load_gen

        if not self.table:
            self.beginResetModel()
            self._rows, self._keys, self._total = [], [], 0
            self.total_is_estimated = False
            self.endResetModel()
            self.loading_changed.emit(False)
            return

        db = self.db
        table = self.table
        where, params = self._where()
        select_sql, select_params = self._select_sql()
        count_sql = f"SELECT count(*) FROM {self._quote(table)}{where}"
        n_keys = len(self.key_columns)
        chunk_size = self.CHUNK_SIZE

        def _fetch_page() -> tuple[int, bool, list[tuple[Any, ...]], list[list[Any]]]:
            estimated = False
            estimate = None
            if not where and hasattr(db, "estimate_row_count"):
                estimate = db.estimate_row_count(table)
            if estimate is not None and estimate >= 1000:
                total = estimate
                estimated = True
            else:
                total = int(db.query_value(count_sql, params) or 0)
            raw_rows = db.query(select_sql, [*select_params, chunk_size, 0])
            keys = [tuple(r[:n_keys]) for r in raw_rows]
            rows = [list(r[n_keys:]) for r in raw_rows]
            return total, estimated, keys, rows

        def _apply(payload: tuple[int, bool, list[tuple[Any, ...]], list[list[Any]]]) -> None:
            if gen != self._load_gen:
                return
            total, estimated, keys, rows = payload
            if estimated and len(rows) < chunk_size:  # the statistics were wrong: this is all
                total, estimated = len(rows), False
            self._page_pending = False
            self.beginResetModel()
            self._total = total
            self.total_is_estimated = estimated
            self._keys = keys
            self._rows = rows
            self.endResetModel()
            self.loading_changed.emit(False)
            self._resume_waiting()

        def _fail(message: str) -> None:
            if gen != self._load_gen:
                return
            self._page_pending = False
            self.beginResetModel()
            self._rows, self._keys, self._total = [], [], 0
            self.total_is_estimated = False
            self.endResetModel()
            self.loading_changed.emit(False)
            self.error.emit(message)

        if self._async_submit is not None:
            self._page_pending = True  # the old rows must not be continued meanwhile
            self.loading_changed.emit(True)
            self._async_submit(_fetch_page, on_done=_apply, on_error=_fail)
            return

        try:
            _apply(_fetch_page())
        except DatabaseError as exc:
            _fail(str(exc))

    def _where(self) -> tuple[str, list[Any]]:
        dialect = self.db.dialect
        where, params = build_where(
            {c: t for c, t in self.filters.items() if t.strip()},
            dialect=dialect,
        )
        if self.search and self.columns:
            clauses = [dialect.contains_expr(dialect.quote_identifier(c.name))
                       for c in self.columns]
            where += (" AND " if where else " WHERE ") + "(" + " OR ".join(clauses) + ")"
            params.extend([dialect.contains_param(self.search)] * len(clauses))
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

    def _key_sql(self, key: str) -> str:
        return key if key == "_rowid_" else self._quote(key)

    def _select_sql(self) -> tuple[str, list[Any]]:
        dialect = self.db.dialect
        q = dialect.quote_identifier
        keys = ", ".join(self._key_sql(k) for k in self.key_columns)
        cols = ", ".join(q(c.name) for c in self.columns)
        select_list = f"{keys}, {cols}" if keys else cols
        where, params = self._where()
        if self._uses_keyset():
            key_sql = self._key_sql(self.key_columns[0])
            if self._last_key is not None:
                where += (" AND " if where else " WHERE ") + f"{key_sql} > ?"
                params.append(self._last_key)
            sql = f"SELECT {select_list} FROM {q(self.table or '')}{where}"
            return sql + f" ORDER BY {key_sql} ASC LIMIT ?", params
        sql = f"SELECT {select_list} FROM {q(self.table or '')}{where}"
        order = []
        if self.sort_column is not None and self.sort_column < len(self.columns):
            direction = "DESC" if self.sort_order == Qt.SortOrder.DescendingOrder else "ASC"
            order.append(f"{q(self.columns[self.sort_column].name)} {direction}")
        if not isinstance(self.db, Database):
            # Servers return unordered rows in any order, so without a unique key the
            # pages could repeat some rows and skip others.
            order += [q(c.name) for c in sorted(self.columns, key=lambda c: c.pk)
                      if c.pk and (self.sort_column is None or c is not self.columns[self.sort_column])]
        if order:
            sql += " ORDER BY " + ", ".join(order)
        return f"{sql} {dialect.limit_offset()}", params

    # ------------------------------------------------------------ paging
    def _reset_paging(self) -> None:
        self._page_pending = False
        self._exhausted = False
        self._waiting: tuple[int, Callable[[], None] | None] | None = None

    @property
    def _loads_in_background(self) -> bool:
        return self._async_submit is not None and not isinstance(self.db, Database)

    def _page_query(self, count: int) -> tuple[str, list[Any]]:
        sql, params = self._select_sql()
        return sql, [*params, count] if self._uses_keyset() else [*params, count, len(self._rows)]

    def _read_page(self, count: int) -> list[tuple[Any, ...]]:
        return self.db.query(*self._page_query(count))

    def _store(self, page: list[tuple[Any, ...]]) -> None:
        """Append the rows of a page to the cache."""
        n_keys = len(self.key_columns)
        self._keys.extend(tuple(row[:n_keys]) for row in page)
        self._rows.extend(list(row[n_keys:]) for row in page)
        if page and self._uses_keyset():
            self._last_key = page[-1][0]

    def _has_more(self) -> bool:
        # An estimate may be too low, so then only a short page marks the end.
        return not self._exhausted and (self.total_is_estimated or len(self._rows) < self._total)

    def canFetchMore(self, parent: Index = QModelIndex()) -> bool:  # noqa: N802
        return not parent.isValid() and not self._page_pending and self._has_more()

    def fetchMore(self, parent: Index = QModelIndex()) -> None:  # noqa: N802
        if self.canFetchMore(parent):
            self._load_page(self.CHUNK_SIZE)

    def _load_page(self, count: int) -> None:
        """Read the next ``count`` rows; remote ones arrive later, without blocking the window."""
        if not self.total_is_estimated:
            count = min(count, self._total - len(self._rows))
        if not self._loads_in_background:
            try:
                page = self._read_page(count)
            except DatabaseError as exc:
                self._page_failed(str(exc))
            else:
                self._append_page(page, count)
            return
        gen, db = self._load_gen, self.db
        sql, params = self._page_query(count)

        def _done(page: list[tuple[Any, ...]]) -> None:
            if gen == self._load_gen:
                self._page_pending = False
                self.loading_changed.emit(False)
                self._append_page(page, count)
                self._resume_waiting()

        def _failed(message: str) -> None:
            if gen == self._load_gen:
                self._page_pending = False
                self.loading_changed.emit(False)
                self._page_failed(message)

        self._page_pending = True
        self.loading_changed.emit(True)
        self._async_submit(lambda: db.query(sql, params), on_done=_done, on_error=_failed)

    def _append_page(self, page: list[tuple[Any, ...]], wanted: int) -> None:
        start = len(self._rows)
        loaded = start + len(page)
        if len(page) < wanted:  # the end, or the table shrank meanwhile
            self._total, self.total_is_estimated = loaded, False
        elif self.total_is_estimated:
            self._total = max(self._total, loaded)
        if page:  # announce only rows that really arrived
            self.beginInsertRows(QModelIndex(), start, loaded - 1)
            self._store(page)
            self.endInsertRows()
        self.total_changed.emit()

    def _page_failed(self, message: str) -> None:
        self._exhausted = True  # ask again after the next reload, not on every scroll
        self._waiting = None
        self.error.emit(message)

    def ensure_loaded(self, row: int, then: Callable[[], None] | None = None) -> None:
        """Load rows until ``row`` is in the cache, then call ``then`` ("Go to row")."""
        if self._page_pending:
            self._waiting = (row, then)
            return
        if len(self._rows) <= row and self._has_more():
            # One large page: every page of a sorted table sorts the whole table again.
            pages = -(-(row + 1 - len(self._rows)) // self.CHUNK_SIZE)
            if self._loads_in_background:
                self._waiting = (row, then)
                self._load_page(pages * self.CHUNK_SIZE)
                return
            self._load_page(pages * self.CHUNK_SIZE)
        if then is not None:
            then()

    def _resume_waiting(self) -> None:
        if self._waiting is not None:
            (row, then), self._waiting = self._waiting, None
            self.ensure_loaded(row, then)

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
        p = self.db.dialect.placeholder
        parts = [f"{k if k == '_rowid_' else self._quote(k)} = {p}" for k in self.key_columns]
        return " AND ".join(parts), list(self._keys[row])

    def set_value(self, row: int, column: int, value: Any) -> bool:
        """Store ``value`` (str, number, bytes or None) in one cell."""
        if not self.editable:
            return False
        name = self.columns[column].name
        table = self._quote(self.table or "")
        p = self.db.dialect.placeholder
        where, params = self._key_where(row)
        try:
            keys = ", ".join(self._quote(k) for k in self.key_columns)
            with self.db.savepoint("edit_cell"):  # type: ignore[attr-defined]
                cursor = self.db.execute(
                    f"UPDATE {table} SET {self._quote(name)} = {p} WHERE {where} RETURNING {keys}",
                    [value, *params])
                updated = cursor.fetchall()
                if len(updated) != 1:
                    raise DatabaseError("The selected row no longer has a unique identity.")
                key_changed = tuple(updated[0]) != tuple(self._keys[row])
                self._keys[row] = updated[0]
                where, params = self._key_where(row)
                cols = ", ".join(self._quote(c.name) for c in self.columns)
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
        table = self._quote(self.table or "")
        names = ", ".join(self._quote(n) for n in values)
        placeholders = ", ".join(self.db.dialect.placeholder for _ in values)
        body = f"({names}) VALUES ({placeholders})" if values else "DEFAULT VALUES"
        keys = ", ".join(self._quote(k) for k in self.key_columns)
        with self.db.savepoint("new_record"):  # type: ignore[attr-defined]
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
        table = self._quote(self.table or "")
        try:
            with self.db.savepoint("delete_rows"):  # type: ignore[attr-defined]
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
        fields = ", ".join(self._quote(self.columns[i].name) for i in indices)
        where, params = self._where()
        sql = f"SELECT {fields} FROM {self._quote(self.table)}{where}"
        if self.sort_column is not None:
            direction = "DESC" if self.sort_order == Qt.SortOrder.DescendingOrder else "ASC"
            sql += f" ORDER BY {self._quote(self.columns[self.sort_column].name)} {direction}"
        return self._call(lambda: self.db.query(sql + " LIMIT 10001", params))

    def column_values(self, column: int) -> list[Any]:
        """All values of one column for the current filter and sort order (for plotting)."""
        if not self.table:
            return []
        where, params = self._where()
        sql = f"SELECT {self._quote(self.columns[column].name)} FROM {self._quote(self.table)}{where}"
        if self.sort_column is not None:
            direction = "DESC" if self.sort_order == Qt.SortOrder.DescendingOrder else "ASC"
            sql += f" ORDER BY {self._quote(self.columns[self.sort_column].name)} {direction}"
        return [row[0] for row in self._call(lambda: self.db.query(sql, params))]

    def set_filter(self, column: int, text: str) -> None:
        """Change the filter text of one column and reload."""
        self.filters[self.columns[column].name] = text
        self.reload()
