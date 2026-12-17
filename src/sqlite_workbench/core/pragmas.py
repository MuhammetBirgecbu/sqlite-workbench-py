"""Read and change the PRAGMA settings shown in the Edit Pragmas tab."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlite_workbench.core.database import Database, DatabaseError, PendingChangesError


@dataclass(frozen=True)
class PragmaSpec:
    """Describes one editable PRAGMA.

    ``kind`` is ``"bool"``, ``"int"`` or ``"choice"``. For choices, ``choices``
    lists the accepted values; SQLite reports some of them as numbers, which
    ``number_names`` maps back to the readable name.
    """

    name: str
    label: str
    kind: str
    description: str
    choices: tuple[str, ...] = ()
    number_names: tuple[str, ...] = ()
    outside_transaction: bool = False
    read_only: bool = False


PRAGMAS: tuple[PragmaSpec, ...] = (
    PragmaSpec("foreign_keys", "Foreign Keys", "bool",
               "Enforce FOREIGN KEY constraints.", outside_transaction=True),
    PragmaSpec("journal_mode", "Journal Mode", "choice",
               "How the rollback journal is kept.",
               choices=("DELETE", "TRUNCATE", "PERSIST", "MEMORY", "WAL", "OFF"),
               outside_transaction=True),
    PragmaSpec("synchronous", "Synchronous", "choice",
               "How often SQLite waits for data to reach the disk.",
               choices=("OFF", "NORMAL", "FULL", "EXTRA"),
               number_names=("OFF", "NORMAL", "FULL", "EXTRA"), outside_transaction=True),
    PragmaSpec("auto_vacuum", "Auto Vacuum", "choice",
               "Reclaim free pages automatically (takes effect after VACUUM).",
               choices=("NONE", "FULL", "INCREMENTAL"),
               number_names=("NONE", "FULL", "INCREMENTAL"), outside_transaction=True),
    PragmaSpec("user_version", "User Version", "int",
               "A free integer the application can use as a schema version."),
    PragmaSpec("application_id", "Application ID", "int",
               "Integer identifying the file format of the application."),
    PragmaSpec("page_size", "Page Size", "choice",
               "Database page size in bytes (takes effect after VACUUM).",
               choices=("512", "1024", "2048", "4096", "8192", "16384", "32768", "65536"),
               outside_transaction=True),
    PragmaSpec("cache_size", "Cache Size", "int",
               "Pages kept in memory (negative values mean KiB)."),
    PragmaSpec("temp_store", "Temp Store", "choice",
               "Where temporary tables and indexes are stored.",
               choices=("DEFAULT", "FILE", "MEMORY"), number_names=("DEFAULT", "FILE", "MEMORY")),
    PragmaSpec("locking_mode", "Locking Mode", "choice",
               "NORMAL releases locks after each transaction, EXCLUSIVE keeps them.",
               choices=("NORMAL", "EXCLUSIVE")),
    PragmaSpec("secure_delete", "Secure Delete", "bool",
               "Overwrite deleted content with zeros."),
    PragmaSpec("recursive_triggers", "Recursive Triggers", "bool",
               "Allow triggers to fire other triggers recursively."),
    PragmaSpec("case_sensitive_like", "Case Sensitive Like", "bool",
               "Make the LIKE operator case sensitive (cannot be read back)."),
    PragmaSpec("ignore_check_constraints", "Ignore Check Constraints", "bool",
               "Do not enforce CHECK constraints."),
    PragmaSpec("busy_timeout", "Busy Timeout", "int",
               "Milliseconds to wait when the database is locked."),
    PragmaSpec("encoding", "Text Encoding", "choice", "Text encoding of the database file.",
               choices=("UTF-8", "UTF-16le", "UTF-16be"), read_only=True),
    PragmaSpec("page_count", "Page Count", "int", "Total number of pages.", read_only=True),
    PragmaSpec("freelist_count", "Free Pages", "int", "Unused pages in the file.", read_only=True),
)

PRAGMA_BY_NAME = {spec.name: spec for spec in PRAGMAS}


def _display_value(spec: PragmaSpec, raw: Any) -> Any:
    """Convert the value SQLite returns into the value shown in the editor."""
    if raw is None:
        return None
    if spec.kind == "bool":
        return bool(raw)
    if spec.kind == "int":
        return int(raw)
    if spec.number_names and isinstance(raw, int) and 0 <= raw < len(spec.number_names):
        return spec.number_names[raw]
    return str(raw).upper() if spec.name != "encoding" else str(raw)


def read_pragma(db: Database, name: str) -> Any:
    """Read one PRAGMA value (converted for display). Unknown values give None."""
    spec = PRAGMA_BY_NAME[name]
    try:
        raw = db.query_value(f"PRAGMA {name}")
    except DatabaseError:
        return None
    return _display_value(spec, raw)


def read_all(db: Database) -> dict[str, Any]:
    """Read every PRAGMA listed in :data:`PRAGMAS`."""
    return {spec.name: read_pragma(db, spec.name) for spec in PRAGMAS}


def write_pragma(db: Database, name: str, value: Any) -> None:
    """Change a PRAGMA after validating the value against its spec."""
    spec = PRAGMA_BY_NAME.get(name)
    if spec is None:
        raise ValueError(f"Unknown pragma: {name}")
    if spec.read_only:
        raise ValueError(f"PRAGMA {name} is read-only.")
    if spec.kind == "bool":
        sql_value = "1" if value in (True, 1, "1", "ON", "on", "true", "True") else "0"
    elif spec.kind == "int":
        sql_value = str(int(value))
    else:
        sql_value = str(value).upper()
        if sql_value not in [c.upper() for c in spec.choices]:
            raise ValueError(f"{value!r} is not a valid value for PRAGMA {name}.")
    if spec.outside_transaction and db.has_unsaved_changes:
        raise PendingChangesError(
            f"PRAGMA {name} can only be changed when there are no pending changes. "
            "Write or revert your changes first."
        )
    # Database.execute knows which PRAGMAs must not be wrapped in a transaction.
    db.execute(f"PRAGMA {name} = {sql_value}")
