"""Background worker thread helpers so remote SQL calls never freeze the Qt UI."""

from __future__ import annotations

from collections.abc import Callable
import queue
from threading import Condition
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal


class RemoteWorker(QThread):
    """Single dedicated worker thread executing remote DB tasks strictly in FIFO order."""

    _task_done = Signal(object, object)   # (callback, result)
    _task_error = Signal(object, str)     # (callback, message)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._queue: queue.Queue[tuple[Callable[[], Any], Callable[[Any], None] | None, Callable[[str], None] | None] | None] = queue.Queue()
        self._pending = 0
        self._idle = Condition()
        self._task_done.connect(self._deliver_done)
        self._task_error.connect(self._deliver_error)

    def wait_for_idle(self, timeout: float = 0.15) -> bool:
        """Allow brief reads to finish without waiting for queued GUI callbacks."""
        with self._idle:
            return self._idle.wait_for(lambda: self._pending == 0, timeout)

    def _deliver_done(self, callback: object, result: Any) -> None:
        if callable(callback):
            callback(result)

    def _deliver_error(self, callback: object, message: str) -> None:
        if callable(callback):
            callback(message)

    def submit(
        self,
        fn: Callable[[], Any],
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        """Enqueue ``fn`` to run on the worker thread; callbacks fire on the GUI thread."""
        if not self.isRunning():
            self.start()
        with self._idle:
            self._pending += 1
        self._queue.put((fn, on_done, on_error))

    def run(self) -> None:  # noqa: D102 - QThread entry point
        while True:
            item = self._queue.get()
            if item is None:
                break
            fn, on_done, on_error = item
            try:
                result = fn()
            except Exception as exc:
                self._task_error.emit(on_error, str(exc))
            else:
                self._task_done.emit(on_done, result)
            finally:
                with self._idle:
                    self._pending -= 1
                    self._idle.notify_all()

    def shutdown(self, timeout_ms: int = 2000) -> None:
        """Stop the worker thread cleanly if it is running."""
        if self.isRunning():
            self._queue.put(None)
            self.wait(timeout_ms)


def run_in_thread(
    parent: QObject | None,
    fn: Callable[[], Any],
    on_done: Callable[[Any], None] | None = None,
    on_error: Callable[[str], None] | None = None,
) -> RemoteWorker:
    """Run a one-shot callable on a temporary ``RemoteWorker`` and clean it up afterward."""
    worker = RemoteWorker(parent)

    def _finish(result: Any) -> None:
        worker.shutdown()
        worker.deleteLater()
        if on_done is not None:
            on_done(result)

    def _fail(message: str) -> None:
        worker.shutdown()
        worker.deleteLater()
        if on_error is not None:
            on_error(message)

    worker.submit(fn, on_done=_finish, on_error=_fail)
    return worker
