"""Export data from the database: CSV, JSON and SQL dump files."""

from __future__ import annotations

from contextlib import contextmanager
from tempfile import NamedTemporaryFile
import base64
import csv
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO
from uuid import UUID

from sqlite_workbench.core.connection import DatabaseLike
from sqlite_workbench.core.database import Database
from sqlite_workbench.core.schema import foreign_keys, table_columns, table_names
from sqlite_workbench.core.sqlutils import quote_identifier, quote_literal


@dataclass
class CsvExportOptions:
    """How a CSV file is written."""

    separator: str = ","
    quote: str = '"'
    include_header: bool = True
    newline: str = "\r\n"
    encoding: str = "utf-8"


def iter_rows(db: DatabaseLike, table: str, batch_size: int = 1000) -> tuple[list[str], Iterator[tuple[Any, ...]]]:
    """Return the column names of ``table`` and an iterator over all of its rows."""
    cursor = db.execute(f"SELECT * FROM {db.dialect.quote_identifier(table)}")
    columns = [d[0] for d in (cursor.description or ())]

    def generate() -> Iterator[tuple[Any, ...]]:
        while True:
            batch = cursor.fetchmany(batch_size)
            if not batch:
                return
            yield from batch

    return columns, generate()


@contextmanager
def atomic_text(path, encoding="utf-8", newline=None):
    """Replace the destination only after every row was written successfully."""
    target = Path(path)
    with NamedTemporaryFile(mode="w", dir=target.parent, encoding=encoding,
                            newline=newline, delete=False) as handle:
        temp = Path(handle.name)
        try:
            yield handle
            handle.close()
            temp.replace(target)
        finally:
            handle.close()
            temp.unlink(missing_ok=True)


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (Decimal, UUID, timedelta)):
        return str(value)
    return value


def write_csv(handle: TextIO, columns: list[str], rows: Iterable[tuple[Any, ...]],
              options: CsvExportOptions) -> int:
    """Write rows as CSV to an open text file; returns the number of rows."""
    writer = csv.writer(handle, delimiter=options.separator, quotechar=options.quote or '"',
                        quoting=csv.QUOTE_MINIMAL if options.quote else csv.QUOTE_NONE,
                        escapechar=None if options.quote else "\\", lineterminator=options.newline)
    if options.include_header:
        writer.writerow(columns)
    count = 0
    for row in rows:
        writer.writerow([_csv_value(v) for v in row])
        count += 1
    return count


def export_csv(db: DatabaseLike, table: str, path: str | Path, options: CsvExportOptions | None = None) -> int:
    """Export a table or view to a CSV file and return the number of rows written."""
    options = options or CsvExportOptions()
    columns, rows = iter_rows(db, table)
    with atomic_text(path, options.encoding, newline="") as handle:
        return write_csv(handle, columns, rows, options)


def _json_value(value: Any) -> Any:
    """Convert non-JSON-native SQL values (BLOB, Decimal, datetime, UUID, ...) safely."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID, timedelta)):
        return str(value)
    return value


def table_to_records(db: DatabaseLike, table: str) -> list[dict[str, Any]]:
    """All rows of a table as a list of ``{column: value}`` dictionaries."""
    columns, rows = iter_rows(db, table)
    return [{c: _json_value(v) for c, v in zip(columns, row)} for row in rows]


def _write_json_table(
    handle: TextIO,
    db: DatabaseLike,
    table: str,
    indent: int | None = 2,
    depth: int = 0,
) -> int:
    """Stream one table as a JSON array directly to ``handle``."""
    columns, rows = iter_rows(db, table)
    pad = " " * (indent * depth) if indent is not None else ""
    item_pad = " " * (indent * (depth + 1)) if indent is not None else ""
    nl = "\n" if indent is not None else ""
    sep = f",{nl}" if indent is not None else ", "

    count = 0
    handle.write("[")
    for row in rows:
        record = {c: _json_value(v) for c, v in zip(columns, row)}
        encoded = json.dumps(record, ensure_ascii=False, indent=indent)
        if indent is not None:
            encoded = encoded.replace("\n", f"\n{item_pad}")
            handle.write(f"{sep if count else nl}{item_pad}{encoded}")
        else:
            handle.write(f"{sep if count else ''}{encoded}")
        count += 1
    if count and indent is not None:
        handle.write(f"{nl}{pad}")
    handle.write("]")
    return count


def export_json(db: DatabaseLike, tables: list[str], path: str | Path, indent: int | None = 2) -> int:
    """Stream tables to JSON.

    One table is written as a list of row objects; several tables as an object
    ``{"table": [rows...]}``. Returns the total number of rows written.
    """
    total = 0
    with atomic_text(path) as handle:
        if len(tables) == 1:
            total = _write_json_table(handle, db, tables[0], indent=indent, depth=0)
        else:
            nl = "\n" if indent is not None else ""
            item_pad = " " * indent if indent is not None else ""
            sep = f",{nl}" if indent is not None else ", "
            handle.write("{")
            for idx, name in enumerate(tables):
                if idx:
                    handle.write(sep)
                elif nl:
                    handle.write(nl)
                handle.write(f"{item_pad}{json.dumps(name, ensure_ascii=False)}: ")
                total += _write_json_table(handle, db, name, indent=indent, depth=1)
            if tables and nl:
                handle.write(nl)
            handle.write("}")
    return total


def parents_first(db: Database, tables: list[str]) -> list[str]:
    """Order tables so that tables referenced by foreign keys come before the tables using them.

    This lets a dump be imported with foreign keys switched on. Cycles cannot be
    ordered; their tables simply keep their original order.
    """
    lookup = {t.lower(): t for t in tables}
    parents = {
        t: {fk.table.lower() for fk in foreign_keys(db, t)} & lookup.keys() - {t.lower()}
        for t in tables
    }
    ordered: list[str] = []
    placed: set[str] = set()
    remaining = list(tables)
    while remaining:
        ready = [t for t in remaining if parents[t] <= placed]
        if not ready:  # a cycle: take the next table anyway
            ready = [remaining[0]]
        for table in ready:
            ordered.append(table)
            placed.add(table.lower())
            remaining.remove(table)
    return ordered


def _keep_existing(sql: str) -> str:
    return re.sub(r"^(CREATE\s+(?:UNIQUE\s+)?(?:TABLE|VIEW|INDEX|TRIGGER))\b(?!\s+IF\s+NOT\s+EXISTS)",
                  r"\1 IF NOT EXISTS", sql, count=1, flags=re.I)


def iter_sql_dump(db: Database, tables: list[str] | None = None, include_schema: bool = True,
                  include_data: bool = True, keep_old_schema: bool = False) -> Iterator[str]:
    """Yield the lines of an SQL dump (like the original "Export to SQL file").

    ``tables=None`` dumps the whole database, including views. Indexes and
    triggers of the selected tables are always included with the schema.
    """
    selected = parents_first(db, table_names(db) if tables is None else tables)
    lower = {t.lower() for t in selected}
    yield "BEGIN TRANSACTION;"
    yield "PRAGMA defer_foreign_keys = ON;"
    if include_schema and not keep_old_schema:
        if tables is None:
            for (name,) in db.query("SELECT name FROM sqlite_master WHERE type='view'"):
                yield f"DROP VIEW IF EXISTS {quote_identifier(name)};"
        for name in reversed(selected):
            yield f"DROP TABLE IF EXISTS {quote_identifier(name)};"
    for table in selected:
        if include_schema:
            sql = db.query_value("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,))
            if keep_old_schema and sql:
                # Keep a table that already exists in the target database.
                sql = _keep_existing(sql)
            if sql:
                yield sql.rstrip(";") + ";"
        if include_data:
            cols = [c.name for c in table_columns(db, table) if c.hidden == 0]
            col_list = ", ".join(quote_identifier(c) for c in cols)
            select_list = col_list or "*"
            cursor = db.execute(f"SELECT {select_list} FROM {quote_identifier(table)}")
            for row in cursor:
                values = ", ".join(quote_literal(v) for v in row)
                yield f"INSERT INTO {quote_identifier(table)} ({col_list}) VALUES ({values});"
    if include_schema:
        rows = db.query(
            "SELECT type, tbl_name, sql FROM sqlite_master WHERE type IN ('index', 'trigger', 'view') "
            "AND sql IS NOT NULL ORDER BY CASE type WHEN 'index' THEN 0 WHEN 'trigger' THEN 1 ELSE 2 END"
        )
        for obj_type, tbl_name, sql in rows:
            if obj_type == "view" and tables is not None:
                continue
            if obj_type != "view" and tbl_name.lower() not in lower:
                continue
            yield (_keep_existing(sql) if keep_old_schema else sql).rstrip(";") + ";"
    yield "COMMIT;"


def export_sql(db: Database, path: str | Path, tables: list[str] | None = None,
               include_schema: bool = True, include_data: bool = True,
               keep_old_schema: bool = False) -> int:
    """Write an SQL dump to ``path`` and return the number of lines written."""
    count = 0
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for line in iter_sql_dump(db, tables, include_schema, include_data, keep_old_schema):
            handle.write(line + "\n")
            count += 1
    return count
