"""One sync pass over a library: ask the server about each linked book, and
move the reading position where it says the reader is.

Pull only. For each book with a document id (lore.kosync.links), one GET
(lore.kosync.client); the answer becomes a target position (lore.kosync.
mapping) and is applied as a reader's own change would be
(lore.query.visible.change_progress, the series order filled in), so spoiler
protection treats it exactly like a position set by hand.

Never backwards on its own:
- a server position is taken in only when its timestamp is newer than the
  last one taken in for that book (`book_kosync.server_ts`): the same, or an
  older, record is never applied twice;
- a change the reader made in LORE (`manual_at`) wins over any device
  position older than it, in either direction;
- a newer one that is AHEAD of LORE's position (Not started < Reading at
  chapter n < Reading at a later chapter < Finished) is applied;
- one BEHIND it is applied only when the server's timestamp is also newer
  than LORE's last change to that book: the reader's own change in LORE
  (`manual_at`) or the last sync that moved it (`applied_at`). So reading
  back on the device moves LORE back, but an older device position never
  undoes what the reader set in LORE since. A book that was never synced or
  set takes the device's position (every book is Finished by default).
- Not started is never set by a sync.

A failure that concerns the whole server (refused sign-in, unreachable,
timed out, an address the hosted site refuses) stops the pass and is the
pass's error; the position stays as it was.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from lore.kosync import links as link_store
from lore.kosync import mapping
from lore.kosync.client import Account, KosyncClient, SyncError

log = logging.getLogger(__name__)

# Errors about the server, not one book: the pass stops.
FATAL = {"unauthorized", "unreachable", "timeout", "address_refused", "redirect",
         "server_error", "not_kosync"}
# Applying positions: one at a time per process (a sync from the worker thread
# and one before a question must not interleave their read-modify-write).
_apply_lock = threading.Lock()

_RANK = {"not_started": 0, "reading": 1, "finished": 2}


@dataclass
class Moved:
    book_id: str
    title: str
    state: str
    chapter: int


@dataclass
class Report:
    checked: int = 0
    linked: int = 0
    moved: list[Moved] = field(default_factory=list)
    error: str | None = None
    error_code: str | None = None
    complete: bool = True


def _key(state: str, chapter: int) -> tuple[int, int]:
    return (_RANK.get(state, 2), chapter if state == "reading" else 0)


def _book_facts(conn: sqlite3.Connection, book_id: str):
    """(anchor kind, anchors, chapter sizes, last story chapter_seq)."""
    from lore.ingest.registry import anchors_of, story_chapters

    kind, anchors = anchors_of(conn, book_id)
    sizes = [(int(r[0]), int(r[1] or 0)) for r in conn.execute(
        "SELECT chapter_seq, SUM(LENGTH(text)) FROM chunks WHERE book_id = ?"
        " GROUP BY chapter_seq ORDER BY chapter_seq", (book_id,))]
    story = story_chapters(conn, book_id)
    return kind, anchors, sizes, (story[-1]["seq"] if story else None)


def _apply(conn: sqlite3.Connection, book_id: str, goal: mapping.Target,
           remote_ts: int | None, link: link_store.Link) -> tuple[bool, str, int]:
    """Move the book's position to `goal` under the never-backwards rule.
    (moved, state, chapter)."""
    from lore.ingest.registry import book_rows
    from lore.query import visible
    from lore.reading_position import get_position, progress_position, set_position
    from lore.worlds import books_in, world_of

    world = world_of(conn, book_id)
    if world is None:
        return False, goal.state, goal.chapter
    with _apply_lock:
        world_books = books_in(conn, world.id)
        infos = book_rows(conn)
        stored = get_position(conn, world.id)
        if stored is None:
            progress = visible.Progress()
        elif stored.progress is not None:
            progress = stored.progress
        else:
            progress = visible.legacy_progress(stored, world_books, infos)
        current = visible.book_states(world_books, progress, infos)[book_id]
        here, there = _key(current.state, current.chapter), _key(goal.state, goal.chapter)
        if here == there:
            return False, goal.state, goal.chapter
        manual = link_store.parse_time(link.manual_at)
        if manual is not None and (remote_ts is None or remote_ts <= manual):
            # The reader set this book in LORE after the device was last read.
            return False, current.state, current.chapter
        if there < here:
            last_change = max(filter(None, (link_store.parse_time(link.manual_at),
                                            link_store.parse_time(link.applied_at))),
                              default=None)
            if remote_ts is None or (last_change is not None and remote_ts <= last_change):
                return False, current.state, current.chapter
        new, _filled = visible.change_progress(world_books, progress, infos, book_id,
                                               goal.state, goal.chapter)
        set_position(conn, progress_position(world.id, new))
    return True, goal.state, goal.chapter


def sync_library(sqlite_path, account: Account, client: KosyncClient, *,
                 now: Callable[[], datetime] | None = None,
                 book_ids: Iterable[str] | None = None,
                 statuses: Iterable[str] | None = None,
                 deadline: float | None = None,
                 fresh_for: float | None = None) -> Report:
    """One pass. `book_ids` limits it to those books, `statuses` to books whose
    link status is one of them; `deadline` (time.monotonic) stops starting
    new requests past it; `fresh_for` skips a book checked that many seconds
    ago or less."""
    from lore.db.sqlite import open_db

    clock = now or (lambda: datetime.now(timezone.utc))
    report = Report()
    conn = open_db(sqlite_path)
    try:
        link_store.ensure_hashed(conn, clock())
        rows = link_store.links(conn)
        titles = dict(conn.execute("SELECT id, title FROM books").fetchall())
        wanted = set(book_ids) if book_ids is not None else None
        allowed = set(statuses) if statuses is not None else None
        for book_id in sorted(rows, key=lambda b: titles.get(b, b)):
            link = rows[book_id]
            if book_id not in titles or (wanted is not None and book_id not in wanted):
                continue
            if allowed is not None and link.status not in allowed:
                continue
            document = link.document(account.hash_method)
            if not document:
                if link.status != link_store.UNHASHABLE:
                    link_store.record(conn, book_id, link_store.UNHASHABLE, clock())
                continue
            if fresh_for is not None and link.checked_at:
                age = clock().timestamp() - (link_store.parse_time(link.checked_at) or 0)
                if age <= fresh_for:
                    continue
            if deadline is not None and time.monotonic() > deadline:
                report.complete = False
                break
            report.checked += 1
            try:
                remote = client.progress(document)
            except SyncError as exc:
                if exc.code in FATAL:
                    report.error, report.error_code, report.complete = exc.message, exc.code, False
                    break
                status = link_store.NOT_FOUND if exc.code == "not_found" else link_store.ERROR
                link_store.record(conn, book_id, status, clock(),
                                  error=None if status == link_store.NOT_FOUND else exc.message)
                continue
            if remote is None:
                link_store.record(conn, book_id, link_store.NOT_FOUND, clock())
                continue
            report.linked += 1
            if remote.timestamp is not None and link.server_ts is not None \
                    and remote.timestamp <= link.server_ts:
                link_store.record(conn, book_id, link_store.LINKED, clock())
                continue
            kind, anchors, sizes, last_story = _book_facts(conn, book_id)
            goal = mapping.target(progress=remote.progress, percentage=remote.percentage,
                                  anchor_kind=kind, anchors=anchors, sizes=sizes,
                                  last_story=last_story)
            moved = False
            if goal is not None:
                moved, state, chapter = _apply(conn, book_id, goal, remote.timestamp, link)
                if moved:
                    report.moved.append(Moved(book_id, titles.get(book_id, book_id), state,
                                              chapter))
            link_store.record(conn, book_id, link_store.LINKED, clock(),
                              server_ts=remote.timestamp, percentage=remote.percentage,
                              progress=remote.progress, device=remote.device, applied=moved,
                              seen=True)
    finally:
        conn.close()
    return report
