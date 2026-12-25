"""Live PostgreSQL integration tests (skipped unless ``SW_TEST_PG_DSN`` is set).

Safe to run against a local development database: every test object is created
inside a uniquely named temporary schema ``sw_test_tmp_<pid>`` and dropped with
``CASCADE`` on teardown.
"""

from __future__ import annotations

from decimal import Decimal
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt

from sqlite_workbench.core.database import DatabaseError, ReadOnlyError
from sqlite_workbench.core.drivers import ConnectParams
from sqlite_workbench.core.executor import execute_script
from sqlite_workbench.core.exporters import export_csv, export_json
from sqlite_workbench.core.remote import RemoteDatabase
from sqlite_workbench.models.table_model import TableModel

PG_DSN = os.environ.get("SW_TEST_PG_DSN")
pytestmark = pytest.mark.remote


@pytest.fixture
def pg_db():
    if not PG_DSN:
        pytest.skip("Set SW_TEST_PG_DSN to run live PostgreSQL tests.")
    schema_name = f"sw_test_tmp_{os.getpid()}"
    params = ConnectParams.from_dsn(PG_DSN, read_only=False)
    db = RemoteDatabase()
    db.connect(params)
    db.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
    db.execute(f'CREATE SCHEMA "{schema_name}"')
    db.commit()
    db.set_schema(schema_name)
    try:
        yield db, schema_name
    finally:
        try:
            db.rollback()
            db.set_schema("public")
            db.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
            db.commit()
        finally:
            db.close()


def test_postgres_end_to_end(pg_db, tmp_path: Path) -> None:
    db, schema_name = pg_db
    assert "PostgreSQL" in db.server_version()
    assert schema_name in db.list_schemas()

    # Create sample schema with PK, FK, index, view, rich types, and literal '%'
    setup_sql = """
    CREATE TABLE authors (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL
    );
    CREATE TABLE books (
        id SERIAL PRIMARY KEY,
        author_id INTEGER NOT NULL REFERENCES authors(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        price NUMERIC(10, 2) NOT NULL,
        meta JSONB,
        cover BYTEA
    );
    CREATE INDEX idx_books_author ON books(author_id);
    CREATE VIEW expensive_books AS SELECT title, price FROM books WHERE price >= 50;
    INSERT INTO authors (name) VALUES ('Orhan Pamuk'), ('Yaşar Kemal');
    INSERT INTO books (author_id, title, price, meta, cover) VALUES
        (1, 'Sessiz Ev 100%', 85.50, '{"year": 1983}', '\\x89504e47'),
        (2, 'İnce Memed', 42.25, '{"year": 1955}', NULL);
    """
    for res in execute_script(db, setup_sql):
        assert res.ok, res.error
    db.commit()
    assert not db.has_unsaved_changes

    # Introspect schema
    schema = db.load_schema()
    table_names = {t.name for t in schema.tables}
    assert {"authors", "books"} <= table_names
    assert {v.name for v in schema.views} == {"expensive_books"}
    assert any(ix.name == "idx_books_author" for ix in schema.indexes)

    books_obj = schema.find("books")
    assert books_obj is not None
    assert any(c.name == "id" and c.pk == 1 for c in books_obj.columns)
    assert any(
        fk.table == "authors" and fk.from_columns == ["author_id"] and fk.on_delete == "CASCADE"
        for fk in books_obj.foreign_keys
    )

    # Browse Data model: filter, search, sort (read-only)
    model = TableModel(db)
    model.set_table("books")
    assert not model.editable
    assert model.total_rows == 2
    assert model.raw_value(0, 3) in (Decimal("85.50"), Decimal("42.25"))

    model.set_filter(2, "100%")
    assert model.total_rows == 1
    assert model.raw_value(0, 2) == "Sessiz Ev 100%"

    model.set_filter(2, "")
    model.search_all("kemal")
    assert model.total_rows == 0
    model.search_all("memed")
    assert model.total_rows == 1
    model.search_all("")
    model.sort(3, Qt.SortOrder.DescendingOrder)
    assert model.raw_value(0, 3) == Decimal("85.50")

    # Auto-savepoint recovery inside pending transaction + rollback
    db.execute("INSERT INTO authors (name) VALUES (%s)", ("Sabahattin Ali",))
    assert db.has_unsaved_changes
    with pytest.raises(DatabaseError):
        db.execute("SELECT * FROM non_existent_table_xyz")
    assert db.has_unsaved_changes
    assert db.query_value("SELECT count(*) FROM authors") == 3
    db.rollback()
    assert not db.has_unsaved_changes
    assert db.query_value("SELECT count(*) FROM authors") == 2

    # CSV & JSON export with Decimal, JSONB, and BYTEA
    csv_path = tmp_path / "books.csv"
    json_path = tmp_path / "books.json"
    assert export_csv(db, "books", csv_path) == 2
    assert export_json(db, ["books"], json_path) == 2
    exported = json.loads(json_path.read_text(encoding="utf-8"))
    assert exported[0]["price"] in ("85.50", "42.25")

    # Read-only connection mode
    ro_params = ConnectParams.from_dsn(PG_DSN, read_only=True)
    ro_params.schema = schema_name
    ro_db = RemoteDatabase()
    ro_db.connect(ro_params)
    try:
        assert ro_db.query_value("SELECT count(*) FROM books") == 2
        with pytest.raises(ReadOnlyError):
            ro_db.execute("DELETE FROM books")
    finally:
        ro_db.close()
