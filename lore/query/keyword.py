"""Keyword (BM25) search over passage text, to sit beside vector search.

Vector search ranks by meaning and misses passages whose words match the
question but whose overall topic does not -- one line about Carlyle in a
passage about Holmes's ignorance of astronomy. BM25 ranks by the
question's own rare words and finds those. On the dev set's 96 key facts
(evals/answer_quality), fusing the two put the gold passage in the top 10
for 63% of facts against vector search's 52%, and in the top 20 for 77%
against 68%.

The index is SQLite FTS5, built in memory from the catalog's chunks on
each search session: ~1,100 chunks and 1.5 MB on the current library,
built in well under a second. A library much larger than that wants a
persisted FTS table maintained at ingest instead.
"""
from __future__ import annotations

import re
import sqlite3
from typing import Collection

from lore.ingest.registry import non_story_chapters
from lore.query import visible
from lore.resolve.entityhood import is_boilerplate_chunk

# Words too common to say anything about a passage; FTS5 itself has no
# stopword list, and with OR-ed terms a single "the" matches everything.
_STOP = frozenset("""
a an the and or but of to in on at by for from with as is are was were be been
has have had do does did this that these those it its he him his she her they
them their what who whom whose which when where why how each every one both into
than then there not no so novel novels book books story stories chapter
""".split())
_WORD = re.compile(r"[a-z]+")

# Reciprocal-rank fusion's damping constant: the standard 60 (Cormack et
# al., 2009), not tuned here. It keeps one list's top rank from swamping
# the other's.
RRF_K = 60


def _fts_quote(term: str) -> str:
    """Quote a token for FTS5 MATCH, doubling embedded double quotes."""
    return '"' + term.replace('"', '""') + '"'


def query_terms(text: str) -> list[str]:
    """The question's content words, lowercased, first occurrence order."""
    return list(dict.fromkeys(
        w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2))


class KeywordIndex:
    """BM25 over every chunk in the catalog, read once at construction."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._db = sqlite3.connect(":memory:")
        self._db.execute(
            "CREATE VIRTUAL TABLE c USING fts5(id UNINDEXED, book_id UNINDEXED,"
            " chapter_seq UNINDEXED, text)")
        # Front and back matter (a contents page, a licence) is no story.
        matter = non_story_chapters(conn)
        self._db.executemany(
            "INSERT INTO c VALUES (?, ?, ?, ?)",
            (row for row in conn.execute(
                "SELECT id, book_id, chapter_seq, text FROM chunks")
             if not is_boilerplate_chunk(row[3])
             and row[2] not in matter.get(row[1], ())))

    def search(self, text: str, limit: int, book_id: str | None = None,
               book_ids: Collection[str] | None = None) -> list[tuple[str, str, int]]:
        """(chunk_id, book_id, chapter_seq) of the best BM25 matches for any
        of `text`'s content words, best first, within one book or within
        `book_ids` (a world's) when given. No content words, no hits.
        `book_ids` may be a reading position's `VisibleBooks`: a book read only
        up to a chapter then yields nothing past it (also with `book_id`)."""
        terms = query_terms(text)
        if not terms or limit <= 0:
            return []
        scoped = _where(book_id, book_ids)
        if scoped is None:
            return []
        where, args = scoped
        # Each term quoted, so a word FTS5 treats as syntax (AND, NEAR) is
        # searched as a word.
        match = " OR ".join(f'"{t}"' for t in terms)
        rows = self._db.execute(
            "SELECT id, book_id, chapter_seq FROM c WHERE c MATCH ?" + where
            + " ORDER BY bm25(c) LIMIT ?", (match, *args, limit))
        return [(str(i), str(b), int(s)) for i, b, s in rows]

    def search_together(self, groups, limit: int,
                        book_ids: Collection[str] | None = None) -> list[tuple[str, str, int]]:
        """Like `search`, for passages that hold a word of EVERY group (each group
        the words of one name): (chunk_id, book_id, chapter_seq), best first."""
        groups = [[w for w in g if w] for g in groups]
        if len(groups) < 2 or not all(groups) or limit <= 0:
            return []
        scoped = _where(None, book_ids)
        if scoped is None:
            return []
        where, args = scoped
        match = " AND ".join("(" + " OR ".join(_fts_quote(w) for w in g) + ")" for g in groups)
        rows = self._db.execute(
            "SELECT id, book_id, chapter_seq FROM c WHERE c MATCH ?" + where
            + " ORDER BY bm25(c) LIMIT ?", (match, *args, limit))
        return [(str(i), str(b), int(s)) for i, b, s in rows]

    def count(self, term: str, book_ids: Collection[str] | None = None) -> int:
        """How many passages (within `book_ids`, as `search` reads it) hold the
        word `term`: how rare it is in the books."""
        scoped = _where(None, book_ids)
        if scoped is None or not term.strip():
            return 0
        where, args = scoped
        row = self._db.execute("SELECT count(*) FROM c WHERE c MATCH ?" + where,
                               (_fts_quote(term), *args)).fetchone()
        return int(row[0]) if row else 0

    def size(self, book_ids: Collection[str] | None = None) -> int:
        """How many passages there are (within `book_ids`, as `search` reads it)."""
        scoped = _where(None, book_ids)
        if scoped is None:
            return 0
        where, args = scoped
        row = self._db.execute("SELECT count(*) FROM c WHERE 1" + where, args).fetchone()
        return int(row[0]) if row else 0

    def close(self) -> None:
        self._db.close()


def _where(book_id: str | None, book_ids: Collection[str] | None) -> tuple[str, list] | None:
    """The SQL filter (and its arguments) for one book or a set of books, the
    chapter caps of a reading position included; None when the set is empty."""
    if book_ids is not None and book_id is None:
        if not book_ids:
            return None
        marks = ",".join("?" * len(book_ids))
        where, args = f" AND book_id IN ({marks})", sorted(book_ids)
    else:
        where, args = (" AND book_id = ?", [book_id]) if book_id else ("", [])
    if visible.capped(book_ids):
        for cap_book, cap_chapter in sorted(book_ids.caps.items()):
            where += " AND NOT (book_id = ? AND CAST(chapter_seq AS INTEGER) > ?)"
            args = [*args, cap_book, cap_chapter]
    return where, args


def fused(cosines: dict[str, float], keyword_ranked: list[str]) -> dict[str, float]:
    """chunk_id -> reciprocal-rank-fusion score of vector and keyword ranks.

    Every chunk in `cosines` (the candidates, with their cosine to the
    question) is ranked by cosine; a chunk the keyword search also found
    adds its keyword rank's share. Higher is better, as with a cosine, so
    the result drops in wherever a part's relevance map is expected.
    """
    by_vector = sorted(cosines, key=lambda c: (-cosines[c], c))
    keyword_rank = {c: i + 1 for i, c in enumerate(keyword_ranked)}
    return {
        c: 1 / (RRF_K + i + 1)
        + (1 / (RRF_K + keyword_rank[c]) if c in keyword_rank else 0.0)
        for i, c in enumerate(by_vector)
    }
