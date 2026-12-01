"""Sync for a user: their settings, the right address guard, and one pass.

Shared by the web app (Test connection, Sync now, the sync before a
question, local mode's background loop) and `lore worker` (the periodic
sync in multi and self-host mode).
"""
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from pathlib import Path

import httpx

from lore.kosync.accounts import AccountStore, Stored
from lore.kosync.client import TIMEOUT_S, Account, KosyncClient, SyncError
from lore.kosync.guard import AddressRefused, AnyAddress, PublicOnly
from lore.kosync.links import LINKED, UNCHECKED
from lore.kosync.sync import Report, sync_library

log = logging.getLogger(__name__)

# How often the worker (or `lore ui`) syncs every reader's library.
SYNC_EVERY_S = 600.0
# Sync now: at most once in this many seconds per reader.
SYNC_NOW_EVERY_S = 10.0
# Before a question: one short request per linked book in scope, all of it
# within this budget; a book checked this recently is not asked again.
ASK_TIMEOUT_S = 1.5
ASK_BUDGET_S = 2.5
ASK_FRESH_S = 30.0


ENV_TRUST_SELF_SIGNED = "LORE_KOSYNC_TRUST_SELF_SIGNED"


def guard_for(multi: bool, selfhost: bool, resolve=None, env=None) -> AnyAddress | PublicOnly:
    """The hosted site (multi mode, not self-host) reaches public https
    servers only; self-host and local mode reach any address, and accept a
    self-signed certificate when LORE_KOSYNC_TRUST_SELF_SIGNED is set (never
    on the hosted site)."""
    if multi and not selfhost:
        return PublicOnly(resolve)
    value = (os.environ if env is None else env).get(ENV_TRUST_SELF_SIGNED, "")
    return AnyAddress(trust_self_signed=value.strip().lower() in ("1", "true", "yes", "on"))


class KosyncService:
    def __init__(self, store: AccountStore, guard: AnyAddress | PublicOnly, *,
                 transport: httpx.BaseTransport | None = None,
                 now: Callable[[], datetime] | None = None) -> None:
        self.store, self.guard = store, guard
        self._transport = transport
        self._now = now or (lambda: datetime.now(timezone.utc))

    @property
    def hosted(self) -> bool:
        return bool(getattr(self.guard, "hosted", False))

    def now(self) -> datetime:
        return self._now()

    def client(self, account: Account, timeout: float = TIMEOUT_S) -> KosyncClient:
        """Raises SyncError (address_refused) for an address the guard refuses."""
        try:
            return KosyncClient(account, guard=self.guard, transport=self._transport,
                                timeout=timeout)
        except AddressRefused as exc:
            raise SyncError("address_refused", str(exc)) from None

    def test(self, account: Account) -> None:
        with self.client(account) as client:
            client.check_auth()

    def sync(self, user_id: str, sqlite_path: Path, *, book_ids: Iterable[str] | None = None,
             statuses: Iterable[str] | None = None, timeout: float = TIMEOUT_S,
             budget: float | None = None, fresh_for: float | None = None,
             stored: Stored | None = None) -> Report | None:
        """One pass for the user; None when they have no sync set up. The
        account's last sync (or its error, in plain words) is recorded."""
        stored = stored or self.store.get(user_id)
        if stored is None:
            return None
        deadline = time.monotonic() + budget if budget is not None else None
        try:
            with self.client(stored.account, timeout=timeout) as client:
                if book_ids is None:
                    # A full pass (Sync now, the 10-minute pass) signs in first:
                    # a server that answers 400 or 404 for a book it lacks
                    # (Kavita, #42) would otherwise turn a wrong address into
                    # "not found" for every book instead of an error.
                    client.check_auth()
                report = sync_library(sqlite_path, stored.account, client, now=self._now,
                                      book_ids=book_ids, statuses=statuses,
                                      deadline=deadline, fresh_for=fresh_for)
        except SyncError as exc:
            report = Report(error=exc.message, error_code=exc.code, complete=False)
        if report.error is not None:
            self.store.record(user_id, self._now(), report.error)
        elif report.complete:
            self.store.record(user_id, self._now(), None)
        return report

    def before_question(self, user_id: str, sqlite_path: Path,
                        book_ids: Iterable[str] | None) -> Report | None:
        """The cheap sync before an answer: linked (or not yet checked) books
        in scope only, short timeouts, a hard budget. Never raises."""
        try:
            return self.sync(user_id, sqlite_path, book_ids=book_ids,
                             statuses=(LINKED, UNCHECKED), timeout=ASK_TIMEOUT_S,
                             budget=ASK_BUDGET_S, fresh_for=ASK_FRESH_S)
        except Exception:  # noqa: BLE001 - the answer goes on with the position it has
            log.exception("syncing reading progress before a question failed")
            return None

    def sync_everyone(self, library_of: Callable[[str], Path]) -> int:
        """The periodic pass: every user with sync set up. The count synced."""
        done = 0
        for user_id in self.store.users():
            try:
                path = library_of(user_id)
                if not path.exists():
                    continue
                self.sync(user_id, path)
                done += 1
            except Exception:  # noqa: BLE001 - one reader's failure never stops the rest
                log.exception("syncing reading progress failed for a user")
        return done
