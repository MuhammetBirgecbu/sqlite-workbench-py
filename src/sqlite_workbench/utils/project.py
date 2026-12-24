"""Project files (``*.swproj``): remember a database (or remote profile) with its SQL tabs.

Local SQLite projects use format version 1::

    {
      "version": 1,
      "database": "C:/data/shop.db",
      "read_only": false,
      "browse_table": "orders",
      "current_tab": 0,
      "sql_tabs": [{"title": "SQL 1", "text": "SELECT 1;", "path": null}]
    }

Remote connection projects use format version 2 and store only a non-secret
profile reference (never passwords or server credentials)::

    {
      "version": 2,
      "database": null,
      "connection": {"profile_id": "3f6c...", "name": "Orders DB", "kind": "postgresql"},
      "read_only": true,
      "browse_table": "orders",
      "current_tab": 0,
      "sql_tabs": []
    }
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

PROJECT_SUFFIX = ".swproj"
PROJECT_VERSION = 1
PROJECT_VERSION_REMOTE = 2


@dataclass
class Project:
    """Everything stored in a project file."""

    database: str | None = None
    read_only: bool = False
    browse_table: str | None = None
    current_tab: int = 0
    sql_tabs: list[dict[str, Any]] = field(default_factory=list)
    connection: dict[str, Any] | None = None


def save_project(project: Project, path: str | Path) -> None:
    """Write ``project`` to ``path`` as JSON."""
    path = Path(path)
    data = asdict(project)
    if project.connection is not None:
        data["version"] = PROJECT_VERSION_REMOTE
        data["database"] = None
        data["connection"] = {
            "profile_id": project.connection.get("profile_id"),
            "name": project.connection.get("name"),
            "kind": project.connection.get("kind"),
        }
    else:
        data["version"] = PROJECT_VERSION
        data.pop("connection", None)
        if project.database:
            try:
                data["database"] = os.path.relpath(project.database, path.parent)
            except ValueError:  # e.g. a different drive on Windows
                data["database"] = str(Path(project.database).resolve())
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_project(path: str | Path) -> Project:
    """Read a v1 (SQLite) or v2 (remote connection reference) project file."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or ("database" not in data and "connection" not in data):
        raise ValueError("This is not a valid project file.")
    tabs = [t for t in data.get("sql_tabs", []) if isinstance(t, dict)]
    connection = data.get("connection")
    if isinstance(connection, dict) and connection.get("profile_id"):
        return Project(
            database=None,
            read_only=bool(data.get("read_only", True)),
            browse_table=data.get("browse_table"),
            current_tab=int(data.get("current_tab", 0)),
            sql_tabs=tabs,
            connection={
                "profile_id": str(connection["profile_id"]),
                "name": str(connection.get("name") or ""),
                "kind": str(connection.get("kind") or "postgresql"),
            },
        )
    if not data.get("database"):
        raise ValueError("This is not a valid project file.")
    database = Path(data["database"])
    if not database.is_absolute():
        database = (path.parent / database).resolve()
    return Project(
        database=str(database),
        read_only=bool(data.get("read_only", False)),
        browse_table=data.get("browse_table"),
        current_tab=int(data.get("current_tab", 0)),
        sql_tabs=tabs,
        connection=None,
    )
