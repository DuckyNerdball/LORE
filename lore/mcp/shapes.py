"""The JSON every tool returns.

Structured because the Phase 5 UI is a first-class consumer: it draws the
subgraph and makes each claim clickable, so prose it would have to re-parse
is not good enough.

No tool raises through the protocol. Each returns {"error": {...}} with one
of ERROR_CODES, so a client branches on the code and a human reads the
message.
"""
from __future__ import annotations

import dataclasses
import math
from typing import Any

from pydantic import BaseModel

from lore.query.models import Answer
from lore.query.write import answer_coverage

ERROR_CODES = frozenset(
    {"no_graph", "budget_exhausted", "cypher_rejected", "not_found", "timeout",
     "upstream_unavailable", "model_refused"}
)


class ToolError(BaseModel):
    code: str
    message: str


class ErrorEnvelope(BaseModel):
    error: ToolError


def error(code: str, message: str) -> dict:
    # A real raise, not an assert: asserts vanish under `python -O`, and an
    # undeclared code reaching a client would break the fixed code set.
    if code not in ERROR_CODES:
        raise ValueError(f"undeclared error code: {code}")
    return ErrorEnvelope(error=ToolError(code=code, message=message)).model_dump()


class PassageOut(BaseModel):
    n: int
    chunk_id: str
    book_id: str
    book_title: str
    chapter_seq: int
    text: str


class ClaimOut(BaseModel):
    # Survivors only: a claim's presence is its verdict, so no verdict field.
    text: str
    passage: int
    quote: str


class EdgeOut(BaseModel):
    subject: str
    predicate: str
    predicate_raw: str
    object: str
    evidence: str
    confidence: float
    book_id: str
    chapter_seq: int
    chunk_id: str
    # subject/object are NAMES everywhere (as in the query agent's EdgeRow).
    # Names are not unique, so graph tools also fill the ids, which a UI
    # joins to `nodes`; "" only for producers that have none.
    subject_id: str = ""
    object_id: str = ""


class NodeOut(BaseModel):
    id: str
    name: str
    kind: str
    books: list[str]


class SeedOut(BaseModel):
    id: str
    name: str
    kind: str
    books: list[str]
    # A squared-L2 distance (lower is nearer). 0.0 means the entity was
    # NAMED in the question: named seeds score 0.0 by construction, so it
    # does not mean an identical vector. None when it is not finite:
    # seed.py scores a chunk with no `_distance` as inf, and json.dumps
    # writes that as `Infinity`, which strict JSON-RPC clients reject.
    score: float | None


class ProseOut(BaseModel):
    text: str
    claims: list[int]
    passages: list[int]
    new_paragraph: bool = False
    kind: str = "fact"
    label: str = ""


class SectionOut(BaseModel):
    """One section of a deep answer. `prose` cites the answer's own `claims`
    (1-based) and `passages`; `claims_range` is the section's claims in that
    numbering, [first, last] inclusive, or null when it has none (the close)."""

    heading: str
    kind: str = "section"
    style: str = "prose"
    text: str
    prose: list[ProseOut] = []
    claims_range: list[int] | None = None
    entities: list[str] = []
    note: str | None = None
    # The interpretive part this section's lens belongs to ("" unless the question has several parts).
    group: str = ""
    group_title: str = ""
    # The full question a lens section answers (its heading is a short label); "" otherwise.
    title: str = ""


class ProcessingOut(BaseModel):
    """A book in scope that cannot be searched yet (lore.query.models.ProcessingBook)."""
    book_id: str
    title: str
    stage: str | None
    state: str
    done: int | None
    total: int | None
    resumable_at: str | None


class AlternateOut(BaseModel):
    """The other reading of a question whose book title is also a name
    (lore.query.models.Alternate): `label` says how it was answered and offers
    the other way; `question` asks it that way."""
    label: str
    question: str


class EmptyReasonOut(BaseModel):
    """Why an answer is empty (lore.query.models.EmptyReason): `kind` is below_floor,
    no_passages, no_entities, not_linked, reading_position or no_claims; the rest are
    the facts that say so (None when they do not apply)."""
    kind: str
    best: float | None = None
    floor: float | None = None
    embed_model: str | None = None
    model: str | None = None
    passages: int | None = None


class SearchResult(BaseModel):
    answer: str
    mode: str
    template: str | None
    note: str | None
    model: str | None
    selection_model: str | None
    sub_questions: list[str]
    claims: list[ClaimOut]
    passages: list[PassageOut]
    edges: list[EdgeOut]
    seeds: list[SeedOut]
    prose: list[ProseOut] = []
    answer_style: str = "claims"
    unanswered: list[str] = []
    gaps: list[str] = []
    # A deep answer (answer_style "sectioned"): its sections.
    sections: list[SectionOut] = []
    requests: int = 0
    # A deep answer opens with this: an interpretive question's reading per interpretive part (or
    # code's "no clear position" line), any other deep question's few fact sentences (or code's
    # "no direct summary could be verified" line), each cited like any prose. `prose` and
    # `sections` are the argument below it. [] for every other answer.
    short_answer: list[ProseOut] = []
    # Sections of a sectioned answer that failed or found nothing: left out of `sections`, counted here.
    unwritten_sections: int = 0
    # Set only when a reading position limited the answer ("Answered from what
    # you've read: up to chapter 9 of <book>"); lore_search leaves it out otherwise.
    position_note: str | None = None
    # True when the answer is further on than the reading position: `answer`
    # then says so instead of the plain refusal.
    ahead: bool = False
    # Books in the question's scope still being processed, so not searchable
    # yet; lore_search leaves it out when there are none. An empty answer's
    # `answer` then names them and says to ask again when they are ready.
    processing: list[ProcessingOut] = []
    # The share of the answer's kept claims its shown prose cites
    # (write.answer_coverage); None for an answer shown as its claim list.
    coverage: float | None = None
    # The question named a book whose title is also a name in the story: the
    # other reading (the book, or its namesake), to ask with one click.
    # lore_search leaves it out otherwise.
    alternate: AlternateOut | None = None
    # Why the answer is empty, when it is; lore_search leaves it out otherwise.
    empty_reason: EmptyReasonOut | None = None


class ChunkHit(BaseModel):
    chunk_id: str
    book_id: str
    book_title: str
    chapter_seq: int
    text: str
    # Squared-L2, lower is nearer. None when missing or not finite: `inf` and
    # `nan` are not valid JSON.
    distance: float | None


class CypherResult(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool


class EntityCard(BaseModel):
    id: str
    name: str
    kind: str
    aliases: list[str]
    books: list[str]
    edges_out: list[EdgeOut]
    edges_in: list[EdgeOut]
    # Each direction is capped (tools.CARD_EDGE_CAP); the totals say how
    # many edges exist, so a UI can show "50 of 172" and fetch the rest
    # through `subgraph` or `cypher_query`.
    edges_out_total: int
    edges_in_total: int
    truncated: bool


class Citation(BaseModel):
    """One passage backing a link: the extracted edge's own fields."""

    predicate: str
    predicate_raw: str
    evidence: str
    confidence: float
    book_id: str
    chapter_seq: int
    chunk_id: str


class LinkOut(BaseModel):
    """Every REL edge from one entity to another, as one drawable link.

    The subgraph returns these, not raw edges: on the live graph Jefferson
    Hope's depth-1 subgraph was 31 nodes but 205 edges -- each pair repeated
    once per passage -- an 82 KB result Claude Code refused. `count` is how
    many passages back the link, `predicates` how they split, and
    `citations` the first of them in book/chapter/chunk order. Direction is
    kept: h->w and w->h are separate links. subject/object are names,
    *_id the ids, as everywhere else.
    """

    subject: str
    subject_id: str
    object: str
    object_id: str
    count: int
    predicates: dict[str, int]
    citations: list[Citation]


class SubgraphOut(BaseModel):
    nodes: list[NodeOut]
    edges: list[LinkOut]
    truncated: bool
    # The depth actually walked after clamping, so a client that asked for
    # more can see it did not get it; `note` says why.
    depth: int
    note: str | None = None


class BookOut(BaseModel):
    id: str
    title: str
    author: str | None
    status: str
    chunk_count: int
    # None when the graph could not be opened (absent, or locked by a load):
    # unknown, which is not the same as zero. `library` says why in `note`.
    entity_count: int | None
    # The world's name; None for a library from before worlds.
    world: str | None = None
    # Only in the app's shelf (`library(unread=True)`): the reading position
    # keeps this book out of answers and the graph.
    not_started: bool = False
    # Also only there: the story chapters' chapter_seqs in order, so the app can
    # name a passage's chapter as the reader counts it.
    story_chapters: list[int] = []


class JobOut(BaseModel):
    kind: str
    state: str
    detail: str | None  # nullable column in the jobs table
    # The failure text set_unit_state stores (migration 3); NULL unless the
    # job failed. It is the whole point of a dead letter. Defaulted so a
    # construction without it still works.
    error: str | None = None
    updated_at: str


class IngestStatus(BaseModel):
    book_id: str
    title: str
    status: str
    jobs: list[JobOut]
    dead_letters: list[JobOut]


def to_search_result(answer: Answer, titles: dict[str, str]) -> SearchResult:
    # An unknown book falls back to its id: a readable-ish label beats a
    # KeyError or an empty string in the UI.
    def title(book_id: str) -> str:
        return titles.get(book_id, book_id)

    return SearchResult(
        answer=answer.text,
        mode=answer.mode,
        template=answer.template,
        note=answer.note,
        model=answer.model,
        selection_model=answer.selection_model,
        sub_questions=list(answer.sub_questions),
        claims=[ClaimOut(text=c.text, passage=c.passage, quote=c.quote)
                for c in answer.claims],
        passages=[PassageOut(n=p.n, chunk_id=p.chunk_id, book_id=p.book_id,
                             book_title=title(p.book_id),
                             chapter_seq=p.chapter_seq, text=p.text)
                  for p in answer.passages],
        edges=[EdgeOut(subject=e.subject, predicate=e.predicate,
                       predicate_raw=e.predicate_raw, object=e.object,
                       evidence=e.evidence, confidence=e.confidence,
                       book_id=e.book_id, chapter_seq=e.chapter_seq,
                       chunk_id=e.chunk_id,
                       subject_id=e.subject_id, object_id=e.object_id)
               for e in answer.edges],
        seeds=[SeedOut(id=s.id, name=s.name, kind=s.kind, books=list(s.books),
                       score=s.score if math.isfinite(s.score) else None)
               for s in answer.seeds],
        prose=[_prose_out(s) for s in answer.prose],
        answer_style=answer.answer_style,
        unanswered=list(answer.unanswered),
        gaps=list(answer.gaps),
        sections=[SectionOut(
            heading=x.heading, kind=x.kind, style=x.style, text=x.text,
            prose=[_prose_out(s) for s in x.prose],
            claims_range=([x.claims_start, x.claims_end]
                          if x.claims_end >= x.claims_start else None),
            entities=list(x.entities), note=x.note, group=x.group, group_title=x.group_title,
            title=x.title) for x in answer.sections],
        requests=answer.requests,
        short_answer=[_prose_out(s) for s in answer.short_answer],
        unwritten_sections=answer.unwritten,
        position_note=answer.position_note,
        ahead=answer.ahead,
        processing=[ProcessingOut(**dataclasses.asdict(b)) for b in answer.processing],
        coverage=answer_coverage(answer),
        alternate=(AlternateOut(label=answer.alternate.label, question=answer.alternate.question)
                   if answer.alternate is not None else None),
        empty_reason=(EmptyReasonOut(**dataclasses.asdict(answer.empty_reason))
                      if answer.empty_reason is not None else None),
    )


def _prose_out(s) -> "ProseOut":
    return ProseOut(text=s.text, claims=list(s.claims), passages=list(s.passages),
                    new_paragraph=s.new_paragraph, kind=s.kind,
                    label=getattr(s, "label", ""))
