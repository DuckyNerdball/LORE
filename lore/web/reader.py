"""The reader's view of a book: its chapters, and one chapter's text in
reading order, built from the stored chunks (no model, no network).

Chunks overlap by a couple of sentences, so each chunk after the first of a
scene has the text it shares with its predecessor taken off. Paragraph breaks
are not stored (the chunker collapses whitespace), so a block is one chunk's
worth of text; `scene_break` marks where an explicit scene marker stood.
"""
from __future__ import annotations

import sqlite3

from lore.ingest.registry import story_chapters

_MIN_OVERLAP = 12  # a shorter shared edge is more likely a coincidence than an overlap


def _trim_overlap(prev: str, text: str) -> str:
    """`text` without its leading part that `prev` already ends with."""
    top = min(len(prev), len(text) - 1)
    for k in range(top, _MIN_OVERLAP - 1, -1):
        if prev.endswith(text[:k]):
            return text[k:].lstrip()
    return text


def book_title(conn: sqlite3.Connection, book_id: str) -> str | None:
    row = conn.execute("SELECT title FROM books WHERE id = ?", (book_id,)).fetchone()
    return row[0] if row else None


def chapter_list(conn: sqlite3.Connection, book_id: str) -> list[dict] | None:
    """The book's story chapters `{seq, number, heading}`; None for no such book."""
    title = book_title(conn, book_id)
    if title is None:
        return None
    return story_chapters(conn, book_id)


def chapter_text(conn: sqlite3.Connection, book_id: str, seq: int) -> dict | None:
    """One chapter (by its chapter_seq) as ordered blocks; None when the book
    or the chapter does not exist."""
    title = book_title(conn, book_id)
    if title is None:
        return None
    rows = conn.execute(
        "SELECT id, scene_seq, text FROM chunks WHERE book_id = ? AND chapter_seq = ?"
        " ORDER BY scene_seq, seq", (book_id, seq)).fetchall()
    if not rows:
        return None
    blocks: list[dict] = []
    prev_text, prev_scene = "", None
    for chunk_id, scene, text in rows:
        new_scene = prev_scene is not None and scene != prev_scene
        body = text if (prev_scene is None or new_scene) else _trim_overlap(prev_text, text)
        prev_text, prev_scene = text, scene
        if body.strip():
            blocks.append({"chunk_id": chunk_id, "text": body, "scene_break": new_scene})
    story = story_chapters(conn, book_id)
    index = next((i for i, c in enumerate(story) if c["seq"] == seq), None)
    here = story[index] if index is not None else None
    return {
        "book_id": book_id, "book_title": title, "seq": seq,
        "number": here["number"] if here else None,
        "heading": here["heading"] if here else None,
        "prev": story[index - 1]["seq"] if index else None,
        "next": story[index + 1]["seq"] if index is not None and index + 1 < len(story) else None,
        "blocks": blocks,
    }
