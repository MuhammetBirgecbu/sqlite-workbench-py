"""SQL builder and foreign-key suggestion helpers for multi-table JOIN queries."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlite_workbench.core.dialects import Dialect, SQLITE_DIALECT
from sqlite_workbench.core.schema import Schema

JOIN_TYPES: tuple[str, ...] = ("INNER JOIN", "LEFT JOIN", "RIGHT JOIN")


@dataclass(frozen=True)
class JoinClause:
    """One JOIN step linking ``table`` to an already-present ``left_table``."""

    table: str
    left_column: str
    right_column: str
    join_type: str = "INNER JOIN"
    left_table: str = ""
    alias: str | None = None
    # Further (left_column, right_column) pairs of a multi-column key.
    more_columns: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class SelectedColumn:
    """One projected column in the SELECT list."""

    table: str
    column: str
    alias: str | None = None


@dataclass
class JoinSpec:
    """Full specification for a 2+ table JOIN query."""

    from_table: str
    from_alias: str | None = None
    joins: list[JoinClause] = field(default_factory=list)
    columns: list[SelectedColumn] = field(default_factory=list)
    schema_name: str | None = None
    limit: int | None = None


def _pk_columns(schema: Schema, table_name: str) -> list[str]:
    obj = schema.find(table_name)
    if obj is None:
        return []
    pks = [col for col in obj.columns if col.pk > 0]
    pks.sort(key=lambda col: col.pk)
    return [col.name for col in pks]


def suggest_joins(
    schema: Schema,
    left_tables: Sequence[str],
    right_table: str,
) -> list[tuple[str, tuple[tuple[str, str], ...]]]:
    """Return ``(left_table, ((left_column, right_column), ...))`` for every foreign key.

    Checks both directions: ``right_table -> left_table`` and ``left_table -> right_table``.
    A key with several columns stays together: joining on a part of it matches wrong rows.
    """
    suggestions: list[tuple[str, tuple[tuple[str, str], ...]]] = []

    def _add(left_table: str, left_columns: list[str], right_columns: list[str]) -> None:
        item = (left_table, tuple(zip(left_columns, right_columns)))
        if left_columns and len(left_columns) == len(right_columns) and item not in suggestions:
            suggestions.append(item)

    left_lookup = {name.lower(): name for name in left_tables}
    right_obj = schema.find(right_table)
    for fk in right_obj.foreign_keys if right_obj is not None else ():
        target = left_lookup.get(fk.table.lower())
        if target is not None:
            _add(target, fk.to_columns or _pk_columns(schema, target), fk.from_columns)

    for left_name in left_tables:
        left_obj = schema.find(left_name)
        for fk in left_obj.foreign_keys if left_obj is not None else ():
            if fk.table.lower() == right_table.lower():
                _add(left_name, fk.from_columns, fk.to_columns or _pk_columns(schema, right_table))

    return suggestions


def build_join_sql(spec: JoinSpec, dialect: Dialect = SQLITE_DIALECT) -> str:
    """Build a multi-table ``SELECT ... JOIN ...`` SQL query from ``spec``."""
    from_table = spec.from_table.strip()
    if not from_table:
        raise ValueError("Base table is required.")

    from_ref = (spec.from_alias or "").strip() or from_table
    active_refs: set[str] = {from_ref.lower()}

    lines: list[str] = []
    from_sql = dialect.qualified(spec.schema_name, from_table)
    if spec.from_alias and spec.from_alias.strip():
        from_sql += f" AS {dialect.quote_identifier(spec.from_alias.strip())}"

    join_lines: list[str] = []
    for clause in spec.joins:
        join_type = clause.join_type.strip().upper()
        if join_type not in JOIN_TYPES:
            raise ValueError(f"Unsupported join type: {clause.join_type}")

        right_table = clause.table.strip()
        if not right_table:
            raise ValueError("Joined table name is required.")

        left_ref = clause.left_table.strip() or from_ref
        if left_ref.lower() not in active_refs:
            raise ValueError(f"Left table '{left_ref}' is not in the query yet.")

        left_col = clause.left_column.strip()
        right_col = clause.right_column.strip()
        if not left_col or not right_col:
            raise ValueError(f"Join columns are required for '{right_table}'.")

        right_alias = (clause.alias or "").strip() or None
        right_ref = right_alias or right_table
        if right_ref.lower() in active_refs:
            raise ValueError(f"Duplicate table or alias '{right_ref}'; provide an alias.")
        active_refs.add(right_ref.lower())

        target_sql = dialect.qualified(spec.schema_name, right_table)
        if right_alias:
            target_sql += f" AS {dialect.quote_identifier(right_alias)}"

        on_sql = " AND ".join(
            f"{dialect.quote_identifier(left_ref)}.{dialect.quote_identifier(left)}"
            f" = "
            f"{dialect.quote_identifier(right_ref)}.{dialect.quote_identifier(right)}"
            for left, right in ((left_col, right_col), *clause.more_columns)
        )
        join_lines.append(f"{join_type} {target_sql} ON {on_sql}")

    if spec.columns:
        select_parts: list[str] = []
        for col in spec.columns:
            tbl = col.table.strip()
            name = col.column.strip()
            if not tbl or not name:
                raise ValueError("Selected column must specify both table and column.")
            if tbl.lower() not in active_refs:
                raise ValueError(f"Selected column references unknown table '{tbl}'.")
            expr = f"{dialect.quote_identifier(tbl)}.{dialect.quote_identifier(name)}"
            if col.alias and col.alias.strip():
                expr += f" AS {dialect.quote_identifier(col.alias.strip())}"
            select_parts.append(expr)
        select_sql = ",\n       ".join(select_parts)
    else:
        select_sql = "*"

    lines.append(f"SELECT {select_sql}")
    lines.append(f"FROM {from_sql}")
    lines.extend(join_lines)

    if spec.limit is not None:
        if spec.limit <= 0:
            raise ValueError("LIMIT must be positive.")
        lines.append(f"LIMIT {int(spec.limit)}")

    return "\n".join(lines) + ";"
