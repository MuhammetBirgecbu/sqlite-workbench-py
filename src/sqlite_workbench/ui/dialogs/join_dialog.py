"""Visual multi-table JOIN query builder dialog."""

from __future__ import annotations

from collections import Counter
import sqlite3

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
    suggest_joins,
)
from sqlite_workbench.core.schema import Schema
from sqlite_workbench.utils.i18n import label as ui_text


_BASE = 0  # key of the base table; every row has its own key
_KEY_ROLE = Qt.ItemDataRole.UserRole + 1


def _join_types(dialect: Dialect) -> list[str]:
    old_sqlite = dialect is SQLITE_DIALECT and sqlite3.sqlite_version_info < (3, 39)
    return [name for name in JOIN_TYPES if not (old_sqlite and name == "RIGHT JOIN")]


class _JoinRow(QWidget):
    """One editable JOIN row in :class:`JoinDialog`.

    Rows refer to each other by ``key``, not by name: a table keeps its links and
    checked columns when it gets an alias.
    """

    def __init__(self, dialog: JoinDialog, table_names: list[str], key: int) -> None:
        super().__init__(dialog)
        self._dialog = dialog
        self.key = key
        self._updating = False
        self._auto_alias = ""
        self._more_columns: tuple[tuple[str, str], ...] = ()
        self._refs: list[tuple[int, str, str]] = []
        self._left: tuple[int, str] | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)

        self.type_combo = QComboBox()
        self.type_combo.addItems(_join_types(dialog.dialect))

        self.left_table_combo = QComboBox()
        self.left_col_combo = QComboBox()

        self.right_table_combo = QComboBox()
        self.right_table_combo.addItems(table_names)
        self.right_col_combo = QComboBox()
        self.more_label = QLabel()  # further columns of a multi-column key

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
        layout.addWidget(self.more_label)
        layout.addWidget(self.alias_edit)
        layout.addWidget(self.remove_button)

        self.type_combo.currentIndexChanged.connect(self._on_changed)
        self.left_table_combo.currentIndexChanged.connect(self._on_left_table_changed)
        self.left_col_combo.currentIndexChanged.connect(self._on_column_changed)
        self.right_table_combo.currentIndexChanged.connect(self._on_right_table_changed)
        self.right_col_combo.currentIndexChanged.connect(self._on_column_changed)
        self.alias_edit.textChanged.connect(self._on_changed)
        self.remove_button.clicked.connect(lambda: self._dialog.remove_join_row(self))

    def _on_changed(self) -> None:
        if not self._updating:
            self._dialog.on_structure_changed()

    def _on_column_changed(self) -> None:
        if not self._updating:
            self._set_more_columns(())
            self._dialog.on_structure_changed()

    def _on_left_table_changed(self) -> None:
        if self._updating:
            return
        # The user chose this table, so only its own keys are considered.
        self._link(self._refs[self.left_table_combo.currentIndex()][:1])
        self._dialog.on_structure_changed()

    def _on_right_table_changed(self) -> None:
        if self._updating:
            return
        self._link()
        self._dialog.on_structure_changed()

    def _set_more_columns(self, pairs: tuple[tuple[str, str], ...]) -> None:
        self._more_columns = pairs
        self.more_label.setText(f"+ {len(pairs)}" if pairs else "")
        self.more_label.setToolTip("\n".join(f"{left} = {right}" for left, right in pairs))

    def set_available_left_tables(self, refs: list[tuple[int, str, str]]) -> None:
        """Update the ``(key, ref_name, actual_table)`` options and keep the link if it still exists."""
        self._refs = refs
        index = next((i for i, (key, _name, actual) in enumerate(refs) if (key, actual) == self._left), None)
        self._updating = True
        try:
            self.left_table_combo.clear()
            self.left_table_combo.addItems([name for _key, name, _actual in refs])
            if index is not None:
                self.left_table_combo.setCurrentIndex(index)
        finally:
            self._updating = False
        if index is None:
            self._link()

    def set_auto_alias(self, alias: str) -> None:
        """Name a repeated table automatically, without replacing a name the user typed."""
        if self.alias_edit.text().strip() in ("", self._auto_alias) and self.alias_edit.text() != alias:
            self._updating = True
            try:
                self.alias_edit.setText(alias)
            finally:
                self._updating = False
            self._auto_alias = alias

    def ref_name(self) -> str:
        return self.alias_edit.text().strip() or self.right_table_combo.currentText()

    def _link(self, keys: tuple[int, ...] | None = None) -> None:
        """Join along a foreign key to one of the left tables (``keys``: only to these).

        Without a foreign key the columns stay empty: guessing would give a wrong result.
        """
        if not self._refs:
            return
        right_table = self.right_table_combo.currentText()
        refs = [i for i, ref in enumerate(self._refs) if keys is None or ref[0] in keys]
        suggestions = suggest_joins(self._dialog.schema, [self._refs[i][2] for i in refs], right_table)
        left, pairs = suggestions[0] if suggestions else (None, ())
        index = next((i for i in refs if self._refs[i][2] == left), refs[0])
        self._updating = True
        try:
            self.left_table_combo.setCurrentIndex(index)
            self._left = (self._refs[index][0], self._refs[index][2])
            for combo, table, column in (
                (self.left_col_combo, self._left[1], pairs[0][0] if pairs else ""),
                (self.right_col_combo, right_table, pairs[0][1] if pairs else ""),
            ):
                combo.clear()
                combo.addItems(self._dialog.columns_for_table(table))
                combo.setCurrentIndex(combo.findText(column, Qt.MatchFlag.MatchFixedString) if column else -1)
            self._set_more_columns(pairs[1:])
        finally:
            self._updating = False

    def initialize(self, right_table: str) -> None:
        """Select ``right_table`` and link it to the tables before it."""
        self._updating = True
        try:
            self.right_table_combo.setCurrentText(right_table)
        finally:
            self._updating = False
        self._link()

    def to_clause(self) -> JoinClause:
        return JoinClause(
            table=self.right_table_combo.currentText(),
            join_type=self.type_combo.currentText(),
            left_table=self.left_table_combo.currentText(),
            left_column=self.left_col_combo.currentText(),
            right_column=self.right_col_combo.currentText(),
            alias=self.alias_edit.text().strip() or None,
            more_columns=self._more_columns,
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
        self._last_key = _BASE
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
        used = [actual for _key, _name, actual in self._refs()]
        unused = [name for name in self._table_names if name not in used]
        related = (name for name in unused if suggest_joins(self.schema, used, name))
        right_table = next(related, unused[0] if unused else self._table_names[0])

        self._last_key += 1
        row = _JoinRow(self, self._table_names, self._last_key)
        self._rows.append(row)
        self.joins_layout.insertWidget(self.joins_layout.count() - 1, row)
        self._sync_left_tables()
        row.initialize(right_table)
        self._refresh_all()

    def remove_join_row(self, row: _JoinRow) -> None:
        if row in self._rows:
            self._rows.remove(row)
            self.joins_layout.removeWidget(row)
            row.deleteLater()
            self._refresh_all()

    def on_structure_changed(self) -> None:
        self._refresh_all()

    def _refs(self) -> list[tuple[int, str, str]]:
        """``(key, name in the query, actual table)`` of the base table and every row."""
        base = self.base_table_combo.currentText()
        return [(_BASE, base, base)] + [
            (row.key, row.ref_name(), row.right_table_combo.currentText()) for row in self._rows]

    def _sync_left_tables(self) -> None:
        names = {self.base_table_combo.currentText().lower()}
        for row in self._rows:
            table = row.right_table_combo.currentText()
            alias, number = "", 2
            while (alias or table).lower() in names:
                alias, number = f"{table}_{number}", number + 1
            row.set_auto_alias(alias)
            names.add(row.ref_name().lower())
        refs = self._refs()
        for position, row in enumerate(self._rows, start=1):
            row.set_available_left_tables(refs[:position])

    def _refresh_columns_list(self) -> None:
        items = [self.columns_list.item(i) for i in range(self.columns_list.count())]
        checked = {tuple(item.data(_KEY_ROLE)) for item in items if item.checkState() == Qt.CheckState.Checked}
        self.columns_list.blockSignals(True)
        try:
            self.columns_list.clear()
            for key, ref_name, actual_table in self._refs():
                for col_name in self.columns_for_table(actual_table):
                    item = QListWidgetItem(f"{ref_name}.{col_name}")
                    item.setData(Qt.ItemDataRole.UserRole, (ref_name, col_name))
                    item.setData(_KEY_ROLE, (key, actual_table, col_name))
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked if (key, actual_table, col_name) in checked
                                       else Qt.CheckState.Unchecked)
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
        items = [self.columns_list.item(i) for i in range(self.columns_list.count())]
        pairs = [item.data(Qt.ItemDataRole.UserRole) for item in items
                 if item.checkState() == Qt.CheckState.Checked]
        # Two result columns called "id" cannot be told apart (or exported as JSON).
        repeated = Counter(col_name.lower() for _ref, col_name in pairs)
        selected = [
            SelectedColumn(ref_name, col_name, f"{ref_name}_{col_name}" if repeated[col_name.lower()] > 1 else None)
            for ref_name, col_name in pairs]
        return JoinSpec(
            from_table=self.base_table_combo.currentText(),
            joins=[row.to_clause() for row in self._rows],
            columns=selected,
            schema_name=self.schema_name,
            limit=self.limit_spin.value() if self.limit_check.isChecked() else None,
        )

    def _problem(self) -> str:
        """What the user still has to fix, or an empty string."""
        names = {self.base_table_combo.currentText().lower()}
        for row in self._rows:
            name = row.ref_name()
            if name.lower() in names:
                return ui_text("The name {} is used twice. Enter another alias.").format(name)
            names.add(name.lower())
            if row.left_col_combo.currentIndex() < 0 or row.right_col_combo.currentIndex() < 0:
                return ui_text("Choose the columns that link {} to the other tables.").format(name)
        return ""

    def _update_preview(self) -> None:
        try:
            if problem := self._problem():
                raise ValueError(problem)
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
