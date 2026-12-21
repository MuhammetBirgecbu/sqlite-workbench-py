"""Tests that drive the dialogs and docks without showing them on screen."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from sqlite_workbench.core.schema import create_statement, table_columns  # noqa: E402
from sqlite_workbench.ui.dialogs.import_csv_dialog import ImportCsvDialog  # noqa: E402
from sqlite_workbench.ui.dialogs.index_dialog import IndexDialog  # noqa: E402
from sqlite_workbench.ui.dialogs.table_dialog import (  # noqa: E402
    AI,
    NAME,
    TableDialog,
    parse_foreign_key,
)
from sqlite_workbench.ui.docks.edit_cell_dock import hex_dump, parse_hex  # noqa: E402
from sqlite_workbench.ui.main_window import MainWindow  # noqa: E402
from sqlite_workbench.utils.settings import Settings  # noqa: E402


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


@pytest.fixture
def window(app: QApplication, tmp_path: Path) -> Iterator[MainWindow]:
    from create_sample_db import create_sample_db

    settings = Settings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    settings.language = "en"  # Verify English dialog labels.
    win = MainWindow(settings)
    win.open_database(str(create_sample_db(tmp_path / "bookstore.db", customers=20, orders=30)))
    yield win
    win.ctx.db.close()
    win.deleteLater()


def test_create_table_dialog(window: MainWindow) -> None:
    dialog = TableDialog(window.ctx, parent=window)
    dialog.name_edit.setText("tags")
    dialog.add_column()
    dialog.grid.item(1, NAME).setText("label")
    dialog.grid.item(0, AI).setCheckState(Qt.CheckState.Checked)
    assert 'CREATE TABLE "tags"' in dialog.preview.toPlainText()
    assert "AUTOINCREMENT" in dialog.preview.toPlainText()
    dialog.accept()
    assert [c.name for c in table_columns(window.ctx.db, "tags")] == ["id", "label"]


def test_modify_table_dialog_keeps_data(window: MainWindow) -> None:
    before = window.ctx.db.query("SELECT id, title FROM books ORDER BY id")
    dialog = TableDialog(window.ctx, "books", parent=window)
    dialog.grid.item(1, NAME).setText("book_title")  # rename "title"
    dialog.add_column()
    dialog.accept()
    after = window.ctx.db.query("SELECT id, book_title FROM books ORDER BY id")
    assert after == before
    assert "field1" in create_statement(window.ctx.db, "books")
    window.write_changes()
    assert not window.ctx.db.has_unsaved_changes


def test_index_dialog(window: MainWindow) -> None:
    dialog = IndexDialog(window.ctx, "customers", parent=window)
    dialog.name_edit.setText("idx_customers_city")
    dialog.columns_grid.item(3, 0).setCheckState(Qt.CheckState.Checked)  # city
    assert "ON \"customers\" (\"city\")" in dialog.preview.toPlainText()
    dialog.accept()
    assert create_statement(window.ctx.db, "idx_customers_city")


def test_import_csv_dialog(window: MainWindow, tmp_path: Path) -> None:
    path = tmp_path / "prices.csv"
    path.write_text("item;price\napple;1.5\npear;2\n", encoding="utf-8")
    dialog = ImportCsvDialog(window.ctx, str(path), window)
    assert dialog.separator_combo.currentText() == ";"
    assert dialog.preview.rowCount() == 2
    dialog.accept()
    assert window.ctx.db.query("SELECT item, price FROM prices") == [("apple", 1.5), ("pear", 2.0)]


def test_pragmas_tab_saves_changes(window: MainWindow) -> None:
    tab = window.pragmas_tab
    tab.load()
    tab._editors["user_version"].setValue(42)  # noqa: SLF001
    assert tab.changed_values() == {"user_version": 42}
    tab.save()
    window.write_changes()
    assert window.ctx.db.query_value("PRAGMA user_version") == 42


def test_project_save_and_open(window: MainWindow, tmp_path: Path) -> None:
    window.sql_tab.current_editor().setPlainText("SELECT 1;")
    window.project_path = str(tmp_path / "demo.swproj")
    window.save_project()
    window.close_database()
    assert window.open_project(str(tmp_path / "demo.swproj"))
    assert window.sql_tab.current_editor().toPlainText() == "SELECT 1;"


def test_edit_cell_blob_round_trip(window: MainWindow) -> None:
    window.browse_table("books")
    model = window.browse_tab.model
    dock = window.edit_cell_dock
    index = model.index(0, 6)  # cover BLOB
    dock.show_cell(model, index)
    assert dock.mode_combo.currentText() == "Image"
    dock.mode_combo.setCurrentText("Binary")
    original = model.raw_value(0, 6)
    assert parse_hex(dock.hex_edit.toPlainText()) == original
    dock.set_null()
    assert model.raw_value(0, 6) is None


def test_hex_helpers() -> None:
    data = bytes(range(40))
    assert parse_hex(hex_dump(data)) == data
    assert parse_hex("de ad BE EF") == b"\xde\xad\xbe\xef"


def test_parse_foreign_key_cell() -> None:
    assert parse_foreign_key("authors(id)") == ("authors", "id", "")
    assert parse_foreign_key('"my table"("x") ON DELETE CASCADE') == ("my table", "x", "ON DELETE CASCADE")
    assert parse_foreign_key("") == ("", "", "")
