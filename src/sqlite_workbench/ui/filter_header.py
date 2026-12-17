"""A table header with a row of filter boxes below the column titles."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QHeaderView, QLineEdit, QWidget


class FilterHeader(QHeaderView):
    """Horizontal header that shows one :class:`QLineEdit` per column.

    The line edits are children of the header and are moved whenever a
    section is resized or the view scrolls. Typing is debounced so the table
    is not re-queried for every key press.
    """

    filter_changed = Signal(int, str)
    """``(column, text)`` after the user paused typing."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._editors: list[QLineEdit] = []
        self._padding = 4
        self.setSectionsClickable(True)
        self.setSortIndicatorShown(True)
        self.setHighlightSections(True)
        self.setStretchLastSection(False)
        self.sectionResized.connect(self._move_editors)
        self.sectionMoved.connect(self._move_editors)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self._emit_pending)
        self._pending: int | None = None

    def set_column_count(self, count: int) -> None:
        """Create one empty filter box per column."""
        for editor in self._editors:
            # Hide at once: deleteLater only removes the widget at the next event loop pass.
            editor.hide()
            editor.deleteLater()
        self._editors = []
        for column in range(count):
            editor = QLineEdit(self)
            editor.setObjectName("filterEdit")
            editor.setPlaceholderText(ui_text("Filter"))
            editor.setClearButtonEnabled(True)
            editor.setToolTip("Filter: text, =x, <>x, >5, <5, 1~9, NULL, NOT NULL")
            editor.textChanged.connect(lambda _text, c=column: self._schedule(c))
            editor.returnPressed.connect(lambda c=column: self._emit_now(c))
            editor.show()
            self._editors.append(editor)
        self.updateGeometries()
        self._move_editors()

    def clear_filters(self) -> None:
        """Empty all filter boxes without emitting signals."""
        for editor in self._editors:
            editor.blockSignals(True)
            editor.clear()
            editor.blockSignals(False)

    def set_filter_text(self, column: int, text: str) -> None:
        """Put ``text`` into a filter box without triggering the delayed signal."""
        if 0 <= column < len(self._editors):
            editor = self._editors[column]
            editor.blockSignals(True)
            editor.setText(text)
            editor.blockSignals(False)

    def filter_texts(self) -> dict[int, str]:
        """Current filter text per column index."""
        return {i: e.text() for i, e in enumerate(self._editors) if e.text()}

    def _schedule(self, column: int) -> None:
        if self._pending is not None and self._pending != column:
            self._emit_pending()
        self._pending = column
        self._timer.start()

    def _emit_now(self, column: int) -> None:
        self._timer.stop()
        self._pending = None
        self.filter_changed.emit(column, self._editors[column].text())

    def _emit_pending(self) -> None:
        if self._pending is not None and self._pending < len(self._editors):
            column = self._pending
            self._pending = None
            self.filter_changed.emit(column, self._editors[column].text())

    # ----------------------------------------------------------- layout
    def _editor_height(self) -> int:
        return self._editors[0].sizeHint().height() if self._editors else 0

    def sizeHint(self) -> QSize:  # noqa: N802
        size = super().sizeHint()
        if self._editors:
            size.setHeight(size.height() + self._editor_height() + self._padding)
        return size

    def updateGeometries(self) -> None:  # noqa: N802
        """Reserve space at the bottom of the header for the filter boxes."""
        margin = self._editor_height() + self._padding if self._editors else 0
        self.setViewportMargins(0, 0, 0, margin)
        super().updateGeometries()
        self._move_editors()

    def _move_editors(self, *_args: object) -> None:
        height = self._editor_height()
        top = super().sizeHint().height() + self._padding // 2
        for column, editor in enumerate(self._editors):
            x = self.sectionViewportPosition(column)
            width = self.sectionSize(column)
            editor.setGeometry(x + 1, top, max(width - 2, 0), height)
            editor.setVisible(not self.isSectionHidden(column))

    def attach_scrollbar_signal(self, value_changed: Signal) -> None:
        """Follow horizontal scrolling of the table (pass ``scrollbar.valueChanged``)."""
        value_changed.connect(self._move_editors)
