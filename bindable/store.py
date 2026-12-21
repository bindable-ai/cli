"""What the tool keeps on this machine.

Secrets (the session, each agent's private key, an agent credential) go to
the operating system's keyring through the ``keyring`` library. Where no
keyring is available they go to ``~/.bindable/secrets.json``, readable by
this user only (0600, in a folder at 0700). Nothing secret is ever printed.

Progress that is not secret (which agent is current, a registration waiting
for acceptance) goes to ``~/.bindable/state.json``, also 0600.

Everything is kept per Bindable address, so a Staging session never meets a
Production one. ``BINDABLE_HOME`` moves the folder; ``BINDABLE_KEYRING=off``
uses the file even where a keyring exists.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
from typing import Any

SERVICE = "bindable"


def home() -> Path:
    return Path(os.environ.get("BINDABLE_HOME") or Path.home() / ".bindable")


def _write_private(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    temporary = path.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, sort_keys=True)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class Store:
    def __init__(self, api: str) -> None:
        self.api = api.rstrip("/")
        self._keyring: Any = _usable_keyring()

    @property
    def where(self) -> str:
        """Where secrets are kept, said to the person."""
        if self._keyring is not None:
            return "the system keyring"
        return str(home() / "secrets.json")

    @property
    def keyring_name(self) -> str | None:
        """The keyring in use, by its class name, or None for the file."""
        return type(self._keyring).__name__ if self._keyring is not None else None

    def keyring_works(self) -> bool:
        """Read one item that does not exist, through the keyring API only."""
        if self._keyring is None:
            return False
        try:
            self._keyring.get_password(SERVICE, self._name("doctor check"))
        except Exception:
            return False
        return True

    def _name(self, name: str) -> str:
        return f"{self.api} {name}"

    def get_secret(self, name: str) -> str | None:
        if self._keyring is not None:
            value = self._keyring.get_password(SERVICE, self._name(name))
            return str(value) if value is not None else None
        value = _read(home() / "secrets.json").get(self._name(name))
        return value if isinstance(value, str) else None

    def set_secret(self, name: str, value: str) -> None:
        if self._keyring is not None:
            self._keyring.set_password(SERVICE, self._name(name), value)
            return
        path = home() / "secrets.json"
        data = _read(path)
        data[self._name(name)] = value
        _write_private(path, data)

    def delete_secret(self, name: str) -> None:
        if self._keyring is not None:
            with contextlib.suppress(Exception):  # nothing to delete is fine
                self._keyring.delete_password(SERVICE, self._name(name))
            return
        path = home() / "secrets.json"
        data = _read(path)
        if data.pop(self._name(name), None) is not None:
            _write_private(path, data)

    def state(self) -> dict[str, Any]:
        value = _read(home() / "state.json").get(self.api)
        return value if isinstance(value, dict) else {}

    def save_state(self, state: dict[str, Any]) -> None:
        path = home() / "state.json"
        data = _read(path)
        data[self.api] = state
        _write_private(path, data)


def _usable_keyring() -> Any:
    if os.environ.get("BINDABLE_KEYRING", "").lower() in ("off", "0", "no", "file"):
        return None
    try:
        import keyring
        from keyring.backends import fail
    except Exception:
        return None
    try:
        backend = keyring.get_keyring()
    except Exception:
        return None
    if isinstance(backend, fail.Keyring) or getattr(backend, "priority", 0) <= 0:
        return None
    return backend
