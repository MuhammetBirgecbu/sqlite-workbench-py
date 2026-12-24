"""The "Edit Pragmas" tab: a form with the common PRAGMA settings."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core import pragmas
from sqlite_workbench.core.database import DatabaseError, PendingChangesError
from sqlite_workbench.core.pragmas import PRAGMAS, PragmaSpec
from sqlite_workbench.ui.context import AppContext


class PragmasTab(QWidget):
    """Shows one editor per PRAGMA; "Save" writes only the changed values."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._editors: dict[str, QWidget] = {}
        self._loaded: dict[str, Any] = {}

        form_widget = QWidget()
        form = QFormLayout(form_widget)
        for spec in PRAGMAS:
            editor = self._make_editor(spec)
            editor.setToolTip(spec.description)
            label = QLabel(ui_text(spec.label))
            label.setToolTip(f"PRAGMA {spec.name}: {spec.description}")
            form.addRow(label, editor)
            self._editors[spec.name] = editor
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(form_widget)

        self.save_button = QPushButton(ui_text("Save"))
        self.save_button.setToolTip("Write the changed PRAGMA values to the database")
        self.save_button.clicked.connect(self.save)
        self.undo_button = QPushButton(ui_text("Undo"))
        self.undo_button.setToolTip("Reload the current values from the database")
        self.undo_button.clicked.connect(self.load)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.undo_button)
        buttons.addWidget(self.save_button)

        layout = QVBoxLayout(self)
        layout.addWidget(scroll)
        layout.addLayout(buttons)
        ctx.state_changed.connect(self._on_state_changed)
        self._on_state_changed()

    @staticmethod
    def _make_editor(spec: PragmaSpec) -> QWidget:
        if spec.kind == "bool":
            return QCheckBox()
        if spec.kind == "int":
            spin = QSpinBox()
            spin.setRange(-2_147_483_648, 2_147_483_647)
            return spin
        combo = QComboBox()
        combo.addItems(list(spec.choices))
        return combo

    def _on_state_changed(self) -> None:
        enabled = self.ctx.db.is_open and self.ctx.db.capabilities.pragmas
        self.setEnabled(enabled)
        if enabled and not self._loaded:
            self.load()
        if not enabled:
            self._loaded = {}

    def load(self) -> None:
        """Read all PRAGMA values from the database into the form."""
        if not self.ctx.db.is_open or not self.ctx.db.capabilities.pragmas:
            return
        self._loaded = pragmas.read_all(self.ctx.db)
        for spec in PRAGMAS:
            self._set_editor_value(spec, self._loaded.get(spec.name))
            self._editors[spec.name].setEnabled(not spec.read_only and not self.ctx.db.read_only)

    def _set_editor_value(self, spec: PragmaSpec, value: Any) -> None:
        editor = self._editors[spec.name]
        if isinstance(editor, QCheckBox):
            editor.setChecked(bool(value))
        elif isinstance(editor, QSpinBox):
            editor.setValue(int(value or 0))
        elif isinstance(editor, QComboBox):
            index = editor.findText(str(value or ""))
            if index < 0 and value is not None:
                editor.addItem(str(value))
                index = editor.count() - 1
            editor.setCurrentIndex(max(index, 0))

    def _editor_value(self, spec: PragmaSpec) -> Any:
        editor = self._editors[spec.name]
        if isinstance(editor, QCheckBox):
            return editor.isChecked()
        if isinstance(editor, QSpinBox):
            return editor.value()
        return editor.currentText()  # type: ignore[union-attr]

    def changed_values(self) -> dict[str, Any]:
        """PRAGMAs whose value in the form differs from the database."""
        changed = {}
        for spec in PRAGMAS:
            if spec.read_only:
                continue
            value = self._editor_value(spec)
            loaded = self._loaded.get(spec.name)
            if loaded is None and spec.kind == "bool" and not value:
                continue  # e.g. case_sensitive_like cannot be read back
            if value != loaded:
                changed[spec.name] = value
        return changed

    def save(self) -> None:
        """Write all changed values, asking to commit first where SQLite requires it."""
        changed = self.changed_values()
        if not changed:
            return
        needs_commit = [n for n in changed if pragmas.PRAGMA_BY_NAME[n].outside_transaction]
        if needs_commit and self.ctx.db.has_unsaved_changes:
            answer = QMessageBox.question(
                self, ui_text("Edit Pragmas"),
                "Setting " + ", ".join(needs_commit) + " requires writing all pending changes "
                "to the database first. Do you want to write them now?")
            if answer != QMessageBox.StandardButton.Yes:
                return
            try:
                self.ctx.db.commit()
            except DatabaseError as exc:
                QMessageBox.warning(self, ui_text("Write Changes"), str(exc))
                return
        errors = []
        for name, value in changed.items():
            try:
                pragmas.write_pragma(self.ctx.db, name, value)
            except (DatabaseError, PendingChangesError, ValueError) as exc:
                errors.append(f"{name}: {exc}")
        if errors:
            QMessageBox.warning(self, ui_text("Edit Pragmas"), "\n".join(errors))
        if not errors and {"auto_vacuum", "page_size"} & changed.keys():
            if QMessageBox.question(self, "Apply storage settings",
                    "These settings may require rebuilding the database. Run VACUUM now?") == QMessageBox.StandardButton.Yes:
                try:
                    self.ctx.db.execute("VACUUM")
                except DatabaseError as exc:
                    QMessageBox.warning(self, "VACUUM", str(exc))
        self.load()
