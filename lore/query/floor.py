"""The relevance floor, calibrated to a library and its embedding model.

A question whose nearest passage scores below the floor is answered `empty`:
nothing in the library is about it. Every embedding model scores on its own
scale (Ollama's nomic-embed-text v1.5 puts a related passage near 0.8; the v1
GGUF served by llama.cpp puts it near 0.67), so one fixed number is right for
one model only. The floor here is measured instead: a few questions that
cannot be about any book are embedded the way a real question is, the best
score each gets against the library is taken, and the floor sits a margin over
the highest of them. The geometry is the original measurement's (Holmes, v1.5:
off-topic best 0.568, floor 0.62, margin 0.052), so v1.5 lands near 0.62.

Only local embedding calls and one vector search per probe; no LLM. The result
is kept in the library's database, per embedding model, and measured again
when the model changes or a book is added or removed.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass
from typing import Awaitable, Callable

from lore.extract.embed import QUERY_PREFIX
from lore.query.retrieval import search_chunks

log = logging.getLogger(__name__)

Embed = Callable[[list[str]], Awaitable[list[list[float]]]]

# The floor when a library cannot be measured (no model name, too few
# passages, the embedder failing): the value measured 2026-09-16 on the Holmes
# library with v1.5.
DEFAULT_FLOOR = 0.62
# Above the highest off-topic best: 0.62 - 0.568 on Holmes with v1.5.
MARGIN = 0.052
# However odd a library, the floor stays where a real question can pass and
# nonsense cannot: v1.5 puts real questions at 0.68 and up, off-topic at 0.57.
MIN_FLOOR, MAX_FLOOR = 0.40, 0.75
# Fewer passages than this and an off-topic probe has little to be near, so its
# best score says nothing about the model: use the default.
MIN_CHUNKS = 30
# Questions no book is about (the original measurement's: bread dough, a linked
# list, tomato fertiliser, nonsense).
OFF_TOPIC_PROBES = (
    "How do I knead bread dough?",
    "How do I reverse a linked list?",
    "What is the best fertiliser for tomatoes?",
    "zqxjkv nonsense that matches nothing",
)


@dataclass(frozen=True)
class Floor:
    """`value` is the floor to use; `calibrated` False means `DEFAULT_FLOOR`
    stands in (`reason` says why). `off_topic` is each probe's best score."""
    value: float
    calibrated: bool
    embed_model: str | None = None
    off_topic: tuple[tuple[str, float], ...] = ()
    reason: str | None = None
    cached: bool = False


def floor_from(best_scores) -> float:
    """The floor for these off-topic best scores: their maximum plus MARGIN, kept in range."""
    return round(min(MAX_FLOOR, max(MIN_FLOOR, max(best_scores) + MARGIN)), 3)


def _fallback(model: str | None, reason: str) -> Floor:
    return Floor(DEFAULT_FLOOR, False, model, reason=reason)


def _signature(conn: sqlite3.Connection) -> tuple[str, int]:
    """What the measurement depends on besides the model: the passages stored
    (per book) and the probes. Changes when a book is added or removed."""
    rows = conn.execute("SELECT book_id, COUNT(*) FROM chunks GROUP BY book_id"
                        " ORDER BY book_id").fetchall()
    text = json.dumps([[b, n] for b, n in rows]) + "\n".join(OFF_TOPIC_PROBES)
    return hashlib.sha1(text.encode()).hexdigest(), sum(n for _, n in rows)


def _cosine(row: dict) -> float:
    return 1 - float(row.get("_distance", float("inf"))) / 2


async def measure(lance, embed: Embed) -> tuple[tuple[str, float], ...]:
    """Each off-topic probe's best cosine against the whole library, embedded
    with QUERY_PREFIX like a question (the prefix is applied here, once)."""
    vectors = await embed([QUERY_PREFIX + p for p in OFF_TOPIC_PROBES])
    return tuple((probe, max((_cosine(r) for r in search_chunks(lance, v, 5)),
                             default=float("-inf")))
                 for probe, v in zip(OFF_TOPIC_PROBES, vectors))


def _read(conn: sqlite3.Connection, model: str, signature: str) -> Floor | None:
    try:
        row = conn.execute("SELECT floor, probes FROM relevance_floor"
                           " WHERE embed_model = ? AND signature = ?",
                           (model, signature)).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    probes = tuple((p, float(s)) for p, s in json.loads(row[1]))
    return Floor(float(row[0]), True, model, probes, cached=True)


def _store(conn: sqlite3.Connection, floor: Floor, signature: str) -> None:
    try:
        conn.execute(
            "INSERT OR REPLACE INTO relevance_floor (embed_model, signature, floor, probes)"
            " VALUES (?, ?, ?, ?)",
            (floor.embed_model, signature, floor.value, json.dumps(floor.off_topic)))
        conn.commit()
    except sqlite3.Error as exc:  # a read-only library (lore diagnose): measured each time
        log.debug("relevance floor not stored: %s", exc)


async def library_floor(conn: sqlite3.Connection, lance, embed: Embed,
                        embed_model: str | None) -> Floor:
    """THE relevance floor for this library under this embedding model: the one
    accessor every use goes through. Cached; measured when the model or the
    books changed; DEFAULT_FLOOR (with a reason) when it cannot be measured."""
    if not embed_model:
        return _fallback(embed_model, "the embedding model is unknown")
    signature, chunks = _signature(conn)
    if chunks < MIN_CHUNKS:
        return _fallback(embed_model, f"only {chunks} passages, fewer than {MIN_CHUNKS}")
    cached = _read(conn, embed_model, signature)
    if cached is not None:
        return cached
    try:
        probes = await measure(lance, embed)
    except Exception as exc:  # noqa: BLE001 - the question's own embedding reports the failure
        log.warning("relevance floor not measured (%s: %s); using %s",
                    type(exc).__name__, exc, DEFAULT_FLOOR)
        return _fallback(embed_model, f"the probes could not be embedded ({type(exc).__name__})")
    if not probes or any(s == float("-inf") for _, s in probes):
        return _fallback(embed_model, "the probes found no passages")
    floor = Floor(floor_from(s for _, s in probes), True, embed_model, probes)
    _store(conn, floor, signature)
    log.info("relevance floor for %s: %.3f (off-topic best %.3f)", embed_model, floor.value,
             max(s for _, s in probes))
    return floor
