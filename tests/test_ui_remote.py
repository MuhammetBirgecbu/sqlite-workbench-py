"""UI integration tests for remote PostgreSQL and MySQL connections using FakeDriver."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from sqlite_workbench.core.dialects import MYSQL_DIALECT, POSTGRES_DIALECT
from sqlite_workbench.ui.dialogs.diagram import Diagram
from sqlite_workbench.ui.main_window import TAB_PRAGMAS, MainWindow
from sqlite_workbench.utils.connections import ConnectionProfile
from sqlite_workbench.utils.settings import Settings
from test_remote_fake import FakeDriver


def _make_window(tmp_path: Path) -> tuple[QApplication, MainWindow]:
    app = QApplication.instance() or QApplication([])
    settings = Settings(QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat))
    settings.language = "en"
    win = MainWindow(settings)
    return app, win


def test_remote_postgres_ui_capabilities_schema_and_diagram(tmp_path: Path) -> None:
    app, win = _make_window(tmp_path)
    try:
        profile = ConnectionProfile(
            name="Analytics PG",
            kind="postgresql",
            host="db.local",
            port=5432,
            database="shop",
            user="alice",
            read_only=False,
            schema="public",
        )
        win.ctx.connections.save(profile)
        drv = FakeDriver(dialect=POSTGRES_DIALECT, supports_schemas=True, ddl_auto_commits=False)
        assert win.connect_profile(profile, params=profile.to_connect_params("pw"), driver=drv)

        # Capabilities hide SQLite-only UI
        assert not win.tabs.isTabVisible(TAB_PRAGMAS)
        assert not win.actions["create_table"].isEnabled()
        assert not win.actions["export_sql"].isEnabled()
        assert not win.actions["compact"].isEnabled()
        assert win.actions["export_csv"].isEnabled()
        assert win.actions["export_json"].isEnabled()
        assert "Analytics PG" in win.windowTitle()
        assert "FakeSQL 16.0" in win.encoding_label.text()

        # PG schema selector is visible and switches schema
        assert win.structure_tab.schema_combo_action.isVisible()
        assert win.structure_tab.schema_combo.count() == 2
        win.structure_tab.schema_combo.setCurrentText("analytics")
        assert win.ctx.remote_db.current_schema == "analytics"

        # Browse Data is read-only (edit buttons hidden)
        win.browse_table("books")
        assert not win.browse_tab.model.editable
        assert win.browse_tab.add_button.isHidden()
        assert win.browse_tab.duplicate_button.isHidden()
        assert win.browse_tab.delete_button.isHidden()

        # Execute SQL runs asynchronously on remote worker without blocking
        win.sql_tab.current_editor().setPlainText("INSERT INTO t VALUES ('hello');")
        win.sql_tab.execute_all()
        import time as _time
        deadline = _time.monotonic() + 3.0
        while win.sql_tab.is_running and _time.monotonic() < deadline:
            app.processEvents()
            _time.sleep(0.01)
        assert not win.sql_tab.is_running
        assert win.ctx.db.has_unsaved_changes
        assert win.actions["write"].isEnabled()
        assert win.actions["revert"].isEnabled()
        win.ctx.db.rollback()

        # ER Diagram works from SchemaObject.foreign_keys without SQLite PRAGMAs
        diagram = Diagram(win.ctx)
        assert len(diagram.nodes) == 1

        # Save & reload v2 remote project
        proj_path = tmp_path / "remote.swproj"
        win.project_path = str(proj_path)
        win.save_project()
        assert '"version": 2' in proj_path.read_text(encoding="utf-8")

        # Switching back to local SQLite restores Pragmas tab and edit controls
        win.new_memory_database()
        assert win.tabs.isTabVisible(TAB_PRAGMAS)
        assert win.actions["create_table"].isEnabled()
        assert not win.structure_tab.schema_combo_action.isVisible()
        assert not win.browse_tab.add_button.isHidden()
    finally:
        win.ctx.worker.shutdown()
        win.ctx.db.close()
        win.deleteLater()
        app.processEvents()


def test_mysql_ddl_warning_when_transaction_open(tmp_path: Path, monkeypatch) -> None:
    app, win = _make_window(tmp_path)
    try:
        profile = ConnectionProfile(
            name="Blog MySQL",
            kind="mysql",
            host="localhost",
            port=3306,
            database="blog",
            user="root",
            read_only=False,
        )
        drv = FakeDriver(dialect=MYSQL_DIALECT, supports_schemas=False, ddl_auto_commits=True)
        assert win.connect_profile(profile, params=profile.to_connect_params("pw"), driver=drv)
        assert not win.structure_tab.schema_combo_action.isVisible()

        win.ctx.db.execute("INSERT INTO t VALUES ('pending')")
        assert win.ctx.db.has_unsaved_changes

        asked = []
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *args: (asked.append(args[2]), QMessageBox.StandardButton.No)[1],
        )
        win.sql_tab.current_editor().setPlainText("CREATE TABLE x (id INT);")
        win.sql_tab.execute_all()
        assert asked and "MySQL/MariaDB" in asked[0]
        assert win.ctx.db.has_unsaved_changes  # cancelled, so nothing executed
    finally:
        win.ctx.worker.shutdown()
        win.ctx.db.close()
        win.deleteLater()
        app.processEvents()


def test_browse_table_reuses_cached_schema_and_avoids_extra_search_reload(tmp_path: Path) -> None:
    app, win = _make_window(tmp_path)
    try:
        schema_calls = 0

        class CountingFakeDriver(FakeDriver):
            def load_schema(self, schema=None):
                nonlocal schema_calls
                schema_calls += 1
                return super().load_schema(schema)

        profile = ConnectionProfile(
            name="Cache Test PG",
            kind="postgresql",
            host="db.local",
            port=5432,
            database="shop",
            user="alice",
            read_only=True,
            schema="public",
        )
        drv = CountingFakeDriver(dialect=POSTGRES_DIALECT, supports_schemas=True)
        assert win.connect_profile(profile, params=profile.to_connect_params("pw"), driver=drv)
        assert schema_calls == 1

        # Selecting a table in BrowseTab must reuse ctx.schema and load asynchronously
        import time as _time

        def _drain():
            app.processEvents()
            done: list[bool] = []
            win.ctx.worker.submit(lambda: True, on_done=done.append)
            end = _time.monotonic() + 3.0
            while not done and _time.monotonic() < end:
                app.processEvents()
                _time.sleep(0.01)

        win.browse_tab.search.setText("needle")
        _drain()
        loading_states: list[bool] = []
        win.browse_tab.model.loading_changed.connect(loading_states.append)
        drv.history.clear()
        win.browse_tab._set_table("books")

        deadline = _time.monotonic() + 3.0
        while (not loading_states or loading_states[-1]) and _time.monotonic() < deadline:
            app.processEvents()
            _time.sleep(0.01)

        assert schema_calls == 1
        assert loading_states == [True, False]
        assert win.browse_tab.loading_bar.isHidden()
        assert win.browse_tab.loading_label.isHidden()
        assert win.browse_tab.search.text() == ""
        assert len([sql for sql in drv.history if "SELECT count(*)" in sql]) == 1
    finally:
        win.ctx.worker.shutdown()
        win.ctx.db.close()
        win.deleteLater()
        app.processEvents()


def test_local_backup_excludes_remote_database_and_closed_profile(tmp_path):
    from sqlite_workbench.core.cloud import Account
    app, win = _make_window(tmp_path)
    try:
        path = tmp_path / "local.db"
        win.ctx.sqlite_db.create(path)
        win.cloud.account = Account("123", "demo@example.org", True)
        win.cloud.configure(path, 15, True)
        assert win.cloud.timer.isActive()
        profile = ConnectionProfile(name="local test", kind="postgresql", host="localhost",
                                    port=5432, database="demo", user="demo", read_only=True)
        driver = FakeDriver(dialect=POSTGRES_DIALECT, supports_schemas=True, ddl_auto_commits=False)
        assert win.connect_profile(profile, params=profile.to_connect_params("pw"), driver=driver)
        assert not win.cloud.timer.isActive() and win.cloud.path is None
        assert win.cloud.confirm_exit()
        assert win.close_database() and win.cloud.path is None
        assert win.open_database(str(path))
        assert win.cloud.timer.isActive()
    finally:
        win.cloud.timer.stop()
        win.ctx.worker.shutdown()
        win.ctx.db.close()
        win.deleteLater()
        app.processEvents()
