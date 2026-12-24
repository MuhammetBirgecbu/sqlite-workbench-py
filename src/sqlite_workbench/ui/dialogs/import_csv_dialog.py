"""The "Import CSV file" dialog with a live preview."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

import re
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core.database import DatabaseError
from sqlite_workbench.core.importers import CsvOptions, import_csv, read_csv, sniff_separator
from sqlite_workbench.ui.context import AppContext

SEPARATORS = {",": ",", ";": ";", "Tab": "\t", "|": "|"}
QUOTES = {'"': '"', "'": "'", "(none)": ""}
ENCODINGS = ("utf-8", "utf-16", "cp1254", "latin-1", "cp1252")
PREVIEW_ROWS = 50


def table_name_from_path(path: str) -> str:
    """Suggest a table name from a file name (``my data.csv`` -> ``my_data``)."""
    stem = Path(path).stem
    name = re.sub(r"\W+", "_", stem).strip("_")
    return name or "imported"


class ImportCsvDialog(QDialog):
    """Choose CSV options, check the preview and import into a (new) table."""

    def __init__(self, ctx: AppContext, path: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.path = path
        self.imported_rows = 0
        self.setWindowTitle(ui_text("Import CSV file") + " - " + Path(path).name)
        self.resize(760, 560)

        self.table_edit = QLineEdit(table_name_from_path(path))
        self.header_check = QCheckBox(ui_text("Column names in first line"))
        self.header_check.setChecked(True)
        self.trim_check = QCheckBox(ui_text("Trim fields"))
        self.trim_check.setChecked(True)
        self.separator_combo = QComboBox()
        self.separator_combo.setEditable(True)
        self.separator_combo.addItems(list(SEPARATORS))
        self.quote_combo = QComboBox()
        self.quote_combo.setEditable(True)
        self.quote_combo.addItems(list(QUOTES))
        self.encoding_combo = QComboBox()
        self.encoding_combo.setEditable(True)
        self.encoding_combo.addItems(list(ENCODINGS))
        guessed = sniff_separator(path)
        label = next((k for k, v in SEPARATORS.items() if v == guessed), ",")
        self.separator_combo.setCurrentText(label)

        form = QFormLayout()
        form.addRow(ui_text("Table name:"), self.table_edit)
        form.addRow("", self.header_check)
        form.addRow(ui_text("Field separator:"), self.separator_combo)
        form.addRow(ui_text("Quote character:"), self.quote_combo)
        form.addRow(ui_text("Encoding:"), self.encoding_combo)
        form.addRow("", self.trim_check)
        self.preview = QTableWidget()
        self.preview.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.preview)
        layout.addWidget(buttons)

        for combo in (self.separator_combo, self.quote_combo, self.encoding_combo):
            combo.currentTextChanged.connect(self.update_preview)
        for check in (self.header_check, self.trim_check):
            check.toggled.connect(self.update_preview)
        self.update_preview()

    def options(self) -> CsvOptions:
        """The CSV options chosen in the dialog."""
        separator = self.separator_combo.currentText()
        quote = self.quote_combo.currentText()
        return CsvOptions(
            separator=SEPARATORS.get(separator, separator[:1] or ","),
            quote=QUOTES.get(quote, quote[:1]),
            encoding=self.encoding_combo.currentText() or "utf-8",
            has_header=self.header_check.isChecked(),
            trim_fields=self.trim_check.isChecked(),
        )

    def update_preview(self) -> None:
        """Show the first rows as they would be imported."""
        try:
            header, rows = read_csv(self.path, self.options(), max_rows=PREVIEW_ROWS)
        except (LookupError, OSError, ValueError) as exc:
            self.preview.setRowCount(0)
            self.preview.setColumnCount(1)
            self.preview.setHorizontalHeaderLabels([ui_text("Cannot read file: {}").format(exc)])
            return
        self.preview.setColumnCount(len(header))
        self.preview.setHorizontalHeaderLabels(header)
        self.preview.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                self.preview.setItem(r, c, QTableWidgetItem(value))
        self.preview.resizeColumnsToContents()

    def accept(self) -> None:  # noqa: D102 - Qt override
        table = self.table_edit.text().strip()
        if not table:
            QMessageBox.warning(self, ui_text("Import CSV"), "Please enter a table name.")
            return
        existing = {name.lower() for name in self.ctx.table_and_view_names()}
        if table.lower() in existing:
            answer = QMessageBox.question(
                self, ui_text("Import CSV"),
                ui_text("Append to existing table {}?").format(table))
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            self.imported_rows = import_csv(self.ctx.db, self.path, table, self.options())
        except (DatabaseError, LookupError, OSError, ValueError) as exc:
            QMessageBox.warning(self, ui_text("Import CSV"), ui_text("Import failed:\n{}").format(exc))
            return
        super().accept()
