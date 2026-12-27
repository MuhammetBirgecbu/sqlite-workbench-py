"""Tests for RemoteWorker (FIFO execution, errors, cleanup) and estimated remote row counts."""

from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sqlite_workbench.core.dialects import POSTGRES_DIALECT
from sqlite_workbench.core.drivers import ConnectParams
from sqlite_workbench.core.remote import RemoteDatabase
from sqlite_workbench.models.table_model import TableModel
from sqlite_workbench.ui.worker import RemoteWorker
from test_remote_fake import FakeDriver, _FakeCursor


class _EstimateFakeDriver(FakeDriver):
    def __init__(self, estimate: int | None) -> None:
        super().__init__(dialect=POSTGRES_DIALECT, supports_schemas=True)
        self._estimate = estimate

    def estimate_row_count(self, table: str, schema: str | None = None) -> int | None:
        return self._estimate

    def execute(self, sql, params=()):
        cursor = super().execute(sql, params)
        if "LIMIT %s OFFSET %s" in sql and self._estimate and self._estimate >= 1000:
            return _FakeCursor(["id", "author_id"], [(i, i) for i in range(params[-2])])
        return cursor


def _pump_until(app: QApplication, predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    return bool(predicate())


def test_remote_worker_runs_fifo_on_background_thread() -> None:
    app = QApplication.instance() or QApplication([])
    worker = RemoteWorker()
    main_thread_id = threading.get_ident()
    order: list[int] = []
    worker_threads: set[int] = set()
    errors: list[str] = []

    def job(n: int) -> int:
        worker_threads.add(threading.get_ident())
        time.sleep(0.02 if n == 1 else 0.0)
        return n

    def failing() -> None:
        raise RuntimeError("boom")

    worker.submit(lambda: job(1), on_done=order.append)
    worker.submit(lambda: job(2), on_done=order.append)
    worker.submit(failing, on_error=errors.append)

    try:
        assert _pump_until(app, lambda: len(order) == 2 and len(errors) == 1)
        assert order == [1, 2]
        assert errors == ["boom"]
        assert len(worker_threads) == 1
        assert main_thread_id not in worker_threads
    finally:
        worker.shutdown()
        assert not worker.isRunning()


def test_table_model_uses_estimated_count_for_large_unfiltered_remote_tables() -> None:
    drv = _EstimateFakeDriver(estimate=250_000)
    rdb = RemoteDatabase()
    rdb.connect(ConnectParams(kind="postgresql", database="shop", user="u", read_only=True), driver=drv)

    model = TableModel(rdb)
    drv.history.clear()
    model.set_table("books")
    assert model.total_rows == 250_000
    assert model.total_is_estimated is True
    assert not any("count(*)" in sql.lower() for sql in drv.history)

    # Active filter always falls back to exact count(*)
    drv.history.clear()
    model.set_filter(1, "1")
    assert model.total_is_estimated is False
    assert any("count(*)" in sql.lower() for sql in drv.history)


def test_table_model_falls_back_to_exact_count_when_estimate_is_small_or_none() -> None:
    for est in (None, 50):
        drv = _EstimateFakeDriver(estimate=est)
        rdb = RemoteDatabase()
        rdb.connect(ConnectParams(kind="postgresql", database="shop", user="u", read_only=True), driver=drv)
        model = TableModel(rdb)
        drv.history.clear()
        model.set_table("books")
        assert model.total_is_estimated is False
        assert any("count(*)" in sql.lower() for sql in drv.history)
