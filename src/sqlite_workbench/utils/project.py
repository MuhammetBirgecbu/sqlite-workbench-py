"""Project files (``*.swproj``): remember a database together with its SQL tabs.

A project is a small JSON document, e.g.::

    {
      "version": 1,
      "database": "C:/data/shop.db",
      "read_only": false,
      "browse_table": "orders",
      "current_tab": 0,
      "sql_tabs": [{"title": "SQL 1", "text": "SELECT 1;", "path": null}]
    }

The database path is stored relative to the project file when possible, so a
project folder can be moved or shared.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

PROJECT_SUFFIX = ".swproj"
PROJECT_VERSION = 1


@dataclass
class Project:
    """Everything stored in a project file."""

    database: str
    read_only: bool = False
    browse_table: str | None = None
    current_tab: int = 0
    sql_tabs: list[dict[str, Any]] = field(default_factory=list)


def save_project(project: Project, path: str | Path) -> None:
    """Write ``project`` to ``path`` as JSON."""
    path = Path(path)
    data = asdict(project)
    data["version"] = PROJECT_VERSION
    try:
        data["database"] = os.path.relpath(project.database, path.parent)
    except ValueError:  # e.g. a different drive on Windows
        data["database"] = str(Path(project.database).resolve())
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_project(path: str | Path) -> Project:
    """Read a project file; the database path is returned as an absolute path."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "database" not in data:
        raise ValueError("This is not a valid project file.")
    database = Path(data["database"])
    if not database.is_absolute():
        database = (path.parent / database).resolve()
    tabs = [t for t in data.get("sql_tabs", []) if isinstance(t, dict)]
    return Project(
        database=str(database),
        read_only=bool(data.get("read_only", False)),
        browse_table=data.get("browse_table"),
        current_tab=int(data.get("current_tab", 0)),
        sql_tabs=tabs,
    )
