"""Tests for CREATE TABLE generation, parsing and the safe table rebuild."""

from __future__ import annotations

import pytest

from sqlite_workbench.core import schema
from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.table_builder import (
    ColumnDef,
    IndexDef,
    TableDef,
    alter_table,
    build_create_index,
    build_create_table,
    create_index,
    create_table,
    format_default,
    load_table_def,
    parse_create_table,
)


def test_build_simple_table() -> None:
    table = TableDef("t", [
        ColumnDef("id", "INTEGER", primary_key=True, autoincrement=True),
        ColumnDef("name", "TEXT", not_null=True, unique=True, default="unknown"),
    ])
    sql = build_create_table(table)
    assert '"id" INTEGER PRIMARY KEY AUTOINCREMENT' in sql
    assert "\"name\" TEXT NOT NULL UNIQUE DEFAULT 'unknown'" in sql


def test_composite_primary_key_and_options() -> None:
    table = TableDef("pairs", [ColumnDef("a", "INTEGER", primary_key=True),
                               ColumnDef("b", "TEXT", primary_key=True)], without_rowid=True)
    sql = build_create_table(table)
    assert 'PRIMARY KEY ("a", "b")' in sql
    assert sql.endswith(") WITHOUT ROWID;")


@pytest.mark.parametrize(
    "table",
    [
        TableDef("", [ColumnDef("a")]),
        TableDef("t", []),
        TableDef("t", [ColumnDef("a"), ColumnDef("A")]),
        TableDef("t", [ColumnDef("a", "TEXT", primary_key=True, autoincrement=True)]),
        TableDef("t", [ColumnDef("a")], without_rowid=True),
    ],
)
def test_invalid_definitions_are_rejected(table: TableDef) -> None:
    with pytest.raises(ValueError):
        build_create_table(table)


def test_format_default() -> None:
    assert format_default("42") == "42"
    assert format_default("-1.5") == "-1.5"
    assert format_default("CURRENT_TIMESTAMP") == "CURRENT_TIMESTAMP"
    assert format_default("hello") == "'hello'"
    assert format_default("'kept'") == "'kept'"
    assert format_default("(1 + 1)") == "(1 + 1)"


def test_parse_create_table_round_trip() -> None:
    sql = (
        'CREATE TABLE "items" (\n'
        '  id INTEGER PRIMARY KEY AUTOINCREMENT,\n'
        '  code VARCHAR(10) NOT NULL UNIQUE COLLATE NOCASE,\n'
        "  price DECIMAL(10, 2) DEFAULT 0 CHECK (price >= 0),\n"
        "  owner INTEGER REFERENCES users(id) ON DELETE CASCADE,\n"
        "  note TEXT DEFAULT 'n/a',\n"
        "  CHECK (length(code) > 1)\n"
        ")"
    )
    table = parse_create_table(sql)
    assert table.name == "items"
    id_col, code, price, owner, note = table.columns
    assert id_col.primary_key and id_col.autoincrement and id_col.type == "INTEGER"
    assert code.type == "VARCHAR(10)" and code.not_null and code.unique and code.collate == "NOCASE"
    assert price.type == "DECIMAL(10, 2)" and price.default == "0" and price.check == "price >= 0"
    assert owner.fk_table == "users" and owner.fk_column == "id"
    assert owner.fk_clause == "ON DELETE CASCADE"
    assert note.default == "'n/a'"
    assert table.constraints == ["CHECK (length(code) > 1)"]
    # The regenerated statement must be valid SQL for SQLite.
    db = Database()
    db.open_memory()
    db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
    db.execute(build_create_table(table))
    db.close()


def test_parse_table_level_constraints() -> None:
    table = parse_create_table(
        "CREATE TABLE x (a INT, b INT, c INT, PRIMARY KEY (a, b), UNIQUE (c), "
        "FOREIGN KEY (c) REFERENCES y(z), UNIQUE (a, c)) WITHOUT ROWID"
    )
    a, b, c = table.columns
    assert a.primary_key and b.primary_key and not c.primary_key
    assert c.unique and c.fk_table == "y" and c.fk_column == "z"
    assert table.constraints == ["UNIQUE (a, c)"]
    assert table.without_rowid


def test_create_table_and_index(db: Database) -> None:
    create_table(db, TableDef("notes", [ColumnDef("id", "INTEGER", primary_key=True),
                                         ColumnDef("body", "TEXT")]))
    create_index(db, IndexDef("idx_notes_body", "notes", [("body", "DESC")], unique=True))
    assert schema.object_type(db, "notes") == "table"
    assert schema.object_type(db, "idx_notes_body") == "index"
    assert "UNIQUE INDEX" in build_create_index(IndexDef("i", "t", [("a", "ASC")], unique=True))


def test_alter_table_keeps_data_when_adding_renaming_and_dropping(db: Database) -> None:
    db.execute("CREATE INDEX idx_people_name ON people(name)")
    db.commit()
    table = load_table_def(db, "people")
    table.name = "persons"
    table.column("name").name = "full_name"
    table.columns = [c for c in table.columns if c.name != "age"]
    table.columns.append(ColumnDef("email", "TEXT", default="none"))
    warnings = alter_table(db, "people", table)
    assert warnings == []
    rows = db.query("SELECT id, full_name, email FROM persons ORDER BY id")
    assert rows == [(1, "Ada", "none"), (2, "Linus", "none"), (3, "Grace", "none")]
    assert schema.object_type(db, "people") is None
    index_sql = schema.create_statement(db, "idx_people_name")
    assert '"persons"' in index_sql and '"full_name"' in index_sql


def test_alter_table_can_be_reverted(db: Database) -> None:
    table = load_table_def(db, "people")
    table.columns = table.columns[:2]
    alter_table(db, "people", table)
    assert [c.name for c in schema.table_columns(db, "people")] == ["id", "name"]
    db.rollback()
    assert [c.name for c in schema.table_columns(db, "people")] == ["id", "name", "age"]
    assert db.query_value("SELECT age FROM people WHERE name = 'Linus'") == 54


def test_alter_table_with_foreign_keys(file_db: Database) -> None:
    before = file_db.query("SELECT * FROM authors ORDER BY id")
    table = load_table_def(file_db, "authors")
    table.column("country").not_null = False
    table.columns.append(ColumnDef("website", "TEXT"))
    alter_table(file_db, "authors", table)
    file_db.commit()
    after = file_db.query("SELECT id, name, country, born FROM authors ORDER BY id")
    assert after == before
    assert file_db.query("PRAGMA foreign_key_check") == []
    assert file_db.query_value("PRAGMA foreign_keys") == 1
    # The view and the AUTOINCREMENT still work after the rebuild.
    assert file_db.query_value("SELECT count(*) FROM book_details") == 14
    assert "AUTOINCREMENT" in schema.create_statement(file_db, "authors")


def test_alter_table_rejects_constraint_violation(db: Database) -> None:
    table = load_table_def(db, "people")
    table.column("age").not_null = True  # Grace has a NULL age
    with pytest.raises(DatabaseError):
        alter_table(db, "people", table)
    assert [c.name for c in schema.table_columns(db, "people")] == ["id", "name", "age"]
    assert db.query_value("SELECT count(*) FROM people") == 3
