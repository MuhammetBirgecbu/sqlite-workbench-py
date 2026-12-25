"""Import data into the database: CSV files and SQL script files."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.executor import execute_script
from sqlite_workbench.core.schema import object_type, table_columns
from sqlite_workbench.core.sqlutils import first_keyword, quote_identifier, split_statements, tokenize


@dataclass
class CsvOptions:
    """How a CSV file is read."""

    separator: str = ","
    quote: str = '"'  # empty string = no quoting
    encoding: str = "utf-8"
    has_header: bool = True
    trim_fields: bool = True


def sniff_separator(path: str | Path, encoding: str = "utf-8") -> str:
    """Guess the field separator of a CSV file (falls back to a comma)."""
    with open(path, encoding=encoding, errors="replace", newline="") as handle:
        sample = handle.read(64 * 1024)
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


def read_csv(path: str | Path, options: CsvOptions, max_rows: int | None = None) -> tuple[list[str], list[list[str]]]:
    """Read a CSV file and return ``(header, rows)``.

    Without a header row the columns are called ``field1``, ``field2``, ...
    Short rows are padded with empty strings so every row has the same width.
    """
    encoding = "utf-8-sig" if options.encoding.lower() in ("utf-8", "utf8") else options.encoding
    with open(path, encoding=encoding, errors="replace", newline="") as handle:
        return parse_csv_text(handle, options, max_rows)


def parse_csv_text(handle: io.TextIOBase | io.StringIO, options: CsvOptions,
                   max_rows: int | None = None) -> tuple[list[str], list[list[str]]]:
    """Parse CSV from an open text stream (see :func:`read_csv`)."""
    quoting = csv.QUOTE_MINIMAL if options.quote else csv.QUOTE_NONE
    reader = csv.reader(handle, delimiter=options.separator or ",",
                        quotechar=options.quote or None, quoting=quoting)
    header: list[str] = []
    rows: list[list[str]] = []
    limit = None if max_rows is None else max_rows + (1 if options.has_header else 0)
    for index, row in enumerate(reader):
        if limit is not None and index >= limit:
            break
        if options.trim_fields:
            row = [field.strip() for field in row]
        if index == 0 and options.has_header:
            header = row
        elif row:
            rows.append(row)
    width = max([len(header)] + [len(r) for r in rows]) if (header or rows) else 0
    header = _unique_names(header + [f"field{i + 1}" for i in range(len(header), width)])
    rows = [r + [""] * (width - len(r)) for r in rows]
    return header, rows


def _unique_names(names: list[str]) -> list[str]:
    """Make column names non-empty and unique (``name``, ``name_2``, ...)."""
    seen: dict[str, int] = {}
    result = []
    for i, name in enumerate(names):
        name = name.strip() or f"field{i + 1}"
        key = name.lower()
        if key in seen:
            seen[key] += 1
            name = f"{name}_{seen[key]}"
        else:
            seen[key] = 1
        result.append(name)
    return result


def guess_type(values: list[str]) -> str:
    """Pick INTEGER, REAL or TEXT for a column from its (non-empty) values."""
    filled = [v for v in values if v != ""]
    if not filled:
        return "TEXT"
    if all(_is_plain_integer(v) for v in filled):
        return "INTEGER"
    if all(_is_plain_number(v) for v in filled):
        return "REAL"
    return "TEXT"


# int() and float() also accept "00123", "+90532...", "1_000", "nan" and "12E4". Storing
# those as numbers would silently change student numbers, phone numbers and product codes.
_INTEGER_RE = re.compile(r"-?(?:0|[1-9][0-9]*)")
_NUMBER_RE = re.compile(r"-?(?:(?:0|[1-9][0-9]*)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-][0-9]+)?")


def _fits_sqlite_integer(number: int) -> bool:
    return -(2 ** 63) <= number < 2 ** 63


def _is_plain_integer(value: str) -> bool:
    value = value.strip()
    return bool(_INTEGER_RE.fullmatch(value)) and _fits_sqlite_integer(int(value))


def _is_plain_number(value: str) -> bool:
    """True if storing ``value`` as a float keeps every digit."""
    value = value.strip()
    return bool(_NUMBER_RE.fullmatch(value)) and Decimal(value) == Decimal(repr(float(value)))


def _convert(value: str, column_type: str) -> object:
    """Convert a CSV string to the Python type matching the column (empty -> NULL)."""
    if value == "":
        return None
    if column_type == "INTEGER":
        number = int(value)
        return number if _fits_sqlite_integer(number) else value
    if column_type == "REAL":
        return float(value)
    return value


def import_csv(db: Database, path: str | Path, table: str, options: CsvOptions) -> int:
    """Import a CSV file into ``table`` and return the number of imported rows.

    A new table is created (with guessed column types) when it does not exist
    yet; otherwise the rows are appended, which requires a matching column count.
    """
    header, rows = read_csv(path, options)
    if not header:
        raise DatabaseError("The CSV file is empty.")
    existing = object_type(db, table)
    if existing not in (None, "table"):
        raise DatabaseError(f"{table!r} exists and is not a table.")
    with db.savepoint("import_csv"):
        if existing is None:
            types = [guess_type([row[i] for row in rows]) for i in range(len(header))]
            cols = ", ".join(f"{quote_identifier(n)} {t}" for n, t in zip(header, types))
            db.execute(f"CREATE TABLE {quote_identifier(table)} ({cols})")
            target_cols = header
        else:
            target = [c for c in table_columns(db, table) if not c.hidden]
            if len(target) != len(header):
                raise DatabaseError(
                    f"The table {table!r} has {len(target)} columns but the file has {len(header)}."
                )
            if options.has_header:
                by_name = {c.name.lower(): c for c in target}
                if {h.lower() for h in header} != set(by_name):
                    raise DatabaseError("CSV header must match the column names of the target table.")
                target = [by_name[h.lower()] for h in header]
            target_cols = [c.name for c in target]
            types = [c.type.upper() if c.type.upper() in ("INTEGER", "REAL") else "TEXT" for c in target]
        placeholders = ", ".join("?" for _ in target_cols)
        names = ", ".join(quote_identifier(n) for n in target_cols)
        sql = f"INSERT INTO {quote_identifier(table)} ({names}) VALUES ({placeholders})"
        try:
            converted = [[_convert(v, t) for v, t in zip(row, types)] for row in rows]
        except ValueError:
            # A value did not fit the guessed/declared type: store everything as text.
            converted = [[v if v != "" else None for v in row] for row in rows]
        db.executemany(sql, converted)
    return len(rows)


def import_sql_file(db: Database, path: str | Path, encoding: str = "utf-8") -> int:
    """Run all statements of an SQL file inside the pending transaction.

    Transaction statements in the file (``BEGIN``/``COMMIT``) are skipped so the
    import can still be reverted. Returns the number of executed statements.
    """
    script = Path(path).read_text(encoding=encoding).lstrip("\ufeff")
    count = 0
    with db.savepoint("import_sql"):
        # Rows of self-referencing tables may come in any order: check the keys at commit.
        db.execute("PRAGMA defer_foreign_keys = ON")
        for result in execute_script(db, _without_transaction_statements(script)):
            if not result.ok:
                raise DatabaseError(f"Import failed at statement {count + 1}: {result.error}")
            count += 1
        if db.query_value("PRAGMA foreign_keys") and db.query("PRAGMA foreign_key_check"):
            raise DatabaseError("Import would introduce foreign key violations.")
    return count


def _without_transaction_statements(script: str) -> str:
    """Remove BEGIN/COMMIT/END TRANSACTION statements from a script."""
    kept = []
    for stmt in split_statements(script):
        keyword = first_keyword(stmt.text)
        if keyword in ("BEGIN", "COMMIT", "END"):
            continue
        if keyword in ("ROLLBACK", "RELEASE", "SAVEPOINT"):
            raise DatabaseError("Nested transaction controls are not supported in imports.")
        if keyword == "PRAGMA":
            words = [t.text.lower() for t in tokenize(stmt.text) if t.kind == "word"]
            if words[1:2] == ["foreign_keys"]:
                continue  # defer checks, never turn them off for the entire connection
        kept.append(stmt.text)
    return "\n".join(t if t.rstrip().endswith(";") else t + ";" for t in kept)
