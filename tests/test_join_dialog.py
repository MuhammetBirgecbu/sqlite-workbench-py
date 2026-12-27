"""UI tests for JoinDialog and SqlTab integration."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from sqlite_workbench.core.schema import Column, ForeignKey, Schema, SchemaObject
from sqlite_workbench.ui.dialogs.join_dialog import JoinDialog
from sqlite_workbench.ui.main_window import MainWindow
from sqlite_workbench.utils.settings import Settings


def _sample_schema() -> Schema:
    authors = SchemaObject(
        type="table",
        name="authors",
        tbl_name="authors",
        sql=None,
        columns=[Column(0, "id", "INTEGER", True, None, 1), Column(1, "name", "TEXT", True, None, 0)],
    )
    books = SchemaObject(
        type="table",
        name="books",
        tbl_name="books",
        sql=None,
        columns=[
            Column(0, "id", "INTEGER", True, None, 1),
            Column(1, "title", "TEXT", True, None, 0),
            Column(2, "author_id", "INTEGER", True, None, 0),
        ],
        foreign_keys=[ForeignKey("authors", ["author_id"], ["id"], "NO ACTION", "NO ACTION")],
    )
    sales = SchemaObject(
        type="table",
        name="sales",
        tbl_name="sales",
        sql=None,
        columns=[
            Column(0, "id", "INTEGER", True, None, 1),
            Column(1, "book_id", "INTEGER", True, None, 0),
            Column(2, "qty", "INTEGER", True, None, 0),
        ],
        foreign_keys=[ForeignKey("books", ["book_id"], ["id"], "NO ACTION", "NO ACTION")],
    )
    return Schema(tables=[authors, books, sales])


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_join_dialog_fk_suggestion_and_chained_joins() -> None:
    _app()
    dlg = JoinDialog(_sample_schema())
    # Default base is authors, first join defaults to books with FK suggestion authors.id = books.author_id
    sql = dlg.generated_sql()
    assert 'FROM "authors"' in sql
    assert 'INNER JOIN "books" ON "authors"."id" = "books"."author_id"' in sql

    # Add a 2nd join (3rd table: sales)
    dlg.add_join_row()
    sql2 = dlg.generated_sql()
    assert 'INNER JOIN "sales" ON "books"."id" = "sales"."book_id"' in sql2

    # Check one column and verify SELECT list updates
    dlg.columns_list.item(0).setCheckState(Qt.CheckState.Checked)
    assert 'SELECT "authors"."id"' in dlg.generated_sql()


def test_sql_tab_join_action_executes_query() -> None:
    _app()
    win = MainWindow(Settings())
    assert win.open_database("examples/bookstore.db", read_only=True)
    assert win.sql_tab.join_action.isEnabled()

    dlg = JoinDialog(win.ctx.schema, dialect=win.ctx.db.dialect, parent=win)
    sql = dlg.generated_sql()
    assert "JOIN" in sql
    win.sql_tab.current_editor().setPlainText(sql)
    win.sql_tab.execute_all()
    assert win.sql_tab.result_model.rowCount() > 0
