"""Syntax highlighting for the SQL editor."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextDocument

from sqlite_workbench.core.sqlutils import SQLITE_FUNCTIONS, SQLITE_KEYWORDS, tokenize

LIGHT_COLORS = {
    "keyword": "#0000c0", "function": "#7a3e9d", "string": "#a31515", "number": "#098658",
    "comment": "#6a8a6a", "identifier": "#8a5a00", "table": "#007070",
}
DARK_COLORS = {
    "keyword": "#6fa8ff", "function": "#d7a0ff", "string": "#f08d6c", "number": "#9ad28c",
    "comment": "#7f9f7f", "identifier": "#e0c070", "table": "#4fd0d0",
}
_KEYWORDS = set(SQLITE_KEYWORDS)
_FUNCTIONS = set(SQLITE_FUNCTIONS)
_IN_COMMENT = 1  # block state: the line ends inside a /* ... */ comment


def _format(color: str, bold: bool = False, italic: bool = False) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(color))
    if bold:
        fmt.setFontWeight(QFont.Weight.Bold)
    fmt.setFontItalic(italic)
    return fmt


class SqlHighlighter(QSyntaxHighlighter):
    """Colours keywords, functions, strings, numbers, comments and table names.

    Each line is split with the same tokenizer the database layer uses. A
    ``/* ... */`` comment that continues on the next line is remembered with
    the block state.
    """

    def __init__(self, document: QTextDocument, dark: bool = False) -> None:
        super().__init__(document)
        self._table_names: set[str] = set()
        self._formats: dict[str, QTextCharFormat] = {}
        self.set_dark(dark)

    def set_dark(self, dark: bool) -> None:
        """Switch between the light and dark colour sets."""
        colors = DARK_COLORS if dark else LIGHT_COLORS
        self._formats = {name: _format(color) for name, color in colors.items()}
        self._formats["keyword"] = _format(colors["keyword"], bold=True)
        self._formats["table"] = _format(colors["table"], bold=True)
        self._formats["comment"] = _format(colors["comment"], italic=True)
        self.rehighlight()

    def set_table_names(self, names: list[str]) -> None:
        """Table and view names to highlight in a special colour."""
        self._table_names = {n.lower() for n in names}
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:  # noqa: N802 (Qt naming)
        """Called by Qt for every line of the document."""
        self.setCurrentBlockState(0)
        offset = 0
        if self.previousBlockState() == _IN_COMMENT:
            end = text.find("*/")
            if end < 0:
                self.setFormat(0, len(text), self._formats["comment"])
                self.setCurrentBlockState(_IN_COMMENT)
                return
            offset = end + 2
            self.setFormat(0, offset, self._formats["comment"])
        for token in tokenize(text[offset:], keep_comments=True):
            kind = self._kind_of(token.kind, token.text)
            if kind:
                self.setFormat(offset + token.start, len(token.text), self._formats[kind])
            if token.kind == "comment" and token.text.startswith("/*") and (
                len(token.text) < 4 or not token.text.endswith("*/")
            ):
                self.setCurrentBlockState(_IN_COMMENT)

    def _kind_of(self, token_kind: str, text: str) -> str | None:
        """Map a token to the name of its text format (None = no colour)."""
        if token_kind in ("comment", "string", "number", "identifier"):
            return token_kind
        if token_kind == "word":
            if text.upper() in _KEYWORDS:
                return "keyword"
            if text.lower() in _FUNCTIONS:
                return "function"
            if text.lower() in self._table_names:
                return "table"
        return None
