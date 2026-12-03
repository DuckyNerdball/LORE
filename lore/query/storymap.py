"""Story-map answers: the reader's whole story so far, read once, then written up
as the arcs that answer the question (switch STORY_MAP, off by default).

Measured on the reveals set (evals/answer_quality/reveals.json): answers about
people, relationships, secrets and hidden identities missed the central facts.
Retrieval seeded from the named entity's neighbourhood reached 15% of the
passages that hold the answers, because the key facts sit in other characters'
scenes, about people the text does not name there ("the lady"). The answers
were already in LORE's own data: the story beats (lore/beats), short event
sentences per chapter, each tied to the passage it comes from.

So this path reads the story, not a neighbourhood:

1. The map (`build_map`): every beat of the question's books that the reader may
   see, in story order (series order, chapter, place in the chapter), one line
   each with a short id, under chapter markers. Visibility is the one predicate
   (visible.sees, through the scope's books), so nothing past the reading position
   and no book marked unread is ever in it; under a position, names are the ones
   the reader has met (visible.shown_beats). Over MAP_TOKEN_BUDGET the map keeps
   every beat that names the question's people or words, plus an even spread of
   the rest across the chapters; the position limit is applied before either.
2. The selection (`selection_prompt`, one model call): whether the map answers
   the question; 1-6 sections, each a narrative arc in story order with the beat
   ids it rests on; the connections a reader can piece together from beats in
   different places; and what no beat bears on. The model is told the map is all
   it knows: no knowledge of the book from outside it.
3. Evidence: each section's passages are its beats' passages (and the
   neighbouring passage when a beat's quote is not in its own), numbered in story
   order. Rare or capitalised words of the question are also looked up by keyword
   (lore/query/keyword.py), so a person no beat names is still found.
4. Writing: each section through the verified machinery (synthesize with an "arc"
   section): quoted claims, the faithfulness check, a writer told to tell the
   thread in story order as one connected account, and the registry's dedupe so
   no fact is written twice. "Putting it together" then states the pieced-together
   conclusions as hedged readings; each must rest on checked claims from at
   least two passages and pass the check's reading test, or it is dropped.
5. The short answer leads with the central facts. "The story so far doesn't
   settle ..." is said only for what the selection found no beat for.

With no beats in scope, or a selection that fails, the caller answers the
ordinary way. Faithfulness is as everywhere else: beats and the selection only
say where to look; every sentence cites checked claims that quote a passage.

Prompt caching: the provider calls take one prompt string (lore/inference),
so the map cannot be marked cacheable without changing that interface. The
prompt puts the map before the question, so a cache prefix would cover it.
Nothing here knows any library or any question.
"""
from __future__ import annotations

import logging
import math
import re
import sqlite3
from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from pydantic import BaseModel

from lore.beats.store import Beat, beats_for_books
from lore.query import deep as deep_module
from lore.query import interpret
from lore.query import recap as recap_module
from lore.query import visible as visible_module
from lore.query.events import EDGES_PER_PART_CAP, edge_key, emit
from lore.query.keyword import KeywordIndex, query_terms
from lore.query.models import (
    Answer, AnswerSection, BookInfo, Claim, Evidence, Passage, ProseSentence, SectionSpec,
    TimelineBeat,
)
from lore.query.position import order_passages
from lore.query.scope import Scope
from lore.query.synthesize import (
    CHECK_SKIPPED_NOTE, Synthesis, _build_prompt, _capped, _collapse, _compose, _normalise,
    _segments, _segments_in, check_answer, synthesize, verify_claims,
)
from lore.query.timeline import coverage_order, order_beats
from lore.query.write import Sentence, compose_sections, compose_text

log = logging.getLogger(__name__)

# The switch (CONTRIBUTING.md: an answer-quality change ships off until it wins a
# blind paired eval on held-out questions).
STORY_MAP = False

# The map's size. Measured 2026-12-03: a whole long novel's beats (1,922 for one
# of ~1,200 pages) come to ~43k tokens, so one book always fits and only a long
# series is thinned. ~4 characters a token, as the evidence budgets assume.
MAP_TOKEN_BUDGET = 60_000
CHARS_PER_TOKEN = 4
# Each round of thinning keeps this share of the beats it may still drop.
THIN_STEP = 0.85
# Sections the selection may plan, and what one section may keep and read.
MAX_SECTIONS = 6
SECTION_CLAIMS = 12
SECTION_CHARS = 18_000
# Keyword hits for the question's rare or capitalised words: how many, and how
# many passages a word may be in and still count as rare.
KEYWORD_HITS = 6
RARE_PASSAGES = 40
# A pieced-together conclusion rests on checked claims from at least this many passages.
MIN_INFERENCE_PASSAGES = 2
MAX_INFERENCES = 4
INFERENCE_CLAIMS = 16
# Requests: as a deep answer (deep.DEEP_MAX_REQUESTS), with the selection, the
# conclusions (claims + check) and the short answer kept back.
MAX_REQUESTS = deep_module.DEEP_MAX_REQUESTS
TAIL_REQUESTS = 4

PIECE_HEADING = "Putting it together"
PIECE_TITLE = "What the story implies but does not say outright"
UNSETTLED_LEAD = "The story so far doesn't settle:"
# Said in a section heading when the keyword search alone found the passages.
KEYWORD_HEADING = "What the story says about {names}"
SHORT_LEAD = (" (Lead with the central facts the sections establish: who the people are, what "
              "they are to each other, and what they did or hid, before anything else.)")


# --- the map -------------------------------------------------------------------------------

@dataclass(frozen=True)
class StoryMap:
    """The map as shown to the selection: `text`, and for each short id (b1, b2,
    ...) its beat. `beats` are in story order. `total` counts the visible beats
    before thinning (`thinned` when some were left out)."""

    text: str
    beats: tuple[Beat, ...]
    ids: Mapping[str, Beat]
    chapters: int
    total: int
    thinned: bool = False
    order_note: str = ""

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)

    def sid_of(self) -> dict[str, str]:
        return {b.id: sid for sid, b in self.ids.items()}


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def visible_beats(conn: sqlite3.Connection, scope: Scope, book_ids: Sequence[str],
                  books: Mapping[str, BookInfo] | None) -> list[Beat]:
    """Every beat of `book_ids` the reader may see, in story order, restatements of
    one moment dropped. The one visibility predicate decides: a book outside the
    scope (unread, or later in its series) has none, and a book read in part has
    none past the reader's chapter."""
    ids = sorted({b for b in book_ids if scope.allows(b)})
    try:
        found = beats_for_books(conn, ids)
    except sqlite3.OperationalError:  # a library not migrated to beats yet
        return []
    seen = [b for b in found if scope.allows(b.book_id)
            and visible_module.sees(scope.books, b.book_id, b.chapter_seq)]
    return recap_module.dedupe_beats(order_beats(seen, books))


def _chapter_label(key: tuple[str, int], numbers: Mapping, names: Mapping) -> str:
    number = numbers.get(key)
    if number is None:
        return f"## Section {key[1]}"
    name = names.get(key)
    return f"## Chapter {number}" + (f": {name}" if name else "")


def render_map(beats: Sequence[Beat], titles: Mapping[str, str], numbers: Mapping,
               names: Mapping) -> tuple[str, dict[str, Beat], int]:
    """(map text, short id -> beat, chapters shown) for `beats` in story order."""
    lines: list[str] = []
    ids: dict[str, Beat] = {}
    several = len({b.book_id for b in beats}) > 1
    book = chapter = None
    chapters = 0
    for n, b in enumerate(beats, start=1):
        if several and b.book_id != book:
            lines.append(f"# Book: {titles.get(b.book_id) or b.book_id}")
            chapter = None
        book = b.book_id
        if (b.book_id, b.chapter_seq) != chapter:
            chapter = (b.book_id, b.chapter_seq)
            chapters += 1
            lines.append(_chapter_label(chapter, numbers, names))
        sid = f"b{n}"
        ids[sid] = b
        lines.append(f"{sid} {' '.join(b.text.split())}")
    return "\n".join(lines), ids, chapters


def _mentions(beat: Beat, entity_ids: set[str], terms: set[str]) -> bool:
    if entity_ids and set(beat.entity_ids) & entity_ids:
        return True
    if not terms:
        return False
    words = set(re.findall(r"\w+", (beat.text + " " + " ".join(beat.entities)).casefold()))
    return bool(words & terms)


def fit_budget(beats: Sequence[Beat], render, budget_tokens: int,
               keep: Sequence[bool]) -> tuple[list[Beat], bool]:
    """`beats` (story order) cut to fit `budget_tokens` when rendered. The beats
    marked `keep` (they name the question's people or words) stay; the others
    are thinned to an even spread across their chapters (recap.spread_by_chapter),
    a step at a time. Only if the kept beats alone are over the budget are they
    spread too. Order is kept, and nothing is ever added: the caller has already
    applied the reading position."""
    beats = list(beats)
    if estimate_tokens(render(beats)) <= budget_tokens:
        return beats, False
    must = [b for b, k in zip(beats, keep) if k]
    rest = [b for b, k in zip(beats, keep) if not k]
    rank = {b.id: i for i, b in enumerate(beats)}

    def merged(a, b):
        return sorted([*a, *b], key=lambda x: rank[x.id])

    n = len(rest)
    while n > 0:
        n = int(n * THIN_STEP)
        chosen = merged(must, recap_module.spread_by_chapter(rest, n))
        if estimate_tokens(render(chosen)) <= budget_tokens:
            return chosen, True
    m = len(must)
    while m > 0:
        m = int(m * THIN_STEP)
        chosen = recap_module.spread_by_chapter(must, m)
        if estimate_tokens(render(chosen)) <= budget_tokens:
            return chosen, True
    return [], True


def build_map(conn: sqlite3.Connection, kuzu, *, scope: Scope, titles: Mapping[str, str],
              books: Mapping[str, BookInfo], book_ids: Sequence[str] | None = None,
              question: str = "", named_ids: Sequence[str] = (),
              budget_tokens: int | None = None) -> StoryMap | None:
    """The map of the story so far for the question's books (`book_ids`, else every
    book of the scope), or None when no beat is visible. `named_ids` and the
    question's own words choose what is kept when the map must be thinned."""
    budget = MAP_TOKEN_BUDGET if budget_tokens is None else budget_tokens
    wanted = list(book_ids) if book_ids else [b for b in titles if scope.allows(b)]
    beats = visible_beats(conn, scope, wanted, books)
    if not beats:
        return None
    # A beat was written over the whole story: under a reading position it names
    # people as the reader has met them.
    if kuzu is not None:
        beats = visible_module.shown_beats(kuzu, scope.books, beats, books)
    present = sorted({b.book_id for b in beats})
    numbers = recap_module.chapter_numbers(conn, present)
    names = recap_module.chapter_names(conn, present)

    def render(chosen):
        return render_map(chosen, titles, numbers, names)[0]

    terms = set(name_words(question))
    keep = [_mentions(b, set(named_ids), terms) for b in beats]
    shown, thinned = fit_budget(beats, render, budget, keep)
    if not shown:
        return None
    text, ids, chapters = render_map(shown, titles, numbers, names)
    passages = [Passage(n=i, chunk_id=b.chunk_id, book_id=b.book_id, chapter_seq=b.chapter_seq,
                        text="") for i, b in enumerate(shown)]
    return StoryMap(text=text, beats=tuple(shown), ids=ids, chapters=chapters, total=len(beats),
                    thinned=thinned, order_note=order_passages(passages, books).note())


_NAME_STOP = frozenset("""who whom whose what when where why how which tell explain everything
know known about between and the his her their was were is are did does do has have had
so far yet now really currently story book books novel chapter""".split())


def name_words(question: str) -> list[str]:
    """The question's words that may name someone: capitalised words (the first
    word of the question only when the question is all lower case is no clue)
    and every content word of an all-lower-case question, lower-cased."""
    tokens = re.findall(r"[^\W\d_][\w'’]*", question)
    cased = any(ch.isupper() for ch in question[1:])
    out = []
    for i, t in enumerate(tokens):
        word = re.sub(r"['’]s$", "", t).casefold()
        if len(word) < 3 or word in _NAME_STOP:
            continue
        if cased and not (t[0].isupper() and i > 0):
            continue
        out.append(word)
    return list(dict.fromkeys(out))


# --- the selection -------------------------------------------------------------------------

class MapSection(BaseModel):
    heading: str = ""
    focus: str = ""
    beats: list[str] = []


class MapConnection(BaseModel):
    conclusion: str = ""
    beats: list[str] = []


class MapSelection(BaseModel):
    answerable: bool = False
    sections: list[MapSection] = []
    connections: list[MapConnection] = []
    unsettled: list[str] = []


SELECTION_PROMPT = """You are planning a detailed answer to a reader's question about a story,
from a map of the story so far.

The map lists the recorded story beats the reader has read, in story order,
under chapter markers. Each beat has a short id (such as b12) and one sentence
saying what happens. The map is everything you know about this story. Never use
anything you may know about the book, its author or its later chapters from
outside the map: the reader has not read past the map's end, and anything from
outside it would be a spoiler or a guess.
{thinned}
Map:
{map}

Question: {question}

Return JSON with:
- "answerable": true when beats in the map answer the question, even in part;
  false when no beat bears on it.
- "sections": 1 to {max_sections} sections that answer the question as narrative
  arcs, in story order. A focused question (who someone is, one event, one
  relationship) gets 1 or 2 sections; a broad one (everything about someone, how
  several people are connected) gets more. Each section has:
  - "heading": at most 8 words that name what happens in the arc, such as "A
    forged letter and a hasty marriage"; never a bare category such as
    "Identity", "Family" or "Relationships".
  - "focus": one sentence saying what the arc tells and how it answers the
    question.
  - "beats": the ids of the beats the arc rests on, in story order. Take every
    beat that carries a central fact of the arc, wherever it is in the map:
    also scenes where the question's people are only talked about, or appear
    under another name or a description ("the stranger", "the lady").
- "connections": conclusions a careful reader can piece together from beats in
  different places, which the story implies but never states outright (for
  example, that two descriptions in different chapters name one person). Each
  has "conclusion" (one sentence, worded as an inference: "appears to", "the
  story strongly suggests") and "beats" (at least two ids it rests on). Give
  none when there is none, and never one the beats do not support.
- "unsettled": the parts of the question that no beat in the map bears on, each
  a short phrase. Empty when the map covers the question.

Rules:
- Put the central facts first in importance: what the question most needs
  (who people are, what they are to each other, their secrets, what they did and
  hid) matters more than how often someone appears. Leave out beats that are
  incidental to the question.
- No beat in two sections.
- Use only ids from the map.
"""
THINNED_NOTE = ("\nThe story is long, so the map shows every beat that names the question's "
                "people or words and an even sample of the others.\n")


def selection_prompt(question: str, story: StoryMap, max_sections: int = MAX_SECTIONS) -> str:
    return SELECTION_PROMPT.format(thinned=THINNED_NOTE if story.thinned else "", map=story.text,
                                   question=question, max_sections=max_sections)


@dataclass(frozen=True)
class Arc:
    heading: str
    focus: str
    beats: tuple[Beat, ...]
    extra: tuple[tuple[str, str, int], ...] = ()  # keyword hits: (chunk_id, book_id, chapter)


@dataclass(frozen=True)
class Inference:
    conclusion: str
    beats: tuple[Beat, ...]


@dataclass(frozen=True)
class Selection:
    answerable: bool
    arcs: tuple[Arc, ...]
    inferences: tuple[Inference, ...] = ()
    unsettled: tuple[str, ...] = ()


_SID = re.compile(r"[bB]?\s*(\d+)")


def _sids(values, story: StoryMap) -> list[str]:
    out = []
    for v in values or []:
        m = _SID.search(str(v))
        sid = f"b{m.group(1)}" if m else ""
        if sid in story.ids and sid not in out:
            out.append(sid)
    return out


def validate_selection(raw, story: StoryMap, max_sections: int = MAX_SECTIONS) -> Selection | None:
    """The selection as the answer may use it, or None when the reply is unusable
    (not the schema, or sections none of which rests on a beat of the map). Unknown ids are dropped; a beat already in an earlier
    section is dropped from a later one; a section left with no beat is dropped,
    and the plan is cut to `max_sections`. A section's beats are put in story
    order. A connection keeps only known ids and needs at least two beats."""
    if not isinstance(raw, MapSelection):
        return None
    order = {b.id: i for i, b in enumerate(story.beats)}
    used: set[str] = set()
    arcs: list[Arc] = []
    for item in raw.sections:
        mine = [s for s in _sids(item.beats, story) if s not in used]
        heading = deep_module.clean_heading(item.heading or item.focus)
        if not mine or not heading:
            continue
        used.update(mine)
        beats = sorted((story.ids[s] for s in mine), key=lambda b: order[b.id])
        arcs.append(Arc(deep_module.capitalise(heading),
                        deep_module.clean_heading(item.focus, deep_module.MAX_FOCUS_CHARS) or heading,
                        tuple(beats)))
    inferences = []
    for item in raw.connections:
        mine = _sids(item.beats, story)
        text = " ".join(str(item.conclusion or "").split())
        if len(mine) >= 2 and text:
            inferences.append(Inference(text, tuple(sorted((story.ids[s] for s in mine),
                                                           key=lambda b: order[b.id]))))
    if raw.sections and not arcs:
        return None  # sections, but none on a beat of the map: not a usable reply
    unsettled = tuple(dict.fromkeys(" ".join(str(u).split()) for u in raw.unsettled if str(u).strip()))
    return Selection(bool(raw.answerable), tuple(arcs[:max(max_sections, 0)]),
                     tuple(inferences[:MAX_INFERENCES]), unsettled)


# --- keyword candidates --------------------------------------------------------------------

def keyword_candidates(conn: sqlite3.Connection, question: str, visible,
                       limit: int = KEYWORD_HITS) -> tuple[list[tuple[str, str, int]], list[str]]:
    """(hits, words): the passages the keyword search finds for the question's
    rare or capitalised words, within `visible` (the scope's books, a reading
    position's caps included), and the words searched. A content word counts
    when the question gives it a capital (not as its first word) or when it is
    in at most RARE_PASSAGES passages of the books: a name, not a common word."""
    terms = query_terms(question)
    if not terms or (visible is not None and not visible):
        return [], []
    capital = {re.sub(r"['’]s$", "", t).casefold() for i, t in
               enumerate(re.findall(r"[^\W\d_][\w'’]*", question)) if i > 0 and t[0].isupper()}
    index = KeywordIndex(conn)
    try:
        words = []
        for t in terms:
            n = index.count(t, visible)
            if n and (t in capital or n <= RARE_PASSAGES):
                words.append(t)
        hits = index.search(" ".join(words), limit, book_ids=visible) if words else []
    finally:
        index.close()
    return hits, words


def place_hits(arcs: Sequence[Arc], hits: Sequence[tuple[str, str, int]]) -> list[Arc]:
    """Each keyword hit not already a section's passage joins the section nearest
    it in the story: the same book, the closest chapter (the first section when no
    section is in its book)."""
    arcs = list(arcs)
    if not arcs:
        return arcs
    have = {b.chunk_id for a in arcs for b in a.beats}
    extra: dict[int, list] = {}
    for hit in hits:
        chunk_id, book_id, chapter = hit
        if chunk_id in have:
            continue
        have.add(chunk_id)

        def distance(i: int) -> float:
            near = [abs(b.chapter_seq - chapter) for b in arcs[i].beats if b.book_id == book_id]
            return min(near) if near else math.inf

        best = min(range(len(arcs)), key=lambda i: (distance(i), i))
        extra.setdefault(best, []).append(hit)
    return [replace(a, extra=a.extra + tuple(extra.get(i, ()))) for i, a in enumerate(arcs)]


# --- a section's evidence ------------------------------------------------------------------

def _chunks(conn: sqlite3.Connection, ids: Sequence[str]) -> dict[str, tuple[str, int, str]]:
    out: dict[str, tuple[str, int, str]] = {}
    ids = list(dict.fromkeys(ids))
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        for chunk_id, book_id, chapter, text in conn.execute(
                "SELECT id, book_id, chapter_seq, text FROM chunks WHERE id IN"
                f" ({','.join('?' * len(batch))})", batch):
            out[str(chunk_id)] = (str(book_id), int(chapter), text or "")
    return out


def _neighbours(chunk_id: str) -> list[str]:
    """The passages either side of `chunk_id` in its chapter (`book:chapter:seq`)."""
    head, _, seq = str(chunk_id).rpartition(":")
    if not head or not seq.isdigit():
        return []
    n = int(seq)
    return [f"{head}:{n - 1}"] * (n > 0) + [f"{head}:{n + 1}"]


def arc_evidence(conn: sqlite3.Connection, beats: Sequence[Beat], *, scope: Scope,
                 books: Mapping[str, BookInfo] | None, max_chars: int = SECTION_CHARS,
                 extra: Sequence[tuple[str, str, int]] = ()) -> Evidence:
    """A section's passages: its beats' passages, then (for a beat whose quote is not
    in its own passage: the beat sits at a passage's edge) the passages either side
    of it, then the keyword hits (`extra`). Within `max_chars` the beats' own
    passages come first, spread along the arc; what is kept is numbered in story
    order. Only what the reader may see is read. The beats come with them as the
    section's map (Evidence.timeline)."""
    own = list(dict.fromkeys(b.chunk_id for b in beats))
    texts = _chunks(conn, own)
    edge = []
    for b in beats:
        text = texts.get(b.chunk_id, (None, None, ""))[2]
        if b.quote and not _segments_in(_segments(_normalise(b.quote)), _normalise(text)):
            edge += [c for c in _neighbours(b.chunk_id) if c not in own and c not in edge]
    keyword = [c for c, _, _ in extra if c not in own and c not in edge]
    texts.update(_chunks(conn, edge + keyword))

    def seen(c: str) -> bool:
        return c in texts and scope.sees(texts[c][0], texts[c][1])

    ranked = ([own[i] for i in coverage_order(len(own))] + edge + keyword)
    taken: list[str] = []
    used = 0
    truncated = False
    for c in ranked:
        if not seen(c) or c in taken:
            continue
        size = len(texts[c][2])
        if used + size > max_chars and taken:
            truncated = True
            continue
        taken.append(c)
        used += size
    unordered = [Passage(n=i, chunk_id=c, book_id=texts[c][0], chapter_seq=texts[c][1],
                         text=texts[c][2]) for i, c in enumerate(taken)]
    ordered = [unordered[pos.n] for pos in order_passages(unordered, books).ordered]
    passages = tuple(replace(p, n=i) for i, p in enumerate(ordered, start=1))
    kept = {p.chunk_id for p in passages}
    line = tuple(TimelineBeat(chunk_id=b.chunk_id, book_id=b.book_id, chapter_seq=b.chapter_seq,
                              subject=b.entities[0] if b.entities else "", text=b.text)
                 for b in beats if b.chunk_id in kept)
    return Evidence(edges=(), passages=passages, truncated=truncated, timeline=line,
                    timelines=(line,) if line else ())


# --- putting it together -------------------------------------------------------------------

_HEDGE = re.compile(r"\b(?:likely|probably|apparently|presumably|possibly|evidently)\b", re.I)
_LOWER_START = frozenset("the a an he she they his her their it its this that these those".split())


def hedged(text: str) -> str:
    """`text` worded as an inference: as it is when it already says so ("appears
    to", "suggests", "likely"), else after "The story suggests that"."""
    text = " ".join(text.split()).strip()
    if interpret.INTERPRETIVE_WORDING.search(text) or _HEDGE.search(text):
        return text
    first, _, rest = text.partition(" ")
    if first.casefold() in _LOWER_START:
        first = first.casefold()
    return f"The story suggests that {first} {rest}".strip()


async def piece_together(question: str, inferences: Sequence[Inference], *, conn, scope: Scope,
                         books: Mapping[str, BookInfo], titles: Mapping[str, str], models,
                         registry: deep_module.Registry, max_chars: int = SECTION_CHARS,
                         ) -> tuple[AnswerSection | None, list[Claim], list[Passage]]:
    """The "Putting it together" section: each conclusion the selection pieced
    together, as a hedged reading that cites checked claims from at least
    MIN_INFERENCE_PASSAGES passages of its own beats. One claims call over those
    passages and one check (the claims, and each reading by the check's reading
    test); a conclusion whose claims or reading fail is dropped. (None, [], [])
    when none stands, or there is no check to judge them."""
    if not inferences or models.check is None:
        return None, [], []
    beats = list(dict.fromkeys(b for inf in inferences for b in inf.beats))
    evidence = arc_evidence(conn, beats, scope=scope, books=books, max_chars=max_chars)
    if len(evidence.passages) < MIN_INFERENCE_PASSAGES:
        return None, [], []
    focus = "the facts these conclusions rest on: " + "; ".join(i.conclusion for i in inferences)
    spec = SectionSpec(part_of=question, max_claims=INFERENCE_CLAIMS, length="arc", focus=focus)
    result = await models.synthesize(
        _build_prompt(question, evidence, dict(titles), books=dict(books), section=spec), Synthesis)
    kept = _collapse(verify_claims(_capped(result, INFERENCE_CLAIMS), evidence.passages)[0])
    chunk_of = {p.n: p.chunk_id for p in evidence.passages}
    readings: list[Sentence] = []
    for inf in inferences:
        mine = {b.chunk_id for b in inf.beats}
        mine |= {c for b in inf.beats for c in _neighbours(b.chunk_id)}
        cited = [k for k, c in enumerate(kept, start=1) if chunk_of.get(c.passage) in mine]
        if len({kept[k - 1].passage for k in cited}) >= MIN_INFERENCE_PASSAGES:
            readings.append(Sentence(text=hedged(inf.conclusion), claims=cited, kind="reading"))
    if not readings:
        return None, [], []
    outcome = await check_answer(kept, evidence.passages, models.check, book_titles=dict(titles),
                                 sentences=readings, books=dict(books))
    if not outcome.ran or outcome.sentence_ok is None:
        return None, [], []
    standing = []
    for reading, ok in zip(readings, outcome.sentence_ok):
        good = [k for k in reading.claims if outcome.claim_ok[k - 1]]
        if ok and len({kept[k - 1].passage for k in good}) >= MIN_INFERENCE_PASSAGES:
            standing.append((reading, good))
    if not standing:
        return None, [], []
    used = sorted({k for _, good in standing for k in good})
    local = {p.n: p for p in evidence.passages}
    claims, offset, added = registry.add([kept[k - 1] for k in used], local)
    number = {k: offset + i for i, k in enumerate(used, start=1)}
    prose = []
    for i, (reading, good) in enumerate(standing):
        mine = tuple(number[k] for k in good)
        prose.append(ProseSentence(
            text=reading.text, claims=mine, kind="reading", new_paragraph=i == 0,
            passages=tuple(sorted({registry.claims[n - 1].passage for n in mine}))))
    section = AnswerSection(heading=PIECE_HEADING, prose=tuple(prose), text=compose_text(prose),
                            claims_start=offset + 1, claims_end=offset + len(claims),
                            style="prose", title=PIECE_TITLE)
    return section, claims, added


# --- the answer ----------------------------------------------------------------------------

@dataclass
class _Written:
    section: AnswerSection | None
    claims: list[Claim] = field(default_factory=list)
    added: list[Passage] = field(default_factory=list)
    redundant: bool = False


async def write_arc(arc: Arc, *, question: str, conn, scope: Scope, models,
                    titles: Mapping[str, str], books: Mapping[str, BookInfo],
                    registry: deep_module.Registry, covered: Sequence[str]) -> _Written:
    """One section, written from its own passages with the verified machinery, in
    the answer's numbering. Its writer is told the thread in story order as one
    connected account (write.ARC_LENGTH_RULE); a fact an earlier section states is
    dropped (deep._unseen). What the passages do not answer is not said here: only
    the selection may say the story does not settle something."""
    evidence = arc_evidence(conn, arc.beats, scope=scope, books=books,
                            max_chars=min(models.evidence_chars, SECTION_CHARS), extra=arc.extra)
    if not evidence.passages:
        return _Written(None)
    unseen = deep_module._unseen(registry)
    spec = SectionSpec(part_of=question, max_claims=SECTION_CLAIMS, length="arc",
                       focus=arc.focus, covered=tuple(covered), skip=unseen)
    answer = await synthesize(f"{arc.heading}: {arc.focus}", evidence, models.synthesize,
                              mode="graph", check=models.check, write=models.write,
                              book_titles=dict(titles), books=dict(books), section=spec,
                              spend_ok=getattr(models, "spend_ok", None))
    if not answer.claims:
        return _Written(None, redundant=unseen.dropped > 0)
    local = {p.n: p for p in evidence.passages}
    claims, offset, added = registry.add(answer.claims, local)
    prose = deep_module.remap_prose(answer.prose, offset, registry.claims) if answer.prose else ()
    if prose:
        prose = deep_module.keep_own(prose, offset + 1, offset + len(claims), registry.claims)
    text, style = (compose_text(prose), "prose") if prose else (_compose(claims), "claims")
    section = AnswerSection(heading=arc.heading, prose=prose, text=text, claims_start=offset + 1,
                            claims_end=offset + len(claims), style=style, note=answer.note,
                            title=arc.focus)
    return _Written(section, claims, added)


def _arc_graph(kuzu, arc: Arc, scope: Scope, books: Mapping[str, BookInfo]):
    """(seeds, rows) the graph view stages for a section: the entities its beats
    name most and their relationships in its chapters (recap.stretch_graph)."""
    keys = list(dict.fromkeys((b.book_id, b.chapter_seq) for b in arc.beats))
    stretch = recap_module.Stretch(arc.beats[0].book_id if arc.beats else "",
                                   tuple(recap_module.Chapter(b, c, ()) for b, c in keys),
                                   arc.heading, arc.focus)
    return recap_module.stretch_graph(kuzu, stretch, list(arc.beats), scope, books)


async def answer_storymap(conn, kuzu, lance, question: str, models, *, scope: Scope,
                          titles: Mapping[str, str], books: Mapping[str, BookInfo],
                          named_ids: Sequence[str] = (), book_ids: Sequence[str] | None = None,
                          on_event=None) -> Answer | None:
    """The story-map answer, or None when it does not apply (no visible beat in
    scope, or a selection that failed or found nothing): the caller then answers
    the ordinary way. Events: the `storymap` step, the `plan` step, `plan`,
    `parts`, then `section` (start and done, or skipped) per section, the
    conclusions' section, `evidence` and `short_answer`."""
    spend = deep_module.Spend()
    models = replace(models, synthesize=spend.counted(models.synthesize),
                     write=spend.counted(models.write) if models.write else None,
                     check=spend.counted(models.check) if models.check else None)
    day_ok = models.spend_ok
    models = replace(models, spend_ok=deep_module.repair_budget(spend, day_ok, TAIL_REQUESTS))

    emit(on_event, "step", name="storymap", state="start", part=None, detail=None)
    story = build_map(conn, kuzu, scope=scope, titles=titles, books=books, book_ids=book_ids,
                      question=question, named_ids=named_ids)
    if story is None:
        emit(on_event, "step", name="storymap", state="done", part=None, detail="no story beats")
        return None
    emit(on_event, "step", name="storymap", state="done", part=None,
         detail=f"{story.chapters} chapter{'s' if story.chapters != 1 else ''} · "
                f"{len(story.beats)} beats" + (f" of {story.total}" if story.thinned else ""))
    emit(on_event, "step", name="plan", state="start", part=None, detail=None)
    selection = None
    try:
        raw = await models.synthesize(selection_prompt(question, story), MapSelection)
        selection = validate_selection(raw, story)
    except Exception:  # noqa: BLE001 -- a failed selection costs this path, not the answer
        log.exception("the story-map selection failed")
    if selection is None:
        emit(on_event, "step", name="plan", state="done", part=None, detail="failed")
        return None
    visible = visible_module.restrict(scope.books, sorted({b.book_id for b in story.beats}))
    hits, words = keyword_candidates(conn, question, visible)
    arcs = list(selection.arcs)
    unsettled = selection.unsettled
    if not arcs and hits:
        # Nothing in the map, but the books name the question's words: those passages.
        names = " ".join(dict.fromkeys(
            t.capitalize() for t in re.findall(r"[^\W\d_][\w'’]*", question)
            if t.casefold() in words))
        arcs = [Arc(KEYWORD_HEADING.format(names=names), f"what the story tells about {names}",
                    (), tuple(hits))]
        unsettled = ()
    else:
        arcs = place_hits(arcs, hits)
    emit(on_event, "step", name="plan", state="done", part=None,
         detail=f"{len(arcs)} section" + ("s" if len(arcs) != 1 else ""))
    if not arcs:
        return None
    emit(on_event, "plan", scope=story.order_note, candidates=len(story.beats),
         sections=[{"index": i, "heading": a.heading, "title": a.focus, "entities": []}
                   for i, a in enumerate(arcs)])
    emit(on_event, "parts", sub_questions=[a.heading for a in arcs])

    registry = deep_module.Registry()
    done: list[AnswerSection] = []
    edges: list = []
    seeds: dict = {}
    skipped: list[str] = []
    failures: list[BaseException] = []
    empties = 0
    for index, arc in enumerate(arcs):
        reason = None
        if spend.n + deep_module.SECTION_REQUESTS + TAIL_REQUESTS > MAX_REQUESTS:
            reason = "budget"
        elif day_ok is not None and not day_ok():
            reason = "reserve"
        if reason:
            skipped.append(arc.heading)
            emit(on_event, "section", index=index, state="skipped", kind="section",
                 heading=arc.heading, reason=reason)
            continue
        emit(on_event, "step", name="section", state="start", part=index, detail=None)
        emit(on_event, "section", index=index, state="start", kind="section", heading=arc.heading,
             title=arc.focus)
        found_seeds, rows = _arc_graph(kuzu, arc, scope, books) if arc.beats else ([], [])
        if found_seeds:
            emit(on_event, "seeds", part=index, entities=list(found_seeds))
            emit(on_event, "edges", part=index, template="across_books", total=len(rows),
                 edges=rows[:EDGES_PER_PART_CAP])
            edges += rows
            for s in found_seeds:
                seeds.setdefault(s.id, s)
        try:
            written = await write_arc(arc, question=question, conn=conn, scope=scope,
                                      models=models, titles=titles, books=books,
                                      registry=registry, covered=[d.heading for d in done])
        except Exception as err:  # noqa: BLE001 -- one section failing leaves the others
            log.exception("story-map section %r failed", arc.heading)
            failures.append(err)
            emit(on_event, "section", index=index, state="done", kind="section",
                 heading=arc.heading, style="failed", text="", prose=[], claims=[],
                 claims_range=None, passages=[], note="the section could not be written")
            emit(on_event, "step", name="section", state="done", part=index, detail="failed")
            continue
        if written.section is None:
            empties += 0 if written.redundant else 1
            emit(on_event, "section", index=index, state="done", kind="section",
                 heading=arc.heading, style="empty", text="", prose=[], claims=[],
                 claims_range=None, passages=[], note=None)
            emit(on_event, "step", name="section", state="done", part=index,
                 detail="nothing found")
            continue
        done.append(written.section)
        emit(on_event, "section", **deep_module._section_event(
            index, "section", written.section, arc.heading, written.claims, written.added,
            written.section.style), title=arc.focus)
        emit(on_event, "step", name="section", state="done", part=index,
             detail=f"{len(written.claims)} claims")
    if not done:
        if failures and len(failures) + len(skipped) == len(arcs):
            raise failures[-1]  # nothing worked, and not for want of budget: say why
        return None

    # The conclusions a reader can piece together, each checked as a reading.
    index = len(arcs)
    if selection.inferences and (day_ok is None or day_ok()):
        emit(on_event, "step", name="section", state="start", part=index, detail=None)
        emit(on_event, "section", index=index, state="start", kind="section",
             heading=PIECE_HEADING, title=PIECE_TITLE)
        try:
            piece, claims, added = await piece_together(
                question, selection.inferences, conn=conn, scope=scope, books=books,
                titles=titles, models=models, registry=registry,
                max_chars=min(models.evidence_chars, SECTION_CHARS))
        except Exception:  # noqa: BLE001 -- the sections stand without it
            log.exception("the story-map conclusions failed")
            piece, claims, added = None, [], []
        if piece is None:
            emit(on_event, "section", index=index, state="done", kind="section",
                 heading=PIECE_HEADING, style="empty", text="", prose=[], claims=[],
                 claims_range=None, passages=[], note=None)
            emit(on_event, "step", name="section", state="done", part=index,
                 detail="nothing held up")
        else:
            done.append(piece)
            emit(on_event, "section", **deep_module._section_event(
                index, "section", piece, PIECE_HEADING, claims, added, "prose"), title=PIECE_TITLE)
            emit(on_event, "step", name="section", state="done", part=index,
                 detail=f"{len(piece.prose)} conclusion" + ("s" if len(piece.prose) != 1 else ""))

    claims, passages = registry.claims, registry.passages
    emit(on_event, "evidence", chunk_ids=[p.chunk_id for p in passages],
         edge_keys=[edge_key(e) for e in dict.fromkeys(edges)])
    short = await deep_module.short_answer(
        question + SHORT_LEAD, done, claims, passages,
        replace(models, spend_ok=deep_module.repair_budget(spend, day_ok, 0)),
        book_titles=dict(titles), books=dict(books))
    if unsettled:
        short = (*short, ProseSentence(text=f"{UNSETTLED_LEAD} {'; '.join(unsettled)}.",
                                       claims=(), passages=(), kind="limit", short=True))
    emit(on_event, "short_answer", prose=list(short), text=compose_text(short),
         claims=[c.model_dump() for c in claims],
         passages=[deep_module._passage_json(p) for p in passages])
    notes = [CHECK_SKIPPED_NOTE] if any(s.note and CHECK_SKIPPED_NOTE in s.note for s in done) else []
    if skipped:
        notes.append("stopped at the request limit; not written: " + "; ".join(skipped))
    return Answer(
        text=compose_sections(done, short), passages=tuple(passages), mode="graph",
        template="storymap", note="; ".join(notes) or None, model=models.synthesis_model(),
        sub_questions=tuple(s.heading for s in done), claims=tuple(claims),
        edges=tuple(dict.fromkeys(edges)), seeds=tuple(seeds.values()),
        answer_style="sectioned", sections=tuple(done), short_answer=short,
        requests=spend.n, unwritten=len(failures) + empties)
