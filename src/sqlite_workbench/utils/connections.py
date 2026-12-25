"""Saved remote database connection profiles with secure keyring password storage."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from typing import Any, Protocol
from uuid import uuid4

from PySide6.QtCore import QSettings

from sqlite_workbench.core.drivers import DEFAULT_PORTS, ConnectParams

KEYRING_SERVICE = "SQLiteWorkbench"
PROFILES_KEY = "connections/profiles"


class PasswordStore(Protocol):
    """Minimal credential-store interface (implemented by OS keyring or test fakes)."""

    def get_password(self, profile_id: str) -> str | None: ...

    def set_password(self, profile_id: str, password: str) -> bool: ...

    def delete_password(self, profile_id: str) -> None: ...


class KeyringPasswordStore:
    """Stores passwords in the OS credential vault via ``keyring``.

    Never falls back to plaintext files: if no usable backend exists or an error
    occurs, ``set_password`` returns ``False`` so the UI can prompt per session.
    """

    def __init__(self, service: str = KEYRING_SERVICE) -> None:
        self.service = service

    def get_password(self, profile_id: str) -> str | None:
        try:
            import keyring
            from keyring.errors import KeyringError

            return keyring.get_password(self.service, profile_id)
        except (ImportError, KeyringError, RuntimeError):
            return None

    def set_password(self, profile_id: str, password: str) -> bool:
        try:
            import keyring
            from keyring.errors import KeyringError

            keyring.set_password(self.service, profile_id, password)
            return True
        except (ImportError, KeyringError, RuntimeError):
            return False

    def delete_password(self, profile_id: str) -> None:
        try:
            import keyring
            from keyring.errors import KeyringError, PasswordDeleteError

            keyring.delete_password(self.service, profile_id)
        except (ImportError, KeyringError, PasswordDeleteError, RuntimeError):
            pass


@dataclass
class ConnectionProfile:
    """Non-secret metadata for a saved remote database connection."""

    name: str
    kind: str  # "postgresql" | "mysql" | "mariadb"
    host: str = "localhost"
    port: int = 5432
    database: str = ""
    user: str = ""
    ssl_mode: str = "prefer"
    read_only: bool = True
    schema: str | None = None
    save_password: bool = True
    color: str | None = None
    id: str = field(default_factory=lambda: uuid4().hex)

    def to_dict(self) -> dict[str, Any]:
        """Serialize profile metadata (guaranteed to never contain a password)."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConnectionProfile:
        """Deserialize a profile dictionary safely."""
        kind = str(data.get("kind", "postgresql")).lower()
        default_port = DEFAULT_PORTS.get(kind, 5432)
        return cls(
            id=str(data.get("id") or uuid4().hex),
            name=str(data.get("name", "")),
            kind=kind,
            host=str(data.get("host", "localhost")),
            port=int(data.get("port") or default_port),
            database=str(data.get("database", "")),
            user=str(data.get("user", "")),
            ssl_mode=str(data.get("ssl_mode", "prefer")),
            read_only=bool(data.get("read_only", True)),
            schema=data.get("schema") or None,
            save_password=bool(data.get("save_password", True)),
            color=data.get("color") or None,
        )

    def to_connect_params(self, password: str = "", connect_timeout: int = 10) -> ConnectParams:
        """Build :class:`ConnectParams` from this profile and a runtime password."""
        return ConnectParams(
            kind=self.kind,
            host=self.host,
            port=self.port,
            database=self.database,
            user=self.user,
            password=password,
            ssl_mode=self.ssl_mode,
            connect_timeout=connect_timeout,
            read_only=self.read_only,
            schema=self.schema if self.kind == "postgresql" else None,
        )


class ConnectionStore:
    """Persists :class:`ConnectionProfile` metadata in ``QSettings`` and secrets in a vault."""

    def __init__(
        self,
        settings: QSettings | None = None,
        passwords: PasswordStore | None = None,
    ) -> None:
        self._qs = settings or QSettings()
        self._passwords: PasswordStore = passwords or KeyringPasswordStore()

    def list(self) -> list[ConnectionProfile]:
        raw = self._qs.value(PROFILES_KEY, "")
        if not raw:
            return []
        try:
            items = json.loads(str(raw))
        except (TypeError, ValueError):
            return []
        if not isinstance(items, list):
            return []
        return [ConnectionProfile.from_dict(item) for item in items if isinstance(item, dict)]

    def get(self, profile_id: str) -> ConnectionProfile | None:
        for profile in self.list():
            if profile.id == profile_id:
                return profile
        return None

    def _write_all(self, profiles: list[ConnectionProfile]) -> None:
        payload = [p.to_dict() for p in profiles]
        self._qs.setValue(PROFILES_KEY, json.dumps(payload, ensure_ascii=False))
        self._qs.sync()

    def save(self, profile: ConnectionProfile, password: str | None = None) -> bool:
        """Insert or update ``profile``.

        Returns ``True`` if the password state was persisted cleanly, or ``False``
        if saving the password was requested but the credential vault rejected it.
        """
        profiles = self.list()
        for idx, existing in enumerate(profiles):
            if existing.id == profile.id:
                profiles[idx] = profile
                break
        else:
            profiles.append(profile)
        self._write_all(profiles)

        if not profile.save_password:
            self._passwords.delete_password(profile.id)
            return True
        if password is not None:
            return self._passwords.set_password(profile.id, password)
        return True

    def delete(self, profile_id: str) -> None:
        profiles = [p for p in self.list() if p.id != profile_id]
        self._write_all(profiles)
        self._passwords.delete_password(profile_id)

    def get_password(self, profile_id: str) -> str | None:
        return self._passwords.get_password(profile_id)
