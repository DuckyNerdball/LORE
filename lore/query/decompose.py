"""Question -> the self-contained parts a search must cover.

One template call from one entity is too narrow for a question with
several parts: Task 10a measured 5 of 9 weak answers losing a part that
way. So before retrieval the question is split, and each part gets its own
vector search, seeds, selection and template. A question with one part
comes back unchanged.

Determinism is the caller's job, as for selection: temperature 0 (and seed
0 on Ollama).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Sequence

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from lore.inference.base import ProviderOutputError
from lore.inference.providers.base import ProviderOutputLimitError
from lore.inference.gemini import GeminiOutputError

Generate = Callable[[str, type[BaseModel]], Awaitable[BaseModel]]

MAX_SUB_QUESTIONS = 4
# The most retrieval parts one question may cost once its interpretive parts
# are expanded into lenses (the existing multi-part cost model). Deep
# answers budget their sections separately.
MAX_PARTS = 6
MAX_LENSES = 4

# INTERPRETIVE (2026-10-30): each part says how it can be answered
# (factual | interpretive | beyond) and an interpretive part names the
# lenses that would decide it. DEEP: the question says whether a full
# answer spans many entities or much of the story. With both off the
# prompt and the schema are byte for byte what they were before.
INTERPRETIVE = True
DEEP = True
# RECAP (2026-11-04): the question may ask for a recap -- what happens over a
# stretch of the story, told in order -- and says which stretch (`Recap`). A
# recap names no character, so seed-entity retrieval cannot cover it; the
# agent answers it from the stretch's story beats (lore/query/recap.py). Off,
# the prompt and the schema are byte for byte what they were before.
RECAP = True
# FOLLOWUPS (2026-11-04): given the last turns of the conversation, the
# decomposer also returns the question rewritten to stand alone
# (`standalone`), and that rewrite drives retrieval, routing and the answer.
# Part of the decompose call: no extra request. Without history (or off) the
# prompt and the schema are byte for byte what they were before.
FOLLOWUPS = True
MAX_HISTORY_TURNS = 3
# POSITION_AWARE (2026-12-03): under a reading position the decomposer is told
# where the reader is, so it never writes a part about "the end of the novel"
# or events past that point (graded on the reveals set: a part asked about the
# end while the reader was mid-book). Only the parts' wording changes; what is
# visible is still decided by the one visibility predicate. Off (or with no
# position) the prompt is byte for byte what it was.
POSITION_AWARE = False
MAX_HISTORY_CHARS = 3000
HISTORY_ANSWER_CHARS = 600

KINDS = ("factual", "interpretive", "beyond")
STANCES = ("verdict", "analysis")
DEPTHS = ("focused", "deep")
SPANS = ("story", "book", "chapters", "since")

# THEMATIC_PARTS (2026-10-28): asked about a role or theme rather than a
# named person, the parts found only the most prominent character -- the
# culprit -- and missed the characters whose earlier wrongs drive the story.
# Off gives the earlier prompt byte for byte.
THEMATIC_PARTS = True
_THEMATIC_RULE = """- If the question asks about a role or a theme (a kind of character, a
  motive, a vice or a virtue) rather than a named person, make the parts
  find every character it applies to, not only the most prominent one:
  including those whose earlier actions set the events in motion.
"""
_PROMPT = """You are splitting a question about books into the parts a search must cover.
{books}
Question: {question}

Return "sub_questions": a list of 1 to 4 self-contained questions that
together ask exactly what the question asks.
- If the question has one part, return the question unchanged as the only item.
- Split per book only when the question explicitly asks about each book or
  both books ("in each novel", "in both novels", "in each book", "in both
  books"): then give one sub-question per book, naming that book.
- Otherwise keep the question's own parts. Do not split a question by book
  just because the library holds several books.
- A question that asks "who ... and why ..." is two sub-questions: one
  for who, one for why. Likewise "what ... and how ...".
{thematic}- Each sub-question must make sense on its own: repeat the names it needs
  instead of "he", "she", "it", "they" or "that".
- Do not answer, and do not add anything the question does not ask.
{extras}"""

_ITEM_RULE = """
Each item of "sub_questions" is an object with:
- "question": the self-contained question, as above.
"""
_KIND_RULE = """- "kind": how the part can be answered.
  - "factual": the books state it, in what happens and what characters do,
    say or experience.
  - "interpretive": the books give evidence but no sentence answers it. It
    asks for a judgement, an evaluation, a comparison, the meaning or
    significance of something, a reading of a character or a theme, or what
    would have happened otherwise.
  - "beyond": the books cannot settle it: the author's intent, facts about
    the real world, or events outside the text.
  A question that asks for an analysis or an assessment, for an explanation of
  how or why that the books do not state outright, or to explore methods,
  motives, themes or significance is "interpretive", not "factual", even when
  it names one subject. Its lenses cover the distinct aspects the question asks
  about (for example each method, motive or theme). What, who, when or where
  stays factual.
  When unsure, use "factual".
- "stance": for an "interpretive" part only. What the part asks for.
  - "verdict": it asks for a judgement or a choice: which, who is the most,
    was something right, is something of a given kind, should someone have.
    A short answer to it takes a position.
  - "analysis": it asks to describe, explain, explore or analyse something
    (its methods, motives, themes, development). Facts that summarise it are
    a good answer; a position is optional.
  When unsure, use "analysis".
- "label": a short noun phrase of at most 6 words that names the part, to
  mark its answer (not a question, no trailing punctuation, and no claim about
  the answer). Needed only when the question has more than one part.
- "lenses": for an "interpretive" part only (otherwise an empty list), up to
  4 aspects of the story that would decide the part. Each lens is an object
  with a "question" and a "label".
  - "question": a self-contained question the text itself can answer.
  - "label": a short noun phrase of at most 6 words that names the aspect, to
    head a section (not a question, no trailing punctuation, and no claim
    about the answer).
  - Together the lenses must cover opposing sides of the part, and, for a part
    that asks for an analysis, each distinct aspect it asks about.
  - Each lens is concrete: what happens, what characters do, choose, hide or
    change, what is said, and how it ends.
  - No lens may assume or hint at the answer to the part.
  - Repeat the names a lens needs, as for sub-questions.
"""
_DEPTH_RULE = """
Also return "depth", either "deep" or "focused", for the question as a whole.
- "deep": a full answer must span many entities or much of the story: a whole
  world, system, institution, people or place, the whole life of a character,
  or a theme followed across a series.
- "focused": a few passages answer it: a fact, an event, a relationship, one
  choice or reason.
When unsure, use "focused".
"""
# One general rule: what a recap is, by what the question asks for, never by
# its wording; and the four stretches a recap can name.
_RECAP_RULE = """
Also return "recap": whether the question asks for a recap, that is, an account
of what happens over a stretch of the story, told in order (to summarise,
retell, recap or catch up on the plot), rather than about a particular person,
thing, fact or theme. A recap is one "factual" part. "recap" is an object:
- "span": the stretch the question asks about.
  - "story": the whole story, or everything so far, when no narrower stretch
    is named.
  - "book": one book; put its title, or its number in the series, in "book".
  - "chapters": a range of chapters; put the first and the last chapter numbers
    in "from_chapter" and "to_chapter" (the same number for one chapter), and
    the book in "book" when the question names one.
  - "since": from an event in the story onward; describe that event in a few
    words, taken from the question, in "since".
  - "none": the question is not a recap.
When unsure, use "none".
"""


# Shown just before the question; each turn is an earlier question and the
# start of the answer it got.
_HISTORY_BLOCK = """
Earlier in this conversation (oldest first; context for the question below,
not something to answer again):
{turns}
"""
# POSITION_AWARE: where the reader is, said just before the question.
_POSITION_BLOCK = """
The reader has read only {place}. Ask only about the story up to that point:
never ask about the end of a book, how the story ends, or what happens after
that point, and do not assume anything about it.
"""
# One general rule: what points back is resolved from the earlier turns, and
# nothing else changes.
_STANDALONE_RULE = """
Also return "standalone": the question rewritten so that it stands alone, for
a reader who has not seen the earlier conversation.
- Use the earlier questions and answers only to resolve what the question
  points back to: "he", "she", "it", "they", "this", "that", "there", "then",
  "next", "after that", "the other one", "the same" and similar words become
  the people, things, places, events or times they refer to, by name.
- Keep the question's own words, scope and intent otherwise, and add nothing
  it does not ask. Do not answer it.
- If the question already stands alone, return it unchanged, word for word.
Write "sub_questions" (and everything else above) for the standalone question.
"""


@dataclass(frozen=True)
class Turn:
    """One earlier turn of the conversation: the question and (the start of)
    the answer it was given."""

    question: str
    answer: str = ""


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + "\u2026"


def clip_history(turns: Sequence[Turn | dict] | None) -> tuple[Turn, ...]:
    """The turns the decomposer sees: the last MAX_HISTORY_TURNS, each answer cut
    to HISTORY_ANSWER_CHARS, and the oldest dropped until question and answer
    text together fit MAX_HISTORY_CHARS (the newest turn is always kept, cut to
    fit). A turn is a Turn or a {question, answer} dict; one with no question
    is skipped."""
    kept: list[Turn] = []
    for turn in turns or ():
        if isinstance(turn, dict):
            question, answer = turn.get("question"), turn.get("answer")
        else:
            question, answer = turn.question, turn.answer
        question = _clip(question, MAX_HISTORY_CHARS // 2)
        if question:
            kept.append(Turn(question, _clip(answer, HISTORY_ANSWER_CHARS)))
    kept = kept[-MAX_HISTORY_TURNS:]
    while len(kept) > 1 and sum(len(t.question) + len(t.answer) for t in kept) > MAX_HISTORY_CHARS:
        kept.pop(0)
    if kept and len(kept[0].question) + len(kept[0].answer) > MAX_HISTORY_CHARS:
        kept[0] = Turn(kept[0].question,
                       _clip(kept[0].answer, MAX_HISTORY_CHARS - len(kept[0].question)))
    return tuple(kept)


def _history_text(turns: Sequence[Turn]) -> str:
    return "\n".join(f"Q: {t.question}\nA: {t.answer or '(no answer)'}" for t in turns)


class SubQuestions(BaseModel):
    sub_questions: list[str]


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


class LensSpec(BaseModel):
    """One lens as the model returns it: its question and a short label."""

    question: str = ""
    label: str = ""

    @field_validator("question", "label", mode="before")
    @classmethod
    def _as_text(cls, value: Any) -> str:
        return _text(value)


class PartSpec(BaseModel):
    """One part as the model returns it. Every field is read tolerantly: a
    value of the wrong type becomes its default, so one bad field costs that
    field and not the whole decomposition."""

    question: str
    kind: str = Field(default="factual", description="factual, interpretive or beyond")
    stance: str = Field(default="analysis", description="verdict or analysis")
    label: str = ""
    lenses: list[LensSpec] = Field(default_factory=list)

    @field_validator("question", "kind", "stance", "label", mode="before")
    @classmethod
    def _as_text(cls, value: Any) -> str:
        return _text(value)

    @field_validator("lenses", mode="before")
    @classmethod
    def _as_list(cls, value: Any) -> list:
        # A lens is a bare question or {question, label}; anything else is dropped.
        if not isinstance(value, list):
            return []
        return [{"question": v} if isinstance(v, str) else v
                for v in value if isinstance(v, (str, dict, LensSpec))]


class Decomposition(BaseModel):
    """The schema when INTERPRETIVE or DEEP is on."""

    sub_questions: list[PartSpec]
    depth: str = Field(default="focused", description="focused or deep")

    @field_validator("sub_questions", mode="before")
    @classmethod
    def _items(cls, value: Any) -> list:
        # A bare string is a part with the defaults.
        return [{"question": v} if isinstance(v, str) else v
                for v in value] if isinstance(value, list) else value

    @field_validator("depth", mode="before")
    @classmethod
    def _depth_text(cls, value: Any) -> str:
        return _text(value)


def _chapter(value: Any) -> int | None:
    """A chapter number from a number or numeric text; None for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if value >= 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


class RecapSpec(BaseModel):
    """The stretch a recap asks about, as the model returns it; read tolerantly."""

    span: str = "none"
    book: str = ""
    from_chapter: int | None = None
    to_chapter: int | None = None
    since: str = ""

    @field_validator("span", "book", "since", mode="before")
    @classmethod
    def _as_text(cls, value: Any) -> str:
        # A book given as its series number may come back as a number.
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f"{value:g}"
        return _text(value)

    @field_validator("from_chapter", "to_chapter", mode="before")
    @classmethod
    def _as_chapter(cls, value: Any) -> int | None:
        return _chapter(value)


class RecapDecomposition(Decomposition):
    """The schema with RECAP on: Decomposition plus the recap. Shown to the
    model under the same name."""

    model_config = ConfigDict(title="Decomposition")

    recap: RecapSpec | None = None

    @field_validator("recap", mode="before")
    @classmethod
    def _recap_object(cls, value: Any) -> Any:
        return value if isinstance(value, (dict, RecapSpec)) else None


class _Standalone(BaseModel):
    """The field a follow-up adds (FOLLOWUPS, with history): the question
    rewritten to stand alone. Read tolerantly: anything but text is ""."""

    standalone: str = ""

    @field_validator("standalone", mode="before")
    @classmethod
    def _standalone_text(cls, value: Any) -> str:
        return _text(value)


class FollowupSubQuestions(SubQuestions, _Standalone):
    model_config = ConfigDict(title="SubQuestions")


class FollowupDecomposition(Decomposition, _Standalone):
    model_config = ConfigDict(title="Decomposition")


class FollowupRecapDecomposition(RecapDecomposition, _Standalone):
    model_config = ConfigDict(title="Decomposition")


_FOLLOWUP_SCHEMAS: dict[type[BaseModel], type[BaseModel]] = {
    SubQuestions: FollowupSubQuestions, Decomposition: FollowupDecomposition,
    RecapDecomposition: FollowupRecapDecomposition}


@dataclass(frozen=True)
class Part:
    """A part of the question: its text, how it is answered, and (for an
    interpretive part) its lenses."""

    question: str
    kind: str = "factual"
    lenses: tuple[str, ...] = ()
    # A short heading per lens, parallel to `lenses` ("" when the model gave none).
    labels: tuple[str, ...] = ()
    # What an interpretive part asks for: "verdict" (a judgement or choice) or
    # "analysis" (describe or explore). Anything else, or nothing, is "analysis".
    stance: str = "analysis"
    # The part's own short heading ("" when the model gave none).
    label: str = ""


@dataclass(frozen=True)
class Recap:
    """The stretch of the story a recap question asks about. `span` is one of
    SPANS; `book` is the book's title or series number as asked ("" when none
    is named); `first`/`last` are chapter numbers (span "chapters"); `since`
    describes the event the stretch starts from (span "since")."""

    span: str = "story"
    book: str = ""
    first: int | None = None
    last: int | None = None
    since: str = ""


@dataclass(frozen=True)
class Plan:
    parts: tuple[Part, ...]
    depth: str = "focused"
    # Set when the question asks for a recap (RECAP); None otherwise.
    recap: Recap | None = None
    # The question rewritten to stand alone (FOLLOWUPS, with history), only
    # when it differs from the question as typed; "" otherwise.
    standalone: str = ""

    @property
    def questions(self) -> list[str]:
        return [part.question for part in self.parts]


def active_schema(followup: bool = False) -> type[BaseModel]:
    """The schema the decomposer answers in; `followup` (history given, with
    FOLLOWUPS on) adds `standalone` under the same name."""
    if RECAP:
        base: type[BaseModel] = RecapDecomposition
    else:
        base = Decomposition if INTERPRETIVE or DEEP else SubQuestions
    return _FOLLOWUP_SCHEMAS[base] if followup and FOLLOWUPS else base


def decomposition_prompt(question: str, book_titles: Sequence[str] = (), *,
                         history: Sequence[Turn | dict] | None = None,
                         position: str | None = None) -> str:
    """The decomposer's prompt. `history` (the conversation's earlier turns,
    clipped by clip_history) adds them before the question and asks for
    `standalone`; with none, or FOLLOWUPS off, the prompt is what it was.
    `position` ("up to chapter 9 of <book>"): where the reader is, said only
    with POSITION_AWARE on."""
    # Task 10e: listed as bare context, the titles invited a split per book
    # on single-book questions (Q3). They stay, for spelling book names.
    books = ("\nBooks in the library (a reference for names only): "
             + "; ".join(book_titles) + "\n" if book_titles else "")
    extras = ((_ITEM_RULE + (_KIND_RULE if INTERPRETIVE else "")
               + (_DEPTH_RULE if DEEP else "")) if INTERPRETIVE or DEEP or RECAP else "")
    if RECAP:
        extras += _RECAP_RULE
    turns = clip_history(history) if FOLLOWUPS else ()
    if turns:
        books += _HISTORY_BLOCK.format(turns=_history_text(turns))
        extras += _STANDALONE_RULE
    if POSITION_AWARE and position:
        books += _POSITION_BLOCK.format(place=position)
    return _PROMPT.format(question=question, books=books, extras=extras,
                          thematic=_THEMATIC_RULE if THEMATIC_PARTS else "")


def _same_question(a: str, b: str) -> bool:
    """Equal but for spacing and case: a rewrite like that is no rewrite."""
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def standalone_of(question: str, reply: Any) -> str:
    """The reply's `standalone` when it is a real rewrite of `question`, else ""."""
    rewrite = _clean(getattr(reply, "standalone", "") or "")
    return "" if not rewrite or _same_question(rewrite, question) else rewrite


def _clean(text: Any) -> str:
    return " ".join(str(text).split())


def _recap(spec: RecapSpec | None) -> Recap | None:
    """The recap the model gave, or None when it gave none or "none". A span
    that cannot be used as asked becomes the nearest usable one: chapters
    without a number recap the book (or the story), "since" without an event
    recaps the story."""
    if spec is None:
        return None
    span = _clean(spec.span).lower()
    if span not in SPANS:
        return None
    book, since = _clean(spec.book), _clean(spec.since)
    first, last = spec.from_chapter, spec.to_chapter
    if span == "chapters":
        if first is None and last is None:
            span = "book" if book else "story"
        else:
            first, last = first if first is not None else last, last if last is not None else first
            first, last = min(first, last), max(first, last)
    if span == "book" and not book:
        span = "story"
    if span == "since" and not since:
        span = "story"
    return Recap(span, book if span in ("book", "chapters") else "",
                 first if span == "chapters" else None, last if span == "chapters" else None,
                 since if span == "since" else "")


def _part(spec: PartSpec) -> Part | None:
    text = _clean(spec.question)
    if not text:
        return None
    kind = _clean(spec.kind).lower() if INTERPRETIVE else "factual"
    if kind not in KINDS:
        kind = "factual"
    lenses: list[str] = []
    labels: list[str] = []
    if kind == "interpretive":
        for item in spec.lenses:
            lens = _clean(item.question)
            if lens and lens != text and lens not in lenses:
                lenses.append(lens)
                labels.append(_clean(item.label))
        lenses, labels = lenses[:MAX_LENSES], labels[:MAX_LENSES]
        if not lenses:  # nothing to gather evidence by: answer it as today
            kind = "factual"
    stance = _clean(spec.stance).lower()
    return Part(text, kind, tuple(lenses), tuple(labels) if any(labels) else (),
                stance if stance in STANCES else "analysis", _clean(spec.label))


async def plan(
    question: str, generate: Generate, *, book_titles: Sequence[str] = (),
    history: Sequence[Turn | dict] | None = None, position: str | None = None,
) -> Plan | None:
    """The question's parts (1-4, each with its kind and lenses) and depth,
    or None when the model's output is unusable.

    `history` (the conversation's earlier turns) makes it a follow-up: the
    same call also rewrites the question to stand alone (`Plan.standalone`),
    and the parts are the standalone question's.

    Only malformed output gives None. A quota, transport or auth failure is
    raised: it would fail the answer's other calls too, and hiding it here
    would only move the error.
    """
    followup = FOLLOWUPS and bool(clip_history(history))
    try:
        result = await generate(
            decomposition_prompt(question, book_titles, history=history if followup else None,
                                 position=position),
            active_schema(followup))
    except (ProviderOutputError, ProviderOutputLimitError, GeminiOutputError,
            ValidationError):
        return None
    standalone = standalone_of(question, result) if followup else ""
    recap = _recap(getattr(result, "recap", None)) if RECAP else None
    if isinstance(result, Decomposition):
        specs = result.sub_questions
        depth = _clean(result.depth).lower() if DEEP else "focused"
    elif isinstance(result, SubQuestions):
        specs = [PartSpec(question=str(p)) for p in result.sub_questions]
        depth = "focused"
    else:
        return None
    parts: list[Part] = []
    for spec in specs:
        part = _part(spec)
        if part is not None and part.question not in (p.question for p in parts):
            parts.append(part)
    if not parts:
        return None
    return Plan(tuple(parts[:MAX_SUB_QUESTIONS]), depth if depth in DEPTHS else "focused", recap,
                standalone)


def resolve_depth(requested: str | None, planned: str) -> str:
    """The depth an answer runs at: the caller's `deep` or `focused` wins; `auto`
    (or none) uses the decomposer's. Always `focused` with DEEP off."""
    if not DEEP:
        return "focused"
    return requested if requested in DEPTHS else planned


@dataclass(frozen=True)
class RetrievalPart:
    """One retrieval-and-claims part. `part` is the index, in the plan, of the
    part it serves; `lens` is True when it is one of that part's lenses."""

    question: str
    part: int
    lens: bool = False
    label: str = ""  # the lens's short heading, "" when it has none


def retrieval_parts(parts: Sequence[Part], max_parts: int = MAX_PARTS) -> list[RetrievalPart]:
    """What the question will retrieve for: a factual or beyond part as itself,
    an interpretive part as its lenses (it has no retrieval of its own).

    At most `max_parts` in all. Over that, lenses are dropped from the end of
    whichever part has the most (the later one on a tie), one at a time, never below one lens each.
    Parts are never dropped. A repeated question is retrieved once.
    """
    kept = {i: list(zip(part.lenses, part.labels or ("",) * len(part.lenses)))
            for i, part in enumerate(parts) if part.kind == "interpretive"}
    plain = len(parts) - len(kept)
    while plain + sum(map(len, kept.values())) > max_parts:
        widest = max(kept, key=lambda i: (len(kept[i]), i), default=None)
        if widest is None or len(kept[widest]) <= 1:
            break
        kept[widest].pop()
    out: list[RetrievalPart] = []
    for i, part in enumerate(parts):
        for text, lens, label in (((t, True, lb) for t, lb in kept[i]) if i in kept
                                  else [(part.question, False, "")]):
            if not any(r.question == text for r in out):
                out.append(RetrievalPart(text, i, lens, label))
    return out


async def split(
    question: str, generate: Generate, *, book_titles: Sequence[str] = ()
) -> list[str] | None:
    """1-4 sub-questions, or None when the model's output is unusable (see
    `plan`, which also carries each part's kind and lenses and the depth)."""
    planned = await plan(question, generate, book_titles=book_titles)
    return planned.questions if planned is not None else None


async def decompose(
    question: str, generate: Generate, *, book_titles: Sequence[str] = ()
) -> list[str]:
    """1-4 sub-questions, or `[question]` when the model's output is unusable
    (see `split`, which tells the two apart)."""
    return await split(question, generate, book_titles=book_titles) or [question]
