"""Tests for the single-window ConnectionDialog (Host/URL, Test Connection, SQLite card)."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from sqlite_workbench.core.drivers import ConnectParams
from sqlite_workbench.ui.dialogs.connection_dialog import ConnectionDialog
from sqlite_workbench.utils.connections import ConnectionStore
from test_connections import MemoryPasswordStore
from test_remote_fake import FakeDriver


def _make_dialog(tmp_path: Path, driver_factory=lambda kind: FakeDriver()):
    app = QApplication.instance() or QApplication([])
    ini = tmp_path / "ui.ini"
    vault = MemoryPasswordStore()
    store = ConnectionStore(QSettings(str(ini), QSettings.Format.IniFormat), passwords=vault)
    dialog = ConnectionDialog(store, driver_factory=driver_factory)
    return app, store, vault, ini, dialog


def test_engine_cards_port_and_schema_visibility(tmp_path: Path) -> None:
    app, _store, _vault, _ini, dialog = _make_dialog(tmp_path)
    try:
        assert dialog.port_spin.value() == 5432
        assert not dialog.schema_edit.isHidden()

        dialog._select_engine("mysql", reset_port=True)
        assert dialog.port_spin.value() == 3306
        assert dialog.schema_edit.isHidden()

        dialog._select_engine("mariadb", reset_port=True)
        assert dialog.port_spin.value() == 3306
        assert dialog.schema_edit.isHidden()

        dialog._select_engine("postgresql", reset_port=True)
        assert dialog.port_spin.value() == 5432
        assert not dialog.schema_edit.isHidden()
    finally:
        dialog.deleteLater()
        app.processEvents()


def test_usual_user_name_is_prefilled_but_never_replaces_a_typed_one(tmp_path: Path) -> None:
    app, _store, _vault, _ini, dialog = _make_dialog(tmp_path)
    try:
        assert dialog.user_edit.text() == "postgres"
        dialog._select_engine("mysql", reset_port=True)
        assert dialog.user_edit.text() == "root"
        dialog.user_edit.setText("ayse")
        dialog._select_engine("postgresql", reset_port=True)
        assert dialog.user_edit.text() == "ayse"
        dialog._new_profile()
        assert dialog.user_edit.text() == "postgres"
    finally:
        dialog.deleteLater()
        app.processEvents()


def test_url_to_host_sync_and_test_connection(tmp_path: Path) -> None:
    app, store, vault, ini, dialog = _make_dialog(tmp_path)
    try:
        dialog.url_radio.setChecked(True)
        dialog.url_edit.setText("postgresql://alice:s3cr3t@db.example.com:5433/analytics?sslmode=require&schema=reporting")
        dialog.host_radio.setChecked(True)

        assert dialog.host_edit.text() == "db.example.com"
        assert dialog.port_spin.value() == 5433
        assert dialog.database_edit.text() == "analytics"
        assert dialog.user_edit.text() == "alice"
        assert dialog.password_edit.text() == "s3cr3t"
        assert dialog.ssl_combo.currentText() == "require"
        assert dialog.schema_edit.text() == "reporting"

        assert dialog.test_connection() is True
        assert "FakeSQL 16.0" in dialog.status_label.text()

        # Error case
        dialog.host_edit.setText("unreachable.invalid")
        assert dialog.test_connection() is False
        assert "timed out" in dialog.status_label.text()

        # Save profile and confirm secret is in vault, not INI
        dialog.host_edit.setText("db.example.com")
        dialog.name_edit.setText("Reporting PG")
        saved = dialog.save_current_profile()
        assert saved is not None
        assert store.get_password(saved.id) == "s3cr3t"
        assert "s3cr3t" not in ini.read_text(encoding="utf-8")
        assert dialog.profile_list.count() == 1
    finally:
        dialog.deleteLater()
        app.processEvents()


def test_sqlite_card_accepts_with_sqlite_result_kind(tmp_path: Path) -> None:
    app, _store, _vault, _ini, dialog = _make_dialog(tmp_path)
    try:
        dialog._select_engine("sqlite")
        assert not dialog.test_button.isEnabled()
        dialog._on_connect_clicked()
        assert dialog.result_kind == "sqlite"
        assert dialog.connect_params is None
    finally:
        dialog.deleteLater()
        app.processEvents()
