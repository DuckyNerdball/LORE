"""Orchestration only. Every stage lives in its own module; this file
decides which of the spec's four outcomes a question landed in, and which
model does each of the two LLM jobs.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass, field, replace
from itertools import zip_longest
from typing import Awaitable, Callable, Collection

from pydantic import BaseModel

from lore.config import LoreConfig
from lore.extract.embed import QUERY_PREFIX
from lore.inference.gemini import GeminiClient
from lore.inference.providers import factory as providers
from lore.inference.ollama import OllamaProvider
from lore.ingest.registry import book_rows, list_books
from lore.query import deep as deep_module
from lore.query import recap as recap_module
from lore.query import storymap as storymap_module
from lore.query import scene as scene_module
from lore.query import visible as visible_module
from lore.query import processing as processing_module
from lore.query import interpret as interpret_module
from lore.query import judge as judge_module
from lore.query import decompose as decompose_module
from lore.query.decompose import (
    DEPTHS, plan as decompose_plan, resolve_depth, retrieval_parts,
)
from lore.query.events import EDGES_PER_PART_CAP, OnEvent, edge_key, emit
from lore.query.keyword import KeywordIndex, fused
from lore.query import floor as floor_module
from lore.query.models import (
    BELOW_FLOOR, NO_CLAIMS, NO_ENTITIES, NO_PASSAGES, NOT_LINKED, READING_POSITION,
    Alternate, Answer, EdgeRow, EmptyReason, Evidence, SeedEntity,
)
from lore.query.seed import (
    embed_question,
    load_name_index,
    named_entity_ids,
    named_seeds,
    seed_entities,
)
from lore.resolve.normalize import normalize_name
from lore.query.retrieval import books_named, search_chunks, title_names, without_titles
from lore.query.scope import Scope, resolve_scopes, union
from lore.query.select import select_template
from lore.query.subgraph import (
    assemble_ranked,
    passages_from_chunks,
    relevance,
    run_template,
)
from lore.query.synthesize import (
    CHECK_SKIPPED_NOTE, REFUSAL, synthesize, synthesize_parts, validated_verdicts,
)
from lore.query.templates import MAX_EVIDENCE_CHARS
from lore.query.viewpoint import load_viewpoint
from lore.query import timeline as timeline_module
from lore.query import codexslice
from lore.query import hubselect

Embed = Callable[[list[str]], Awaitable[list[list[float]]]]
Generate = Callable[[str, type[BaseModel]], Awaitable[BaseModel]]

GRAPH_EMPTY_NOTE = (
    "the graph had no relationships for this question — "
    "answered from passages alone"
)

# Selection must be reproducible: temperature 0 AND seed 0 (see
# lore/graph/adjudicate.py for why temperature alone was not enough).
SELECTION_OPTIONS = {"temperature": 0, "seed": 0}
# Synthesis also needs room. Ollama's default context is 4096, and a prompt
# past num_ctx is cut from the START with no API error -- the instructions
# and question vanish. 12288 holds the largest measured prompt, a structural
# worst case (~6.5k) and the 4096-token output budget (Phase 3 Task 7 note).
SYNTHESIS_OPTIONS = {"temperature": 0, "seed": 0, "num_ctx": 12288}
# Per request. On CPU (the only safe Ollama mode on this machine) Task 7b's
# real synthesis calls took 23-170 s at num_ctx 12288, and three of eight
# exceeded the provider's 120 s default, which would turn a slow answer
# into `ask failed: ReadTimeout`. 600 s is what the measured runs used.
OLLAMA_TIMEOUT_S = 600.0
# How many facts a template may return: the CANDIDATE POOL, which is ranked
# against the question before the evidence budget (MAX_EVIDENCE_CHARS) cuts
# it. Truncating inside Cypher happens before relevance is known, so the
# pool should be the whole neighbourhood, not a sample of it. 250 is set
# above the largest single-entity degree in the graph, so no one-entity
# template truncates for any entity: measured 2026-09-16 on the Gemini-built
# Holmes graph (958 distinct facts), the biggest hub, Mr. Sherlock Holmes,
# has 225 facts (128 in The Sign of the Four, 97 in A Study in Scarlet), and
# across_books for him at 250 returns all 225 in ~25 ms. across_books reads
# `limit` per book; the others read it in total, so a two-entity or two-hop
# pool can still be cut on a larger graph. Ranking 250 passages is one
# LanceDB lookup and 250 dot products.
CANDIDATE_LIMIT = 250
# Below this, nothing in the library is about the question: answer `empty`
# without selecting or synthesising. Vector search always returns SOME
# nearest chunk, so without a floor `empty` was unreachable and nonsense got
# a graph traversal. Value = cosine of the question to its nearest chunk
# (1 - squared_L2/2 on unit vectors). Measured 2026-09-16 on the Holmes
# library, nomic-embed-text with QUERY_PREFIX:
#   the 8 acceptance questions: 0.676 (lowest, "Who owned the steam launch
#     Aurora?"), 0.722, 0.736, 0.740, 0.742, 0.759, 0.765, 0.771
#   off-topic: 0.568 (bread dough), 0.558 ("zqxjkv nonsense that matches
#     nothing"), 0.508 (tomato fertiliser), 0.507 (reversing a linked list)
# A clean gap of 0.108 with nothing in it; 0.62 sits near its middle, 0.056
# under the lowest real question and 0.052 over the highest off-topic one.
# Twelve questions on one library is a small sample, and short questions
# score lowest, so re-measure before moving this on another corpus.
#
# That one number is right for one embedding model only (v1 GGUF scores lower
# throughout), so it is the fallback: the floor in force is
# `floor_module.library_floor`, measured per library and model from off-topic
# probes with the same margin (lore/query/floor.py).
RELEVANCE_FLOOR = floor_module.DEFAULT_FLOOR
log = logging.getLogger(__name__)
# How many nearest passages --baseline answers from, and so how many every
# graph answer is also given, per sub-question (Task 10d): Task 10a found
# 31% of the gold chunks in the vector top 8 never reached the graph
# evidence. The same k and the same question vector as the baseline.
VECTOR_K = 5
# How many candidates the graph path takes per sub-question from EACH of
# vector search and keyword search (lore/query/keyword.py); the evidence
# budget, not this, decides how many reach the prompt. The answer-quality
# work (evals/answer_quality) found 22 of the 43 key facts missing from
# the evidence ranked within the vector top 30 -- VECTOR_K cut them off --
# and keyword search finds facts vector search ranks past 100. Each part
# then ranks its candidates by the two ranks fused (keyword.fused): ranked
# by cosine alone, the extra candidates lose to the same passages as
# before. 0 for KEYWORD_K turns keyword search off.
# Round 3 (2026-10-07) did not adopt either: 20 candidates raised dev-set
# key facts 45 -> 54 but the held-out set fell 52 -> 48, and keyword
# search only traded facts for others inside a full evidence budget. Both
# stay at today's behaviour until a change passes the held-out check.
CANDIDATE_K = VECTOR_K
KEYWORD_K = 0
# A part scoped to a book but with no usable entity seed, or whose template
# found fewer than WEAK_EVIDENCE distinct passages, has nothing for the graph
# to add ("What drives the villains in A Study in Scarlet?" names no
# character). Only then does it also take SCOPED_K candidates from EACH of
# vector and keyword search over the book it names. Round 3 rejected a
# global CANDIDATE_K increase; this widens nothing for a part the graph
# already answers.
SCOPED_K = 12
WEAK_EVIDENCE = 5
# Subtracted from the relevance of a chunk of ANOTHER book in a scoped part's
# ranking: cosines are within [-1, 1], so it puts them below every in-book chunk.
SCOPE_PENALTY = 2.0
# The evidence budget when Gemini writes the answer. MAX_EVIDENCE_CHARS
# (12,000) was sized for the local 3B's 12,288-token context and stays the
# Ollama budget. On the Holmes library the median chunk is ~1,473 chars, so
# 12,000 holds ~8 passages: 2 per part for a 4-part question, and Task 10a
# found gold cut by the budget at a median 0.014 cosine below the line.
# 36,000 holds ~24 median passages: 6 per part at 4 parts, 12 at 2.
# Request size: ~9k tokens of passages (~4 chars/token), plus relationship
# lines, instructions and the answer, keeps the one synthesis call under
# ~20k tokens and a whole ask (decomposition, up to 4 selections, synthesis)
# near 25k -- about a tenth of the Lite tier's free per-minute token
# allowance, so the 15 RPM ceiling, not tokens, still bounds throughput.
GEMINI_EVIDENCE_CHARS = 36_000


def evidence_budget(provider: str) -> int:
    """Characters of passages synthesis may read, by who writes the answer."""
    return GEMINI_EVIDENCE_CHARS if provider == "gemini" else MAX_EVIDENCE_CHARS


@dataclass(frozen=True)
class QueryModels:
    """The query side's models: one embedder and two generate callables.

    Two callables, not one, because the jobs differ. Each runs on the local
    model (selection with SELECTION_OPTIONS, synthesis with
    SYNTHESIS_OPTIONS) or on Gemini, as `[lore.selection]` and
    `[lore.synthesis]` say. `selection_model` and `synthesis_model` name the
    model that answered that step's most recent call.

    `decompose` splits the question into parts; it runs on the synthesis
    provider at temperature 0. None means no decomposition: every question
    is one part. `evidence_chars` is the evidence budget, which follows the
    synthesis provider (`evidence_budget`).

    `check` judges each kept claim against the passage it cites, in one
    batched call per answer (Task 12). It runs on the synthesis provider
    too, at temperature 0 and on the same client, so its requests land in
    the same budget the rest of the answer spends. None means the answer is
    composed straight from the quote-checked claims, as before.
    """

    embed: Embed
    select: Generate
    synthesize: Generate
    synthesis_model: Callable[[], str | None]
    aclose: Callable[[], Awaitable[None]]
    selection_model: Callable[[], str | None]
    decompose: Generate | None = field(default=None)
    evidence_chars: int = MAX_EVIDENCE_CHARS
    check: Generate | None = field(default=None)
    write: Generate | None = field(default=None)
    # The viewpoint text (lore/query/viewpoint.py) an interpretive answer
    # follows. None: the packaged default is read when it is needed.
    viewpoint: str | None = field(default=None)
    # Deep answers (deep.py): False when the day's requests have reached the
    # answer reserve, so no further section is started. None: never asked.
    spend_ok: Callable[[], bool] | None = field(default=None)
    # The embedding model's name: what the relevance floor is measured for, and
    # named in an empty answer's reason. None: unknown, the default floor applies.
    embed_model: str | None = field(default=None)


@dataclass(frozen=True)
class QueryEmbedder:
    embed: Embed
    aclose: Callable[[], Awaitable[None]]
    # Exposed so `make_query_models` can point its generators at the same one.
    provider: OllamaProvider


def make_query_embedder(
    config: LoreConfig, *, ollama: OllamaProvider | None = None
) -> QueryEmbedder:
    """The local query embedder alone, with no Gemini key or client needed.

    Callers that only embed (the MCP `vector_search` tool, which is
    documented as spending no Gemini budget) must use this, never
    `make_query_models`: that builds the whole stack and refuses without a
    key whenever selection or synthesis is on Gemini.

    Deliberately NOT the one from `lore.graph.adjudicate.make_ollama_pair`:
    that applies DOCUMENT_PREFIX, and a query embedded with the document
    prefix retrieves worse without ever erroring. This one adds no prefix;
    QUERY_PREFIX is applied exactly once, in `seed.embed_question`, and
    `answer_question` embeds each question once and reuses that vector, so
    it is never doubled.

    An injected `ollama` is the caller's to share; `aclose` closes whichever
    provider is in use, once.
    """
    local = ollama if ollama is not None else OllamaProvider(
        config.ollama, timeout=OLLAMA_TIMEOUT_S
    )

    async def embed(texts: list[str]) -> list[list[float]]:
        return await local.embed(texts, model=config.extraction.embed_model_ollama)

    return QueryEmbedder(embed, local.aclose, local)


def make_query_models(
    config: LoreConfig,
    api_key: str | None = None,
    *,
    ollama: OllamaProvider | None = None,
    gemini: GeminiClient | None = None,
    recorder: Callable[[str], None] | None = None,
    credentials=None,
) -> QueryModels:
    """Build the query side's models. `ollama`/`gemini` are for tests.

    The embedder comes from `make_query_embedder`, which carries the warning
    about `make_ollama_pair`'s DOCUMENT_PREFIX embedder and about QUERY_PREFIX
    being applied exactly once, in `seed.embed_question`.

    With either step on "gemini" and neither a key nor a client, this raises
    rather than quietly using the local model: that would hide the quality
    drop the user opted out of.

    When both steps are on Gemini they share ONE client (an injected
    `gemini` is always shared), so per-model throttling and the RPM budget
    are counted once and `aclose` closes it once. Only two different
    `models` lists get two clients, because a client's cascade is fixed.

    `credentials` (lore.inference.providers.factory) names the user's
    provider. On Gemini (or None) everything above holds unchanged. On Claude
    or OpenAI each remote call site gets its own model from the factory, with
    its role's model and effort: decomposition and the check run on the
    `fast` role, the claims and the prose on the `writer` role.
    """
    remote_steps = [name for name, section in (("selection", config.selection),
                                               ("synthesis", config.synthesis))
                    if section.provider == "gemini"]
    if (credentials is None and remote_steps and gemini is None
            and providers.active_provider(config) != providers.GEMINI):
        credentials = providers.credentials(config)  # local mode's [lore.llm]
    other = credentials is not None and credentials.provider != providers.GEMINI
    if other:
        api_key = credentials.key
    if remote_steps and gemini is None and not api_key:
        # Checked before any client opens, so a refusal leaks nothing.
        sections = " and ".join(f"[lore.{name}]" for name in remote_steps)
        raise ValueError(f'{sections} provider = "gemini" needs an API key')
    embedder = make_query_embedder(config, ollama=ollama)
    # The one provider the embedder built (or was given): generators share it.
    local = embedder.provider
    remotes: dict[tuple[str, ...], GeminiClient] = {}
    sites: dict[str, object] = {}  # Claude or OpenAI: one model per call site

    def remote(models: list[str], site: str = "synthesize") -> GeminiClient:
        if gemini is not None:
            return gemini
        if other:
            if site not in sites:
                sites[site] = providers.build(credentials, config, site,
                                              gemini_models=models)
            return sites[site]
        key = tuple(models)
        if key not in remotes:
            remotes[key] = GeminiClient(api_key, models=models, recorder=recorder)
        return remotes[key]

    embed = embedder.embed

    if config.selection.provider == "gemini":
        selector = remote(config.selection.models, "select")

        async def select(prompt: str, schema: type[BaseModel]) -> BaseModel:
            return await selector.generate_json(prompt, schema)

        def selection_model() -> str | None:
            return selector.last_model
    else:
        async def select(prompt: str, schema: type[BaseModel]) -> BaseModel:
            return await local.generate(prompt, schema, options=SELECTION_OPTIONS)

        def selection_model() -> str | None:
            return config.ollama.model

    if config.synthesis.provider == "gemini":
        writer = remote(config.synthesis.models)

        async def synthesize_with(prompt: str, schema: type[BaseModel], *,
                                  avoid: str | None = None) -> BaseModel:
            # `avoid`: the model whose reply was malformed (deep.Spend retries once).
            if avoid:
                return await writer.generate_json(prompt, schema, avoid=avoid)
            return await writer.generate_json(prompt, schema)

        # The synthesis client and cascade; generate_json runs at temperature 0.
        decompose_with = synthesize_with
        check_with = write_with = synthesize_with
        if other:
            decompose_with = _json_call(remote(config.synthesis.models, "decompose"))
            check_with = _json_call(remote(config.synthesis.models, "check"))
            write_with = _json_call(remote(config.synthesis.models, "write"))

        def synthesis_model() -> str | None:
            return writer.last_model
    else:
        async def synthesize_with(prompt: str, schema: type[BaseModel], *,
                                  avoid: str | None = None) -> BaseModel:
            return await local.generate(prompt, schema, options=SYNTHESIS_OPTIONS)

        async def decompose_with(prompt: str, schema: type[BaseModel]) -> BaseModel:
            # A short prompt, deterministic like selection.
            return await local.generate(prompt, schema, options=SELECTION_OPTIONS)

        check_with = write_with = synthesize_with

        def synthesis_model() -> str | None:
            return config.ollama.model

    opened = ([gemini] if gemini is not None and remote_steps
              else list(remotes.values()) + list(sites.values()))

    async def aclose() -> None:
        try:
            for client in opened:
                await client.aclose()
        finally:
            await local.aclose()

    # Loaded now, so a missing or empty file is an error before any request is
    # spent; only an interpretive answer reads it.
    viewpoint = (load_viewpoint(config.answers.viewpoint)
                 if decompose_module.INTERPRETIVE else None)
    return QueryModels(embed, select, synthesize_with, synthesis_model, aclose,
                       selection_model, decompose=decompose_with, viewpoint=viewpoint,
                       embed_model=config.extraction.embed_model_ollama,
                       evidence_chars=evidence_budget(config.synthesis.provider),
                       # On Gemini, the same callable as synthesis: same
                       # client, same cascade, same temperature 0, and so the
                       # same request bookkeeping. On Claude or OpenAI, each
                       # its own call site (role and effort).
                       check=check_with, write=write_with)


def _json_call(model):
    async def call(prompt: str, schema: type[BaseModel], *,
                   avoid: str | None = None) -> BaseModel:
        return await model.generate_json(prompt, schema)
    return call


async def _select(question, seeds, models: QueryModels):
    """select_template(), plus the model that chose, read when it chose.

    Read straight after the call, not at the end: with both steps on one
    Gemini client, synthesis moves the client's `last_model` afterwards.
    """
    chosen_by = None

    async def generate(prompt: str, schema: type[BaseModel]) -> BaseModel:
        nonlocal chosen_by
        result = await models.select(prompt, schema)
        chosen_by = models.selection_model()
        return result

    call = await select_template(question, seeds, generate, limit=CANDIDATE_LIMIT)
    return call, chosen_by


async def _synthesize(question, evidence, models: QueryModels, *,
                      sub_questions=None, **kwargs) -> Answer:
    """synthesize() -- or synthesize_parts() when `sub_questions` is given --
    with Answer.model set only if a model was actually asked."""
    asked = False

    async def generate(prompt: str, schema: type[BaseModel]) -> BaseModel:
        nonlocal asked
        asked = True
        return await models.synthesize(prompt, schema)

    # ORPHAN_REPAIR asks the day's reserve before its one extra round.
    kwargs.setdefault("spend_ok", getattr(models, "spend_ok", None))
    if sub_questions is None:
        answer = await synthesize(question, evidence, generate, check=models.check,
                                  write=models.write, **kwargs)
    else:
        answer = await synthesize_parts(question, sub_questions, evidence, generate,
                                        check=models.check, write=models.write, **kwargs)
    return replace(answer, model=models.synthesis_model() if asked else None)


async def _vector_answer(lance, question, vector, models, titles, *, mode,
                         note, books=None, book_ids=None) -> Answer:
    passages = passages_from_chunks(search_chunks(lance, vector, VECTOR_K,
                                                  book_ids=book_ids))
    evidence = Evidence(edges=(), passages=passages, truncated=False)
    return await _synthesize(question, evidence, models, mode=mode, note=note,
                             book_titles=titles, books=books)


def _keyword_hits(conn: sqlite3.Connection, parts: list[str],
                  scopes: list[list[Scope]] | None = None) -> list[list[tuple[str, str, int]]]:
    """Each part's keyword-search candidates, one index for all parts.

    `scopes[i]` are the scopes part i runs in; its hits are each scope's own
    best matches, interleaved by rank so no world's hits all come first.
    Without `scopes` every part searches the whole library."""
    if KEYWORD_K <= 0:
        return [[] for _ in parts]
    index = KeywordIndex(conn)
    try:
        if scopes is None:
            return [index.search(part, KEYWORD_K) for part in parts]
        return [_interleaved([index.search(part, KEYWORD_K, book_ids=scope.books)
                              for scope in running])
                for part, running in zip(parts, scopes)]
    finally:
        index.close()


def _interleaved(lists: list[list]) -> list:
    """One from each list per turn, in list order."""
    if len(lists) == 1:
        return lists[0]
    return [item for turn in zip_longest(*lists) for item in turn if item is not None]


def _scoped_candidates(lance, conn: sqlite3.Connection, part: str,
                       vector: list[float], book_ids: list[str],
                       visible=None) -> list[tuple[str, str, int]]:
    """(chunk_id, book_id, chapter_seq) of a part's candidates drawn from the
    books it names: the SCOPED_K nearest story chunks of each, then the
    SCOPED_K best keyword matches in each. The weak-evidence path only.
    `visible` (a reading position's books) keeps each book to what is read."""
    out: list[tuple[str, str, int]] = []
    index = KeywordIndex(conn)
    cap = visible if visible_module.capped(visible) else None
    try:
        for book_id in book_ids:
            for row in search_chunks(lance, vector, SCOPED_K, book_id=book_id, book_ids=cap):
                out.append((str(row["chunk_id"]), book_id,
                            int(row.get("chapter_seq", 0))))
            out += index.search(part, SCOPED_K, book_id=book_id, book_ids=cap)
    finally:
        index.close()
    return out


def _cosine(row: dict) -> float:
    # Squared L2 on unit vectors -> cosine; a row with no distance is farthest.
    # Unit because LORE normalizes every embedding (lore/db/unit_vectors.py).
    return 1 - float(row.get("_distance", float("inf"))) / 2


def _retrieval(plan) -> list:
    """What the question retrieves for (decompose.retrieval_parts): each part,
    and for an interpretive part its lenses in place of itself, within the
    part budget. [] without a plan, or with INTERPRETIVE off."""
    if plan is None or not decompose_module.INTERPRETIVE:
        return []
    return retrieval_parts(plan.parts)


async def _parts(question, vector, models: QueryModels, kuzu,
                 book_ids: Collection[str] | None = None, history=None, position=None):
    """(retrieval part, its vector) pairs, whether decomposition succeeded, and
    the Plan (each part's kind and lenses, and the planned depth). The plan is
    None when decomposition did not run or failed: every part is then factual
    and the depth is `focused`. A retrieval part is a part of the question, or
    a lens of an interpretive part (which has no retrieval of its own). A part
    identical to the question reuses its vector; the others are embedded
    together in one call.

    With `history` the plan may carry a standalone rewrite of the question
    (decompose.FOLLOWUPS); it is embedded in that same call and its vector
    returned with it: (pairs, decomposed, plan, (question, vector)), the
    question the answer is for and its vector."""
    planned = None
    if models.decompose is not None:
        # The graph's books, not the registry's: only those can be searched,
        # and "in each novel" should split into exactly those.
        if book_ids is None:
            graphed = sorted({str(row[0]) for row in kuzu.execute(
                "MATCH (b:Book) RETURN b.title") if row[0]})
        else:  # only the world's books: never split into another world's
            graphed = sorted({str(row[1]) for row in kuzu.execute(
                "MATCH (b:Book) RETURN b.id, b.title")
                if row[1] and row[0] in book_ids})
        # `history` only when given: a decomposer call without it is unchanged.
        # `history` and `position` only when given: a call without them is unchanged.
        planned = await decompose_plan(question, models.decompose, book_titles=graphed,
                                       **({"history": history} if history else {}),
                                       **({"position": position} if position else {}))
    decomposed = planned is not None
    rparts = _retrieval(planned)
    asked = planned.standalone if planned is not None and planned.standalone else question
    parts = ([r.question for r in rparts] if rparts
             else planned.questions if planned is not None else [question])
    fresh = list(dict.fromkeys(([asked] if asked != question else [])
                               + [part for part in parts if part != question]))
    vectors = {question: vector}
    if fresh:
        vectors.update(zip(fresh, await models.embed([QUERY_PREFIX + p for p in fresh])))
    return ([(part, vectors[part]) for part in parts], decomposed, planned,
            (asked, vectors[asked]))


def _reading_place(scopes: list[Scope]) -> str | None:
    """Where the reader is ("up to chapter 9 (Heading) of <book>"), for the
    decomposer (decompose.POSITION_AWARE); None with no reading position."""
    places = [s.position.place() for s in scopes if s.position is not None]
    return "; ".join(places) or None


# The check step's detail when its verdicts were not applied: the call
# raised, or validated_verdicts rejected the reply. Either way synthesis
# kept every claim and said so in the note.
CHECK_UNVERIFIED = "couldn't verify \u2014 claims kept"


class _AnswerSteps:
    """Announces the faithfulness check as a step. Writing ends, and
    checking begins, exactly when the check is called; the step closes once
    synthesis returns, with a detail decided from the final outcome --
    verdicts are reported only when synthesis actually applied them."""

    def __init__(self, on_event: OnEvent) -> None:
        self.on_event = on_event
        self.ran = False
        self.composed = False
        self.reply = None
        self.closed = False

    def wrap(self, models: QueryModels) -> QueryModels:
        if models.write is not None:
            write = models.write

            async def composing(prompt, schema):
                self.composed = True
                emit(self.on_event, "step", name="write", state="done", part=None, detail=None)
                emit(self.on_event, "step", name="compose", state="start", part=None, detail=None)
                return await write(prompt, schema)

            models = replace(models, write=composing)
        if models.check is None:
            return models
        check = models.check

        async def announced(prompt, schema):
            self.ran = True
            if not self.composed:
                emit(self.on_event, "step", name="write", state="done", part=None,
                     detail=None)
            emit(self.on_event, "step", name="check", state="start", part=None,
                 detail=None)
            self.reply = await check(prompt, schema)
            return self.reply

        return replace(models, check=announced)

    def close(self, answer: Answer | None) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            if self.ran:
                self._close_check(answer)
        finally:
            if self.composed:
                n = len(answer.prose) if answer is not None else 0
                prose = answer is not None and answer.answer_style == "prose" and n
                emit(self.on_event, "step", name="compose", state="done", part=None,
                     detail=(f"{n} sentence{'s' if n != 1 else ''}" if prose
                             else "fell back to facts"))

    def _close_check(self, answer: Answer | None) -> None:
        detail = CHECK_UNVERIFIED
        applied = (answer is not None and self.reply is not None
                   and CHECK_SKIPPED_NOTE not in (answer.note or ""))
        items = getattr(self.reply, "judgements", None)
        verdicts = (validated_verdicts(self.reply, len(items))
                    if applied and isinstance(items, list) else None)
        if verdicts is not None:
            dropped = sum(not supported for supported, _ in verdicts)
            detail = "all supported" if not dropped else f"{dropped} not supported"
        emit(self.on_event, "step", name="check", state="done", part=None, detail=detail)


_CheckSteps = _AnswerSteps


@dataclass
class _ScopeContext:
    """What one scope (a world, or the whole library) reads for a question:
    its own name index, book titles and the names the question gives in it."""

    scope: Scope
    titles: dict[str, str]
    names: object
    book_names: frozenset[str]
    named_in_question: list[str]


def _scope_context(scope: Scope, kuzu, question: str,
                   titles: dict[str, str]) -> _ScopeContext:
    mine = {b: t for b, t in titles.items() if scope.allows(b)}
    names = load_name_index(kuzu, scope.books)
    # A title asked about as its namesake (title_reading) names someone: its
    # node is a seed like any other, not a node made from the title.
    asked = namesake(kuzu, question, mine, names)
    own = asked.book_id if asked is not None and asked.reading == NAMESAKE else None
    return _ScopeContext(scope, mine, names,
                         title_names(t for b, t in mine.items() if b != own),
                         named_entity_ids(question, names))


def _dedupe(items) -> list:
    return list(dict.fromkeys(items))


async def _deep(conn, kuzu, lance, question, models, vector, plan, scopes, nearest, titles,
                books, on_event, floor) -> Answer | None:
    """The deep answer (deep.py), or None when it does not apply: the question
    is about more than one world (or none), or the planner gave no section. The
    caller then answers in the ordinary way."""
    live = [si for si in range(len(scopes))
            if max((_cosine(row) for row in nearest[(si, tuple(vector))]),
                   default=float("-inf")) >= floor]
    if len(live) != 1:
        return None
    scope = scopes[live[0]]
    ctx = _scope_context(scope, kuzu, question, titles)
    named = books_named(question, ctx.titles)
    return await deep_module.answer_deep(
        conn, kuzu, lance, question, models, scope=scope, titles=ctx.titles, books=books,
        vector=vector, plan=plan, named_ids=ctx.named_in_question, book_names=ctx.book_names,
        book_ids=visible_module.restrict(scope.books, named) if named else None,
        on_event=on_event)


async def _storymap(conn, kuzu, lance, question, models, vector, scopes, nearest, titles,
                    books, on_event, floor, kind: str = "factual") -> Answer | None:
    """The story-map answer (storymap.py), or None when it does not apply: the
    question is about more than one world (or none near it), or the story map
    path found nothing to write. The caller then answers in the ordinary way."""
    live = [si for si in range(len(scopes))
            if max((_cosine(row) for row in nearest[(si, tuple(vector))]),
                   default=float("-inf")) >= floor]
    if len(live) != 1:
        return None
    scope = scopes[live[0]]
    ctx = _scope_context(scope, kuzu, question, titles)
    named = books_named(question, ctx.titles)
    return await storymap_module.answer_storymap(
        conn, kuzu, lance, question, models, scope=scope, titles=ctx.titles, books=books,
        named_ids=ctx.named_in_question, book_ids=named or None, kind=kind, on_event=on_event,
        retrieved=[(r["chunk_id"], r["book_id"], int(r["chapter_seq"]))
                   for r in nearest[(live[0], tuple(vector))]])


# The words a stretch of the story goes by: "summarise the book so far" asks
# about the stretch, not about a node a graph may have called "Book".
STRETCH_WORDS = "story plot book books series volume part chapter chapters"


def about_a_subject(question: str, recap, names, titles: dict[str, str]) -> bool:
    """Whether the question names a person or thing as its subject ("tell me
    everything about X", "who is X", "what has happened to X"): then it is about
    that subject, never a recap, whatever the decomposer said. A recap is about
    the story or a stretch of it, so a name that is the stretch's own (a word
    for a stretch, inside a book's title, or in the event the stretch starts
    from) does not count."""
    own = set(named_entity_ids(f"{STRETCH_WORDS} {recap.since} {recap.book}", names))
    asked = named_entity_ids(without_titles(question, titles.values()), names)
    return any(entity_id not in own for entity_id in asked)


# A book title can also be a name in the story: a hero called the Lord of
# Ashmere in "The Lord of Ashmere". Only then does the question's wording say
# which it asks about: the book (story wording; a recap may answer it) or the
# namesake (subject wording; never a recap). Story wording that asks for an
# account of the book outright comes first; "so far" and "since" only say the
# book when nothing names a subject ("what has happened to X so far").
# Neither: the decomposer decides, as for any other question.
BOOK, NAMESAKE = "book", "namesake"
_STORY_FORM = re.compile(
    r"\b(?:catch(?:ing)? (?:me |us )?up|recap\w*|summar(?:is|iz|y)\w*|remind me"
    r"|(?:story|plot) of|what (?:has |had )?happen(?:s|ed) in)\b", re.I)
_SUBJECT_FORM = re.compile(
    r"\b(?:who(?:'s|\u2019s|\s+(?:is|was|are|were)\b)|tell me (?:everything |all |more )?about"
    r"|everything about|what (?:has |had )?happen(?:s|ed) to|what do (?:we|you|i) know about"
    r"|describe)", re.I)
_SPAN_FORM = re.compile(r"\b(?:so far|since)\b", re.I)


def title_reading(question: str) -> str | None:
    """BOOK, NAMESAKE or None (the wording says neither), for a question naming
    a book whose title is also a name in the story."""
    if _STORY_FORM.search(question):
        return BOOK
    if _SUBJECT_FORM.search(question):
        return NAMESAKE
    return BOOK if _SPAN_FORM.search(question) else None


# The kinds a title's namesake can be: someone or somewhere the story is about.
# A node of another kind with the title's name is the title itself, mentioned
# in the text (seed._entities), and no namesake.
NAMESAKE_KINDS = ("Character", "Faction", "Place")


@dataclass(frozen=True)
class Namesake:
    """A book the question names whose title is also the name (or an alias) of
    `entity_id`. `name` is the entity's name when it is the title's own words,
    else the title: an alias never reveals a name the reader may not know yet.
    `reading` is title_reading's."""

    book_id: str
    title: str
    entity_id: str
    name: str
    reading: str | None


def namesake(kuzu, question: str, titles: dict[str, str], names) -> Namesake | None:
    """The first book named in `question` (of `titles`) whose title, or the
    title without its leading article, is a name or alias in `names`; None
    when no named title doubles as one."""
    for book_id in books_named(question, titles):
        ids = names.ids_named(titles[book_id])
        if not ids:
            continue
        rows = {row[0]: row for row in kuzu.execute(
            "MATCH (e:Entity) WHERE e.id IN $ids RETURN e.id, e.name, e.kind",
            {"ids": list(ids)})}
        for entity_id in ids:
            row = rows.get(entity_id)
            if row is None or row[2] not in NAMESAKE_KINDS:
                continue
            title = titles[book_id]
            name = str(row[1] or "")
            same = normalize_name(name) == normalize_name(title)
            return Namesake(book_id, title, entity_id, name if same else title,
                            title_reading(question))
    return None


def _alternate(conn, kuzu, question: str, scopes: list[Scope], answer: Answer) -> Alternate | None:
    """The other reading of a question naming a book whose title doubles as a
    name: answered about the namesake, recap the book instead; answered about
    the book (a recap, or an answer that does not seed the title's node),
    ask about the namesake instead. Each question is worded to route there."""
    titles = {book["id"]: book["title"] for book in list_books(conn)}
    for scope in scopes:
        mine = {b: t for b, t in titles.items() if scope.allows(b)}
        if not books_named(question, mine):
            continue
        found = namesake(kuzu, question, mine, load_name_index(kuzu, scope.books))
        if found is None:
            continue
        if found.reading == NAMESAKE and answer.template != "recap":
            return Alternate(f"Answered about {found.name} \u00b7 Recap the book instead",
                             f"Catch me up on {found.title}")
        return Alternate(f"Answered about the book \u00b7 Ask about {found.name} instead",
                         f"Tell me everything about {found.name}")
    return None


async def _recap(conn, kuzu, lance, question, models, vector, recap, scopes, nearest, titles,
                 books, on_event, floor) -> Answer | None:
    """The recap answer (recap.py), or None when it does not apply: the question
    is about someone or something (about_a_subject, or a title asked about as
    its namesake: title_reading), no one world to recap
    (several, none named and none near the question), or nothing in the span.
    The caller then answers in the ordinary way. A world whose books the
    question names, else the one with a reading position, else the one nearest
    the question, is the one recapped."""
    named_in = [si for si in range(len(scopes))
                if scopes[si].allows_any(books_named(question, titles))
                and books_named(question, titles)]
    placed = [si for si in range(len(scopes)) if scopes[si].position is not None]
    live = [si for si in range(len(scopes))
            if max((_cosine(row) for row in nearest[(si, tuple(vector))]),
                   default=float("-inf")) >= floor]
    pick = next((group for group in ([0] if len(scopes) == 1 else [], named_in, placed, live)
                 if len(group) == 1), None)
    if pick is None:
        return None
    scope = scopes[pick[0]]
    ctx_titles = {b: t for b, t in titles.items() if scope.allows(b)}
    names = load_name_index(kuzu, scope.books)
    asked = namesake(kuzu, question, ctx_titles, names)
    if (about_a_subject(question, recap, names, ctx_titles)
            or (asked is not None and asked.reading == NAMESAKE)):
        return None
    named = books_named(question, ctx_titles)
    return await recap_module.answer_recap(
        conn, kuzu, lance, question, models, recap, scope=scope, titles=titles, books=books,
        book_ids=named or None, on_event=on_event)


async def answer_question(
    conn: sqlite3.Connection,
    kuzu,
    lance,
    question: str,
    models: QueryModels,
    *,
    baseline: bool = False,
    on_event: OnEvent | None = None,
    world: int | str | None = None,
    depth: str = "auto",
    spoilers: bool = False,
    history=None,
) -> Answer:
    """Answer `question` from the library.

    `history` (decompose.Turn or {question, answer} dicts: the conversation's
    earlier turns, oldest first) makes it a follow-up. The decompose call also
    rewrites the question to stand alone, resolving what it points back to,
    and from then on that rewrite is the question: retrieval, the recap, deep
    and interpretive routing, and the answer. When it differs from the
    question as typed, an `understood {standalone}` event says so and the
    answer carries it (`standalone`). No history: nothing differs. The history
    text is only what the caller passes (earlier answers, already limited by
    the reader's position); it is never retrieval evidence.

    A world's switched-on reading position (lore/reading_position.py) limits
    every step below to what the reader has read, and the answer carries
    `position_note` saying so; `spoilers=True` ignores it for this question.
    With no position on, nothing differs and `position_note` stays None.

    `world` (an id or a name) confines everything -- seeds, graph evidence,
    vector and keyword candidates, the timeline and the decomposition's book
    list -- to that world's books (lore/query/scope.py). With no world, a
    library of one world uses it, and a library of several is answered "across
    worlds": each world is searched on its own and the evidence pooled, so an
    entity is never matched, selected or judged against another world's.
    A library of one world (or none) takes exactly the unscoped path.

    `depth` is `auto`, `deep` or `focused`: `auto` takes the decomposer's
    judgement, the others override it. The decomposition's per-part kinds and
    lenses (`plan`) and the resolved `depth` are what the interpretive and
    deep answer paths read; they are in the `parts` event.
    """
    if depth not in ("auto", *DEPTHS):
        raise ValueError(f"depth must be auto, deep or focused, not {depth!r}")
    scopes = resolve_scopes(conn, world, spoilers=spoilers)
    rewrites: list[str] = []  # the standalone rewrite, when _answer made one
    answer = await _answer(conn, kuzu, lance, question, models, scopes=scopes,
                           baseline=baseline, on_event=on_event, depth=depth,
                           history=history, rewrites=rewrites)
    if rewrites:
        answer = replace(answer, standalone=rewrites[-1])
    if not baseline:
        alternate = _alternate(conn, kuzu, answer.standalone or question, scopes, answer)
        if alternate is not None:
            answer = replace(answer, alternate=alternate)
    note = visible_module.position_note([s.position for s in scopes if s.position])
    if note:
        answer = replace(answer, position_note=note)
        if (AHEAD_CHECK and answer.mode == "empty" and not answer.claims
                and await _ahead(lance, answer.standalone or question, models,
                                 scopes, resolve_scopes(conn, world, spoilers=True),
                                 (await floor_module.library_floor(
                                     conn, lance, models.embed, models.embed_model)).value)):
            answer = replace(answer, text=AHEAD, ahead=True,
                             empty_reason=EmptyReason(READING_POSITION,
                                                      embed_model=models.embed_model))
        elif (answer.empty_reason is not None and answer.empty_reason.kind == NO_PASSAGES
                and search_chunks(lance, await embed_question(answer.standalone or question,
                                                              models.embed), 1)):
            # Passages are stored, but none within what has been read.
            answer = replace(answer, empty_reason=EmptyReason(
                READING_POSITION, embed_model=models.embed_model))
    if PROCESSING_CHECK:
        answer = _processing(conn, lance, answer, world)
    if (not baseline and answer.empty_reason is None and not answer.claims
            and not answer.processing and answer.text == REFUSAL):
        # Evidence was found and the model's answer kept nothing from it.
        answer = replace(answer, empty_reason=EmptyReason(
            NO_CLAIMS, model=answer.model, passages=len(answer.passages)))
    if answer.empty_reason is not None:
        log.warning("empty answer: %s", answer.empty_reason.summary())
    return answer


# Books in the question's scope that are still being processed cannot be
# searched (their vectors and graph come at the load stage). The answer lists
# them (`processing`), and one that came back empty says so instead of the
# plain refusal. A data lookup; no model call. With every book processed the
# answer is unchanged.
PROCESSING_CHECK = True


def _processing(conn: sqlite3.Connection, lance, answer: Answer, world) -> Answer:
    books, others_ready = processing_module.unready(
        conn, lance, resolve_scopes(conn, world, spoilers=True))
    if not books:
        return answer
    if not answer.ahead and not answer.claims and answer.text == REFUSAL:
        return replace(answer, processing=books,
                       text=processing_module.explain(books, others_ready=others_ready))
    return replace(answer, processing=books)


# An empty answer under a reading position says whether the books further on
# would answer it ("you haven't reached that part yet") rather than that the
# books do not contain it. One extra vector search; no model call.
AHEAD_CHECK = True
AHEAD = ("You haven't reached the part of the book that answers this yet. "
         "Tick \"Show spoilers for this question\" to see it anyway.")


async def _ahead(lance, question: str, models: QueryModels,
                 limited: list[Scope], unlimited: list[Scope], floor: float) -> bool:
    """Whether nothing within the reading position is near `question` but
    something past it is, by the relevance floor the answer path starts from."""
    vector = await embed_question(question, models.embed)

    def best(scopes: list[Scope]) -> float:
        return max((_cosine(row) for scope in scopes
                    for row in search_chunks(lance, vector, CANDIDATE_K, book_ids=scope.books)),
                   default=float("-inf"))

    return best(limited) < floor <= best(unlimited)


def _has_entities(kuzu, scopes: list[Scope], titles: dict[str, str]) -> bool:
    """Whether the graph holds any entity of a book in these scopes."""
    counts = kuzu.entity_counts()
    return any(counts.get(b, 0) for b in titles if any(s.allows(b) for s in scopes))


async def _empty(question, empty: Evidence, models: QueryModels, titles, books,
                 reason: EmptyReason) -> Answer:
    """The empty answer (no model is asked) carrying why it is empty."""
    answer = await _synthesize(question, empty, models, mode="empty",
                               book_titles=titles, books=books)
    return replace(answer, empty_reason=reason)


async def _answer(conn: sqlite3.Connection, kuzu, lance, question: str, models: QueryModels, *,
                  scopes: list[Scope], baseline: bool, on_event: OnEvent | None,
                  depth: str, history=None, rewrites: list[str] | None = None) -> Answer:
    """`answer_question` over scopes already resolved."""
    seen = union(scopes)  # the one visibility predicate, over every scope
    titles = {book["id"]: book["title"] for book in list_books(conn)}
    # Story position (series, index) per book, for the writer and the check.
    books = book_rows(conn)

    # Embedded once: the question's vector finds the baseline's passages on
    # every path, and ranks the evidence when the question has one part.
    vector = await embed_question(question, models.embed)

    if baseline:
        # Unchanged by Task 10d: no decomposition, no union.
        return await _vector_answer(lance, question, vector, models, titles,
                                    mode="vector-baseline", note=None, books=books,
                                    book_ids=union(scopes))

    # The relevance floor of this library under this embedding model; from
    # here on every path judges "near enough" by it.
    floor = (await floor_module.library_floor(conn, lance, models.embed,
                                              models.embed_model)).value
    plain_models = models  # a deep answer announces its own steps
    check_steps = _AnswerSteps(on_event) if on_event is not None else None
    if check_steps is not None:
        models = check_steps.wrap(models)

    empty = Evidence(edges=(), passages=(), truncated=False)

    def near(si: int, v: list[float]) -> list[dict]:
        return search_chunks(lance, v, CANDIDATE_K, book_ids=scopes[si].books)

    # The baseline's passages for the whole question, then each part's; per scope.
    nearest: dict[tuple, list[dict]] = {
        (si, tuple(vector)): near(si, vector) for si in range(len(scopes))}
    if not any(nearest.values()):
        # Vector search returns a nearest chunk whenever there is any chunk,
        # so no part could find one either: skip decomposition.
        return await _empty(question, empty, models, titles, books,
                            EmptyReason(NO_PASSAGES, embed_model=models.embed_model))

    emit(on_event, "step", name="split", state="start", part=None, detail=None)
    parts, decomposed, plan, (asked, asked_vector) = await _parts(
        question, vector, models, kuzu, union(scopes),
        history=history if decompose_module.FOLLOWUPS else None,
        position=_reading_place(scopes) if decompose_module.POSITION_AWARE else None)
    if asked != question:
        # A follow-up, rewritten to stand alone: from here on it is the question.
        question, vector = asked, asked_vector
        if rewrites is not None:
            rewrites.append(asked)
        emit(on_event, "understood", standalone=asked)
        nearest = {(si, tuple(vector)): near(si, vector) for si in range(len(scopes))}
    sub_questions = tuple(part for part, _ in parts)
    rparts = _retrieval(plan)  # parallel to `parts`; [] unless INTERPRETIVE
    depth = resolve_depth(depth, plan.depth if plan is not None else "focused")
    # `kinds`, `lenses` and `depth` only when a switch is on: with both off
    # the event is what it always was.
    extra = ({"kinds": [p.kind for p in plan.parts] if plan is not None
              else ["factual"] * len(parts),
              "lenses": [list(p.lenses) for p in plan.parts] if plan is not None
              else [[] for _ in parts],
              "depth": depth}
             if decompose_module.INTERPRETIVE or decompose_module.DEEP else {})
    if any(r.lens for r in rparts):
        # `sub_questions` is then the retrieval parts, the index space of every
        # per-part event: lens_of says which plan part (of plan_questions) each
        # one is a lens of, or null.
        extra["lens_of"] = [r.part if r.lens else None for r in rparts]
        extra["plan_questions"] = [p.question for p in plan.parts]
    emit(on_event, "parts", sub_questions=list(sub_questions), **extra)
    emit(on_event, "step", name="split", state="done", part=None,
         detail=f"{len(parts)} part" + ("s" if len(parts) != 1 else ""))
    # A question with an interpretive (or beyond) part is organised by its own parts and
    # lenses (deep.answer_lenses), never by the topical outline.
    shaped_plan = bool(rparts) and interpret_module.shaped([p.kind for p in plan.parts])
    if decompose_module.RECAP and plan is not None and plan.recap is not None:
        # A recap reads the stretch of the story it asks about, not the question's
        # neighbourhood; plain models: it announces its own steps.
        recapped = await _recap(conn, kuzu, lance, question, plain_models, vector, plan.recap,
                                scopes, nearest, titles, books, on_event, floor)
        if recapped is not None:
            return recapped
    if storymap_module.STORY_MAP:
        # The whole visible story, read once, then written up as the arcs that
        # answer the question: for a judgement or a comparison, the grounds on
        # each side and a position; plain models: it announces its own steps.
        # Whether it is weighed both ways is the selection's to say, never the
        # decomposer's part kinds: only a comparison's words are read here.
        kind = storymap_module.question_kind(question)
        mapped = await _storymap(conn, kuzu, lance, question, plain_models, vector, scopes,
                                 nearest, titles, books, on_event, floor, kind=kind)
        if mapped is not None:
            return mapped
    if decompose_module.DEEP and depth == "deep" and not shaped_plan:
        deeper = await _deep(conn, kuzu, lance, question, plain_models, vector, plan,
                             scopes, nearest, titles, books, on_event, floor)
        if deeper is not None:
            return deeper
    for si in range(len(scopes)):
        for v in (v for _, v in parts):
            if (si, tuple(v)) not in nearest:
                nearest[(si, tuple(v))] = near(si, v)
    # A world with nothing near any part of the question is left out: it would
    # only add unrelated passages to the others'. One scope: the floor as before.
    active = [si for si in range(len(scopes))
              if max((_cosine(row) for _, v in parts for row in nearest[(si, tuple(v))]),
                     default=float("-inf")) >= floor]
    if not active:
        # A legitimate empty answer, not a failure: nothing in the library
        # is close enough to any part of the question to start from.
        best = max((_cosine(row) for found in nearest.values() for row in found),
                   default=None)
        return await _empty(question, empty, models, titles, books,
                            EmptyReason(BELOW_FLOOR, best=best, floor=floor,
                                        embed_model=models.embed_model))

    contexts = {si: _scope_context(scopes[si], kuzu, question, titles) for si in active}

    def runs_in(si: int, part: str) -> bool:
        # With several worlds, a part naming a book runs only where it is.
        if len(scopes) < 2:
            return True
        named = books_named(part, titles)
        return not named or scopes[si].allows_any(named)

    scoped: list[tuple[str, str, int]] = []
    scoped_books: dict[int, list[str]] = {}  # part index -> the books it is scoped to
    # Every part's named books, scoped or not: a part naming exactly one book
    # answers from that book alone (subgraph.assemble_ranked).
    named_books: list[list[str]] = [[] for _ in parts]
    rows: list[EdgeRow] = []
    templates: list[str] = []
    chosen_by: list[str] = []
    # Every seed any part found, in first-found order, deduplicated by id:
    # the entities a subgraph view would draw as the question's starting
    # nodes. Deduplicating on the whole SeedEntity value is wrong -- a
    # named seed always scores 0.0 (named_seeds), while a vector-picked
    # seed carries that part's own distance, so the same entity named in
    # one part and only vector-found in another would compare unequal and
    # be kept twice, at two different scores. Keeping the first-seen score
    # is the right call: the first part to find a seed is the earliest,
    # highest-ranked context it appeared in.
    all_seeds: list[SeedEntity] = []
    seen_seed_ids: set[str] = set()
    seeded = False
    # Story beats of each part's characters, factions and objects (timeline.py).
    part_beats: list[list] = [[] for _ in parts]
    # The codex lines of each part's entities (codexslice.py); only with DEEP on.
    part_codex: list[list] = [[] for _ in parts]
    running_in: list[list[int]] = [[] for _ in parts]  # part index -> scope indexes
    # Per part: the entities its text (or the question) names, and the chunks
    # of edges between two of them whose predicate the words ask about
    # ("killed" -> KILLS): fused into the part's ranking (CUE_FUSION).
    part_named: list[set[str]] = [set() for _ in parts]
    cue_hits: list[list[tuple[str, str]]] = [[] for _ in parts]
    for index, (part, part_vector) in enumerate(parts):
        running = [si for si in active if runs_in(si, part)]
        running_in[index] = running
        emit(on_event, "step", name="seeds", state="start", part=index, detail=None)
        # Per scope: a part's own names first, then the whole question's: a
        # rewritten part may have dropped a name the question gave.
        found_in: dict[int, tuple] = {}
        for si in running:
            ctx = contexts[si]
            named = await named_seeds(kuzu, list(dict.fromkeys(
                named_entity_ids(part, ctx.names) + ctx.named_in_question)),
                exclude_names=ctx.book_names, book_ids=ctx.scope.books)
            seeds = await seed_entities(part, lance, kuzu, models.embed,
                                        vector=part_vector, named=named,
                                        exclude_names=ctx.book_names,
                                        book_ids=ctx.scope.books)
            named = visible_module.shown_seeds(kuzu, ctx.scope.books, named, books)
            seeds = visible_module.shown_seeds(kuzu, ctx.scope.books, seeds, books)
            part_books = books_named(part, ctx.titles)
            # A lens about a set of people that names none: drop whoever the
            # question excludes and add the graph's candidates for the part's
            # books, ranked by beat variety (judge.py).
            judged = None
            if (index < len(rparts) and rparts[index].lens
                    and judge_module.wants_candidates(seeds, named)):
                judged = await judge_module.judge_seeds(
                    kuzu, ctx.names, part, question, seeds, named,
                    part_books or ctx.scope.book_ids(), ctx.book_names, conn=conn,
                    visible=ctx.scope.books)
                seeds = judged.seeds
            found_in[si] = (seeds, judged, part_books)
            part_named[index] |= {s.id for s in named}
        shown = [s for si in running for s in found_in[si][0]]
        if len(running) > 1:  # one entry per entity, as first found
            shown = list({s.id: s for s in reversed(shown)}.values())[::-1]
        emit(on_event, "seeds", part=index, entities=list(shown))
        emit(on_event, "step", name="seeds", state="done", part=index,
             detail=f"{len(shown)} found")
        named_books[index] = _dedupe(b for si in running for b in found_in[si][2])
        searched = False
        called: list[str] = []
        found_rows: list[EdgeRow] = []
        for si in running:
            seeds, judged, part_books = found_in[si]
            scope = contexts[si].scope
            if not seeds:
                if part_books:
                    scoped += _scoped_candidates(lance, conn, part, part_vector, part_books,
                                                 scope.books)
                    scoped_books[index] = _dedupe(scoped_books.get(index, []) + part_books)
                continue
            seeded = True
            for s in seeds:
                if s.id not in seen_seed_ids:
                    seen_seed_ids.add(s.id)
                    all_seeds.append(s)
            if timeline_module.TIMELINE:
                # A part that names books keeps their beats; a world's part, its own.
                beat_books = part_books or scope.book_ids()
                if judged is not None and judged.candidates:
                    got_beats = timeline_module.judgement_timeline(
                        conn, lance, judged.named, judged.candidates, part_vector, books,
                        beat_books, scope.books)
                else:
                    got_beats = timeline_module.part_timeline(
                        conn, lance, seeds, part_vector, books, beat_books, scope.books)
                part_beats[index] += visible_module.shown_beats(kuzu, scope.books, got_beats, books)
            if codexslice.active():
                part_codex[index] += visible_module.shown_lines(
                    kuzu, scope.books,
                    codexslice.part_codex(conn, lance, seeds, part_vector, books,
                                          part_books or scope.book_ids(), visible=scope.books),
                    books)
            if not searched:
                searched = True
                emit(on_event, "step", name="search", state="start", part=index, detail=None)
            call, model = await _select(part, seeds, models)
            if model and model not in chosen_by:
                chosen_by.append(model)
            if call is None:
                if part_books:
                    scoped += _scoped_candidates(lance, conn, part, part_vector, part_books,
                                                 scope.books)
                    scoped_books[index] = _dedupe(scoped_books.get(index, []) + part_books)
                continue
            if call.template not in templates:
                templates.append(call.template)
            called.append(call.template)
            def seen_rows(found, scope=scope):
                if scope.books is None:
                    return found
                # an entity's edges in another world's books
                found = [r for r in found if scope.sees(r.book_id, r.chapter_seq)]
                return visible_module.shown_rows(kuzu, scope.books, found, books)

            # A hub's rows: question-aware and story-spanning, not its earliest.
            asks = f"{part} {question}"
            found = hubselect.search(kuzu, call, lance=lance, vector=part_vector,
                                     question=asks, keep=seen_rows)
            cued = hubselect.cued_predicates(asks)
            cue_hits[index] += [(r.chunk_id, r.predicate) for r in found if r.predicate in cued
                                and r.subject_id in part_named[index]
                                and r.object_id in part_named[index]
                                and r.subject_id != r.object_id]
            rows.extend(found)
            found_rows += found
            if part_books and len({r.chunk_id for r in found}) < WEAK_EVIDENCE:
                scoped += _scoped_candidates(lance, conn, part, part_vector, part_books,
                                             scope.books)
                scoped_books[index] = _dedupe(scoped_books.get(index, []) + part_books)
        if searched and not called:
            emit(on_event, "edges", part=index, template=None, total=0, edges=[])
            emit(on_event, "step", name="search", state="done", part=index,
                 detail="no graph search fitted")
        elif called:
            template = "+".join(_dedupe(called))
            emit(on_event, "edges", part=index, template=template, total=len(found_rows),
                 edges=found_rows[:EDGES_PER_PART_CAP])
            emit(on_event, "step", name="search", state="done", part=index,
                 detail=f"{template.replace('_', ' ')} · {len(found_rows)} relationships")

    if not seeded and not scoped:
        # None of the nearest passages bridges to a live entity.
        return await _empty(question, empty, models, titles, books,
                            EmptyReason(NOT_LINKED if _has_entities(kuzu, scopes, titles)
                                        else NO_ENTITIES,
                                        embed_model=models.embed_model))

    # The graph decided what is connected and vector search what is near;
    # each part of the question decides what matters for it.
    used = {(si, tuple(vector)) for si in active}
    used |= {(si, tuple(parts[i][1])) for i, running in enumerate(running_in) for si in running}
    extra = [(str(row["chunk_id"]), str(row.get("book_id", "")),
              int(row.get("chapter_seq", 0)))
             for key, found in nearest.items() if key in used for row in found]
    keyword_hits = _keyword_hits(
        conn, [part for part, _ in parts],
        None if len(scopes) == 1 and scopes[0].books is None
        else [[scopes[si] for si in running] for running in running_in])
    extra += [hit for hits in keyword_hits for hit in hits]
    extra += scoped
    # A timeline's passages are candidates too: ranked like any other, and
    # (when their part has a timeline slice) kept whatever their rank.
    extra += [(b.chunk_id, b.book_id, b.chapter_seq) for beats in part_beats for b in beats]
    extra += [(l.chunk_id, l.book_id, l.chapter_seq) for lines in part_codex for l in lines]
    books_of = {r.chunk_id: r.book_id for r in rows} | {c: b for c, b, _ in extra}
    candidates = sorted({row.chunk_id for row in rows} | {c for c, _, _ in extra})
    stored = lance.chunk_vectors(candidates)
    score_lists = [relevance(v, stored) for _, v in parts]
    # A scoped part ranks its own book's passages first: another book's chunk
    # (nearest globally, or reached by a graph edge) is demoted below all of them.
    for index, book_ids in scoped_books.items():
        score_lists[index] = {c: v if books_of.get(c) in book_ids else v - SCOPE_PENALTY
                              for c, v in score_lists[index].items()}
    if KEYWORD_K > 0:
        score_lists = [fused(scores, [c for c, _, _ in hits])
                       for scores, hits in zip(score_lists, keyword_hits)]
    if hubselect.CUE_FUSION:
        score_lists = [fused(scores, hubselect.cue_ranked(hits, scores)) if hits else scores
                       for scores, hits in zip(score_lists, cue_hits)]
    # Task 10e: within a part, relevance alone decides; a question about
    # each book is already one part per book. Book fairness is kept only on
    # the no-decomposition fallback -- decomposition failed or was not run,
    # or one part was searched across books -- so Task 6's guarantee that a
    # cross-book answer keeps both books survives there.
    book_fair = len(parts) == 1 and (not decomposed or "across_books" in templates)
    emit(on_event, "step", name="rank", state="start", part=None, detail=None)
    timelines = ({"timelines": [timeline_module.timeline_beats(beats) for beats in part_beats],
                  "timeline_share": timeline_module.TIMELINE_SHARE}
                 if any(part_beats) else {})
    if any(part_codex):
        timelines |= {"codexes": [tuple(dict.fromkeys(lines)) for lines in part_codex],
                      "codex_share": codexslice.CODEX_SHARE}
    evidence = assemble_ranked(conn, rows, extra_chunks=extra,
                               max_chars=models.evidence_chars,
                               score_lists=score_lists,
                               book_fair=book_fair, part_books=named_books, visible=seen,
                               # SCENE_SETUP: an event question reads a cited scene's setup.
                               **({"scene_setup": True} if scene_module.SCENE_SETUP
                                  and not shaped_plan and scene_module.event_question(question)
                                  else {}),
                               **timelines)
    emit(on_event, "evidence", chunk_ids=[p.chunk_id for p in evidence.passages],
         edge_keys=[edge_key(e) for e in evidence.edges])
    emit(on_event, "step", name="rank", state="done", part=None,
         detail=f"{len(evidence.passages)} passages")
    emit(on_event, "step", name="write", state="start", part=None, detail=None)
    # One synthesis call per part, over its own share (synthesize_parts).
    answer = None
    # An interpretive or beyond part: its answer takes the interpretive shape.
    shaped = ({"plan": plan.parts, "retrieval": rparts, "viewpoint": models.viewpoint}
              if shaped_plan else {})
    try:
        if shaped_plan and decompose_module.DEEP and depth == "deep":
            # One section per lens, each written in full; plain models: this path
            # announces its own steps.
            answer = await deep_module.answer_lenses(
                question, plan.parts, rparts, evidence, plain_models,
                mode="graph" if rows else "vector-fallback",
                template="+".join(templates) if rows else None,
                note=None if rows else GRAPH_EMPTY_NOTE, book_titles=titles,
                books=books, on_event=on_event)
        elif rows:
            answer = await _synthesize(question, evidence, models, mode="graph",
                                       template="+".join(templates), book_titles=titles,
                                       books=books, sub_questions=sub_questions, **shaped)
        else:
            answer = await _synthesize(question, evidence, models, mode="vector-fallback",
                                       note=GRAPH_EMPTY_NOTE, book_titles=titles,
                                       books=books, sub_questions=sub_questions, **shaped)
    finally:
        if check_steps is not None:
            check_steps.close(answer)
    if check_steps is None or not (check_steps.ran or check_steps.composed):
        emit(on_event, "step", name="write", state="done", part=None,
             detail=f"{len(answer.claims)} claims")
    # The subgraph the UI draws: the evidence edges rows came from, and the
    # entities every part seeded from. Not populated on the empty/no-seed
    # early returns above -- there is no graph evidence or seed there, and
    # the Answer defaults (`()`) are already the honest value.
    return replace(answer, selection_model="+".join(chosen_by) or None,
                   sub_questions=sub_questions, edges=evidence.edges,
                   seeds=tuple(all_seeds))
