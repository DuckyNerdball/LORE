"""Where a reader's sync settings live.

Multi and self-host mode: the central database (`kosync_accounts`, Alembic
0017), the secret sealed with the master key exactly as an API key is
(lore.central.keys; `rotate-keys` re-seals these rows too). Local mode (one
reader, `lore ui`): `<data dir>/kosync.json`, readable by its owner only
(mode 600), as the local model's key is kept in ~/.config/lore/llm.env.

The secret is md5(password) for a standard KOSync server (all the protocol
ever sends; the password itself is not kept) and the password for
Calibre-Web Automated, whose HTTP Basic auth needs it.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from lore.kosync.client import AUTH_MODES, STANDARD, Account
from lore.kosync.hashing import BINARY, HASH_METHODS

SEAL_AS = "kosync"  # the associated data's provider part: lore/api_keys/kosync/<user>
LOCAL_FILE = "kosync.json"


@dataclass(frozen=True)
class Stored:
    account: Account
    last_sync_at: datetime | None = None
    last_error: str | None = None


class AccountStore(Protocol):
    def get(self, user_id: str) -> Stored | None: ...
    def save(self, user_id: str, account: Account) -> None: ...
    def delete(self, user_id: str) -> bool: ...
    def record(self, user_id: str, at: datetime, error: str | None) -> None: ...
    def users(self) -> list[str]: ...


def _valid(account: Account) -> Account:
    if account.mode not in AUTH_MODES:
        account = replace(account, mode=STANDARD)
    if account.hash_method not in HASH_METHODS:
        account = replace(account, hash_method=BINARY)
    return account


class CentralAccounts:
    def __init__(self, sessions, master) -> None:
        self._sessions, self._master = sessions, master

    def get(self, user_id: str) -> Stored | None:
        from lore.central.keys import KeyDecryptError, Sealed, unseal
        from lore.central.models import KosyncAccount

        with self._sessions() as db:
            row = db.get(KosyncAccount, user_id)
            if row is None:
                return None
            try:
                secret = unseal(self._master, user_id,
                                Sealed(row.ciphertext, row.nonce, row.key_version), SEAL_AS)
            except KeyDecryptError:
                secret = ""
            account = Account(row.base_url, row.username, row.auth_mode, row.hash_method, secret)
            return Stored(_valid(account), row.last_sync_at, row.last_error)

    def save(self, user_id: str, account: Account) -> None:
        from lore.central.keys import seal
        from lore.central.models import KosyncAccount

        account = _valid(account)
        sealed = seal(self._master, user_id, account.secret, SEAL_AS)
        with self._sessions() as db:
            row = db.get(KosyncAccount, user_id)
            if row is None:
                row = KosyncAccount(user_id=user_id)
                db.add(row)
            row.base_url, row.username = account.base_url, account.username
            row.auth_mode, row.hash_method = account.mode, account.hash_method
            row.ciphertext, row.nonce, row.key_version = sealed
            row.last_error = None
            row.updated_at = datetime.now(timezone.utc)
            db.commit()

    def delete(self, user_id: str) -> bool:
        from lore.central.models import KosyncAccount

        with self._sessions() as db:
            row = db.get(KosyncAccount, user_id)
            if row is None:
                return False
            db.delete(row)
            db.commit()
            return True

    def record(self, user_id: str, at: datetime, error: str | None) -> None:
        from lore.central.models import KosyncAccount

        with self._sessions() as db:
            row = db.get(KosyncAccount, user_id)
            if row is None:
                return
            if error is None:
                row.last_sync_at = at
            row.last_error = error[:500] if error else None
            db.commit()

    def users(self) -> list[str]:
        import sqlalchemy as sa

        from lore.central.models import KosyncAccount

        with self._sessions() as db:
            return list(db.scalars(sa.select(KosyncAccount.user_id)))


class LocalAccounts:
    """Local mode's one reader: a JSON file in the data directory, mode 600."""

    def __init__(self, data_dir: Path) -> None:
        self._path = Path(data_dir) / LOCAL_FILE

    def _read(self) -> dict | None:
        try:
            data = json.loads(self._path.read_text())
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.chmod(self._path, 0o600)

    def get(self, user_id: str) -> Stored | None:
        data = self._read()
        if not data or not data.get("base_url"):
            return None
        account = Account(str(data.get("base_url")), str(data.get("username") or ""),
                          str(data.get("mode") or STANDARD),
                          str(data.get("hash_method") or BINARY), str(data.get("secret") or ""))
        stamp = data.get("last_sync_at")
        try:
            at = datetime.fromisoformat(stamp) if stamp else None
        except ValueError:
            at = None
        return Stored(_valid(account), at, data.get("last_error") or None)

    def save(self, user_id: str, account: Account) -> None:
        account = _valid(account)
        old = self._read() or {}
        self._write({"base_url": account.base_url, "username": account.username,
                     "mode": account.mode, "hash_method": account.hash_method,
                     "secret": account.secret, "last_sync_at": old.get("last_sync_at"),
                     "last_error": None})

    def delete(self, user_id: str) -> bool:
        try:
            self._path.unlink()
            return True
        except FileNotFoundError:
            return False

    def record(self, user_id: str, at: datetime, error: str | None) -> None:
        data = self._read()
        if not data:
            return
        if error is None:
            data["last_sync_at"] = at.astimezone(timezone.utc).isoformat()
        data["last_error"] = error[:500] if error else None
        self._write(data)

    def users(self) -> list[str]:
        from lore.tenancy import LOCAL_USER_ID
        return [LOCAL_USER_ID] if self.get(LOCAL_USER_ID) is not None else []
