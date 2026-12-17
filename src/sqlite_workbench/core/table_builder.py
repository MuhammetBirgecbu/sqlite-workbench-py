"""Build ``CREATE TABLE`` / ``CREATE INDEX`` statements and modify existing tables.

SQLite's ``ALTER TABLE`` can only rename things and add/drop columns, so
modifying a table uses the safe rebuild procedure from the SQLite manual
(https://www.sqlite.org/lang_altertable.html, "Making Other Kinds Of Table
Schema Changes"):

1. switch foreign keys off (only possible outside a transaction),
2. create a new table with the new definition,
3. copy the data across,
4. drop the old table and rename the new one,
5. recreate the indexes and triggers of the old table,
6. check the foreign keys.

Everything happens inside a savepoint of the pending transaction, so the user
can still revert the whole change.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.schema import create_statement, foreign_keys, table_columns
from sqlite_workbench.core.sqlutils import Token, quote_identifier, tokenize, unquote_identifier

# Words that start a column constraint, i.e. end the type name of a column.
_CONSTRAINT_WORDS = {
    "CONSTRAINT", "PRIMARY", "NOT", "NULL", "UNIQUE", "CHECK", "DEFAULT", "COLLATE",
    "REFERENCES", "GENERATED", "AS",
}
_DEFAULT_KEYWORDS = {"NULL", "TRUE", "FALSE", "CURRENT_TIME", "CURRENT_DATE", "CURRENT_TIMESTAMP"}
_NUMBER_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


@dataclass
class ColumnDef:
    """A column as edited in the Create/Modify Table dialog."""

    name: str
    type: str = ""
    not_null: bool = False
    primary_key: bool = False
    autoincrement: bool = False
    unique: bool = False
    default: str = ""
    check: str = ""
    collate: str = ""
    fk_table: str = ""
    fk_column: str = ""
    fk_clause: str = ""  # e.g. "ON DELETE CASCADE"
    extra: str = ""  # constraint text we keep verbatim (e.g. GENERATED ALWAYS AS ...)
    original_name: str | None = None  # name in the existing table (None = new column)

    @property
    def is_generated(self) -> bool:
        """True for generated (computed) columns, which cannot be inserted into."""
        return "GENERATED" in self.extra.upper() or self.extra.upper().startswith("AS")


@dataclass
class TableDef:
    """A whole table definition."""

    name: str
    columns: list[ColumnDef] = field(default_factory=list)
    without_rowid: bool = False
    strict: bool = False
    constraints: list[str] = field(default_factory=list)  # extra table constraints, verbatim

    def column(self, name: str) -> ColumnDef | None:
        """Find a column by name (case-insensitive)."""
        for col in self.columns:
            if col.name.lower() == name.lower():
                return col
        return None


@dataclass
class IndexDef:
    """An index as edited in the Create Index dialog."""

    name: str
    table: str
    columns: list[tuple[str, str]] = field(default_factory=list)  # (column, "ASC"/"DESC")
    unique: bool = False
    where: str = ""


# ---------------------------------------------------------------- generation
def format_default(value: str) -> str:
    """Return a DEFAULT value as SQL: numbers, keywords and quoted/bracketed text stay as typed."""
    value = value.strip()
    if not value:
        return ""
    if _NUMBER_RE.match(value) or value.upper() in _DEFAULT_KEYWORDS:
        return value
    if (value[0], value[-1]) in (("'", "'"), ("(", ")")) or value.upper().startswith("X'"):
        return value
    return "'" + value.replace("'", "''") + "'"


def column_sql(col: ColumnDef, single_pk: bool) -> str:
    """The SQL for one column definition inside ``CREATE TABLE``."""
    parts = [quote_identifier(col.name)]
    if col.type.strip():
        parts.append(col.type.strip())
    if col.not_null:
        parts.append("NOT NULL")
    if col.primary_key and single_pk:
        parts.append("PRIMARY KEY AUTOINCREMENT" if col.autoincrement else "PRIMARY KEY")
    if col.unique:
        parts.append("UNIQUE")
    if col.default.strip():
        parts.append("DEFAULT " + format_default(col.default))
    if col.check.strip():
        parts.append(f"CHECK ({col.check.strip()})")
    if col.collate.strip():
        parts.append("COLLATE " + col.collate.strip())
    if col.fk_table.strip():
        ref = "REFERENCES " + quote_identifier(col.fk_table.strip())
        if col.fk_column.strip():
            ref += f"({quote_identifier(col.fk_column.strip())})"
        if col.fk_clause.strip():
            ref += " " + col.fk_clause.strip()
        parts.append(ref)
    if col.extra.strip():
        parts.append(col.extra.strip())
    return " ".join(parts)


def build_create_table(table: TableDef) -> str:
    """Generate the ``CREATE TABLE`` statement for ``table``."""
    if not table.name.strip():
        raise ValueError("The table needs a name.")
    if not table.columns:
        raise ValueError("The table needs at least one column.")
    names = [c.name.strip().lower() for c in table.columns]
    if "" in names:
        raise ValueError("Every column needs a name.")
    if len(set(names)) != len(names):
        raise ValueError("Column names must be unique.")
    pk_columns = [c for c in table.columns if c.primary_key]
    if any(c.autoincrement for c in table.columns):
        ai = [c for c in table.columns if c.autoincrement]
        if len(pk_columns) != 1 or not ai[0].primary_key or ai[0].type.strip().upper() != "INTEGER":
            raise ValueError("AUTOINCREMENT is only allowed on a single INTEGER PRIMARY KEY column.")
    if table.without_rowid and not pk_columns:
        raise ValueError("A WITHOUT ROWID table needs a primary key.")
    single_pk = len(pk_columns) == 1
    lines = [column_sql(col, single_pk) for col in table.columns]
    if len(pk_columns) > 1:
        cols = ", ".join(quote_identifier(c.name) for c in pk_columns)
        lines.append(f"PRIMARY KEY ({cols})")
    lines.extend(c.strip() for c in table.constraints if c.strip())
    body = ",\n\t".join(lines)
    options = [opt for opt, on in (("WITHOUT ROWID", table.without_rowid), ("STRICT", table.strict)) if on]
    suffix = (" " + ", ".join(options)) if options else ""
    return f"CREATE TABLE {quote_identifier(table.name.strip())} (\n\t{body}\n){suffix};"


def build_create_index(index: IndexDef) -> str:
    """Generate the ``CREATE INDEX`` statement for ``index``."""
    if not index.name.strip():
        raise ValueError("The index needs a name.")
    if not index.columns:
        raise ValueError("Select at least one column for the index.")
    cols = ", ".join(
        quote_identifier(name) + (" DESC" if order.upper() == "DESC" else "")
        for name, order in index.columns
    )
    unique = "UNIQUE " if index.unique else ""
    sql = (f"CREATE {unique}INDEX {quote_identifier(index.name.strip())} "
           f"ON {quote_identifier(index.table)} ({cols})")
    if index.where.strip():
        sql += " WHERE " + index.where.strip()
    return sql + ";"


# ------------------------------------------------------------------- parsing
def _significant(tokens: list[Token]) -> list[Token]:
    return [t for t in tokens if t.kind not in ("space", "comment")]


def _split_top_level(tokens: list[Token]) -> list[list[Token]]:
    """Split tokens at commas that are not inside parentheses."""
    parts: list[list[Token]] = [[]]
    depth = 0
    for token in tokens:
        if token.text == "(":
            depth += 1
        elif token.text == ")":
            depth -= 1
        if token.text == "," and depth == 0:
            parts.append([])
        else:
            parts[-1].append(token)
    return [p for p in parts if _significant(p)]


def _text(tokens: list[Token]) -> str:
    return "".join(t.text for t in tokens).strip()


def _paren_group(tokens: list[Token], start: int) -> tuple[list[Token], int]:
    """Return the tokens inside the parenthesis opening at ``start`` and the index after it."""
    depth = 0
    for i in range(start, len(tokens)):
        if tokens[i].text == "(":
            depth += 1
        elif tokens[i].text == ")":
            depth -= 1
            if depth == 0:
                return tokens[start + 1:i], i + 1
    return tokens[start + 1:], len(tokens)


def _names_in(tokens: list[Token]) -> list[str]:
    """Column names in a parenthesised list like ``("a" ASC, b)``."""
    names = []
    for part in _split_top_level(tokens):
        sig = _significant(part)
        if sig:
            names.append(unquote_identifier(sig[0].text))
    return names


def _parse_column(tokens: list[Token]) -> ColumnDef:
    """Parse one column definition into a :class:`ColumnDef`."""
    sig = _significant(tokens)
    col = ColumnDef(name=unquote_identifier(sig[0].text))
    i = 1
    while i < len(sig) and not (sig[i].kind == "word" and sig[i].text.upper() in _CONSTRAINT_WORDS):
        if sig[i].text == "(":  # e.g. VARCHAR(20) or DECIMAL(10, 2)
            _, i = _paren_group(sig, i)
        else:
            i += 1
    col.type = _text_with_spaces(tokens, sig[1:i])
    extra: list[str] = []
    while i < len(sig):
        word = sig[i].text.upper()
        if word == "CONSTRAINT":
            i += 2  # skip the constraint name
        elif word == "PRIMARY":
            col.primary_key = True
            i += 2  # PRIMARY KEY
            while i < len(sig) and sig[i].text.upper() in ("ASC", "DESC", "AUTOINCREMENT"):
                col.autoincrement |= sig[i].text.upper() == "AUTOINCREMENT"
                i += 1
            i = _skip_conflict_clause(sig, i)
        elif word == "NOT" and i + 1 < len(sig) and sig[i + 1].text.upper() == "NULL":
            col.not_null = True
            i = _skip_conflict_clause(sig, i + 2)
        elif word == "NULL":
            i = _skip_conflict_clause(sig, i + 1)
        elif word == "UNIQUE":
            col.unique = True
            i = _skip_conflict_clause(sig, i + 1)
        elif word == "CHECK" and i + 1 < len(sig) and sig[i + 1].text == "(":
            inner, i = _paren_group(sig, i + 1)
            col.check = _text_with_spaces(tokens, inner)
        elif word == "DEFAULT" and i + 1 < len(sig):
            if sig[i + 1].text == "(":
                inner, i = _paren_group(sig, i + 1)
                col.default = "(" + _text_with_spaces(tokens, inner) + ")"
            elif sig[i + 1].text in ("+", "-") and i + 2 < len(sig):
                col.default = sig[i + 1].text + sig[i + 2].text
                i += 3
            else:
                col.default = sig[i + 1].text
                i += 2
        elif word == "COLLATE" and i + 1 < len(sig):
            col.collate = sig[i + 1].text
            i += 2
        elif word == "REFERENCES" and i + 1 < len(sig):
            col.fk_table = unquote_identifier(sig[i + 1].text)
            i += 2
            if i < len(sig) and sig[i].text == "(":
                inner, i = _paren_group(sig, i)
                names = _names_in(inner)
                col.fk_column = names[0] if names else ""
            clause: list[str] = []
            while i < len(sig) and sig[i].text.upper() not in _CONSTRAINT_WORDS - {"NOT", "NULL"}:
                clause.append(sig[i].text)
                i += 1
            col.fk_clause = " ".join(clause)
        else:
            # Anything else (e.g. GENERATED ALWAYS AS (...) STORED) is kept as it is.
            start_index = i
            i += 1
            while i < len(sig) and not (sig[i].kind == "word" and sig[i].text.upper() in
                                        _CONSTRAINT_WORDS - {"AS"}):
                if sig[i].text == "(":
                    _, i = _paren_group(sig, i)
                else:
                    i += 1
            extra.append(_text_with_spaces(tokens, sig[start_index:i]))
    col.extra = " ".join(extra)
    return col


def _skip_conflict_clause(sig: list[Token], i: int) -> int:
    """Skip an optional ``ON CONFLICT <action>`` clause."""
    if i + 2 < len(sig) and sig[i].text.upper() == "ON" and sig[i + 1].text.upper() == "CONFLICT":
        return i + 3
    return i


def _text_with_spaces(all_tokens: list[Token], part: list[Token]) -> str:
    """Original text (with its spacing) from the first to the last token of ``part``."""
    if not part:
        return ""
    first, last = part[0], part[-1]
    i = all_tokens.index(first)
    j = all_tokens.index(last)
    return "".join(t.text for t in all_tokens[i:j + 1]).strip()


def parse_create_table(sql: str) -> TableDef:
    """Parse a ``CREATE TABLE`` statement into a :class:`TableDef`.

    Column constraints the dialog understands are put into the columns; table
    constraints it cannot represent per column (multi-column UNIQUE, CHECK, ...)
    are kept verbatim in :attr:`TableDef.constraints`.
    """
    tokens = tokenize(sql)
    sig = _significant(tokens)
    try:
        table_pos = next(i for i, t in enumerate(sig) if t.text.upper() == "TABLE")
        open_pos = next(i for i, t in enumerate(sig) if t.text == "(")
    except StopIteration as exc:
        raise ValueError("Not a CREATE TABLE statement with a column list.") from exc
    name_tokens = [t for t in sig[table_pos + 1:open_pos]
                   if t.text.upper() not in ("IF", "NOT", "EXISTS")]
    name = unquote_identifier(name_tokens[-1].text) if name_tokens else ""
    if "." in name and len(name_tokens) >= 3:
        name = unquote_identifier(name_tokens[-1].text)
    body, after = _paren_group(sig, open_pos)
    body_tokens = tokens[tokens.index(body[0]):tokens.index(body[-1]) + 1] if body else []
    options = " ".join(t.text.upper() for t in sig[after:])
    table = TableDef(name=name, without_rowid="WITHOUT ROWID" in options, strict="STRICT" in options)
    pk_names: list[str] = []
    for part in _split_top_level(body_tokens):
        psig = _significant(part)
        first = psig[0].text.upper()
        offset = 2 if first == "CONSTRAINT" else 0
        keyword = psig[offset].text.upper() if offset < len(psig) else ""
        if first == "CONSTRAINT" or keyword in ("PRIMARY", "UNIQUE", "CHECK", "FOREIGN"):
            if not _apply_table_constraint(table, psig[offset:], pk_names):
                table.constraints.append(_text(part))
        else:
            table.columns.append(_parse_column(part))
    for col in table.columns:
        if col.name.lower() in [n.lower() for n in pk_names]:
            col.primary_key = True
    if len(pk_names) > 1:
        for col in table.columns:
            col.autoincrement = False
    for col in table.columns:
        col.original_name = col.name
    return table


def _apply_table_constraint(table: TableDef, psig: list[Token], pk_names: list[str]) -> bool:
    """Move simple table constraints into the columns. Returns False to keep it verbatim."""
    keyword = psig[0].text.upper()
    if keyword == "PRIMARY" and len(psig) > 2 and psig[2].text == "(":
        inner, _ = _paren_group(psig, 2)
        pk_names.extend(_names_in(inner))
        if any(t.text.upper() == "AUTOINCREMENT" for t in inner) and len(_names_in(inner)) == 1:
            pending_ai = _names_in(inner)[0]
            for col in table.columns:
                if col.name.lower() == pending_ai.lower():
                    col.autoincrement = True
        return True
    if keyword == "UNIQUE" and len(psig) > 1 and psig[1].text == "(":
        inner, end = _paren_group(psig, 1)
        names = _names_in(inner)
        col = table.column(names[0]) if len(names) == 1 else None
        if col is not None and end == len(psig):
            col.unique = True
            return True
        return False
    if keyword == "FOREIGN" and len(psig) > 2 and psig[2].text == "(":
        inner, i = _paren_group(psig, 2)
        names = _names_in(inner)
        col = table.column(names[0]) if len(names) == 1 else None
        if col is None or i + 1 >= len(psig) or psig[i].text.upper() != "REFERENCES":
            return False
        col.fk_table = unquote_identifier(psig[i + 1].text)
        i += 2
        if i < len(psig) and psig[i].text == "(":
            ref_inner, i = _paren_group(psig, i)
            ref_names = _names_in(ref_inner)
            if len(ref_names) > 1:
                col.fk_table = ""
                return False
            col.fk_column = ref_names[0] if ref_names else ""
        col.fk_clause = " ".join(t.text for t in psig[i:])
        return True
    return False


def load_table_def(db: Database, table: str) -> TableDef:
    """Read an existing table into a :class:`TableDef` for the Modify Table dialog."""
    sql = create_statement(db, table)
    if not sql:
        raise DatabaseError(f"Table {table!r} does not exist.")
    table_def = parse_create_table(sql)
    # PRAGMA data is authoritative for the basics, in case the parser missed something.
    info = {c.name.lower(): c for c in table_columns(db, table)}
    for col in table_def.columns:
        pragma = info.get(col.name.lower())
        if pragma is not None:
            col.not_null = col.not_null or pragma.not_null
            col.primary_key = col.primary_key or pragma.pk > 0
    for fk in foreign_keys(db, table):
        if len(fk.from_columns) == 1:
            col = table_def.column(fk.from_columns[0])
            if col is not None and not col.fk_table:
                col.fk_table, col.fk_column = fk.table, fk.to_columns[0]
    return table_def


# ------------------------------------------------------------- modification
def create_table(db: Database, table: TableDef) -> str:
    """Create a new table and return the SQL that was executed."""
    sql = build_create_table(table)
    db.execute(sql)
    return sql


def create_index(db: Database, index: IndexDef) -> str:
    """Create a new index and return the SQL that was executed."""
    sql = build_create_index(index)
    db.execute(sql)
    return sql


def drop_object(db: Database, obj_type: str, name: str) -> None:
    """Drop a table, view, index or trigger."""
    if obj_type not in ("table", "view", "index", "trigger"):
        raise ValueError(f"Cannot drop objects of type {obj_type!r}.")
    db.execute(f"DROP {obj_type.upper()} {quote_identifier(name)}")


def alter_table(db: Database, old_name: str, new_table: TableDef) -> list[str]:
    """Change ``old_name`` into ``new_table`` while keeping its data.

    Columns are matched through :attr:`ColumnDef.original_name`; new columns get
    their default value and removed columns are dropped. Returns a list of
    warnings, e.g. for indexes that could not be recreated.
    """
    build_create_table(new_table)  # raises ValueError before anything is touched
    warnings: list[str] = []
    old_columns = {c.name.lower() for c in table_columns(db, old_name)}
    dependents = db.query(
        "SELECT type, name, sql FROM sqlite_master WHERE tbl_name = ? COLLATE NOCASE "
        "AND type IN ('index', 'trigger') AND sql IS NOT NULL",
        (old_name,),
    )
    fk_were_on = db.disable_foreign_keys_until_commit()
    temp_name = "workbench_rebuild_tmp"  # names starting with "sqlite_" are reserved
    temp_def = TableDef(temp_name, new_table.columns, new_table.without_rowid, new_table.strict,
                        new_table.constraints)
    copy_pairs = [
        (col.name, col.original_name)
        for col in new_table.columns
        if col.original_name and col.original_name.lower() in old_columns and not col.is_generated
    ]
    with db.savepoint("alter_table"):
        db.execute("PRAGMA legacy_alter_table = ON")
        try:
            db.execute(build_create_table(temp_def))
            if copy_pairs:
                new_cols = ", ".join(quote_identifier(n) for n, _ in copy_pairs)
                old_cols = ", ".join(quote_identifier(o) for _, o in copy_pairs if o)
                db.execute(
                    f"INSERT INTO {quote_identifier(temp_name)} ({new_cols}) "
                    f"SELECT {old_cols} FROM {quote_identifier(old_name)}"
                )
            db.execute(f"DROP TABLE {quote_identifier(old_name)}")
            db.execute(
                f"ALTER TABLE {quote_identifier(temp_name)} RENAME TO {quote_identifier(new_table.name)}"
            )
        finally:
            db.execute("PRAGMA legacy_alter_table = OFF")
        renamed = {o.lower(): n for n, o in copy_pairs if o}
        for obj_type, name, sql in dependents:
            new_sql = _retarget_sql(sql, old_name, new_table.name, renamed)
            try:
                db.execute(new_sql)
            except DatabaseError as exc:
                warnings.append(f"Could not recreate {obj_type} {name!r}: {exc}")
        if fk_were_on:
            violations = db.query("PRAGMA foreign_key_check")
            if violations:
                raise DatabaseError(
                    f"The change would break {len(violations)} foreign key reference(s); "
                    "it was undone."
                )
    return warnings


def _retarget_sql(sql: str, old_table: str, new_table: str, renamed: dict[str, str]) -> str:
    """Rewrite an index/trigger definition for a renamed table and renamed columns."""
    out: list[str] = []
    after_on = False
    for token in tokenize(sql, keep_comments=True):
        text = token.text
        if token.kind in ("word", "identifier"):
            plain = unquote_identifier(text)
            if after_on and plain.lower() == old_table.lower():
                text = quote_identifier(new_table)
                after_on = False
            elif plain.lower() in renamed:
                text = quote_identifier(renamed[plain.lower()])
            if token.kind == "word" and token.text.upper() == "ON":
                after_on = True
        out.append(text)
    return "".join(out)
