"""SQLCipher encryption helpers (no Qt dependency).

Supports opening, encrypting, rekeying, decrypting, and safely masking
``PRAGMA key`` / ``PRAGMA rekey`` statements in SQL logs. Compatible with
DB Browser for SQLite (SQLCipher 4 and SQLCipher 3).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from sqlite_workbench.core.sqlutils import quote_literal

SQLITE_HEADER = b"SQLite format 3\x00"
KEYRING_SERVICE = "SQLiteWorkbench.SQLCipher"

_PRAGMA_KEY_RE = re.compile(
    r"(\bPRAGMA\s+(?:[A-Za-z_][A-Za-z0-9_]*\.)?(?:re)?key\s*=\s*)(?:'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|[^\s;]+)",
    re.IGNORECASE,
)


def is_encrypted_file(path: Path) -> bool:
    """Return True if ``path`` is non-empty and does not start with the plain SQLite header."""
    try:
        if not path.exists() or path.stat().st_size == 0:
            return False
        with path.open("rb") as handle:
            return handle.read(len(SQLITE_HEADER)) != SQLITE_HEADER
    except OSError:
        return False


def mask_sensitive_sql(sql: str) -> str:
    """Replace literal passphrases in ``PRAGMA key`` / ``PRAGMA rekey`` with ``'***'``."""
    return _PRAGMA_KEY_RE.sub(r"\1'***'", sql)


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


def _import_sqlcipher() -> Any:
    try:
        from sqlcipher3 import dbapi2 as sqlcipher
    except ImportError as exc:
        raise RuntimeError("sqlcipher3 is not installed. Run: pip install sqlcipher3>=0.7.0") from exc
    return sqlcipher


def connect_sqlcipher(
    path: Path,
    passphrase: str,
    *,
    read_only: bool = False,
    compat: int = 4,
) -> Any:
    """Open an encrypted SQLCipher database and verify the passphrase immediately."""
    sqlcipher = _import_sqlcipher()
    if read_only:
        uri = path.resolve().as_uri() + "?mode=ro"
        conn = sqlcipher.connect(uri, uri=True, isolation_level=None)
    else:
        conn = sqlcipher.connect(str(path), isolation_level=None)
    try:
        conn.execute(f"PRAGMA key = {quote_literal(passphrase)}")
        if compat == 3:
            conn.execute("PRAGMA cipher_compatibility = 3")
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except Exception:
        conn.close()
        raise
    return conn


def export_encrypted(
    source_conn: Any,
    target_path: Path,
    passphrase: str,
    *,
    compat: int = 4,
    is_source_encrypted: bool = False,
    source_path: Path | None = None,
    source_passphrase: str | None = None,
    source_compat: int = 4,
) -> None:
    """Export a database to a brand-new encrypted SQLCipher file (never overwrites)."""
    if not passphrase:
        raise ValueError("Passphrase cannot be empty.")
    target_path = Path(target_path)
    target_path.touch(exist_ok=False)
    sqlcipher = _import_sqlcipher()
    try:
        if is_source_encrypted:
            conn = source_conn
            own_conn = False
        elif source_path is not None:
            conn = sqlcipher.connect(source_path.resolve().as_uri() + "?mode=ro", uri=True, isolation_level=None)
            own_conn = True
        else:
            raise ValueError("A source database file path is required to encrypt.")

        try:
            conn.execute(f"ATTACH DATABASE {quote_literal(str(target_path))} AS encrypted KEY {quote_literal(passphrase)}")
            try:
                if compat == 3:
                    conn.execute("PRAGMA encrypted.cipher_compatibility = 3")
                conn.execute("SELECT sqlcipher_export('encrypted')")
            finally:
                conn.execute("DETACH DATABASE encrypted")
        finally:
            if own_conn:
                conn.close()

        # Verify the resulting file opens cleanly with the requested passphrase.
        check = connect_sqlcipher(target_path, passphrase, read_only=True, compat=compat)
        try:
            if check.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                raise RuntimeError("Encrypted backup failed integrity check.")
        finally:
            check.close()
    except Exception:
        try:
            if target_path.exists():
                target_path.unlink()
        except OSError:
            pass
        raise


def export_decrypted(source_conn: Any, target_path: Path) -> None:
    """Export an open encrypted SQLCipher database to a brand-new plain SQLite file."""
    target_path = Path(target_path)
    target_path.touch(exist_ok=False)
    try:
        source_conn.execute(f"ATTACH DATABASE {quote_literal(str(target_path))} AS plaintext KEY ''")
        try:
            source_conn.execute("SELECT sqlcipher_export('plaintext')")
        finally:
            source_conn.execute("DETACH DATABASE plaintext")
    except Exception:
        try:
            if target_path.exists():
                target_path.unlink()
        except OSError:
            pass
        raise
