"""Google desktop OAuth and account-bound SQLite backups. No Qt dependency."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import time
import zipfile
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse

from sqlite_workbench.core.encryption import (
    SQLITE_ERRORS,
    connect_sqlcipher,
    copy_encrypted,
    is_busy,
    is_encrypted_file,
)

SERVICE = "SQLiteWorkbench.Google"
DRIVE = "https://www.googleapis.com/auth/drive.file"
MAIL = "https://www.googleapis.com/auth/gmail.send"
TOKEN = "https://oauth2.googleapis.com/token"
FILES = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
TIMEOUT = (7, 35)
INTERVALS = (15, 30, 60)
# Leave room for MIME encoding before sending through the Gmail API.
MAIL_LIMIT = 17 * 1024 * 1024
# Seconds a snapshot may take in total, and how long it waits for a locked database.
SNAPSHOT_LIMIT = 120
LOCK_WAIT = 20
SQLITE_OK, SQLITE_DONE = 0, 101  # sqlite3 exports these names only from Python 3.11


class CloudError(Exception):
    """Safe error code. Never expose tokens, OAuth responses or file contents."""


@dataclass(frozen=True)
class Account:
    sub: str
    email: str
    gmail: bool


@dataclass(frozen=True)
class Session:
    opened: datetime
    signed_in: datetime
    ended: datetime
    seconds: int
    language: str = "tr"

    def summary(self, filename: str) -> str:
        labels = (("Veritabanı", "Uygulama açılışı", "Oturum başlangıcı", "Kapanış isteği",
                   "Uygulamanın açık kaldığı süre") if self.language == "tr" else
                  ("Database", "App opened", "Session started", "Exit requested", "App open for"))
        hrs, remainder = divmod(max(self.seconds, 0), 3600)
        minutes, seconds = divmod(remainder, 60)
        values = [filename, *(dt.isoformat(sep=" ", timespec="seconds")
                             for dt in (self.opened, self.signed_in, self.ended)),
                  f"{hrs:02}:{minutes:02}:{seconds:02}"]
        return "\n".join(f"{k}: {v}" for k, v in zip(labels, values))


def database_key(path: Path) -> str:
    return hashlib.sha256(os.fsencode(os.path.normcase(str(path.resolve())))).hexdigest()


@contextmanager
def snapshot(path: Path, *, passphrase: str | None = None, cipher_compat: int = 4):
    """Read committed pages (including WAL) via a separate, read-only connection.

    With a ``passphrase`` the pages are copied from one encrypted file to another
    with the same key, so plaintext is never written to disk.
    """
    with TemporaryDirectory(prefix="workbench-") as tmp:
        target = Path(tmp) / "snapshot.db"
        started = last_copied = time.monotonic()

        def progress(status, remaining, total):
            # A locked source reports SQLITE_BUSY with remaining=0 and is retried forever,
            # so only SQLITE_DONE means that nothing is left to do.
            nonlocal last_copied
            if status == SQLITE_DONE:
                return
            now = time.monotonic()
            if status == SQLITE_OK:
                last_copied = now
            elif now - last_copied > LOCK_WAIT:
                raise CloudError("busy")
            if now - started > SNAPSHOT_LIMIT:
                raise CloudError("snapshot")

        if passphrase is None:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True,
                                         timeout=1)) as source, closing(sqlite3.connect(target)) as dest:
                source.backup(dest, pages=512, progress=progress)
                if dest.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                    raise CloudError("snapshot")
        else:
            try:
                source = connect_sqlcipher(path, passphrase, read_only=True, compat=cipher_compat)
            except SQLITE_ERRORS as exc:
                raise CloudError("busy" if is_busy(exc) else "snapshot") from exc
            with closing(source):
                copy_encrypted(source, target, passphrase, compat=cipher_compat, progress=progress)
        archive = Path(tmp) / "backup.zip"
        with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=3) as output:
            output.write(target, path.name)
        yield archive


def parse_client(path: Path) -> dict:
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))["installed"]
        client_id, secret = config["client_id"], config["client_secret"]
        if not isinstance(client_id, str) or not client_id.endswith(".apps.googleusercontent.com"):
            raise ValueError
        if not isinstance(secret, str) or not secret:
            raise ValueError
    except (ValueError, KeyError, TypeError, OSError):
        raise CloudError("config") from None
    # Don't trust endpoints in imported JSON.
    return {"installed": {"client_id": client_id, "client_secret": secret,
                          "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                          "token_uri": TOKEN}}


def _identity(http, token: str, gmail: bool) -> Account:
    response = http.get("https://openidconnect.googleapis.com/v1/userinfo",
                        headers={"Authorization": "Bearer " + token}, timeout=TIMEOUT,
                        allow_redirects=False)
    response.raise_for_status()
    data = response.json()
    if (not isinstance(data.get("sub"), str) or not data["sub"].isdigit()
            or not data.get("email") or data.get("email_verified") is not True):
        raise CloudError("identity")
    return Account(data["sub"], data["email"], gmail)


def sign_in(path: Path, gmail: bool) -> Account:
    import keyring
    import requests
    from google_auth_oauthlib.flow import InstalledAppFlow

    config = parse_client(path)
    scopes = ["openid", "https://www.googleapis.com/auth/userinfo.email", DRIVE]
    if gmail:
        scopes.append(MAIL)
    flow = InstalledAppFlow.from_client_config(config, scopes=scopes, autogenerate_code_verifier=True)
    credentials = flow.run_local_server(
        host="127.0.0.1", port=0, timeout_seconds=150, prompt="consent select_account",
        authorization_prompt_message=None, success_message="SQLite Workbench - Return to the app.")
    granted = credentials.granted_scopes
    if isinstance(granted, str):
        granted = granted.split()
    if not credentials.refresh_token or (granted is not None and not set(scopes) <= set(granted)):
        raise CloudError("permissions")
    account = _identity(requests, credentials.token, gmail)
    client = config["installed"]
    record = dict(client_id=client["client_id"], client_secret=client["client_secret"],
                  refresh_token=credentials.refresh_token)
    try:
        keyring.set_password(SERVICE, account.sub, json.dumps(record))
    except Exception:
        raise CloudError("vault") from None
    return account


def forget(account: Account):
    import keyring
    try:
        if keyring.get_password(SERVICE, account.sub):
            keyring.delete_password(SERVICE, account.sub)
    except Exception:
        raise CloudError("vault") from None


def connect(account: Account):
    import keyring
    import requests
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request

    try:
        record = json.loads(keyring.get_password(SERVICE, account.sub) or "{}")
    except Exception:
        raise CloudError("vault") from None
    if not record.get("refresh_token"):
        raise CloudError("identity")
    creds = Credentials(None, refresh_token=record["refresh_token"], token_uri=TOKEN,
                        client_id=record["client_id"], client_secret=record["client_secret"])
    request = Request()
    creds.refresh(lambda **kw: request(**{**kw, "timeout": 20}))
    if _identity(requests, creds.token, account.gmail) != account:
        raise CloudError("identity")
    http = requests.Session()
    http.headers.update({"Authorization": "Bearer " + creds.token})
    return http


def _response(response):
    if response.status_code in (401, 403):
        raise CloudError("permissions")
    if not 200 <= response.status_code < 300:
        raise CloudError("network")
    return response.json()


def _find(http, key, parent):
    query = (f"trashed=false and '{parent}' in parents and 'me' in owners and "
             f"appProperties has {{ key='workbench' and value='{key}' }}")
    data = _response(http.get(FILES, params={"q": query, "fields": "files(id,shared,mimeType)"},
                              timeout=TIMEOUT, allow_redirects=False))
    items = data.get("files", [])
    if not items:
        return None
    if items[0].get("shared"):
        raise CloudError("shared")
    return items[0]["id"]


def upload(http, path: Path, archive: Path) -> str:
    """Update this database's private ZIP, keeping Drive's normal version history."""
    folder = _find(http, "folder", "root")
    if not folder:
        folder = _response(http.post(FILES, json={
            "name": "SQLite Workbench", "mimeType": "application/vnd.google-apps.folder",
            "appProperties": {"workbench": "folder"}}, timeout=TIMEOUT,
            allow_redirects=False))["id"]
    key = database_key(path)
    existing = _find(http, key, folder)
    metadata = {"name": path.name + ".zip", "appProperties": {"workbench": key}}
    if not existing:
        metadata["parents"] = [folder]
    start = http.request("PATCH" if existing else "POST",
                         UPLOAD + ("/" + existing if existing else ""),
                         params={"uploadType": "resumable"}, json=metadata,
                         headers={"X-Upload-Content-Type": "application/zip",
                                  "X-Upload-Content-Length": str(archive.stat().st_size)},
                         timeout=TIMEOUT, allow_redirects=False)
    if start.status_code != 200:
        raise CloudError("permissions" if start.status_code in (401, 403) else "network")
    uri = start.headers.get("Location", "")
    if urlparse(uri).scheme != "https" or urlparse(uri).netloc != "www.googleapis.com":
        raise CloudError("network")
    with archive.open("rb") as stream:
        result = _response(http.put(uri, data=stream, headers={"Content-Type": "application/zip"},
                                    timeout=(7, 90), allow_redirects=False))
    return result["id"]


def send_mail(http, account: Account, path: Path, archive: Path, session: Session):
    if not account.gmail:
        raise CloudError("permissions")
    if archive.stat().st_size > MAIL_LIMIT:
        raise CloudError("large")
    message = EmailMessage(policy=SMTP)
    message["To"] = message["From"] = account.email
    message["Subject"] = "SQLite Workbench | " + path.name + " | " + session.ended.strftime("%Y-%m-%d %H:%M")
    message.set_content(session.summary(path.name))
    message.add_attachment(archive.read_bytes(), maintype="application", subtype="zip",
                           filename=path.name + ".zip")
    encoded = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    result = _response(http.post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                                 json={"raw": encoded}, timeout=TIMEOUT, allow_redirects=False))
    return result["id"]


def backup(
    account: Account,
    path: Path,
    session: Session | None = None,
    *,
    passphrase: str | None = None,
    cipher_compat: int = 4,
):
    with snapshot(path, passphrase=passphrase, cipher_compat=cipher_compat) as archive, connect(account) as http:
        if session:
            return send_mail(http, account, path, archive, session)
        return upload(http, path, archive)


def download(account: Account, file_id: str, destination: Path):
    """Restore to a new file only. Never extract an untrusted ZIP path."""
    if not file_id.replace("-", "").replace("_", "").isalnum():
        raise CloudError("snapshot")
    if destination.exists():
        raise FileExistsError(destination)
    with connect(account) as http, TemporaryDirectory() as tmp:
        archive = Path(tmp) / "backup.zip"
        with http.get(FILES + "/" + file_id, params={"alt": "media"}, stream=True,
                      timeout=TIMEOUT, allow_redirects=False) as response:
            if response.status_code != 200:
                raise CloudError("network")
            with archive.open("xb") as output:
                for chunk in response.iter_content(1024 * 1024):
                    output.write(chunk)
        with zipfile.ZipFile(archive) as z:
            if len(z.infolist()) != 1:
                raise CloudError("snapshot")
            db = Path(tmp) / "restored.db"
            with z.open(z.infolist()[0]) as source, db.open("xb") as output:
                header = source.read(16)
                is_plain = header == b"SQLite format 3\x00"
                output.write(header)
                shutil.copyfileobj(source, output)
        if is_plain:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                if conn.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                    raise CloudError("snapshot")
        elif not is_encrypted_file(db):
            raise CloudError("snapshot")
        with db.open("rb") as source, destination.open("xb") as output:
            shutil.copyfileobj(source, output)
