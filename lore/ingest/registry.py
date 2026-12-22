"""Book + chunk registration: one transaction, idempotent by book_id."""
from __future__ import annotations

import re
import sqlite3

from lore.ingest.matter import SHORT_CHARS, STORY, Classified
from lore.ingest.models import Chunk
from lore.query.models import BookInfo
from lore.worlds import suggest_world


def ingest_book(
    conn: sqlite3.Connection,
    *,
    book_id: str,
    title: str,
    author: str | None,
    source: str,
    file_path: str,
    chunks: list[Chunk],
    series: str | None = None,
    series_index: float | None = None,
    world_id: int | None = None,
    sections: list[Classified] | None = None,
    anchors: list[tuple[int, str, int]] | None = None,
) -> bool:
    """Register a book. Every book gets a world: `world_id`, else the
    suggested one for its series/title (created when it does not exist).
    `sections` is the book's front/story/back classification
    (lore/ingest/matter.py), stored with it. `anchors` are (chapter_seq,
    'spine' or 'page', start) per chapter: where it starts in the file, for
    KOReader progress sync (`chapter_anchors`, `anchors_of`)."""
    row = conn.execute(
        "SELECT status FROM books WHERE id = ?", (book_id,)
    ).fetchone()
    if row is not None:
        # Any existing books row means this book has already been through
        # ingestion (or is mid-ingestion) — not just status == 'chunked'.
        # Falling through to INSERT OR REPLACE for any other status would
        # delete-then-reinsert the parent row, which under FK enforcement
        # (PRAGMA foreign_keys = ON) can crash on chunks that already
        # reference it, or silently orphan them.
        return False
    try:
        # IMMEDIATE: this transaction reads (the world suggestion) and then
        # writes. Deferred, under WAL, a write committed meanwhile by another
        # connection (a book being processed) fails it at once with "database
        # is locked"; immediate waits for the writer instead.
        conn.execute("BEGIN IMMEDIATE")
        if world_id is None:
            world_id, name = suggest_world(conn, series, title)
            if world_id is None:
                world_id = _new_world(conn, name, book_id)
        conn.execute(
            "INSERT OR REPLACE INTO books (id, title, author, source, file_path, status,"
            " series, series_index, world_id) VALUES (?, ?, ?, ?, ?, 'chunked', ?, ?, ?)",
            (book_id, title, author, source, file_path, series, series_index, world_id),
        )
        conn.executemany(
            "INSERT INTO chunks (id, book_id, chapter_seq, scene_seq, seq, text)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [
                (c.id, c.book_id, c.chapter_seq, c.scene_seq, c.seq, c.text)
                for c in chunks
            ],
        )
        _write_sections(conn, book_id, sections or [])
        _write_anchors(conn, book_id, anchors or [])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return True


def _new_world(conn: sqlite3.Connection, name: str, book_id: str) -> int:
    """Insert a world inside the caller's transaction; a taken name gets the
    book id appended so the book still lands somewhere of its own."""
    name = name or book_id
    if conn.execute("SELECT 1 FROM worlds WHERE name = ? COLLATE NOCASE",
                    (name,)).fetchone():
        name = f"{name} ({book_id[:8]})"
    return conn.execute("INSERT INTO worlds (name) VALUES (?)", (name,)).lastrowid


def forget_book(conn: sqlite3.Connection, book_id: str) -> bool:
    """Delete a book and everything in SQLite that hangs off it.

    Returns True if a books row was actually removed. This exists so a
    book can be re-ingested after a chunker change: chunk IDs are
    content-addressed provenance keys, so new chunking means the old
    rows are not merely stale, they are unreferenceable.

    Children go first, parent last, all in one explicit transaction.
    `PRAGMA foreign_keys = ON` is set in open_db, so jobs rows must be
    cleared too — a book that got as far as an extraction run has them,
    and leaving them makes the parent DELETE fail on the FK. Those jobs
    describe work over chunk IDs that are about to stop existing, so
    they are exactly as invalid as the chunks are.

    Explicit BEGIN/COMMIT/ROLLBACK, not `with conn:` — Phase 0 found
    that `with conn:` never issues BEGIN for DDL.
    """
    row = conn.execute("SELECT id FROM books WHERE id = ?", (book_id,)).fetchone()
    if row is None:
        return False
    try:
        conn.execute("BEGIN")
        conn.execute("DELETE FROM chunks WHERE book_id = ?", (book_id,))
        conn.execute("DELETE FROM sections WHERE book_id = ?", (book_id,))
        conn.execute("DELETE FROM chapter_anchors WHERE book_id = ?", (book_id,))
        conn.execute("DELETE FROM book_kosync WHERE book_id = ?", (book_id,))
        conn.execute("DELETE FROM jobs WHERE book_id = ?", (book_id,))
        conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return True


def list_books(conn: sqlite3.Connection) -> list[dict]:
    # The query path may open a library read-only that has not been migrated
    # yet: fall back to the columns it has (no world before v9, no story
    # position before v5).
    base = ("SELECT b.id, b.title, b.author, b.status, COUNT(c.id){extra}"
            " FROM books b LEFT JOIN chunks c ON c.book_id = b.id{join}"
            " GROUP BY b.id ORDER BY b.created_at")
    try:
        rows = conn.execute(base.format(
            extra=", b.series, b.series_index, b.world_id, w.name",
            join=" LEFT JOIN worlds w ON w.id = b.world_id")).fetchall()
    except sqlite3.OperationalError:
        try:
            rows = [(*r, None, None) for r in conn.execute(base.format(
                extra=", b.series, b.series_index", join="")).fetchall()]
        except sqlite3.OperationalError:
            rows = [(*r, None, None, None, None) for r in conn.execute(
                base.format(extra="", join="")).fetchall()]
    return [
        {"id": r[0], "title": r[1], "author": r[2], "status": r[3], "chunk_count": r[4],
         "series": r[5], "series_index": r[6], "world_id": r[7], "world": r[8]}
        for r in rows
    ]


def set_series(conn: sqlite3.Connection, book_id: str, series: str | None,
               series_index: float | None) -> bool:
    """Set (or, with None, None, clear) a book's story position. False when
    there is no such book."""
    cur = conn.execute("UPDATE books SET series = ?, series_index = ? WHERE id = ?",
                       (series, series_index, book_id))
    conn.commit()
    return cur.rowcount > 0


def book_rows(conn: sqlite3.Connection) -> dict[str, BookInfo]:
    """Every book's title and story position, by id. Tolerates a library
    that has not been migrated yet (no series columns): the query path may
    open the file read-only as it is, and then no book has a position."""
    try:
        rows = conn.execute("SELECT id, title, series, series_index FROM books").fetchall()
    except sqlite3.OperationalError:
        rows = [(r[0], r[1], None, None)
                for r in conn.execute("SELECT id, title FROM books").fetchall()]
    out = {}
    for r in rows:
        try:  # the reader's chapter numbers, for every label a model is shown
            chapters = tuple((c["seq"], c["number"]) for c in story_chapters(conn, r[0]))
        except sqlite3.OperationalError:
            chapters = ()
        out[r[0]] = BookInfo(title=r[1], series=r[2], series_index=r[3], chapters=chapters)
    return out


def chunks_for_book(conn: sqlite3.Connection, book_id: str, *,
                    story_only: bool = True) -> list[Chunk]:
    """The book's chunks in reading order; by default only those of its story
    sections (front and back matter are never extracted, beaten or loaded).
    A book with no classification is all story."""
    rows = conn.execute(
        "SELECT id, book_id, chapter_seq, scene_seq, seq, text FROM chunks"
        " WHERE book_id = ? ORDER BY chapter_seq, seq",
        (book_id,),
    ).fetchall()
    hidden = non_story_chapters(conn, book_id).get(book_id, set()) if story_only else set()
    return [
        Chunk(
            id=r[0], book_id=r[1], chapter_seq=r[2],
            scene_seq=r[3], seq=r[4], text=r[5],
        )
        for r in rows
        if r[2] not in hidden
    ]


# --- sections: front matter, story, back matter (lore/ingest/matter.py) -------------


def _write_sections(conn: sqlite3.Connection, book_id: str,
                    sections: list[Classified]) -> None:
    """Replace the book's classification, inside the caller's transaction."""
    conn.execute("DELETE FROM sections WHERE book_id = ?", (book_id,))
    conn.executemany(
        "INSERT INTO sections (book_id, chapter_seq, matter, reason, heading)"
        " VALUES (?, ?, ?, ?, ?)",
        [(book_id, s.seq, s.matter, s.reason, s.heading) for s in sections])


def chapter_anchors_of(chapters) -> list[tuple[int, str, int]]:
    """(chapter_seq, kind, start) for parsed chapters whose start is known."""
    out = []
    for c in chapters:
        if getattr(c, "spine_index", None):
            out.append((c.seq, "spine", int(c.spine_index)))
        elif getattr(c, "start_page", None):
            out.append((c.seq, "page", int(c.start_page)))
    return out


def _write_anchors(conn: sqlite3.Connection, book_id: str,
                   anchors: list[tuple[int, str, int]]) -> None:
    conn.execute("DELETE FROM chapter_anchors WHERE book_id = ?", (book_id,))
    conn.executemany(
        "INSERT INTO chapter_anchors (book_id, chapter_seq, kind, start) VALUES (?, ?, ?, ?)",
        [(book_id, seq, kind, start) for seq, kind, start in anchors
         if kind in ("spine", "page") and start > 0])


def chapter_sizes(conn: sqlite3.Connection, book_id: str) -> list[tuple[int, int]]:
    """(chapter_seq, characters of its chunks) in chapter order: the book's text by chapter."""
    return [(int(r[0]), int(r[1] or 0)) for r in conn.execute(
        "SELECT chapter_seq, SUM(LENGTH(text)) FROM chunks WHERE book_id = ?"
        " GROUP BY chapter_seq ORDER BY chapter_seq", (book_id,))]


def anchors_of(conn: sqlite3.Connection, book_id: str) -> tuple[str | None, list[tuple[int, int]]]:
    """(kind, [(chapter_seq, start)] in chapter order) of a book's chapter
    starts; (None, []) for a book ingested before they were recorded."""
    try:
        rows = conn.execute("SELECT chapter_seq, kind, start FROM chapter_anchors"
                            " WHERE book_id = ? ORDER BY chapter_seq", (book_id,)).fetchall()
    except sqlite3.OperationalError:
        return None, []
    if not rows:
        return None, []
    kind = rows[0][1]
    return kind, [(int(r[0]), int(r[2])) for r in rows if r[1] == kind]


def save_sections(conn: sqlite3.Connection, book_id: str,
                  sections: list[Classified]) -> None:
    """Store (replacing) a book's classification."""
    try:
        conn.execute("BEGIN")
        _write_sections(conn, book_id, sections)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def section_rows(conn: sqlite3.Connection, book_id: str) -> list[Classified]:
    """The book's stored classification in order; [] when it has none (or the
    library predates it)."""
    try:
        rows = conn.execute(
            "SELECT chapter_seq, matter, reason, heading FROM sections"
            " WHERE book_id = ? ORDER BY chapter_seq", (book_id,)).fetchall()
    except sqlite3.OperationalError:
        return []
    return [Classified(r[0], r[1], r[2] or "", r[3]) for r in rows]


def non_story_chapters(conn: sqlite3.Connection,
                       book_id: str | None = None) -> dict[str, set[int]]:
    """book id -> the chapter_seqs that are front or back matter (one book's,
    or every book's); {} when nothing is classified."""
    sql = "SELECT book_id, chapter_seq FROM sections WHERE matter <> ?"
    params: tuple = (STORY,)
    if book_id is not None:
        sql += " AND book_id = ?"
        params += (book_id,)
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return {}
    out: dict[str, set[int]] = {}
    for b, seq in rows:
        out.setdefault(b, set()).add(int(seq))
    return out


# A section that only announces a part ("VOLUME TWO", "PART III.", "Book One")
# is a divider, not a chapter: numbered as one, every chapter after it was one
# too high (Monte Cristo's four volume pages put "Chapter 66" at 68). Shorter
# than this (matter.SHORT_CHARS), it has no story of its own.
_DIVIDER = re.compile(r"^(?:volume|vol\.?|part|book)\b", re.IGNORECASE)


def _part_dividers(conn: sqlite3.Connection, book_id: str, rows) -> set[int]:
    """The story sections that are part dividers: a Volume/Part/Book heading
    over (almost) no text."""
    candidates = [r.seq for r in rows
                  if r.matter == STORY and r.heading and _DIVIDER.match(r.heading.strip())]
    if not candidates:
        return set()
    marks = ",".join("?" * len(candidates))
    sizes = dict(conn.execute(
        "SELECT chapter_seq, COALESCE(SUM(LENGTH(text)), 0) FROM chunks"
        f" WHERE book_id = ? AND chapter_seq IN ({marks}) GROUP BY chapter_seq",
        (book_id, *candidates)).fetchall())
    return {seq for seq in candidates if sizes.get(seq, 0) < SHORT_CHARS}


def story_chapters(conn: sqlite3.Connection, book_id: str) -> list[dict]:
    """The book's story chapters in order: `{seq, number, heading}`, numbered
    from 1. `seq` is the chapter_seq a reading position stores. A book with
    no classification counts every chapter that has chunks, unnamed."""
    rows = section_rows(conn, book_id)
    if rows:
        dividers = _part_dividers(conn, book_id, rows)
        story = [(r.seq, r.heading) for r in rows
                 if r.matter == STORY and r.seq not in dividers]
    else:
        story = [(r[0], None) for r in conn.execute(
            "SELECT DISTINCT chapter_seq FROM chunks WHERE book_id = ?"
            " ORDER BY chapter_seq", (book_id,))]
    return [{"seq": seq, "number": i, "heading": heading}
            for i, (seq, heading) in enumerate(story, start=1)]


def story_place(chapters: list[dict], chapter_seq: int) -> dict | None:
    """The last story chapter at or before `chapter_seq` (what a stored
    position means), or None before the first."""
    found = None
    for c in chapters:
        if c["seq"] <= chapter_seq:
            found = c
    return found


def chunks_by_id(conn: sqlite3.Connection, ids: list[str]) -> dict[str, str]:
    """Chunk text for the given ids. Unknown ids are simply absent."""
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT id, text FROM chunks WHERE id IN ({marks})", ids
    ).fetchall()
    return {row[0]: row[1] for row in rows}


def find_books(conn: sqlite3.Connection, ref: str) -> list[dict]:
    """The books a user's reference names: an exact id; else a title,
    ignoring case, exactly; else a title containing the text. One entry is
    a match; several mean the reference is ambiguous; none, unknown."""
    books = list_books(conn)
    ref = ref.strip()
    for matches in (
        [b for b in books if b["id"] == ref],
        [b for b in books if b["title"].casefold() == ref.casefold()],
        [b for b in books if ref and ref.casefold() in b["title"].casefold()],
    ):
        if matches:
            return matches
    return []
