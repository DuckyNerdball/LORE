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
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import urlsplit, urlunsplit

from lore.config import LoreConfig, read_saved_llm
from lore.db.kuzu_store import KuzuStore
from lore.db.lance_store import LanceStore
from lore.ingest.registry import list_books
from lore.query.agent import (
    CANDIDATE_K,
    RELEVANCE_FLOOR,
    _cosine,
    make_query_embedder,
)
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
    out("  local model saved on the admin page (llm.json): "
        + (f"yes ({saved.model} at {safe_url(saved.base_url)})" if saved else "no"))
    out(f"  LORE_LLM_BASE_URL / LORE_LLM_MODEL from the environment: "
        f"{safe_url(os.environ.get('LORE_LLM_BASE_URL'))} / "
        f"{os.environ.get('LORE_LLM_MODEL') or '(none)'}")
    out(f"  data directory: {config.data_dir}")


def _libraries(config: LoreConfig, conn, lance, out: Out) -> list[dict]:
    out("== 2. Worlds and books")
    books = list_books(conn)
    if not books:
        out("  no books in this library")
    by_world: dict[object, list[dict]] = {}
    for b in books:
        by_world.setdefault((b["world_id"], b["world"]), []).append(b)
    for (_wid, name), group in by_world.items():
        out(f"  world: {name or '(no world)'}")
        for b in group:
            chapters = conn.execute("SELECT COUNT(DISTINCT chapter_seq) FROM chunks"
                                    " WHERE book_id = ?", (b["id"],)).fetchone()[0]
            rows = lance.count_chunks(b["id"]) if lance is not None else "n/a"
            flag = "  <-- no vectors" if rows == 0 and b["chunk_count"] else ""
            out(f"    {b['title']!r} [{b['id']}] status={b['status']} chapters={chapters}"
                f" chunks(sqlite)={b['chunk_count']} chunk rows(lancedb)={rows}{flag}")
    if lance is not None:
        out(f"  lancedb totals: {lance.count('chunks')} chunk rows,"
            f" {lance.count('entities')} entity rows (entities are not stored per book)")
    return books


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


def verdict(best_unlimited: float | None, best_limited: float | None, limited: bool) -> str:
    """One line on what stops this scope from answering."""
    if best_unlimited is None:
        return "NO CHUNKS: nothing is stored to search in this scope"
    if best_unlimited < RELEVANCE_FLOOR:
        return (f"ALL BELOW THE FLOOR: the best passage scores {best_unlimited:.3f},"
                f" under {RELEVANCE_FLOOR}")
    if limited and (best_limited is None or best_limited < RELEVANCE_FLOOR):
        return ("REMOVED BY THE READING POSITION: the question has near passages"
                f" ({best_unlimited:.3f}) but none within what has been read")
    return f"OK: the best passage scores {best_unlimited:.3f}, over the floor {RELEVANCE_FLOOR}"


async def _question(question: str, embed: Embed, lance, kuzu, config: LoreConfig,
                    scopes: list[Scope], free: list[Scope], titles: dict[str, str],
                    stored_dim: int | None, out: Out) -> None:
    out("== 5. The question")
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
    out(f"  RELEVANCE_FLOOR = {RELEVANCE_FLOOR}")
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
        out("    verdict: " + verdict(best(every), best(limited), scope.position is not None))
    out("== 6. Seeds")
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
        books = _libraries(config, conn, lance, out)
        stored_dim = _stored_vectors(lance, out)
        scopes = resolve_scopes(conn)
        free = resolve_scopes(conn, spoilers=True)
        _position(conn, books, scopes, out)
        owned = embed is None
        embedder = make_query_embedder(config) if owned else None

        async def go() -> None:
            try:
                await _question(question, embed or embedder.embed, lance, kuzu, config,
                                scopes, free, {b["id"]: b["title"] for b in books},
                                stored_dim, out)
            finally:
                if embedder is not None:
                    await embedder.aclose()

        asyncio.run(go())
    finally:
        if kuzu is not None:
            kuzu.close()
        conn.close()
