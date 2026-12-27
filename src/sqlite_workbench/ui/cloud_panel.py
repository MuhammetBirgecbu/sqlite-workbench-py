"""Account menu, per-file policy, timers and asynchronous cloud jobs."""
from __future__ import annotations

import json
import time
import sys
from dataclasses import asdict
from datetime import datetime
from functools import partial
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel, QMessageBox,
    QPushButton, QVBoxLayout,
)

from sqlite_workbench.core import cloud


def now():
    return datetime.now().astimezone()


class Job(QThread):
    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task
        self.result = self.error = None

    def run(self):
        try:
            self.result = self.task()
        except cloud.CloudError as exc:
            self.error = str(exc)
        except Exception as exc:
            # OAuth and HTTP exceptions may include credentials or private URLs.
            self.error = {"RefreshError": "identity", "OperationalError": "snapshot",
                          "DatabaseError": "snapshot", "FileExistsError": "exists",
                          "AccessDeniedError": "permissions", "WSGITimeoutError": "identity",
                          "BadZipFile": "snapshot"}.get(type(exc).__name__, "network")


class CloudPanel(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.qs = window.settings._qs
        self.opened = self.signed_in = now()
        self.started = time.monotonic()
        self.job = None
        self.closing = False
        self.exit_ready = False
        self.message = ""
        self.account = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.button = QPushButton()
        self.button.setObjectName("cloudAccount")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self.options)
        window.menuBar().setCornerWidget(self.button, Qt.Corner.TopRightCorner)
        try:
            data = json.loads(self.qs.value("cloud/account", "{}"))
            if data:
                self.account = cloud.Account(**data)
        except (TypeError, ValueError):
            pass
        self.reset()

    def t(self, tr, en):
        return tr if self.window.settings.language == "tr" else en

    @property
    def path(self):
        if self.window.ctx.db is not self.window.ctx.sqlite_db:
            return None
        path = self.window.ctx.db.path
        return Path(path).resolve() if path else None

    def key(self, path):
        return f"cloud/{self.account.sub}/{cloud.database_key(path)}"

    def policy(self, path):
        if not self.account or not path:
            return 0, False
        key = self.key(path)
        minutes = self.qs.value(key + "/drive", 0, type=int)
        mail = self.account.gmail and self.qs.value(key + "/mail", False, type=bool)
        return (minutes if minutes in cloud.INTERVALS else 0), mail

    def configure(self, path, minutes, mail):
        if minutes not in (0, *cloud.INTERVALS):
            raise ValueError("interval")
        key = self.key(path)
        self.qs.setValue(key + "/drive", minutes)
        self.qs.setValue(key + "/mail", mail and self.account.gmail)
        self.qs.sync()
        self.reset()

    def reset(self):
        self.timer.stop()
        minutes, _ = self.policy(self.path)
        if minutes and not self.closing:
            self.timer.start(minutes * 60000)
        self.refresh()

    def refresh(self):
        if self.job:
            self.button.setText(self.t("İşlem sürüyor…", "Working…"))
        elif self.account:
            self.button.setText(self.account.email[:22] + ("…" if len(self.account.email) > 22 else "") + " ▾")
        else:
            self.button.setText(self.t("Google ile giriş", "Sign in with Google"))
        self.button.setToolTip(self.message or (self.account.email if self.account else "Google"))
        self.button.adjustSize()
        self.button.updateGeometry()

    def status(self, text):
        self.message = text
        self.window.statusBar().showMessage(text, 12000)
        self.refresh()

    def error_text(self, code):
        messages = {
            "vault": ("Sistem anahtarlığına erişilemiyor.", "System keyring unavailable."),
            "config": ("Masaüstü OAuth istemci JSON dosyasını seçin.", "Choose a desktop OAuth client JSON."),
            "permissions": ("Google izinlerini ve etkin API’leri kontrol edin.", "Check Google permissions and enabled APIs."),
            "identity": ("Google oturumunu yeniden açın.", "Please sign in again."),
            "snapshot": ("SQLite yedeği doğrulanamadı.", "SQLite backup could not be verified."),
            "busy": ("Veritabanı başka bir işlem tarafından kilitli. Birazdan tekrar deneyin.",
                     "The database is locked by another operation. Try again shortly."),
            "shared": ("Paylaşılan Drive klasörüne veya dosyasına yükleme durduruldu.",
                       "Upload blocked because the Drive folder or file is shared."),
            "large": ("ZIP 17 MB sınırını aştı. Drive yedeğini kullanın.",
                      "ZIP exceeds 17 MB. Use Drive backup instead."),
            "exists": ("Yeni bir dosya adı seçin.", "Choose a new filename."),
        }
        return self.t(*messages.get(code, ("Bağlantıyı ve Google oturumunu kontrol edin.",
                                            "Check your connection and Google sign-in.")))

    def run(self, task, callback):
        if self.job:
            return
        self.job = Job(task, self)
        self.callback = callback
        self.job.finished.connect(self.finished)
        self.refresh()
        self.job.start()

    def finished(self):
        job, callback = self.job, self.callback
        self.job = self.callback = None
        job.deleteLater()
        self.refresh()
        callback(job.result, job.error)

    def options(self):
        t = self.t
        if self.job:
            self.status(t("İşlem tamamlanınca tekrar deneyin.", "Try again when the current task finishes."))
            return
        d = QDialog(self.window)
        d.setWindowTitle(t("Hesap ve yedekleme", "Account and backups"))
        d.setMinimumWidth(495)
        layout = QVBoxLayout(d)
        layout.setContentsMargins(24, 20, 24, 20)
        title = QLabel(t("Google hesabı", "Google account") if not self.account else
                       t("Yedekleme ayarları", "Backup settings"))
        font = title.font()
        font.setPointSize(15)
        font.setBold(True)
        title.setFont(font)
        layout.addWidget(title)
        layout.setSpacing(12)

        def label(text):
            item = QLabel(text)
            item.setTextFormat(Qt.TextFormat.PlainText)
            item.setWordWrap(True)
            item.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(item)

        def action(text, fn, primary=False):
            button = QPushButton(text)
            if primary:
                button.setObjectName("primary")
            button.clicked.connect(lambda: (d.reject(), fn()))
            layout.addWidget(button)

        path = self.path
        if not self.account:
            label(t("Bağlantı isteğe bağlıdır. Dosyalar yalnızca bu bilgisayardan kendi Google hesabınıza gider.",
                    "Optional. Backups go directly from this computer to your Google account."))
            if self.client_path():
                label(t("Drive yedekleri için Google hesabınızı seçin. Yedekleme, dosya için bir aralık seçtiğinizde başlar.",
                        "Choose a Google account for Drive. Uploads start after you set an interval for a file."))
                gmail = QCheckBox(t("Gmail gönderim iznini de iste", "Also request Gmail send permission"))
                layout.addWidget(gmail)
                action(t("Google ile giriş yap", "Sign in with Google"),
                       lambda: self.login(gmail.isChecked()), primary=True)
            else:
                label(t("Google Drive ve Gmail bağlantısı bu pakette henüz yapılandırılmadı. "
                        "Ekipte yalnızca geliştiricinin masaüstü OAuth istemcisini tanımlaması gerekiyor.",
                        "Google Drive and Gmail are not configured in this package yet. "
                        "Only the developer needs to configure the desktop OAuth client."))
                action(t("Geliştirici ayarı · JSON seç", "Developer setup · Select JSON"),
                       self.setup_client, primary=True)
                action(t("Google istemci ayarlarını aç", "Open Google client settings"),
                       lambda: QDesktopServices.openUrl(QUrl("https://console.cloud.google.com/auth/clients")))
        else:
            label(self.account.email)
            label(t("Oturum başlangıcı · ", "Session started · ") + self.signed_in.strftime("%H:%M:%S"))
            if self.message:
                label(self.message)
            if path:
                label(str(path))
                minutes, mail = self.policy(path)
                label(t("Drive yedekleme aralığı", "Drive backup interval"))
                interval = QComboBox()
                for n, tr, en in [(0, "Kapalı", "Off"), (15, "15 dakika", "15 minutes"),
                                  (30, "30 dakika", "30 minutes"), (60, "1 saat", "1 hour")]:
                    interval.addItem(t(tr, en), n)
                interval.setCurrentIndex(interval.findData(minutes))
                layout.addWidget(interval)
                gmail = QCheckBox(t("Çıkışta kendime Gmail yedeği ve süre özeti gönder",
                                    "Email myself a backup and session summary on exit"))
                gmail.setChecked(mail)
                gmail.setEnabled(self.account.gmail)
                layout.addWidget(gmail)
                label(t("Yalnızca bu dosya açıkken kaydedilmiş veriler ZIP olarak yedeklenir. "
                        "Drive son kopyayı günceller. Gmail her çıkışta onay ister.",
                        "Only committed data in this open file is backed up as ZIP. "
                        "Drive updates the latest copy. Gmail asks before sending on exit."))
                key = self.key(path)
                last = self.qs.value(key + "/last", "")
                if last:
                    label(t("Son Drive yedeği · ", "Last Drive backup · ") + last)
                action(t("Şimdi Drive’a yedekle", "Back up to Drive now"), lambda: self.tick(manual=True))
                file_id = self.qs.value(key + "/file", "")
                if file_id:
                    action(t("Yedeği yeni dosyaya indir", "Restore into a new file"),
                           lambda: self.restore(file_id))
            else:
                label(t("Yedeklemek için yerel bir SQLite dosyası açın.", "Open a local SQLite file for backups."))
            if not self.account.gmail:
                action(t("Gmail izniyle yeniden bağlan", "Reconnect with Gmail permission"), lambda: self.login(True))
            action(t("Drive’ı aç", "Open Drive"),
                   lambda: QDesktopServices.openUrl(QUrl("https://drive.google.com/drive/my-drive")))
            action(t("Bu bilgisayarda oturumu kapat", "Sign out on this computer"), self.logout)
        save = bool(self.account and path)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
                                   if save else QDialogButtonBox.StandardButton.Close)
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        layout.addWidget(buttons)
        accepted = d.exec()
        d.deleteLater()
        if accepted and save:
            self.configure(path, interval.currentData(), gmail.isChecked())
            self.status(t("Yedekleme ayarları kaydedildi.", "Backup settings saved."))

    def client_path(self):
        # Read only from the application directory or an explicitly configured path.
        base = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                else Path(__file__).resolve().parents[3])
        bundled = base / "oauth_client.json"
        if bundled.is_file():
            return bundled
        configured = self.qs.value("cloud/client", "")
        if configured and Path(configured).is_absolute() and Path(configured).is_file():
            return Path(configured)
        return None

    def setup_client(self):
        filename, _ = QFileDialog.getOpenFileName(self.window, "Google OAuth", "", "JSON (*.json)")
        if not filename:
            return
        try:
            cloud.parse_client(Path(filename))
        except cloud.CloudError as exc:
            QMessageBox.warning(self.window, "Google", self.error_text(str(exc)))
            return
        self.qs.setValue("cloud/client", str(Path(filename).resolve()))
        self.options()

    def login(self, gmail):
        client = self.client_path()
        if not client:
            self.setup_client()
            return
        self.run(partial(cloud.sign_in, client, gmail), self.signed)

    def signed(self, account, error):
        if error:
            QMessageBox.warning(self.window, "Google", self.error_text(error))
            return
        if self.account and self.account.sub != account.sub:
            # A permission upgrade must not silently switch users.
            try:
                cloud.forget(account)
            except cloud.CloudError:
                pass
            QMessageBox.warning(self.window, "Google", self.t("Önce oturumu kapatın.", "Sign out before switching accounts."))
            return
        if self.account is None:
            self.signed_in = now()
        self.account = account
        self.qs.setValue("cloud/account", json.dumps(asdict(account)))
        self.message = ""
        self.reset()
        self.options()

    def logout(self):
        try:
            cloud.forget(self.account)
        except cloud.CloudError as exc:
            QMessageBox.warning(self.window, "Google", self.error_text(str(exc)))
            return
        self.account = None
        self.message = ""
        self.qs.remove("cloud/account")
        self.reset()

    def restore(self, file_id):
        filename = "restored.db"
        while True:
            # An existing file is never replaced, so Windows must not offer to do that.
            filename, _ = QFileDialog.getSaveFileName(self.window, "SQLite Workbench", filename, "SQLite (*.db)",
                                                      options=QFileDialog.Option.DontConfirmOverwrite)
            if not filename or not Path(filename).exists():
                break
            QMessageBox.warning(self.window, "Drive", self.error_text("exists"))
        if filename:
            def done(_, error):
                if error:
                    QMessageBox.warning(self.window, "Drive", self.error_text(error))
                else:
                    self.status(self.t("Yedek indirildi · ", "Restored · ") + filename)
            self.run(partial(cloud.download, self.account, file_id, Path(filename)), done)

    def tick(self, manual=False):
        path = self.path
        minutes, _ = self.policy(path)
        if self.closing or not (path and self.account and (manual or minutes)):
            return
        if self.job or (not manual and QApplication.activeModalWidget() is not None) or self.window.ctx.db.has_unsaved_changes:
            if minutes:
                self.timer.start(60000)
            self.status(self.t("Yedek bekliyor. Önce işlemi tamamlayın ve değişiklikleri kaydedin.",
                               "Backup deferred. Finish the current task and save pending changes."))
            return
        key = self.key(path)

        def done(file_id, error):
            if error:
                self.status(self.t("Drive yedeği başarısız. ", "Drive backup failed. ") + self.error_text(error))
                if manual:
                    QMessageBox.warning(self.window, "Drive", self.message)
                if self.path == path and self.policy(path)[0]:
                    self.timer.start(60000)
                return
            stamp = now().isoformat(sep=" ", timespec="seconds")
            self.qs.setValue(key + "/last", stamp)
            self.qs.setValue(key + "/file", file_id)
            if self.path == path:
                self.reset()
            self.status(self.t("Drive yedeği hazır · ", "Drive backup ready · ") + path.name)

        self.timer.stop()
        sq = self.window.ctx.sqlite_db
        if sq.is_encrypted:
            task = partial(cloud.backup, self.account, path, passphrase=sq._passphrase, cipher_compat=sq.cipher_compat)
        else:
            task = partial(cloud.backup, self.account, path)
        self.run(task, done)

    def confirm_exit(self):
        """Called only after the local editors and transactions have been resolved."""
        path = self.path
        if not self.policy(path)[1]:
            return True
        summary = cloud.Session(self.opened, self.signed_in, now(), int(time.monotonic() - self.started),
                                self.window.settings.language)
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self.window, "Gmail",
            self.t("ZIP yedeği ve aşağıdaki özet kendi adresinize gönderilsin mi?",
                   "Send the ZIP backup and this summary to your own address?") +
            "\n\n" + self.account.email + "\n" + summary.summary(path.name),
            buttons.Yes | buttons.No | buttons.Cancel, buttons.Cancel)
        if answer == buttons.No:
            return True
        if answer != buttons.Yes:
            return False
        # "Discard" was chosen just before. The open transaction may lock the file for the
        # backup, and its rows must not survive if sending fails and the app stays open.
        if self.window.ctx.db.has_unsaved_changes and not self.window.discard_changes():
            return False
        self.closing = True
        self.timer.stop()
        self.window.setEnabled(False)
        self.status(self.t("Gmail yedeği gönderiliyor…", "Sending Gmail backup…"))
        sq = self.window.ctx.sqlite_db
        if sq.is_encrypted:
            task = partial(cloud.backup, self.account, path, summary, passphrase=sq._passphrase, cipher_compat=sq.cipher_compat)
        else:
            task = partial(cloud.backup, self.account, path, summary)
        self.run(task, self.sent)
        return False

    def sent(self, _, error):
        self.window.setEnabled(True)
        self.closing = False
        if error:
            self.reset()
            self.status(self.t("Gmail teslimi doğrulanamadı.", "Gmail delivery not confirmed."))
            QMessageBox.warning(self.window, "Gmail", self.message + "\n" + self.error_text(error) +
                                self.t("\nUygulama açık kaldı. Tekrar göndermeden önce Gönderilenler’i kontrol edin.",
                                       "\nThe app stayed open. Check Sent before retrying."))
            return
        self.exit_ready = True
        self.window.close()
