"""The "Browse Data" tab: an editable grid of one table or view."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from PySide6.QtCore import QItemSelectionModel, QModelIndex, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu, QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QStyle,
    QTableView, QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.models.table_model import TableModel
from sqlite_workbench.ui.dialogs.record_dialog import RecordDialog
from sqlite_workbench.ui.context import AppContext
from sqlite_workbench.ui.filter_header import FilterHeader


# Searching every column of a larger (or remote) table on each keystroke makes typing lag.
INSTANT_SEARCH_ROWS = 20_000
SEARCH_DELAY_MS = 300
# Rows measured to choose the column widths; Qt's default of 1000 takes most of the time.
WIDTH_SAMPLE_ROWS = 100


class CellDelegate(QStyledItemDelegate):
    """Avoid Qt spin-box precision/range limits and preserve untouched NULLs."""

    def createEditor(self, parent, option, index):
        return QLineEdit(parent)

    def setEditorData(self, editor, index):
        raw = index.data(Qt.ItemDataRole.UserRole)
        editor.setText("" if raw is None else str(raw))
        editor.setModified(False)

    def setModelData(self, editor, model, index):
        if not editor.isModified():
            return
        value = editor.text()
        raw = index.data(Qt.ItemDataRole.UserRole)
        if isinstance(raw, int):
            try:
                value = int(value)
            except ValueError:
                pass
        elif isinstance(raw, float):
            try:
                value = float(value)
            except ValueError:
                pass
        model.setData(index, value)


class BrowseTab(QWidget):
    """Table selector, filterable/sortable grid and row actions."""

    current_cell_changed = Signal(QModelIndex)
    """The selected cell changed (the Edit Cell dock follows it)."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.model = TableModel(ctx.db)
        self._build_ui()
        self.view.viewport().installEventFilter(self)
        self._pending_fit = False
        self.model.error.connect(self._show_error)
        self.model.modified.connect(self._update_status)
        self.model.modelReset.connect(self._on_model_reset)
        self.model.rowsInserted.connect(self._update_status)
        self.model.total_changed.connect(self._update_status)
        self.model.loading_changed.connect(self._set_loading)
        ctx.schema_changed.connect(self._refresh_table_list)
        ctx.data_changed.connect(self.reload)
        ctx.state_changed.connect(self._update_buttons)
        ctx.connection_changed.connect(self._on_connection_changed)

    def _on_connection_changed(self) -> None:
        self.model.db = self.ctx.db
        if self.ctx.is_remote:
            self.model.set_async_submit(self.ctx.worker.submit, self.ctx.run)
        else:
            self.model.set_async_submit(None)
        self._set_loading(False)
        self._update_buttons()

    def _set_loading(self, loading: bool) -> None:
        self.loading_bar.setVisible(loading)
        self.loading_label.setVisible(loading)

    def _on_model_reset(self) -> None:
        if self._pending_fit and self.model.columnCount() > 0:
            self._pending_fit = False
            self._fit_columns()
        self._update_status()

    def _fit_columns(self) -> None:
        self.view.resizeColumnsToContents()
        for column in range(self.model.columnCount()):
            if self.view.columnWidth(column) > 300:
                self.view.setColumnWidth(column, 300)
            if self.view.columnWidth(column) < 70:
                self.view.setColumnWidth(column, 70)

    # ------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        style = self.style()
        self.table_combo = QComboBox()
        self.table_combo.setMinimumWidth(150)
        self.table_combo.currentIndexChanged.connect(self._on_table_selected)
        refresh = QToolButton()
        refresh.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_BrowserReload))
        refresh.setToolTip(ui_text("Refresh the data in the selected table (F5)"))
        refresh.clicked.connect(self.reload)
        refresh_action = QAction(ui_text("Refresh data"), self)
        refresh_action.setShortcut("F5")
        refresh_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        refresh_action.triggered.connect(self.reload)
        self.addAction(refresh_action)
        clear_filters = QToolButton()
        clear_filters.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_DialogResetButton))
        clear_filters.setToolTip(ui_text("Clear all filters"))
        clear_filters.clicked.connect(self.clear_filters)

        self.add_button = QPushButton(ui_text("New Record"))
        self.add_button.setObjectName("primary")
        self.add_button.setToolTip("Insert a new record in the current table")
        self.add_button.clicked.connect(self.add_record)
        self.duplicate_button = QPushButton(ui_text("Duplicate Record"))
        self.duplicate_button.clicked.connect(self.duplicate_record)
        self.delete_button = QPushButton(ui_text("Delete Record"))
        self.delete_button.setToolTip("Delete the selected records")
        self.delete_button.clicked.connect(self.delete_records)

        top = QHBoxLayout()
        top.addWidget(QLabel(ui_text("Table:")))
        top.addWidget(self.table_combo)
        top.addWidget(refresh)
        top.addWidget(clear_filters)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(ui_text("Search all columns"))
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(SEARCH_DELAY_MS)
        self.search_timer.timeout.connect(self._search_now)
        self.search.textChanged.connect(self._on_search_changed)
        self.search.returnPressed.connect(self._search_now)
        top.addWidget(self.search, 1)
        top.addWidget(self.add_button)
        top.addWidget(self.duplicate_button)
        top.addWidget(self.delete_button)

        self.view = QTableView()
        self.view.setItemDelegate(CellDelegate(self.view))
        self.header = FilterHeader(self.view)
        self.header.setResizeContentsPrecision(WIDTH_SAMPLE_ROWS)
        self.view.setHorizontalHeader(self.header)
        self.view.setModel(self.model)
        self.view.setSortingEnabled(True)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                  | QAbstractItemView.EditTrigger.EditKeyPressed
                                  | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._show_menu)
        self.view.verticalHeader().setDefaultSectionSize(28)
        self.header.filter_changed.connect(self._on_filter_changed)
        self.header.attach_scrollbar_signal(self.view.horizontalScrollBar().valueChanged)
        self.header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.view.selectionModel().currentChanged.connect(
            lambda current, _previous: self.current_cell_changed.emit(current))
        self.view.verticalScrollBar().valueChanged.connect(lambda _: self._update_status())

        copy_action = QAction(ui_text("Copy"), self.view)
        copy_action.setShortcut(QKeySequence.StandardKey.Copy)
        copy_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        copy_action.triggered.connect(self.copy_selection)
        self.view.addAction(copy_action)
        delete_action = QAction("Delete", self.view)
        delete_action.setShortcut(QKeySequence.StandardKey.Delete)
        delete_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        delete_action.triggered.connect(self.set_selection_null)
        self.view.addAction(delete_action)

        self.status_label = QLabel()
        self.goto_spin = QSpinBox()
        self.goto_spin.setMinimum(1)
        self.goto_spin.setMaximum(1)
        go_button = QPushButton(ui_text("Go to"))
        go_button.clicked.connect(lambda: self.go_to_row(self.goto_spin.value()))
        first = QToolButton()
        first.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_MediaSkipBackward))
        first.setToolTip("Scroll to the beginning")
        first.clicked.connect(lambda: self.go_to_row(1))
        last = QToolButton()
        last.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_MediaSkipForward))
        last.setToolTip("Scroll to the end")
        last.clicked.connect(lambda: self.go_to_row(self.model.total_rows))

        self.loading_bar = QProgressBar()
        self.loading_bar.setRange(0, 0)
        self.loading_bar.setFixedHeight(4)
        self.loading_bar.setTextVisible(False)
        self.loading_bar.setVisible(False)

        self.loading_label = QLabel(ui_text("Loading…"))
        self.loading_label.setVisible(False)

        bottom = QHBoxLayout()
        bottom.addWidget(first)
        bottom.addWidget(self.status_label)
        bottom.addWidget(last)
        bottom.addSpacing(8)
        bottom.addWidget(self.loading_label)
        bottom.addStretch()
        bottom.addWidget(go_button)
        bottom.addWidget(self.goto_spin)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.loading_bar)
        layout.addWidget(self.view)
        layout.addLayout(bottom)
        self._update_buttons()

    # ------------------------------------------------------- table list
    def _refresh_table_list(self) -> None:
        current = self.table_combo.currentText()
        names = self.ctx.table_and_view_names()
        self.table_combo.blockSignals(True)
        self.table_combo.clear()
        self.table_combo.addItems(names)
        self.table_combo.blockSignals(False)
        if current in names:
            self.table_combo.setCurrentText(current)
            self._set_table(current)
        elif names:
            self.table_combo.setCurrentIndex(0)
            self._on_table_selected()
        else:
            self._set_table(None)

    def select_table(self, name: str) -> None:
        """Show ``name`` in the grid (called from the structure tab)."""
        index = self.table_combo.findText(name)
        if index >= 0:
            self.table_combo.setCurrentIndex(index)

    def current_table(self) -> str | None:
        """Name of the table or view shown in the grid."""
        return self.model.table

    def _on_table_selected(self) -> None:
        self._set_table(self.table_combo.currentText() or None)

    def _clear_search(self) -> None:
        self.search_timer.stop()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.model.search = ""

    def _on_search_changed(self) -> None:
        if self.ctx.is_remote or self.model.unfiltered_rows > INSTANT_SEARCH_ROWS:
            self.search_timer.start()
        else:
            self._search_now()

    def _search_now(self) -> None:
        self.search_timer.stop()
        if self.search.text() != self.model.search:
            self.model.search_all(self.search.text())

    def _set_table(self, name: str | None) -> None:
        self._clear_search()
        obj = self.ctx.schema.find(name) if (name and self.ctx.schema is not None) else None
        columns = list(obj.columns) if obj is not None else None
        self._pending_fit = True
        self.model.set_table(name if self.ctx.db.is_open else None, columns=columns)
        self.header.set_column_count(self.model.columnCount())
        self.header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        if not self.ctx.is_remote and self._pending_fit:
            self._fit_columns()
            self._pending_fit = False
        self._update_buttons()
        self._update_status()

    def reload(self) -> None:
        """Re-read the shown table, keeping filters and sorting."""
        if self.model.table and self.ctx.db.is_open:
            self.model.reload()

    def clear_filters(self) -> None:
        """Remove the search text and all column filters."""
        self._clear_search()
        self.header.clear_filters()
        self.model.filters = {}
        self.model.reload()

    def _on_filter_changed(self, column: int, text: str) -> None:
        if column < self.model.columnCount():
            self.model.set_filter(column, text)

    # ------------------------------------------------------------ status
    def _update_buttons(self) -> None:
        show_edit_buttons = not self.ctx.db.is_open or self.ctx.db.capabilities.edit_rows
        editable = self.model.editable and self.ctx.db.is_open
        for button in (self.add_button, self.duplicate_button, self.delete_button):
            button.setVisible(show_edit_buttons)
            button.setEnabled(editable)
        if not self.ctx.db.is_open:
            self.table_combo.clear()

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.Type.Resize and watched == self.view.viewport():
            self._update_status()
        return super().eventFilter(watched, event)

    def _update_status(self) -> None:
        total = self.model.total_rows
        if total == 0:
            self.status_label.setText("0 / 0")
        else:
            first = self.view.rowAt(0) + 1
            last_row = self.view.rowAt(self.view.viewport().height() - 1)
            last = (last_row + 1) if last_row >= 0 else self.model.rowCount()
            if self.model.rowCount() and self.view.rowViewportPosition(self.model.rowCount()-1) < self.view.viewport().height():
                last = self.model.rowCount()
            prefix = "~" if self.model.total_is_estimated else ""
            self.status_label.setText(f"{max(first, 1)}–{last} / {prefix}{total}")
        self.goto_spin.setMaximum(max(total, 1))

    def _show_error(self, message: str) -> None:
        QMessageBox.warning(self, ui_text("Database error"), message)

    # ----------------------------------------------------------- actions
    def go_to_row(self, row_number: int) -> None:
        """Scroll to a 1-based row number, loading rows as needed."""
        if self.model.total_rows == 0:
            return
        row = min(max(row_number, 1), self.model.total_rows) - 1
        self.model.ensure_loaded(row, lambda: self._show_row(row))

    def _show_row(self, row: int) -> None:
        row = min(row, self.model.rowCount() - 1)  # the table may be shorter than estimated
        if row < 0:
            return
        index = self.model.index(row, max(self.view.currentIndex().column(), 0))
        self.view.setCurrentIndex(index)
        self.view.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
        self._update_status()

    def ask_go_to_row(self) -> None:
        """Ask for a row number and jump there."""
        number, ok = QInputDialog.getInt(self, ui_text("Go to row"), ui_text("Row number:"), 1, 1,
                                         max(self.model.total_rows, 1))
        if ok:
            self.go_to_row(number)

    def add_record(self) -> None:
        """Collect values before inserting so required columns are never left blank."""
        dialog = RecordDialog(self.model, self)
        if not dialog.exec():
            return
        row = dialog.row
        if row is not None:
            index = self.model.index(row, 0)
            self.view.setCurrentIndex(index)
            self.view.scrollTo(index)

    def _selected_rows(self) -> list[int]:
        rows = {index.row() for index in self.view.selectionModel().selectedIndexes()}
        if not rows and self.view.currentIndex().isValid():
            rows = {self.view.currentIndex().row()}
        return sorted(rows)

    def delete_records(self) -> None:
        """Delete all rows that have a selected cell."""
        rows = self._selected_rows()
        if not rows:
            return
        if len(rows) > 1:
            answer = QMessageBox.question(self, ui_text("Delete records"), ui_text("Delete {} records?").format(len(rows)))
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.model.delete_rows(rows)

    def duplicate_record(self) -> None:
        """Copy the current row."""
        rows = self._selected_rows()
        if rows:
            new_row = self.model.duplicate_row(rows[0])
            if new_row is not None:
                index = self.model.index(new_row, 0)
                self.view.setCurrentIndex(index)
                self.view.scrollTo(index)

    def set_selection_null(self) -> None:
        """Set the selected cells to NULL."""
        if not self.model.editable:
            return
        for index in self.view.selectionModel().selectedIndexes():
            self.model.set_value(index.row(), index.column(), None)

    def copy_selection(self) -> None:
        """Copy the selected cells as tab-separated text (paste into a spreadsheet)."""
        indexes = sorted(self.view.selectionModel().selectedIndexes(), key=lambda i: (i.row(), i.column()))
        if not indexes:
            return
        rows: dict[int, list[str]] = {}
        for index in indexes:
            value = self.model.raw_value(index.row(), index.column())
            text = "" if value is None else (value.hex() if isinstance(value, bytes) else str(value))
            rows.setdefault(index.row(), []).append(text)
        QGuiApplication.clipboard().setText("\n".join("\t".join(r) for r in rows.values()))

    def _show_menu(self, pos: QPoint) -> None:
        index = self.view.indexAt(pos)
        menu = QMenu(self)
        menu.addAction(ui_text("Copy"), self.copy_selection)
        if self.model.editable and index.isValid():
            menu.addAction(ui_text("Set as NULL"), self.set_selection_null)
            menu.addSeparator()
            menu.addAction(ui_text("Duplicate Record"), self.duplicate_record)
            menu.addAction(ui_text("Delete Record"), self.delete_records)
        menu.addSeparator()
        if index.isValid():
            value = self.model.raw_value(index.row(), index.column())
            if not isinstance(value, bytes):
                text = "NULL" if value is None else ("''" if value == "" else "=" + str(value))
                menu.addAction(ui_text("Use as Filter"), lambda: self._use_as_filter(index.column(), text))
        menu.addAction(ui_text("Clear Filters"), self.clear_filters)
        menu.exec(self.view.viewport().mapToGlobal(pos))

    def _use_as_filter(self, column: int, text: str) -> None:
        self.header.set_filter_text(column, text)
        self.model.set_filter(column, text)

    def select_cell(self, index: QModelIndex) -> None:
        """Make ``index`` the current cell."""
        self.view.selectionModel().setCurrentIndex(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
