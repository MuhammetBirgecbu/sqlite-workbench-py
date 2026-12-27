"""Run SQL typed by the user in the Execute SQL tab and describe each result."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlite_workbench.core.connection import DatabaseLike
from sqlite_workbench.core.database import SOURCE_USER, DatabaseError
from sqlite_workbench.core.encryption import SQLITE_ERRORS
from sqlite_workbench.core.sqlutils import Statement, split_statements


@dataclass
class StatementResult:
    """Outcome of one executed statement."""

    statement: Statement
    columns: list[str] = field(default_factory=list)
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    rows_affected: int = -1
    elapsed_ms: float = 0.0
    error: str | None = None
    truncated: bool = False

    @property
    def ok(self) -> bool:
        """True if the statement ran without an error."""
        return self.error is None

    @property
    def returns_rows(self) -> bool:
        """True if the statement produced a result set (even an empty one)."""
        return bool(self.columns)

    def message(self) -> str:
        """A one-line summary like the message panel of the original application."""
        if self.error:
            return f"Error: {self.error}"
        if self.returns_rows:
            return f"{len(self.rows)} rows {'shown (limit reached)' if self.truncated else 'returned'} in {self.elapsed_ms:.0f} ms"
        if self.rows_affected >= 0:
            return (f"Execution finished without errors. Result: query executed successfully. "
                    f"Took {self.elapsed_ms:.0f} ms, {self.rows_affected} rows affected")
        return f"Execution finished without errors. Took {self.elapsed_ms:.0f} ms"


def execute_statement(db: DatabaseLike, statement: Statement, max_rows: int | None = None) -> StatementResult:
    """Execute a single statement, catching SQL errors into the result."""
    result = StatementResult(statement)
    start = time.perf_counter()
    try:
        cursor = db.execute(statement.text, source=SOURCE_USER)
        if cursor.description:
            result.columns = [d[0] for d in cursor.description]
            result.rows = cursor.fetchall() if max_rows is None else cursor.fetchmany(max_rows + 1)
            if max_rows is not None and len(result.rows) > max_rows:
                result.truncated = True
                result.rows.pop()
                cursor.close()
        else:
            result.rows_affected = cursor.rowcount
    except (DatabaseError, *SQLITE_ERRORS, OverflowError) as exc:
        result.error = str(exc)
    result.elapsed_ms = (time.perf_counter() - start) * 1000.0
    return result


def execute_script(db: DatabaseLike, script: str, stop_on_error: bool = True) -> Iterator[StatementResult]:
    """Execute every statement of ``script`` in order, yielding one result per statement."""
    for statement in split_statements(script, db.dialect.name):
        result = execute_statement(db, statement)
        yield result
        if not result.ok and stop_on_error:
            break
