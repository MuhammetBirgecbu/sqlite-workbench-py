"""Live MySQL / MariaDB integration tests (skipped unless ``SW_TEST_MYSQL_DSN`` or ``SW_TEST_MARIADB_DSN`` is set)."""

from __future__ import annotations

from decimal import Decimal
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sqlite_workbench.core.database import ReadOnlyError
from sqlite_workbench.core.drivers import ConnectParams
from sqlite_workbench.core.executor import execute_script
from sqlite_workbench.core.exporters import export_csv, export_json
from sqlite_workbench.core.remote import RemoteDatabase
from sqlite_workbench.models.table_model import TableModel

pytestmark = pytest.mark.remote


@pytest.mark.parametrize("env_var", ["SW_TEST_MYSQL_DSN", "SW_TEST_MARIADB_DSN"])
def test_mysql_or_mariadb_end_to_end(env_var: str, tmp_path: Path) -> None:
    dsn = os.environ.get(env_var)
    if not dsn:
        pytest.skip(f"Set {env_var} to run live MySQL/MariaDB tests.")

    prefix = f"sw_t_{os.getpid()}_"
    authors = f"{prefix}authors"
    books = f"{prefix}books"
    view_name = f"{prefix}v_books"

    db = RemoteDatabase()
    db.connect(ConnectParams.from_dsn(dsn, read_only=False))
    try:
        for obj, kind in ((view_name, "VIEW"), (books, "TABLE"), (authors, "TABLE")):
            db.execute(f"DROP {kind} IF EXISTS `{obj}`")

        setup = f"""
        CREATE TABLE `{authors}` (
            id INT AUTO_INCREMENT PRIMARY KEY,
            name VARCHAR(120) NOT NULL
        ) ENGINE=InnoDB;
        CREATE TABLE `{books}` (
            id INT AUTO_INCREMENT PRIMARY KEY,
            author_id INT NOT NULL,
            title VARCHAR(200) NOT NULL,
            price DECIMAL(10, 2) NOT NULL,
            INDEX idx_author (author_id),
            CONSTRAINT fk_{prefix}author FOREIGN KEY (author_id) REFERENCES `{authors}`(id) ON DELETE CASCADE
        ) ENGINE=InnoDB;
        CREATE VIEW `{view_name}` AS SELECT title, price FROM `{books}`;
        INSERT INTO `{authors}` (name) VALUES ('Orhan Pamuk'), ('Yaşar Kemal');
        INSERT INTO `{books}` (author_id, title, price) VALUES
            (1, 'Sessiz Ev 100%', 85.50),
            (2, 'İnce Memed', 42.25);
        """
        for res in execute_script(db, setup):
            assert res.ok, res.error
        db.commit()

        schema = db.load_schema()
        books_obj = schema.find(books)
        assert books_obj is not None
        assert any(fk.table == authors for fk in books_obj.foreign_keys)
        assert schema.find(view_name) is not None

        model = TableModel(db)
        model.set_table(books)
        assert not model.editable
        assert model.total_rows == 2
        model.set_filter(2, "100%")
        assert model.total_rows == 1
        assert model.raw_value(0, 3) == Decimal("85.50")

        # Transaction + rollback
        db.execute(f"INSERT INTO `{authors}` (name) VALUES (%s)", ("Sabahattin Ali",))
        assert db.has_unsaved_changes
        db.rollback()
        assert db.query_value(f"SELECT count(*) FROM `{authors}`") == 2

        # Backslash escapes and # comments follow MySQL's rules, also when splitting
        script = f"# new; author\nINSERT INTO `{authors}` (name) VALUES ('O\\'Reilly; Python'); SELECT 1;"
        assert [r.error for r in execute_script(db, script)] == [None, None]
        assert db.has_unsaved_changes
        assert db.query_value(f"SELECT count(*) FROM `{authors}` WHERE name = 'O''Reilly; Python'") == 1
        db.rollback()
        assert db.query_value(f"SELECT count(*) FROM `{authors}`") == 2

        csv_path = tmp_path / "mysql_books.csv"
        json_path = tmp_path / "mysql_books.json"
        assert export_csv(db, books, csv_path) == 2
        assert export_json(db, [books], json_path) == 2
        assert json.loads(json_path.read_text(encoding="utf-8"))[0]["price"] in ("85.50", "42.25")

        ro = RemoteDatabase()
        ro.connect(ConnectParams.from_dsn(dsn, read_only=True))
        try:
            with pytest.raises(ReadOnlyError):
                ro.execute(f"DELETE FROM `{books}`")
        finally:
            ro.close()
    finally:
        try:
            db.rollback()
            for obj, kind in ((view_name, "VIEW"), (books, "TABLE"), (authors, "TABLE")):
                db.execute(f"DROP {kind} IF EXISTS `{obj}`")
        finally:
            db.close()
