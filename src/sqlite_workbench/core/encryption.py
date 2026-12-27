"""SQLCipher encryption helpers (no Qt dependency).

Supports opening, encrypting, rekeying, decrypting, and safely masking
``PRAGMA key`` / ``PRAGMA rekey`` statements in SQL logs. Compatible with
DB Browser for SQLite (SQLCipher 4 and SQLCipher 3).
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from sqlite_workbench.core.sqlutils import quote_literal, tokenize

try:
    from sqlcipher3 import dbapi2 as _sqlcipher
except ImportError:  # plain SQLite files must keep working without it
    _sqlcipher = None

# sqlcipher3 has its own exception classes, which do not derive from sqlite3.Error.
SQLITE_ERRORS: tuple[type[Exception], ...] = (
    (sqlite3.Error,) if _sqlcipher is None else (sqlite3.Error, _sqlcipher.Error))
SQLITE_HEADER = b"SQLite format 3\x00"
KEYRING_SERVICE = "SQLiteWorkbench.SQLCipher"
_SMALLEST_PAGE = 1024  # SQLCipher 3; SQLCipher 4 uses 4096
_BUSY, _LOCKED, _NOT_A_DATABASE = 5, 6, 26
_KEY_PRAGMAS = {"KEY", "REKEY", "HEXKEY", "HEXREKEY", "TEXTKEY", "TEXTREKEY"}


def is_encrypted_file(path: Path) -> bool:
    """Return True if ``path`` can be a SQLCipher file: whole pages without the SQLite header."""
    try:
        size = path.stat().st_size
        if size == 0 or size % _SMALLEST_PAGE:
            return False
        with path.open("rb") as handle:
            return handle.read(len(SQLITE_HEADER)) != SQLITE_HEADER
    except OSError:
        return False


def is_wrong_passphrase(exc: BaseException) -> bool:
    """SQLCipher reports a wrong key as "file is not a database"; a locked file is not one."""
    return getattr(exc, "sqlite_errorcode", None) == _NOT_A_DATABASE


def is_busy(exc: BaseException) -> bool:
    """Return True if another program holds a lock on the file."""
    return (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF in (_BUSY, _LOCKED)


def mask_sensitive_sql(sql: str) -> str:
    """Replace passphrases in ``PRAGMA key``-like and ``ATTACH ... KEY`` statements with ``'***'``."""
    if "key" not in sql.lower():
        return sql
    result: list[str] = []
    statement = ""  # first keyword of the current statement
    previous = ""
    secret = masked = False
    for token in tokenize(sql, keep_comments=True):
        text = token.text
        if token.kind == "symbol" and text == ";":
            statement = previous = ""
            secret = masked = False
        elif token.kind in ("space", "comment"):
            pass
        elif secret:
            if not (token.kind == "symbol" and text in "=()"):
                text, masked = "" if masked else "'***'", True
        else:
            word = text.strip("\"`[]'").upper()
            if not statement:
                statement = word
            elif statement == "PRAGMA" and word in _KEY_PRAGMAS and previous in ("PRAGMA", "."):
                secret = True
            elif statement == "ATTACH" and token.kind == "word" and word == "KEY":
                secret = True
            previous = word
        result.append(text)
    return "".join(result)


def _passphrase_key(path: Path) -> str:
    return hashlib.sha256(os.fsencode(os.path.normcase(str(path.resolve())))).hexdigest()


def get_saved_passphrase(path: Path) -> tuple[str, int] | None:
    """Load ``(passphrase, compat)`` for ``path`` from the OS keyring, if stored."""
    try:
        import keyring
        from keyring.errors import KeyringError

        raw = keyring.get_password(KEYRING_SERVICE, _passphrase_key(path))
        if not raw:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("passphrase"), str):
            return None
        compat = 3 if int(data.get("compat", 4)) == 3 else 4
        return data["passphrase"], compat
    except (ImportError, KeyringError, RuntimeError, ValueError, TypeError):
        return None


def save_passphrase(path: Path, passphrase: str, compat: int = 4) -> bool:
    """Store ``(passphrase, compat)`` in the OS keyring; never writes plaintext files."""
    try:
        import keyring
        from keyring.errors import KeyringError

        payload = json.dumps({"passphrase": passphrase, "compat": 3 if compat == 3 else 4})
        keyring.set_password(KEYRING_SERVICE, _passphrase_key(path), payload)
        return True
    except (ImportError, KeyringError, RuntimeError):
        return False


def forget_passphrase(path: Path) -> None:
    """Remove any saved passphrase for ``path`` from the OS keyring."""
    try:
        import keyring
        from keyring.errors import KeyringError, PasswordDeleteError

        keyring.delete_password(KEYRING_SERVICE, _passphrase_key(path))
    except (ImportError, KeyringError, PasswordDeleteError, RuntimeError):
        pass


def _connect(target: str, **options: Any) -> Any:
    if _sqlcipher is None:
        raise RuntimeError("sqlcipher3 is not installed. Run: pip install sqlcipher3>=0.7.0")
    conn = _sqlcipher.connect(target, isolation_level=None, **options)
    conn.execute("PRAGMA cipher_log_level = NONE")  # a wrong passphrase is not worth a console dump
    return conn


def _unlock(conn: Any, passphrase: str, compat: int) -> None:
    conn.execute(f"PRAGMA key = {quote_literal(passphrase)}")
    if compat == 3:
        conn.execute("PRAGMA cipher_compatibility = 3")


def connect_sqlcipher(
    path: Path,
    passphrase: str,
    *,
    read_only: bool = False,
    compat: int = 4,
) -> Any:
    """Open an encrypted SQLCipher database and verify the passphrase immediately."""
    if read_only:
        conn = _connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    else:
        conn = _connect(str(path))
    try:
        _unlock(conn, passphrase, compat)
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except Exception:
        conn.close()
        raise
    return conn


def _new_file(target: Path, write: Callable[[], None], check: Callable[[], Any]) -> None:
    """Create ``target`` with ``write`` and test it. Never overwrites; removes a failed copy."""
    target.touch(exist_ok=False)
    try:
        write()
        with closing(check()) as conn:
            if conn.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                raise RuntimeError("The new copy failed its integrity check.")
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def copy_encrypted(
    source: Any,
    target: Path,
    passphrase: str,
    *,
    compat: int = 4,
    progress: Callable[[int, int, int], None] | None = None,
) -> None:
    """Copy an open encrypted database page by page: the same content, key and settings."""

    def write() -> None:
        with closing(_connect(str(target))) as copy:
            _unlock(copy, passphrase, compat)
            source.backup(copy, pages=512, progress=progress)

    _new_file(target, write, lambda: connect_sqlcipher(target, passphrase, read_only=True, compat=compat))


def _export(source: Any, target: Path, passphrase: str, compat: int = 4) -> None:
    """Copy every object into ``target``; an empty passphrase makes it a plain SQLite file."""
    source.execute(f"ATTACH DATABASE {quote_literal(str(target))} AS exported KEY {quote_literal(passphrase)}")
    try:
        if passphrase and compat == 3:
            source.execute("PRAGMA exported.cipher_compatibility = 3")
        source.execute("SELECT sqlcipher_export('exported')")
        # sqlcipher_export() leaves these at 0, but programs store their schema version here.
        for name in ("user_version", "application_id"):
            value = source.execute(f"PRAGMA main.{name}").fetchone()[0]
            source.execute(f"PRAGMA exported.{name} = {int(value)}")
    finally:
        source.execute("DETACH DATABASE exported")


def export_encrypted(source_path: Path, target: Path, passphrase: str, *, compat: int = 4) -> None:
    """Write an encrypted copy of the plain SQLite file ``source_path``."""

    def write() -> None:
        with closing(_connect(source_path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
            _export(source, target, passphrase, compat)

    _new_file(target, write, lambda: connect_sqlcipher(target, passphrase, read_only=True, compat=compat))


def export_decrypted(source_path: Path, target: Path, passphrase: str, *, compat: int = 4) -> None:
    """Write a plain SQLite copy of the encrypted file ``source_path``."""

    def write() -> None:
        with closing(connect_sqlcipher(source_path, passphrase, read_only=True, compat=compat)) as source:
            _export(source, target, "")

    _new_file(target, write, lambda: sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True))
