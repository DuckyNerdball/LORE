"""Reading progress sync from KOReader (lore.kosync): the Settings routes.

- GET /api/kosync: the reader's settings (never the password or its MD5:
  only `has_password`), when the last sync ran and how it went, and every
  book's link status (linked, not found on the server, can't be linked).
- PUT /api/kosync {base_url, username, password?, mode, hash_method}: save
  them. Without a password the saved one is kept (same mode only). Standard
  mode keeps md5(password) only; CWA mode (HTTP Basic auth) the password.
  On the hosted site the address must be https:// on the public internet
  (lore.kosync.guard).
- DELETE /api/kosync: forget them; positions already synced stay.
- POST /api/kosync/test {base_url?, username?, password?, mode?}: one GET
  /users/auth; {ok: true} or {ok: false, message} in plain words.
- POST /api/kosync/sync: Sync now, over every book; the state as GET, with
  the books it moved (`moved`) and the pass's error in plain words
  (`sync_error`; never `error`, which the web client reads as a refusal).

Pull only: nothing here ever writes progress to the server.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from lore.config import LoreConfig
from lore.db.sqlite import open_db
from lore.kosync import links as link_store
from lore.kosync.client import AUTH_MODES, STANDARD, Account, SyncError, auth_key
from lore.kosync.guard import AddressRefused
from lore.kosync.hashing import BINARY, HASH_METHODS
from lore.kosync.service import SYNC_NOW_EVERY_S, KosyncService

NO_STORE = {"Cache-Control": "no-store"}


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status,
                        headers=NO_STORE)


def _iso(moment) -> str | None:
    return moment.isoformat() if moment is not None else None


def book_statuses(conn, configured: bool) -> dict[str, dict]:
    """book id -> its sync line for the Library and the progress list; {} when
    sync is not set up."""
    if not configured:
        return {}
    link_store.ensure_hashed(conn)
    return {b: {"status": l.status, "percentage": l.percentage, "device": l.device,
                "checked_at": l.checked_at, "synced_at": l.applied_at}
            for b, l in link_store.links(conn).items()}


def state(service: KosyncService, owner: str, cfg: LoreConfig) -> dict:
    stored = service.store.get(owner)
    conn = open_db(cfg.sqlite_path)
    try:
        statuses = book_statuses(conn, stored is not None)
        rows = conn.execute("SELECT b.id, b.title, w.name FROM books b LEFT JOIN worlds w"
                            " ON w.id = b.world_id ORDER BY b.created_at, b.rowid").fetchall()
    finally:
        conn.close()
    books = [{"id": r[0], "title": r[1], "world": r[2],
              **(statuses.get(r[0]) or {"status": link_store.UNCHECKED})} for r in rows]
    settings = None
    if stored is not None:
        a = stored.account
        settings = {"base_url": a.base_url, "username": a.username, "mode": a.mode,
                    "hash_method": a.hash_method, "has_password": bool(a.secret)}
    return {"configured": stored is not None, "hosted": service.hosted, "settings": settings,
            "last_sync_at": _iso(stored.last_sync_at) if stored else None,
            "last_error": stored.last_error if stored else None,
            "books": books if stored is not None else []}


def _text(raw: dict, name: str, limit: int) -> str | None:
    value = raw.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(name)
    return value.strip()


def _account_from(raw: dict, saved: Account | None) -> Account | JSONResponse:
    """The account a body describes, the saved one filling what it leaves out."""
    try:
        base_url = _text(raw, "base_url", 512)
        username = _text(raw, "username", 255)
        mode = _text(raw, "mode", 16)
        method = _text(raw, "hash_method", 16)
        password = raw.get("password")
        if password is not None and (not isinstance(password, str) or len(password) > 1024):
            raise ValueError("password")
    except ValueError:
        return _error(400, "bad_request", "One of the fields could not be read.")
    base_url = base_url if base_url is not None else (saved.base_url if saved else "")
    username = username if username is not None else (saved.username if saved else "")
    mode = mode or (saved.mode if saved else STANDARD)
    method = method or (saved.hash_method if saved else BINARY)
    if mode not in AUTH_MODES:
        return _error(400, "bad_request", "Choose how the server signs you in.")
    if method not in HASH_METHODS:
        return _error(400, "bad_request", "Choose how books are matched.")
    if not base_url:
        return _error(400, "bad_request", "Type your sync server's address.")
    if not username:
        return _error(400, "bad_request", "Type your sync server user name.")
    if password:
        secret = auth_key(password) if mode == STANDARD else password
    elif saved is not None and saved.mode == mode and saved.secret:
        secret = saved.secret
    else:
        return _error(400, "bad_request", "Type your sync server password.")
    return Account(base_url.rstrip("/"), username, mode, method, secret)


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    return body if isinstance(body, dict) else {}


def build_kosync_router(service_of: Callable[[], KosyncService],
                        owner_of: Callable[[Request], str],
                        config_of: Callable[[Request], LoreConfig]) -> APIRouter:
    router = APIRouter()
    busy: dict[str, threading.Lock] = {}
    busy_guard = threading.Lock()
    last_run: dict[str, float] = {}  # owner -> when their last Sync now ended (monotonic)

    def lock_for(owner: str) -> threading.Lock:
        with busy_guard:
            return busy.setdefault(owner, threading.Lock())

    @router.get("/api/kosync")
    def get_kosync(request: Request):
        return JSONResponse(state(service_of(), owner_of(request), config_of(request)),
                            headers=NO_STORE)

    @router.put("/api/kosync")
    async def put_kosync(request: Request):
        raw = await _json(request)
        service, owner, cfg = service_of(), owner_of(request), config_of(request)
        old = service.store.get(owner)
        account = _account_from(raw, old.account if old else None)
        if isinstance(account, JSONResponse):
            return account
        try:
            service.guard.check_base(account.base_url)
        except AddressRefused as exc:
            return _error(400, "address_refused", str(exc))
        service.store.save(owner, account)
        if old is None or (old.account.base_url, old.account.username, old.account.mode,
                           old.account.hash_method) != (account.base_url, account.username,
                                                        account.mode, account.hash_method):
            conn = open_db(cfg.sqlite_path)
            try:
                link_store.forget_statuses(conn)  # another server: ask afresh
            finally:
                conn.close()
        return JSONResponse(state(service, owner, cfg), headers=NO_STORE)

    @router.delete("/api/kosync")
    def delete_kosync(request: Request):
        service, owner, cfg = service_of(), owner_of(request), config_of(request)
        service.store.delete(owner)
        conn = open_db(cfg.sqlite_path)
        try:
            link_store.forget_statuses(conn)
        finally:
            conn.close()
        return JSONResponse(state(service, owner, cfg), headers=NO_STORE)

    @router.post("/api/kosync/test")
    async def test_kosync(request: Request):
        raw = await _json(request)
        service, owner = service_of(), owner_of(request)
        old = service.store.get(owner)
        account = _account_from(raw, old.account if old else None)
        if isinstance(account, JSONResponse):
            return account
        try:
            service.test(account)
        except SyncError as exc:
            return JSONResponse({"ok": False, "message": exc.message}, headers=NO_STORE)
        return JSONResponse({"ok": True}, headers=NO_STORE)

    @router.post("/api/kosync/sync")
    def sync_now(request: Request):
        service, owner, cfg = service_of(), owner_of(request), config_of(request)
        if service.store.get(owner) is None:
            return _error(409, "not_configured", "Set up your sync server first.")
        lock = lock_for(owner)
        if not lock.acquire(blocking=False):
            return _error(409, "busy", "A sync is already running.")
        try:
            if time.monotonic() - last_run.get(owner, -SYNC_NOW_EVERY_S) < SYNC_NOW_EVERY_S:
                return _error(429, "rate_limited", "LORE just synced. Try again in a few seconds.")
            report = service.sync(owner, cfg.sqlite_path)
            last_run[owner] = time.monotonic()
        finally:
            lock.release()
        out = state(service, owner, cfg)
        out["moved"] = [{"id": m.book_id, "title": m.title, "state": m.state,
                         "chapter": m.chapter} for m in (report.moved if report else [])]
        out["sync_error"] = report.error if report else None
        return JSONResponse(out, headers=NO_STORE)

    return router
