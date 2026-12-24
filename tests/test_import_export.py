"""Round-trip tests for CSV, JSON and SQL import/export."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.exporters import CsvExportOptions, export_csv, export_json, export_sql
from sqlite_workbench.core.importers import (
    CsvOptions,
    guess_type,
    import_csv,
    import_sql_file,
    parse_csv_text,
    read_csv,
    sniff_separator,
)
from sqlite_workbench.core.schema import load_schema, table_columns


def test_csv_round_trip(db: Database, tmp_path: Path) -> None:
    path = tmp_path / "people.csv"
    assert export_csv(db, "people", path) == 3
    import_csv(db, path, "people_copy", CsvOptions())
    original = db.query("SELECT id, name, age FROM people ORDER BY id")
    copy = db.query("SELECT id, name, age FROM people_copy ORDER BY id")
    assert copy == original  # types are guessed, NULLs become empty and back to NULL
    types = {c.name: c.type for c in table_columns(db, "people_copy")}
    assert types == {"id": "INTEGER", "name": "TEXT", "age": "INTEGER"}


def test_csv_with_semicolon_and_unicode(db: Database, tmp_path: Path) -> None:
    path = tmp_path / "cities.csv"
    path.write_text("city;population\nİstanbul;15.5\n\"Bogotá; DC\";7.4\n", encoding="utf-8")
    assert sniff_separator(path) == ";"
    header, rows = read_csv(path, CsvOptions(separator=";"))
    assert header == ["city", "population"]
    assert rows[1] == ["Bogotá; DC", "7.4"]
    import_csv(db, path, "cities", CsvOptions(separator=";"))
    assert db.query("SELECT population FROM cities WHERE city = 'İstanbul'") == [(15.5,)]


def test_csv_without_header_and_ragged_rows() -> None:
    header, rows = parse_csv_text(io.StringIO("1,2,3\n4,5\n"), CsvOptions(has_header=False))
    assert header == ["field1", "field2", "field3"]
    assert rows == [["1", "2", "3"], ["4", "5", ""]]


def test_csv_append_requires_same_width(db: Database, tmp_path: Path) -> None:
    path = tmp_path / "two.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(DatabaseError):
        import_csv(db, path, "people", CsvOptions())


def test_guess_type() -> None:
    assert guess_type(["1", "", "3"]) == "INTEGER"
    assert guess_type(["1", "2.5"]) == "REAL"
    assert guess_type(["1", "x"]) == "TEXT"
    assert guess_type(["", ""]) == "TEXT"


def test_csv_export_options(db: Database, tmp_path: Path) -> None:
    path = tmp_path / "out.csv"
    export_csv(db, "people", path, CsvExportOptions(separator="\t", include_header=False, newline="\n"))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "1\tAda\t36"
    assert lines[2] == "3\tGrace\t"


def test_json_export(file_db: Database, tmp_path: Path) -> None:
    path = tmp_path / "authors.json"
    assert export_json(file_db, ["authors"], path) == 8
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data[0]["name"] == "Orhan Pamuk"
    multi = tmp_path / "multi.json"
    export_json(file_db, ["authors", "books"], multi)
    both = json.loads(multi.read_text(encoding="utf-8"))
    assert set(both) == {"authors", "books"}
    assert isinstance(both["books"][0]["cover"], str)  # BLOB as base64


def test_json_export_compact_and_empty(db: Database, tmp_path: Path) -> None:
    db.execute("CREATE TABLE empty_tbl (id INTEGER PRIMARY KEY, label TEXT)")
    empty_path = tmp_path / "empty.json"
    assert export_json(db, ["empty_tbl"], empty_path, indent=2) == 0
    assert empty_path.read_text(encoding="utf-8") == "[]"

    compact_path = tmp_path / "compact.json"
    assert export_json(db, ["people"], compact_path, indent=None) == 3
    text = compact_path.read_text(encoding="utf-8")
    assert "\n" not in text
    assert [row["id"] for row in json.loads(text)] == [1, 2, 3]

    multi_compact = tmp_path / "multi_compact.json"
    assert export_json(db, ["empty_tbl", "people"], multi_compact, indent=None) == 3
    multi_data = json.loads(multi_compact.read_text(encoding="utf-8"))
    assert multi_data["empty_tbl"] == []
    assert len(multi_data["people"]) == 3


def test_sql_dump_round_trip(file_db: Database, tmp_path: Path) -> None:
    dump = tmp_path / "dump.sql"
    export_sql(file_db, dump)
    target = Database()
    target.create(tmp_path / "copy.db")
    import_sql_file(target, dump)
    target.commit()
    for table in ("authors", "books", "orders", "order_items", "customers"):
        query = f"SELECT * FROM {table} ORDER BY 1, 2"
        assert target.query(query) == file_db.query(query), table
    copied = load_schema(target)
    assert {v.name for v in copied.views} == {"book_details"}
    assert {t.name for t in copied.triggers} == {"trg_order_items_total"}
    assert {i.name for i in copied.indexes} >= {"idx_books_author"}
    target.close()


def test_sql_dump_selected_tables_schema_only(file_db: Database, tmp_path: Path) -> None:
    dump = tmp_path / "authors.sql"
    export_sql(file_db, dump, tables=["authors"], include_data=False)
    text = dump.read_text(encoding="utf-8")
    assert "CREATE TABLE authors" in text
    assert "INSERT INTO" not in text
    assert "books" not in text


def test_failed_sql_import_is_rolled_back(db: Database, tmp_path: Path) -> None:
    script = tmp_path / "bad.sql"
    script.write_text("INSERT INTO people (name) VALUES ('ok');\nINSERT INTO nowhere VALUES (1);\n",
                      encoding="utf-8")
    with pytest.raises(DatabaseError):
        import_sql_file(db, script)
    assert db.query_value("SELECT count(*) FROM people") == 3
