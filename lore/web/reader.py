"""The reader's view of a book: its chapters, and one chapter's text in
reading order, built from the stored chunks (no model, no network).

Chunks overlap by a couple of sentences, so each chunk after the first of a
scene has the text it shares with its predecessor taken off. Paragraph breaks
are not stored (the chunker collapses whitespace), so a block is one chunk's
worth of text; `scene_break` marks where an explicit scene marker stood.
"""
from __future__ import annotations

import bisect
import logging
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

from lore.ingest.matter import (_LONG, _WS, STORY, Classified, _notice, matter_only, reclassify, split_paragraphs,
                                toc_run)
from lore.ingest.registry import chapter_sizes, save_sections, section_rows, story_chapters

log = logging.getLogger(__name__)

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


def chapter_list(conn: sqlite3.Connection, book_id: str,
                 inbox_dir: Path | None = None) -> tuple[list[dict], list[dict]] | None:
    """The book's story chapters `{seq, number, heading}` and, apart, its front
    and back matter `{seq, heading, matter}` (the ingester's classification:
    licence pages, contents, an index); None for no such book."""
    title = book_title(conn, book_id)
    if title is None:
        return None
    if inbox_dir is not None:
        _settle_front_matter(conn, book_id, inbox_dir)
    story = story_chapters(conn, book_id)
    seqs = {c["seq"] for c in story}
    # How long each is, in characters: the reader's page count is estimated from them.
    sizes = dict(chapter_sizes(conn, book_id))
    # A section with no text of its own (a title page) has nothing to open, so it is not listed.
    matter = [{"seq": r.seq, "heading": r.heading, "matter": r.matter}
              for r in section_rows(conn, book_id) if r.matter != STORY and r.seq not in seqs and r.seq in sizes]
    return ([{**c, "chars": sizes.get(c["seq"], 0)} for c in story],
            sorted(({**m, "chars": sizes.get(m["seq"], 0)} for m in matter), key=lambda m: m["seq"]))


def _settle_front_matter(conn: sqlite3.Connection, book_id: str, inbox_dir: Path) -> None:
    """Store the classification of a book ingested before `classify_book` judged a leading chapter that holds
    only a copyright page or a contents list: the one place that numbering is decided (`story_chapters`)."""
    # A book with no stored classification counts every chapter that has chunks as story.
    rows = section_rows(conn, book_id) or [Classified(c["seq"], STORY, "", None) for c in story_chapters(conn, book_id)]
    row = conn.execute("SELECT file_path FROM books WHERE id = ?", (book_id,)).fetchone()
    path = stored_file(inbox_dir, row[0] if row else None)
    chapters = _chapters_of(path) if path else {}
    if not rows or not chapters:
        return
    settled = reclassify(rows, {seq: [t for t, _ in paras] for seq, paras in chapters.items()})
    if settled != rows:
        save_sections(conn, book_id, settled)


def _chapters_of(path: Path) -> dict[int, list[tuple[str, bool]]]:
    try:
        return _epub_chapters(str(path), path.stat().st_mtime)
    except Exception:  # noqa: BLE001 - a book that cannot be re-read is listed as classified
        log.warning("reader: could not re-read %s", path.name, exc_info=True)
        return {}


_HEADING = 2      # the short lines kept just above the first prose: a chapter label and its title


def story_start(paragraphs: list[tuple[str, bool]], headings: frozenset[str] = frozenset()) -> int:
    """Where the story begins in a chapter that opens with front matter (an ebook whose first section holds
    a copyright page, or a table of contents, before chapter 1): the paragraph of the chapter label above the first
    prose. 0 when the chapter does not open that way (no notice or contents list before its first prose), so no
    real text is ever skipped."""
    texts = [t for t, _ in paragraphs]
    first = next((i for i, t in enumerate(texts) if len(t) >= _LONG and not _notice(t)), None)
    if first is None:
        return 0
    start = first
    while start > 0 and first - start < _HEADING and len(texts[start - 1]) < 60 and not _notice(texts[start - 1]):
        start -= 1
    if not (any(_notice(t) for t in texts[:first]) or toc_run(texts[:start], headings)):
        return 0
    return start


_ANCHOR_LEN = 60       # characters of a chunk used to find where it starts
_MIN_ANCHORED = 0.6    # the share of a chapter's chunks that must be found for its own paragraphs to be used


def stored_file(inbox_dir: Path, file_path: str | None) -> Path | None:
    """The book's uploaded file in this library's inbox (named by the stored
    path's file name only, so a path from elsewhere never leaves the inbox)."""
    if not file_path:
        return None
    path = inbox_dir / Path(file_path).name
    return path if path.is_file() else None


@lru_cache(maxsize=3)
def _epub_chapters(path: str, mtime: float) -> dict[int, list[tuple[str, bool]]]:
    """chapter seq -> its paragraphs `(text, scene_break_before)`, read by the
    ingester's own EPUB parser, so the seq is the one the chunks carry."""
    from lore.ingest.epub import parse_epub
    return {chapter.seq: split_paragraphs(chapter.text) for chapter in parse_epub(Path(path)).chapters}


def paragraphs_for(path: Path | None, seq: int, rows: list) -> dict | None:
    """The chapter's own paragraphs and where each chunk starts in them, or
    None (PDF, missing file, a chapter that does not line up): the caller then
    serves the chunk blocks. `rows` are the chunks `(id, scene_seq, text)`."""
    if path is None or path.suffix.lower() != ".epub":
        return None
    try:
        paras = _epub_chapters(str(path), path.stat().st_mtime).get(seq)
    except Exception:  # noqa: BLE001 - a book that cannot be re-read is served from its chunks
        log.warning("reader: could not re-read %s", path.name, exc_info=True)
        return None
    if not paras:
        return None
    starts, whole, pos = [], "", 0
    for text, _ in paras:
        starts.append(pos)
        whole += text + " "
        pos = len(whole)
    anchors: list[dict | None] = []
    cursor = 0
    for chunk_id, _scene, text in rows:
        probe = _WS.sub(" ", text).strip()[:_ANCHOR_LEN]
        at = whole.find(probe, cursor) if probe else -1
        if at < 0:
            anchors.append(None)
            continue
        cursor = at + 1
        i = bisect.bisect_right(starts, at) - 1
        anchors.append({"chunk_id": chunk_id, "paragraph": i, "offset": at - starts[i]})
    found = sum(a is not None for a in anchors)
    if not rows or found / len(rows) < _MIN_ANCHORED:
        return None
    last = {"paragraph": 0, "offset": 0}  # a chunk not found starts where the one before it did
    filled = []
    for (chunk_id, _s, _t), a in zip(rows, anchors):
        last = a or {**last, "chunk_id": chunk_id}
        filled.append({"chunk_id": chunk_id, "paragraph": last["paragraph"], "offset": last["offset"]})
    return {"paragraphs": [{"text": t, "scene_break": b} for t, b in paras], "anchors": filled,
            "story_start": story_start(paras)}


def chapter_text(conn: sqlite3.Connection, book_id: str, seq: int,
                 inbox_dir: Path | None = None) -> dict | None:
    """One chapter (by its chapter_seq) as ordered blocks; None when the book
    or the chapter does not exist. With the uploaded EPUB at hand it also has
    the book's own `paragraphs` and the `anchors` of each chunk in them;
    otherwise `paragraphs` is None and the blocks are all there is."""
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
    own = None
    if inbox_dir is not None:
        row = conn.execute("SELECT file_path FROM books WHERE id = ?", (book_id,)).fetchone()
        own = paragraphs_for(stored_file(inbox_dir, row[0] if row else None), seq, rows)
    return {
        "paragraphs": own["paragraphs"] if own else None,
        "anchors": own["anchors"] if own else [],
        "story_start": own["story_start"] if own else 0,
        "book_id": book_id, "book_title": title, "seq": seq,
        "number": here["number"] if here else None,
        "heading": here["heading"] if here else None,
        "prev": story[index - 1]["seq"] if index else None,
        "next": story[index + 1]["seq"] if index is not None and index + 1 < len(story) else None,
        "blocks": blocks,
    }
