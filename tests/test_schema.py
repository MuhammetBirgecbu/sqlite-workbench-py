"""Tests for schema introspection on the bookstore sample database."""

from __future__ import annotations

from sqlite_workbench.core import schema
from sqlite_workbench.core.database import Database


def test_load_schema_finds_all_object_types(file_db: Database) -> None:
    result = schema.load_schema(file_db)
    assert {t.name for t in result.tables} >= {"authors", "books", "customers", "orders", "order_items"}
    assert [v.name for v in result.views] == ["book_details"]
    assert {i.name for i in result.indexes} >= {"idx_books_author", "idx_orders_customer_date"}
    assert [t.name for t in result.triggers] == ["trg_order_items_total"]


def test_system_tables_are_hidden_by_default(file_db: Database) -> None:
    names = {t.name for t in schema.load_schema(file_db).tables}
    assert "sqlite_sequence" not in names
    assert "sqlite_sequence" in {t.name for t in schema.load_schema(file_db, include_system=True).tables}


def test_table_columns(file_db: Database) -> None:
    columns = schema.table_columns(file_db, "books")
    assert [c.name for c in columns][:3] == ["id", "title", "author_id"]
    title = columns[1]
    assert title.type == "TEXT" and title.not_null
    price = next(c for c in columns if c.name == "price")
    assert price.default == "0.0"


def test_view_columns(file_db: Database) -> None:
    view = schema.load_schema(file_db).find("book_details")
    assert view is not None and view.type == "view"
    assert "author" in [c.name for c in view.columns]


def test_index_columns(file_db: Database) -> None:
    cols = schema.index_columns(file_db, "idx_orders_customer_date")
    assert [c.name for c in cols] == ["customer_id", "order_date"]


def test_foreign_keys(file_db: Database) -> None:
    fks = schema.foreign_keys(file_db, "order_items")
    targets = {(fk.table, fk.from_columns[0], fk.on_delete) for fk in fks}
    assert ("orders", "order_id", "CASCADE") in targets
    assert ("books", "book_id", "NO ACTION") in targets


def test_primary_key_and_rowid(file_db: Database) -> None:
    assert schema.primary_key_columns(file_db, "order_items") == ["order_id", "book_id"]
    assert not schema.has_rowid(file_db, "order_items")
    assert schema.has_rowid(file_db, "books")
    assert not schema.has_rowid(file_db, "book_details")


def test_row_count_and_create_statement(file_db: Database) -> None:
    assert schema.row_count(file_db, "authors") == 8
    assert schema.create_statement(file_db, "authors").startswith("CREATE TABLE authors")
    assert schema.object_type(file_db, "BOOK_DETAILS") == "view"
