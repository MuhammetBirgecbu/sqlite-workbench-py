"""Background worker thread helpers so remote SQL calls never freeze the Qt UI."""

from __future__ import annotations

from collections.abc import Callable
import queue
from threading import Condition, Thread, get_ident
from typing import Any

from PySide6.QtCore import QEventLoop, QObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QGuiApplication
from shiboken6 import isValid


class RemoteWorker(QThread):
    """Single dedicated worker thread executing remote DB tasks strictly in FIFO order."""

    _task_done = Signal(object, object)   # (callback, result)
    _task_error = Signal(object, str)     # (callback, message)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._queue: queue.Queue[tuple[Callable[[], Any], Callable[[Any], None] | None, Callable[[str], None] | None] | None] = queue.Queue()
        self._pending = 0
        self._ident: int | None = None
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

    def call(self, fn: Callable[[], Any]) -> Any:
        """Run ``fn`` on the worker thread and wait for its result (or exception).

        The window keeps repainting meanwhile, but keyboard and mouse input waits, so
        the caller cannot be re-entered by the user.
        """
        if get_ident() == self._ident:  # already there: waiting for itself would hang
            return fn()
        outcome: dict[str, Any] = {}

        def task() -> None:
            try:
                outcome["value"] = fn()
            except Exception as exc:
                outcome["error"] = exc

        loop = QEventLoop()
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.submit(task, on_done=lambda _result: loop.quit())
            loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        finally:
            QGuiApplication.restoreOverrideCursor()
        if "error" in outcome:
            raise outcome["error"]
        return outcome["value"]

    def run(self) -> None:  # noqa: D102 - QThread entry point
        self._ident = get_ident()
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


class _Delivery(QObject):
    """Hands the outcome of a plain thread to callbacks on the GUI thread."""

    finished = Signal(object, object)  # (result, error message or None)
    _alive: set[_Delivery] = set()

    def __init__(self, parent: QObject | None, on_done, on_error) -> None:
        super().__init__()
        self._parent, self._on_done, self._on_error = parent, on_done, on_error
        self.finished.connect(self._deliver)
        self._alive.add(self)

    @Slot(object, object)
    def _deliver(self, result: Any, error: str | None) -> None:
        self._alive.discard(self)
        if self._parent is not None and not isValid(self._parent):
            return  # the window that asked is gone
        callback, value = (self._on_done, result) if error is None else (self._on_error, error)
        if callback is not None:
            callback(value)


def run_in_thread(
    parent: QObject | None,
    fn: Callable[[], Any],
    on_done: Callable[[Any], None] | None = None,
    on_error: Callable[[str], None] | None = None,
) -> Thread:
    """Run a one-shot callable in the background; callbacks fire on the GUI thread.

    ``fn`` may hang until a network timeout. A QThread would abort the whole program if
    the user quits meanwhile, but a daemon thread simply ends with it.
    """
    delivery = _Delivery(parent, on_done, on_error)

    def work() -> None:
        try:
            outcome = (fn(), None)
        except Exception as exc:
            outcome = (None, str(exc))
        delivery.finished.emit(*outcome)

    thread = Thread(target=work, daemon=True)
    thread.start()
    return thread
