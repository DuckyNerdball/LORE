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

from lore.ingest.matter import STORY, _notice
from lore.ingest.registry import chapter_sizes, section_rows, story_chapters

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
    story = story_chapters(conn, book_id)
    seqs = {c["seq"] for c in story}
    matter = [{"seq": r.seq, "heading": r.heading, "matter": r.matter}
              for r in section_rows(conn, book_id) if r.matter != STORY and r.seq not in seqs]
    # A leading "chapter" that is only a copyright page is front matter, whatever the
    # classification said; the story is then numbered from its first real chapter.
    if inbox_dir is not None and story:
        row = conn.execute("SELECT file_path FROM books WHERE id = ?", (book_id,)).fetchone()
        path = stored_file(inbox_dir, row[0] if row else None)
        chapters = _chapters_of(path) if path else {}
        titles = frozenset(c["heading"].casefold() for c in story if c["heading"])
        while story and chapters.get(story[0]["seq"]) and matter_only([t for t, _ in chapters[story[0]["seq"]]], titles):
            first = story.pop(0)
            matter.append({"seq": first["seq"], "heading": first["heading"], "matter": "front"})
        story = [{**c, "number": i} for i, c in enumerate(story, start=1)]
    # How long each is, in characters: the reader's page count is estimated from them.
    sizes = dict(chapter_sizes(conn, book_id))
    return ([{**c, "chars": sizes.get(c["seq"], 0)} for c in story],
            sorted(({**m, "chars": sizes.get(m["seq"], 0)} for m in matter), key=lambda m: m["seq"]))


def _chapters_of(path: Path) -> dict[int, list[tuple[str, bool]]]:
    try:
        return _epub_chapters(str(path), path.stat().st_mtime)
    except Exception:  # noqa: BLE001 - a book that cannot be re-read is listed as classified
        log.warning("reader: could not re-read %s", path.name, exc_info=True)
        return {}


_LONG = 300       # a paragraph this long is prose, not a title page or a notice
_HEADING = 2      # the short lines kept just above the first prose: a chapter label and its title


_TITLE = re.compile(r"^(?:(?:chapter|part|book|volume|letter|canto|section)\s+[\divxlc]+\b|[\divxlc]+[.)]\s+\S)", re.I)
_TOC_LINE = 90    # a contents line is short
_TOC_MIN = 4      # fewer lines than this is a heading, not a list


def _is_toc_line(text: str, headings: frozenset[str]) -> bool:
    return len(text) < _TOC_LINE and (bool(_TITLE.match(text)) or text.casefold() in headings)


def toc_run(paragraphs: list[str], headings: frozenset[str] = frozenset()) -> int:
    """How many opening paragraphs are a table of contents: a run of short lines, most of which are chapter titles
    ("Chapter 12. The Pardon", "IV. A Storm") or the book's own chapter headings (`headings`, case-folded). A label
    line ("CONTENTS", "VOLUME ONE") may stand in the run. 0 when there is no such run."""
    end, hits, lines = 0, 0, 0
    for i, text in enumerate(paragraphs):
        if len(text) >= _TOC_LINE:
            break
        lines += 1
        if _is_toc_line(text, headings):
            hits += 1
            end = i + 1
    return end if hits >= _TOC_MIN and hits * 10 >= lines * 6 else 0


def matter_only(paragraphs: list[str], headings: frozenset[str] = frozenset()) -> bool:
    """A chapter of nothing but a copyright page, a title page, a notice or a table of contents:
    some paragraph is a notice (copyright, ISBN, all rights reserved...) and
    the little prose there is amounts to under two paragraphs of narrative; or the whole
    chapter is a list of chapter titles."""
    prose = sum(len(t) for t in paragraphs if len(t) >= _LONG and not _notice(t))
    if toc_run(paragraphs, headings) >= len(paragraphs) - 1 and prose == 0:
        return True
    if not any(_notice(t) for t in paragraphs):
        return False
    return prose < 2 * _LONG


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


_WS = re.compile(r"\s+")
_SCENE = re.compile(r"^(\*\*\*|---|###)$")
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
    out: dict[int, list[tuple[str, bool]]] = {}
    for chapter in parse_epub(Path(path)).chapters:
        paras: list[tuple[str, bool]] = []
        brk = False
        for raw in re.split(r"\n\s*\n", re.sub(r"(?m)^[ \t]*(\*\*\*|---|###)[ \t]*$", r"\n\n\1\n\n", chapter.text)):
            text = _WS.sub(" ", raw).strip()
            if not text:
                continue
            if _SCENE.match(text):
                brk = True
                continue
            paras.append((text, brk))
            brk = False
        out[chapter.seq] = paras
    return out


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
