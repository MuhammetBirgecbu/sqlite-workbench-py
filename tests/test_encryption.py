"""Tests for SQLCipher encryption, decryption, rekey, log masking, cloud snapshots, and UI."""

from __future__ import annotations

import os
import sqlite3
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from sqlite_workbench.core import cloud
from sqlite_workbench.core.database import (
    Database,
    DatabaseError,
    EncryptionRequiredError,
    InvalidPassphraseError,
)
from sqlite_workbench.core.encryption import (
    connect_sqlcipher,
    is_encrypted_file,
    mask_sensitive_sql,
)
from sqlite_workbench.core.executor import execute_script
from sqlite_workbench.ui.main_window import MainWindow
from sqlite_workbench.utils.settings import Settings


def _create_plain_db(path: Path) -> None:
    db = Database()
    db.create(path)
    db.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
    db.execute("INSERT INTO notes (body) VALUES ('gizli veri')")
    db.commit()
    db.close()


def test_mask_sensitive_sql_hides_passphrases() -> None:
    assert "TopSecret" not in mask_sensitive_sql("PRAGMA key = 'TopSecret'")
    assert "TopSecret" not in mask_sensitive_sql("pragma main.rekey = 'Top''Secret';")
    assert mask_sensitive_sql("PRAGMA key = 'abc'") == "PRAGMA key = '***'"
    assert mask_sensitive_sql("SELECT 'key = 1' FROM t") == "SELECT 'key = 1' FROM t"


def test_encrypt_open_rekey_backup_and_decrypt(tmp_path: Path) -> None:
    plain = tmp_path / "plain.db"
    enc = tmp_path / "secret.db"
    bak = tmp_path / "secret_bak.db"
    dec = tmp_path / "plain_out.db"
    _create_plain_db(plain)
    assert not is_encrypted_file(plain)

    db = Database()
    db.open(plain)
    db.encrypt_to(enc, "Sifre123!")
    db.close()

    assert is_encrypted_file(enc)

    # Plain sqlite3 must not be able to read the encrypted file
    with pytest.raises(sqlite3.DatabaseError):
        c = sqlite3.connect(str(enc))
        try:
            c.execute("SELECT * FROM notes").fetchall()
        finally:
            c.close()

    # Opening without passphrase raises EncryptionRequiredError
    with pytest.raises(EncryptionRequiredError):
        db.open(enc)

    # Wrong passphrase raises InvalidPassphraseError
    with pytest.raises(InvalidPassphraseError):
        db.open(enc, passphrase="WrongPassword")

    # Right passphrase opens, logs are masked, CRUD + Write/Revert work
    logged: list[str] = []
    db.add_log_listener(lambda sql, _src: logged.append(sql))
    db.open(enc, passphrase="Sifre123!")
    assert db.is_encrypted
    assert db.query("SELECT body FROM notes") == [("gizli veri",)]

    db.execute("INSERT INTO notes (body) VALUES ('eklendi')")
    db.commit()
    assert db.query_value("SELECT count(*) FROM notes") == 2

    db.execute("DELETE FROM notes")
    db.rollback()
    assert db.query_value("SELECT count(*) FROM notes") == 2

    # Backup stays encrypted
    db.backup(bak)
    assert is_encrypted_file(bak)
    bak_db = Database()
    bak_db.open(bak, passphrase="Sifre123!", read_only=True)
    assert bak_db.query_value("SELECT count(*) FROM notes") == 2
    bak_db.close()

    # Rekey invalidates old passphrase and accepts new one
    db.rekey("YeniSifre456!")
    assert all("YeniSifre456!" not in entry for entry in logged)
    db.close()

    with pytest.raises(InvalidPassphraseError):
        db.open(enc, passphrase="Sifre123!")
    db.open(enc, passphrase="YeniSifre456!")
    assert db.query_value("SELECT count(*) FROM notes") == 2

    # Manual PRAGMA key entered via SQL must be masked in log listener
    db.execute("PRAGMA key = 'SuperSecretManual'")
    assert all("SuperSecretManual" not in entry for entry in logged)
    db.rollback()

    # Export decrypted copy readable by standard sqlite3
    db.decrypt_to(dec)
    db.close()
    assert not is_encrypted_file(dec)
    with sqlite3.connect(str(dec)) as conn:
        assert conn.execute("SELECT count(*) FROM notes").fetchone() == (2,)


def test_sqlcipher_compat_v3_round_trip(tmp_path: Path) -> None:
    plain = tmp_path / "p3.db"
    enc3 = tmp_path / "v3.db"
    _create_plain_db(plain)

    db = Database()
    db.open(plain)
    db.encrypt_to(enc3, "compat3pw", compat=3)
    db.close()

    # SQLCipher 4 default cannot unlock a SQLCipher 3 file
    with pytest.raises(InvalidPassphraseError):
        db.open(enc3, passphrase="compat3pw", cipher_compat=4)

    db.open(enc3, passphrase="compat3pw", cipher_compat=3)
    assert db.cipher_compat == 3
    assert db.query("SELECT body FROM notes") == [("gizli veri",)]
    db.close()


def test_cloud_snapshot_keeps_database_encrypted(tmp_path: Path) -> None:
    plain = tmp_path / "cp.db"
    enc = tmp_path / "ce.db"
    _create_plain_db(plain)

    db = Database()
    db.open(plain)
    db.encrypt_to(enc, "CloudKey!")
    db.close()

    with cloud.snapshot(enc, passphrase="CloudKey!", cipher_compat=4) as archive:
        extracted = tmp_path / "from_zip.db"
        with zipfile.ZipFile(archive) as zf:
            extracted.write_bytes(zf.read(enc.name))
        assert is_encrypted_file(extracted)
        check = Database()
        check.open(extracted, passphrase="CloudKey!", read_only=True)
        assert check.query("SELECT body FROM notes") == [("gizli veri",)]
        check.close()


def test_main_window_prompts_unlock_dialog_for_encrypted_db(tmp_path: Path, monkeypatch) -> None:
    plain = tmp_path / "ui_p.db"
    enc = tmp_path / "ui_enc.db"
    _create_plain_db(plain)
    db = Database()
    db.open(plain)
    db.encrypt_to(enc, "UiPass!")
    db.close()

    app = QApplication.instance() or QApplication([])
    settings = Settings(QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat))
    settings.language = "en"
    win = MainWindow(settings)

    class _FakeUnlock:
        def __init__(self, filename, *, error=None, compat=4, parent=None):
            self.passphrase = "UiPass!"
            self.cipher_compat = 4
            self.remember = False

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr("sqlite_workbench.ui.main_window.get_saved_passphrase", lambda _p: None)
    monkeypatch.setattr("sqlite_workbench.ui.main_window.UnlockDialog", _FakeUnlock)
    try:
        assert win.open_database(str(enc)) is True
        assert win.ctx.sqlite_db.is_encrypted is True
        assert "SQLCipher 4" in win.encoding_label.text()
        assert win.actions["change_password"].isEnabled()
        assert win.actions["decrypt_db"].isEnabled()
        assert not win.actions["encrypt_db"].isEnabled()
    finally:
        win.ctx.worker.shutdown()
        win.ctx.db.close()
        win.deleteLater()
        app.processEvents()


@pytest.fixture
def secret(tmp_path: Path) -> Path:
    """An encrypted database whose plain source carries version numbers and a rowid gap."""
    plain, enc = tmp_path / "duz.db", tmp_path / "gizli.db"
    _create_plain_db(plain)
    db = Database()
    db.open(plain)
    for sql in ("PRAGMA user_version = 7", "PRAGMA application_id = 4242"):
        db.connection.execute(sql)
    db.encrypt_to(enc, "Parola1")
    db.close()
    return enc


def _versions(db: Database) -> tuple:
    return db.query_value("PRAGMA user_version"), db.query_value("PRAGMA application_id")


def test_copies_keep_version_numbers_and_backup_is_exact(secret: Path, tmp_path: Path) -> None:
    db = Database()
    db.open(secret, passphrase="Parola1")
    assert _versions(db) == (7, 4242)
    db.execute("CREATE TABLE satir (ad TEXT)")
    db.execute("INSERT INTO satir (rowid, ad) VALUES (5, 'a'), (9, 'b')")
    db.commit()
    db.backup(tmp_path / "yedek.db")
    db.decrypt_to(tmp_path / "acik.db")
    db.close()
    db.open(tmp_path / "yedek.db", passphrase="Parola1")
    assert _versions(db) == (7, 4242)
    assert db.query("SELECT rowid, ad FROM satir") == [(5, "a"), (9, "b")]
    db.close()
    db.open(tmp_path / "acik.db")
    assert _versions(db) == (7, 4242)
    db.close()


@pytest.mark.parametrize("sql", [
    "PRAGMA key('Gizli')", 'PRAGMA rekey("Gizli")', "PRAGMA /* x */ main.key = 'Gizli'", "PRAGMA hexkey = 'Gizli'",
    "ATTACH DATABASE 'a.db' AS b KEY 'Gizli'", "SELECT 1; attach 'a.db' as b key 'Gizli'; SELECT 2",
])
def test_passphrase_never_reaches_the_log(sql: str) -> None:
    masked = mask_sensitive_sql(sql)
    assert "Gizli" not in masked and "'***'" in masked


def test_masking_leaves_ordinary_statements_alone() -> None:
    for sql in ("SELECT key FROM t WHERE key = 'a'", "PRAGMA foreign_key_list('t')",
                "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT DEFAULT 'x')"):
        assert mask_sensitive_sql(sql) == sql


def test_locked_file_is_not_reported_as_a_wrong_passphrase(secret: Path, monkeypatch) -> None:
    monkeypatch.setattr(cloud, "LOCK_WAIT", 0.2)
    other = connect_sqlcipher(secret, "Parola1")
    other.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(DatabaseError, match="locked") as caught:
            Database().open(secret, passphrase="Parola1")
        assert not isinstance(caught.value, InvalidPassphraseError)
        with pytest.raises(cloud.CloudError, match="busy"):
            with cloud.snapshot(secret, passphrase="Parola1"):
                pass
    finally:
        other.close()


def test_wrong_passphrase_keeps_the_open_database(secret: Path, tmp_path: Path) -> None:
    db = Database()
    db.open(tmp_path / "duz.db")
    with pytest.raises(InvalidPassphraseError):
        db.open(secret, passphrase="yanlis")
    assert db.is_open and not db.is_encrypted
    assert db.query_value("SELECT count(*) FROM notes") == 1
    db.close()


def test_other_files_are_not_mistaken_for_encrypted_ones(tmp_path: Path) -> None:
    picture = tmp_path / "resim.db"
    picture.write_bytes(b"\x89PNG\r\n" + b"abc" * 50)
    assert not is_encrypted_file(picture)
    with pytest.raises(DatabaseError) as caught:
        Database().open(picture)
    assert not isinstance(caught.value, EncryptionRequiredError)


def test_small_sqlcipher3_file_is_recognised(tmp_path: Path) -> None:
    plain, enc = tmp_path / "k.db", tmp_path / "k3.db"
    _create_plain_db(plain)
    db = Database()
    db.open(plain)
    db.encrypt_to(enc, "Parola1", compat=3)
    db.close()
    assert enc.stat().st_size < 4096  # the restore check used to require at least 4096 bytes
    assert is_encrypted_file(enc)


def test_stopping_while_rows_are_read_is_a_normal_error(secret: Path) -> None:
    db = Database()
    db.open(secret, passphrase="Parola1")
    calls = []
    db.connection.set_progress_handler(lambda: calls.append(1) or len(calls) > 200, 100)
    endless = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT i FROM n"
    assert [r.error for r in execute_script(db, endless)] == ["interrupted"]
    db.connection.set_progress_handler(None, 0)
    db.close()


def test_exports_never_replace_a_file(secret: Path, tmp_path: Path) -> None:
    keep = tmp_path / "onemli.db"
    keep.write_text("dokunma")
    db = Database()
    db.open(secret, passphrase="Parola1")
    for export in (db.backup, db.decrypt_to):
        with pytest.raises(DatabaseError, match="already exists"):
            export(keep)
    assert keep.read_text() == "dokunma"
    db.close()


@pytest.mark.parametrize("answers, opened", [(["yanlis", "Parola1"], True), (["yanlis", None], False)])
def test_window_asks_again_and_cancel_keeps_the_current_file(
    secret: Path, tmp_path: Path, monkeypatch, answers, opened,
) -> None:
    app = QApplication.instance() or QApplication([])
    settings = Settings(QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat))
    win = MainWindow(settings)
    errors = []

    class _Unlock:
        remember = False

        def __init__(self, filename, *, error=None, compat=4, parent=None):
            errors.append(error)
            self.passphrase, self.cipher_compat = answers.pop(0), compat

        def exec(self):
            return self.passphrase is not None

    monkeypatch.setattr("sqlite_workbench.ui.main_window.get_saved_passphrase", lambda _p: None)
    monkeypatch.setattr("sqlite_workbench.ui.main_window.UnlockDialog", _Unlock)
    try:
        assert win.open_database(str(tmp_path / "duz.db"))
        assert win.open_database(str(secret)) is opened
        assert errors[0] is None and errors[1]
        assert win.ctx.db.is_open and win.ctx.sqlite_db.is_encrypted is opened
    finally:
        win.ctx.worker.shutdown()
        win.ctx.db.close()
        win.deleteLater()
        app.processEvents()
