"""Failures (bad file, unreachable server, closing at a bad moment) must not take work away."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from sqlite_workbench.core import cloud
from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.drivers import ConnectParams
from sqlite_workbench.core.remote import RemoteDatabase
from sqlite_workbench.ui.main_window import MainWindow
from sqlite_workbench.utils.connections import ConnectionProfile, KeyringPasswordStore
from sqlite_workbench.utils.settings import Settings
from test_remote_fake import FakeDriver

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def win(tmp_path: Path, monkeypatch) -> Iterator[MainWindow]:
    app = QApplication.instance() or QApplication([])
    window = MainWindow(Settings(QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)))
    window.shown_errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: window.shown_errors.append(args[2]))
    path = tmp_path / "good.db"
    window.ctx.sqlite_db.create(path)
    window.ctx.db.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT)")
    window.ctx.db.commit()
    window.ctx.refresh_schema()
    yield window
    window.cloud.timer.stop()
    window.ctx.worker.shutdown()
    window.ctx.db.close()
    window.deleteLater()
    app.processEvents()


def _profile(host: str = "db.local") -> ConnectionProfile:
    return ConnectionProfile(name="T", kind="postgresql", host=host, database="d", user="u",
                             read_only=False, save_password=False)


def _broken_file(tmp_path: Path) -> str:
    path = tmp_path / "broken.db"
    path.write_text("this is not a database " * 50, encoding="utf-8")
    return str(path)


def test_failed_open_keeps_the_current_database(win, tmp_path) -> None:
    current = win.ctx.db.path
    assert not win.open_database(_broken_file(tmp_path))
    assert not win.open_database(str(tmp_path / "missing.db"))
    assert len(win.shown_errors) == 2
    assert win.ctx.db.is_open and win.ctx.db.path == current
    assert win.ctx.table_and_view_names() == ["notes"]
    win.ctx.db.execute("INSERT INTO notes (text) VALUES ('still works')")


def test_failed_open_leaves_the_file_unlocked(tmp_path) -> None:
    path = Path(_broken_file(tmp_path))
    with pytest.raises(DatabaseError):
        Database().open(path)
    path.unlink()  # fails on Windows while a connection is left open


def test_unreachable_server_keeps_the_current_database(win) -> None:
    current = win.ctx.db.path
    profile = _profile("unreachable.invalid")
    assert not win.connect_profile(profile, params=profile.to_connect_params("pw"), driver=FakeDriver())
    assert "timed out" in win.shown_errors[0]
    assert not win.ctx.is_remote and win.ctx.db.path == current
    assert win.ctx.table_and_view_names() == ["notes"]


def test_failures_keep_the_current_remote_connection(win, tmp_path) -> None:
    good = _profile()
    assert win.connect_profile(good, params=good.to_connect_params("pw"), driver=FakeDriver())
    assert not win.ctx.sqlite_db.is_open
    assert not win.open_database(_broken_file(tmp_path))
    bad = _profile("unreachable.invalid")
    assert not win.connect_profile(bad, params=bad.to_connect_params("pw"), driver=FakeDriver())
    assert win.ctx.is_remote and win.ctx.active_profile is good
    assert win.ctx.remote_db.display_name == "u@db.local:5432/d"
    assert win.ctx.table_and_view_names() == ["books"]

    assert win.open_database(str(tmp_path / "good.db"))
    assert not win.ctx.is_remote and not win.ctx.remote_db.is_open
    assert win.ctx.table_and_view_names() == ["notes"]


def test_remote_database_replaces_the_connection_only_on_success() -> None:
    db = RemoteDatabase()
    db.connect(ConnectParams(kind="postgresql", host="one", database="d"), driver=FakeDriver())
    with pytest.raises(DatabaseError):
        db.connect(ConnectParams(kind="postgresql", host="unreachable.invalid"), driver=FakeDriver())
    assert db.is_open and db.params.host == "one"


def test_closing_the_app_during_a_connection_test_does_not_crash(tmp_path) -> None:
    script = textwrap.dedent("""
        import sys, time
        from PySide6.QtCore import QSettings, QTimer
        from PySide6.QtWidgets import QApplication
        from sqlite_workbench.ui.dialogs.connection_dialog import ConnectionDialog
        from sqlite_workbench.ui.main_window import MainWindow
        from sqlite_workbench.utils.settings import Settings
        from test_remote_fake import FakeDriver

        class Unreachable(FakeDriver):
            def connect(self, params):
                time.sleep(30)

        def main():
            app = QApplication([])
            window = MainWindow(Settings(QSettings(sys.argv[1], QSettings.Format.IniFormat)))
            window.show()
            dialog = ConnectionDialog(window.ctx.connections, driver_factory=lambda kind: Unreachable(), parent=window)
            dialog.host_edit.setText("10.255.255.1")
            QTimer.singleShot(50, dialog.test_connection_async)
            QTimer.singleShot(300, dialog.reject)
            QTimer.singleShot(400, window.close)
            QTimer.singleShot(0, dialog.exec)
            return app.exec()

        code = main()
        print("clean exit")
        raise SystemExit(code)
    """)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT / "tests")]),
           "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run([sys.executable, "-c", script, str(tmp_path / "child.ini")], env=env, cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "clean exit" in result.stdout and "Destroyed while thread" not in result.stderr


def test_restore_checks_the_file_name_before_downloading(win, tmp_path, monkeypatch) -> None:
    taken = tmp_path / "taken.db"
    taken.write_text("keep me", encoding="utf-8")
    fresh = tmp_path / "fresh.db"
    win.cloud.account = cloud.Account("1", "user@example.org", False)
    names, options, downloads = iter([str(taken), str(fresh)]), [], []

    def choose(*args, **kwargs):
        options.append(kwargs.get("options"))
        return next(names), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    monkeypatch.setattr(win.cloud, "run", lambda task, _callback: downloads.append(task.args[-1]))
    win.cloud.restore("abc")
    assert downloads == [fresh]
    assert len(win.shown_errors) == 1 and taken.read_text(encoding="utf-8") == "keep me"
    # Windows must not offer to replace a file that is never replaced
    assert options == [QFileDialog.Option.DontConfirmOverwrite] * 2


def test_download_refuses_an_existing_file_without_connecting(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cloud, "connect", lambda _account: pytest.fail("connected"))
    with pytest.raises(FileExistsError):
        cloud.download(cloud.Account("1", "user@example.org", False), "abc", Path(_broken_file(tmp_path)))


def test_password_store_survives_a_missing_or_failing_keyring(monkeypatch) -> None:
    store = KeyringPasswordStore()
    monkeypatch.setitem(sys.modules, "keyring", None)  # "import keyring" raises ImportError
    assert store.get_password("x") is None
    assert store.set_password("x", "secret") is False
    store.delete_password("x")

    class Broken:
        def __getattr__(self, _name):
            def fail(*_args):
                raise OSError("vault locked")
            return fail

    monkeypatch.setitem(sys.modules, "keyring", Broken())
    assert store.get_password("x") is None
    assert store.set_password("x", "secret") is False
    store.delete_password("x")
