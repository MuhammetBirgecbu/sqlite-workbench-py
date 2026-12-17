"""The "Execute SQL" tab: several editors, a result grid and a message panel."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QMessageBox,
    QPlainTextEdit,
    QSplitter,
    QStyle,
    QTableView,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core.executor import StatementResult, execute_statement
from sqlite_workbench.core.sqlutils import Statement, first_keyword, split_statements, statement_at
from sqlite_workbench.models.result_model import ResultModel
from sqlite_workbench.ui.context import AppContext
from sqlite_workbench.ui.sql_editor import SqlEditor

_SCHEMA_KEYWORDS = {"CREATE", "DROP", "ALTER"}
_READ_KEYWORDS = {"SELECT", "EXPLAIN", "VALUES", "PRAGMA"}


class SqlTab(QWidget):
    """Lets the user write and run SQL, like the original application."""

    current_cell_changed = Signal(QModelIndex)
    """The selected result cell changed (the Edit Cell dock follows it)."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.result_model = ResultModel()
        self._untitled = 0
        self._build_ui()
        self.new_tab()
        ctx.schema_changed.connect(self._update_completion)
        ctx.state_changed.connect(self._update_actions)
        self._update_actions()

    # ------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        style = self.style()
        toolbar = QToolBar()
        self.open_action = QAction(style.standardIcon(QStyle.StandardPixmap.SP_DialogOpenButton),
                                   "Open SQL file", self)
        self.open_action.setToolTip("Open a .sql file in a new tab")
        self.open_action.triggered.connect(self.open_file)
        self.save_action = QAction(style.standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton),
                                   "Save SQL file", self)
        self.save_action.triggered.connect(self.save_file)
        self.save_as_action = QAction("Save SQL file as...", self)
        self.save_as_action.triggered.connect(lambda: self.save_file(save_as=True))
        self.execute_all_action = QAction(style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay),
                                          "Execute all/selected SQL", self)
        self.execute_all_action.setShortcuts([QKeySequence("Ctrl+Return"), QKeySequence("F5"),
                                              QKeySequence("Ctrl+R")])
        self.execute_all_action.setToolTip("Execute all/selected SQL [Ctrl+Return, F5, Ctrl+R]")
        self.execute_all_action.triggered.connect(self.execute_all)
        self.execute_line_action = QAction(style.standardIcon(QStyle.StandardPixmap.SP_MediaSeekForward),
                                           "Execute current line", self)
        self.execute_line_action.setShortcut(QKeySequence("Shift+F5"))
        self.execute_line_action.setToolTip("Execute the statement at the cursor [Shift+F5]")
        self.execute_line_action.triggered.connect(self.execute_current)
        new_tab_action = QAction(style.standardIcon(QStyle.StandardPixmap.SP_FileIcon), "Open tab", self)
        new_tab_action.setShortcut(QKeySequence("Ctrl+T"))
        new_tab_action.triggered.connect(lambda: self.new_tab())
        for action in (self.open_action, self.save_action, self.save_as_action, new_tab_action,
                       self.execute_all_action, self.execute_line_action):
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.addAction(action)
        toolbar.addAction(new_tab_action)
        toolbar.addAction(self.open_action)
        toolbar.addAction(self.save_action)
        toolbar.addSeparator()
        toolbar.addAction(self.execute_all_action)
        toolbar.addAction(self.execute_line_action)

        self.editor_tabs = QTabWidget()
        self.editor_tabs.setTabsClosable(True)
        self.editor_tabs.setMovable(True)
        self.editor_tabs.tabCloseRequested.connect(self.close_tab)

        self.result_view = QTableView()
        self.result_view.setModel(self.result_model)
        self.result_view.setAlternatingRowColors(True)
        self.result_view.setSortingEnabled(True)
        self.result_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.result_view.verticalHeader().setDefaultSectionSize(22)
        self.result_view.selectionModel().currentChanged.connect(
            lambda current, _previous: self.current_cell_changed.emit(current))

        self.messages = QPlainTextEdit()
        self.messages.setReadOnly(True)
        self.messages.setMaximumBlockCount(2000)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.editor_tabs)
        splitter.addWidget(self.result_view)
        splitter.addWidget(self.messages)
        splitter.setSizes([300, 300, 90])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(toolbar)
        layout.addWidget(splitter)

    def _update_actions(self) -> None:
        is_open = self.ctx.db.is_open
        self.execute_all_action.setEnabled(is_open)
        self.execute_line_action.setEnabled(is_open)

    def _update_completion(self) -> None:
        tables = self.ctx.table_and_view_names()
        columns = self.ctx.schema.all_column_names() if self.ctx.schema else []
        for editor in self.editors():
            editor.set_schema_words(tables, columns)

    def apply_settings(self, dark: bool, font_size: int) -> None:
        """Apply theme colours and font size to all editors."""
        for editor in self.editors():
            editor.set_dark(dark)
            editor.set_font_size(font_size)

    # ----------------------------------------------------------- tabs
    def editors(self) -> list[SqlEditor]:
        """All open editors."""
        return [self.editor_tabs.widget(i) for i in range(self.editor_tabs.count())]  # type: ignore[misc]

    def current_editor(self) -> SqlEditor:
        """The editor of the active tab (a new tab is created if none is open)."""
        if self.editor_tabs.count() == 0:
            self.new_tab()
        return self.editor_tabs.currentWidget()  # type: ignore[return-value]

    def new_tab(self, text: str = "", title: str | None = None, path: str | None = None) -> SqlEditor:
        """Open a new editor tab and return it."""
        settings = self.ctx.settings
        editor = SqlEditor(dark=settings.theme == "dark", font_size=settings.editor_font_size)
        editor.setPlainText(text)
        editor.setProperty("file_path", path)
        if title is None:
            self._untitled += 1
            title = f"SQL {self._untitled}"
        index = self.editor_tabs.addTab(editor, title)
        self.editor_tabs.setCurrentIndex(index)
        editor.document().setModified(False)
        editor.document().modificationChanged.connect(lambda _m, e=editor: self._update_title(e))
        self._update_completion()
        editor.setFocus()
        return editor

    def _update_title(self, editor: SqlEditor) -> None:
        index = self.editor_tabs.indexOf(editor)
        title = self.editor_tabs.tabText(index).rstrip("*")
        self.editor_tabs.setTabText(index, title + ("*" if editor.document().isModified() else ""))

    def close_tab(self, index: int) -> None:
        """Close a tab, asking first when it has unsaved text."""
        editor: SqlEditor = self.editor_tabs.widget(index)  # type: ignore[assignment]
        if editor.document().isModified() and editor.toPlainText().strip():
            answer = QMessageBox.question(
                self, "Close tab", "This SQL tab has unsaved changes. Close it anyway?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.editor_tabs.removeTab(index)
        editor.deleteLater()
        if self.editor_tabs.count() == 0:
            self.new_tab()

    def tab_contents(self) -> list[dict[str, str | None]]:
        """Title, text and file of every tab (stored in project files)."""
        return [{"title": self.editor_tabs.tabText(i).rstrip("*"), "text": e.toPlainText(),
                 "path": e.property("file_path")} for i, e in enumerate(self.editors())]

    def restore_tabs(self, tabs: list[dict[str, str | None]]) -> None:
        """Replace all tabs with the given ones (from a project file)."""
        while self.editor_tabs.count():
            widget = self.editor_tabs.widget(0)
            self.editor_tabs.removeTab(0)
            widget.deleteLater()
        for tab in tabs:
            self.new_tab(tab.get("text") or "", tab.get("title"), tab.get("path"))
        if not tabs:
            self.new_tab()

    # ------------------------------------------------------------ files
    def open_file(self) -> None:
        """Load a .sql file into a new tab."""
        path, _ = QFileDialog.getOpenFileName(self, "Open SQL file", self.ctx.settings.default_directory,
                                              "SQL files (*.sql);;Text files (*.txt);;All files (*)")
        if path:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            editor = self.current_editor()
            if editor.toPlainText().strip():
                editor = self.new_tab(text, Path(path).name, path)
            else:
                editor.setPlainText(text)
                editor.setProperty("file_path", path)
                self.editor_tabs.setTabText(self.editor_tabs.currentIndex(), Path(path).name)
            editor.document().setModified(False)

    def save_file(self, save_as: bool = False) -> None:
        """Save the current tab to its file (or ask for a new file name)."""
        editor = self.current_editor()
        path = editor.property("file_path")
        if save_as or not path:
            path, _ = QFileDialog.getSaveFileName(self, "Save SQL file", self.ctx.settings.default_directory,
                                                  "SQL files (*.sql);;All files (*)")
            if not path:
                return
            if not Path(path).suffix:
                path += ".sql"
        Path(path).write_text(editor.toPlainText(), encoding="utf-8")
        editor.setProperty("file_path", path)
        self.editor_tabs.setTabText(self.editor_tabs.currentIndex(), Path(path).name)
        editor.document().setModified(False)

    # -------------------------------------------------------- execution
    def execute_all(self) -> None:
        """Run the selection, or the whole editor when nothing is selected."""
        editor = self.current_editor()
        cursor = editor.textCursor()
        if cursor.hasSelection():
            offset = cursor.selectionStart()
            text = editor.toPlainText()[offset:cursor.selectionEnd()]
        else:
            offset, text = 0, editor.toPlainText()
        statements = [Statement(s.text, s.start + offset, s.end + offset) for s in split_statements(text)]
        self._run(editor, statements)

    def execute_current(self) -> None:
        """Run only the statement under the cursor (Shift+F5)."""
        editor = self.current_editor()
        statement = statement_at(editor.toPlainText(), editor.textCursor().position())
        self._run(editor, [statement] if statement else [])

    def _run(self, editor: SqlEditor, statements: list[Statement]) -> None:
        if not self.ctx.db.is_open:
            QMessageBox.information(self, "Execute SQL", "Open or create a database first.")
            return
        if not statements:
            self.messages.setPlainText("Nothing to execute.")
            return
        self.messages.clear()
        last_rows: StatementResult | None = None
        schema_changed = data_changed = False
        total_ms = 0.0
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for statement in statements:
                result = execute_statement(self.ctx.db, statement)
                total_ms += result.elapsed_ms
                keyword = first_keyword(statement.text)
                if result.ok:
                    schema_changed |= keyword in _SCHEMA_KEYWORDS
                    data_changed |= keyword not in _READ_KEYWORDS
                    if result.returns_rows:
                        last_rows = result
                self._log_result(result)
                if not result.ok:
                    editor.highlight_error(statement.start, statement.end)
                    break
        finally:
            QApplication.restoreOverrideCursor()
        # Show rows in the order the query returned them until a header is clicked.
        self.result_view.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        if last_rows is not None:
            self.result_model.set_result(last_rows.columns, last_rows.rows)
            self.result_view.resizeColumnsToContents()
        else:
            self.result_model.set_result([], [])
        self.messages.appendPlainText(f"\nTotal: {len(statements)} statement(s), {total_ms:.0f} ms")
        if schema_changed:
            self.ctx.refresh_schema()
        elif data_changed:
            self.ctx.data_changed.emit()

    def _log_result(self, result: StatementResult) -> None:
        sql = " ".join(result.statement.text.split())
        if len(sql) > 200:
            sql = sql[:200] + "…"
        self.messages.appendPlainText(f"{result.message()}\nAt line: {sql}\n")
