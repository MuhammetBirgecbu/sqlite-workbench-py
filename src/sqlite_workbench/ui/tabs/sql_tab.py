"""The "Execute SQL" tab: several editors, a result grid and a message panel."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

import csv
from sqlite_workbench.core.exporters import atomic_text, _csv_value, _json_value
import json
import threading
import time
from pathlib import Path

from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QAction, QFontMetrics, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QMessageBox,
    QPlainTextEdit,
    QSplitter, QProgressDialog,
    QStyle,
    QTableView,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core.database import Database
from sqlite_workbench.core.executor import StatementResult, execute_statement
from sqlite_workbench.core.remote import RemoteDatabase, is_remote_write_sql, remote_keyword
from sqlite_workbench.core.sqlutils import Statement, first_keyword, split_statements, statement_at
from sqlite_workbench.models.result_model import ResultModel
from sqlite_workbench.ui.context import AppContext
from sqlite_workbench.ui.dialogs.join_dialog import JoinDialog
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
        ctx.schema_changed.connect(self._update_actions)
        ctx.state_changed.connect(self._update_actions)
        self._update_actions()

    # ------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        style = self.style()
        toolbar = QToolBar()
        self.open_action = QAction(style.standardIcon(QStyle.StandardPixmap.SP_DialogOpenButton),
                                   ui_text("Open SQL file"), self)
        self.open_action.setToolTip("Open a .sql file in a new tab")
        self.open_action.triggered.connect(self.open_file)
        self.save_action = QAction(style.standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton),
                                   ui_text("Save SQL file"), self)
        self.save_action.triggered.connect(self.save_file)
        self.save_as_action = QAction(ui_text("Save SQL file as..."), self)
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
        new_tab_action = QAction(style.standardIcon(QStyle.StandardPixmap.SP_FileIcon), ui_text("Open tab"), self)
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
        self.save_as_action.setShortcut("Ctrl+Shift+S")
        toolbar.addAction(self.save_as_action)
        toolbar.addSeparator()
        self.execute_all_action.setIcon(QIcon())
        self.execute_line_action.setIcon(QIcon())
        self.execute_all_action.setText(ui_text("▶ Run"))
        self.execute_line_action.setText(ui_text("Current"))
        toolbar.addAction(self.execute_all_action)
        toolbar.addAction(self.execute_line_action)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toolbar.addAction(ui_text("Query plan"), self.explain)
        self.join_action = QAction(ui_text("Join Tables..."), self)
        self.join_action.triggered.connect(self.open_join_builder)
        toolbar.addAction(self.join_action)
        toolbar.addAction(ui_text("Export results"), self.export_results)

        self.editor_tabs = QTabWidget()
        self.editor_tabs.setTabsClosable(True)
        self.editor_tabs.setMovable(True)
        self.editor_tabs.tabCloseRequested.connect(self.close_tab)

        self.result_view = QTableView()
        copy = QAction(ui_text("Copy with headers"), self.result_view)
        copy.setShortcut("Ctrl+C")
        copy.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        copy.triggered.connect(self.copy_results)
        self.result_view.addAction(copy)
        self.result_view.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.result_view.setModel(self.result_model)
        self.result_view.setAlternatingRowColors(True)
        self.result_view.setSortingEnabled(True)
        self.result_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.result_view.verticalHeader().setDefaultSectionSize(26)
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
        ready = self.ctx.db.is_open and not self.ctx.sql_running
        self.execute_all_action.setEnabled(ready)
        self.execute_line_action.setEnabled(ready)
        has_tables = bool(self.ctx.schema and (self.ctx.schema.tables or self.ctx.schema.views))
        self.join_action.setEnabled(ready and has_tables)

    def open_join_builder(self) -> None:
        """Open the visual multi-table JOIN builder and insert/run the resulting SQL."""
        if not self.ctx.db.is_open or self.ctx.schema is None:
            return
        dialog = JoinDialog(self.ctx.schema, dialect=self.ctx.db.dialect, parent=self)
        if not dialog.exec():
            return
        sql = dialog.generated_sql()
        if not sql:
            return
        editor = self.current_editor()
        if editor.toPlainText().strip():
            editor = self.new_tab(sql, title="JOIN")
        else:
            editor.setPlainText(sql)
        if dialog.run_immediately:
            self.execute_all()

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
        if not self.confirm_sql([editor]):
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
        path, _ = QFileDialog.getOpenFileName(self, ui_text("Open SQL file"), self.ctx.settings.default_directory,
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

    def confirm_sql(self, editors=None) -> bool:
        for editor in self.editors() if editors is None else editors:
            if not editor.document().isModified():
                continue
            self.editor_tabs.setCurrentWidget(editor)
            title = self.editor_tabs.tabText(self.editor_tabs.currentIndex()).rstrip("*")
            buttons = QMessageBox.StandardButton
            answer = QMessageBox.question(
                self, ui_text("Unsaved SQL"), ui_text("Save edits to {}?").format(title),
                buttons.Save | buttons.Discard | buttons.Cancel, buttons.Cancel)
            if answer == buttons.Save:
                if not self.save_file():
                    return False
            elif answer != buttons.Discard:
                return False
        return True

    def save_file(self, save_as: bool = False) -> bool:
        """Save the current tab to its file (or ask for a new file name)."""
        editor = self.current_editor()
        path = editor.property("file_path")
        if save_as or not path:
            path, _ = QFileDialog.getSaveFileName(self, ui_text("Save SQL file"), self.ctx.settings.default_directory,
                                                  "SQL files (*.sql);;All files (*)")
            if not path:
                return False
            if not Path(path).suffix:
                path += ".sql"
        try:
            with atomic_text(path) as handle:
                handle.write(editor.toPlainText())
        except OSError as exc:
            QMessageBox.warning(self, ui_text("Save SQL file"), str(exc))
            return False
        editor.setProperty("file_path", path)
        self.editor_tabs.setTabText(self.editor_tabs.currentIndex(), Path(path).name)
        editor.document().setModified(False)
        return True

    # -------------------------------------------------------- execution
    def copy_results(self) -> None:
        cells = {(idx.row(), idx.column()) for idx in self.result_view.selectedIndexes()}
        if not cells:
            return
        columns = sorted({c for _, c in cells})
        lines = ["\t".join(self.result_model.columns[c] for c in columns)]
        for r in sorted({r for r, _ in cells}):
            lines.append("\t".join(str(_csv_value(self.result_model.raw_value(r, c))) if (r, c) in cells else ""
                                   for c in columns))
        QApplication.clipboard().setText("\n".join(lines))

    def export_results(self) -> None:
        model = self.result_model
        if not model.columns:
            QMessageBox.information(self, ui_text("Export"), ui_text("Run a query first."))
            return
        path, fmt = QFileDialog.getSaveFileName(self, ui_text("Export visible result set"), "results.csv",
                                                 "CSV (*.csv);;JSON (*.json)")
        if not path:
            return
        cols = model.columns
        rows = [[model.raw_value(i, j) for j in range(len(cols))] for i in range(model.rowCount())]
        try:
            if path.lower().endswith(".json") or (not Path(path).suffix and fmt.startswith("JSON")):
                if len(set(cols)) != len(cols):
                    raise ValueError(ui_text("Use unique column aliases before exporting JSON."))
                with atomic_text(path) as handle:
                    json.dump([dict(zip(cols, r)) for r in rows], handle, ensure_ascii=False,
                              indent=2, default=_json_value)
            else:
                with atomic_text(path, "utf-8-sig", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(cols)
                    writer.writerows([_csv_value(v) for v in row] for row in rows)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, ui_text("Export"), str(exc))

    def explain(self) -> None:
        editor = self.current_editor()
        stmt = statement_at(editor.toPlainText(), editor.textCursor().position(), self.ctx.db.dialect.name)
        if stmt:
            prefix = "EXPLAIN " if isinstance(self.ctx.db, RemoteDatabase) else "EXPLAIN QUERY PLAN "
            self._run(editor, [Statement(prefix + stmt.text, stmt.start, stmt.end)])

    def execute_all(self) -> None:
        """Run the selection, or the whole editor when nothing is selected."""
        editor = self.current_editor()
        cursor = editor.textCursor()
        if cursor.hasSelection():
            offset = cursor.selectionStart()
            text = editor.toPlainText()[offset:cursor.selectionEnd()]
        else:
            offset, text = 0, editor.toPlainText()
        statements = [Statement(s.text, s.start + offset, s.end + offset)
                      for s in split_statements(text, self.ctx.db.dialect.name)]
        self._run(editor, statements)

    def execute_current(self) -> None:
        """Run only the statement under the cursor (Shift+F5)."""
        editor = self.current_editor()
        statement = statement_at(editor.toPlainText(), editor.textCursor().position(), self.ctx.db.dialect.name)
        self._run(editor, [statement] if statement else [])

    def _run(self, editor: SqlEditor, statements: list[Statement]) -> None:
        if not self.ctx.db.is_open:
            QMessageBox.information(self, ui_text("Execute SQL"), ui_text("Open or create a database first."))
            return
        if not statements:
            self.messages.setPlainText(ui_text("Nothing to execute."))
            return
        if (
            isinstance(self.ctx.db, RemoteDatabase)
            and self.ctx.db.driver.ddl_auto_commits
            and self.ctx.db.has_unsaved_changes
            and any(remote_keyword(s.text, self.ctx.db.dialect.name)
                    in {"CREATE", "ALTER", "DROP", "TRUNCATE", "RENAME"} for s in statements)
        ):
            answer = QMessageBox.question(
                self,
                ui_text("Execute SQL"),
                ui_text(
                    "DDL statements (CREATE/ALTER/DROP/TRUNCATE/RENAME) automatically commit "
                    "pending changes on MySQL/MariaDB and cannot be reverted. Continue?"
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.messages.clear()
        editor.clear_error()

        if isinstance(self.ctx.db, RemoteDatabase):
            self._run_remote_async(editor, statements)
            return

        last_rows: StatementResult | None = None
        schema_changed = data_changed = False
        total_ms = 0.0
        attempted = 0
        progress = QProgressDialog(ui_text("Executing SQL…"), ui_text("Stop"), 0, 0, self)
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(500)
        start = time.monotonic()
        last = start

        def cancelled():
            nonlocal last
            now = time.monotonic()
            if now - start > 0.5 and now - last > 0.05:
                last = now
                if not progress.wasCanceled():
                    progress.show()
                    QApplication.processEvents()
            return int(progress.wasCanceled())

        sqlite_conn = self.ctx.db.connection if isinstance(self.ctx.db, Database) else None
        if sqlite_conn is not None:
            sqlite_conn.set_progress_handler(cancelled, 5000)
        try:
            for statement in statements:
                if sqlite_conn is not None and cancelled():
                    self.messages.appendPlainText(ui_text("Stopped."))
                    break
                attempted += 1
                result = execute_statement(self.ctx.db, statement, max_rows=10000)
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
            if sqlite_conn is not None:
                sqlite_conn.set_progress_handler(None, 0)
            progress.close()
            progress.deleteLater()
        self._apply_run_results(last_rows, attempted, total_ms, schema_changed, data_changed)

    def _apply_run_results(
        self,
        last_rows: StatementResult | None,
        attempted: int,
        total_ms: float,
        schema_changed: bool,
        data_changed: bool,
    ) -> None:
        # Show rows in the order the query returned them until a header is clicked.
        self.result_view.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        if last_rows is not None:
            self.result_model.set_result(last_rows.columns, last_rows.rows)
            self._resize_result_columns()
        else:
            self.result_model.set_result([], [])
        self.messages.appendPlainText(ui_text("\nTotal: {} statement(s), {:.0f} ms").format(attempted, total_ms))
        if schema_changed:
            self.ctx.refresh_schema()
        elif data_changed:
            self.ctx.data_changed.emit()

    def _resize_result_columns(self, sample_rows: int = 200, min_width: int = 60, max_width: int = 360) -> None:
        """Size result columns from headers and the first ``sample_rows`` rows.

        Limits measurement to fewer rows than the default Qt sampling limit,
        which stalls the UI thread on wide or large query results.
        """
        model = self.result_model
        cols = model.columnCount()
        if cols == 0:
            return
        rows = min(model.rowCount(), sample_rows)
        metrics = QFontMetrics(self.result_view.font())
        header_metrics = QFontMetrics(self.result_view.horizontalHeader().font())
        padding = 32
        for col in range(cols):
            header = str(model.headerData(col, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole) or "")
            width = header_metrics.horizontalAdvance(header) + padding
            if width < max_width:
                for row in range(rows):
                    value = model.data(model.index(row, col), Qt.ItemDataRole.DisplayRole)
                    if value is None:
                        continue
                    text = str(value)
                    if "\n" in text:
                        text = max(text.splitlines(), key=len, default="")
                    cell_w = metrics.horizontalAdvance(text) + padding
                    if cell_w > width:
                        width = cell_w
                        if width >= max_width:
                            break
            self.result_view.setColumnWidth(col, max(min_width, min(width, max_width)))

    @property
    def is_running(self) -> bool:
        """True while an asynchronous remote SQL execution is in progress."""
        return self.ctx.sql_running

    def _run_remote_async(self, editor: SqlEditor, statements: list[Statement]) -> None:
        if self.ctx.sql_running:
            return
        self.ctx.set_sql_running(True)
        remote_db = self.ctx.remote_db
        dialect = remote_db.dialect.name
        progress = QProgressDialog(ui_text("Executing SQL…"), ui_text("Stop"), 0, 0, self)
        progress.setWindowModality(Qt.WindowModality.NonModal)
        progress.setMinimumDuration(300)
        stopped = threading.Event()
        cancel_sent = threading.Event()

        def _cancel() -> None:
            try:
                remote_db.cancel()
            except Exception:
                pass  # best effort: the statement may have finished already
            finally:
                cancel_sent.set()

        def _stop() -> None:
            # Cancelling talks to the server too, so it must not block the window.
            stopped.set()
            threading.Thread(target=_cancel, daemon=True).start()

        progress.canceled.connect(_stop)

        def _work() -> tuple[list[StatementResult], StatementResult | None, float, bool, bool]:
            results: list[StatementResult] = []
            last_rows: StatementResult | None = None
            schema_changed = data_changed = False
            total_ms = 0.0
            for statement in statements:
                if stopped.is_set():
                    break
                res = execute_statement(remote_db, statement, max_rows=10000)
                results.append(res)
                total_ms += res.elapsed_ms
                keyword = remote_keyword(statement.text, dialect)
                writes = is_remote_write_sql(statement.text, dialect)
                if res.ok:
                    # SELECT ... INTO creates a table in PostgreSQL
                    schema_changed |= keyword in _SCHEMA_KEYWORDS or (writes and keyword == "SELECT")
                    data_changed |= writes or keyword not in _READ_KEYWORDS
                    if res.returns_rows:
                        last_rows = res
                else:
                    break
            if stopped.is_set():
                cancel_sent.wait(15)  # a late cancel request would hit the next statement
            return results, last_rows, total_ms, schema_changed, data_changed

        def _cleanup() -> None:
            # QProgressDialog.close() emits canceled() even when nobody pressed Stop.
            progress.canceled.disconnect(_stop)
            progress.close()
            progress.deleteLater()
            self.ctx.set_sql_running(False)

        def _done(payload: tuple[list[StatementResult], StatementResult | None, float, bool, bool]) -> None:
            results, last_rows, total_ms, schema_changed, data_changed = payload
            _cleanup()
            for res in results:
                self._log_result(res)
                if not res.ok:
                    editor.highlight_error(res.statement.start, res.statement.end)
            if stopped.is_set():
                self.messages.appendPlainText(ui_text("Stopped."))
            self._apply_run_results(last_rows, len(results), total_ms, schema_changed, data_changed)

        def _fail(message: str) -> None:
            _cleanup()
            self.messages.appendPlainText(f"Error: {message}")

        self.ctx.worker.submit(_work, on_done=_done, on_error=_fail)

    def _log_result(self, result: StatementResult) -> None:
        sql = " ".join(result.statement.text.split())
        if len(sql) > 200:
            sql = sql[:200] + "…"
        message = result.message()
        if result.error:
            message = ui_text("Error: {}").format(result.error)
        elif result.rows_affected >= 0:
            message = ui_text("{} rows affected in {:.0f} ms").format(result.rows_affected, result.elapsed_ms)
        elif not result.returns_rows:
            message = ui_text("Completed in {:.0f} ms").format(result.elapsed_ms)
        if result.returns_rows and result.ok:
            message = ui_text("{} rows in {:.0f} ms").format(len(result.rows), result.elapsed_ms)
            if result.truncated:
                message += ui_text(" (display limited to 10,000 rows)")
        self.messages.appendPlainText(f"{message}\n{sql}\n")
