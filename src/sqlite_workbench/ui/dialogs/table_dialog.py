"""The "Create Table" / "Modify Table" dialog with a live SQL preview."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core.database import DatabaseError, PendingChangesError
from sqlite_workbench.core.sqlutils import COLUMN_TYPES
from sqlite_workbench.core.table_builder import (
    ColumnDef,
    TableDef,
    alter_table,
    build_create_table,
    create_table,
    load_table_def,
)
from sqlite_workbench.ui.context import AppContext
from sqlite_workbench.utils.sql_highlighter import SqlHighlighter

# Grid columns
NAME, TYPE, NN, PK, AI, UNIQUE, DEFAULT, CHECK, COLLATE, FOREIGN_KEY = range(10)
HEADERS = [ui_text("Name"), ui_text("Type"), "NN", "PK", "AI", "U", ui_text("Default"), ui_text("Check"), ui_text("Collation"), ui_text("Foreign Key")]
TOOLTIPS = ["Column name", "Data type", "Not null", "Primary key", "Autoincrement", ui_text("Unique"),
            "Default value", "Check constraint", ui_text("Collation"), "Foreign key: table(column) [clause]"]
CHECKBOX_COLUMNS = (NN, PK, AI, UNIQUE)
COLLATIONS = ("", "BINARY", "NOCASE", "RTRIM")
_FK_RE = re.compile(r'^\s*("(?:[^"]|"")+"|[^\s(]+)\s*(?:\(\s*("(?:[^"]|"")+"|[^)\s]+)\s*\))?\s*(.*)$')


def format_foreign_key(col: ColumnDef) -> str:
    """``table(column) ON DELETE ...`` text for the Foreign Key cell."""
    if not col.fk_table:
        return ""
    text = col.fk_table + (f"({col.fk_column})" if col.fk_column else "")
    return f"{text} {col.fk_clause}".strip()


def parse_foreign_key(text: str) -> tuple[str, str, str]:
    """Split the Foreign Key cell into ``(table, column, clause)``."""
    match = _FK_RE.match(text)
    if not text.strip() or not match:
        return "", "", ""
    table, column, clause = match.groups()
    return table.strip('"'), (column or "").strip('"'), clause.strip()


class TableDialog(QDialog):
    """Edit the columns of a new or existing table.

    For an existing table the change is applied with the safe rebuild
    procedure, so the data is kept (see ``core.table_builder.alter_table``).
    """

    def __init__(self, ctx: AppContext, table: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.original_name = table
        self._extra_constraints: list[str] = []
        self._updating = False
        self.setWindowTitle(ui_text("Edit table definition") + " - " + table if table else ui_text("Edit table definition"))
        self.resize(980, 620)
        self._build_ui()
        if table:
            self._load(load_table_def(ctx.db, table))
        else:
            self.name_edit.setText("")
            self.add_column("id", "INTEGER", pk=True)
        self.update_preview()

    # ------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(ui_text("Table name"))
        self.name_edit.textChanged.connect(self.update_preview)
        self.without_rowid = QCheckBox(ui_text("Without Rowid"))
        self.without_rowid.toggled.connect(self.update_preview)
        self.strict = QCheckBox(ui_text("Strict"))
        self.strict.toggled.connect(self.update_preview)
        top = QHBoxLayout()
        top.addWidget(QLabel(ui_text("Table:")))
        top.addWidget(self.name_edit, 1)
        top.addWidget(self.without_rowid)
        top.addWidget(self.strict)

        add = QPushButton(ui_text("Add"))
        add.clicked.connect(lambda: self.add_column())
        remove = QPushButton(ui_text("Remove"))
        remove.clicked.connect(self.remove_column)
        up = QPushButton(ui_text("Move up"))
        up.clicked.connect(lambda: self.move_column(-1))
        down = QPushButton(ui_text("Move down"))
        down.clicked.connect(lambda: self.move_column(1))
        buttons_row = QHBoxLayout()
        for button in (add, remove, up, down):
            buttons_row.addWidget(button)
        buttons_row.addStretch()

        self.grid = QTableWidget(0, len(HEADERS))
        self.grid.setHorizontalHeaderLabels(HEADERS)
        for column, tip in enumerate(TOOLTIPS):
            self.grid.horizontalHeaderItem(column).setToolTip(tip)
        header = self.grid.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column in CHECKBOX_COLUMNS:
            header.resizeSection(column, 36)
        header.resizeSection(NAME, 150)
        header.resizeSection(TYPE, 110)
        header.setStretchLastSection(True)
        self.grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.verticalHeader().setVisible(False)
        self.grid.itemChanged.connect(self._on_item_changed)

        self.constraints_label = QLabel()
        self.constraints_label.setWordWrap(True)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        SqlHighlighter(self.preview.document(), dark=self.ctx.settings.theme == "dark")
        upper = QWidget()
        upper_layout = QVBoxLayout(upper)
        upper_layout.setContentsMargins(0, 0, 0, 0)
        upper_layout.addLayout(buttons_row)
        upper_layout.addWidget(self.grid)
        upper_layout.addWidget(self.constraints_label)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(upper)
        splitter.addWidget(self.preview)
        splitter.setSizes([380, 180])

        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                           | QDialogButtonBox.StandardButton.Cancel)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(splitter)
        layout.addWidget(self.button_box)

    def _load(self, table: TableDef) -> None:
        self.name_edit.setText(table.name)
        self.without_rowid.setChecked(table.without_rowid)
        self.strict.setChecked(table.strict)
        self._extra_constraints = list(table.constraints)
        for col in table.columns:
            self._add_row(col)
        if self._extra_constraints:
            self.constraints_label.setText("Table constraints kept as written: "
                                           + "; ".join(self._extra_constraints))

    # ---------------------------------------------------------- columns
    def add_column(self, name: str | None = None, col_type: str = "", pk: bool = False) -> None:
        """Append a new column row."""
        if name is None:
            existing = {self._text(r, NAME).lower() for r in range(self.grid.rowCount())}
            number = 1
            while f"field{number}" in existing:
                number += 1
            name = f"field{number}"
        self._add_row(ColumnDef(name, col_type, primary_key=pk))
        self.grid.selectRow(self.grid.rowCount() - 1)
        self.update_preview()

    def _add_row(self, col: ColumnDef) -> None:
        self._updating = True
        row = self.grid.rowCount()
        self.grid.insertRow(row)
        name_item = QTableWidgetItem(col.name)
        name_item.setData(Qt.ItemDataRole.UserRole, col.original_name)
        name_item.setData(Qt.ItemDataRole.UserRole + 1, col.extra)
        self.grid.setItem(row, NAME, name_item)
        type_combo = QComboBox()
        type_combo.setEditable(True)
        type_combo.addItems(list(COLUMN_TYPES))
        type_combo.setCurrentText(col.type)
        type_combo.currentTextChanged.connect(self.update_preview)
        self.grid.setCellWidget(row, TYPE, type_combo)
        flags = {NN: col.not_null, PK: col.primary_key, AI: col.autoincrement, UNIQUE: col.unique}
        for column, checked in flags.items():
            item = QTableWidgetItem()
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                          | Qt.ItemFlag.ItemIsSelectable)
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            self.grid.setItem(row, column, item)
        self.grid.setItem(row, DEFAULT, QTableWidgetItem(col.default))
        self.grid.setItem(row, CHECK, QTableWidgetItem(col.check))
        collate = QComboBox()
        collate.setEditable(True)
        collate.addItems(list(COLLATIONS))
        collate.setCurrentText(col.collate)
        collate.currentTextChanged.connect(self.update_preview)
        self.grid.setCellWidget(row, COLLATE, collate)
        self.grid.setItem(row, FOREIGN_KEY, QTableWidgetItem(format_foreign_key(col)))
        self._updating = False

    def remove_column(self) -> None:
        """Delete the selected column row."""
        row = self.grid.currentRow()
        if row >= 0:
            self.grid.removeRow(row)
            self.update_preview()

    def move_column(self, step: int) -> None:
        """Move the selected column up (-1) or down (+1)."""
        row = self.grid.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < self.grid.rowCount():
            return
        columns = self.columns()
        columns[row], columns[target] = columns[target], columns[row]
        self.grid.setRowCount(0)
        for col in columns:
            self._add_row(col)
        self.grid.selectRow(target)
        self.update_preview()

    def _text(self, row: int, column: int) -> str:
        widget = self.grid.cellWidget(row, column)
        if isinstance(widget, QComboBox):
            return widget.currentText().strip()
        item = self.grid.item(row, column)
        return item.text().strip() if item else ""

    def _checked(self, row: int, column: int) -> bool:
        item = self.grid.item(row, column)
        return bool(item) and item.checkState() == Qt.CheckState.Checked

    def columns(self) -> list[ColumnDef]:
        """The column definitions currently in the grid."""
        result = []
        for row in range(self.grid.rowCount()):
            name_item = self.grid.item(row, NAME)
            fk_table, fk_column, fk_clause = parse_foreign_key(self._text(row, FOREIGN_KEY))
            result.append(ColumnDef(
                name=self._text(row, NAME), type=self._text(row, TYPE),
                not_null=self._checked(row, NN), primary_key=self._checked(row, PK),
                autoincrement=self._checked(row, AI), unique=self._checked(row, UNIQUE),
                default=self._text(row, DEFAULT), check=self._text(row, CHECK),
                collate=self._text(row, COLLATE), fk_table=fk_table, fk_column=fk_column,
                fk_clause=fk_clause, extra=name_item.data(Qt.ItemDataRole.UserRole + 1) or "",
                original_name=name_item.data(Qt.ItemDataRole.UserRole),
            ))
        return result

    def table_def(self) -> TableDef:
        """The complete table definition from the dialog."""
        return TableDef(self.name_edit.text().strip(), self.columns(), self.without_rowid.isChecked(),
                        self.strict.isChecked(), self._extra_constraints)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating:
            return
        # Ticking AI implies PK and INTEGER, as in the original application.
        if item.column() == AI and item.checkState() == Qt.CheckState.Checked:
            self._updating = True
            self.grid.item(item.row(), PK).setCheckState(Qt.CheckState.Checked)
            combo = self.grid.cellWidget(item.row(), TYPE)
            if isinstance(combo, QComboBox):
                combo.setCurrentText("INTEGER")
            self._updating = False
        self.update_preview()

    # ---------------------------------------------------------- preview
    def update_preview(self) -> None:
        """Regenerate the CREATE TABLE statement shown at the bottom."""
        if self._updating or not hasattr(self, "preview"):
            return
        ok_button = self.button_box.button(QDialogButtonBox.StandardButton.Ok)
        try:
            table = self.table_def()
            if not table.name:
                table.name = "<table name>"
                ok_button.setEnabled(False)
            else:
                ok_button.setEnabled(True)
            self.preview.setPlainText(build_create_table(table))
        except ValueError as exc:
            ok_button.setEnabled(False)
            self.preview.setPlainText(f"-- {exc}")

    # ------------------------------------------------------------- apply
    def accept(self) -> None:  # noqa: D102 - Qt override
        table = self.table_def()
        try:
            if self.original_name is None:
                create_table(self.ctx.db, table)
                warnings: list[str] = []
            else:
                warnings = self._alter(table)
        except (DatabaseError, ValueError) as exc:
            QMessageBox.warning(self, ui_text("Edit table definition"), f"Error: {exc}")
            return
        if warnings:
            QMessageBox.information(self, ui_text("Edit table definition"), "\n".join(warnings))
        super().accept()

    def _alter(self, table: TableDef) -> list[str]:
        try:
            return alter_table(self.ctx.db, self.original_name or "", table)
        except PendingChangesError:
            answer = QMessageBox.question(
                self, ui_text("Edit table definition"),
                ui_text("Write pending changes before modifying this table?"))
            if answer != QMessageBox.StandardButton.Yes:
                raise DatabaseError("The table was not modified.") from None
            self.ctx.db.commit()
            return alter_table(self.ctx.db, self.original_name or "", table)
