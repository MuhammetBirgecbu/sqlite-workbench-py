"""The "Edit Cell" dock: view and edit one value as text, hex, image or JSON."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QFontDatabase, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.models.table_model import TableModel

MODE_TEXT, MODE_HEX, MODE_IMAGE, MODE_JSON = range(4)
IMAGE_SIGNATURES = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM", b"RIFF")


def hex_dump(data: bytes, width: int = 16) -> str:
    """Classic hex dump: offset, hex bytes and printable characters."""
    lines = []
    for offset in range(0, len(data), width):
        chunk = data[offset:offset + width]
        hex_part = " ".join(f"{b:02x}" for b in chunk)
        text_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{offset:08x}  {hex_part:<{width * 3}} {text_part}")
    return "\n".join(lines)


def parse_hex(text: str) -> bytes:
    """Read bytes back from hex text; accepts plain hex or the hex dump format."""
    import re
    chunks = []
    for line in text.splitlines():
        match = re.fullmatch(r"[0-9a-fA-F]{8}  ((?:[0-9a-fA-F]{2} )*[0-9a-fA-F]{2})  .*", line)
        chunks.append(match.group(1) if match else line)
    return bytes.fromhex(" ".join(chunks))


def looks_like_image(data: bytes) -> bool:
    """True if the bytes start with a known image file signature."""
    return data.startswith(IMAGE_SIGNATURES)


class EditCellDock(QDockWidget):
    """Shows the current cell of the Browse Data grid (or a query result, read-only)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(ui_text("Edit Cell"), parent)
        self.setObjectName("EditCellDock")
        self._model: Any = None
        self._index = QModelIndex()
        self._value: Any = None
        self._dirty = False

        self.mode_combo = QComboBox()
        self.mode_combo.addItems([ui_text("Text"), ui_text("Binary"), ui_text("Image"), "JSON"])
        self.mode_combo.currentIndexChanged.connect(self._show_value)
        self.import_button = QPushButton(ui_text("Import"))
        self.import_button.setToolTip("Load the cell content from a file")
        self.import_button.clicked.connect(self.import_file)
        self.export_button = QPushButton(ui_text("Export"))
        self.export_button.setToolTip("Save the cell content to a file")
        self.export_button.clicked.connect(self.export_file)
        self.null_button = QPushButton(ui_text("Set as NULL"))
        self.null_button.clicked.connect(self.set_null)

        fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.text_edit = QPlainTextEdit()
        self.hex_edit = QPlainTextEdit()
        self.hex_edit.setFont(fixed)
        self.json_edit = QPlainTextEdit()
        self.json_edit.setFont(fixed)
        for editor in (self.text_edit, self.hex_edit, self.json_edit):
            editor.textChanged.connect(self._mark_dirty)
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image_scroll = QScrollArea()
        image_scroll.setWidgetResizable(True)
        image_scroll.setWidget(self.image_label)
        self.stack = QStackedWidget()
        for widget in (self.text_edit, self.hex_edit, image_scroll, self.json_edit):
            self.stack.addWidget(widget)

        self.info_label = QLabel()
        self.apply_button = QPushButton(ui_text("Apply"))
        self.apply_button.setToolTip("Write the edited value to the cell")
        self.apply_button.clicked.connect(self.apply)

        top = QHBoxLayout()
        top.addWidget(QLabel(ui_text("Mode:")))
        top.addWidget(self.mode_combo)
        top.addStretch()
        top.addWidget(self.import_button)
        top.addWidget(self.export_button)
        top.addWidget(self.null_button)
        bottom = QHBoxLayout()
        bottom.addWidget(self.info_label)
        bottom.addStretch()
        bottom.addWidget(self.apply_button)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(top)
        layout.addWidget(self.stack)
        layout.addLayout(bottom)
        self.setWidget(container)
        self.show_cell(None, QModelIndex())

    # ------------------------------------------------------------ state
    @property
    def editable(self) -> bool:
        """Only cells of an editable table in the Browse Data tab can be changed."""
        return isinstance(self._model, TableModel) and self._model.editable and self._index.isValid()

    def show_cell(self, model: Any, index: QModelIndex) -> None:
        """Display the value at ``index`` of ``model`` (a TableModel or ResultModel)."""
        self._model, self._index = model, index
        raw = model.raw_value(index.row(), index.column()) if model and index.isValid() else None
        if isinstance(raw, (bytearray, memoryview)):
            raw = bytes(raw)
        self._value = raw
        if isinstance(self._value, bytes):
            mode = MODE_IMAGE if looks_like_image(self._value) else MODE_HEX
        elif isinstance(self._value, (dict, list)):
            mode = MODE_JSON
        elif isinstance(self._value, str) and self._value.lstrip()[:1] in ("{", "["):
            mode = MODE_JSON if self._is_json(self._value) else MODE_TEXT
        else:
            mode = MODE_TEXT
        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentIndex(mode)
        self.mode_combo.blockSignals(False)
        self._show_value()
        for widget in (self.import_button, self.null_button, self.apply_button):
            widget.setEnabled(self.editable)
        self.export_button.setEnabled(index.isValid() and self._value is not None)
        for editor in (self.text_edit, self.hex_edit, self.json_edit):
            editor.setReadOnly(not self.editable)

    @staticmethod
    def _is_json(text: str) -> bool:
        try:
            json.loads(text)
        except ValueError:
            return False
        return True

    def _show_value(self) -> None:
        value, mode = self._value, self.mode_combo.currentIndex()
        self.stack.setCurrentIndex(mode)
        for editor in (self.text_edit, self.hex_edit, self.json_edit):
            editor.blockSignals(True)
        if mode == MODE_TEXT:
            if isinstance(value, bytes):
                self.text_edit.setPlainText(value.decode("utf-8", errors="replace"))
            elif isinstance(value, (dict, list)):
                self.text_edit.setPlainText(json.dumps(value, ensure_ascii=False))
            else:
                self.text_edit.setPlainText("" if value is None else str(value))
        elif mode == MODE_HEX:
            data = value if isinstance(value, bytes) else ("" if value is None else str(value)).encode()
            self.hex_edit.setPlainText(hex_dump(data))
        elif mode == MODE_IMAGE:
            pixmap = QPixmap()
            if isinstance(value, bytes) and pixmap.loadFromData(value):
                scale = max(1, min(8, 256 // max(pixmap.width(), pixmap.height(), 1)))
                self.image_label.setPixmap(pixmap.scaled(pixmap.width() * scale, pixmap.height() * scale))
            else:
                self.image_label.setPixmap(QPixmap())
                self.image_label.setText("The cell does not contain an image.")
        else:
            if isinstance(value, (dict, list)):
                pretty = json.dumps(value, indent=4, ensure_ascii=False)
            else:
                try:
                    pretty = json.dumps(json.loads(value), indent=4, ensure_ascii=False) if value else ""
                except (TypeError, ValueError):
                    pretty = "" if value is None else str(value)
            self.json_edit.setPlainText(pretty)
        for editor in (self.text_edit, self.hex_edit, self.json_edit):
            editor.blockSignals(False)
        self._dirty = False
        self._update_info()

    def _update_info(self) -> None:
        value = self._value
        if not self._index.isValid():
            self.info_label.setText(ui_text("No cell selected"))
        elif value is None:
            self.info_label.setText("NULL")
        elif isinstance(value, bytes):
            kind = ui_text("Image") if looks_like_image(value) else ui_text("Binary")
            self.info_label.setText(ui_text("{}, {} bytes").format(kind, len(value)))
        elif isinstance(value, bool):
            self.info_label.setText("Bool")
        elif isinstance(value, (int, float)):
            self.info_label.setText(f"{type(value).__name__.capitalize()}")
        elif isinstance(value, str):
            self.info_label.setText(ui_text("Text") + f" · {len(value)}")
        elif isinstance(value, (dict, list)):
            self.info_label.setText(f"JSON · {len(value)}")
        else:
            self.info_label.setText(type(value).__name__)
        if self._dirty:
            self.info_label.setText(self.info_label.text() + ui_text("  (edited, press Apply)"))

    def _mark_dirty(self) -> None:
        self._dirty = True
        self._update_info()

    # ---------------------------------------------------------- editing
    def _edited_value(self) -> Any:
        mode = self.mode_combo.currentIndex()
        if mode == MODE_HEX:
            return parse_hex(self.hex_edit.toPlainText())
        if mode == MODE_JSON:
            text = self.json_edit.toPlainText()
            json.loads(text)  # validate; raises ValueError on invalid JSON
            return json.dumps(json.loads(text), ensure_ascii=False, separators=(",", ":"))
        if mode == MODE_IMAGE:
            return self._value
        return self.text_edit.toPlainText()

    def apply(self) -> None:
        """Write the edited value back to the database."""
        if not self.editable:
            return
        try:
            value = self._edited_value()
        except ValueError as exc:
            QMessageBox.warning(self, ui_text("Edit Cell"), f"The value is not valid: {exc}")
            return
        self._write(value)

    def _write(self, value: Any) -> None:
        if self._model.set_value(self._index.row(), self._index.column(), value):
            self.show_cell(self._model, self._index)

    def set_null(self) -> None:
        """Store NULL in the cell."""
        if self.editable:
            self._write(None)

    def import_file(self) -> None:
        """Load a file's bytes into the cell (e.g. a picture into a BLOB column)."""
        if not self.editable:
            return
        path, _ = QFileDialog.getOpenFileName(self, ui_text("Choose a file to import"))
        if path:
            data = Path(path).read_bytes()
            try:
                text = data.decode("utf-8")
                value: Any = text if "\x00" not in text else data
            except UnicodeDecodeError:
                value = data
            column = self._model.columns[self._index.column()]
            if self.mode_combo.currentIndex() in (MODE_HEX, MODE_IMAGE) or column.type.upper() == "BLOB":
                value = data
            self._write(value)

    def export_file(self) -> None:
        """Save the cell content to a file."""
        value = self._value
        if value is None:
            return
        if isinstance(value, bytes):
            suffix = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"GIF8": ".gif", b"BM": ".bmp"}
            ext = next((e for sig, e in suffix.items() if value.startswith(sig)), ".bin")
        else:
            ext = ".json" if self.mode_combo.currentIndex() == MODE_JSON else ".txt"
        path, _ = QFileDialog.getSaveFileName(self, ui_text("Export cell content"), f"cell{ext}")
        if not path:
            return
        if isinstance(value, bytes):
            Path(path).write_bytes(value)
        else:
            text = self.json_edit.toPlainText() if ext == ".json" else str(value)
            Path(path).write_text(text, encoding="utf-8")
