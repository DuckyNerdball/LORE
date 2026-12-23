"""`lore diagnose "<question>"`: why does a question find no passages?

It runs the answer path's own retrieval steps (the question's vector from
`embed_question`, `search_chunks` per scope as `_answer` does, `seed_entities`)
on a library and prints what each step saw, with no LLM call. It reads the
library and never writes it, and it never prints a key or a password: only
which settings are set, and server addresses with any credentials stripped.
"""
from __future__ import annotations

import asyncio
import math
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import urlsplit, urlunsplit

from lore.config import LoreConfig, read_saved_llm
from lore.db.kuzu_store import KuzuStore
from lore.db.lance_store import LanceStore
from lore.extract.embed import DOCUMENT_PREFIX, QUERY_PREFIX
from lore.ingest.registry import list_books
from lore.query.agent import (
    CANDIDATE_K,
    RELEVANCE_FLOOR,
    _cosine,
    make_query_embedder,
)
from lore.query.floor import Floor, library_floor
from lore.query.scope import Scope, resolve_scopes
from lore.query.seed import embed_question, seed_entities
from lore.reading_position import get_position

Embed = Callable[[list[str]], Awaitable[list[list[float]]]]
Out = Callable[[str], None]

# Every LORE_* variable the app reads from the environment (and the compose
# file forwards); which of them are set is printed, never their values.
ENV_VARS = (
    "LORE_DATA_DIR", "LORE_CONFIG", "LORE_SELFHOST", "LORE_MULTI_USER",
    "LORE_OLLAMA_HOST", "LORE_EMBED_BASE_URL", "LORE_EMBED_MODEL", "LORE_EMBED_API_KEY",
    "LORE_LLM_BASE_URL", "LORE_LLM_MODEL", "LORE_LLM_API_KEY", "LORE_DATABASE_URL",
)
_NOT_UNIT = 0.01  # how far from 1 a vector's norm may be before it is flagged
SAMPLES = 3
# A book with passages but fewer entities than this share of them (or none) was
# barely extracted: the extraction model produced almost nothing.
LOW_ENTITIES_PER_CHUNK = 0.02
# The embedding probe: a related query/passage pair must out-score an unrelated
# one by at least this (v1.5: 0.47 apart, v1: 0.43).
PROBE_GAP = 0.15
PROBE_QUERY = "who is Vin"
PROBE_RELATED = ("Vin was a skaa thief, a street urchin who worked for Camon's crew"
                 " and could sense the emotions of others.")
PROBE_UNRELATED = "The recipe calls for two cups of flour and a pinch of salt."


@dataclass(frozen=True)
class BookCounts:
    """What is stored for one book, in each store."""
    book_id: str
    title: str
    chunks: int
    vectors: int | None      # None: no LanceDB
    entities: int | None     # None: no graph to count in
    relations: int | None
    beats: int

    def problems(self) -> list[str]:
        found = []
        if self.vectors is not None and self.vectors != self.chunks:
            found.append(f"chunks ({self.chunks}) and vectors ({self.vectors}) do not match:"
                         " the book is not fully processed (Continue in the Library)")
        if (self.chunks and self.entities is not None
                and self.entities < self.chunks * LOW_ENTITIES_PER_CHUNK):
            found.append(f"{self.chunks} chunks but {self.entities} entities and"
                         f" {self.relations} relations: the extraction model produced almost"
                         " nothing; check LORE_LLM_MODEL")
        return found


def book_counts(conn, lance, kuzu, books: list[dict]) -> list[BookCounts]:
    """Chunk, vector, entity, relation and beat counts per book."""
    entities = kuzu.entity_counts() if kuzu is not None else None
    relations = kuzu.relation_counts() if kuzu is not None else None
    beats = dict(conn.execute("SELECT book_id, COUNT(*) FROM beats GROUP BY book_id").fetchall())
    return [BookCounts(
        b["id"], b["title"],
        conn.execute("SELECT COUNT(*) FROM chunks WHERE book_id = ?", (b["id"],)).fetchone()[0],
        lance.count_chunks(b["id"]) if lance is not None else None,
        entities.get(b["id"], 0) if entities is not None else None,
        relations.get(b["id"], 0) if relations is not None else None,
        beats.get(b["id"], 0)) for b in books]


@dataclass
class Findings:
    """What the steps saw, for the final verdict."""
    counts: list[BookCounts] = field(default_factory=list)
    embed_ok: bool | None = None       # the probe's related pair clearly beat the unrelated one
    embed_error: str | None = None
    floor: Floor | None = None
    scopes: list[str] = field(default_factory=list)  # each scope's verdict line


def safe_url(url: str | None) -> str:
    """An address with any user:password@ removed."""
    if not url:
        return "(none)"
    try:
        parts = urlsplit(url)
        if parts.username or parts.password:
            host = parts.hostname or ""
            if parts.port:
                host += f":{parts.port}"
            return urlunsplit(parts._replace(netloc=host))
    except ValueError:
        return "(unreadable address)"
    return url


def norm(vector) -> float:
    return math.sqrt(sum(float(x) * float(x) for x in vector))


class NoLibrary(Exception):
    """No library to look at, or an ambiguous choice of user (the message says)."""


def _users(config: LoreConfig) -> list[dict]:
    """The central database's users ({id, email, role}), oldest first; [] when
    there is no central database (then the `users/` directories are all we have)."""
    from lore.central.db import database_url, make_engine, make_session_factory
    from lore.central.models import User
    url = database_url(config)
    if url.startswith("sqlite:///") and not Path(url[len("sqlite:///"):]).is_file():
        return []
    engine = make_engine(url)
    try:
        with make_session_factory(engine)() as db:
            return [{"id": u.id, "email": u.email, "role": u.role}
                    for u in db.query(User).order_by(User.created_at).all()]
    finally:
        engine.dispose()


def resolve_library(base: LoreConfig, user: str | None, out: Out) -> LoreConfig:
    """The library to look at: in a self-host or multi-user layout the
    `--user` email's (default the only user, else the admin), else `base`'s."""
    from lore.tenancy import config_for, multi_user_enabled
    root = base.data_dir
    if not multi_user_enabled():
        if user:
            raise NoLibrary("--user only applies to a multi-user layout (LORE_SELFHOST=1).")
        return base
    try:
        known = _users(base)
    except Exception as exc:  # noqa: BLE001 - reported, then the directories are tried
        out(f"(could not read the users from the database: {type(exc).__name__}: {exc})")
        known = []
    dirs = sorted(p.name for p in (root / "users").iterdir()) if (root / "users").is_dir() else []
    if user:
        match = next((u for u in known if u["email"].casefold() == user.strip().casefold()), None)
        if match is None:
            raise NoLibrary(f"no user {user!r}; the users are: "
                            + (", ".join(u["email"] for u in known) or "(none found)"))
        chosen, label = match["id"], match["email"]
    elif len(known) == 1:
        chosen, label = known[0]["id"], known[0]["email"]
    elif known:
        admin = next((u for u in known if u["role"] == "admin"), None)
        if admin is None:
            raise NoLibrary("several users and no admin: pick one with --user "
                            + ", ".join(u["email"] for u in known))
        chosen, label = admin["id"], f"{admin['email']} (the admin; --user picks another)"
    elif len(dirs) == 1:
        chosen, label = dirs[0], f"users/{dirs[0]} (no user database found)"
    elif dirs:
        raise NoLibrary("several libraries under users/ and no user database to say whose: "
                        + ", ".join(dirs))
    else:
        raise NoLibrary(f"no library: {root}/users/ is empty or missing. Is LORE_DATA_DIR"
                        " the data volume (/data in the container)?")
    out(f"library of {label}: {root / 'users' / chosen}")
    return config_for(base, chosen)


def _settings(config: LoreConfig, out: Out) -> None:
    out("== 1. Settings in effect")
    seen = [name for name in ENV_VARS if os.environ.get(name, "").strip()]
    unset = [name for name in ENV_VARS if name not in seen]
    out(f"  LORE_* variables set: {', '.join(seen) or '(none)'}")
    out(f"  LORE_* variables not set or empty: {', '.join(unset) or '(none)'}")
    ollama = config.ollama
    if ollama.embed_base_url:
        key = "key set" if os.environ.get("LORE_EMBED_API_KEY") else "no key"
        out(f"  embeddings: OpenAI-compatible server {safe_url(ollama.embed_base_url)}"
            f" ({key}), model {config.extraction.embed_model_ollama}")
    else:
        out(f"  embeddings: Ollama at {safe_url(ollama.host)},"
            f" model {config.extraction.embed_model_ollama}")
    llm = config.llm
    out(f"  LLM: provider {llm.provider}, model {llm.model or '(none)'},"
        f" address {safe_url(llm.base_url)}")
    saved = read_saved_llm(config.file_config.data_dir)
    out("  provider chosen in the web app (llm.json): "
        + (f"yes ({saved.provider}, model {saved.model or '(default)'},"
           f" address {safe_url(saved.base_url)})" if saved else "no"))
    out(f"  LORE_LLM_BASE_URL / LORE_LLM_MODEL from the environment: "
        f"{safe_url(os.environ.get('LORE_LLM_BASE_URL'))} / "
        f"{os.environ.get('LORE_LLM_MODEL') or '(none)'}")
    out(f"  data directory: {config.data_dir}")


def _libraries(config: LoreConfig, conn, lance, kuzu, out: Out) -> tuple[list[dict], list[BookCounts]]:
    out("== 2. Worlds and books")
    books = list_books(conn)
    if not books:
        out("  no books in this library")
    by_world: dict[object, list[dict]] = {}
    for b in books:
        by_world.setdefault((b["world_id"], b["world"]), []).append(b)
    counts = {c.book_id: c for c in book_counts(conn, lance, kuzu, books)}
    for (_wid, name), group in by_world.items():
        out(f"  world: {name or '(no world)'}")
        for b in group:
            chapters = conn.execute("SELECT COUNT(DISTINCT chapter_seq) FROM chunks"
                                    " WHERE book_id = ?", (b["id"],)).fetchone()[0]
            rows = lance.count_chunks(b["id"]) if lance is not None else "n/a"
            flag = "  <-- no vectors" if rows == 0 and b["chunk_count"] else ""
            out(f"    {b['title']!r} [{b['id']}] status={b['status']} chapters={chapters}"
                f" chunks(sqlite)={b['chunk_count']} chunk rows(lancedb)={rows}{flag}")
            c = counts[b["id"]]
            out(f"      chunks={c.chunks} vectors={_n(c.vectors)} entities={_n(c.entities)}"
                f" relations={_n(c.relations)} beats={c.beats}")
            for problem in c.problems():
                out(f"      <-- {problem}")
    if lance is not None:
        out(f"  lancedb totals: {lance.count('chunks')} chunk rows,"
            f" {lance.count('entities')} entity rows (entities are not stored per book)")
    return books, list(counts.values())


def _n(value) -> str:
    return "n/a" if value is None else str(value)


def _stored_vectors(lance, out: Out) -> int | None:
    out("== 3. Stored vectors")
    if lance is None:
        out("  no LanceDB")
        return None
    sample = lance.sample_chunk_vectors(SAMPLES)
    if not sample:
        out("  no chunk vectors stored")
        return None
    for chunk_id, vec in sample:
        n = norm(vec)
        flag = "" if abs(n - 1) <= _NOT_UNIT else "  <-- NOT unit length"
        out(f"  {chunk_id}: dimension {len(vec)}, norm {n:.4f}{flag}")
    return len(sample[0][1])


def _position(conn, books: list[dict], scopes: list[Scope], out: Out) -> None:
    out("== 4. Reading position")
    worlds = {s.world_id: s.world for s in scopes if s.world_id is not None}
    if not worlds:
        out("  no worlds: no reading position can apply")
        return
    titles = {b["id"]: b["title"] for b in books}
    for wid, name in worlds.items():
        pos = get_position(conn, wid)
        if pos is None:
            out(f"  {name}: none stored (off)")
            continue
        detail = []
        if pos.progress is not None:
            detail += [f"{titles.get(b, b)} at chapter_seq {c}" for b, c in pos.progress.reading]
            detail += [f"{titles.get(b, b)} not started" for b in pos.progress.unread]
        elif pos.book_id:
            detail.append(f"{titles.get(pos.book_id, pos.book_id)} at chapter_seq {pos.chapter}")
        out(f"  {name}: {'ON' if pos.enabled else 'off'}"
            + (f" -- {'; '.join(detail)}" if detail else ""))


def _hits(rows: list[dict], titles: dict[str, str], out: Out) -> None:
    if not rows:
        out("      (no hits)")
    for row in rows[:5]:
        book = str(row.get("book_id", ""))
        out(f"      cos {_cosine(row):.3f}  {titles.get(book, book)!r}"
            f" chapter_seq {row.get('chapter_seq')}")


def verdict(best_unlimited: float | None, best_limited: float | None, limited: bool,
            floor: float = RELEVANCE_FLOOR) -> str:
    """One line on what stops this scope from answering."""
    if best_unlimited is None:
        return "NO CHUNKS: nothing is stored to search in this scope"
    if best_unlimited < floor:
        return (f"ALL BELOW THE FLOOR: the best passage scores {best_unlimited:.3f},"
                f" under {floor}")
    if limited and (best_limited is None or best_limited < floor):
        return ("REMOVED BY THE READING POSITION: the question has near passages"
                f" ({best_unlimited:.3f}) but none within what has been read")
    return f"OK: the best passage scores {best_unlimited:.3f}, over the floor {floor}"


def _unit_cosine(a, b) -> float:
    return sum(x * y for x, y in zip(a, b)) / (norm(a) * norm(b))


async def _embed_probe(embed: Embed, found: Findings, out: Out) -> None:
    """A query-prefixed probe against a document-prefixed related passage and
    an unrelated one, the way the library is embedded and searched. Only a
    server that ignores or mangles the prefixes, or a broken model, fails it."""
    out("== 5. Embedding probe")
    try:
        q, related, unrelated = await embed([QUERY_PREFIX + PROBE_QUERY,
                                             DOCUMENT_PREFIX + PROBE_RELATED,
                                             DOCUMENT_PREFIX + PROBE_UNRELATED])
    except Exception as exc:  # noqa: BLE001 - the whole point is to say why
        found.embed_error = f"{type(exc).__name__}: {exc}"
        out(f"  embedding FAILED: {found.embed_error}")
        return
    near, far = _unit_cosine(q, related), _unit_cosine(q, unrelated)
    found.embed_ok = near - far >= PROBE_GAP
    out(f"  {QUERY_PREFIX}{PROBE_QUERY!r} vs a related passage: {near:.3f},"
        f" vs an unrelated one: {far:.3f}")
    out("  " + ("OK: the related passage scores clearly higher" if found.embed_ok else
                f"<-- the related passage is not at least {PROBE_GAP} above the unrelated one:"
                " the embedding server or model is not separating meaning (wrong model,"
                " prefixes dropped, or an unusable quantization)"))


async def _floor(conn, lance, embed: Embed, model: str | None, found: Findings, out: Out) -> float:
    """The calibrated floor beside the old fixed one; returns the one in force."""
    out("== 6. Relevance floor")
    floor = found.floor = await library_floor(conn, lance, embed, model)
    out(f"  RELEVANCE_FLOOR = {RELEVANCE_FLOOR} (the old fixed floor, measured on Holmes with"
        " nomic-embed-text v1.5)")
    if floor.calibrated:
        out(f"  calibrated floor = {floor.value} for {floor.embed_model}"
            f" ({'stored' if floor.cached else 'measured now'}): off-topic questions score at best"
            f" {max(s for _, s in floor.off_topic):.3f}, plus a margin")
        for probe, best in floor.off_topic:
            out(f"    {best:.3f}  {probe!r}")
    else:
        out(f"  not calibrated ({floor.reason}): the fixed floor {floor.value} is used")
    return floor.value


def final_verdict(found: Findings) -> str:
    """The most likely cause, from the most basic to the most particular."""
    counts = found.counts
    if not counts or not any(c.chunks for c in counts):
        return "NO BOOKS TO SEARCH: the library has no passages. Add a book, or wait for processing."
    if found.embed_error:
        return (f"THE EMBEDDING SERVER FAILED ({found.embed_error}): check LORE_EMBED_BASE_URL,"
                " LORE_EMBED_MODEL and that the server is running.")
    unmatched = [c.title for c in counts if c.vectors is not None and c.vectors != c.chunks]
    if unmatched:
        return ("PASSAGES NOT EMBEDDED: " + ", ".join(map(repr, unmatched))
                + " have chunks without matching vectors. Continue processing them in the Library.")
    if found.embed_ok is False:
        return ("THE EMBEDDINGS DO NOT SEPARATE MEANING: a related passage scored no clearer than"
                " an unrelated one. Check LORE_EMBED_MODEL is a nomic-embed-text model and that"
                " the server is not dropping the search_query:/search_document: prefixes.")
    barely = [c.title for c in counts if c.chunks and c.entities is not None
              and c.entities < c.chunks * LOW_ENTITIES_PER_CHUNK]
    if barely:
        return ("THE EXTRACTION MODEL PRODUCED ALMOST NOTHING: " + ", ".join(map(repr, barely))
                + " have passages but almost no entities, so the graph has nowhere to start."
                " Check LORE_LLM_MODEL (a heavily quantized model may not follow the format);"
                " re-process the book with a stronger one.")
    if found.scopes and all(v.startswith("ALL BELOW") for v in found.scopes):
        return ("THE QUESTION SCORES BELOW THE RELEVANCE FLOOR in every scope: nothing stored is"
                " near it. Rephrase it, or check the question is about a book in this library.")
    if found.scopes and all(v.startswith("REMOVED BY") or v.startswith("ALL BELOW")
                            for v in found.scopes) and any(v.startswith("REMOVED") for v in found.scopes):
        return ("THE READING POSITION HIDES THE ANSWER: tick \"Show spoilers for this question\""
                " or move the reading position.")
    return ("NO CAUSE FOUND IN THE LIBRARY: retrieval works for this question. If the answer is still"
            " empty, the answering model wrote nothing from the passages: check LORE_LLM_MODEL"
            " and the server log's `empty answer:` line.")


async def _question(question: str, embed: Embed, lance, kuzu, config: LoreConfig,
                    scopes: list[Scope], free: list[Scope], titles: dict[str, str],
                    stored_dim: int | None, floor: float, found: Findings, out: Out) -> None:
    out("== 7. The question")
    try:
        vector = await embed_question(question, embed)
    except Exception as exc:  # noqa: BLE001 - the whole point is to say why
        out(f"  embedding FAILED: {type(exc).__name__}: {exc}")
        return
    n = norm(vector)
    flag = "" if abs(n - 1) <= _NOT_UNIT else "  <-- NOT unit length (cosine below assumes it is)"
    out(f"  question vector: dimension {len(vector)}, norm {n:.4f}{flag}")
    if stored_dim is not None and stored_dim != len(vector):
        out(f"  <-- dimension {len(vector)} differs from the stored vectors' {stored_dim}")
    out(f"  floor in force = {floor}")
    for scope, unrestricted in zip(scopes, free):
        out(f"  scope: {scope.world or 'whole library'}"
            f" ({'reading position on' if scope.position is not None else 'no reading position'})")
        out("    within the reading position:" if scope.position is not None else "    hits:")
        limited = search_in(lance, vector, scope)
        _hits(limited, titles, out)
        every = limited
        if scope.position is not None:
            out("    without the reading position:")
            every = search_in(lance, vector, unrestricted)
            _hits(every, titles, out)
        best = lambda rows: max((_cosine(r) for r in rows), default=None)  # noqa: E731
        line = verdict(best(every), best(limited), scope.position is not None, floor)
        found.scopes.append(line)
        out("    verdict: " + line)
    out("== 8. Seeds")
    if kuzu is None:
        out("  no graph to read seeds from")
        return
    for scope in scopes:
        try:
            seeds = await seed_entities(question, lance, kuzu, embed, vector=vector,
                                        book_ids=scope.books)
        except Exception as exc:  # noqa: BLE001
            out(f"  {scope.world or 'whole library'}: seeding FAILED: {type(exc).__name__}: {exc}")
            continue
        out(f"  {scope.world or 'whole library'}: {len(seeds)} starting entities")
        for s in seeds:
            out(f"    {s.name} ({s.kind}) score {s.score:.3f}")


def search_in(lance, vector: list[float], scope: Scope) -> list[dict]:
    from lore.query.retrieval import search_chunks
    return search_chunks(lance, vector, CANDIDATE_K, book_ids=scope.books)


def diagnose(config: LoreConfig, question: str, *, embed: Embed | None = None,
             out: Out = print) -> None:
    """Print the report for `question` on the library `config` points at.
    `embed` is the raw query embedder (default: the configured one)."""
    _settings(config, out)
    if not (config.sqlite_path.is_file() and config.lancedb_dir.is_dir()):
        out(f"== no library at {config.data_dir}: lore.db or lancedb/ is missing")
        return
    conn = sqlite3.connect(f"file:{config.sqlite_path}?mode=ro", uri=True)
    kuzu = None
    graph = config.kuzu_dir / "graph"
    try:
        lance = LanceStore(config.lancedb_dir)
        if graph.exists():
            try:
                kuzu = KuzuStore(graph, read_only=True)
            except RuntimeError as exc:
                out(f"(graph not readable: {exc})")
        books, found = _libraries(config, conn, lance, kuzu, out)
        report = Findings(counts=found)
        stored_dim = _stored_vectors(lance, out)
        scopes = resolve_scopes(conn)
        free = resolve_scopes(conn, spoilers=True)
        _position(conn, books, scopes, out)
        owned = embed is None
        embedder = make_query_embedder(config) if owned else None

        async def go() -> None:
            try:
                run_embed = embed or embedder.embed
                await _embed_probe(run_embed, report, out)
                floor = await _floor(conn, lance, run_embed,
                                     config.extraction.embed_model_ollama, report, out)
                await _question(question, run_embed, lance, kuzu, config,
                                scopes, free, {b["id"]: b["title"] for b in books},
                                stored_dim, floor, report, out)
                out("== 9. Verdict")
                out("  " + final_verdict(report))
            finally:
                if embedder is not None:
                    await embedder.aclose()

        asyncio.run(go())
    finally:
        if kuzu is not None:
            kuzu.close()
        conn.close()
