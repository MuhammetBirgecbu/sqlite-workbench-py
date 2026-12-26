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
    EncryptionRequiredError,
    InvalidPassphraseError,
)
from sqlite_workbench.core.encryption import is_encrypted_file, mask_sensitive_sql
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
