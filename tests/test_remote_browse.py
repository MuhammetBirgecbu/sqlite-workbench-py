"""Browsing and plotting remote tables: row counts, paging, order and Decimal values."""

from __future__ import annotations

import os
from decimal import Decimal

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtWidgets import QApplication

from sqlite_workbench.core.drivers import ConnectParams
from sqlite_workbench.core.remote import RemoteDatabase
from sqlite_workbench.core.schema import Column
from sqlite_workbench.models.result_model import ResultModel
from sqlite_workbench.models.table_model import TableModel
from sqlite_workbench.ui.docks.plot_dock import PlotDock, to_number
from sqlite_workbench.ui.main_window import TAB_BROWSE
from test_remote_fake import FakeDriver, _FakeCursor
from test_remote_threads import connect, pump, win  # noqa: F401 - shared fixture

COLUMNS = [Column(0, "id", "integer", True, None, 1), Column(1, "author_id", "integer", True, None, 0)]


class PagedDriver(FakeDriver):
    """A table with ``actual`` rows whose catalog statistics claim ``estimate`` rows."""

    def __init__(self, actual: int, estimate: int | None) -> None:
        super().__init__()
        self.actual, self.estimate = actual, estimate
        self.pages: list[tuple[int, int]] = []
        self.fail_paging = False

    def estimate_row_count(self, table, schema=None):
        return self.estimate

    def execute(self, sql, params=()):
        if "count(*)" in sql:
            return _FakeCursor(["count"], [(self.actual,)])
        if "LIMIT %s OFFSET %s" in sql:
            limit, offset = params[-2:]
            if self.fail_paging and offset:
                raise RuntimeError("connection lost")
            self.history.append(sql)
            self.pages.append((limit, offset))
            return _FakeCursor(["id", "author_id"], [(i, i) for i in range(offset, min(self.actual, offset + limit))])
        return super().execute(sql, params)


def _model(actual: int, estimate: int | None) -> tuple[TableModel, PagedDriver, list[tuple[int, int]]]:
    driver = PagedDriver(actual, estimate)
    db = RemoteDatabase()
    db.connect(ConnectParams(kind="postgresql", database="d", user="u"), driver=driver)
    model = TableModel(db)
    inserted: list[tuple[int, int]] = []
    model.rowsInserted.connect(lambda _parent, first, last: inserted.append((last, model.rowCount() - 1)))
    model.set_table("books", COLUMNS)
    return model, driver, inserted


@pytest.mark.parametrize(("actual", "estimate"), [
    (1800, 1200),  # statistics too low: rows used to stay hidden
    (1100, 1350),  # too high: empty phantom rows used to appear
    (3000, 5000), (2000, 2000), (2000, 1000), (400, 5000), (0, 5000), (2500, None),
])
def test_every_row_is_reachable_whatever_the_statistics_say(actual: int, estimate: int | None) -> None:
    model, _driver, inserted = _model(actual, estimate)
    for _ in range(10):
        if not model.canFetchMore():
            break
        model.fetchMore()
    assert model.rowCount() == actual == model.total_rows
    assert not model.canFetchMore() and not model.total_is_estimated
    assert [model.raw_value(r, 0) for r in range(actual)] == list(range(actual))
    # Qt was told about exactly the rows that arrived
    assert all(announced == present for announced, present in inserted)


def test_failed_page_stops_paging_until_the_next_reload() -> None:
    model, driver, _inserted = _model(3000, None)
    errors: list[str] = []
    model.error.connect(errors.append)
    driver.fail_paging = True
    model.fetchMore()
    assert errors == ["connection lost"] and model.rowCount() == 1000
    assert not model.canFetchMore()
    driver.fail_paging = False
    model.reload()
    model.fetchMore()
    assert model.rowCount() == 2000


def test_remote_pages_are_ordered_by_primary_key() -> None:
    model, driver, _inserted = _model(10, None)
    assert 'ORDER BY "id" LIMIT' in driver.history[-1]
    model.sort(1, Qt.SortOrder.DescendingOrder)
    assert 'ORDER BY "author_id" DESC, "id" LIMIT' in driver.history[-1]
    model.sort(0, Qt.SortOrder.DescendingOrder)
    assert 'ORDER BY "id" DESC LIMIT' in driver.history[-1]
    model.set_table("view_without_key", [Column(0, "x", "integer", False, None, 0)])
    assert "ORDER BY" not in driver.history[-1]


def test_browse_tab_pages_in_the_background(win) -> None:  # noqa: F811
    driver = PagedDriver(actual=4200, estimate=2600)
    connect(win, driver)
    win.show()
    win.tabs.setCurrentIndex(TAB_BROWSE)
    tab = win.browse_tab
    assert pump(lambda: tab.model.rowCount() == 1000)
    assert tab.status_label.text().endswith("~2600")

    # Only one page at a time is requested, however often Qt asks
    tab.model.fetchMore()
    tab.model.fetchMore()
    assert not tab.model.canFetchMore() and tab.model.rowCount() == 1000
    assert pump(lambda: tab.model.rowCount() == 2000)
    assert driver.pages[-2:] == [(1000, 0), (1000, 1000)]

    tab.go_to_row(2600)
    assert pump(lambda: tab.view.currentIndex().row() == 2599)
    assert pump(lambda: (tab.model.fetchMore(), not tab.model.total_is_estimated)[1])
    assert tab.model.rowCount() == 4200 == tab.view.verticalHeader().count()
    assert tab.status_label.text().endswith("/ 4200")
    win.hide()


def test_page_of_the_previous_table_is_dropped(win) -> None:  # noqa: F811
    connect(win, PagedDriver(actual=3000, estimate=None))
    model = win.browse_tab.model
    assert pump(lambda: model.rowCount() == 1000)
    model.fetchMore()
    model.reload()  # e.g. the user picked another table meanwhile
    model.fetchMore()
    assert pump(lambda: win.ctx.worker.wait_for_idle(0) and model.canFetchMore())
    assert model.rowCount() == 1000
    assert [model.raw_value(r, 0) for r in range(1000)] == list(range(1000))


def test_decimal_values_can_be_plotted() -> None:
    _app = QApplication.instance() or QApplication([])
    assert to_number(Decimal("8294.80")) == 8294.8
    assert to_number(Decimal("NaN")) is None and to_number(Decimal("sNaN")) is None
    model = ResultModel()
    model.set_result(["ay", "gelir"], [("2026-01", Decimal("10.5")), ("2026-02", Decimal("20.5"))])
    dock = PlotDock()
    dock.show()
    try:
        dock.set_model(model)
        assert dock._checked_y() == [1]
        assert len(dock.figure.axes) == 1
    finally:
        dock.hide()
        dock.deleteLater()


def test_parent_index_has_no_rows_to_fetch() -> None:
    model, _driver, _inserted = _model(3000, None)
    child = model.index(0, 0, QModelIndex())
    assert not model.canFetchMore(child)
