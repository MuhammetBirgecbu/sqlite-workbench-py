"""Simple actions on large local tables must not make the window wait.

These tests count the expensive work instead of measuring time, so they do not
depend on the speed of the computer.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QTabBar

from sqlite_workbench.ui.docks.plot_dock import MAX_BAR_PATCHES
from sqlite_workbench.ui.main_window import MainWindow
from sqlite_workbench.ui.tabs.browse_tab import INSTANT_SEARCH_ROWS
from sqlite_workbench.utils.settings import Settings

BIG = INSTANT_SEARCH_ROWS + 5000


@pytest.fixture
def win(tmp_path: Path) -> Iterator[MainWindow]:
    app = QApplication.instance() or QApplication([])
    window = MainWindow(Settings(QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)))
    window.ctx.sqlite_db.create(tmp_path / "big.db")
    db = window.ctx.db
    db.execute("CREATE TABLE big (id INTEGER PRIMARY KEY, name TEXT, price REAL)")
    db.executemany("INSERT INTO big VALUES (?, ?, ?)", ((i, f"item {i}", i / 7) for i in range(1, BIG + 1)))
    db.execute("CREATE TABLE small (id INTEGER PRIMARY KEY, name TEXT)")
    db.executemany("INSERT INTO small (name) VALUES (?)", [("ada",), ("alan",), ("grace",)])
    db.commit()
    window.show()
    window.ctx.refresh_schema()
    window.browse_table("big")
    settle()
    yield window
    window.ctx.db.close()
    window.deleteLater()
    app.processEvents()


def settle(seconds: float = 0.0) -> None:
    end = time.monotonic() + seconds
    QApplication.processEvents()
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def record(monkeypatch, target, name: str) -> list[tuple]:
    calls: list[tuple] = []
    original = getattr(target, name)
    monkeypatch.setattr(target, name, lambda *args: (calls.append(args), original(*args))[1])
    return calls


def test_chart_behind_another_dock_tab_costs_nothing(win, monkeypatch) -> None:
    assert win.plot_dock.isVisible() and not win.plot_dock.is_shown  # hidden behind "Edit Cell"
    queries = record(monkeypatch, win.browse_tab.model, "plot_rows")
    win.browse_table("small")
    win.browse_table("big")
    win.browse_tab.model.sort(2, Qt.SortOrder.DescendingOrder)
    settle(0.4)
    assert queries == []

    win.show_plot()  # looking at it draws the current table
    settle(0.4)
    assert queries and win.plot_dock.is_shown and len(win.plot_dock.figure.axes) == 1


def test_clicking_the_chart_tab_draws_the_current_table(win) -> None:
    bar, index = next((bar, i) for bar in win.findChildren(QTabBar) for i in range(bar.count())
                      if bar.tabText(i) == win.plot_dock.windowTitle())
    assert not win.plot_dock.figure.axes
    bar.setCurrentIndex(index)
    settle(0.4)
    assert win.plot_dock.is_shown and len(win.plot_dock.figure.axes) == 1

    bar.setCurrentIndex(0)
    win.browse_table("small")
    settle(0.4)
    bar.setCurrentIndex(index)  # the chart of the previous table must not stay
    settle(0.4)
    assert len(win.plot_dock.figure.axes[0].patches) == 3


def test_thousands_of_bars_are_one_object_with_the_same_extent(win) -> None:
    win.show_plot()
    settle(0.4)
    dock = win.plot_dock
    dock.type_combo.setCurrentIndex(2)
    axes = dock.figure.axes[0]
    assert len(axes.patches) == 0 and len(axes.collections) == 1
    assert len(axes.collections[0].get_paths()) == 10000 > MAX_BAR_PATCHES
    box = axes.collections[0].get_datalim(axes.transData)
    assert box.y0 == 0 and box.y1 == pytest.approx(10000 / 7)
    assert box.x0 == pytest.approx(-0.4) and box.x1 == pytest.approx(9999.4)

    win.browse_table("small")
    settle(0.4)
    assert len(dock.figure.axes[0].patches) == 3  # few bars stay ordinary bars


def test_visible_chart_is_drawn_once_after_a_burst_of_changes(win, monkeypatch) -> None:
    win.show_plot()
    settle(0.4)
    queries = record(monkeypatch, win.browse_tab.model, "plot_rows")
    for order in (Qt.SortOrder.DescendingOrder, Qt.SortOrder.AscendingOrder) * 3:
        win.browse_tab.model.sort(1, order)
    assert queries == []
    settle(0.4)
    assert len(queries) == 1


def test_typing_searches_a_large_table_once(win, monkeypatch) -> None:
    tab = win.browse_tab
    searches = record(monkeypatch, tab.model, "search_all")
    for end in range(1, len("item 2499") + 1):
        tab.search.setText("item 2499"[:end])
    assert searches == []
    settle(0.5)
    assert searches == [("item 2499",)]
    assert tab.model.total_rows == 11  # 2499 and 24990 ... 24999

    tab.search.setText("item 7")
    tab.search.returnPressed.emit()  # Enter does not wait
    assert searches[-1] == ("item 7",)


@pytest.mark.parametrize(("text", "expected"), [
    ("ADA", ["ada"]), ("50%", ["50% off"]), ("a_b", ["a_b"]), ("c\\d", ["c\\d"]), ("3.5", ["3.5 as number"]),
    ("İzmir", ["İzmir"]),
])
def test_search_treats_wildcards_literally_and_ignores_case(win, text, expected) -> None:
    db = win.ctx.db
    db.execute("CREATE TABLE words (word TEXT, value)")
    db.executemany("INSERT INTO words VALUES (?, ?)", [
        ("ada", 1), ("50% off", 2), ("500", 3), ("a_b", 4), ("axb", 5), ("c\\d", 6), ("3.5 as number", 3.5),
        ("İzmir", None), ("blob", b"\x00\xff")])
    win.ctx.refresh_schema()
    win.browse_table("words")
    model = win.browse_tab.model
    model.search_all(text)
    assert [model.raw_value(r, 0) for r in range(model.rowCount())] == expected


def test_small_tables_are_searched_immediately(win) -> None:
    win.browse_table("small")
    win.browse_tab.search.setText("ada")
    assert win.browse_tab.model.total_rows == 1


def test_switching_tables_or_clearing_filters_drops_a_waiting_search(win) -> None:
    tab = win.browse_tab
    tab.search.setText("item 1")
    win.browse_table("small")
    settle(0.5)
    assert tab.model.total_rows == 3 and tab.model.search == ""

    win.browse_table("big")
    tab.search.setText("item 1")
    tab.clear_filters()
    settle(0.5)
    assert tab.search.text() == "" and tab.model.total_rows == BIG


def test_going_to_the_end_of_a_sorted_table_reads_one_page(win) -> None:
    tab = win.browse_tab
    tab.model.sort(2, Qt.SortOrder.DescendingOrder)
    selects: list[str] = []
    win.ctx.db.add_log_listener(lambda sql, _source: selects.append(sql))
    tab.go_to_row(BIG)
    assert tab.view.currentIndex().row() == BIG - 1 and tab.model.rowCount() == BIG
    assert len([s for s in selects if s.startswith("SELECT") and '"big"' in s]) == 1


def test_selective_search_scans_the_table_only_once(win) -> None:
    selects: list[str] = []
    win.ctx.db.add_log_listener(lambda sql, _source: selects.append(sql))
    win.browse_tab.model.search_all("item 24999")
    assert win.browse_tab.model.total_rows == 1
    assert not any("count(*)" in s for s in selects)
    win.browse_tab.model.search_all("item")  # more than one page: the exact number needs a count
    assert win.browse_tab.model.total_rows == BIG
