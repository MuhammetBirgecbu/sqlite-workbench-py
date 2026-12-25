"""Tests for saving and loading project files."""

from __future__ import annotations

from pathlib import Path

import pytest

from sqlite_workbench.utils.project import Project, load_project, save_project


def test_project_round_trip_with_relative_path(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "shop.db"
    db_path.parent.mkdir()
    db_path.write_bytes(b"")
    project = Project(str(db_path), read_only=True, browse_table="orders", current_tab=1,
                      sql_tabs=[{"title": "SQL 1", "text": "SELECT 1;", "path": None},
                                {"title": "Report", "text": "SELECT 'ş';", "path": None}])
    project_file = tmp_path / "shop.swproj"
    save_project(project, project_file)
    assert '"data' in project_file.read_text(encoding="utf-8")  # stored relative
    loaded = load_project(project_file)
    assert Path(loaded.database) == db_path.resolve()
    assert loaded.read_only and loaded.browse_table == "orders" and loaded.current_tab == 1
    assert loaded.sql_tabs[1]["text"] == "SELECT 'ş';"


def test_invalid_project_file(tmp_path: Path) -> None:
    path = tmp_path / "bad.swproj"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ValueError):
        load_project(path)


def test_remote_project_v2_round_trip_without_secrets(tmp_path: Path) -> None:
    project = Project(
        database=None,
        read_only=True,
        browse_table="orders",
        current_tab=0,
        sql_tabs=[{"title": "Summary", "text": "SELECT count(*) FROM orders;", "path": None}],
        connection={"profile_id": "abc123", "name": "Orders PG", "kind": "postgresql"},
    )
    path = tmp_path / "orders.swproj"
    save_project(project, path)
    raw = path.read_text(encoding="utf-8")
    assert '"version": 2' in raw
    assert '"database": null' in raw
    assert "password" not in raw.lower()

    loaded = load_project(path)
    assert loaded.database is None
    assert loaded.connection == {"profile_id": "abc123", "name": "Orders PG", "kind": "postgresql"}
    assert loaded.read_only is True
    assert loaded.browse_table == "orders"
    assert loaded.sql_tabs[0]["title"] == "Summary"
