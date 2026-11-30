"""Each book's KOReader document ids and link status, in the library's lore.db.

A book links to the reader's sync server by its document id (lore.kosync.
hashing), worked out from the ORIGINAL upload (`books.file_path`, the file
exactly as uploaded; LORE never rewrites it). A new upload is hashed at once
(`hash_new_upload`); a book added before sync existed is hashed the first
time sync looks at the library (`ensure_hashed`, a few KiB read per book).
A book whose original file is gone cannot be linked ("unhashable").

`status`:
- `unchecked`: hashed, not yet asked about;
- `linked`: the sync server has progress for it;
- `not_found`: the server has nothing under its id (not opened on the
  e-reader yet, or the e-reader's file is not byte-for-byte this one);
- `unhashable`: no original file (or, for the filename id, no file name);
- `error`: the last request for it failed.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from lore.kosync.hashing import BINARY, filename_md5, partial_md5

UNCHECKED, LINKED, NOT_FOUND, UNHASHABLE, ERROR = (
    "unchecked", "linked", "not_found", "unhashable", "error")


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_time(text: str | None) -> float | None:
    """A stored time (ISO-8601, or SQLite's "YYYY-MM-DD HH:MM:SS" in UTC) as
    unix seconds; None when empty or unreadable."""
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace(" ", "T"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


@dataclass(frozen=True)
class Link:
    book_id: str
    partial_md5: str | None
    filename_md5: str | None
    status: str
    checked_at: str | None
    server_ts: int | None
    percentage: float | None
    progress: str | None
    device: str | None
    applied_at: str | None
    manual_at: str | None
    error: str | None

    def document(self, method: str) -> str | None:
        return self.partial_md5 if method == BINARY else self.filename_md5


_COLUMNS = ("book_id, partial_md5, filename_md5, status, checked_at, server_ts, percentage,"
            " progress, device, applied_at, manual_at, error")


def links(conn: sqlite3.Connection) -> dict[str, Link]:
    """Every book's row, by book id ({} for a library from before sync)."""
    try:
        rows = conn.execute(f"SELECT {_COLUMNS} FROM book_kosync").fetchall()
    except sqlite3.OperationalError:
        return {}
    return {r[0]: Link(*r) for r in rows}


def _hash(path: Path) -> str | None:
    try:
        return partial_md5(path) if path.is_file() else None
    except OSError:
        return None


def hash_new_upload(conn: sqlite3.Connection, book_id: str, path: Path,
                    filename: str | None, now: datetime | None = None) -> None:
    """A book just added: its ids from the file as uploaded. Never fails the upload."""
    try:
        digest = _hash(path)
        name_md5 = filename_md5(filename) if filename else None
        with conn:
            conn.execute(
                "INSERT INTO book_kosync (book_id, partial_md5, filename, filename_md5,"
                " hashed_at, status) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(book_id) DO UPDATE"
                " SET partial_md5 = excluded.partial_md5, filename = excluded.filename,"
                " filename_md5 = excluded.filename_md5, hashed_at = excluded.hashed_at",
                (book_id, digest, filename, name_md5, _iso(now or datetime.now(timezone.utc)),
                 UNCHECKED if digest else UNHASHABLE))
    except sqlite3.Error:
        pass


def ensure_hashed(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """Hash every book not hashed yet, from its original file; the count."""
    try:
        rows = conn.execute(
            "SELECT b.id, b.file_path FROM books b LEFT JOIN book_kosync k ON k.book_id = b.id"
            " WHERE k.book_id IS NULL OR k.hashed_at IS NULL").fetchall()
    except sqlite3.OperationalError:
        return 0
    stamp = _iso(now or datetime.now(timezone.utc))
    done = 0
    for book_id, file_path in rows:
        digest = _hash(Path(file_path)) if file_path else None
        with conn:
            conn.execute(
                "INSERT INTO book_kosync (book_id, partial_md5, hashed_at, status)"
                " VALUES (?, ?, ?, ?) ON CONFLICT(book_id) DO UPDATE SET"
                " partial_md5 = excluded.partial_md5, hashed_at = excluded.hashed_at,"
                " status = CASE WHEN excluded.partial_md5 IS NULL AND book_kosync.filename_md5"
                " IS NULL THEN 'unhashable' ELSE book_kosync.status END",
                (book_id, digest, stamp, UNCHECKED if digest else UNHASHABLE))
        done += 1
    return done


def record(conn: sqlite3.Connection, book_id: str, status: str, now: datetime, *,
           server_ts: int | None = None, percentage: float | None = None,
           progress: str | None = None, device: str | None = None,
           applied: bool = False, error: str | None = None, seen: bool = False) -> None:
    """What one request found. `seen`: a server position taken in (its
    timestamp and place are stored); `applied`: it moved the position."""
    stamp = _iso(now)
    with conn:
        conn.execute("UPDATE book_kosync SET status = ?, checked_at = ?, error = ? WHERE book_id = ?",
                     (status, stamp, error, book_id))
        if seen:
            conn.execute("UPDATE book_kosync SET server_ts = ?, percentage = ?, progress = ?,"
                         " device = ? WHERE book_id = ?",
                         (server_ts, percentage, progress, device, book_id))
        if applied:
            conn.execute("UPDATE book_kosync SET applied_at = ? WHERE book_id = ?",
                         (stamp, book_id))


def mark_manual(conn: sqlite3.Connection, book_ids: Iterable[str], now: datetime) -> None:
    """The reader set these books' progress in LORE: a sync then never takes
    them back to an older device position (lore.kosync.sync)."""
    ids = [b for b in dict.fromkeys(book_ids) if b]
    if not ids:
        return
    try:
        with conn:
            conn.executemany(
                "INSERT INTO book_kosync (book_id, manual_at) VALUES (?, ?)"
                " ON CONFLICT(book_id) DO UPDATE SET manual_at = excluded.manual_at",
                [(b, _iso(now)) for b in ids])
    except sqlite3.Error:
        pass


def forget_statuses(conn: sqlite3.Connection) -> None:
    """Sync switched off: every book unchecked again (the ids stay)."""
    try:
        with conn:
            conn.execute("UPDATE book_kosync SET status = CASE WHEN partial_md5 IS NULL AND"
                         " filename_md5 IS NULL THEN 'unhashable' ELSE 'unchecked' END,"
                         " checked_at = NULL, server_ts = NULL, percentage = NULL,"
                         " progress = NULL, device = NULL, error = NULL")
    except sqlite3.Error:
        pass
