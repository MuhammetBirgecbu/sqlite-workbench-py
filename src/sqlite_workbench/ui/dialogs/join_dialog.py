"""Visual multi-table JOIN query builder dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core.dialects import Dialect, SQLITE_DIALECT
from sqlite_workbench.core.join_builder import (
    JOIN_TYPES,
    JoinClause,
    JoinSpec,
    SelectedColumn,
    build_join_sql,
    suggest_join_pairs,
)
from sqlite_workbench.core.schema import Schema
from sqlite_workbench.utils.i18n import label as ui_text


class _JoinRow(QWidget):
    """One editable JOIN row in :class:`JoinDialog`."""

    def __init__(self, dialog: JoinDialog, table_names: list[str]) -> None:
        super().__init__(dialog)
        self._dialog = dialog
        self._updating = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)

        self.type_combo = QComboBox()
        self.type_combo.addItems(list(JOIN_TYPES))

        self.left_table_combo = QComboBox()
        self.left_col_combo = QComboBox()

        self.right_table_combo = QComboBox()
        self.right_table_combo.addItems(table_names)
        self.right_col_combo = QComboBox()

        self.alias_edit = QLineEdit()
        self.alias_edit.setPlaceholderText(ui_text("Alias (optional)"))
        self.alias_edit.setMaximumWidth(110)

        self.remove_button = QPushButton("×")
        self.remove_button.setFixedWidth(28)
        self.remove_button.setToolTip(ui_text("Remove join"))

        layout.addWidget(self.type_combo)
        layout.addWidget(self.right_table_combo)
        layout.addWidget(QLabel("ON"))
        layout.addWidget(self.left_table_combo)
        layout.addWidget(QLabel("."))
        layout.addWidget(self.left_col_combo)
        layout.addWidget(QLabel("="))
        layout.addWidget(self.right_col_combo)
        layout.addWidget(self.alias_edit)
        layout.addWidget(self.remove_button)

        self.type_combo.currentIndexChanged.connect(self._on_changed)
        self.left_table_combo.currentIndexChanged.connect(self._on_left_table_changed)
        self.left_col_combo.currentIndexChanged.connect(self._on_changed)
        self.right_table_combo.currentIndexChanged.connect(self._on_right_table_changed)
        self.right_col_combo.currentIndexChanged.connect(self._on_changed)
        self.alias_edit.textChanged.connect(self._on_changed)
        self.remove_button.clicked.connect(lambda: self._dialog.remove_join_row(self))

    def _on_changed(self) -> None:
        if not self._updating:
            self._dialog.on_structure_changed()

    def _on_left_table_changed(self) -> None:
        if self._updating:
            return
        self._populate_left_columns()
        self._apply_fk_suggestion()
        self._dialog.on_structure_changed()

    def _on_right_table_changed(self) -> None:
        if self._updating:
            return
        self._populate_right_columns()
        self._apply_fk_suggestion()
        self._dialog.on_structure_changed()

    def set_available_left_tables(self, refs: list[tuple[str, str]]) -> None:
        """Update available ``(ref_name, actual_table)`` options for the left side."""
        current = self.left_table_combo.currentText()
        self._updating = True
        try:
            self.left_table_combo.clear()
            for ref_name, actual_table in refs:
                self.left_table_combo.addItem(ref_name, actual_table)
            idx = self.left_table_combo.findText(current)
            if idx >= 0:
                self.left_table_combo.setCurrentIndex(idx)
            elif self.left_table_combo.count() > 0:
                self.left_table_combo.setCurrentIndex(0)
            self._populate_left_columns()
        finally:
            self._updating = False

    def _populate_left_columns(self) -> None:
        actual = self.left_table_combo.currentData() or self.left_table_combo.currentText()
        current = self.left_col_combo.currentText()
        self.left_col_combo.clear()
        self.left_col_combo.addItems(self._dialog.columns_for_table(str(actual)))
        idx = self.left_col_combo.findText(current)
        if idx >= 0:
            self.left_col_combo.setCurrentIndex(idx)

    def _populate_right_columns(self) -> None:
        right_tbl = self.right_table_combo.currentText()
        current = self.right_col_combo.currentText()
        self.right_col_combo.clear()
        self.right_col_combo.addItems(self._dialog.columns_for_table(right_tbl))
        idx = self.right_col_combo.findText(current)
        if idx >= 0:
            self.right_col_combo.setCurrentIndex(idx)

    def _apply_fk_suggestion(self) -> None:
        right_tbl = self.right_table_combo.currentText()
        refs = [
            (self.left_table_combo.itemText(i), str(self.left_table_combo.itemData(i)))
            for i in range(self.left_table_combo.count())
        ]
        actual_tables = [actual for _ref, actual in refs]
        suggestions = suggest_join_pairs(self._dialog.schema, actual_tables, right_tbl)
        if not suggestions:
            return
        left_actual, left_col, right_col = suggestions[0]
        self._updating = True
        try:
            for ref_name, actual in refs:
                if actual.lower() == left_actual.lower():
                    idx = self.left_table_combo.findText(ref_name)
                    if idx >= 0:
                        self.left_table_combo.setCurrentIndex(idx)
                        self._populate_left_columns()
                    break
            l_idx = self.left_col_combo.findText(left_col)
            if l_idx >= 0:
                self.left_col_combo.setCurrentIndex(l_idx)
            r_idx = self.right_col_combo.findText(right_col)
            if r_idx >= 0:
                self.right_col_combo.setCurrentIndex(r_idx)
        finally:
            self._updating = False

    def initialize(self, default_right_table: str) -> None:
        """Populate initial columns and apply FK suggestion for ``default_right_table``."""
        self._updating = True
        try:
            idx = self.right_table_combo.findText(default_right_table)
            if idx >= 0:
                self.right_table_combo.setCurrentIndex(idx)
            self._populate_right_columns()
        finally:
            self._updating = False
        self._apply_fk_suggestion()

    def to_clause(self) -> JoinClause:
        return JoinClause(
            table=self.right_table_combo.currentText(),
            join_type=self.type_combo.currentText(),
            left_table=self.left_table_combo.currentText(),
            left_column=self.left_col_combo.currentText(),
            right_column=self.right_col_combo.currentText(),
            alias=self.alias_edit.text().strip() or None,
        )


class JoinDialog(QDialog):
    """Build a 2+ table JOIN query visually with live SQL preview."""

    def __init__(
        self,
        schema: Schema,
        dialect: Dialect = SQLITE_DIALECT,
        schema_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.schema = schema
        self.dialect = dialect
        self.schema_name = schema_name
        self._table_names = [obj.name for obj in schema.tables + schema.views]
        self._rows: list[_JoinRow] = []
        self._sql = ""
        self.run_immediately = False

        self.setWindowTitle(ui_text("Join Tables"))
        self.resize(860, 620)
        self._build_ui()
        if self._table_names:
            self.add_join_row()
        self._refresh_all()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        # Base table + optional LIMIT
        top_row = QHBoxLayout()
        top_row.addWidget(QLabel(ui_text("Base table:")))
        self.base_table_combo = QComboBox()
        self.base_table_combo.addItems(self._table_names)
        self.base_table_combo.currentIndexChanged.connect(self.on_structure_changed)
        top_row.addWidget(self.base_table_combo, 1)

        self.limit_check = QCheckBox(ui_text("Limit:"))
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(1, 1_000_000)
        self.limit_spin.setValue(500)
        self.limit_spin.setEnabled(False)
        self.limit_check.toggled.connect(self.limit_spin.setEnabled)
        self.limit_check.toggled.connect(self._update_preview)
        self.limit_spin.valueChanged.connect(self._update_preview)
        top_row.addWidget(self.limit_check)
        top_row.addWidget(self.limit_spin)

        self.add_join_button = QPushButton("+ " + ui_text("Add join"))
        self.add_join_button.clicked.connect(self.add_join_row)
        self.add_join_button.setEnabled(bool(self._table_names))
        top_row.addWidget(self.add_join_button)
        root.addLayout(top_row)

        # Chained joins area
        self.joins_container = QWidget()
        self.joins_layout = QVBoxLayout(self.joins_container)
        self.joins_layout.setContentsMargins(4, 4, 4, 4)
        self.joins_layout.setSpacing(4)
        self.joins_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.joins_container)
        scroll.setMinimumHeight(130)
        scroll.setMaximumHeight(200)
        root.addWidget(scroll)

        # Columns selector + SQL preview side-by-side
        mid = QHBoxLayout()

        col_box = QVBoxLayout()
        col_header = QHBoxLayout()
        col_header.addWidget(QLabel(ui_text("Columns:")))
        self.select_all_btn = QPushButton(ui_text("Select all"))
        self.clear_cols_btn = QPushButton(ui_text("Clear"))
        self.select_all_btn.clicked.connect(lambda: self._set_all_columns(True))
        self.clear_cols_btn.clicked.connect(lambda: self._set_all_columns(False))
        col_header.addStretch(1)
        col_header.addWidget(self.select_all_btn)
        col_header.addWidget(self.clear_cols_btn)
        col_box.addLayout(col_header)

        self.columns_list = QListWidget()
        self.columns_list.itemChanged.connect(self._update_preview)
        col_box.addWidget(self.columns_list)
        mid.addLayout(col_box, 1)

        preview_box = QVBoxLayout()
        preview_box.addWidget(QLabel(ui_text("SQL preview:")))
        self.preview_edit = QPlainTextEdit()
        self.preview_edit.setReadOnly(True)
        preview_box.addWidget(self.preview_edit)
        mid.addLayout(preview_box, 2)

        root.addLayout(mid, 1)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        # Bottom action buttons
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton(ui_text("Cancel"))
        self.cancel_button.clicked.connect(self.reject)
        self.insert_button = QPushButton(ui_text("Insert into SQL"))
        self.insert_button.clicked.connect(self._on_insert)
        self.run_button = QPushButton(ui_text("Run"))
        self.run_button.setDefault(True)
        self.run_button.clicked.connect(self._on_run)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.insert_button)
        buttons.addWidget(self.run_button)
        root.addLayout(buttons)

    def columns_for_table(self, table_name: str) -> list[str]:
        obj = self.schema.find(table_name)
        return [col.name for col in obj.columns] if obj is not None else []

    def add_join_row(self) -> None:
        if not self._table_names:
            return
        row = _JoinRow(self, self._table_names)
        self._rows.append(row)
        self.joins_layout.insertWidget(self.joins_layout.count() - 1, row)
        self._sync_left_tables()

        used = {self.base_table_combo.currentText()} | {r.right_table_combo.currentText() for r in self._rows[:-1]}
        default_right = next((t for t in self._table_names if t not in used), self._table_names[0])
        if default_right in used and not row.alias_edit.text().strip():
            row.alias_edit.setText(f"t{len(self._rows) + 1}")
        row.initialize(default_right)
        self._refresh_columns_list()
        self._update_preview()

    def remove_join_row(self, row: _JoinRow) -> None:
        if row in self._rows:
            self._rows.remove(row)
            self.joins_layout.removeWidget(row)
            row.deleteLater()
            self._refresh_all()

    def on_structure_changed(self) -> None:
        self._refresh_all()

    def _sync_left_tables(self) -> None:
        base = self.base_table_combo.currentText()
        refs: list[tuple[str, str]] = [(base, base)] if base else []
        for row in self._rows:
            row.set_available_left_tables(list(refs))
            right_tbl = row.right_table_combo.currentText()
            ref_name = row.alias_edit.text().strip() or right_tbl
            if right_tbl:
                refs.append((ref_name, right_tbl))

    def _refresh_columns_list(self) -> None:
        prev_checked: set[tuple[str, str]] = set()
        for i in range(self.columns_list.count()):
            item = self.columns_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                prev_checked.add(item.data(Qt.ItemDataRole.UserRole))

        self.columns_list.blockSignals(True)
        try:
            self.columns_list.clear()
            base = self.base_table_combo.currentText()
            refs: list[tuple[str, str]] = [(base, base)] if base else []
            for row in self._rows:
                right_tbl = row.right_table_combo.currentText()
                ref_name = row.alias_edit.text().strip() or right_tbl
                if right_tbl:
                    refs.append((ref_name, right_tbl))

            for ref_name, actual_table in refs:
                for col_name in self.columns_for_table(actual_table):
                    item = QListWidgetItem(f"{ref_name}.{col_name}")
                    item.setData(Qt.ItemDataRole.UserRole, (ref_name, col_name))
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    checked = (ref_name, col_name) in prev_checked
                    item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                    self.columns_list.addItem(item)
        finally:
            self.columns_list.blockSignals(False)

    def _set_all_columns(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.columns_list.blockSignals(True)
        try:
            for i in range(self.columns_list.count()):
                self.columns_list.item(i).setCheckState(state)
        finally:
            self.columns_list.blockSignals(False)
        self._update_preview()

    def _refresh_all(self) -> None:
        self._sync_left_tables()
        self._refresh_columns_list()
        self._update_preview()

    def _build_spec(self) -> JoinSpec:
        selected: list[SelectedColumn] = []
        for i in range(self.columns_list.count()):
            item = self.columns_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                ref_name, col_name = item.data(Qt.ItemDataRole.UserRole)
                selected.append(SelectedColumn(table=ref_name, column=col_name))
        return JoinSpec(
            from_table=self.base_table_combo.currentText(),
            joins=[row.to_clause() for row in self._rows],
            columns=selected,
            schema_name=self.schema_name,
            limit=self.limit_spin.value() if self.limit_check.isChecked() else None,
        )

    def _update_preview(self) -> None:
        try:
            sql = build_join_sql(self._build_spec(), self.dialect)
        except ValueError as exc:
            self._sql = ""
            self.preview_edit.setPlainText("")
            self.status_label.setText(str(exc))
            self.insert_button.setEnabled(False)
            self.run_button.setEnabled(False)
            return
        self._sql = sql
        self.preview_edit.setPlainText(sql)
        self.status_label.setText("")
        self.insert_button.setEnabled(True)
        self.run_button.setEnabled(True)

    def generated_sql(self) -> str:
        return self._sql

    def _on_insert(self) -> None:
        if self._sql:
            self.run_immediately = False
            self.accept()

    def _on_run(self) -> None:
        if self._sql:
            self.run_immediately = True
            self.accept()
