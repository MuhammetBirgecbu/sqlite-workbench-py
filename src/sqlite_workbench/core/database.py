"""The :class:`Database` class: one open SQLite file plus its pending transaction.

Like DB Browser for SQLite, every change is made inside a transaction that is
opened automatically. Nothing is stored on disk until :meth:`Database.commit`
("Write Changes") is called; :meth:`Database.rollback` ("Revert Changes")
throws the pending changes away.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlite_workbench.core.connection import SQLITE_CAPS, Capabilities
from sqlite_workbench.core.dialects import SQLITE_DIALECT, Dialect
from sqlite_workbench.core.encryption import (
    SQLITE_ERRORS,
    connect_sqlcipher,
    copy_encrypted,
    export_decrypted,
    export_encrypted,
    is_encrypted_file,
    is_wrong_passphrase,
    mask_sensitive_sql,
)
from sqlite_workbench.core.sqlutils import first_keyword, quote_literal, tokenize

if TYPE_CHECKING:
    from sqlite_workbench.core.schema import Schema

LogListener = Callable[[str, str], None]
"""Callback ``(sql, source)`` where source is :data:`SOURCE_APP` or :data:`SOURCE_USER`."""

SOURCE_APP = "app"
SOURCE_USER = "user"

# Statements that only read data and therefore never need a write transaction.
_READ_ONLY_KEYWORDS = {"SELECT", "EXPLAIN", "VALUES"}
# Statements that manage transactions themselves or cannot run inside one.
_TRANSACTION_KEYWORDS = {"BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE"}
_NO_TRANSACTION_KEYWORDS = {"VACUUM", "ATTACH", "DETACH"}
# PRAGMAs that take an argument in parentheses but only read information.
_INTROSPECTION_PRAGMAS = {
    "table_info", "table_xinfo", "table_list", "index_info", "index_xinfo", "index_list",
    "foreign_key_list", "foreign_key_check", "integrity_check", "quick_check",
}
# PRAGMAs that SQLite ignores or rejects while a transaction is open.
_NO_TRANSACTION_PRAGMAS = {"foreign_keys", "journal_mode", "synchronous", "page_size", "auto_vacuum"}


class DatabaseError(Exception):
    """Raised for problems the user should see (wraps ``sqlite3`` errors)."""


class NoDatabaseError(DatabaseError):
    """Raised when an operation needs an open database but none is open."""


class PendingChangesError(DatabaseError):
    """Raised when an operation needs all changes to be written (or reverted) first."""


class ReadOnlyError(DatabaseError):
    """Raised when trying to modify a database opened in read-only mode."""


class EncryptionRequiredError(DatabaseError):
    """Raised when opening an encrypted SQLCipher file without a passphrase."""


class InvalidPassphraseError(DatabaseError):
    """Raised when the supplied passphrase or SQLCipher compatibility version is wrong."""


def needs_transaction(sql: str) -> bool:
    """Return True if ``sql`` may modify the database and should run in a transaction."""
    keyword = first_keyword(sql)
    if keyword in _READ_ONLY_KEYWORDS or keyword in _TRANSACTION_KEYWORDS:
        return False
    if keyword in _NO_TRANSACTION_KEYWORDS:
        return False
    if keyword == "PRAGMA":
        # "PRAGMA x" reads, "PRAGMA x = y" writes. "PRAGMA x(y)" writes too,
        # except for introspection pragmas such as table_info(t).
        tokens = [t for t in tokenize(sql) if t.kind not in ("space", "comment")]
        if any(t.text == "=" for t in tokens):
            return True
        name = tokens[1].text.lower() if len(tokens) > 1 else ""
        if tokens[2:3] and tokens[2].text == "." and len(tokens) > 3:
            name = tokens[3].text.lower()  # schema.pragma_name
        return any(t.text == "(" for t in tokens) and name not in _INTROSPECTION_PRAGMAS
    if keyword == "WITH":
        words = {t.text.upper() for t in tokenize(sql) if t.kind == "word"}
        return bool(words & {"INSERT", "UPDATE", "DELETE", "REPLACE"})
    return True


def must_run_outside_transaction(sql: str) -> bool:
    """Return True for statements SQLite refuses (or ignores) inside a transaction."""
    keyword = first_keyword(sql)
    if keyword in _NO_TRANSACTION_KEYWORDS:
        return True
    if keyword == "PRAGMA":
        words = [t.text.lower() for t in tokenize(sql) if t.kind == "word"]
        return len(words) > 1 and words[1] in _NO_TRANSACTION_PRAGMAS and needs_transaction(sql)
    return False


class Database:
    """Wrapper around a ``sqlite3.Connection`` with explicit write/revert semantics."""

    def __init__(self) -> None:
        self._conn: Any = None
        self.path: Path | None = None
        self.read_only: bool = False
        self.is_encrypted: bool = False
        self.cipher_compat: int = 4
        self._passphrase: str | None = None
        self.dialect: Dialect = SQLITE_DIALECT
        self.capabilities: Capabilities = SQLITE_CAPS
        self._log_listeners: list[LogListener] = []
        self._change_listeners: list[Callable[[], None]] = []
        self._restore_foreign_keys = False

    # ------------------------------------------------------------------ opening
    @property
    def is_open(self) -> bool:
        """True while a database file is open."""
        return self._conn is not None

    @property
    def display_name(self) -> str:
        """Human-readable label for the open database (path, ``:memory:``, or empty)."""
        if not self.is_open:
            return ""
        return str(self.path) if self.path is not None else ":memory:"

    def load_schema(self) -> Schema:
        """Read all tables, views, indexes, and triggers of this SQLite database."""
        from sqlite_workbench.core.schema import load_schema

        return load_schema(self)

    @property
    def connection(self) -> sqlite3.Connection:
        """The underlying connection (raises :class:`NoDatabaseError` if closed)."""
        if self._conn is None:
            raise NoDatabaseError("No database is open.")
        return self._conn

    def open(
        self,
        path: str | Path,
        read_only: bool = False,
        *,
        passphrase: str | None = None,
        cipher_compat: int = 4,
    ) -> None:
        """Open an existing SQLite or SQLCipher file. The current one is closed only if this succeeds."""
        path = Path(path)
        if not path.exists():
            raise DatabaseError(f"File not found: {path}")
        encrypted = passphrase is not None
        if not encrypted and is_encrypted_file(path):
            raise EncryptionRequiredError(f"{path.name} is encrypted. Enter the passphrase to open it.")
        compat = 3 if cipher_compat == 3 else 4
        conn = None
        try:
            if encrypted:
                conn = connect_sqlcipher(path, passphrase, read_only=read_only, compat=compat)
            else:
                if read_only:
                    uri = path.resolve().as_uri() + "?mode=ro"
                    conn = sqlite3.connect(uri, uri=True, isolation_level=None)
                else:
                    conn = sqlite3.connect(str(path), isolation_level=None)
                # Reading the schema fails early if the file is not a SQLite database.
                conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except (*SQLITE_ERRORS, RuntimeError) as exc:
            if conn is not None:
                conn.close()
            if encrypted and is_wrong_passphrase(exc):
                raise InvalidPassphraseError(
                    f"Could not decrypt {path.name}. Check the passphrase and SQLCipher version."
                ) from exc
            raise DatabaseError(f"Could not open {path.name}: {exc}") from exc
        self.close()
        self._setup_connection(conn)
        self._conn, self.path, self.read_only = conn, path, read_only
        self.is_encrypted = encrypted
        self.cipher_compat = compat
        self._passphrase = passphrase
        self._notify_change()

    def create(self, path: str | Path) -> None:
        """Create a new, empty database file and open it."""
        path = Path(path)
        try:
            if path.exists() and self.path and path.samefile(self.path):
                raise DatabaseError("This file is open. Choose a different database name.")
            if path.exists():
                raise DatabaseError("This file already exists. Choose a new database name.")
            path.touch(exist_ok=False)
            conn = sqlite3.connect(str(path), isolation_level=None)
        except (OSError, sqlite3.Error) as exc:
            raise DatabaseError(f"Could not create {path}: {exc}") from exc
        self.close()
        self._setup_connection(conn)
        self._conn, self.path, self.read_only = conn, path, False
        self._notify_change()

    def backup(self, path: Path) -> None:
        """Back up a committed database without replacing existing files."""
        if self.has_unsaved_changes:
            raise PendingChangesError("Write or revert pending changes before making a backup.")
        try:
            path = Path(path)
            if self.is_encrypted:
                copy_encrypted(self.connection, path, self._passphrase, compat=self.cipher_compat)
            else:
                path.touch(exist_ok=False)
                target = sqlite3.connect(str(path))
                try:
                    self.connection.backup(target)
                finally:
                    target.close()
        except FileExistsError as exc:
            raise DatabaseError(f"{path.name} already exists. Choose a new file name.") from exc
        except (*SQLITE_ERRORS, OSError, RuntimeError) as exc:
            raise DatabaseError(str(exc)) from exc

    def encrypt_to(self, path: str | Path, passphrase: str, *, compat: int = 4) -> None:
        """Write an encrypted SQLCipher copy of this plain database file to ``path``."""
        if self.is_encrypted:
            raise DatabaseError("This database is already encrypted.")
        if self.path is None:
            raise DatabaseError("Save the database to a file before encrypting it.")
        if self.has_unsaved_changes:
            raise PendingChangesError("Write or revert pending changes before encrypting the database.")
        if not passphrase:
            raise DatabaseError("Passphrase cannot be empty.")
        self._export(export_encrypted, self.path, Path(path), passphrase, compat=compat)

    def decrypt_to(self, path: str | Path) -> None:
        """Write an unencrypted SQLite copy of this encrypted database to ``path``."""
        if not self.is_encrypted:
            raise DatabaseError("This database is not encrypted.")
        if self.has_unsaved_changes:
            raise PendingChangesError("Write or revert pending changes before decrypting the database.")
        self._export(export_decrypted, self.path, Path(path), self._passphrase, compat=self.cipher_compat)

    @staticmethod
    def _export(export: Callable[..., None], source: Path, target: Path, passphrase: str, *, compat: int) -> None:
        """Run an export that opens its own connection, so it may be called from any thread."""
        try:
            export(source, target, passphrase, compat=compat)
        except FileExistsError as exc:
            raise DatabaseError(f"{target.name} already exists. Choose a new file name.") from exc
        except (*SQLITE_ERRORS, OSError, RuntimeError) as exc:
            raise DatabaseError(str(exc)) from exc

    def rekey(self, new_passphrase: str) -> None:
        """Change the passphrase of the currently open encrypted database."""
        if not self.is_encrypted:
            raise DatabaseError("This database is not encrypted.")
        if self.read_only:
            raise ReadOnlyError("The database is opened read-only.")
        if self.has_unsaved_changes:
            raise PendingChangesError("Write or revert pending changes before changing the passphrase.")
        if not new_passphrase:
            raise DatabaseError("Passphrase cannot be empty.")
        self._log("PRAGMA rekey = '***'", SOURCE_APP)
        try:
            self.connection.execute(f"PRAGMA rekey = {quote_literal(new_passphrase)}")
        except SQLITE_ERRORS as exc:
            raise DatabaseError(str(exc)) from exc
        self._passphrase = new_passphrase
        self._notify_change()

    def open_memory(self) -> None:
        """Open an in-memory database (handy for tests and quick experiments)."""
        self.close()
        conn = sqlite3.connect(":memory:", isolation_level=None)
        self._setup_connection(conn)
        self._conn, self.path, self.read_only = conn, None, False
        self._notify_change()

    @staticmethod
    def _setup_connection(conn: sqlite3.Connection) -> None:
        """Apply the connection options we rely on everywhere."""
        conn.text_factory = _decode_text
        conn.execute("PRAGMA foreign_keys = ON")

    def close(self, discard_changes: bool = True) -> None:
        """Close the database. Pending changes are rolled back unless written first."""
        if self._conn is None:
            return
        if self._conn.in_transaction and discard_changes:
            self._conn.execute("ROLLBACK")
        self._conn.close()
        self._conn = None
        self.path = None
        self.read_only = False
        self.is_encrypted = False
        self.cipher_compat = 4
        self._passphrase = None
        self._restore_foreign_keys = False
        self._notify_change()

    # ------------------------------------------------------------- listeners
    def add_log_listener(self, listener: LogListener) -> None:
        """Register a callback that receives every executed SQL statement."""
        self._log_listeners.append(listener)

    def add_change_listener(self, listener: Callable[[], None]) -> None:
        """Register a callback called when the open file or the dirty state changes."""
        self._change_listeners.append(listener)

    def _log(self, sql: str, source: str) -> None:
        safe_sql = mask_sensitive_sql(sql)
        for listener in self._log_listeners:
            listener(safe_sql, source)

    def _notify_change(self) -> None:
        for listener in self._change_listeners:
            listener()

    # ----------------------------------------------------------- transactions
    @property
    def has_unsaved_changes(self) -> bool:
        """True while a transaction with possible changes is open."""
        return self._conn is not None and self._conn.in_transaction

    def begin(self) -> None:
        """Open a transaction if none is open yet."""
        if self.read_only:
            raise ReadOnlyError("The database is opened read-only.")
        if not self.connection.in_transaction:
            self._raw_execute("BEGIN", (), SOURCE_APP)
            self._notify_change()

    def commit(self) -> None:
        """Write all pending changes to disk ("Write Changes")."""
        if self.connection.in_transaction:
            self.validate_commit()
            self._raw_execute("COMMIT", (), SOURCE_APP)
        self._after_transaction()

    def rollback(self) -> None:
        """Discard all pending changes ("Revert Changes")."""
        if self.connection.in_transaction:
            self._raw_execute("ROLLBACK", (), SOURCE_APP)
        self._after_transaction()

    def validate_commit(self) -> None:
        if self._restore_foreign_keys and self.query("PRAGMA foreign_key_check"):
            raise DatabaseError("Foreign key violation. Correct it or revert the pending changes.")

    def _after_transaction(self) -> None:
        """Restore settings that had to be switched off for the transaction."""
        if self._restore_foreign_keys:
            self._raw_execute("PRAGMA foreign_keys = ON", (), SOURCE_APP)
            self._restore_foreign_keys = False
        self._notify_change()

    def disable_foreign_keys_until_commit(self) -> bool:
        """Switch foreign keys off until the next commit/rollback (needed to rebuild tables).

        Returns True if they were on. ``PRAGMA foreign_keys`` is ignored inside a
        transaction, so this raises :class:`PendingChangesError` when changes are pending.
        """
        if not self.query_value("PRAGMA foreign_keys"):
            return False
        if self.connection.in_transaction:
            raise PendingChangesError(
                "Foreign keys must be switched off for this operation, which is only "
                "possible after writing or reverting the pending changes."
            )
        self._raw_execute("PRAGMA foreign_keys = OFF", (), SOURCE_APP)
        self._restore_foreign_keys = True
        return True

    # -------------------------------------------------------------- execution
    def execute(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = (), source: str = SOURCE_APP
    ) -> sqlite3.Cursor:
        """Run one statement, opening a transaction first when it may change data."""
        conn = self.connection
        was_open = conn.in_transaction
        if must_run_outside_transaction(sql):
            if self.read_only and first_keyword(sql) != "PRAGMA":
                raise ReadOnlyError("The database is opened read-only.")
            if was_open:
                raise PendingChangesError("Write or revert your changes first.")
        elif needs_transaction(sql):
            self.begin()
        elif first_keyword(sql) in ("COMMIT", "END"):
            self.validate_commit()
        try:
            cursor = self._raw_execute(sql, params, source)
        except DatabaseError:
            if not was_open and conn.in_transaction:
                self.rollback()
            elif was_open and not conn.in_transaction:
                self._after_transaction()
            raise
        if was_open and not conn.in_transaction:
            self._after_transaction()
        elif not was_open and conn.in_transaction and first_keyword(sql) in ("BEGIN", "SAVEPOINT"):
            self._notify_change()
        return cursor

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]], source: str = SOURCE_APP) -> int:
        """Run one modifying statement for many parameter rows; returns the row count."""
        self.begin()
        self._log(sql, source)
        try:
            cursor = self.connection.executemany(sql, rows)
        except SQLITE_ERRORS as exc:
            raise DatabaseError(str(exc)) from exc
        return cursor.rowcount

    def _raw_execute(
        self, sql: str, params: Sequence[Any] | dict[str, Any], source: str
    ) -> sqlite3.Cursor:
        self._log(sql, source)
        try:
            return self.connection.execute(sql, params)
        except SQLITE_ERRORS as exc:
            raise DatabaseError(str(exc)) from exc

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        """Run a read-only query and return all rows."""
        return self.execute(sql, params).fetchall()

    def query_value(self, sql: str, params: Sequence[Any] = ()) -> Any:
        """Run a query and return the first column of the first row (or None)."""
        row = self.execute(sql, params).fetchone()
        return row[0] if row else None

    def savepoint(self, name: str) -> "Savepoint":
        """Return a context manager that rolls back to a savepoint if its block fails."""
        return Savepoint(self, name)

    @staticmethod
    def timed(func: Callable[[], Any]) -> tuple[Any, float]:
        """Call ``func`` and return ``(result, elapsed_milliseconds)``."""
        start = time.perf_counter()
        result = func()
        return result, (time.perf_counter() - start) * 1000.0


class Savepoint:
    """``with db.savepoint("x"):`` makes a group of statements all-or-nothing."""

    def __init__(self, db: Database, name: str) -> None:
        self.db = db
        self.name = name

    def __enter__(self) -> "Savepoint":
        self.owns_transaction = not self.db.has_unsaved_changes
        self.db.begin()
        self.db.execute(f"SAVEPOINT {self.name}")
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if not self.db.has_unsaved_changes:
            return
        if exc_type is not None and self.owns_transaction:
            self.db.rollback()
        elif exc_type is None:
            self.db.execute(f"RELEASE {self.name}")
        else:
            self.db.execute(f"ROLLBACK TO {self.name}")
            self.db.execute(f"RELEASE {self.name}")


def _decode_text(data: bytes) -> str:
    """Decode TEXT values, keeping invalid UTF-8 readable instead of failing."""
    return data.decode("utf-8", errors="replace")
