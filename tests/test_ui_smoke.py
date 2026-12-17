"""Smoke tests for the user interface (run without a screen via the offscreen platform)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from sqlite_workbench.ui.main_window import MainWindow  # noqa: E402
from sqlite_workbench.utils.settings import Settings  # noqa: E402


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


@pytest.fixture
def window(app: QApplication, tmp_path: Path) -> Iterator[MainWindow]:
    settings = Settings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    win = MainWindow(settings)
    yield win
    win.ctx.db.close()
    win.deleteLater()


def test_open_sample_database(window: MainWindow, file_db_path: Path) -> None:
    assert window.open_database(str(file_db_path))
    assert window.structure_tab.tree.topLevelItemCount() == 4
    window.browse_table("books")
    assert window.browse_tab.model.total_rows == 14
    assert window.browse_tab.model.columnCount() == 7


def test_browse_edit_and_revert(window: MainWindow, file_db_path: Path) -> None:
    window.open_database(str(file_db_path))
    window.browse_table("authors")
    model = window.browse_tab.model
    assert model.set_value(0, 1, "Changed")
    assert window.ctx.db.has_unsaved_changes
    assert window.actions["write"].isEnabled()
    window.ctx.db.rollback()
    window.browse_tab.reload()
    assert model.raw_value(0, 1) == "Orhan Pamuk"


def test_browse_filter_and_sort(window: MainWindow, file_db_path: Path) -> None:
    window.open_database(str(file_db_path))
    window.browse_table("books")
    model = window.browse_tab.model
    model.set_filter(5, "romance")  # genre column
    assert model.total_rows == 4
    model.sort(4)  # price ascending
    prices = [model.raw_value(r, 4) for r in range(model.rowCount())]
    assert prices == sorted(prices)


def test_execute_sql_tab(window: MainWindow, file_db_path: Path) -> None:
    window.open_database(str(file_db_path))
    editor = window.sql_tab.current_editor()
    editor.setPlainText("CREATE TABLE t (x); INSERT INTO t VALUES (1), (2); SELECT * FROM t;")
    window.sql_tab.execute_all()
    assert window.sql_tab.result_model.rowCount() == 2
    assert "t" in window.ctx.table_and_view_names()


def test_lazy_loading(window: MainWindow, tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "big.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE big (n INTEGER)")
    conn.executemany("INSERT INTO big VALUES (?)", ((i,) for i in range(5000)))
    conn.commit()
    conn.close()
    window.open_database(str(path))
    window.browse_table("big")
    model = window.browse_tab.model
    assert model.total_rows == 5000
    assert model.rowCount() == model.CHUNK_SIZE
    model.ensure_loaded(4321)
    assert model.raw_value(4321, 0) == 4321


@pytest.fixture
def file_db_path(tmp_path: Path) -> Path:
    from create_sample_db import create_sample_db

    return create_sample_db(tmp_path / "bookstore.db", customers=20, orders=30)
