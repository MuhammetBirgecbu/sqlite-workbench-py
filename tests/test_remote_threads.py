"""A remote connection belongs to the worker thread: no freezes, races or stray cancels."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QProgressDialog, QPushButton

from sqlite_workbench.core.database import DatabaseError
from sqlite_workbench.core.dialects import MYSQL_DIALECT, POSTGRES_DIALECT
from sqlite_workbench.ui.dialogs.export_dialog import FORMAT_CSV, ExportDialog
from sqlite_workbench.ui.main_window import TAB_BROWSE, MainWindow
from sqlite_workbench.ui.worker import RemoteWorker
from sqlite_workbench.utils.connections import ConnectionProfile
from sqlite_workbench.utils.settings import Settings
from test_remote_fake import FakeDriver, _FakeCursor


class TrackingDriver(FakeDriver):
    """Records which thread uses the connection and whether two calls ever overlap."""

    def __init__(self, mysql: bool = False, slow: float = 0.0) -> None:
        super().__init__(dialect=MYSQL_DIALECT if mysql else POSTGRES_DIALECT,
                         supports_schemas=not mysql, ddl_auto_commits=mysql)
        self.slow = slow
        self.gui_calls: list[str] = []
        self.overlaps: list[str] = []
        self.cancel_threads: list[bool] = []
        self._lock = threading.Lock()

    def _track(self, name: str, call, *args):
        if threading.current_thread() is threading.main_thread():
            self.gui_calls.append(name)
        free = self._lock.acquire(blocking=False)
        if not free:
            self.overlaps.append(name)
        try:
            time.sleep(self.slow if "slow" in name else 0.002)
            return call(*args)
        finally:
            if free:
                self._lock.release()

    def connect(self, params):
        return self._track("connect", super().connect, params)

    def execute(self, sql, params=()):
        return self._track(sql, self._answer, sql, params)

    def _answer(self, sql, params):
        if "count(*)" in sql:
            return _FakeCursor(["count"], [(2,)])
        if '"books"' in sql or "`books`" in sql:
            return _FakeCursor(["id", "author_id"], [(1, 1), (2, 1)])
        return super().execute(sql, params)

    def begin(self, read_only=False):
        return self._track("begin", super().begin, read_only)

    def commit(self):
        return self._track("commit", super().commit)

    def rollback(self):
        return self._track("rollback", super().rollback)

    def server_version(self):
        return self._track("server_version", super().server_version)

    def list_schemas(self):
        return self._track("list_schemas", super().list_schemas)

    def set_schema(self, schema):
        return self._track("set_schema", super().set_schema, schema)

    def load_schema(self, schema=None):
        return self._track("load_schema", super().load_schema, schema)

    def cancel(self):
        self.cancel_threads.append(threading.current_thread() is threading.main_thread())


def pump(condition, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    return bool(condition())


@pytest.fixture
def win(tmp_path: Path) -> Iterator[MainWindow]:
    app = QApplication.instance() or QApplication([])
    settings = Settings(QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat))
    settings.language = "en"
    window = MainWindow(settings)
    yield window
    pump(lambda: not window.sql_tab.is_running)
    window.ctx.worker.shutdown()
    window.ctx.db.close()
    window.deleteLater()
    app.processEvents()


def connect(win: MainWindow, driver: FakeDriver) -> None:
    kind = "mysql" if driver.dialect is MYSQL_DIALECT else "postgresql"
    profile = ConnectionProfile(name="T", kind=kind, host="db.local", database="d", user="u",
                                read_only=False, schema="public", save_password=False)
    assert win.connect_profile(profile, params=profile.to_connect_params("pw"), driver=driver)
    assert pump(lambda: win.ctx.worker.wait_for_idle(0))


def run_sql(win: MainWindow, sql: str) -> None:
    win.sql_tab.current_editor().setPlainText(sql)
    win.sql_tab.execute_all()


@pytest.mark.parametrize("mysql", [False, True])
def test_only_the_worker_thread_uses_the_connection(win, tmp_path, monkeypatch, mysql) -> None:
    driver = TrackingDriver(mysql)
    connect(win, driver)
    win.show()
    win.tabs.setCurrentIndex(TAB_BROWSE)
    win.show_plot()
    if not mysql:
        win.structure_tab.schema_combo.setCurrentText("analytics")
        assert driver.active_schema == "analytics"
    run_sql(win, "INSERT INTO t VALUES ('a'); SELECT * FROM t;")
    assert pump(lambda: not win.sql_tab.is_running)
    win.write_changes()
    assert not win.ctx.db.has_unsaved_changes and driver.history.count("COMMIT") == 1
    run_sql(win, "INSERT INTO t VALUES ('b')")
    assert pump(lambda: not win.sql_tab.is_running)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    win.revert_changes()
    assert not win.ctx.db.has_unsaved_changes and driver.history.count("ROLLBACK") == 1

    target = tmp_path / "books.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    assert ExportDialog(win.ctx, FORMAT_CSV, "books", win)._export(["books"])
    assert target.exists()
    win.browse_tab.model.plot_rows([0, 1])
    assert pump(lambda: win.ctx.worker.wait_for_idle(0))
    assert driver.gui_calls == []
    assert driver.overlaps == []
    win.hide()


def test_long_write_keeps_the_window_alive_and_blocks_save(win) -> None:
    driver = TrackingDriver(slow=0.8)
    connect(win, driver)
    run_sql(win, "UPDATE t SET a = 1 -- slow")
    longest, last = 0.0, time.perf_counter()
    write_states = set()
    while win.sql_tab.is_running:
        QApplication.processEvents()
        now = time.perf_counter()
        longest, last = max(longest, now - last), now
        if win.sql_tab.is_running:
            write_states.add(win.actions["write"].isEnabled())
        time.sleep(0.005)
    assert longest < 0.4, f"the window froze for {longest:.2f} s"
    assert write_states == {False}  # "Save" in the middle of a statement would race with it
    QApplication.processEvents()
    assert win.actions["write"].isEnabled() and win.actions["revert"].isEnabled()
    assert driver.gui_calls == []


def test_calls_are_refused_while_sql_is_running(win) -> None:
    driver = TrackingDriver(slow=0.4)
    connect(win, driver)
    run_sql(win, "UPDATE t SET a = 1 -- slow")
    with pytest.raises(DatabaseError, match="Wait for the remote query"):
        win.ctx.run(win.ctx.db.commit)
    assert pump(lambda: not win.sql_tab.is_running)
    assert "COMMIT" not in driver.history


def test_finished_queries_do_not_send_a_cancel_request(win) -> None:
    driver = TrackingDriver()
    connect(win, driver)
    for _ in range(3):
        run_sql(win, "SELECT 1")
        assert pump(lambda: not win.sql_tab.is_running)
    assert driver.cancel_threads == []


def test_stop_cancels_off_the_gui_thread_and_skips_the_remaining_statements(win) -> None:
    driver = TrackingDriver(slow=0.4)
    connect(win, driver)
    run_sql(win, "SELECT 1 /* slow */; INSERT INTO t VALUES ('must not run');")
    win.sql_tab.findChildren(QProgressDialog)[-1].findChild(QPushButton).click()
    assert pump(lambda: not win.sql_tab.is_running)
    assert driver.cancel_threads == [False]
    assert not any("must not run" in sql for sql in driver.history)
    assert "Stopped." in win.sql_tab.messages.toPlainText()


@pytest.mark.parametrize("mysql", [False, True])
def test_query_plan_uses_the_syntax_of_the_engine(win, mysql) -> None:
    driver = TrackingDriver(mysql)
    connect(win, driver)
    win.sql_tab.current_editor().setPlainText("SELECT 1")
    win.sql_tab.explain()
    assert pump(lambda: not win.sql_tab.is_running)
    assert [s for s in driver.history if "EXPLAIN" in s] == ["EXPLAIN SELECT 1"]


def test_query_plan_of_sqlite_is_unchanged(win) -> None:
    win.new_memory_database()
    win.sql_tab.current_editor().setPlainText("SELECT 1")
    logged: list[str] = []
    win.ctx.sqlite_db.add_log_listener(lambda sql, _source: logged.append(sql))
    win.sql_tab.explain()
    assert "EXPLAIN QUERY PLAN SELECT 1" in logged


def test_worker_call_returns_values_and_raises_the_original_error() -> None:
    _app = QApplication.instance() or QApplication([])
    worker = RemoteWorker()

    def fail():
        raise DatabaseError("boom")

    try:
        assert worker.call(lambda: threading.current_thread() is threading.main_thread()) is False
        with pytest.raises(DatabaseError, match="boom"):
            worker.call(fail)
        assert worker.call(lambda: worker.call(lambda: 7)) == 7  # nested use must not deadlock
    finally:
        worker.shutdown()
