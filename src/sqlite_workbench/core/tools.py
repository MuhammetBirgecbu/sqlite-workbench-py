"""Maintenance tools from the Tools menu: VACUUM, integrity checks and optimize."""

from __future__ import annotations

from typing import Any

from sqlite_workbench.core.database import Database, PendingChangesError


def compact_database(db: Database) -> tuple[int, int]:
    """Run VACUUM and return the file size in bytes ``(before, after)``."""
    if db.has_unsaved_changes:
        raise PendingChangesError("Write or revert your changes before compacting the database.")
    before = _file_size(db)
    db.execute("VACUUM")
    return before, _file_size(db)


def integrity_check(db: Database) -> list[str]:
    """Run ``PRAGMA integrity_check``; returns ``["ok"]`` for a healthy database."""
    return [row[0] for row in db.query("PRAGMA integrity_check")]


def quick_check(db: Database) -> list[str]:
    """Faster but less thorough variant of :func:`integrity_check`."""
    return [row[0] for row in db.query("PRAGMA quick_check")]


def foreign_key_check(db: Database) -> list[tuple[Any, ...]]:
    """Rows that violate a foreign key: ``(table, rowid, parent_table, fk_index)``."""
    return [tuple(row) for row in db.query("PRAGMA foreign_key_check")]


def optimize(db: Database) -> None:
    """Run ``PRAGMA optimize`` so SQLite can refresh its query planner statistics."""
    db.query("PRAGMA optimize")


def _file_size(db: Database) -> int:
    page_count = int(db.query_value("PRAGMA page_count") or 0)
    page_size = int(db.query_value("PRAGMA page_size") or 0)
    return page_count * page_size
