"""Unit tests for multi-table JOIN SQL generation and FK suggestions."""

from __future__ import annotations

import sqlite3

import pytest

from sqlite_workbench.core.dialects import MYSQL_DIALECT, POSTGRES_DIALECT, SQLITE_DIALECT
from sqlite_workbench.core.join_builder import (
    JoinClause,
    JoinSpec,
    SelectedColumn,
    build_join_sql,
    suggest_joins,
)
from sqlite_workbench.core.schema import Column, ForeignKey, Schema, SchemaObject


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
        foreign_keys=[ForeignKey("books", ["book_id"], [], "NO ACTION", "NO ACTION")],
    )
    return Schema(tables=[authors, books, sales])


def test_build_three_table_chained_join_sqlite() -> None:
    spec = JoinSpec(
        from_table="sales",
        joins=[
            JoinClause(table="books", left_table="sales", left_column="book_id", right_column="id", join_type="INNER JOIN"),
            JoinClause(table="authors", left_table="books", left_column="author_id", right_column="id", join_type="LEFT JOIN"),
        ],
        columns=[
            SelectedColumn("sales", "id", alias="sale_id"),
            SelectedColumn("books", "title"),
            SelectedColumn("authors", "name", alias="author"),
        ],
        limit=50,
    )
    sql = build_join_sql(spec, SQLITE_DIALECT)
    assert '"sales"."id" AS "sale_id"' in sql
    assert 'INNER JOIN "books" ON "sales"."book_id" = "books"."id"' in sql
    assert 'LEFT JOIN "authors" ON "books"."author_id" = "authors"."id"' in sql
    assert sql.endswith("LIMIT 50;")

    # Verify the generated SQL actually executes on SQLite.
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, author_id INTEGER);
        CREATE TABLE sales (id INTEGER PRIMARY KEY, book_id INTEGER, qty INTEGER);
        INSERT INTO authors VALUES (1, 'Orhan Pamuk');
        INSERT INTO books VALUES (10, 'Sessiz Ev', 1);
        INSERT INTO sales VALUES (100, 10, 3);
        """
    )
    rows = conn.execute(sql).fetchall()
    assert rows == [(100, "Sessiz Ev", "Orhan Pamuk")]


def test_build_join_sql_mysql_and_postgres_dialects() -> None:
    spec = JoinSpec(
        from_table="books",
        schema_name="public",
        joins=[JoinClause(table="authors", left_column="author_id", right_column="id", join_type="RIGHT JOIN")],
    )
    pg_sql = build_join_sql(spec, POSTGRES_DIALECT)
    assert 'FROM "public"."books"' in pg_sql
    assert 'RIGHT JOIN "public"."authors" ON "books"."author_id" = "authors"."id"' in pg_sql

    mysql_sql = build_join_sql(
        JoinSpec(
            from_table="books",
            joins=[JoinClause(table="authors", left_column="author_id", right_column="id")],
        ),
        MYSQL_DIALECT,
    )
    assert "FROM `books`" in mysql_sql
    assert "INNER JOIN `authors` ON `books`.`author_id` = `authors`.`id`" in mysql_sql


def test_self_join_with_alias() -> None:
    spec = JoinSpec(
        from_table="employees",
        from_alias="e",
        joins=[JoinClause(table="employees", alias="m", left_table="e", left_column="manager_id", right_column="id")],
        columns=[SelectedColumn("e", "name"), SelectedColumn("m", "name", alias="manager")],
    )
    sql = build_join_sql(spec, SQLITE_DIALECT)
    assert 'FROM "employees" AS "e"' in sql
    assert 'INNER JOIN "employees" AS "m" ON "e"."manager_id" = "m"."id"' in sql


def test_validation_errors() -> None:
    with pytest.raises(ValueError, match="Base table"):
        build_join_sql(JoinSpec(from_table=""))

    with pytest.raises(ValueError, match="Unsupported join type"):
        build_join_sql(JoinSpec(from_table="a", joins=[JoinClause("b", "id", "a_id", join_type="CROSS JOIN")]))

    with pytest.raises(ValueError, match="not in the query yet"):
        build_join_sql(JoinSpec(from_table="a", joins=[JoinClause("b", "id", "a_id", left_table="missing")]))

    with pytest.raises(ValueError, match="Duplicate table or alias"):
        build_join_sql(JoinSpec(from_table="a", joins=[JoinClause("a", "id", "parent_id")]))

    with pytest.raises(ValueError, match="unknown table"):
        build_join_sql(JoinSpec(from_table="a", columns=[SelectedColumn("ghost", "id")]))


def test_suggest_joins_both_directions_and_pk_fallback() -> None:
    schema = _sample_schema()
    # sales -> books (books has empty to_columns in sales FK, falls back to books PK 'id')
    assert suggest_joins(schema, ["sales"], "books") == [("sales", (("book_id", "id"),))]
    # reverse direction: books -> sales
    assert suggest_joins(schema, ["books"], "sales") == [("books", (("id", "book_id"),))]
    # 3rd table added to [sales, books]
    assert suggest_joins(schema, ["sales", "books"], "authors") == [("books", (("author_id", "id"),))]


def test_multi_column_key_joins_on_every_column() -> None:
    clause = JoinClause("kurs", "donem", "donem", more_columns=(("kod", "kod"),))
    sql = build_join_sql(JoinSpec(from_table="kayit", joins=[clause]))
    assert 'ON "kayit"."donem" = "kurs"."donem" AND "kayit"."kod" = "kurs"."kod"' in sql
