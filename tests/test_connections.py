"""Unit tests for ConnectionProfile and ConnectionStore (no plaintext passwords)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings

from sqlite_workbench.utils.connections import ConnectionProfile, ConnectionStore


class MemoryPasswordStore:
    def __init__(self, fail_save: bool = False) -> None:
        self.data: dict[str, str] = {}
        self.fail_save = fail_save

    def get_password(self, profile_id: str) -> str | None:
        return self.data.get(profile_id)

    def set_password(self, profile_id: str, password: str) -> bool:
        if self.fail_save:
            return False
        self.data[profile_id] = password
        return True

    def delete_password(self, profile_id: str) -> None:
        self.data.pop(profile_id, None)


def test_connection_store_crud_and_no_plaintext_secret(tmp_path: Path) -> None:
    ini = tmp_path / "settings.ini"
    vault = MemoryPasswordStore()
    store = ConnectionStore(QSettings(str(ini), QSettings.Format.IniFormat), passwords=vault)

    profile = ConnectionProfile(
        name="Orders PG",
        kind="postgresql",
        host="db.local",
        port=5432,
        database="shop",
        user="alice",
        schema="public",
        read_only=True,
    )
    assert store.save(profile, password="UltraSecretPassword!") is True
    assert store.get_password(profile.id) == "UltraSecretPassword!"
    assert "UltraSecretPassword!" not in ini.read_text(encoding="utf-8")

    loaded = store.get(profile.id)
    assert loaded is not None
    assert loaded.name == "Orders PG"
    assert loaded.read_only is True

    params = loaded.to_connect_params(password=store.get_password(profile.id) or "")
    assert params.password == "UltraSecretPassword!"
    assert "UltraSecretPassword!" not in repr(params)

    # Disabling save_password removes the stored secret
    loaded.save_password = False
    assert store.save(loaded, password="ignored") is True
    assert store.get_password(profile.id) is None

    store.delete(profile.id)
    assert store.list() == []
    assert store.get_password(profile.id) is None


def test_connection_store_handles_missing_keyring_backend(tmp_path: Path) -> None:
    ini = tmp_path / "settings.ini"
    vault = MemoryPasswordStore(fail_save=True)
    store = ConnectionStore(QSettings(str(ini), QSettings.Format.IniFormat), passwords=vault)

    profile = ConnectionProfile(name="Blog MySQL", kind="mysql", port=3306, database="blog", user="root")
    assert store.save(profile, password="DoNotPersistPlaintext") is False
    assert store.get_password(profile.id) is None
    assert "DoNotPersistPlaintext" not in ini.read_text(encoding="utf-8")
