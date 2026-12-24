"""The "Create Index" dialog."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core.database import DatabaseError
from sqlite_workbench.core.schema import table_columns, table_names
from sqlite_workbench.core.table_builder import IndexDef, build_create_index, create_index
from sqlite_workbench.ui.context import AppContext
from sqlite_workbench.utils.sql_highlighter import SqlHighlighter


class IndexDialog(QDialog):
    """Pick a table, tick its columns (with sort order) and name the index."""

    def __init__(self, ctx: AppContext, table: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle(ui_text("Create New Index"))
        self.resize(560, 520)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(ui_text("Index name"))
        self.table_combo = QComboBox()
        self.table_combo.addItems(table_names(ctx.db))
        self.unique_check = QCheckBox(ui_text("Unique"))
        self.where_edit = QLineEdit()
        self.where_edit.setPlaceholderText("Optional condition for a partial index, e.g. price > 0")
        self.columns_grid = QTableWidget(0, 2)
        self.columns_grid.setHorizontalHeaderLabels([ui_text("Column"), ui_text("Order")])
        self.columns_grid.horizontalHeader().setStretchLastSection(True)
        self.columns_grid.verticalHeader().setVisible(False)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(90)
        SqlHighlighter(self.preview.document(), dark=ctx.settings.theme == "dark")

        form = QFormLayout()
        form.addRow(ui_text("Index name:"), self.name_edit)
        form.addRow(ui_text("Table:"), self.table_combo)
        form.addRow("", self.unique_check)
        form.addRow(ui_text("Partial index clause:"), self.where_edit)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.columns_grid)
        layout.addWidget(self.preview)
        layout.addWidget(self.buttons)

        self.table_combo.currentTextChanged.connect(self._load_columns)
        for signal in (self.name_edit.textChanged, self.where_edit.textChanged):
            signal.connect(self.update_preview)
        self.unique_check.toggled.connect(self.update_preview)
        self.columns_grid.itemChanged.connect(self.update_preview)
        if table:
            self.table_combo.setCurrentText(table)
        self._load_columns()

    def _load_columns(self) -> None:
        table = self.table_combo.currentText()
        self.columns_grid.blockSignals(True)
        self.columns_grid.setRowCount(0)
        for column in table_columns(self.ctx.db, table) if table else []:
            row = self.columns_grid.rowCount()
            self.columns_grid.insertRow(row)
            item = QTableWidgetItem(column.name)
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.columns_grid.setItem(row, 0, item)
            order = QComboBox()
            order.addItems(["ASC", "DESC"])
            order.currentTextChanged.connect(self.update_preview)
            self.columns_grid.setCellWidget(row, 1, order)
        self.columns_grid.blockSignals(False)
        if table and not self.name_edit.text():
            self.name_edit.setText(f"idx_{table}_")
        self.update_preview()

    def index_def(self) -> IndexDef:
        """The index described by the dialog."""
        columns = []
        for row in range(self.columns_grid.rowCount()):
            item = self.columns_grid.item(row, 0)
            if item.checkState() == Qt.CheckState.Checked:
                order = self.columns_grid.cellWidget(row, 1)
                columns.append((item.text(), order.currentText()))  # type: ignore[union-attr]
        return IndexDef(self.name_edit.text().strip(), self.table_combo.currentText(), columns,
                        self.unique_check.isChecked(), self.where_edit.text().strip())

    def update_preview(self) -> None:
        """Show the CREATE INDEX statement and enable OK when it is valid."""
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        try:
            self.preview.setPlainText(build_create_index(self.index_def()))
            ok.setEnabled(True)
        except ValueError as exc:
            self.preview.setPlainText(f"-- {exc}")
            ok.setEnabled(False)

    def accept(self) -> None:  # noqa: D102 - Qt override
        try:
            create_index(self.ctx.db, self.index_def())
        except (DatabaseError, ValueError) as exc:
            QMessageBox.warning(self, ui_text("Create Index"), ui_text("Creating the index failed:\n{}").format(exc))
            return
        super().accept()
