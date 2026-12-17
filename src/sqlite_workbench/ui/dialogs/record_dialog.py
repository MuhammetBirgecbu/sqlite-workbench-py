"""Schema-driven record entry. An omitted value uses the column's SQL default."""
from sqlite_workbench.utils.i18n import label as ui_text
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QMessageBox, QScrollArea, QVBoxLayout, QWidget,
)

from sqlite_workbench.core.database import DatabaseError
from sqlite_workbench.core.schema import foreign_keys, primary_key_columns, table_columns
from sqlite_workbench.core.sqlutils import quote_identifier as q
from sqlite_workbench.models.table_model import TableModel


class RecordDialog(QDialog):
    def __init__(self, model: TableModel, parent=None):
        super().__init__(parent)
        self.model = model
        self.row = None
        self.setWindowTitle(ui_text("New record") + " — " + model.table)
        self.resize(510, 410)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(ui_text("Required fields are marked *. Leave optional fields blank for defaults.")))
        area = QScrollArea()
        area.setWidgetResizable(True)
        panel = QWidget()
        form = QFormLayout(panel)
        area.setWidget(panel)
        layout.addWidget(area)
        self.fields = {}
        self.required = set()
        links = {fk.from_columns[0]: fk for fk in foreign_keys(model.db, model.table)
                 if len(fk.from_columns) == 1}
        single_pk = len([c for c in model.columns if c.pk]) == 1
        for col in model.columns:
            if col.hidden:
                continue
            auto = single_pk and col.pk and col.type.upper() == "INTEGER" and model.key_columns == ["_rowid_"]
            required = col.not_null and col.default is None and not auto
            if required:
                self.required.add(col.name)
            hint = ui_text("Automatic") if auto else (col.default or col.type or "NULL")
            if col.name in links:
                link = links[col.name]
                widget = QComboBox()
                widget.setEditable(True)
                widget.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                widget.addItem("", None)
                widget.lineEdit().setPlaceholderText(link.table + " — " + ui_text("Choose or enter a key"))
                targets = primary_key_columns(model.db, link.table)
                key = link.to_columns[0] or (targets[0] if targets else None)
                label = next((c.name for c in table_columns(model.db, link.table)
                              if c.name != key and c.type.upper() == "TEXT"), key)
                if key:
                    for value, title in model.db.query(
                        f"SELECT {q(key)}, {q(label)} FROM {q(link.table)} ORDER BY 1 LIMIT 500"
                    ):
                        widget.addItem(str(value) if label == key else f"{value} — {title}", value)
            else:
                widget = QLineEdit()
                widget.setPlaceholderText(ui_text("Hex bytes") if col.type.upper() == "BLOB" else hint)
            self.fields[col.name] = widget
            form.addRow(col.name + (" *" if required else ""), widget)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self):
        values = {}
        for col in self.model.columns:
            if col.hidden:
                continue
            field = self.fields[col.name]
            if isinstance(field, QComboBox):
                text = field.currentText()
                i = field.findText(text)
                value = field.itemData(i) if i > 0 else text
            else:
                value = field.text()
            if value == "":
                if col.name in self.required:
                    raise ValueError(ui_text("Required field") + " - " + col.name)
                continue
            values[col.name] = bytes.fromhex(value) if col.type.upper() == "BLOB" and isinstance(value, str) else value
        return values

    def accept(self):
        try:
            self.row = self.model.insert_record(self.values())
        except (ValueError, DatabaseError, OverflowError) as exc:
            QMessageBox.warning(self, ui_text("New record"), str(exc))
            return
        super().accept()
