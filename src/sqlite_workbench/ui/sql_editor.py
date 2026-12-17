"""SQL editor widget: line numbers, syntax highlighting and autocompletion."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, QStringListModel, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QKeyEvent,
    QPainter,
    QPaintEvent,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import QCompleter, QPlainTextEdit, QTextEdit, QWidget

from sqlite_workbench.core.sqlutils import SQLITE_FUNCTIONS, SQLITE_KEYWORDS
from sqlite_workbench.utils.sql_highlighter import SqlHighlighter


class _LineNumberArea(QWidget):
    """The grey margin on the left that shows line numbers."""

    def __init__(self, editor: "SqlEditor") -> None:
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.editor.line_number_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        self.editor.paint_line_numbers(event)


class SqlEditor(QPlainTextEdit):
    """A plain text editor tuned for SQL.

    Completion suggests keywords, functions, table names and column names.
    It opens automatically after two typed letters or with Ctrl+Space.
    """

    def __init__(self, parent: QWidget | None = None, dark: bool = False, font_size: int = 11) -> None:
        super().__init__(parent)
        self.setObjectName("sqlEditor")
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.set_font_size(font_size)
        self._dark = dark
        self.highlighter = SqlHighlighter(self.document(), dark)
        self._line_area = _LineNumberArea(self)
        self.blockCountChanged.connect(self._update_margin)
        self.updateRequest.connect(self._update_line_area)
        self.cursorPositionChanged.connect(self._highlight_current_line)
        self._update_margin()
        self._highlight_current_line()

        self._completion_model = QStringListModel(self)
        self.completer = QCompleter(self._completion_model, self)
        self.completer.setWidget(self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.completer.activated.connect(self._insert_completion)
        self.set_schema_words([], [])

    # ---------------------------------------------------------- settings
    def set_font_size(self, size: int) -> None:
        """Use a monospace font of the given size."""
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(max(size, 6))
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)

    def set_dark(self, dark: bool) -> None:
        """Switch the syntax colours between light and dark."""
        self._dark = dark
        self.highlighter.set_dark(dark)
        self._highlight_current_line()

    def set_schema_words(self, tables: list[str], columns: list[str]) -> None:
        """Update the completion list and highlighted table names."""
        words = sorted(set(SQLITE_KEYWORDS) | set(SQLITE_FUNCTIONS) | set(tables) | set(columns),
                       key=str.lower)
        self._completion_model.setStringList(words)
        self.highlighter.set_table_names(tables)

    # -------------------------------------------------------- completion
    def _word_under_cursor(self) -> str:
        cursor = self.textCursor()
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        return cursor.selectedText()

    def _insert_completion(self, completion: str) -> None:
        cursor = self.textCursor()
        prefix = self.completer.completionPrefix()
        cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, len(prefix))
        cursor.insertText(completion)
        self.setTextCursor(cursor)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        popup = self.completer.popup()
        if popup.isVisible() and event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Tab,
                                                  Qt.Key.Key_Escape, Qt.Key.Key_Backtab):
            event.ignore()  # the completer handles these keys
            return
        force = (event.key() == Qt.Key.Key_Space
                 and event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if not force:
            super().keyPressEvent(event)
        prefix = self._word_under_cursor()
        if not force and (len(prefix) < 2 or not event.text() or not event.text()[-1].isalnum()
                          and event.text()[-1] != "_"):
            popup.hide()
            return
        if prefix != self.completer.completionPrefix():
            self.completer.setCompletionPrefix(prefix)
            popup.setCurrentIndex(self.completer.completionModel().index(0, 0))
        if self.completer.completionCount() == 0 or (
            self.completer.completionCount() == 1 and self.completer.currentCompletion() == prefix
        ):
            popup.hide()
            return
        rect = self.cursorRect()
        rect.setWidth(popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width() + 10)
        self.completer.complete(rect)

    # ------------------------------------------------------ line numbers
    def line_number_width(self) -> int:
        """Width needed for the line number margin."""
        digits = max(2, len(str(self.blockCount())))
        return 10 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_margin(self, _count: int = 0) -> None:
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)

    def _update_line_area(self, rect: QRect, dy: int) -> None:
        if dy:
            self._line_area.scroll(0, dy)
        else:
            self._line_area.update(0, rect.y(), self._line_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_margin()

    def resizeEvent(self, event: object) -> None:  # noqa: N802
        super().resizeEvent(event)  # type: ignore[arg-type]
        area = self.contentsRect()
        self._line_area.setGeometry(QRect(area.left(), area.top(), self.line_number_width(), area.height()))

    def paint_line_numbers(self, event: QPaintEvent) -> None:
        """Draw the visible line numbers (called by the margin widget)."""
        painter = QPainter(self._line_area)
        background = QColor(40, 40, 42) if self._dark else QColor(240, 240, 240)
        foreground = QColor(130, 130, 130)
        painter.fillRect(event.rect(), background)
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        height = self.fontMetrics().height()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.setPen(foreground)
                painter.drawText(0, top, self._line_area.width() - 5, height,
                                 Qt.AlignmentFlag.AlignRight, str(number + 1))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            number += 1

    def _highlight_current_line(self) -> None:
        selection = QTextEdit.ExtraSelection()
        selection.format.setBackground(QColor(50, 50, 56) if self._dark else QColor(245, 247, 255))
        selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        selection.cursor = self.textCursor()
        selection.cursor.clearSelection()
        self.setExtraSelections([selection])

    def clear_error(self) -> None:
        self._highlight_current_line()

    def highlight_error(self, start: int, end: int) -> None:
        """Underline the text range of a statement that failed."""
        selection = QTextEdit.ExtraSelection()
        selection.format.setUnderlineColor(QColor(220, 40, 40))
        selection.format.setUnderlineStyle(selection.format.UnderlineStyle.WaveUnderline)
        cursor = self.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        selection.cursor = cursor
        self.setExtraSelections(self.extraSelections() + [selection])

