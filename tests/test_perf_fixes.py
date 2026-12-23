"""Tests for SQL result column sizing and redundant row-count avoidance."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from sqlite_workbench.models.table_model import TableModel
from sqlite_workbench.ui.context import AppContext
from sqlite_workbench.ui.tabs.sql_tab import SqlTab
from sqlite_workbench.utils.settings import Settings


def test_sort_skips_count_query(db):
    logged: list[str] = []
    db.add_log_listener(lambda sql, _src: logged.append(sql))

    model = TableModel(db)
    model.set_table("people")
    assert model.total_rows == 3
    assert any("count(*)" in sql.lower() for sql in logged)

    logged.clear()
    model.sort(2, Qt.SortOrder.DescendingOrder)
    assert model.total_rows == 3
    assert not any("count(*)" in sql.lower() for sql in logged)
    ages = [model.raw_value(i, 2) for i in range(model.rowCount())]
    assert ages == sorted(ages, key=lambda v: (v is not None, v or 0), reverse=True)

    logged.clear()
    model.reload()
    assert any("count(*)" in sql.lower() for sql in logged)


def test_resize_result_columns_samples_and_clamps(db, tmp_path):
    _app = QApplication.instance() or QApplication([])
    settings = Settings(QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat))
    ctx = AppContext(settings)
    ctx.db = db
    tab = SqlTab(ctx)

    try:
        rows = [(i, "short", "x" * 2000) for i in range(1000)]
        tab.result_model.set_result(["id", "label", "wide"], rows)

        accessed_rows: set[int] = set()
        original_data = tab.result_model.data

        def tracked_data(index, role=Qt.ItemDataRole.DisplayRole):
            if index.isValid():
                accessed_rows.add(index.row())
            return original_data(index, role)

        tab.result_model.data = tracked_data  # type: ignore[method-assign]
        tab._resize_result_columns(sample_rows=50, min_width=60, max_width=360)

        assert max(accessed_rows) < 50
        assert tab.result_view.columnWidth(0) >= 60
        assert tab.result_view.columnWidth(2) == 360
    finally:
        tab.deleteLater()
        _app.processEvents()
