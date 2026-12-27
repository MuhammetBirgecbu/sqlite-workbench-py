"""UI tests for JoinDialog and SqlTab integration."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from sqlite_workbench.core.database import Database
from sqlite_workbench.core.executor import execute_script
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


def test_sql_tab_join_action_executes_query(tmp_path: Path) -> None:
    app = _app()
    # Own settings file: the test must not touch the recent files of the person running it.
    win = MainWindow(Settings(QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)))
    try:
        assert win.open_database(str(Path(__file__).parents[1] / "examples" / "bookstore.db"), read_only=True)
        assert win.sql_tab.join_action.isEnabled()
        dlg = JoinDialog(win.ctx.schema, dialect=win.ctx.db.dialect, parent=win)
        sql = dlg.generated_sql()
        assert "JOIN" in sql
        win.sql_tab.current_editor().setPlainText(sql)
        win.sql_tab.execute_all()
        assert win.sql_tab.result_model.rowCount() > 0
    finally:
        win.ctx.worker.shutdown()
        win.ctx.db.close()
        win.deleteLater()
        app.processEvents()


@pytest.fixture
def shop():
    """Three linked tables, one unrelated table and a two-column key."""
    _app()
    db = Database()
    db.open_memory()
    for sql in (
        "CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT)",
        "CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, author_id INTEGER REFERENCES authors(id))",
        "CREATE TABLE cities (id INTEGER PRIMARY KEY, name TEXT)",
        "CREATE TABLE orders (id INTEGER PRIMARY KEY)",
        "CREATE TABLE items (id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id),"
        " book_id INTEGER REFERENCES books(id))",
        "CREATE TABLE kurs (donem TEXT, kod TEXT, PRIMARY KEY (donem, kod))",
        "CREATE TABLE kayit (ogrenci TEXT, donem TEXT, kod TEXT,"
        " FOREIGN KEY (donem, kod) REFERENCES kurs (donem, kod))",
        "INSERT INTO authors VALUES (1, 'Yaşar Kemal'), (2, 'Orhan Pamuk')",
        "INSERT INTO books VALUES (10, 'İnce Memed', 1), (20, 'Kar', 2)",
        "INSERT INTO orders VALUES (5)",
        "INSERT INTO items VALUES (1, 5, 20)",
        "INSERT INTO kurs VALUES ('güz', 'A'), ('güz', 'B')",
        "INSERT INTO kayit VALUES ('Ali', 'güz', 'A')",
    ):
        db.execute(sql)
    db.commit()
    yield db
    db.close()


def _dialog(db: Database, base: str, *right_tables: str) -> JoinDialog:
    dlg = JoinDialog(db.load_schema())
    dlg.base_table_combo.setCurrentText(base)
    while len(dlg._rows) < len(right_tables):
        dlg.add_join_row()
    for row, table in zip(dlg._rows, right_tables):
        row.right_table_combo.setCurrentText(table)
    return dlg


def _rows(db: Database, dlg: JoinDialog) -> list[tuple]:
    result = list(execute_script(db, dlg.generated_sql()))[0]
    assert result.error is None
    return result.rows


def test_changing_the_base_table_follows_its_foreign_key(shop) -> None:
    dlg = _dialog(shop, "items", "books")
    assert 'ON "items"."book_id" = "books"."id"' in dlg.generated_sql()
    assert _rows(shop, dlg) == [(1, 5, 20, 20, "Kar", 2)]


def test_alias_keeps_later_joins_and_checked_columns(shop) -> None:
    dlg = _dialog(shop, "items", "books", "authors")
    dlg._set_all_columns(True)
    before = _rows(shop, dlg)
    for text in ("k", "ki", "kitap"):
        dlg._rows[0].alias_edit.setText(text)
    assert 'ON "kitap"."author_id" = "authors"."id"' in dlg.generated_sql()
    assert _rows(shop, dlg) == before


def test_removing_a_table_never_leaves_an_invented_link(shop) -> None:
    dlg = _dialog(shop, "items", "books", "authors")
    dlg.remove_join_row(dlg._rows[0])
    assert dlg.generated_sql() == ""
    assert "authors" in dlg.status_label.text()
    dlg.base_table_combo.setCurrentText("books")
    assert 'ON "books"."author_id" = "authors"."id"' in dlg.generated_sql()


def test_unrelated_tables_need_an_explicit_choice(shop) -> None:
    dlg = _dialog(shop, "books", "cities")
    assert dlg.generated_sql() == "" and not dlg.run_button.isEnabled()
    dlg._rows[0].left_col_combo.setCurrentText("id")
    dlg._rows[0].right_col_combo.setCurrentText("id")
    assert 'ON "books"."id" = "cities"."id"' in dlg.generated_sql()


def test_two_column_key_does_not_multiply_rows(shop) -> None:
    dlg = _dialog(shop, "kayit", "kurs")
    assert _rows(shop, dlg) == [("Ali", "güz", "A", "güz", "A")]


def test_chosen_left_table_is_respected(shop) -> None:
    dlg = _dialog(shop, "orders", "books", "items")
    left = dlg._rows[1].left_table_combo
    for name in ("books", "orders"):
        left.setCurrentText(name)
        assert left.currentText() == name
        assert (dlg._rows[1].to_clause().left_table, dlg._rows[1].left_col_combo.currentText()) == (name, "id")


def test_same_table_twice_and_repeated_column_names(shop) -> None:
    dlg = _dialog(shop, "books", "books")
    assert dlg._rows[0].alias_edit.text() == "books_2"
    dlg = _dialog(shop, "books", "authors")
    dlg._set_all_columns(True)
    result = list(execute_script(shop, dlg.generated_sql()))[0]
    assert result.columns == ["books_id", "title", "author_id", "authors_id", "name"]
