"""Export dialogs: tables to CSV or JSON files, and the database to an SQL file."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from pathlib import Path

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core.database import DatabaseError
from sqlite_workbench.core.exporters import CsvExportOptions, export_csv, export_json, export_sql
from sqlite_workbench.ui.context import AppContext

FORMAT_CSV, FORMAT_JSON, FORMAT_SQL = "csv", "json", "sql"
TITLES = {FORMAT_CSV: "Export data as CSV", FORMAT_JSON: "Export data as JSON",
          FORMAT_SQL: "Export SQL"}
NEWLINES = {"Windows: CR+LF (\\r\\n)": "\r\n", "Unix: LF (\\n)": "\n"}


class ExportDialog(QDialog):
    """Select tables and options, then pick the target file(s)."""

    def __init__(self, ctx: AppContext, fmt: str, preselect: str | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.fmt = fmt
        self.setWindowTitle(ui_text(TITLES[fmt]))
        self.resize(520, 460)

        names = ctx.table_and_view_names() if fmt != FORMAT_SQL else [
            obj.name for obj in (ctx.schema.tables if ctx.schema else [])]
        self.table_list = QListWidget()
        self.table_list.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.table_list.addItems(names)
        for i in range(self.table_list.count()):
            item = self.table_list.item(i)
            select_everything = preselect is None and fmt == FORMAT_SQL
            item.setSelected(select_everything or item.text() == preselect)
        select_all = QPushButton(ui_text("Select All"))
        select_all.clicked.connect(self.table_list.selectAll)
        deselect = QPushButton(ui_text("Deselect All"))
        deselect.clicked.connect(self.table_list.clearSelection)
        list_buttons = QHBoxLayout()
        list_buttons.addWidget(select_all)
        list_buttons.addWidget(deselect)
        list_buttons.addStretch()

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(ui_text("Tables:") if fmt == FORMAT_SQL else ui_text("Tables and views:")))
        layout.addWidget(self.table_list)
        layout.addLayout(list_buttons)
        form = QFormLayout()
        if fmt == FORMAT_CSV:
            self.header_check = QCheckBox(ui_text("Column names in first line"))
            self.header_check.setChecked(True)
            self.separator_combo = QComboBox()
            self.separator_combo.setEditable(True)
            self.separator_combo.addItems([",", ";", "Tab", "|"])
            self.quote_combo = QComboBox()
            self.quote_combo.setEditable(True)
            self.quote_combo.addItems(['"', "'", "(none)"])
            self.newline_combo = QComboBox()
            self.newline_combo.addItems(list(NEWLINES))
            form.addRow("", self.header_check)
            self.encoding_combo = QComboBox()
            self.encoding_combo.addItems(["utf-8-sig", "utf-8", "cp1254"])
            form.addRow(ui_text("Encoding:"), self.encoding_combo)
            form.addRow(ui_text("Field separator:"), self.separator_combo)
            form.addRow(ui_text("Quote character:"), self.quote_combo)
            form.addRow(ui_text("New line characters:"), self.newline_combo)
        elif fmt == FORMAT_JSON:
            self.pretty_check = QCheckBox(ui_text("Pretty print"))
            self.pretty_check.setChecked(True)
            form.addRow("", self.pretty_check)
        else:
            self.content_combo = QComboBox()
            self.content_combo.addItems([ui_text("Export schema and data"), ui_text("Export schema only"),
                                         ui_text("Export data only")])
            self.keep_schema_check = QCheckBox(ui_text("Keep old schema (CREATE TABLE IF NOT EXISTS)"))
            form.addRow(ui_text("Content:"), self.content_combo)
            form.addRow("", self.keep_schema_check)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_tables(self) -> list[str]:
        """Selected names in list order."""
        return [self.table_list.item(i).text() for i in range(self.table_list.count())
                if self.table_list.item(i).isSelected()]

    def _csv_options(self) -> CsvExportOptions:
        separator = self.separator_combo.currentText()
        quote = self.quote_combo.currentText()
        return CsvExportOptions(
            separator="\t" if separator == "Tab" else (separator[:1] or ","),
            quote="" if quote == "(none)" else quote[:1],
            include_header=self.header_check.isChecked(),
            encoding=self.encoding_combo.currentText(),
            newline=NEWLINES[self.newline_combo.currentText()],
        )

    def accept(self) -> None:  # noqa: D102 - Qt override
        tables = self.selected_tables()
        if not tables:
            QMessageBox.warning(self, self.windowTitle(), ui_text("Please select at least one table."))
            return
        try:
            message = self._export(tables)
        except (DatabaseError, OSError, UnicodeError) as exc:
            QMessageBox.warning(self, self.windowTitle(), ui_text("Export failed:\n{}").format(exc))
            return
        if message:
            QMessageBox.information(self, self.windowTitle(), message)
            super().accept()

    def _ask_file(self, suggestion: str, file_filter: str) -> str:
        start = str(Path(self.ctx.settings.default_directory) / suggestion)
        path, _ = QFileDialog.getSaveFileName(self, ui_text("Choose a file name"), start, file_filter)
        return path

    def _export(self, tables: list[str]) -> str:
        """Run the export; returns a success message ('' if the user cancelled)."""
        db = self.ctx.db
        if self.fmt == FORMAT_CSV:
            if len(tables) == 1:
                path = self._ask_file(f"{tables[0]}.csv", "CSV files (*.csv);;All files (*)")
                if not path:
                    return ""
                options = self._csv_options()
                rows = self.ctx.run(lambda: export_csv(db, tables[0], path, options))
                return ui_text("Export completed: {} rows written.").format(rows)
            folder = QFileDialog.getExistingDirectory(self, ui_text("Choose a folder for the CSV files"),
                                                      self.ctx.settings.default_directory)
            if not folder:
                return ""
            options = self._csv_options()
            total = self.ctx.run(
                lambda: sum(export_csv(db, t, Path(folder) / f"{t}.csv", options) for t in tables))
            return ui_text("Export completed: {} files, {} rows.").format(len(tables), total)
        if self.fmt == FORMAT_JSON:
            db_path = getattr(db, "path", None)
            name = tables[0] if len(tables) == 1 else (Path(str(db_path)).stem if db_path else "export")
            path = self._ask_file(f"{name}.json", "JSON files (*.json);;All files (*)")
            if not path:
                return ""
            indent = 2 if self.pretty_check.isChecked() else None
            rows = self.ctx.run(lambda: export_json(db, tables, path, indent=indent))
            return ui_text("Export completed: {} rows written.").format(rows)
        db_path = getattr(db, "path", None)
        name = Path(str(db_path)).stem if db_path else "dump"
        path = self._ask_file(f"{name}.sql", "SQL files (*.sql);;All files (*)")
        if not path:
            return ""
        content = self.content_combo.currentIndex()
        all_tables = len(tables) == self.table_list.count()
        export_sql(db, path, None if all_tables else tables, include_schema=content in (0, 1),
                   include_data=content in (0, 2), keep_old_schema=self.keep_schema_check.isChecked())
        return ui_text("Export completed.")
