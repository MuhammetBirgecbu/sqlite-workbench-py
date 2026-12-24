"""Tests for rich Python value types returned by PostgreSQL and MySQL drivers."""

from __future__ import annotations

import base64
import csv
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import io
import json
import os
from uuid import UUID

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from sqlite_workbench.core.database import Database
from sqlite_workbench.core.exporters import CsvExportOptions, _json_value, write_csv
from sqlite_workbench.models.formatting import cell_data, display_text
from sqlite_workbench.models.result_model import ResultModel
from sqlite_workbench.ui.docks.edit_cell_dock import MODE_HEX, MODE_IMAGE, MODE_JSON, EditCellDock


def test_display_and_alignment_of_remote_types() -> None:
    uid = UUID("12345678-1234-5678-1234-567812345678")
    dt = datetime(2026, 12, 24, 19, 30, 5)
    d = date(2026, 12, 24)
    tm = time(19, 30, 5)
    td = timedelta(hours=2, minutes=15)
    dec = Decimal("1234.56")
    mv = memoryview(b"\x01\x02\x03")

    assert display_text(True) == "true"
    assert display_text(False) == "false"
    assert cell_data(True, Qt.ItemDataRole.TextAlignmentRole) is None

    assert display_text(dec) == "1234.56"
    assert cell_data(dec, Qt.ItemDataRole.TextAlignmentRole) == int(
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    )

    assert display_text(dt) == "2026-12-24 19:30:05"
    assert display_text(d) == "2026-12-24"
    assert display_text(tm) == "19:30:05"
    assert display_text(td) == str(td)
    assert display_text(uid) == "12345678-1234-5678-1234-567812345678"
    assert display_text({"k": "değer"}) == '{"k": "değer"}'
    assert display_text([1, 2]) == "[1, 2]"
    assert display_text(mv) == "BLOB (3 bytes)"
    assert cell_data(mv, Qt.ItemDataRole.EditRole) == "010203"


def test_result_model_sort_handles_all_remote_types() -> None:
    rows = [
        (Decimal("19.99"), datetime(2026, 5, 1, 10, 0), {"b": 2}, memoryview(b"zz"), True),
        (None, None, None, None, None),
        (Decimal("2.50"), datetime(2026, 1, 1, 8, 0), {"a": 1}, memoryview(b"aa"), False),
    ]
    model = ResultModel(["price", "created_at", "meta", "raw", "active"], list(rows))
    for col in range(5):
        model.sort(col, Qt.SortOrder.AscendingOrder)
        assert model.raw_value(0, col) is None
    model.sort(0, Qt.SortOrder.AscendingOrder)
    assert [model.raw_value(i, 0) for i in range(3)] == [None, Decimal("2.50"), Decimal("19.99")]


def test_csv_and_json_serialization_of_remote_types() -> None:
    uid = UUID("12345678-1234-5678-1234-567812345678")
    row = (
        Decimal("99.9500"),
        datetime(2026, 12, 24, 10, 20, 30),
        date(2026, 12, 24),
        uid,
        {"tags": ["sql", "pg"]},
        memoryview(b"hello"),
        True,
    )
    cols = ["price", "dt", "d", "uid", "meta", "blob", "flag"]

    buf = io.StringIO()
    write_csv(buf, cols, [row], CsvExportOptions(newline="\n"))
    parsed_csv = list(csv.reader(io.StringIO(buf.getvalue())))
    assert parsed_csv[0] == cols
    assert parsed_csv[1] == [
        "99.9500",
        "2026-12-24 10:20:30",
        "2026-12-24",
        str(uid),
        '{"tags": ["sql", "pg"]}',
        b"hello".hex(),
        "true",
    ]

    record = {c: _json_value(v) for c, v in zip(cols, row)}
    dumped = json.loads(json.dumps(record, ensure_ascii=False))
    assert dumped["price"] == "99.9500"
    assert dumped["dt"] == "2026-12-24 10:20:30"
    assert dumped["d"] == "2026-12-24"
    assert dumped["uid"] == str(uid)
    assert dumped["meta"] == {"tags": ["sql", "pg"]}
    assert base64.b64decode(dumped["blob"]) == b"hello"
    assert dumped["flag"] is True


def test_edit_cell_dock_handles_memoryview_json_and_datetime() -> None:
    app = QApplication.instance() or QApplication([])
    dock = EditCellDock()
    try:
        png_bytes = b"\x89PNG\r\n\x1a\nfake"
        model = ResultModel(
            ["jsonb_col", "bytea_col", "img_col", "dt_col", "dec_col"],
            [({"city": "İzmir"}, memoryview(b"\xde\xad"), memoryview(png_bytes), datetime(2026, 1, 2, 3, 4), Decimal("7.5"))],
        )

        dock.show_cell(model, model.index(0, 0))
        assert dock.mode_combo.currentIndex() == MODE_JSON
        assert '"İzmir"' in dock.json_edit.toPlainText()

        dock.show_cell(model, model.index(0, 1))
        assert dock.mode_combo.currentIndex() == MODE_HEX
        assert "de ad" in dock.hex_edit.toPlainText()

        dock.show_cell(model, model.index(0, 2))
        assert dock.mode_combo.currentIndex() == MODE_IMAGE

        dock.show_cell(model, model.index(0, 3))
        assert "datetime" in dock.info_label.text()

        dock.show_cell(model, model.index(0, 4))
        assert "Decimal" in dock.info_label.text()
    finally:
        dock.deleteLater()
        app.processEvents()


def test_sqlite_schema_populates_table_foreign_keys(file_db: Database) -> None:
    schema = file_db.load_schema()
    books = schema.find("books")
    assert books is not None
    assert any(fk.table == "authors" and fk.from_columns == ["author_id"] for fk in books.foreign_keys)
