"""Regression tests: imports, exports and backups must never lose or lock user data."""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QMessageBox

from sqlite_workbench.core import cloud, exporters
from sqlite_workbench.core.database import Database
from sqlite_workbench.core.importers import CsvOptions, guess_type, import_csv
from test_cloud import B, wait_job, window  # noqa: F401 - shared fixture

# More dirty pages than SQLite's 2 MB page cache, so the open transaction spills
# to disk and takes an exclusive lock on the file.
SPILL = [("x" * 4000,) for _ in range(1500)]


@pytest.mark.parametrize(("values", "expected"), [
    (["1", "-20", "0"], "INTEGER"),
    (["1.5", "8294.80", "3", ".5", "1e-05", "0.30000000000000004"], "REAL"),
    (["00123", "00456"], "TEXT"),                # student numbers, postal codes
    (["05321234567"], "TEXT"),                   # phone numbers
    (["+905321234567"], "TEXT"),
    (["12", "007"], "TEXT"),                     # one such value is enough
    (["007.50"], "TEXT"),
    (["1_000"], "TEXT"),                         # Python accepts it, but it is not a number
    (["12E4"], "TEXT"),                          # product code, not 120000
    (["nan", "inf"], "TEXT"),
    (["99999999999999999999"], "TEXT"),          # does not fit into 64 bits
    (["1.5", "12345678901234567890"], "TEXT"),   # a float would round it
    (["", ""], "TEXT"),
])
def test_guess_type_only_picks_numbers_that_survive_unchanged(values, expected) -> None:
    assert guess_type(values) == expected


def test_csv_import_keeps_leading_zeros(db: Database, tmp_path: Path) -> None:
    path = tmp_path / "ogrenci.csv"
    path.write_text("no,ad,tel,puan\n00123,Ada,05321234567,90\n00456,Can,05327654321,85\n", encoding="utf-8")
    import_csv(db, path, "ogrenci", CsvOptions())
    assert db.query("SELECT no, tel, puan FROM ogrenci") == [
        ("00123", "05321234567", 90), ("00456", "05327654321", 85)]


def test_csv_append_of_too_large_integer_does_not_crash(db: Database, tmp_path: Path) -> None:
    path = tmp_path / "people.csv"
    path.write_text("id,name,age\n10,Big,99999999999999999999\n", encoding="utf-8")
    assert import_csv(db, path, "people", CsvOptions()) == 1


def test_failed_sql_export_keeps_the_previous_file(db: Database, tmp_path: Path, monkeypatch) -> None:
    dump = tmp_path / "dump.sql"
    dump.write_text("previous dump", encoding="utf-8")

    def disk_full(_value):
        raise OSError("disk full")

    monkeypatch.setattr(exporters, "quote_literal", disk_full)
    with pytest.raises(OSError):
        exporters.export_sql(db, dump)
    assert dump.read_text(encoding="utf-8") == "previous dump"
    assert [p.name for p in tmp_path.iterdir()] == ["dump.sql"]


def test_snapshot_gives_up_when_the_database_stays_locked(file_db: Database, monkeypatch) -> None:
    monkeypatch.setattr(cloud, "LOCK_WAIT", 0.3, raising=False)
    errors: list[str] = []

    def attempt() -> None:
        try:
            with cloud.snapshot(path):
                pass
        except cloud.CloudError as exc:
            errors.append(str(exc))

    path = file_db.path
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        thread = threading.Thread(target=attempt, daemon=True)
        thread.start()
        thread.join(8)
        assert not thread.is_alive(), "snapshot() never returned"
        other.execute("ROLLBACK")
    assert errors == ["busy"]


def test_exit_with_discard_and_mail_neither_hangs_nor_keeps_discarded_rows(window, monkeypatch) -> None:  # noqa: F811
    panel = window.cloud
    panel.configure(panel.path, 0, True)
    db = window.ctx.db
    db.execute("CREATE TABLE unwanted(value)")
    db.executemany("INSERT INTO unwanted VALUES (?)", SPILL)
    window.ctx.refresh_schema()
    assert "unwanted" in window.ctx.table_and_view_names()

    def offline(_account):
        raise cloud.CloudError("network")

    warnings: list[str] = []
    monkeypatch.setattr(cloud, "connect", offline)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: B.Yes if args[1] == "Gmail" else B.Discard)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    window.show()
    window.close()
    wait_job(panel)
    assert warnings and window.isVisible() and window.isEnabled()
    assert not db.has_unsaved_changes
    assert "unwanted" not in window.ctx.table_and_view_names()
    window.hide()
