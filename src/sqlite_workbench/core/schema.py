"""Read the database schema: tables, views, indexes, triggers and their columns."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.sqlutils import quote_identifier


@dataclass
class Column:
    """One column as reported by ``PRAGMA table_xinfo``."""

    cid: int
    name: str
    type: str
    not_null: bool
    default: str | None
    pk: int  # position in the primary key (1-based), 0 if not part of it
    hidden: int = 0  # 2/3 = generated column


@dataclass
class ForeignKey:
    """A foreign key of a table (one row group of ``PRAGMA foreign_key_list``)."""

    table: str
    from_columns: list[str]
    to_columns: list[str]
    on_update: str
    on_delete: str


@dataclass
class SchemaObject:
    """A row of ``sqlite_master`` (or a remote catalog): a table, view, index or trigger."""

    type: str
    name: str
    tbl_name: str
    sql: str | None
    columns: list[Column] = field(default_factory=list)
    foreign_keys: list[ForeignKey] = field(default_factory=list)


@dataclass
class Schema:
    """All schema objects of the main database, grouped by type."""

    tables: list[SchemaObject] = field(default_factory=list)
    views: list[SchemaObject] = field(default_factory=list)
    indexes: list[SchemaObject] = field(default_factory=list)
    triggers: list[SchemaObject] = field(default_factory=list)

    def find(self, name: str) -> SchemaObject | None:
        """Find a table or view by name (case-insensitive, like SQLite)."""
        for obj in self.tables + self.views:
            if obj.name.lower() == name.lower():
                return obj
        return None

    def all_column_names(self) -> list[str]:
        """Sorted, unique column names of all tables and views (for autocompletion)."""
        names = {col.name for obj in self.tables + self.views for col in obj.columns}
        return sorted(names, key=str.lower)


def load_schema(db: Database, include_system: bool = False) -> Schema:
    """Read ``sqlite_master`` and the columns of every table and view."""
    schema = Schema()
    rows = db.query(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE type IN ('table', 'view', 'index', 'trigger') ORDER BY name COLLATE NOCASE"
    )
    for obj_type, name, tbl_name, sql in rows:
        if not include_system and name.startswith("sqlite_"):
            continue
        obj = SchemaObject(obj_type, name, tbl_name, sql)
        if obj_type in ("table", "view"):
            obj.columns = table_columns(db, name)
            if obj_type == "table":
                obj.foreign_keys = foreign_keys(db, name)
            (schema.tables if obj_type == "table" else schema.views).append(obj)
        elif obj_type == "index":
            obj.columns = index_columns(db, name)
            schema.indexes.append(obj)
        else:
            schema.triggers.append(obj)
    return schema


def table_names(db: Database) -> list[str]:
    """Names of all user tables, sorted case-insensitively."""
    rows = db.query(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name COLLATE NOCASE"
    )
    return [row[0] for row in rows]


def table_and_view_names(db: Database) -> list[tuple[str, str]]:
    """``(name, type)`` for all user tables and views."""
    rows = db.query(
        "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') "
        "AND name NOT LIKE 'sqlite_%' ORDER BY type, name COLLATE NOCASE"
    )
    return [(row[0], row[1]) for row in rows]


def object_type(db: Database, name: str) -> str | None:
    """Return 'table', 'view', 'index' or 'trigger' for ``name``, or None if it does not exist."""
    return db.query_value("SELECT type FROM sqlite_master WHERE name = ? COLLATE NOCASE", (name,))


def table_columns(db: Database, table: str) -> list[Column]:
    """Columns of a table or view, including hidden/generated ones."""
    rows = db.query(f"PRAGMA table_xinfo({quote_identifier(table)})")
    return [
        Column(cid=r[0], name=r[1], type=r[2] or "", not_null=bool(r[3]), default=r[4], pk=r[5],
               hidden=r[6])
        for r in rows
        if r[6] in (0, 2, 3)  # skip columns of virtual tables that are truly hidden (1)
    ]


def index_columns(db: Database, index: str) -> list[Column]:
    """Columns covered by an index (expressions show up as ``<expr>``)."""
    rows = db.query(f"PRAGMA index_info({quote_identifier(index)})")
    return [Column(cid=r[1], name=r[2] or "<expr>", type="", not_null=False, default=None, pk=0)
            for r in rows]


def foreign_keys(db: Database, table: str) -> list[ForeignKey]:
    """Foreign keys of ``table``; multi-column keys are grouped together."""
    rows = db.query(f"PRAGMA foreign_key_list({quote_identifier(table)})")
    grouped: dict[int, ForeignKey] = {}
    for fk_id, _seq, ref_table, from_col, to_col, on_update, on_delete, _match in rows:
        fk = grouped.setdefault(fk_id, ForeignKey(ref_table, [], [], on_update, on_delete))
        fk.from_columns.append(from_col)
        fk.to_columns.append(to_col or "")
    return list(grouped.values())


def primary_key_columns(db: Database, table: str) -> list[str]:
    """Primary key column names in key order (empty if the table has none)."""
    cols = [c for c in table_columns(db, table) if c.pk > 0]
    return [c.name for c in sorted(cols, key=lambda c: c.pk)]


def has_rowid(db: Database, table: str) -> bool:
    """False for ``WITHOUT ROWID`` tables and for views."""
    # A user column can hide any of SQLite's three internal aliases.
    occupied = {c.name.lower() for c in table_columns(db, table)}
    alias = next((name for name in ("_rowid_", "rowid", "oid") if name not in occupied), None)
    if alias is None:
        return False
    try:
        db.execute(f"SELECT {alias} FROM {quote_identifier(table)} LIMIT 0")
    except DatabaseError:
        return False
    return object_type(db, table) == "table"


def row_count(db: Database, table: str) -> int:
    """Number of rows in a table or view."""
    return int(db.query_value(f"SELECT count(*) FROM {quote_identifier(table)}") or 0)


def create_statement(db: Database, name: str) -> str | None:
    """The original ``CREATE ...`` statement of a schema object."""
    return db.query_value("SELECT sql FROM sqlite_master WHERE name = ? COLLATE NOCASE", (name,))
