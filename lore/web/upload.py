"""POST /api/books/upload: a book uploaded in the browser (release step 5).

The body is untrusted, so the order matters:

1. Who is asking (401 signed out; CSRF is the app-wide guard). One upload at a
   time per user (409 busy; also while one of the library's books is being
   deleted, lore.library_lock). In multi mode: at most `per_hour` attempts
   (429 rate_limited), `per_day` successful uploads in 24 hours (429
   daily_limit) and `max_books` books in the library (409 too_many_books). On
   the hosted site reading is free of a key, so it is also bounded: an account
   without one holds `max_books_no_key` books, and any account
   `max_library_bytes` of stored files (413 library_full, checked again once
   the file's size is known). All but that before a byte is read.
2. The multipart body is parsed AS IT STREAMS (python-multipart, no spooling
   to /tmp): exactly a `file` part and an optional `world` part, nothing
   else. The file goes to `<library>/inbox/.upload-<random>.part`, a name the
   server makes, never one built from the upload; the bytes are counted
   (`max_file_bytes`, 413 too_large) and hashed as they pass. lore.web.limits
   counts the whole body too, and refuses a Content-Length over the limit.
3. The name must end .epub or .pdf AND the magic bytes must say the same
   type (400 not_a_book); then lore.ingest.upload_check (zip structure and
   bombs, traversal, symlinks, DRM, encrypted PDFs, page count), run with
   the parse itself in a CPU-, memory- and time-limited subprocess
   (lore.ingest.sandbox; out of time or memory: 400 too_complex).
4. The content hash is the book id (as `lore ingest`): a book already in
   this library is 409 already_added with its id.
5. Parse, chunk and register with `ingest_book`: the book can be read at once.
   Processing is started by the caller's `start` only when the reader has asked
   for it for new books and has a provider; otherwise the reply says
   `processing: false` and why.

Every refusal deletes what was written. The original filename is kept only
as display text (sanitised): the fallback title and the response.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sqlite3
import threading
import time
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import ClientDisconnect

from lore import fs, library_lock
from lore.config import LoreConfig
from lore.db.sqlite import open_db
from lore.ingest.sandbox import SandboxLimits
from lore.ingest.upload_check import Limits, Refused, sniff
from lore.tenancy import CurrentUser
from lore.web.limits import UPLOAD_FILE_BYTES, UPLOAD_PATH, TooLarge

ENV_PER_DAY = "LORE_UPLOADS_PER_DAY"
ENV_PER_HOUR = "LORE_UPLOADS_PER_HOUR"
ENV_MAX_BOOKS = "LORE_MAX_BOOKS"
ENV_MAX_BOOKS_NO_KEY = "LORE_MAX_BOOKS_NO_KEY"
ENV_MAX_LIBRARY_BYTES = "LORE_MAX_LIBRARY_BYTES"
PER_DAY = 10
PER_HOUR = 30
MAX_BOOKS = 30
MAX_BOOKS_NO_KEY = 10
MAX_LIBRARY_BYTES = 500 * 1024 * 1024
DAY = timedelta(hours=24)
_MAX_HEADER_BYTES = 8 * 1024
_MAX_FIELD_BYTES = 1024
_MAX_PARTS = 2
_DISPLAY_CHARS = 200
_KINDS = {".epub": "epub", ".pdf": "pdf"}
RATE_ATTEMPT = "upload"       # every attempt, for the hourly rate limit
RATE_ADDED = "upload_added"   # each book added, for the daily quota


def _env_int(env, name: str, default: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number") from None
    if value < 0:
        raise ValueError(f"{name} must not be negative")
    return value


@dataclass(frozen=True)
class UploadSettings:
    """The upload's limits. The quotas apply in multi mode only."""
    max_file_bytes: int = UPLOAD_FILE_BYTES
    per_day: int = PER_DAY
    per_hour: int = PER_HOUR
    max_books: int = MAX_BOOKS
    # Hosted only (not self-host): see the module docstring, step 1.
    max_books_no_key: int = MAX_BOOKS_NO_KEY
    max_library_bytes: int = MAX_LIBRARY_BYTES
    checks: Limits = field(default_factory=Limits)
    # The parsing subprocess's CPU, memory and time (lore.ingest.sandbox).
    sandbox: SandboxLimits = field(default_factory=SandboxLimits)

    @classmethod
    def from_env(cls, env=None) -> "UploadSettings":
        env = os.environ if env is None else env
        return cls(per_day=_env_int(env, ENV_PER_DAY, PER_DAY),
                   per_hour=_env_int(env, ENV_PER_HOUR, PER_HOUR),
                   max_books=_env_int(env, ENV_MAX_BOOKS, MAX_BOOKS),
                   max_books_no_key=_env_int(env, ENV_MAX_BOOKS_NO_KEY, MAX_BOOKS_NO_KEY),
                   max_library_bytes=_env_int(env, ENV_MAX_LIBRARY_BYTES, MAX_LIBRARY_BYTES),
                   sandbox=SandboxLimits.from_env(env))


def _error(status: int, code: str, message: str, **extra) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}, **extra},
                        status_code=status, headers={"Cache-Control": "no-store"})


def display_name(raw: str | None) -> str:
    """The uploaded name as harmless display text: its last path part, NFC,
    no control or format characters (bidi overrides included), single
    spaces, at most 200 characters. Never used to build a path."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = unicodedata.normalize("NFC", name)
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] not in ("C", "Z")
                   or ch == " ")
    name = " ".join(name.split()).strip(" .")
    root, ext = os.path.splitext(name)  # a long name is cut before its extension
    return (root[:max(0, _DISPLAY_CHARS - len(ext))] + ext)[:_DISPLAY_CHARS] or "book"


class _Bad(Exception):
    """The form is not what this route takes: 400 bad_upload."""


class _TooBig(Exception):
    pass


class _Form:
    """A streaming multipart/form-data reader for one `file` and one `world`.

    The file's bytes go straight to `dest` (created exclusively, mode 0600),
    counted and hashed on the way."""

    def __init__(self, boundary: bytes, dest: Path, max_file: int) -> None:
        self.dest, self.max_file = dest, max_file
        self.parser = MultipartParser(boundary, {
            "on_part_begin": self._begin, "on_header_field": self._hfield,
            "on_header_value": self._hvalue, "on_header_end": self._hend,
            "on_headers_finished": self._headers_done, "on_part_data": self._data,
            "on_part_end": self._part_end, "on_end": self._end})
        self.parts = 0
        self.names: set[str] = set()
        self.world: str | None = None
        self.filename: str | None = None
        self.size = 0
        self.head = b""
        self.hash = hashlib.sha256()
        self.ended = False
        self._file = None
        self._field: bytearray | None = None
        self._current: str | None = None
        self._hname = self._hval = b""
        self._headers: dict[bytes, bytes] = {}
        self._header_bytes = 0

    # parser callbacks -------------------------------------------------
    def _begin(self) -> None:
        self.parts += 1
        if self.parts > _MAX_PARTS:
            raise _Bad("send only the file and the world")
        self._headers, self._header_bytes = {}, 0

    def _grow(self, n: int) -> None:
        self._header_bytes += n
        if self._header_bytes > _MAX_HEADER_BYTES:
            raise _Bad("a part's headers are too long")

    def _hfield(self, data: bytes, start: int, end: int) -> None:
        self._grow(end - start)
        self._hname += data[start:end]

    def _hvalue(self, data: bytes, start: int, end: int) -> None:
        self._grow(end - start)
        self._hval += data[start:end]

    def _hend(self) -> None:
        self._headers[self._hname.strip().lower()] = self._hval.strip()
        self._hname = self._hval = b""

    def _headers_done(self) -> None:
        kind, options = parse_options_header(self._headers.get(b"content-disposition", b""))
        if kind != b"form-data" or b"name" not in options:
            raise _Bad("each part needs a form-data name")
        name = options[b"name"].decode("utf-8", "replace")
        if name not in ("file", "world") or name in self.names:
            raise _Bad("send only the file and the world")
        self.names.add(name)
        self._current = name
        if name == "file":
            if b"filename" not in options:
                raise _Bad("the file part needs a filename")
            self.filename = options[b"filename"].decode("utf-8", "replace")
            fd = os.open(self.dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            self._file = os.fdopen(fd, "wb")
        else:
            if b"filename" in options:
                raise _Bad("the world is text, not a file")
            self._field = bytearray()

    def _data(self, data: bytes, start: int, end: int) -> None:
        chunk = data[start:end]
        if self._current == "file":
            self.size += len(chunk)
            if self.size > self.max_file:
                raise _TooBig()
            if len(self.head) < 8:
                self.head = (self.head + chunk)[:8]
            self.hash.update(chunk)
            self._file.write(chunk)
        else:
            if len(self._field) + len(chunk) > _MAX_FIELD_BYTES:
                raise _Bad("the world name is too long")
            self._field.extend(chunk)

    def _part_end(self) -> None:
        if self._current == "file":
            # Durable before it is renamed into the inbox and registered.
            self._file.flush()
            os.fsync(self._file.fileno())
            self._file.close()
            self._file = None
        elif self._current == "world":
            self.world = bytes(self._field).decode("utf-8", "replace").strip()
        self._current = None

    def _end(self) -> None:
        self.ended = True

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def write(self, chunk: bytes) -> None:
        try:
            self.parser.write(chunk)
        except (_Bad, _TooBig):
            raise
        except Exception as exc:  # noqa: BLE001 -- python-multipart's parse errors
            raise _Bad("the form could not be read") from exc

    def finish(self) -> None:
        try:
            self.parser.finalize()
        except Exception as exc:  # noqa: BLE001
            raise _Bad("the form could not be read") from exc
        if not self.ended or self.filename is None:
            raise _Bad("send a file")


class _Duplicate(Exception):
    def __init__(self, book_id: str) -> None:
        super().__init__(book_id)
        self.book_id = book_id


@dataclass(frozen=True)
class Registered:
    book_id: str
    title: str
    world: dict
    filename: str


def _register(cfg: LoreConfig, part: Path, display: str, kind: str, book_id: str,
              world_ref: str | None, limits: Limits,
              sandbox: "SandboxLimits | None" = None, *, title: str | None = None,
              author: str | None = None, source: str = "upload") -> Registered:
    """Check, parse, chunk and register the book; the file ends at
    `inbox/<random>.<kind>`. Raises Refused or _Duplicate (nothing kept).
    `title` and `author`, when given, replace the file's own (a free
    classic's come from the catalogue); `source` is the books row's."""
    from lore.ingest.registry import ingest_book
    from lore.ingest.sandbox import parse_untrusted
    from lore.worlds import WorldError, create_world, delete_world, get_world

    conn = open_db(cfg.sqlite_path)
    try:
        if conn.execute("SELECT 1 FROM books WHERE id = ?", (book_id,)).fetchone():
            raise _Duplicate(book_id)
    finally:
        conn.close()
    stored = part.with_name(f"{uuid.uuid4().hex}.{kind}")
    part.rename(stored)
    fs.fsync_dir(stored.parent)
    try:
        # Checked, parsed, chunked and classified in a limited subprocess
        # (lore.ingest.sandbox): this process never opens the untrusted file.
        try:
            parsed = parse_untrusted(stored, kind, book_id, limits, sandbox)
        except Refused as exc:
            raise Refused(exc.code, exc.message.replace(stored.name, display)) from None
        if title:
            parsed = replace(parsed, title=title, author=author or parsed.author)
        elif parsed.title == stored.stem:  # no title in the file: its own name
            parsed = replace(parsed, title=display.rsplit(".", 1)[0] or display)
        chunks, sections = parsed.chunks, parsed.sections
        if not chunks:
            raise Refused("not_a_book", "this book has no text LORE can read")
        conn = open_db(cfg.sqlite_path)
        created: int | None = None
        try:
            world_id: int | None = None
            ref = (world_ref or "").strip()
            if ref:
                digits = ref.isascii() and ref.isdigit()
                found = get_world(conn, int(ref)) if digits else get_world(conn, ref)
                if found is None:
                    if digits:
                        raise Refused("unknown_world", f"no world with id {ref}")
                    try:
                        created = create_world(conn, ref)
                    except WorldError as exc:
                        raise Refused("invalid_world", str(exc)) from None
                    found = get_world(conn, created)
                world_id = found.id
            fresh = ingest_book(
                conn, book_id=book_id, title=parsed.title, author=parsed.author,
                source=source, file_path=str(stored), chunks=chunks,
                series=parsed.series, series_index=parsed.series_index,
                world_id=world_id, sections=sections, anchors=parsed.anchors)
            if not fresh:  # another upload or `lore ingest` won the race
                raise _Duplicate(book_id)
            # KOReader progress sync: the document ids of the file as uploaded.
            from lore.kosync.links import hash_new_upload
            hash_new_upload(conn, book_id, stored, display)
            created = None  # in use now
            row = conn.execute(
                "SELECT w.id, w.name FROM books b JOIN worlds w ON w.id = b.world_id"
                " WHERE b.id = ?", (book_id,)).fetchone()
        finally:
            if created is not None:
                try:
                    delete_world(conn, created)
                except (WorldError, sqlite3.Error):
                    pass
            conn.close()
    except BaseException:
        stored.unlink(missing_ok=True)
        raise
    return Registered(book_id, parsed.title,
                      {"id": row[0], "name": row[1]} if row else None, display)


@dataclass
class UploadDeps:
    multi: bool
    current_user: Callable[[Request], CurrentUser]
    library_of: Callable[[CurrentUser], LoreConfig]
    has_key: Callable[[CurrentUser], bool]
    central: Callable[[], object]  # a sessionmaker: the rate and quota counters
    # What happens to a just-registered book: the reply's `processing` (and `reason`).
    start: Callable[[CurrentUser, LoreConfig, str], dict]
    now: Callable[[], datetime]
    settings: UploadSettings
    # Multi mode: at most N uploads parsed at once, across every user and web
    # process (lore.web.throttle); None: no cap.
    throttle: object | None = None
    # The hosted site: the library's size is bounded too (module docstring).
    hosted: bool = False


def library_bytes(cfg: LoreConfig) -> int:
    """The bytes of the books' stored files (partial uploads not counted)."""
    try:
        with os.scandir(cfg.inbox_dir) as entries:
            return sum(e.stat(follow_symlinks=False).st_size for e in entries
                       if e.is_file(follow_symlinks=False) and not e.name.endswith(".part"))
    except OSError:
        return 0


def _library_full(s: UploadSettings) -> JSONResponse:
    return _error(413, "library_full",
                  f"your library holds at most {s.max_library_bytes // (1024 * 1024)} MB of"
                  " books; delete some, or self-host LORE")


def shelf_refusal(deps: UploadDeps, user: CurrentUser, cfg: LoreConfig) -> JSONResponse | None:
    """Multi mode: the library has no room for another book."""
    s = deps.settings
    count = _book_count(cfg)
    if count >= s.max_books:
        return _error(409, "too_many_books",
                      f"your library holds at most {s.max_books} books")
    if deps.hosted:
        if count >= s.max_books_no_key and not deps.has_key(user):
            return _error(409, "too_many_books_no_key",
                          f"without an AI key your library holds at most {s.max_books_no_key}"
                          " books; add a key in Settings to hold more, or self-host LORE")
        if library_bytes(cfg) >= s.max_library_bytes:
            return _library_full(s)
    return None


def _book_count(cfg: LoreConfig) -> int:
    conn = open_db(cfg.sqlite_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    finally:
        conn.close()


def _quota_refusal(deps: UploadDeps, user: CurrentUser, cfg: LoreConfig) -> JSONResponse | None:
    """Multi mode: the attempt rate, the daily quota and the library size."""
    from lore.auth import ratelimit
    from lore.central.models import RateHit

    s, now = deps.settings, deps.now()
    with deps.central()() as db:
        if not ratelimit.allow(db, RATE_ATTEMPT, user.id, s.per_hour, now):
            db.rollback()
            return _error(429, "rate_limited", "too many uploads at once; try again in an hour")
        db.commit()
        added = db.scalar(sa.select(sa.func.count()).select_from(RateHit).where(
            RateHit.key == ratelimit._key(RATE_ADDED, user.id), RateHit.at > now - DAY))
    if added >= s.per_day:
        return _error(429, "daily_limit", f"you can add {s.per_day} books a day")
    return shelf_refusal(deps, user, cfg)


def _record_added(deps: UploadDeps, user: CurrentUser) -> None:
    from lore.central.models import RateHit
    from lore.auth import ratelimit

    with deps.central()() as db:
        db.add(RateHit(key=ratelimit._key(RATE_ADDED, user.id), at=deps.now()))
        db.commit()


STALE_PART = timedelta(hours=1)


def _sweep(inbox: Path) -> None:
    """Partial uploads a crash left behind (older than an hour) go."""
    cutoff = time.time() - STALE_PART.total_seconds()  # file times are wall-clock
    for stale in inbox.glob(".upload-*.part"):
        try:
            if stale.is_file() and not stale.is_symlink() and stale.stat().st_mtime < cutoff:
                stale.unlink()
        except OSError:
            pass


class UploadGate:
    """What every way of adding a book goes through, in this order: one add at a
    time per user (409 busy), the library's shared lock (409 busy while a book
    is deleted); in multi mode the attempt rate, the daily quota and the
    library size. The
    upload and the free classics (lore.web.classics) share one gate, so they
    also wait for each other."""

    def __init__(self, deps: UploadDeps) -> None:
        self.deps = deps
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    async def run(self, user: CurrentUser, cfg: LoreConfig, body):
        """`body()` (a coroutine function) runs when every check passed."""
        deps = self.deps
        with self._guard:
            lock = self._locks.setdefault(user.id, threading.Lock())
        if not lock.acquire(blocking=False):
            return _error(409, "busy", "another upload is still in progress")
        try:
            # Shared for the whole add, across processes: a book's delete
            # (lore.book_delete) never runs while a book is being added.
            with library_lock.hold(cfg.data_dir, exclusive=False):
                if deps.multi:
                    refused = await asyncio.to_thread(_quota_refusal, deps, user, cfg)
                    if refused is not None:
                        return refused
                return await body()
        except library_lock.LibraryBusy:
            return _error(409, "busy", "a book is being deleted; try again in a moment")
        finally:
            lock.release()


def new_part(cfg: LoreConfig) -> Path | JSONResponse:
    """A fresh, server-named `.part` file's path in the library's inbox."""
    inbox = cfg.inbox_dir
    inbox.mkdir(parents=True, exist_ok=True)
    if not inbox.resolve().is_relative_to(cfg.data_dir.resolve()):
        return _error(500, "server_error", "the library's inbox is misplaced")
    _sweep(inbox)
    return inbox / f".upload-{uuid.uuid4().hex}.part"


async def add_received(deps: UploadDeps, user: CurrentUser, cfg: LoreConfig, part: Path,
                       display: str, kind: str, book_id: str, world: str | None,
                       *, extra: dict | None = None, **meta) -> JSONResponse:
    """A book's file is in `part`: check, register and start it (step 3 on).
    `meta`: _register's title, author and source; `extra`: more of the 202
    reply. The caller deletes `part` afterwards (gone already when the book
    was registered)."""
    if deps.hosted and (await asyncio.to_thread(library_bytes, cfg) + part.stat().st_size
                        > deps.settings.max_library_bytes):
        return _library_full(deps.settings)
    parse_slot = None
    if deps.throttle is not None:
        parse_slot = await asyncio.to_thread(deps.throttle.start_parse)
        if isinstance(parse_slot, JSONResponse):
            return parse_slot
    try:
        done = await asyncio.to_thread(
            _register, cfg, part, display, kind, book_id, world,
            deps.settings.checks, deps.settings.sandbox, **meta)
    except _Duplicate as dup:
        return _error(409, "already_added", "this book is already in your library",
                      book_id=dup.book_id)
    except Refused as exc:
        return _error(400, exc.code, exc.message)
    finally:
        if parse_slot is not None:
            await asyncio.to_thread(deps.throttle.end_parse, parse_slot)
    if deps.multi:
        await asyncio.to_thread(_record_added, deps, user)
    outcome = await asyncio.to_thread(deps.start, user, cfg, done.book_id)
    return JSONResponse(
        {"book_id": done.book_id, "title": done.title, "world": done.world,
         "filename": done.filename, **outcome, **(extra or {})},
        status_code=202, headers={"Cache-Control": "no-store"})


def build_upload_router(deps: UploadDeps, gate: UploadGate | None = None) -> APIRouter:
    router = APIRouter()
    gate = gate or UploadGate(deps)

    @router.post(UPLOAD_PATH)
    async def upload(request: Request):
        user = deps.current_user(request)
        cfg = deps.library_of(user)
        kind_header, options = parse_options_header(request.headers.get("content-type", ""))
        boundary = options.get(b"boundary")
        if kind_header != b"multipart/form-data" or not boundary or len(boundary) > 200:
            return _error(400, "bad_upload", "send the book as multipart/form-data")
        return await gate.run(user, cfg, lambda: _receive(request, user, cfg, boundary))

    async def _receive(request: Request, user: CurrentUser, cfg: LoreConfig,
                       boundary: bytes):
        part = new_part(cfg)
        if isinstance(part, JSONResponse):
            return part
        form = _Form(boundary, part, deps.settings.max_file_bytes)
        try:
            try:
                async for chunk in request.stream():
                    form.write(chunk)
                form.finish()
            except (TooLarge, _TooBig):
                return _error(413, "too_large",
                              f"a book can be at most {deps.settings.max_file_bytes // (1024 * 1024)} MB")
            except _Bad as exc:
                return _error(400, "bad_upload", str(exc))
            except ClientDisconnect:
                return _error(400, "bad_upload", "the upload was interrupted")
            finally:
                form.close()
            display = display_name(form.filename)
            suffix = Path(display).suffix.lower()
            kind = _KINDS.get(suffix)
            if kind is None or sniff(form.head) != kind:
                return _error(400, "not_a_book", "only EPUB and PDF books can be added")
            if form.size == 0:
                return _error(400, "not_a_book", "the file is empty")
            return await add_received(deps, user, cfg, part, display, kind,
                                      form.hash.hexdigest()[:16], form.world)
        finally:
            part.unlink(missing_ok=True)  # registered: renamed already

    return router
