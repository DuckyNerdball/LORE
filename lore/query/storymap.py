"""Story-map answers: the reader's whole story so far, read once, then written up
as the arcs that answer the question (switch STORY_MAP, on by default). Every
question takes this path; the ordinary one is its fallback.

Measured on the reveals set (evals/answer_quality/reveals.json): answers about
people, relationships, secrets and hidden identities missed the central facts.
Retrieval seeded from the named entity's neighbourhood reached 15% of the
passages that hold the answers, because the key facts sit in other characters'
scenes, about people the text does not name there ("the stranger"). The answers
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
2. The selection (`selection_prompt`, one model call) decides the answer first:
   what the reader should conclude, with the beats that establish it, and
   whether the story settles the question. Then only the sections that show and
   explain that answer (as many as it needs, at most MAX_SECTIONS, and it says
   why), each a narrative arc in story order with the beat ids it rests on; the
   connections a reader can piece together from beats in
   different places; and what no beat bears on. The model is told the map is all
   it knows: no knowledge of the book from outside it.
3. Evidence: each section's passages are its beats' passages (and the
   neighbouring passage when a beat's quote is not in its own), numbered in story
   order. Rare or capitalised words of the question are also looked up by keyword
   (lore/query/keyword.py), so a person no beat names is still found.
4. Writing (sections in story order for a narrative question; at most
   ARC_MAX_SENTENCES each): each section through the verified machinery (synthesize with an "arc"
   section): quoted claims, the faithfulness check, and a writer told to tell the
   thread in story order as one connected account, plainly, with no preamble.
   Nothing is told twice (graded 2026-12-03: the first version repeated itself
   throughout): a claim restating an earlier section's, from any passage, is
   dropped; a later writer is shown what the earlier sections told; and a written
   sentence that retells an earlier one is dropped (`drop_retold`). "Putting it
   together" then states the pieced-together conclusions the sections have not
   told, as hedged readings; each must rest on checked claims from at least two
   passages and pass the check's reading test, or it is dropped.
5. The short answer (`lead_answer`) is written from the claims of the answer's
   own passages, told the selection's answer, and opened by the question's form
   (`answer_form`): the fact asked for, the relationship, or a short gist. One
   small call asks whether it answers the question directly; if not, it is
   written once more, told why. A body sentence that restates it goes
   (`drop_echoes`). "The story so far doesn't settle ..." names only a main
   part of the question that no claim of the answer speaks to
   (`open_questions`); when in doubt, nothing.
6. Only a judgement or a comparison the story leaves open (the selection's
   `settled` false) is weighed: planned as the grounds on each side (or one
   section per side or contrast), with a position and the strongest case
   against it, both checked as readings; the position opens the short answer and
   the counter-case closes the answer. A question the story settles never gets
   a case against, whatever the decomposer made of it.
   A question for one fact also reads, in its first section, the passages
   nearest the question by vector (`with_retrieved`).

7. Threads: the selection also names the threads bound up with the
   subject's story (a child, a secret, a wrong done, a lost thing, a former name, a
   victim) with every beat about each, also beats that never name the subject,
   and follows each to what it became. Each thread becomes a section, or folds
   into one, and its chain ("whose child, found by whom, raised as whom, who it
   appears to be now") is a reading in "Putting it together", checked like any
   other. So the selection does not have to notice them unaided, it is shown the
   beats about the people and things the graph ties to the subject (kin, lovers,
   victims, possessions, and the kin of the closest ones), from relationships
   the reader has reached, and the subject's other names the reader has met
   (identity.py, shared with the codex).

LORE's own words ("the map", a beat, a beat id) never reach the reader: the
selection is told not to use them, and code drops what does (`internal`).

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

from pydantic import BaseModel, model_validator

from lore.beats.store import Beat, beats_for_books
from lore.query import deep as deep_module
from lore.query import interpret
from lore.query import identity as identity_module
from lore.query import recap as recap_module
from lore.query import visible as visible_module
from lore.query import write as write_module
from lore.query.events import EDGES_PER_PART_CAP, edge_key, emit
from lore.query.identity import THREADS_FIELD, MapThread, Thread, names_note, parse_threads  # noqa: F401
from lore.query.keyword import KeywordIndex, query_terms
from lore.query.models import (
    Answer, AnswerSection, BookInfo, Claim, Evidence, Passage, ProseSentence, SectionSpec,
    TimelineBeat,
)
from lore.query.position import order_passages
from lore.query.scope import Scope
from lore.query.synthesize import (
    CHECK_SKIPPED_NOTE, Synthesis, _build_prompt, _capped, _collapse, _compose, _normalise,
    _numbers, _overlap, _segments, _segments_in, check_answer, synthesize, verify_claims,
)
from lore.query.timeline import coverage_order, order_beats
from lore.query.write import Sentence, compose_sections, compose_text

log = logging.getLogger(__name__)

# The switch (CONTRIBUTING.md: an answer-quality change ships off until it wins a
# blind paired eval on held-out questions). On since 2026-12-04: on all 58 eval
# questions (reveals, mixed and a held-out book), graded blind, the story map was
# preferred 38 to 15 (sign test p = 0.002) with more core facts (72% against 48%)
# and fewer false claims. Every question takes this path; for a question for one
# fact, the ordinary path's strength, the passages nearest the question by vector
# and keyword, joins the first section's evidence (with_retrieved). Off: every
# question goes the ordinary way.
STORY_MAP = True

# The map's size. Measured 2026-12-03: a whole long novel's beats (1,922 for one
# of ~1,200 pages) come to ~43k tokens, so one book always fits and only a long
# series is thinned. ~4 characters a token, as the evidence budgets assume.
MAP_TOKEN_BUDGET = 60_000
CHARS_PER_TOKEN = 4
# Each round of thinning keeps this share of the beats it may still drop.
THIN_STEP = 0.85
# Sections the selection may plan, and what one section may keep and read.
MAX_SECTIONS = 6
SECTION_CLAIMS = 8
SECTION_CHARS = 18_000
# Who someone really is: few sections (the reveal, the chain, the evidence), each
# keeping up to IDENTITY_SECTION_CLAIMS, and the whole answer guarded at
# IDENTITY_CLAIMS: its length is the guard, not its number of sections.
IDENTITY_SECTION_CLAIMS = 16
IDENTITY_CLAIMS = 30
# Keyword hits for the question's rare or capitalised words: how many, and the share
# of the books' passages a word may be in and still count as rare (a name, not a
# common word), with a floor for a short book. A share, not a count, so it holds
# for a novella and a long series alike.
KEYWORD_HITS = 6
RARE_SHARE = 0.02
RARE_FLOOR = 5
# A pieced-together conclusion rests on checked claims from at least this many passages.
MIN_INFERENCE_PASSAGES = 2
MAX_INFERENCES = 4
# Threads: at most this many, each with a chain reading on top of MAX_INFERENCES.
MAX_THREADS = identity_module.MAX_THREADS
INFERENCE_CLAIMS = 24
# Requests: as a deep answer (deep.DEEP_MAX_REQUESTS), with the conclusions
# (claims + check, and one restatement: write + check) and the short answer
# (write + check, the directness check, and one rewrite: write + check) kept back.
MAX_REQUESTS = deep_module.DEEP_MAX_REQUESTS
TAIL_REQUESTS = 9

PIECE_HEADING = "Putting it together"
PIECE_TITLE = "What the story implies but does not say outright"
UNSETTLED_LEAD = "The story so far doesn't settle:"
# Said in a section heading when the keyword search alone found the passages.
KEYWORD_HEADING = "What the story says about {names}"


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


class MapAnswer(BaseModel):
    text: str = ""
    beats: list[str] = []


class MapSelection(BaseModel):
    """The selection's reply. `answer`, `settled`, `scope`, `identity` and
    `threads` are required in the schema the model is given, so it always answers
    them; a reply that leaves one out still validates (no answer, settled, not an
    identity question, no threads)."""

    answerable: bool = False
    answer: MapAnswer
    settled: bool
    scope: str
    identity: bool
    sections: list[MapSection] = []
    connections: list[MapConnection] = []
    threads: list[MapThread]
    # A judgement or a comparison the story leaves open: the position the story's
    # evidence supports, and the strongest case against it.
    position: MapConnection = MapConnection()
    counter: MapConnection = MapConnection()
    unsettled: list[str] = []

    @model_validator(mode="before")
    @classmethod
    def _defaults(cls, data):
        if isinstance(data, dict):
            fill = {"answer": {}, "settled": True, "scope": "", "identity": False,
                    "threads": []}
            data = {**data, **{k: v for k, v in fill.items() if data.get(k) is None}}
        return data


# How the answer is told: a comparison (its words say so) has its own heading for
# the case the other way; whether a question takes a position at all is the
# selection's to say (`settled`), never the decomposer's.
FACTUAL, INTERPRETIVE, COMPARISON = "factual", "interpretive", "comparison"
_COMPARISON = re.compile(r"\b(?:compare[sd]?|comparing|comparison|contrast|versus|vs\.?"
                         r"|differ(?:s|ent|ence|ences)?|which of (?:them|the two|these)"
                         r"|alike|similar(?:ity|ities)?)\b", re.I)


def question_kind(question: str, part_kinds: Sequence[str] = ()) -> str:
    """"comparison" when the question compares (its words say so), else "factual".
    `part_kinds` is not read: a judgement is the selection's to find (`settled`)."""
    return COMPARISON if _COMPARISON.search(question) else FACTUAL


SELECTION_PROMPT = """You are planning the answer to a reader's question about a story, from a
map of the part of the story the reader has read.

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
{hints}
First decide the answer, then plan only what shows it. Return JSON with:
- "answerable": true when beats in the map answer the question, even in part;
  false when no beat bears on it.
- "answer": what the reader should conclude, decided first.
  - "text": 1 to 3 sentences that answer the question directly, as asked, in
    the story's own terms: for "who is X really", who X really is; for "where",
    the place; for a relationship, what the two are to each other; for a broad
    question, the heart of it. Where the story only implies it, say so ("the
    story strongly suggests").
  - "beats": the ids of the beats that establish it, also those of the threads
    and connections it rests on.
- "settled": true when the map settles the question (the story states the
  answer, or the beats make it plain, even if a character in the story does not
  know it); false when the question asks for a judgement or a comparison the
  story leaves open, or the story has not answered it yet. A question that asks
  the reader to judge someone (whether they are good at something, right, to
  blame, what kind of person they are) is open unless the story itself gives
  that verdict as plain fact: the beats then are grounds, not the answer.
- "identity": true when the question asks who someone really is (a hidden
  identity, a false or former name, where they truly come from); false for
  anything else, also for everything someone has done or who someone is in the
  story.
- "scope": one sentence: how many sections this answer needs and why. A direct
  question (one fact, one event, one relationship) needs the scene that shows
  the answer and what leads to it: one or two short sections. Who someone
  really is ("identity") needs the reveal, the chain from where their names
  begin to who they are now (a thread's chain says it), and one section of the
  evidence for the reveal: a cover story the chain already implies is not told
  again, and a thread replaces a narrative section, never adds one. A question
  who someone is (not who they really are) asks to meet them: what they are and
  do in the story, and how the others see them. A question about everything
  someone has done needs more: every stretch of their story, to its latest
  events.
- "sections": the sections that show and explain the answer, in story order,
  never more than {max_sections}, each needed for the answer; leave out a stretch
  of the story the answer does not need. Each section has:
  - "heading": at most 8 words that name what happens in it, such as "A
    quarrel at the harvest fair"; never a bare category such as
    "Identity", "Family" or "Relationships".
  - "focus": one sentence saying what it tells and how it supports the answer.
  - "beats": the ids of the beats it rests on, in story order. Take every
    beat that carries a central fact of it, wherever it is in the map: also
    scenes where the question's people are only talked about, or appear under
    another name or a description ("the stranger", "the woman in grey").
- "connections": conclusions a careful reader can piece together from beats in
  different places, which the story implies but never states outright (for
  example, that two descriptions in different chapters name one person). Each
  has "conclusion" (one sentence, worded as an inference: "appears to", "the
  story strongly suggests") and "beats" (at least two ids it rests on). Give
  none when there is none, never one the beats do not support, and never one
  that only repeats what a beat states outright.
{threads}- "position" and "counter": only when "settled" is false because the question
  asks for a judgement or a comparison the story leaves open; otherwise leave
  both empty. Then make the sections the grounds on each side (or one per
  person or thing compared), and give:
  - "position": one or two sentences taking the position the beats support
    (which way the evidence leans, or that it is evenly split; for a
    comparison, how they compare), worded as a reading ("the story suggests",
    "on what the story shows"), with "beats": the ids it rests on, from both
    sides. Never decide it from outside knowledge.
  - "counter": the strongest case against that position, worded the same way,
    with "beats": the ids it rests on. Empty when the beats give none.
- "unsettled": only the main parts of the question that no beat in the map bears
  on at all, each a short phrase. Leave it empty when the map answers the
  question, and never list a detail the sections give or one you are unsure of.

Rules:
- The answer comes first, and the first section must hold the beats that
  establish it. Put the central facts first in importance: what the question
  most needs (who people are, what they are to each other, their secrets, what
  they did and hid) matters more than how often someone appears. Leave out
  beats that are incidental to the question.
- For a question about an event, the first section must carry the event's
  outcome (who died, was hurt, escaped, was taken or found) and how it was done
  (the trick, the weapon, the means), before any background.
- For a question about when, where or how something happened, find the beat
  where it happens (for a first or last time, the earliest or latest one): a
  later scene where someone recalls or retells it is not the occurrence.
- A cover story, a false name or a rumour the story later sees through is not
  the answer: the answer is what the story shows to be true.
- No beat in two sections.
- When the question names a person by a surname, a title or a role (for
  example "the colonel", "Mr. Lane", "the stranger's father"), look for every
  beat that names that surname, title or role, also under another first name or
  a description, and connect them to the person asked about when the beats
  support it; give such a link as a connection (an inference), not as a fact.
- Use only ids from the map.
- Write every heading, focus, conclusion and phrase about the story itself:
  never use the words "map", "beat" or "id" in them.
"""
THINNED_NOTE = ("\nThe story is long, so the map shows every beat that names the question's "
                "people or words and an even sample of the others.\n")


def selection_prompt(question: str, story: StoryMap, max_sections: int = MAX_SECTIONS,
                     kind: str = FACTUAL, *, found: Sequence[str] = (),
                     together: Sequence[str] = (), pair: Sequence[str] = (),
                     tied: Sequence[str] = (), subject: str = "",
                     tie_names: Sequence[str] = (),
                     events: Sequence[tuple[Sequence[str], Sequence[str]]] = ()) -> str:
    """The selection's prompt. `found`: ids of the beats in the passages the
    keyword search found for the question's rarer words; `together`: ids of the
    beats that name both people of a relationship question (`pair`, their
    names); `tied`: ids of the beats about the people and things tied to the
    question's `subject` (`tie_names`, those the reader has met); `events`: pairs
    of ids, the beats where a name of the subject begins and those of a scene
    elsewhere that may tell the same event (identity.same_event). All are
    pointers for the selection, listed after the question."""
    hints = ""
    if found:
        hints += FOUND_HINT.format(ids=", ".join(found))
    if together and len(pair) >= 2:
        hints += TOGETHER_HINT.format(a=pair[0], b=pair[1], ids=", ".join(together))
    if tied and subject:
        names = f" ({', '.join(tie_names)})" if tie_names else ""
        hints += TIES_HINT.format(subject=subject, names=names, ids=", ".join(tied))
    if subject:
        for own, other in events:
            if own and other:
                hints += SAME_EVENT_HINT.format(subject=subject, a=", ".join(own),
                                                b=", ".join(other))
    return SELECTION_PROMPT.format(thinned=THINNED_NOTE if story.thinned else "", map=story.text,
                                   question=question, max_sections=max_sections, hints=hints,
                                   threads=THREADS_FIELD)


# Pointers given with the question (see selection_prompt).
FOUND_HINT = ("\nThese beats are in passages that name the question's rarer words; look at "
              "them first: {ids}\n")
TOGETHER_HINT = ("\nThese beats name both {a} and {b}; the first section must say what the two "
                 "are to each other, from them: {ids}\n")
TIES_HINT = ("\nThese beats are about people and things tied to {subject}{names}, also where "
             "{subject} is not named; follow them as threads: {ids}\n")
SAME_EVENT_HINT = ("\nThese beats may tell one event from two places in the story: where a name "
                   "of {subject} begins ({a}), and a scene elsewhere that shares its rare words "
                   "({b}). Where both tell the same event (the same place, the same thing done), "
                   "follow the thread through both: the other scene may say whose it was and "
                   "who it began with; give that link as an inference. Where they do not, leave "
                   "them.\n")
MAX_HINT_IDS = 40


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
    threads: tuple[Thread, ...] = ()
    unsettled: tuple[str, ...] = ()
    position: Inference | None = None
    counter: Inference | None = None
    # The answer, decided first: its text (the selection's words, a guide for the
    # short answer's writer, never shown as such) and the beats that establish it.
    answer: str = ""
    answer_beats: tuple[Beat, ...] = ()
    settled: bool = True
    # Who someone really is (the selection's `identity`): the answer is the reveal,
    # the chain and one section of evidence, sized by IDENTITY_CLAIMS.
    identity: bool = False


_SID = re.compile(r"[bB]?\s*(\d+)")
# The words of LORE's own machinery that must never reach the reader: "the map",
# a beat (the noun) and a beat id. A book's own map ("a map of the fort") and the
# verb ("he beat the drum") are left alone.
INTERNAL = re.compile(
    r"\bstory[- ]map\b|\b(?:in|from|beyond|before|after|past|outside) the map\b"
    r"|\bthe map'?s (?:end|coverage|start|scope|beats?)\b"
    r"|\b(?:no|any|every|these|those|other) beats?\b(?!\s+(?:him|her|them|it|his|their))"
    r"|\bbeat ids?\b|\bbeats? (?:in|of) the map\b|\b[bB]\d{1,5}\b", re.I)


# Stricter, for the selection's own phrases (an unsettled item, a conclusion): any
# "map" or "beat" there is about the map, not the book.
MACHINE_WORDS = re.compile(r"\b(?:maps?|beats?)\b", re.I)


def internal(text: str) -> bool:
    """Whether `text` speaks of LORE's own machinery (the map, its beats, their ids)."""
    return bool(INTERNAL.search(text or ""))


def _sids(values, story: StoryMap) -> list[str]:
    out = []
    for v in values or []:
        m = _SID.search(str(v))
        sid = f"b{m.group(1)}" if m else ""
        if sid in story.ids and sid not in out:
            out.append(sid)
    return out


def _plain(text: str, limit: int = deep_module.MAX_HEADING_CHARS) -> str:
    """A selection-written heading or focus, cleaned; "" when it speaks of the map."""
    text = deep_module.clean_heading(text, limit)
    return "" if internal(text) else text


def _inference(item, story: StoryMap, order: Mapping[str, int]) -> Inference | None:
    if item is None:
        return None
    mine = _sids(getattr(item, "beats", None), story)
    text = " ".join(str(getattr(item, "conclusion", "") or "").split())
    if len(mine) < 2 or not text or internal(text) or MACHINE_WORDS.search(text):
        return None
    return Inference(text, tuple(sorted((story.ids[s] for s in mine), key=lambda b: order[b.id])))


def validate_selection(raw, story: StoryMap, max_sections: int = MAX_SECTIONS) -> Selection | None:
    """The selection as the answer may use it, or None when the reply is unusable
    (not the schema, or sections none of which rests on a beat of the map).
    Unknown ids are dropped; a beat already in an earlier section is dropped from
    a later one; a section left with no beat is dropped, and the plan is cut to
    `max_sections`. A section's beats are put in story order. A connection (and a
    position or counter-case) keeps only known ids and needs at least two beats.
    Nothing that speaks of the map itself is kept: such a heading gives way to
    its focus, and such a conclusion or unsettled phrase is dropped. A position
    and a counter-case are kept only when the story leaves the question open
    (`settled` false)."""
    if not isinstance(raw, MapSelection):
        return None
    order = {b.id: i for i, b in enumerate(story.beats)}
    used: set[str] = set()
    arcs: list[Arc] = []
    for item in raw.sections:
        mine = [s for s in _sids(item.beats, story) if s not in used]
        focus = _plain(item.focus, deep_module.MAX_FOCUS_CHARS)
        heading = _plain(item.heading) or _plain(item.focus)
        if not mine or not heading:
            continue
        used.update(mine)
        beats = sorted((story.ids[s] for s in mine), key=lambda b: order[b.id])
        arcs.append(Arc(deep_module.capitalise(heading), focus or heading, tuple(beats)))
    if raw.sections and not arcs:
        return None  # sections, but none on a beat of the map: not a usable reply
    inferences = [i for i in (_inference(c, story, order) for c in raw.connections) if i]
    unsettled = tuple(dict.fromkeys(
        " ".join(str(u).split()) for u in raw.unsettled
        if str(u).strip() and not internal(str(u)) and not MACHINE_WORDS.search(str(u))))
    def plain_phrase(text: str) -> str:
        text = " ".join(str(text or "").split())
        return "" if internal(text) or MACHINE_WORDS.search(text) else text
    threads = parse_threads(getattr(raw, "threads", None) or [],
                            lambda ids: [story.ids[s] for s in _sids(ids, story)],
                            clean=plain_phrase, order=order, limit=MAX_THREADS)
    threads = [replace(t, name=_plain(t.name)) for t in threads if _plain(t.name)]
    answer = getattr(raw, "answer", None)
    said = plain_phrase(answer.text) if answer is not None else ""
    beats = tuple(sorted((story.ids[s] for s in _sids(answer.beats, story)),
                         key=lambda b: order[b.id])) if answer is not None else ()
    settled = bool(getattr(raw, "settled", True))
    # What the answer leaves open is said only when the story leaves it open.
    unsettled = () if settled else unsettled
    # A position and a counter-case only for what the story leaves open.
    position = None if settled else _inference(raw.position, story, order)
    counter = None if settled else _inference(raw.counter, story, order)
    return Selection(bool(raw.answerable), tuple(arcs[:max(max_sections, 0)]),
                     tuple(inferences[:MAX_INFERENCES]), tuple(threads[:MAX_THREADS]), unsettled,
                     position, counter, said, beats, settled,
                     bool(getattr(raw, "identity", False)))


# --- what the answer may say it leaves open, and what it already said ------------------------

_STOP = frozenset("""about after again also among an and any are because been before being both
but can could did does doing done down during each else even ever every from further had has
have having her here hers him his how into its itself just more most much must never nor not now
off once only other ought our ours out over own same she should some such than that the their
theirs them then there these they this those through too under until upon very was were what
when where whether which while who whom whose why will with would you your yet whom story
reader question answer passages passage settled settle unsettled named name never given exactly
outright stated states state book books chapter chapters""".split())


def content_words(text: str, shortest: int = 4) -> set[str]:
    """Lower-cased words of `shortest` or more letters, function words left out, a
    possessive "'s" and a plural or verb "s" dropped: what two sentences must share
    to tell one fact."""
    words = (re.sub(r"(?:['’]s|(?<=[^s])s)$", "", w)
             for w in re.findall(r"[^\W\d_][\w'’]*", (text or "").casefold()))
    return {w for w in words if len(w) >= shortest and w not in _STOP}


def open_questions(unsettled: Sequence[str], claims: Sequence[Claim], question: str,
                   answerable: bool) -> list[str]:
    """The unsettled phrases the answer may show. When in doubt, none: a phrase
    is shown only when no claim of the answer shares a word with it (the answer
    may well have told it), and, when the selection found the question
    answerable, only when it is a main part of the question (it shares a word
    with the question), never a sub-detail. A phrase that speaks of the map is
    never shown."""
    said = (set().union(*(content_words(f"{c.text} {c.quote}", 3) for c in claims))
            if claims else set())
    asked = content_words(question, 3)
    out = []
    for item in unsettled:
        words = content_words(item, 3)
        if not words or internal(item) or MACHINE_WORDS.search(item) or words & said:
            continue
        if answerable and not words & asked:
            continue
        out.append(item)
    return out


# A sentence whose content words are this share of one earlier sentence's retells it;
# with a passage in common (the two cite the same text), a lower share is enough.
# Half the words is where two sentences stop telling different facts about the same
# people; a shared passage removes the doubt that the overlap is chance.
RETELL_SHARE = 0.5
# A reading (a conclusion, a counter-case) restating what the sections told adds
# nothing at all, so a lower share drops it.
READING_SHARE = 0.4
SAME_PASSAGE_SHARE = 0.4


def overlap_share(text: str, other: str) -> float:
    """The share of `text`'s content words that are also in `other`."""
    mine = content_words(text)
    return len(mine & content_words(other)) / len(mine) if mine else 0.0


def retells(text: str, earlier: Sequence[str], share: float = RETELL_SHARE) -> bool:
    """Whether `text` tells again what one earlier sentence told: at least `share`
    of its content words (and at least three) are in that sentence."""
    mine = content_words(text)
    if len(mine) < 3:
        return False
    return any(len(mine & content_words(e)) >= max(3, share * len(mine)) for e in earlier)


def retells_sentence(sentence: ProseSentence, earlier: Sequence[ProseSentence]) -> bool:
    """`retells` for written sentences: also when one earlier sentence cites a
    passage this one cites and shares SAME_PASSAGE_SHARE of its content words."""
    mine = content_words(sentence.text)
    if len(mine) < 3:
        return False
    cited = set(sentence.passages)
    for e in earlier:
        shared = len(mine & content_words(e.text))
        if shared >= max(3, RETELL_SHARE * len(mine)):
            return True
        if cited & set(e.passages) and shared >= max(2, SAME_PASSAGE_SHARE * len(mine)):
            return True
    return False


def drop_retold(prose: Sequence[ProseSentence],
                earlier: Sequence[ProseSentence]) -> tuple[ProseSentence, ...]:
    """`prose` without the fact sentences that retell an earlier sentence: one of
    `earlier` (the sections before it) or one before it in `prose` itself
    (`retells_sentence`). A dropped first sentence of a paragraph passes the
    paragraph mark on. Code's own sentences (no claims) and readings stay."""
    out: list[ProseSentence] = []
    told = list(earlier)
    carry = False
    for s in prose:
        if s.kind == "fact" and s.claims and retells_sentence(s, told):
            carry = carry or s.new_paragraph
            continue
        if carry:
            s, carry = replace(s, new_paragraph=True), False
        out.append(s)
        told.append(s)
    return tuple(out)


# An arc section tells at most this many sentences: what serves the question.
ARC_MAX_SENTENCES = 6


def capped_prose(prose: Sequence[ProseSentence], terms: set[str],
                 most: int = ARC_MAX_SENTENCES) -> tuple[ProseSentence, ...]:
    """`prose` cut to `most` sentences by dropping, one at a time, the sentence
    that serves the question least: the fewest of `terms` (the question's and the
    section's own words), the later of two that tie. The opening stays, and so
    does any sentence the next one leans on ("He ...", "Then ...")."""
    out = list(prose)
    while len(out) > most:
        candidates = [i for i in range(1, len(out))
                      if not (i + 1 < len(out) and write_module.leans_back(out[i + 1].text))]
        if not candidates:
            break
        worst = min(candidates, key=lambda i: (len(content_words(out[i].text) & terms), -i))
        gone = out.pop(worst)
        if gone.new_paragraph and worst < len(out):
            out[worst] = replace(out[worst], new_paragraph=True)
    return tuple(out)


# A preamble the reader does not need before the answer; stripped from fact sentences.
_PREAMBLE = re.compile(
    r"^(?:on balance|all in all|in short|in sum|in summary|overall|taken together|in the end"
    r"|ultimately|essentially|in essence|to sum up|simply put)\s*,\s*", re.I)


def unpreambled(prose: Sequence[ProseSentence]) -> tuple[ProseSentence, ...]:
    """Fact sentences without an opening preamble ("On balance, ..."), and no
    sentence that speaks of the map itself (the writer's text, checked as it is;
    removing a preamble adds nothing to it)."""
    out = []
    for s in prose:
        if internal(s.text):
            continue
        if s.kind == "fact":
            text = _PREAMBLE.sub("", s.text)
            if text != s.text and text:
                s = replace(s, text=text[0].upper() + text[1:])
        out.append(s)
    return tuple(out)


# --- keyword candidates --------------------------------------------------------------------

def keyword_candidates(conn: sqlite3.Connection, question: str, visible,
                       limit: int = KEYWORD_HITS) -> tuple[list[tuple[str, str, int]], list[str]]:
    """(hits, words): the passages the keyword search finds for the question's
    rare or capitalised words, within `visible` (the scope's books, a reading
    position's caps included), and the words searched. A content word counts
    when the question gives it a capital (not as its first word) or when it is
    in at most RARE_SHARE of the books' passages (RARE_FLOOR for a short book): a
    name, not a common word."""
    terms = query_terms(question)
    if not terms or (visible is not None and not visible):
        return [], []
    capital = {re.sub(r"['’]s$", "", t).casefold() for i, t in
               enumerate(re.findall(r"[^\W\d_][\w'’]*", question)) if i > 0 and t[0].isupper()}
    index = KeywordIndex(conn)
    try:
        rare = max(RARE_FLOOR, RARE_SHARE * index.size(visible))
        words = []
        for t in terms:
            n = index.count(t, visible)
            if n and (t in capital or n <= rare):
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


# --- two people asked about together -------------------------------------------------------

CO_MENTION_BEATS = 10
CO_MENTION_PASSAGES = 4


def pair_names(story: StoryMap, named_ids: Sequence[str]) -> list[tuple[str, list[str]]]:
    """The first two entities the question names that the map's beats name, each
    with the names the beats give it (as the reader has met them)."""
    out: list[tuple[str, list[str]]] = []
    for entity_id in dict.fromkeys(named_ids):
        names = list(dict.fromkeys(
            name for b in story.beats for name, e in zip(b.entities, b.entity_ids)
            if e == entity_id and name))
        if names:
            out.append((entity_id, names))
        if len(out) == 2:
            break
    return out


def _name_terms(names: Sequence[str]) -> set[str]:
    return set().union(*(deep_module._name_words(n) for n in names)) if names else set()


def co_mentions(story: StoryMap, pair: Sequence[tuple[str, list[str]]]) -> list[Beat]:
    """The beats (story order) that name both people of `pair`: linked to both,
    or naming a word of each one's names."""
    if len(pair) < 2:
        return []
    (a, a_names), (b, b_names) = pair[0], pair[1]
    a_words, b_words = _name_terms(a_names), _name_terms(b_names)
    out = []
    for beat in story.beats:
        ids = set(beat.entity_ids)
        words = set(re.findall(r"\w+", f"{beat.text} {' '.join(beat.entities)}".casefold()))
        if (a in ids or words & a_words) and (b in ids or words & b_words):
            out.append(beat)
    return out


def co_mention_passages(conn: sqlite3.Connection, pair: Sequence[tuple[str, list[str]]], visible,
                        limit: int = CO_MENTION_PASSAGES) -> list[tuple[str, str, int]]:
    """The passages that name both people of `pair` (a word of each one's names),
    within what the reader may see."""
    if len(pair) < 2 or (visible is not None and not visible):
        return []
    index = KeywordIndex(conn)
    try:
        return index.search_together([sorted(_name_terms(names)) for _, names in pair], limit,
                                     book_ids=visible)
    finally:
        index.close()


def with_pair(arcs: Sequence[Arc], beats: Sequence[Beat], passages: Sequence[tuple[str, str, int]],
              order: Mapping[str, int]) -> list[Arc]:
    """The first section, given the beats (up to CO_MENTION_BEATS, those no section
    holds) and the passages that name both people of a relationship question, so
    it can say what they are to each other."""
    arcs = list(arcs)
    if not arcs:
        return arcs
    held = {b.id for a in arcs for b in a.beats}
    new = [b for b in beats if b.id not in held][:CO_MENTION_BEATS]
    first = arcs[0]
    mine = sorted([*first.beats, *new], key=lambda b: order.get(b.id, 0))
    extra = tuple(p for p in passages if p not in first.extra) + first.extra
    arcs[0] = replace(first, beats=tuple(mine), extra=extra)
    return arcs


# --- threads tied to the subject (identity.py) ---------------------------------------------

def with_threads(arcs: Sequence[Arc], threads: Sequence[Thread], order: Mapping[str, int],
                 most: int = MAX_SECTIONS, story_order: bool = True) -> list[Arc]:
    """The sections, with each thread's beats told: a thread whose beats are
    mostly in one section already joins it; any other becomes its own section,
    or, when the plan is full, joins the section nearest it in the story. No
    beat is in two sections; with `story_order`, the sections are put in story
    order (a judgement's grounds and a comparison's sides keep theirs)."""
    arcs = list(arcs)
    for thread in threads:
        held = {b.id: i for i, a in enumerate(arcs) for b in a.beats}
        new = [b for b in thread.beats if b.id not in held]
        if not new:
            continue
        homes = [held[b.id] for b in thread.beats if b.id in held]
        home = max(set(homes), key=homes.count) if homes else None
        if home is None or homes.count(home) * 2 < len(thread.beats):
            if len(arcs) < most:
                arcs.append(Arc(deep_module.capitalise(thread.name),
                                f"{thread.name}: what became of it, followed through the story",
                                tuple(new)))
                continue
            start = order.get(new[0].id, 0)
            home = min(range(len(arcs)), key=lambda i: abs(
                min((order.get(b.id, 0) for b in arcs[i].beats), default=0) - start)) \
                if arcs else None
        if home is None:
            continue
        mine = sorted([*arcs[home].beats, *new], key=lambda b: order.get(b.id, 0))
        arcs[home] = replace(arcs[home], beats=tuple(mine))
    if story_order:
        arcs.sort(key=lambda a: min((order.get(b.id, 0) for b in a.beats), default=len(order)))
    return arcs


# A question for one fact: the passages nearest the question by vector (as the
# ordinary path retrieves them) that join the first section's evidence. The
# ordinary path beat the map on narrow lookups by reading exactly these.
RETRIEVED_PASSAGES = 4


def with_retrieved(arcs: Sequence[Arc], retrieved: Sequence[tuple[str, str, int]],
                   limit: int = RETRIEVED_PASSAGES) -> list[Arc]:
    """The first section, given the nearest passages (up to `limit`) no section
    reads yet, ahead of its own extra passages."""
    arcs = list(arcs)
    if not arcs or not retrieved:
        return arcs
    held = {b.chunk_id for a in arcs for b in a.beats} | {h[0] for a in arcs for h in a.extra}
    new = [r for r in dict.fromkeys(retrieved) if r[0] not in held][:limit]
    if new:
        arcs[0] = replace(arcs[0], extra=(*new, *arcs[0].extra))
    return arcs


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


# --- readings: what the story implies, and a position --------------------------------------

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


@dataclass
class Readings:
    """Checked readings, in the answer's numbering: for each item asked (by its
    index), the sentence that stood, if any; and the claims and passages added."""

    standing: dict[int, ProseSentence] = field(default_factory=dict)
    claims: list[Claim] = field(default_factory=list)
    added: list[Passage] = field(default_factory=list)
    start: int = 0  # the first claim number added; 0 when none


class Restated(BaseModel):
    """The readings restated (RESTATE_PROMPT), one per reading, in order."""
    readings: list[str]


RESTATE_PROMPT = """These readings of a story did not stand a check against the facts below:
each says something the facts do not support (a detail, a name or a link they do
not give). Restate each one so that it draws the same connection but says only
what the facts support, still worded as a reading ("appears to", "the story
strongly suggests"). Keep a link the facts support; leave out what they do not.
Return JSON with "readings": the restated readings, one per reading, in order.

Facts:
{facts}

Readings:
{readings}"""


async def checked_readings(question: str, items: Sequence[Inference], *, conn, scope: Scope,
                           books: Mapping[str, BookInfo], titles: Mapping[str, str], models,
                           registry: deep_module.Registry,
                           max_chars: int = SECTION_CHARS) -> Readings:
    """Each item (a conclusion the story implies, a position, a counter-case) as a
    hedged reading that cites checked claims from at least MIN_INFERENCE_PASSAGES
    passages of its own beats. One claims call over those passages, and one check
    (the claims, and each reading by the check's reading test); a reading that
    fails while its claims stand is restated once from those claims and checked
    again (two more calls, when the budget allows), and one that fails again, or
    whose claims fail, is dropped. Nothing stands without a check."""
    out = Readings()
    if not items or models.check is None:
        return out
    beats = list(dict.fromkeys(b for item in items for b in item.beats))
    evidence = arc_evidence(conn, beats, scope=scope, books=books, max_chars=max_chars)
    if len(evidence.passages) < MIN_INFERENCE_PASSAGES:
        return out
    focus = "the facts these conclusions rest on: " + "; ".join(i.conclusion for i in items)
    spec = SectionSpec(part_of=question, max_claims=INFERENCE_CLAIMS, length="arc", focus=focus)
    result = await models.synthesize(
        _build_prompt(question, evidence, dict(titles), books=dict(books), section=spec), Synthesis)
    kept = _collapse(verify_claims(_capped(result, INFERENCE_CLAIMS), evidence.passages)[0])
    chunk_of = {p.n: p.chunk_id for p in evidence.passages}
    asked: list[tuple[int, Sentence]] = []
    for index, item in enumerate(items):
        mine = {b.chunk_id for b in item.beats}
        mine |= {c for b in item.beats for c in _neighbours(b.chunk_id)}
        cited = [k for k, c in enumerate(kept, start=1) if chunk_of.get(c.passage) in mine]
        if len({kept[k - 1].passage for k in cited}) >= MIN_INFERENCE_PASSAGES:
            asked.append((index, Sentence(text=hedged(item.conclusion), claims=cited,
                                          kind="reading")))
    if not asked:
        return out
    outcome = await check_answer(kept, evidence.passages, models.check, book_titles=dict(titles),
                                 sentences=[s for _, s in asked], books=dict(books))
    if not outcome.ran or outcome.sentence_ok is None:
        return out
    standing = []
    retry = []
    for (index, reading), ok in zip(asked, outcome.sentence_ok):
        good = [k for k in reading.claims if outcome.claim_ok[k - 1]]
        if len({kept[k - 1].passage for k in good}) < MIN_INFERENCE_PASSAGES:
            continue
        (standing if ok else retry).append((index, reading, good))
    spend_ok = getattr(models, "spend_ok", None)
    if retry and models.write is not None and (spend_ok is None or spend_ok()):
        standing += await _restated(retry, kept, evidence.passages, models, titles, books)
        standing.sort(key=lambda s: s[0])
    if not standing:
        return out
    used = sorted({k for _, _, good in standing for k in good})
    local = {p.n: p for p in evidence.passages}
    out.claims, offset, out.added = registry.add([kept[k - 1] for k in used], local)
    out.start = offset + 1
    number = {k: offset + i for i, k in enumerate(used, start=1)}
    for index, reading, good in standing:
        mine = tuple(number[k] for k in good)
        out.standing[index] = ProseSentence(
            text=reading.text, claims=mine, kind="reading",
            passages=tuple(sorted({registry.claims[n - 1].passage for n in mine})))
    return out


async def _restated(failed, kept: Sequence[Claim], passages, models, titles, books):
    """The failed readings (index, Sentence, good claim numbers), restated once from
    their checked claims and checked again: those that stand, as `standing` items."""
    facts = "\n".join(f"{k}. {kept[k - 1].text}"
                       for k in sorted({k for _, _, good in failed for k in good}))
    readings = "\n".join(f"{i}. reading: {r.text}" for i, (_, r, _) in enumerate(failed, 1))
    try:
        reply = await models.write(RESTATE_PROMPT.format(facts=facts, readings=readings),
                                   Restated)
    except Exception:  # noqa: BLE001 -- the readings that stood stand without these
        log.exception("restating the readings failed")
        return []
    again = [(index, Sentence(text=hedged(text), claims=good, kind="reading"), good)
             for (index, _, good), text in zip(failed, reply.readings) if text and text.strip()]
    if not again:
        return []
    outcome = await check_answer(kept, passages, models.check, book_titles=dict(titles),
                                 sentences=[s for _, s, _ in again], books=dict(books))
    if not outcome.ran or outcome.sentence_ok is None:
        return []
    out = []
    for (index, reading, good), ok in zip(again, outcome.sentence_ok):
        still = [k for k in good if outcome.claim_ok[k - 1]]
        if ok and len({kept[k - 1].passage for k in still}) >= MIN_INFERENCE_PASSAGES:
            out.append((index, reading.model_copy(update={"claims": still}), still))
    return out


def readings_section(heading: str, title: str, sentences: Sequence[ProseSentence],
                     readings: Readings) -> AnswerSection | None:
    """A section of checked readings (the claims range: every claim the readings
    added), or None when there is none."""
    if not sentences:
        return None
    prose = tuple(replace(s, new_paragraph=i == 0) for i, s in enumerate(sentences))
    return AnswerSection(heading=heading, prose=prose, text=compose_text(prose),
                         claims_start=readings.start,
                         claims_end=readings.start + len(readings.claims) - 1,
                         style="prose", title=title)


async def piece_together(question: str, inferences: Sequence[Inference], *, conn, scope: Scope,
                         books: Mapping[str, BookInfo], titles: Mapping[str, str], models,
                         registry: deep_module.Registry, max_chars: int = SECTION_CHARS,
                         ) -> tuple[AnswerSection | None, list[Claim], list[Passage]]:
    """The "Putting it together" section: the conclusions that stood the check
    (checked_readings), in order; (None, [], []) when none did."""
    got = await checked_readings(question, inferences, conn=conn, scope=scope, books=books,
                                 titles=titles, models=models, registry=registry,
                                 max_chars=max_chars)
    section = readings_section(PIECE_HEADING, PIECE_TITLE,
                               [got.standing[i] for i in sorted(got.standing)], got)
    return (section, got.claims, got.added) if section else (None, [], [])


# --- the answer ----------------------------------------------------------------------------

@dataclass
class _Written:
    section: AnswerSection | None
    claims: list[Claim] = field(default_factory=list)
    added: list[Passage] = field(default_factory=list)
    redundant: bool = False


# Two claims whose content words overlap this much (Jaccard) tell one fact, whatever
# passage each cites: a later section leaves its copy out.
SAME_CLAIM_OVERLAP = 0.5
# How much of each earlier section a later section's writer is shown.
TOLD_CHARS = 700


def _unseen_anywhere(registry: deep_module.Registry):
    """deep._unseen, and more: a claim that restates an earlier section's claim from
    another passage (their content words overlap SAME_CLAIM_OVERLAP, same numbers)
    is left out too."""
    same_passage = deep_module._unseen(registry)

    def keep(claims, passages):
        kept = same_passage(claims, passages)
        out = [c for c in kept if not any(
            _overlap(c.text, prior.text) >= SAME_CLAIM_OVERLAP
            and _numbers(c.text) == _numbers(prior.text) for prior in registry.claims)]
        keep.dropped = same_passage.dropped + len(kept) - len(out)
        return out
    keep.dropped = 0
    return keep


def told_so_far(sections: Sequence[AnswerSection]) -> list[str]:
    """The earlier sections, for a later section's writer: each heading with the
    start of what it told (citations removed), so it is not told again."""
    out = []
    for s in sections:
        text = " ".join(x.text for x in s.prose) if s.prose else s.text
        text = re.sub(r"\s*\[\d+\]", "", " ".join(text.split()))
        out.append(f"{s.heading}: {text[:TOLD_CHARS]}" + ("..." if len(text) > TOLD_CHARS else ""))
    return out


def _sentences(sections: Sequence[AnswerSection]) -> list[str]:
    return [p.text for s in sections for p in s.prose]


def _prose(sections: Sequence[AnswerSection]) -> list[ProseSentence]:
    return [p for s in sections for p in s.prose]


async def write_arc(arc: Arc, *, question: str, conn, scope: Scope, models,
                    titles: Mapping[str, str], books: Mapping[str, BookInfo],
                    registry: deep_module.Registry, done: Sequence[AnswerSection] = (),
                    asked: str = "", verbatim: bool = False,
                    max_claims: int = SECTION_CLAIMS) -> _Written:
    """One section, written from its own passages with the verified machinery, in
    the answer's numbering. Its writer is told the thread in story order as one
    connected account (write.ARC_LENGTH_RULE) and shown what the earlier sections
    (`done`) told; a claim restating an earlier one, from any passage, is dropped
    (`_unseen_anywhere`), and so is a written sentence that retells an earlier
    sentence (`drop_retold`). The section keeps up to `max_claims` claims and is
    cut to ARC_MAX_SENTENCES (more in step with a larger `max_claims`), keeping
    the sentences that serve the question (`asked`) and the section's focus most
    (`capped_prose`). What the passages do not answer is not said here: only the
    selection may say the story does not settle something, so a sentence about
    what the facts or the story do not say (ABOUT_THE_SOURCE) is dropped."""
    evidence = arc_evidence(conn, arc.beats, scope=scope, books=books,
                            max_chars=min(models.evidence_chars, SECTION_CHARS), extra=arc.extra)
    if not evidence.passages:
        return _Written(None)
    unseen = _unseen_anywhere(registry)
    spec = SectionSpec(part_of=question, max_claims=max_claims, length="arc",
                       focus=arc.focus, covered=tuple(told_so_far(done)), skip=unseen)
    # The section that must hold a pinpoint's fact (or what two people are to each
    # other) is asked the reader's question word for word, so its claims state it.
    answer = await synthesize(asked if verbatim and asked else f"{arc.heading}: {arc.focus}",
                              evidence, models.synthesize,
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
        prose = unpreambled(drop_retold(prose, _prose(done)))
        prose = tuple(p for p in prose if not ABOUT_THE_SOURCE.search(p.text))
        prose = capped_prose(prose, content_words(f"{asked} {arc.heading} {arc.focus}", 3),
                             most=max(ARC_MAX_SENTENCES,
                                      ARC_MAX_SENTENCES * max_claims // SECTION_CLAIMS))
    text, style = (compose_text(prose), "prose") if prose else (_compose(claims), "claims")
    section = AnswerSection(heading=arc.heading, prose=prose, text=text, claims_start=offset + 1,
                            claims_end=offset + len(claims), style=style, note=answer.note,
                            title=arc.focus)
    return _Written(section, claims, added)


# What the short answer gives first, by the question's form (`answer_form`): the
# gist of the whole arc, the one fact asked for, or the relationship asked about.
BROAD, PINPOINT, RELATION = "broad", "pinpoint", "relation"
_LEADS = {BROAD: "lead", PINPOINT: "lead_fact", RELATION: "lead_relation"}
_RELATION_FORM = re.compile(
    r"\b(?:connect(?:s|ed|ion|ions)?|relat(?:ed|ion|ions|ionship|ionships)|linked)\b"
    r"|\bwhat (?:is|was|are|were) [\w'’ .-]+? to [\w'’ .-]+\??\s*$", re.I)
_BROAD_FORM = re.compile(
    r"\b(?:everything|all (?:about|we know|you know)|tell me|happen(?:ed|s|ing)?|events?"
    r"|story of|so far|summar\w*|describe|explain|why|how (?:did|does|do|was|is|has|had))\b",
    re.I)
_PINPOINT_FORM = re.compile(
    r"^\W*(?:what|which|where|when|who|whose|whom|how (?:many|much|old|long))\b", re.I)


def answer_form(question: str, kind: str = FACTUAL) -> str:
    """How the short answer opens: a question about how people are connected
    (RELATION), a question for one fact, asked with what, which, where, when or
    who (PINPOINT), or anything broader (BROAD: an event, a whole story, a
    reason, a judgement or a comparison), whose short answer is the gist."""
    if kind in (INTERPRETIVE, COMPARISON):
        return BROAD
    if _RELATION_FORM.search(question):
        return RELATION
    if _BROAD_FORM.search(question):
        return BROAD
    return PINPOINT if _PINPOINT_FORM.search(question) else BROAD


# The short answer: at most this many sentences, from at most this many claims.
LEAD_SENTENCES = {BROAD: 2, PINPOINT: 3, RELATION: 3}
LEAD_CLAIMS = 30


# Added to a judgement's or comparison's question for the short answer's writer, which
# states facts only: the position, checked as a reading, is given apart from it.
FACTS_FOR_JUDGEMENT = (" (Give plainly the facts that bear most on this; the judgement itself "
                       "is given separately, so make none.)")
# What the short answer's writer is told the answer is (the selection's, decided
# first), and, on a second try, why the first did not answer.
ANSWER_GUIDE = (" (What the story shows, to be stated from the facts below and only as far "
                "as they support it: {answer} Name no person, place or thing that the facts "
                "do not name, even one the question names. Never say what the facts do not "
                "say, name or give: say what they do.)")
RETRY_GUIDE = (" (A first draft did not answer the question directly: {why} Open with the "
               "answer itself.)")
# A sentence about the writer's facts themselves ("the facts do not name the
# place"), or one saying what the story does not say ("the story never says
# outright", "the passage names no sister"): what the facts leave out is never
# said to the reader as the story's. Only the unsettled note says what the story
# leaves open. Dropped from the short answer and from a section's prose.
ABOUT_THE_SOURCE = re.compile(
    r"\b(?:the|these|those) (?:facts|passages|claims) (?:do|does|did|don't|doesn't|never|only"
    r"|give|say|show|name|mention|state|leave)\b"
    r"|\b(?:the|these|those|this|that) (?:facts?|passages?|claims?|story|narrative|text)"
    r"(?: so far| itself)? (?:does not|do not|did not|doesn't|don't|didn't|never|names? no"
    r"|gives? no|says? nothing|mentions? no|states? no|is silent)\b", re.I)
# A question asking where: the short answer names the place, as fully as the facts
# give it (a scene's setting is in its claims: synthesize.ARC_CONTEXT).
WHERE_FORM = re.compile(r"^\W*where\b|\bwhere (?:did|does|do|is|was|were|are|had|has)\b", re.I)
WHERE_GUIDE = (" (The question asks where: say the place the facts give for it, as fully as "
               "they give it: the city, the house, the room or the occasion.)")
UNCHECKED_GUIDE = (" (A first draft did not stand the check against the facts: say only what "
                   "the facts below state, in their words for people and places.)")


class Direct(BaseModel):
    answers: bool = True
    why: str = ""


DIRECT_PROMPT = """A reader asked a question about a story and is given this short answer.

Question: {question}

Short answer: {text}

Does the short answer directly answer the question: does it say what the
question asks for (who, what, where, when, why, or what two people are to each
other), not only something about the people or things the question names? A
short answer that says the story does not give what was asked does not answer
it, and one that names no place does not answer a question asking where.

Return JSON with "answers" (true or false) and "why" (one short sentence)."""


async def answers_directly(question: str, text: str, check) -> Direct:
    """One small call: whether `text` answers `question` directly. A failed or
    unreadable reply counts as yes (the text stands as written)."""
    try:
        got = await check(DIRECT_PROMPT.format(question=question, text=text), Direct)
    except Exception:  # noqa: BLE001 -- the check is an extra; the text stands
        log.exception("the short answer's directness check failed")
        return Direct()
    return got if isinstance(got, Direct) else Direct()


def _arcs_only(sections: Sequence[AnswerSection]) -> list[AnswerSection]:
    """The arcs' sections, without the readings' (conclusions, the case against)."""
    return [s for s in sections if s.kind == "section" and s.title not in (PIECE_TITLE, WEIGH_TITLE)]


def answer_claims(claims: Sequence[Claim], passages: Sequence[Passage], chunks: set[str],
                  sections: Sequence[AnswerSection], limit: int = LEAD_CLAIMS) -> list[int]:
    """The numbers of the claims that come from the answer's own passages
    (`chunks`, the beats that establish it), then the first section's (the
    context they need: who is there, where), to `limit`."""
    chunk_of = {p.n: p.chunk_id for p in passages}
    mine = [k for k, c in enumerate(claims, start=1) if chunk_of.get(c.passage) in chunks]
    first = next(iter(_arcs_only(sections)), None)
    if first is not None and first.claims_start:
        mine += [k for k in range(first.claims_start, first.claims_end + 1) if k not in mine]
    return mine[:limit]


def drop_echoes(sections: Sequence[AnswerSection], short: Sequence[ProseSentence]
                ) -> list[AnswerSection]:
    """The sections without the body sentences that restate a short-answer
    sentence (`retells_sentence`), unless the sentence opens its section or the
    next one leans on it."""
    lead = [s for s in short if s.kind in ("fact", "reading") and s.claims]
    out = []
    for section in sections:
        prose = list(section.prose)
        keep = []
        for i, p in enumerate(prose):
            nxt = prose[i + 1].text if i + 1 < len(prose) else ""
            if (i > 0 and p.kind == "fact" and lead and retells_sentence(p, lead)
                    and not (nxt and write_module.leans_back(nxt))):
                if p.new_paragraph and i + 1 < len(prose):
                    prose[i + 1] = replace(prose[i + 1], new_paragraph=True)
                continue
            keep.append(prose[i])
        out.append(section if len(keep) == len(prose)
                   else replace(section, prose=tuple(keep), text=compose_text(keep)))
    return out


async def lead_answer(question: str, sections: Sequence[AnswerSection], claims: Sequence[Claim],
                      passages: Sequence[Passage], models, *, answer: str = "",
                      answer_chunks: set[str] = frozenset(),
                      position: ProseSentence | None = None,
                      reading: ProseSentence | None = None, weighing: bool = False,
                      form: str = BROAD, book_titles: Mapping[str, str] | None = None,
                      books: Mapping[str, BookInfo] | None = None
                      ) -> tuple[ProseSentence, ...]:
    """The short answer: checked prose written from the claims of the answer's own
    passages (`answer_chunks`, the beats the selection said establish it), told
    what the answer is (`answer`, the selection's), opened by the question's form
    (write.LEAD_LENGTH_RULE and its kin). One small call then asks whether it
    answers the question directly; when it does not, it is written once more,
    told why. For a question weighed both ways, the checked position opens it and
    the writer is asked for facts only. A checked reading that is the answer (a
    thread's chain through the answer's beats: `reading`) opens it likewise. A
    first draft none of whose sentences stands the check is written once more
    instead. A sentence about the facts themselves (what they do not give) is
    never the reader's. Never empty: with no fact sentence, code's line says so."""
    numbers = answer_claims(claims, passages, set(answer_chunks), sections)
    ask = question + (FACTS_FOR_JUDGEMENT if weighing else "")
    written_for = (ask + (ANSWER_GUIDE.format(answer=answer) if answer else "")
                   + (WHERE_GUIDE if WHERE_FORM.search(question) else ""))

    async def write(prompt_question: str) -> list[ProseSentence]:
        if not numbers:
            return []
        try:
            got, _opened = await deep_module.cited_prose_opened(
                prompt_question, [prompt_question], [claims[k - 1] for k in numbers], passages,
                models, length=_LEADS[form], book_titles=dict(book_titles or {}),
                books=dict(books or {}))
        except Exception:  # noqa: BLE001 -- the sections are written; the short answer is an extra
            log.exception("the story-map short answer failed")
            return []
        facts = [replace(s, claims=tuple(numbers[k - 1] for k in s.claims))
                 for s in got or () if s.kind == "fact" and not ABOUT_THE_SOURCE.search(s.text)]
        return list(unpreambled(facts))[:LEAD_SENTENCES[form]]

    facts = await write(written_for)
    if not facts:
        # Nothing stood the check: written once more, told so.
        facts = await write(written_for + UNCHECKED_GUIDE)
    elif models.check is not None and not weighing:
        opening = [reading] if reading is not None else []
        verdict = await answers_directly(question, compose_text(opening + facts), models.check)
        if not verdict.answers:
            again = await write(written_for + RETRY_GUIDE.format(
                why=" ".join(verdict.why.split()) or "it did not say what was asked."))
            facts = again or facts
    chosen = [p for p in (position, reading) if p is not None] + facts
    if not chosen:  # no fact sentence anywhere: code's line, never an empty short answer
        return (ProseSentence(text=deep_module.NO_SUMMARY_LINE, claims=(), passages=(),
                              new_paragraph=True, kind="limit", short=True),)
    return tuple(replace(s, new_paragraph=i == 0, short=True, label="")
                 for i, s in enumerate(chosen))


def _arc_graph(kuzu, arc: Arc, scope: Scope, books: Mapping[str, BookInfo]):
    """(seeds, rows) the graph view stages for a section: the entities its beats
    name most and their relationships in its chapters (recap.stretch_graph)."""
    keys = list(dict.fromkeys((b.book_id, b.chapter_seq) for b in arc.beats))
    stretch = recap_module.Stretch(arc.beats[0].book_id if arc.beats else "",
                                   tuple(recap_module.Chapter(b, c, ()) for b, c in keys),
                                   arc.heading, arc.focus)
    return recap_module.stretch_graph(kuzu, stretch, list(arc.beats), scope, books)


# The closing section of an interpretive or comparison answer: the counter-case (the
# position itself opens the short answer).
WEIGH_HEADING = {INTERPRETIVE: "The case against", COMPARISON: "Where the comparison is closer"}
WEIGH_TITLE = "The strongest case the other way"


def _event_hints(conn: sqlite3.Connection, story: StoryMap, who, books
                 ) -> list[tuple[list[str], list[str]]]:
    """identity.same_event as the map's ids: for each scene elsewhere that may tell
    the event where a name of the subject begins, (the origin's ids, its ids)."""
    try:
        pairs = identity_module.same_event(
            conn, identity_module.name_origins(conn, who.names), books, met=who.met)
    except Exception:  # noqa: BLE001 -- a pointer only; the answer goes on without it
        log.exception("the same-event scenes could not be found")
        return []
    sid_of = story.sid_of()
    at: dict[str, list[str]] = {}
    for b in story.beats:
        if b.id in sid_of:
            at.setdefault(b.chunk_id, []).append(sid_of[b.id])
    out = []
    for own, other in pairs:
        a = [sid for c in own for sid in at.get(c, ())]
        b = [sid for c in other for sid in at.get(c, ())]
        if a and b:
            out.append((a[:MAX_HINT_IDS // 4], b[:MAX_HINT_IDS // 4]))
    return out


async def answer_storymap(conn, kuzu, lance, question: str, models, *, scope: Scope,
                          titles: Mapping[str, str], books: Mapping[str, BookInfo],
                          named_ids: Sequence[str] = (), book_ids: Sequence[str] | None = None,
                          kind: str = FACTUAL, on_event=None,
                          retrieved: Sequence[tuple[str, str, int]] = ()) -> Answer | None:
    """The story-map answer, or None when it does not apply (no visible beat in
    scope, or a selection that failed or found nothing): the caller then answers
    the ordinary way. `kind` (question_kind): a factual question is planned as
    arcs; an interpretive one as the grounds on each side, then a position and
    its counter-case; a comparison as one section per side or contrast, then how
    they compare. Events: the `storymap` step, the `plan` step, `plan`, `parts`,
    then `section` (start and done, or skipped) per section, the readings'
    sections, `evidence` and `short_answer`. `retrieved`: the passages nearest
    the question by vector, (chunk id, book id, chapter), nearest first; a
    question for one fact reads them in its first section (with_retrieved)."""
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
    form = answer_form(question)
    visible = visible_module.restrict(scope.books, sorted({b.book_id for b in story.beats}))
    hits, words = keyword_candidates(conn, question, visible)
    sid_of = story.sid_of()
    hit_chunks = {c for c, _, _ in hits}
    found = [sid_of[b.id] for b in story.beats if b.chunk_id in hit_chunks][:MAX_HINT_IDS]
    # A relationship question: the moments and passages that name both people.
    pair = pair_names(story, named_ids) if form == RELATION else []
    together = co_mentions(story, pair)
    # The subject's names the reader has met, and the beats about the people and
    # things the graph ties to the subject (identity.py).
    subject, tied, tie_names, events = "", [], [], []
    if named_ids:
        named = pair[:1] or pair_names(story, named_ids)[:1]
        if named:
            subject_id, subject_names = named[0]
            # The reader's names for the subject start from those the question uses.
            asked = [n for n in subject_names
                     if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", question, re.I)]
            who = identity_module.identity_of(conn, kuzu, subject_id, scope.books,
                                              seed=asked or subject_names[:1])
            beats_tied, tie_names = identity_module.tied_beats(
                story.beats, subject_id, who.tied, set(who.tie_passages),
                known_as=[n.name for n in who.names] or subject_names[:1],
                tied_as=dict(who.tie_names))
            tied = [sid_of[b.id] for b in beats_tied][:MAX_HINT_IDS]
            # Where each of the subject's names begins, and a scene elsewhere that
            # may tell the same event (whose child, who it began with).
            events = _event_hints(conn, story, who, scope.books)
            # The name the question uses (else the map's first), then the others
            # the reader knows.
            first = (asked or subject_names)[0]
            subject = first + names_note(
                [identity_module.NameLink(first, ())]
                + [n for n in who.names if n.name.casefold() != first.casefold()])
    selection = None
    try:
        raw = await models.synthesize(
            selection_prompt(question, story, MAX_SECTIONS, found=found,
                             together=[sid_of[b.id] for b in together][:MAX_HINT_IDS],
                             pair=[names[0] for _, names in pair], tied=tied, subject=subject,
                             tie_names=tie_names, events=events),
            MapSelection)
        selection = validate_selection(raw, story, MAX_SECTIONS)
        if selection is None:
            log.warning("the story-map selection was unusable: %r", raw)
    except Exception:  # noqa: BLE001 -- a failed selection costs this path, not the answer
        log.exception("the story-map selection failed")
    if selection is None:
        emit(on_event, "step", name="plan", state="done", part=None, detail="failed")
        return None
    arcs = list(selection.arcs)
    # A judgement or a comparison the story leaves open (the selection kept a
    # position or a counter-case only then): it is weighed, and opens with a gist.
    weighing = selection.position is not None or selection.counter is not None
    if weighing:
        kind = COMPARISON if kind == COMPARISON else INTERPRETIVE
        form = BROAD
    else:
        kind = FACTUAL
        # Narrative arcs are told in story order, whatever order they were planned
        # in: by each one's earliest moment. (A judgement's grounds and a
        # comparison's sides keep the planned order.)
        at = {b.id: i for i, b in enumerate(story.beats)}
        arcs.sort(key=lambda a: min((at[b.id] for b in a.beats), default=len(at)))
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
        # The keyword passages join the sections nearest them in the story.
        arcs = place_hits(arcs, hits)
        if len(pair) == 2:
            arcs = with_pair(arcs, together, co_mention_passages(conn, pair, visible),
                             {b.id: i for i, b in enumerate(story.beats)})
    if form == PINPOINT:
        # Whatever the sections are, the passages nearest the question join the first.
        arcs = with_retrieved(arcs, [r for r in retrieved if scope.allows(r[1])
                                     and visible_module.sees(scope.books, r[1], r[2])])
    order = {b.id: i for i, b in enumerate(story.beats)}
    if selection.threads:
        # Who someone really is: a thread's beats join the planned sections, never
        # add one (the plan is the reveal, the chain and the evidence; with no
        # section planned, the threads are the sections). Any other answer gives a
        # thread its own section, up to MAX_SECTIONS.
        room = (len(arcs) or MAX_SECTIONS) if selection.identity else max(MAX_SECTIONS, len(arcs))
        arcs = with_threads(arcs, selection.threads, order, room, story_order=not weighing)
    if selection.answer_beats:
        # Every beat that establishes the answer is told: one no section holds
        # joins the section nearest it in the story.
        arcs = with_threads(arcs, [Thread("the answer", selection.answer_beats)], order,
                            len(arcs), story_order=not weighing)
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
        # Who someone really is: the answer's length guard (IDENTITY_CLAIMS).
        room = (min(IDENTITY_SECTION_CLAIMS, IDENTITY_CLAIMS - len(registry.claims))
                if selection.identity else SECTION_CLAIMS)
        if spend.n + deep_module.SECTION_REQUESTS + TAIL_REQUESTS > MAX_REQUESTS:
            reason = "budget"
        elif day_ok is not None and not day_ok():
            reason = "reserve"
        if not reason and room <= 0:
            # The answer is long enough: the rest is told by the chain and readings.
            emit(on_event, "section", index=index, state="done", kind="section",
                 heading=arc.heading, style="empty", text="", prose=[], claims=[],
                 claims_range=None, passages=[], note=None)
            continue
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
                                      registry=registry, done=done, asked=question,
                                      verbatim=index == 0 and form in (PINPOINT, RELATION),
                                      max_claims=room)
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

    # The readings, all checked in one round: the conclusions a reader can piece
    # together that the sections have not already told, and (a judgement or a
    # comparison) the position and the strongest case against it.
    told = _sentences(done)
    chains = [Inference(t.chain, t.beats) for t in selection.threads if t.chain]
    conclusions: list[Inference] = []
    for item in [*chains, *selection.inferences]:
        # A thread's chain first; a conclusion the sections or an earlier one told goes.
        if not retells(item.conclusion, [*told, *(c.conclusion for c in conclusions)],
                       READING_SHARE):
            conclusions.append(item)
    items: list[Inference] = list(conclusions)
    pos_at = ctr_at = None
    if kind in (INTERPRETIVE, COMPARISON):
        if selection.position is not None:
            pos_at = len(items)
            items.append(selection.position)
        if selection.counter is not None:
            ctr_at = len(items)
            items.append(selection.counter)
    position = None
    answered_by: ProseSentence | None = None
    index = len(arcs)
    if items and (day_ok is None or day_ok()):
        try:
            got = await checked_readings(question, items, conn=conn, scope=scope, books=books,
                                         titles=titles, models=models, registry=registry,
                                         max_chars=min(models.evidence_chars, SECTION_CHARS))
        except Exception:  # noqa: BLE001 -- the sections stand without them
            log.exception("the story-map readings failed")
            got = Readings()
        pieces: list[ProseSentence] = []
        answer_ids = {b.id for b in selection.answer_beats}
        for i in range(len(conclusions)):
            p = got.standing.get(i)
            if p is not None and not retells(p.text, told + [q.text for q in pieces], READING_SHARE):
                pieces.append(p)
                if (answered_by is None and any(conclusions[i] is c for c in chains)
                        and answer_ids & {b.id for b in conclusions[i].beats}):
                    # A thread's chain through the answer's own beats: it is the
                    # answer, as the story implies it, and opens the short answer.
                    answered_by = p
        position = got.standing.get(pos_at) if pos_at is not None else None
        against = got.standing.get(ctr_at) if ctr_at is not None else None
        if against is not None and retells(against.text, told + [q.text for q in pieces],
                                           READING_SHARE):
            against = None  # the counter-case only restates a ground already told
        for heading, title, sentences in ((PIECE_HEADING, PIECE_TITLE, pieces),
                                          (WEIGH_HEADING.get(kind, ""), WEIGH_TITLE,
                                           [against] if against is not None else [])):
            section = readings_section(heading, title, sentences, got)
            if section is None:
                continue
            emit(on_event, "section", index=index, state="start", kind="section",
                 heading=heading, title=title)
            done.append(section)
            emit(on_event, "section", **deep_module._section_event(
                index, "section", section, heading, got.claims if index == len(arcs) else [],
                got.added if index == len(arcs) else [], "prose"), title=title)
            index += 1

    claims, passages = registry.claims, registry.passages
    emit(on_event, "evidence", chunk_ids=[p.chunk_id for p in passages],
         edge_keys=[edge_key(e) for e in dict.fromkeys(edges)])
    answer_chunks = {b.chunk_id for b in selection.answer_beats}
    answer_chunks |= {c for b in selection.answer_beats for c in _neighbours(b.chunk_id)}
    short = await lead_answer(
        question, done, claims, passages,
        replace(models, spend_ok=deep_module.repair_budget(spend, day_ok, 0)),
        answer=selection.answer, answer_chunks=answer_chunks, position=position,
        reading=answered_by, weighing=weighing, form=form, book_titles=titles, books=books)
    done = drop_echoes(done, short)
    shown = open_questions(unsettled, claims, question, selection.answerable)
    if shown:
        short = (*short, ProseSentence(text=f"{UNSETTLED_LEAD} {'; '.join(shown)}.",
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
