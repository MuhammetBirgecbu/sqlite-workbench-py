"""Local integration checks — no real credentials, messages or uploads."""
import base64
import json
import os
import sqlite3
import time
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialogButtonBox, QMessageBox
from sqlite_workbench.core import cloud
from sqlite_workbench.ui.main_window import MainWindow
from sqlite_workbench.utils.settings import Settings

USER = cloud.Account("100", "user@example.org", True)
B = QMessageBox.StandardButton


@pytest.fixture
def window(file_db, tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = file_db.path
    file_db.close()
    qs = QSettings(str(tmp_path/"test.ini"), QSettings.Format.IniFormat)
    qs.setValue("cloud/account", json.dumps(vars(USER)))
    window = MainWindow(Settings(qs))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[2])))
    assert window.open_database(str(path))
    yield window
    window.cloud.timer.stop()
    window.ctx.db.close()
    window.deleteLater()
    app.processEvents()


def wait_job(panel):
    deadline = time.monotonic() + 10
    while panel.job and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.01)
    assert not panel.job


class Response:
    status_code = 200
    headers = {"Location": "https://www.googleapis.com/upload/test"}

    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class Google:
    def __init__(self):
        self.files = []
        self.sent = []

    def get(self, url, **kwargs):
        return Response({"files": self.files})

    def post(self, url, **kwargs):
        self.sent.append((url, kwargs["json"]))
        return Response({"id": "123"})

    def request(self, method, url, **kwargs):
        self.start = (method, url, kwargs["json"])
        return Response({})

    def put(self, url, data, **kwargs):
        self.payload = data.read()
        return Response({"id": "123"})


def test_backup_committed_wal_only(file_db, tmp_path):
    db = file_db
    db.connection.execute("pragma journal_mode=wal")
    db.execute("CREATE TABLE sample(value)")
    db.execute("INSERT INTO sample VALUES(1)")
    db.commit()
    db.execute("INSERT INTO sample VALUES(2)")
    with cloud.snapshot(db.path) as archive:
        with zipfile.ZipFile(archive) as z:
            assert z.namelist() == ["bookstore.db"]
            z.extractall(tmp_path/"copy")
        with closing(sqlite3.connect(tmp_path/"copy/bookstore.db")) as copy:
            assert copy.execute("select * from sample").fetchall() == [(1,)]
    assert not archive.exists()
    assert db.has_unsaved_changes


def test_drive_create_update_and_private_folder(file_db):
    http = Google()
    with cloud.snapshot(file_db.path) as archive:
        assert cloud.upload(http, file_db.path, archive) == "123"
        assert http.start[0] == "POST"
        assert http.start[2]["parents"] == ["123"]
        assert http.payload == archive.read_bytes()
        http.files = [{"id": "123"}]
        cloud.upload(http, file_db.path, archive)
        assert http.start[0] == "PATCH"
        assert "parents" not in http.start[2]
        http.files = [{"id": "123", "shared": True}]
        with pytest.raises(cloud.CloudError, match="shared"):
            cloud.upload(http, file_db.path, archive)


def test_gmail_has_only_own_address_summary_and_checked_backup(file_db):
    http = Google()
    now = datetime.now(timezone.utc)
    session = cloud.Session(now, now, now, 3700)
    with cloud.snapshot(file_db.path) as archive:
        cloud.send_mail(http, USER, file_db.path, archive, session)
        url, data = http.sent[0]
        assert url.endswith("/users/me/messages/send")
        msg = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(data["raw"]))
        assert msg["From"] == msg["To"] == USER.email
        assert "Cc" not in msg and "Bcc" not in msg
        content = msg.get_body().get_content()
        assert "01:01:40" in content and "Oturum başlangıcı" in content
        assert str(file_db.path.parent) not in content
        assert next(msg.iter_attachments()).get_content() == archive.read_bytes()


def test_client_rejects_web_and_ignores_supplied_urls(tmp_path):
    p = tmp_path/"oauth.json"
    p.write_text('{"web":{}}')
    with pytest.raises(cloud.CloudError, match="config"):
        cloud.parse_client(p)
    p.write_text(json.dumps({"installed": {"client_id": "fake.apps.googleusercontent.com",
                                           "client_secret": "test", "token_uri": "https://example.org"}}))
    assert cloud.parse_client(p)["installed"]["token_uri"] == cloud.TOKEN


@pytest.mark.parametrize("minutes", [15, 30, 60])
def test_interval_and_user_isolation(window, minutes, monkeypatch):
    panel = window.cloud
    assert panel.policy(panel.path) == (0, False)
    def choose():
        d = QApplication.activeModalWidget()
        box = d.findChild(QComboBox)
        box.setCurrentIndex(box.findData(minutes))
        d.findChild(QCheckBox).setChecked(True)
        d.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
    QTimer.singleShot(0, choose)
    panel.options()
    assert panel.timer.interval() == minutes * 60000
    assert panel.policy(panel.path) == (minutes, True)
    assert panel.policy(panel.path.with_name("second.db")) == (0, False)
    panel.account = cloud.Account("200", "test@example.org", False)
    panel.reset()
    assert panel.policy(panel.path) == (0, False)
    assert not panel.timer.isActive()


def test_drive_waits_for_commit_then_uploads(window, monkeypatch):
    panel = window.cloud
    panel.configure(panel.path, 15, False)
    events = []
    monkeypatch.setattr(cloud, "backup", lambda *args: events.append(args) or "file")
    window.ctx.db.execute("INSERT INTO authors(name) VALUES('test')")
    panel.tick()
    assert not panel.job and window.ctx.db.has_unsaved_changes
    window.ctx.db.commit()
    panel.timer.timeout.emit()
    wait_job(panel)
    assert events == [(USER, panel.path)]
    assert panel.qs.value(panel.key(panel.path) + "/file") == "file"


def test_window_close_cancel_preserves_dirty_transaction(window, monkeypatch):
    panel = window.cloud
    panel.configure(panel.path, 0, True)
    window.ctx.db.execute("INSERT INTO authors(name) VALUES('test')")
    answers = iter([B.Discard, B.Cancel])
    monkeypatch.setattr(QMessageBox, "question", lambda *args: next(answers))
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted() and window.ctx.db.has_unsaved_changes and not panel.job


def test_exit_saves_before_sending_once(window, monkeypatch):
    panel = window.cloud
    panel.configure(panel.path, 0, True)
    window.show()
    answers = iter([B.Save, B.Yes])
    monkeypatch.setattr(QMessageBox, "question", lambda *args: next(answers))
    window.ctx.db.execute("INSERT INTO authors(name) VALUES('new author')")
    events = []

    def send(account, path, session):
        with closing(sqlite3.connect(path)) as con:
            count = con.execute("select count(*) from authors where name='new author'").fetchone()[0]
        events.append((account, count, session.seconds))
        return "123"

    monkeypatch.setattr(cloud, "backup", send)
    window.close()
    wait_job(panel)
    assert len(events) == 1 and events[0][:2] == (USER, 1)
    assert panel.exit_ready and not window.ctx.db.is_open


def test_exit_failure_keeps_window_open(window, monkeypatch):
    panel = window.cloud
    panel.configure(panel.path, 0, True)
    errors = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: B.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[2]))
    def fail(*args):
        raise RuntimeError("private details")
    monkeypatch.setattr(cloud, "backup", fail)
    window.show()
    window.close()
    wait_job(panel)
    assert errors and "private details" not in errors[0]
    assert window.isEnabled() and window.isVisible() and window.ctx.db.is_open
    window.hide()


def test_dirty_cell_close_cancel(window, monkeypatch):
    window.browse_table("books")
    dock = window.edit_cell_dock
    model = window.browse_tab.model
    dock.show_cell(model, model.index(0, 1))
    dock.text_edit.insertPlainText("Unapplied")
    monkeypatch.setattr(QMessageBox, "question", lambda *args: B.Cancel)
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted() and dock._dirty



def test_restore_to_new_file_only(tmp_path, file_db, monkeypatch):
    from contextlib import nullcontext
    with cloud.snapshot(file_db.path) as z:
        payload = z.read_bytes()
    response = Response({})
    response.iter_content = lambda _: [payload]
    http = Google()
    http.get = lambda *a, **kw: nullcontext(response)
    monkeypatch.setattr(cloud, "connect", lambda account: nullcontext(http))
    new = tmp_path/"copy.db"
    cloud.download(USER, "abc123", new)
    with closing(sqlite3.connect(new)) as copy:
        assert copy.execute("select count(*) from books").fetchone() == (14,)
    with pytest.raises(FileExistsError):
        cloud.download(USER, "abc123", new)


def test_login_with_simulated_browser_and_vault(monkeypatch, tmp_path):
    import keyring
    from google_auth_oauthlib.flow import InstalledAppFlow
    from types import SimpleNamespace
    from urllib.parse import urlsplit, parse_qs

    stored = {}
    path = tmp_path/"oauth.json"
    path.write_text(json.dumps({"installed": {"client_id": "test.apps.googleusercontent.com",
                                               "client_secret": "local-test"}}))
    def simulated_browser(flow, **kw):
        assert kw["host"] == "127.0.0.1" and kw["port"] == 0
        flow.redirect_uri = "http://127.0.0.1:9999"
        url = urlsplit(flow.authorization_url()[0])
        qs = parse_qs(url.query)
        assert url.hostname == "accounts.google.com"
        assert qs["code_challenge_method"] == ["S256"]
        assert cloud.DRIVE in qs["scope"][0] and cloud.MAIL in qs["scope"][0]
        return SimpleNamespace(token="example", refresh_token="test-only", granted_scopes=qs["scope"][0])
    monkeypatch.setattr(InstalledAppFlow, "run_local_server", simulated_browser)
    monkeypatch.setattr(cloud, "_identity", lambda *a: USER)
    monkeypatch.setattr(keyring, "set_password", lambda svc, key, val: stored.update({key:val}))
    assert cloud.sign_in(path, True) == USER
    assert json.loads(stored[USER.sub])["refresh_token"] == "test-only"


def test_mismatched_google_identity_before_upload(monkeypatch):
    import keyring
    from google.oauth2.credentials import Credentials
    record = {"client_id": "test", "client_secret": "test", "refresh_token": "test-only"}
    monkeypatch.setattr(keyring, "get_password", lambda *a: json.dumps(record))
    monkeypatch.setattr(Credentials, "refresh", lambda *a: None)
    monkeypatch.setattr(cloud, "_identity", lambda *a: cloud.Account("200", "other@example.org", True))
    with pytest.raises(cloud.CloudError, match="identity"):
        cloud.connect(USER)


def test_sql_in_background_tab_stops_exit_before_gmail(window, monkeypatch):
    window.cloud.configure(window.cloud.path, 15, True)
    editor = window.sql_tab.current_editor()
    editor.insertPlainText("SELECT 42")
    window.sql_tab.new_tab()
    window.tabs.setCurrentWidget(window.structure_tab)
    prompts = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: prompts.append(args[1]) or B.Cancel)
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted() and window.ctx.db.is_open and editor.document().isModified()
    assert len(prompts) == 1 and "SQL" in prompts[0] and not window.cloud.job


def test_pragma_edit_warns_on_exit(window, monkeypatch):
    editor = window.pragmas_tab._editors["foreign_keys"]
    editor.toggle()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: B.Cancel)
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted() and window.ctx.db.query_value("PRAGMA foreign_keys") == 1


def test_drive_failure_retries_only_while_enabled(window, monkeypatch):
    panel = window.cloud
    panel.configure(panel.path, 60, False)
    def fail(*args):
        raise cloud.CloudError("network")
    monkeypatch.setattr(cloud, "backup", fail)
    panel.tick()
    wait_job(panel)
    assert panel.timer.isActive() and panel.timer.interval() == 60000
    assert not panel.qs.value(panel.key(panel.path) + "/last")
    panel.configure(panel.path, 0, False)
    assert not panel.timer.isActive()


def test_desktop_client_setup_once(window, tmp_path, monkeypatch):
    import sys
    from PySide6.QtWidgets import QFileDialog
    panel = window.cloud
    panel.account = None
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path/"SQLiteWorkbench.exe"))
    assert panel.client_path() is None
    config = tmp_path/"developer.json"
    config.write_text(json.dumps({"installed": {"client_id": "test.apps.googleusercontent.com",
                                                 "client_secret": "test"}}))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(config), ""))
    monkeypatch.setattr(panel, "options", lambda: None)
    panel.setup_client()
    assert panel.client_path() == config
    assert panel.qs.value("cloud/client") == str(config)
    bundled = tmp_path/"oauth_client.json"
    config.rename(bundled)
    assert panel.client_path() == bundled
    calls = []
    monkeypatch.setattr(panel, "run", lambda func, callback: calls.append(func.args))
    panel.login(True)
    assert calls == [(bundled, True)]


def test_decline_exit_mail(window, monkeypatch):
    window.cloud.configure(window.cloud.path, 30, True)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: B.No)
    monkeypatch.setattr(cloud, "backup", lambda *a: pytest.fail("Unexpected upload"))
    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted() and not window.cloud.job


def test_automatic_backups_disabled_by_default(window, monkeypatch):
    window.cloud.account = None
    window.cloud.reset()
    assert not window.cloud.timer.isActive()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: pytest.fail("Unexpected prompt"))
    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted() and not window.cloud.job
