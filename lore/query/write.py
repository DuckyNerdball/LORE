"""The writer: turns checked claims into a short, coherent, cited answer.

Claims are proven facts (each quote found in its passage by code). Stacked
in order they read as a list, not an answer. The writer composes a
paragraph or two from those claims only, every sentence citing the claims
it rests on. The faithfulness check then judges each sentence against its
claims (synthesize.check_answer), and `assemble` applies the fallback
rules: prose that does not pass is never shown -- the claim list is.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Awaitable, Callable, Iterable, Sequence

from pydantic import BaseModel, ConfigDict, create_model

from lore.query import interpret
from lore.query.models import BookInfo, Claim, Passage, ProseSentence
from lore.query.position import chapter_words, order_passages
from lore.query.sentences import SENTENCE_END

Generate = Callable[[str, type[BaseModel]], Awaitable[BaseModel]]

# On by default (spec 2026-10-12). Off gives today's claim-list answers,
# byte-identical prompts and calls.
PROSE_ANSWERS = True
# PROSE_FACTUAL (2026-11-04): whether a plain factual answer is written as prose.
# Rounds 6 and 7 (blind, pre-registered bar) found the writer drops facts and
# lets readings into factual sentences on ordinary factual questions, with no
# readability gain, so off: those answers show their checked claims. Answers
# that need the writer keep it: interpretive or beyond parts, deep sections,
# lens and recap sections, and their short answers (each has its own eval).
# 2026-11-09: on again, by the user's call. The writer now has COVERAGE,
# FACT_FIDELITY, ORPHAN_REPAIR, READER_PROSE, OPENER_CITES, INTRO_REPAIR,
# CARRY_VERDICTS and QUOTE_POINTER, and a claim list read as "quotes clamped
# together". A blind paired run (prose_factual on vs off) checks the facts.
PROSE_FACTUAL = True

# STORY_ORDER (2026-10-28): answers read as a narrative. The writer is shown
# the facts in story order with their positions, may use order words the
# positions support, writes in its own words, and names the aspects of the
# question the facts leave unanswered (`gaps`); the check judges meaning and
# accepts order from positions (synthesize._STORY_SENTENCES_BLOCK). Story
# position data itself (lore/query/position.py) has no switch. Off gives the
# earlier prompts, schemas and numbering byte for byte.
STORY_ORDER = True

# READINGS (2026-10-28): a story mostly shows change through actions, which
# no sentence "stated by its cited facts" can interpret. With this on, the
# writer may add up to MAX_READINGS sentences of kind "reading": labelled,
# worded as a reading, resting on at least MIN_READING_CLAIMS facts, judged by
# their own test in the check, guarded by code (`limit_readings`), and shown
# distinctly. It lives in the story writer and check, so it needs STORY_ORDER
# (`readings_on`). Off gives every prompt, schema and output as before, byte
# for byte. An answer with an interpretive part (lore/query/interpret.py,
# INTERPRETIVE) has its own shape and guards in place of this rule; this is
# what every other answer gets.
READINGS = True
MAX_READINGS = 2
MIN_READING_CLAIMS = 2

# COVERAGE (2026-11-04, spec writer-fidelity): no checked claim is lost
# between the claims step and the shown answer. After the check, code finds
# the kept claims no shown sentence cites (a claim the check says a shown
# sentence restates is cited by that sentence instead). The writer gets one
# repair round for them (`Repair`), checked again; any claim still uncited is
# then placed by code as its own sentence (`place_uncited`). A short answer
# (deep or recap) summarises and is exempt. It lives in the story writer and
# check, so it needs STORY_ORDER (`coverage_on`). Off gives the code before it.
COVERAGE = True

# FACT_FIDELITY (2026-11-04, spec writer-fidelity): readings only in labelled
# sentences. A sentence of kind "fact" says only what its cited facts say (the
# writer's FACT_RULE). The check flags a fact sentence that states an
# interpretation its claims do not (`inference_in_fact`); the repair round asks
# the writer to reduce it to its facts' wording, or, where the answer allows
# readings (`readings_allowed`), to make it a labelled reading; a flagged fact
# sentence left after that is not shown, and COVERAGE places its claims. An
# answer with no interpretive part carries no readings at all. Needs
# STORY_ORDER (`fidelity_on`). Off gives the code before it.
FACT_FIDELITY = True

# ORPHAN_REPAIR (2026-11-08, spec orphan-repair): no shown sentence leans on a
# sentence that is not shown. When the check removes a sentence, the next kept
# one may open with "He ..." or "Then ..." whose meaning was in the removed
# one; a paragraph or section may also open that way. Code finds such a
# sentence (`orphans`, a small word list per language, `CONTEXT_WORDS`), and a
# section (or whole answer) whose opening sentence the check removed
# (`opener_cut`). The writer gets ONE repair round for it, over the claims the
# check kept only, told what was removed and why; the repair is checked once.
# A repair that still leaves an orphan, or fails, makes that section (or
# answer) fall back to its claim list: an orphaned opening is never shown. A
# removed opening that the repair does not mend leaves the first draft. Needs
# STORY_ORDER (`orphan_repair_on`). Off gives the code before it.
ORPHAN_REPAIR = True

# READER_PROSE (2026-11-08, spec orphan-repair): the writer writes for a reader
# of the book. Connected paragraphs that group related facts into fuller
# sentences and situate them in the story, depth over brevity, no remark about
# "the facts" themselves, each sentence understandable if the one before it
# were cut, and a section's opening a plain topic sentence that names its
# subject (`READER_RULE`, the reader opening in `length_rule`). Citation rules
# are unchanged. Needs STORY_ORDER (`reader_prose_on`). Off gives the prompts
# before it, byte for byte.
READER_PROSE = True

# OPENER_CITES (2026-11-08, spec intro-reliability): an opening sentence cites
# every claim it sums up. Measured on a deep answer: the writer's opening
# ("The X are tall, learned builders bound to their homes ...") cited only the
# height claim, so the check rejected it as overreach although other claims of
# the same unit stated the rest. The writer is told to cite every fact an
# opening or summary draws on (`OPENER_RULE`), and the check judges the opening
# sentence of a gist, section or lens (`opener_on`) against ALL the unit's
# claims, naming the claims that support it (`supported_by`); a supported
# opening is kept citing those claims (synthesize.with_opener). An opening that
# says what no claim states still fails. Needs STORY_ORDER. Off gives the
# prompts, schemas and calls before it.
OPENER_CITES = True

# INTRO_REPAIR (2026-11-08, spec intro-reliability): when a unit's opening is
# still rejected after the rounds above, one focused call asks for an
# introduction only (`INTRO_PROMPT`: one or two sentences that tell a reader
# what or who the subject is and how it figures in the story), over all the
# unit's kept claims, checked once (synthesize._intro_repair); a supported
# introduction is put first. A deep or recap answer whose gist still has no
# supported opening takes its short answer from the first supported sentences of
# its sections instead of code's "no direct summary" line (deep.short_answer).
# Needs ORPHAN_REPAIR. Off gives the code before it.
INTRO_REPAIR = True

# GENTLE_FALLBACK (2026-11-08, spec intro-reliability): when the orphan repair
# round fails, the unit is not replaced by its claim list for one bad sentence.
# In order: the repaired draft minus its rejected sentences (however many, as
# long as half of it stands: `assemble(lenient=True)`), if nothing in it is
# orphaned; else the first draft minus its rejected sentences, each orphaned
# sentence dropped on its own (and the one leaning on that, and so on:
# `drop_orphans`), with the repair's new opening put first when it was supported;
# only an empty remainder falls back to the claim list. Needs ORPHAN_REPAIR. Off
# gives the code before it.
GENTLE_FALLBACK = True

# STORY_ORDER_PROSE (2026-11-09, spec order-and-setup): a narrative answer tells
# its events in story order. Measured on "how did Watson meet Holmes": the writer
# was shown the facts in story order and still told a sentence from passage [2]
# after the ones from [3] and [4]. The writer is told so (`EVENT_ORDER_RULE`);
# after the check, code finds a fact sentence told after a sentence about a later
# event in the same paragraph (`order_faults`, from the passages' story positions:
# a sentence citing several passages counts from its earliest; the opening, a
# flashback-marked sentence and anything but a fact are exempt; an answer with
# most of its events out of order is organised by theme and left alone), and
# moves it to its story-order place in its paragraph (`story_reorder`) when no
# sentence that leans on the one before it gets a new one before it. Otherwise
# the writer gets ONE repair round naming the fault, checked once
# (synthesize._order_repair). Applies to a plain prose answer, a deep section and
# a recap section (`story_order_prose_on`); not to a short answer, a lens section
# or an interpretive answer. Needs STORY_ORDER. Off gives the code before it.
STORY_ORDER_PROSE = True
# The parts of an answer it applies to (see above): the whole answer, a deep
# section, a recap section.
ORDER_LENGTHS = (None, "section", "recap", "arc")


def story_order_prose_on(length: str | None = None,
                         shape: "interpret.Shape | None" = None) -> bool:
    return STORY_ORDER_PROSE and STORY_ORDER and shape is None and length in ORDER_LENGTHS


def opener_cites_on() -> bool:
    return OPENER_CITES and STORY_ORDER


def intro_repair_on() -> bool:
    return INTRO_REPAIR and orphan_repair_on()


def gentle_fallback_on() -> bool:
    return GENTLE_FALLBACK and orphan_repair_on()


# The units whose first sentence is an opening (OPENER_CITES): a deep or lens
# section, a gist (deep or recap), and a whole answer with no interpretive shape
# (whose prose opens with its short answer instead). A recap section opens with
# its first event.
OPENER_LENGTHS = ("section", "lens", "short", "recap_short", "arc", "lead", "lead_fact",
                  "lead_relation")


def opener_on(length: str | None, shape: "interpret.Shape | None" = None) -> bool:
    """Whether the check judges the first sentence of this unit as its opening."""
    return opener_cites_on() and (length in OPENER_LENGTHS or (length is None and shape is None))


def intro_wanted(length: str | None, shape: "interpret.Shape | None" = None) -> bool:
    """INTRO_REPAIR: whether this unit gets its own introduction call when its
    opening is still rejected: a deep or lens section, a deep answer's gist, and
    a whole answer with no interpretive shape. A recap section opens with its
    first event, and a recap's gist is not an introduction."""
    return intro_repair_on() and (length in ("section", "lens", "short", "arc", "lead",
                                             "lead_fact", "lead_relation")
                                  or (length is None and shape is None))


def orphan_repair_on() -> bool:
    return ORPHAN_REPAIR and STORY_ORDER


def reader_prose_on() -> bool:
    return READER_PROSE and STORY_ORDER


def readings_on() -> bool:
    return READINGS and STORY_ORDER


def coverage_on() -> bool:
    return COVERAGE and STORY_ORDER


def fidelity_on() -> bool:
    return FACT_FIDELITY and STORY_ORDER


def readings_allowed(shape: "interpret.Shape | None", length: str | None = None) -> bool:
    """Whether a flagged fact sentence may become a reading: READINGS on, and an
    answer with an interpretive part, written whole (not a deep section)."""
    return readings_on() and shape is not None and shape.interpretive and length is None


# The sentence as the model was asked for it before READINGS (and still is
# when it is off): the schema asked of the model is part of the request, so
# the name stays "Sentence".
_PlainSentence = create_model(
    "Sentence", __module__=__name__,
    text=(str, ...), claims=(list[int], ...), new_paragraph=(bool, False))


class Sentence(_PlainSentence):
    # "fact": stated by the cited facts. "reading": an interpretation of what
    # they show together (see READINGS); "counter": the strongest case for the
    # other side of a reading (interpret.py). Code adds "limit" sentences.
    kind: str = "fact"


class _PlainProse(BaseModel):
    """The writer's reply as it was before STORY_ORDER (and still is when it
    is off): the schema asked of the model is part of the request."""

    sentences: list[_PlainSentence]
    # 1-based numbers of the question's parts the facts do not answer.
    unanswered: list[int] = []


class _StoryProse(_PlainProse):
    # The reply under STORY_ORDER without READINGS: what the schema was at
    # e9471a1, shown to the model as "Prose". No docstring: it would become
    # the schema's description.
    model_config = ConfigDict(title="Prose")

    # Short phrases naming an aspect of the question the facts do not cover,
    # inside a part they do answer. Cleaned by `clean_gaps`, verified by the
    # check, and shown by code in the closing line, as `unanswered` is.
    gaps: list[str] = []


class Prose(_StoryProse):
    # The reply under STORY_ORDER with READINGS: sentences may carry a kind.
    sentences: list[Sentence]

# Rendered by code, never by the model.
UNANSWERED_LEAD = "The passages found don't answer:"


WRITER_PROMPT = """Write the answer to the question from the numbered facts below.

Each fact was checked against the book it cites. Use only what the facts
say; never add anything they do not say, including what you know about the
story. Every sentence lists the numbers of the facts it uses, in `claims`.

- Never put fact numbers, chapter numbers, book titles in brackets, or any
  citation inside the sentence text. Citations go only in `claims`.
- Use every fact, unless it only repeats another fact.
- Every part that has facts must be answered. With several parts, cover
  them in order, and never skip a part's facts to focus on another part.
- Write as a direct reply to the question, in natural prose, not as a
  restatement of each fact. Combine related facts into one sentence where
  the facts support it.
- If the facts do not answer a part of the question, do not pretend they
  do: put that part's number in `unanswered` and write no sentence for it.
- The first sentence answers the first part the facts do answer.
- Do not state the same fact twice.
- Name a book, in plain words ("In <book title>, ..."), only when the
  facts come from more than one book.
- Keep each fact's certainty: if a fact says someone seemed, was suspected
  or claimed, say so too.
- When a fact's quote is a character speaking or narrating their own story
  (first person, "I" or "my", or quoted speech), the fact is that
  character's own account, not the narrator's: attribute it ("X says ...",
  "according to X ...") and never state it as plain fact.
- Vary how sentences begin. Once a person is named in a paragraph, use he,
  she or they where it is clear who is meant, instead of repeating the name.
- Each item in `sentences` is exactly one sentence; a paragraph is several
  items. Set new_paragraph as the field; never write it in the text.
- Length: a narrow question gets two to four sentences. A broad, abstract
  or multi-part question gets a detailed answer of up to four short
  paragraphs, about 400 words at most. Start a new paragraph for each part
  or theme: mark its first sentence with new_paragraph.
- Do not use connecting words that add a cause, an order or a consequence
  ("because", "so", "as", "while", "later", "the result of", "which led
  to") unless a cited fact states it. When unsure, write two plain
  sentences instead of one joined one.

Question: {question}
Parts:
{parts}
Facts:
{facts}
"""


# The length rule of the story writer prompt, and its replacements for the
# parts of a deep answer (deep.py): a section has no word cap, the short answer
# is short. Kept apart so the prompt reads exactly as before when none is asked for.
_LENGTH_RULE = """- Length: a narrow question gets two to four sentences. A broad, abstract
  or multi-part question gets a detailed answer of up to four short
  paragraphs, about 400 words at most. Start a new paragraph for each part
  or theme: mark its first sentence with new_paragraph.
"""
SECTION_LENGTH_RULE = """- Length: this is one section of a long, detailed answer, and its question is the
  aspect of a larger question that the section answers. Use every fact given,
  and say as much as the facts support; there is no word limit. Start a new
  paragraph for each theme: mark its first sentence with new_paragraph.
- Open with one sentence that says how these facts answer that aspect. It must
  itself state what the facts show and list those facts in `claims`; never open
  with a remark that no fact supports. If no fact can open that way, leave the
  opening out and begin with the first fact.
"""
SHORT_LENGTH_RULE = """- Length: this is the short answer that opens a long answer, and the facts come
  from all of its sections. Write two to five sentences in all that answer the
  question directly, as it was asked, rather than saying what the sections
  cover. The first sentence gives the answer itself. Draw on facts from more
  than one section where they bear on the answer, and list every fact a
  sentence rests on in `claims`. Make no claim the facts do not support.
"""
# One aspect (lens) of an interpretive question, written as a section of a deep
# answer: no word cap, and an opening that says how the facts bear on the question.
LENS_LENGTH_RULE = """- Length: this is one section of a long, detailed answer, and its question is one
  aspect of a larger question. Use every fact given, and say as much as the facts
  support; there is no word limit. Start a new paragraph for each theme: mark
  its first sentence with new_paragraph.
- Open with one sentence that says how these facts bear on the question. It must
  itself state what the facts show (for example what a person does, chooses or
  hides) and list those facts in `claims`; never open with a remark that no fact
  supports. If no fact can open that way, leave the opening out and begin with
  the first fact.
"""
# Added to a later section's writer prompt: the headings of the sections before it. A fact
# belongs to one section only, so the writer keeps to the facts it is given and does not
# re-explain what those sections cover.
COVERED_LEAD = "Already covered in earlier sections:"
COVERED_RULE = ("- " + COVERED_LEAD + "\n{headings}\n  Those sections state their own facts. Do not "
                "re-explain what their headings cover; write only about the facts given below.\n")
# Added to a section writer's prompt on its one rewrite: the sentences the check
# rejected, so the second draft leaves them out.
AVOID_LEAD = "Do not state these; they were not supported by the cited facts:"
AVOID_RULE = "- " + AVOID_LEAD + "\n{sentences}\n  Write only what the facts below support.\n"
# A recap (lore/query/recap.py): each section is a stretch of the story told as a
# chronological narrative, and the short answer is the gist of the whole span.
RECAP_LENGTH_RULE = """- Length: this is one section of a recap of the story, and its question names
  the stretch it covers. Tell what happens there as a chronological narrative:
  follow the facts in the order they are listed, which is story order, and
  carry the reader from one event to the next with transitions the labels
  support ("first", "then", "next", "later", "by the end of the chapter").
  Use every fact given, unless it only repeats another; there is no word limit.
  Start a new paragraph for each chapter or scene: mark its first sentence with
  new_paragraph.
- Narrate the events. Do not interpret them, judge the characters or say what
  the events mean. Begin with the first event, not with a summary of the
  section, and end with the last one, not with a conclusion.
"""
RECAP_SHORT_RULE = """- Length: this is the short answer that opens a recap, and the facts come from
  all of its sections, in story order. Write one or two sentences that give the
  gist of the whole stretch: how it begins, its main turn of events and where
  things stand at its end. Do not list the events one by one. List every fact a
  sentence rests on in `claims`. Make no claim the facts do not support.
"""
# A story-map answer (lore/query/storymap.py): each section is one thread of the
# story that answers the question, told in story order as a connected account.
ARC_LENGTH_RULE = """- Length: this is one section of a detailed answer, and its question names the
  thread of the story it tells. Tell that thread as one connected account in
  story order: follow the facts in the order they are listed, which is story
  order, and tie each sentence to the one before it with a clear referent (name
  the person, place or event it builds on) and with transitions the facts
  support. Never write a list of separate facts. Use every fact that serves the
  question; leave out a detail that does not. There is no word limit. Start a
  new paragraph for each turn of the thread: mark its first sentence with
  new_paragraph.
- Open with a plain topic sentence that names who or what the thread is about
  and where it stands in the story, built only from the facts given; list
  every fact it draws on in `claims`. If no fact can open that way, begin with
  the first fact, naming who or what it is about.
- State plainly what the facts state: no "appears to", "seems" or "suggests"
  unless a fact itself is uncertain, and no preamble such as "On balance".
- Tell each fact once. Never retell what the earlier sections listed below
  already told, even in other words or from another passage.
- At most six sentences. Compress a back-and-forth of dialogue into what it
  establishes, in one sentence, instead of telling each remark. Keep only
  sentences that serve the question; drop a detail that does not.
"""
# The short answer of a story-map answer (lore/query/storymap.py), by what the
# question asks. A broad question gets the gist of the whole arc, never a scene's
# detail (the sections that follow are the detail); a question for one fact gets
# that fact first; a question about how two people are connected gets the
# relationship named first.
_LEAD_COMMON = """  Do not summarise the sections or retell their details: the reader reads them
  next. No preamble ("On balance", "In short", "A strong case can be made"), and
  no "appears to" or "seems" where the facts state a thing plainly. List every
  fact a sentence rests on in `claims`. Make no claim the facts do not support.
"""
LEAD_LENGTH_RULE = """- Length: this is the short answer that opens a longer answer whose sections
  follow it, and it gives the gist. Write one or two sentences that answer the
  question at the level of the whole story: what happened overall and how it
  ended, or who someone is and what matters most about them. Leave out every
  scene-level detail: no single remark, no who-said-what, no one moment told
  on its own.
""" + _LEAD_COMMON
LEAD_FACT_RULE = """- Length: this is the short answer that opens a longer answer, and the question
  asks for one fact. The first sentence IS that fact, stated plainly and
  directly with the name, place, time or thing asked for, as in "The
  ferryman's sister was named Tessa Marlow." Then add at most two sentences
  of the context a reader needs to place it.
""" + _LEAD_COMMON
LEAD_RELATION_RULE = """- Length: this is the short answer that opens a longer answer, and the question
  asks how people (or things) are connected. The first sentence names the
  relationship itself: spouse, lover, parent, child, sibling, friend,
  benefactor, rival, enemy, employer, servant, former betrothed, and so on, as
  in "Edwin Tarr is Mara Hale's former employer and her benefactor." State it
  plainly when the facts state it, and as an inference ("appears to be") only
  when they only imply it. Then add at most two sentences on how the
  connection came about or what it means now.
""" + _LEAD_COMMON
LEAD_LENGTHS = ("lead", "lead_fact", "lead_relation")
LENGTH_RULES = {None: _LENGTH_RULE, "section": SECTION_LENGTH_RULE,
                "short": SHORT_LENGTH_RULE, "lens": LENS_LENGTH_RULE,
                "recap": RECAP_LENGTH_RULE, "recap_short": RECAP_SHORT_RULE,
                "arc": ARC_LENGTH_RULE, "lead": LEAD_LENGTH_RULE,
                "lead_fact": LEAD_FACT_RULE, "lead_relation": LEAD_RELATION_RULE}

# READER_PROSE: how a section (or lens) opens. The rule it replaces asked for a
# sentence saying "how these facts answer" the aspect, and the writer took that
# literally ("The facts show ..."). The opening introduces the subject instead.
_READER_OPENING = """- Open with a plain topic sentence that introduces the subject of this section by
  name: who, what or where it is and where it stands in the story. Build it only
  from the facts given and list every fact it draws on in `claims`. If no fact
  can open that way, begin with the first fact, naming who or what it is about.
"""
_OLD_SECTION_OPENING = """- Open with one sentence that says how these facts answer that aspect. It must
  itself state what the facts show and list those facts in `claims`; never open
  with a remark that no fact supports. If no fact can open that way, leave the
  opening out and begin with the first fact.
"""
_OLD_LENS_OPENING = """- Open with one sentence that says how these facts bear on the question. It must
  itself state what the facts show (for example what a person does, chooses or
  hides) and list those facts in `claims`; never open with a remark that no fact
  supports. If no fact can open that way, leave the opening out and begin with
  the first fact.
"""
READER_LENGTH_RULES = {
    "section": SECTION_LENGTH_RULE.replace(_OLD_SECTION_OPENING, _READER_OPENING),
    "lens": LENS_LENGTH_RULE.replace(_OLD_LENS_OPENING, _READER_OPENING),
}
assert all(READER_LENGTH_RULES[k] != LENGTH_RULES[k] for k in READER_LENGTH_RULES)

# READER_PROSE: added to the story writer's rules (every answer it writes).
READER_RULE = """- Write for a reader of the book, as a thoughtful companion to it: connected
  paragraphs that carry the reader from one point to the next with
  transitions, not a stack of one-fact sentences. Group related facts into
  fuller sentences, and place events in the story (when they happen, who is
  involved, why they matter) wherever the facts say so.
{depth}- Write about the story, never about the facts: no "The facts show", "The
  passages say", "According to the evidence" or the like.
- Each sentence must still be understandable if the sentence before it were
  removed. Name the person or thing at the start of every paragraph and in
  any sentence whose subject only the sentence before names; never begin a
  paragraph with "he", "she", "they", "it", "this" or "then".
"""
# Not for a short answer, which has its own length.
READER_DEPTH_RULE = """- Prefer depth to brevity: give every fact its due, gracefully, rather than
  tersely.
"""


def reader_rule(length: str | None) -> str:
    return READER_RULE.format(
        depth="" if length in ("short", "recap_short", "lead", "lead_fact", "lead_relation")
        else READER_DEPTH_RULE)


def length_rule(length: str | None) -> str:
    """The length rule for `length`, with the reader opening under READER_PROSE
    and the opening's citations under OPENER_CITES."""
    if reader_prose_on() and length in READER_LENGTH_RULES:
        rule = READER_LENGTH_RULES[length]
    else:
        rule = LENGTH_RULES[length]
    if opener_cites_on() and (length is None or length in OPENER_LENGTHS):
        rule += OPENER_RULE
    return rule


# OPENER_CITES: an opening or summary sentence cites everything it draws on.
OPENER_RULE = """- An opening or summary sentence is held to the same rule as every other: list
  in `claims` EVERY fact it draws on, not only the most specific one, and say
  only what those facts state. A trait, role or description that no listed fact
  gives does not belong in it.
"""


# ORPHAN_REPAIR: words that, opening a sentence, lean on what came before it.
# Per language (books are read in English today; another language adds its own
# list). Personal and possessive pronouns, demonstratives, and sequencing or
# contrast connectives. "There" followed by a form of "be" (or a modal) is the
# existential "there is", which leans on nothing, so it is not counted.
CONTEXT_WORDS = {
    "en": frozenset("""he she they it his her their its him them hers theirs
        this that these those
        then later afterwards afterward also still but however meanwhile there
        thereafter subsequently""".split()),
}
_EXISTENTIAL = {
    "en": frozenset("""is are was were be been being has have had will would
        may might must can could seems seemed seem appears appeared""".split()),
}
_LEAD_WORD = re.compile(r"[^\W\d_]+")


def leans_back(text: str, language: str = "en") -> bool:
    """Whether a sentence opens with a word whose meaning is in an earlier
    sentence ("He ran ...", "Then the ...", "This village ...")."""
    words = _LEAD_WORD.findall(text[:80])
    if not words:
        return False
    first = words[0].lower()
    if first not in CONTEXT_WORDS.get(language, frozenset()):
        return False
    return not (first == "there" and len(words) > 1
                and words[1].lower() in _EXISTENTIAL.get(language, frozenset()))


# STORY_ORDER_PROSE: a sentence that says it looks back ("earlier", "before
# that", the pluperfect "had met") may come after a later event.
_FLASHBACK = re.compile(
    r"\b(?:earlier|before\s+(?:that|this|then)|beforehand|previously|prior\s+to\s+(?:that|this)"
    r"|had\s+(?:(?:not|never|already|once|long|just|first|recently|since)\s+)?"
    r"(?:[a-z]+(?:ed|en|wn)|been|come|gone|made|said|told|heard|done|had|run|won|sat|stood"
    r"|held|led|fed|read|met|left|lost|kept|felt|thought|brought|bought|caught|taught|found"
    r"|got|begun|become|sent|spent|built|meant|put|set|shut|let|cut|hit|struck|fought|sought"
    r"|sold|paid|laid|slept|wept|swept|crept|dealt|knelt|lit|sung|rung|drunk|swum|flung"
    r"|clung|hung|spun|stuck|won|wound|ground|bound))\b", re.I)


def flashback(text: str) -> bool:
    """Whether a sentence marks itself as telling an earlier event."""
    return bool(_FLASHBACK.search(text))


# The writer rule (STORY_ORDER_PROSE), with the readings and fidelity rules.
EVENT_ORDER_RULE = """- Tell events in story order, the order the facts are listed in: within a
  paragraph, a sentence about an event never comes after a sentence about a
  later event, even when it fills in a detail. Put that detail where its
  event happens. When an earlier event must be told later, say so ("earlier",
  "before that", "had ...").
"""


# ATTRIBUTION_FIDELITY (synthesize.ATTRIBUTION_FIDELITY, which holds the switch):
# a sentence that combines or restates facts keeps who did what, and how often.
ATTRIBUTION_RULE = """- When a sentence combines or restates facts, keep exactly who did what to
  whom: the doer, the recipient, the speaker and the one spoken to, as the
  facts give them, and how often and when it happened. Never move an
  action, message or statement to a different person, and never make one
  event a repeated one ("again", "repeatedly", "later ... too") unless a fact
  says so.
"""


def attribution_on() -> bool:
    from lore.query import synthesize  # the switch lives with the check; no cycle at call time
    return synthesize.attribution_on()


def story_keys(prose: Sequence, passages: Iterable[Passage],
               book_titles: dict[str, str] | None = None,
               books: dict[str, BookInfo] | None = None) -> list[tuple | None]:
    """Per sentence, (order group, story rank) of its earliest passage, or None
    when it cites no passage with a position. Two sentences are comparable only
    in one group: one book, or one series whose order is known (position.py).
    `prose`: anything with `passages` (passage numbers), as ProseSentence."""
    order = order_passages(list(passages), book_infos(book_titles, books))
    rank = {pos.n: i for i, pos in enumerate(order.ordered)}
    out: list[tuple | None] = []
    for s in prose:
        known = [n for n in getattr(s, "passages", ()) if n in rank]
        if not known:
            out.append(None)
            continue
        first = order.positions[min(known, key=rank.__getitem__)]
        group = ("series", first.series.casefold()) if first.series is not None else ("book", first.book_id)
        out.append((group, rank[first.n]))
    return out


def _paragraphs(prose: Sequence) -> list[list[int]]:
    rows: list[list[int]] = []
    for i, s in enumerate(prose):
        if i == 0 or s.new_paragraph:
            rows.append([])
        rows[-1].append(i)
    return rows


def _events(prose: Sequence, keys: Sequence[tuple | None], opener: bool) -> list[bool]:
    """Per sentence, whether it is an event the order rule holds: a fact with a
    story position, not the opening (with `opener`, or one citing several
    passages) and not marked as a flashback."""
    out = []
    for i, (s, key) in enumerate(zip(prose, keys)):
        exempt_open = i == 0 and (opener or len(getattr(s, "passages", ())) > 1)
        out.append(key is not None and getattr(s, "kind", "fact") == "fact"
                   and not exempt_open and not flashback(s.text))
    return out


def order_faults(prose: Sequence, keys: Sequence[tuple | None], opener: bool = True) -> list[int]:
    """0-based indices of the event sentences told after a sentence about a later
    event of the same order group, in the same paragraph (`_events`)."""
    events = _events(prose, keys, opener)
    out = []
    for rows in _paragraphs(prose):
        latest: dict = {}
        for i in rows:
            if not events[i]:
                continue
            group, rank = keys[i]
            if latest.get(group, -1) > rank:
                out.append(i)
            latest[group] = max(latest.get(group, -1), rank)
    return out


def chronological(prose: Sequence, keys: Sequence[tuple | None], opener: bool = True) -> bool:
    """Whether the answer is told as a chronology: at most half of its events are
    out of order. More than that and it is organised by theme, which the order
    rule leaves alone."""
    events = sum(_events(prose, keys, opener))
    return 2 * len(order_faults(prose, keys, opener)) <= events


def story_reorder(prose: Sequence, keys: Sequence[tuple | None], opener: bool = True,
                  language: str = "en") -> tuple | None:
    """`prose` with each paragraph's events in story order (a stable sort, per
    order group, over the places that group's events hold; every other sentence
    stays where it is), or None when that would give a sentence that leans on
    the one before it (`leans_back`) a different sentence before it, or open a
    paragraph with it. Paragraph breaks stay where they were."""
    events = _events(prose, keys, opener)
    order: list[int] = []
    for rows in _paragraphs(prose):
        slots = list(rows)
        by_group: dict = {}
        for i in rows:
            if events[i]:
                by_group.setdefault(keys[i][0], []).append(i)
        for members in by_group.values():
            ranked = sorted(members, key=lambda i: keys[i][1])
            for place, i in zip(members, ranked):
                slots[rows.index(place)] = i
        order += slots
    if order == list(range(len(prose))):
        return tuple(prose)
    starts = {rows[0] for rows in _paragraphs(prose)}
    before = {i: (None if i in starts else i - 1) for i in range(len(prose))}
    out = []
    for at, i in enumerate(order):
        now = None if at in starts else order[at - 1]
        if now != before[i] and leans_back(prose[i].text, language):
            return None
        out.append(replace(prose[i], new_paragraph=at in starts and at > 0))
    return tuple(out)


def kept_flags(sentences: Sequence, claim_ok: Sequence[bool],
               sentence_ok: Sequence[bool]) -> list[bool]:
    """Per sentence, whether `assemble` keeps it: the check passed it and every
    claim it cites survived."""
    return [bool(ok) and all(1 <= k <= len(claim_ok) and claim_ok[k - 1] for k in s.claims)
            for s, ok in zip(sentences, sentence_ok)]


def orphans(sentences: Sequence, keep: Sequence[bool], language: str = "en") -> list[int]:
    """0-based indices of the kept sentences that lean on a sentence not shown:
    one opening with a context word (`leans_back`) that is the first kept
    sentence, opens a paragraph, or follows a sentence that was removed."""
    out, any_kept = [], False
    for i, (s, k) in enumerate(zip(sentences, keep)):
        if not k:
            continue
        if (getattr(s, "kind", "fact") != "limit" and leans_back(s.text, language)
                and (not any_kept or s.new_paragraph or not keep[i - 1])):
            out.append(i)
        any_kept = True
    return out


def opener_cut(keep: Sequence[bool]) -> bool:
    """Whether the opening sentence was removed while others stand."""
    return bool(keep) and not keep[0] and any(keep)


def drop_orphans(sentences: Sequence, keep: Sequence[bool], language: str = "en") -> list[bool]:
    """GENTLE_FALLBACK: `keep` with every orphaned sentence dropped on its own,
    then any sentence that leaned on a dropped one, and so on, until no kept
    sentence is orphaned (`orphans`)."""
    keep = list(keep)
    while True:
        found = orphans(sentences, keep, language)
        if not found:
            return keep
        for i in found:
            keep[i] = False


# An introduction put before a draft written without it may say what the draft's
# own first sentences say ("X, so tall that ..." before "X is so tall that ...").
# A sentence whose claims the introduction cites, and most of whose content words
# it uses, is the same sentence again.
RESTATED_SHARE = 0.6


def drop_restated(intro: Sequence[ProseSentence],
                  shown: Sequence[ProseSentence]) -> list[ProseSentence]:
    """`shown` without the sentences `intro` already says: every claim cited by
    the introduction, and at least RESTATED_SHARE of the sentence's content
    words in it. A paragraph a dropped sentence opened goes on from the next."""
    cited = {k for s in intro for k in s.claims}
    words = set().union(*(_content_words(s.text) for s in intro)) if intro else set()
    out: list[ProseSentence] = []
    carry = False
    for s in shown:
        own = _content_words(s.text)
        same = (s.kind == "fact" and s.claims and set(s.claims) <= cited and own
                and len(own & words) >= RESTATED_SHARE * len(own))
        if same:
            carry = carry or s.new_paragraph
            continue
        out.append(replace(s, new_paragraph=bool(out) and (s.new_paragraph or carry)))
        carry = False
    return out


# INTRO_REPAIR: the one focused call for an introduction, over the unit's kept
# claims (listed as the writer prompt lists facts).
INTRO_PROMPT = """Write the introduction to {unit} about this subject: {subject}

The numbered facts below were each checked against the book. Write one or two
sentences that tell a reader what or who the subject is and how it figures in
the story, as the opening of the {unit}. Nothing else: no detail beyond what an
introduction needs, no list of events.

- Use only what the facts say. Never add a name, trait, role, number, detail,
  reason or event they do not state, including what you know about the story.
- Every sentence lists in `claims` the number of EVERY fact it draws on.
- Name the subject in the first sentence; never begin with "he", "she",
  "they", "it", "this" or "then", or with a remark about the facts ("The facts
  show", "The passages say").
- Never put fact numbers or any citation inside the sentence text.
- Each item in `sentences` is exactly one sentence.
{order_note}
Facts:
{facts}
"""
INTRO_UNITS = {"section": "a section of a longer answer", "lens": "a section of a longer answer",
               "arc": "a section of a longer answer",
               "lead": "the short answer that opens a longer answer",
               "lead_fact": "the short answer that opens a longer answer",
               "lead_relation": "the short answer that opens a longer answer",
               "short": "the short answer that opens a longer answer", None: "an answer"}
MAX_INTRO_SENTENCES = 2


def intro_prompt(subject: str, claims: Sequence[Claim], passages: Iterable[Passage],
                 book_titles: dict[str, str] | None, books: dict[str, BookInfo] | None,
                 length: str | None) -> tuple[str, list[int]]:
    """(INTRO_PROMPT, the claims' indices in the order shown)."""
    indices, positions, note = story_plan(claims, list(passages), book_titles, books)
    lines = []
    for shown, i in enumerate(indices, start=1):
        where = f" ({positions[i].label()})" if positions[i] else ""
        lines.append(f"{shown}. {claims[i].text.strip()}{where}\n   quote: {claims[i].quote.strip()}")
    return INTRO_PROMPT.format(unit=INTRO_UNITS.get(length, "an answer"), subject=subject.strip(),
                               order_note=(note + "\n") if note else "",
                               facts="\n".join(lines)), indices


async def write_intro(subject: str, claims: Sequence[Claim], passages: Iterable[Passage],
                      generate: Generate, *, book_titles: dict[str, str] | None = None,
                      books: dict[str, BookInfo] | None = None,
                      length: str | None = None) -> list[Sentence]:
    """INTRO_REPAIR's writer: at most MAX_INTRO_SENTENCES fact sentences citing
    `claims` (1-based, their own numbering), or [] on any failure. A sentence
    citing nothing, or a number outside the list, is dropped; so is one that
    leans on a sentence before it, when it comes first."""
    prompt, indices = intro_prompt(subject, claims, passages, book_titles, books, length)
    try:
        reply = await generate(prompt, _StoryProse)
    except Exception:  # noqa: BLE001 -- a failed extra step costs only the introduction
        return []
    back = {shown: i + 1 for shown, i in enumerate(indices, start=1)}
    out: list[Sentence] = []
    for s in getattr(reply, "sentences", None) or []:
        cited = [back.get(k, 0) for k in s.claims]
        text = strip_residue(_FLAG_IN_TEXT.sub("", s.text))
        if not cited or 0 in cited or not re.search(r"\w", text):
            continue
        if not out and leans_back(text):
            continue
        out.append(Sentence(text=text, claims=sorted(set(cited)), new_paragraph=False))
    return out[:MAX_INTRO_SENTENCES]


STORY_WRITER_PROMPT = """Write the answer to the question from the numbered facts below.

Each fact was checked against the book it cites. The facts are listed in
story order: books whose order is known come in that order, then each
book's facts by chapter and place in the chapter. A fact's label shows where
it comes from. {order_note}
You may only say what the facts say. Never add a name, number, detail,
reason or event they do not state, including what you know about the story.
Every sentence lists the numbers of the facts it uses, in `claims`.

- Write in your own words. Paraphrase, combine and summarise freely, as long
  as nothing is added that the facts do not say. Do not copy a fact's
  wording when plainer words say the same.
- Never put fact numbers, chapter numbers, book titles in brackets, or any
  citation inside the sentence text. Citations go only in `claims`.
- Use every fact, unless it only repeats another fact.
- Every part that has facts must be answered. With several parts, cover
  them in order, and never skip a part's facts to focus on another part.
- For a broad question, you may open with one sentence that answers the
  whole question in brief. It lists the numbers of every fact it
  summarises, and the sentences after it give the detail. Never say more
  than the facts do: no "always" or "every" unless the facts say so.
- When the question is about change, sequence, development, cause over time
  or connections across books, tell the answer as a narrative in story
  order, with order words ("at first", "earlier", "later", "by the end",
  "in the next book"). Otherwise reply directly, in natural prose.
- An order word is allowed only where the labels show that order: the
  later fact comes later in the list, in a later chapter or a later book.
  Never use an order word between facts from books whose order is unknown.
- Contrast and addition words ("also", "however", "although", "in
  contrast") add no fact and are fine. Say "meanwhile" or "at the same
  time" only when the facts themselves show the events were simultaneous.
- A word that states a cause or a consequence ("because", "so", "which led
  to", "as a result", "in order to") still needs a fact that states that
  link. When no fact does, state the two things separately.
- If the facts do not answer a whole part of the question, put that part's
  number in `unanswered` and write no sentence for it.
- If the facts do not cover one aspect that the question asks about, inside
  a part they do answer, write no sentence for it. Name it in `gaps`
  instead: at most two short phrases, each under 15 words, with no numbers.
  Never name a gap that a fact answers.
- Do not state the same fact twice.
- Name a book, in plain words ("In <book title>, ..."), only when the
  facts come from more than one book.
- Keep each fact's certainty: if a fact says someone seemed, was suspected
  or claimed, say so too.
- When a fact's quote is a character speaking or narrating their own story
  (first person, "I" or "my", or quoted speech), the fact is that
  character's own account, not the narrator's: attribute it ("X says ...",
  "according to X ...") and never state it as plain fact.
- Vary how sentences begin. Once a person is named in a paragraph, use he,
  she or they where it is clear who is meant, instead of repeating the name.
- Each item in `sentences` is exactly one sentence; a paragraph is several
  items. Set new_paragraph as the field; never write it in the text.
{length}{readings}
Question: {question}
Parts:
{parts}
Facts:
{facts}
"""

# The readings rule, added to the story writer prompt only when READINGS is on.
_READINGS_RULE = """- Each sentence has a `kind`: "fact" (the default) or "reading". A fact says
  only what its cited facts say, as above. When the question is about a
  character, a relationship, change or development, motives or themes, you
  may add up to {max_readings} sentences of kind "reading". A reading
  interprets what the cited facts show taken together: what actions, choices
  and behaviour reveal, not only what is said outright. A reading must:
  - be worded visibly as a reading, with a word such as "suggests", "shows",
    "seems", "appears", "reflects" or "indicates";
  - list at least {min_claims} facts it rests on, in `claims`;
  - never introduce an event, name, number or detail that the facts do not
    contain;
  - never state the interpretation as plain fact.
  A reading is a single sentence. Every other sentence is a fact.
""".format(max_readings=MAX_READINGS, min_claims=MIN_READING_CLAIMS)

# FACT_FIDELITY: what a fact sentence may say, with one contrasting example from
# a made-up story; then where an interpretation may go, if anywhere.
FACT_RULE = """- A sentence of kind "fact" says only what its cited facts say. It adds no
  motive, intention, judgement or evaluation that those facts do not state:
  no "to protect her", "out of jealousy", "cruelly", "bravely" or "showing his
  cunning" unless a fact says so. For example, from the fact "Mara locked the
  lighthouse door and kept the key", write "Mara locked the lighthouse door
  and kept the key", not "Mara locked the door to keep her brother out" or
  "Mara jealously guarded the lighthouse".
"""
NO_READINGS_RULE = """- Every sentence of this answer is a fact. Leave out any interpretation of
  what the facts show.
"""
READING_HOME_RULE = """- An interpretation belongs only in a sentence of kind "reading" or
  "counter", worded as one, never in a sentence of kind "fact".
"""


# The repair round (COVERAGE): added after the facts of the story writer prompt,
# with the draft that passed the check and what it left out.
REPAIR_LEAD = "This is a revision. The earlier draft of the answer, each sentence with the facts it uses:"
REPAIR_RULE = """
{lead}
{draft}

Revise it:
{rules}- Leave every other sentence of the draft as it is, in its place, with its own
  facts in `claims`. Return the whole answer again, not only the changes.
"""
MISSING_RULE = """- These facts are not in the draft yet: {numbers}. Work each one into the
  paragraph where it belongs, in story order: into a sentence about the same
  moment where that reads naturally, or as a sentence of its own. List it in
  that sentence's `claims`. Add only what is new: say nothing the draft already
  says.
"""
# FACT_FIDELITY: a draft fact sentence the check found stating an interpretation.
REDUCE_RULE = """- Draft sentences {numbers} state an interpretation their facts do not
  contain: a motive, intention, judgement or evaluation. Rewrite each to say
  only what its facts say, with the same facts in `claims`.
"""
AS_READING_RULE = """  If that interpretation is worth keeping, you may also give it as a sentence
  of kind "reading", worded visibly as one, as the reading rules above allow.
"""
# ORPHAN_REPAIR: what was removed, a sentence that leaned on it, a lost opening.
REMOVED_RULE = """- These sentences of an earlier draft were removed because the facts do not
  support them; do not say again what made them fail:
{sentences}
"""
ORPHAN_RULE = """- Draft sentences {numbers} begin with a word ("he", "she", "it", "they",
  "this", "then" and the like) whose meaning was in a sentence that is gone,
  or that opens a paragraph. Rewrite each so it stands on its own: name the
  person, place or thing it is about, with the same facts in `claims`.
"""
# STORY_ORDER_PROSE: a draft sentence told after a sentence about a later event.
ORDER_RULE = """- Draft sentences {numbers} tell an event that happens earlier in the story
  than an event told before them in the same paragraph. Move each to its place
  in story order, the order the facts are listed in, with the same facts in
  `claims`, and reword it or its neighbours only as far as needed for every
  sentence to say clearly who it is about. Change nothing else.
"""
INTRO_RULE = """- The draft's opening sentence was removed. Write a new first sentence that
  introduces the subject by name: who, what or where it is and where it stands
  in the story. Build it only from the facts listed above, and list every fact
  it draws on in `claims`. Never begin with "The facts show" or any remark
  about the facts.
"""


@dataclass(frozen=True)
class Repair:
    """What the writer is asked to fix in its one repair round: the `draft`
    sentences that passed the check (claims in the claims' own numbering) and
    the `missing` claims (1-based) no shown sentence cites."""

    draft: tuple = ()
    missing: tuple[int, ...] = ()
    # FACT_FIDELITY: draft sentences (1-based) to reduce to their facts' wording,
    # and whether the writer may keep the interpretation as a reading instead.
    reduce: tuple[int, ...] = ()
    as_reading: bool = False
    # ORPHAN_REPAIR: draft sentences (1-based) that lean on a removed sentence,
    # whether the opening was removed and a new one is wanted, and the
    # sentences the check removed, each with its reason.
    orphans: tuple[int, ...] = ()
    intro: bool = False
    removed: tuple[tuple[str, str], ...] = ()
    # STORY_ORDER_PROSE: draft sentences (1-based) told after a later event.
    order: tuple[int, ...] = ()


def repair_block(repair: Repair, shown_number: dict[int, int]) -> str:
    """The repair round's text. `shown_number`: a claim's own number -> its
    number in the prompt's story-ordered list."""
    def nums(ks) -> str:
        return ", ".join(str(shown_number.get(k, k)) for k in ks)
    lines = []
    for i, s in enumerate(repair.draft, start=1):
        start = "(new paragraph) " if s.new_paragraph and i > 1 else ""
        kind = getattr(s, "kind", "fact")
        label = f" [{kind}]" if kind != "fact" else ""
        lines.append(f"  {i}. {start}{s.text.strip()}{label} (facts {nums(s.claims)})")
    rules = ""
    if repair.missing:
        rules += MISSING_RULE.format(numbers=nums(sorted(repair.missing, key=lambda k: shown_number.get(k, k))))
    if repair.reduce:
        rules += REDUCE_RULE.format(numbers=", ".join(str(i) for i in repair.reduce))
        if repair.as_reading:
            rules += AS_READING_RULE
    if repair.removed:
        rules += REMOVED_RULE.format(sentences="\n".join(
            f"  - {text.strip()}" + (f" ({reason.strip()})" if reason.strip() else "")
            for text, reason in repair.removed))
    if repair.orphans:
        rules += ORPHAN_RULE.format(numbers=", ".join(str(i) for i in repair.orphans))
    if repair.intro:
        rules += INTRO_RULE
    if repair.order:
        rules += ORDER_RULE.format(numbers=", ".join(str(i) for i in repair.order))
    return REPAIR_RULE.format(lead=REPAIR_LEAD, draft="\n".join(lines) or "  (no sentence passed)",
                              rules=rules)


def _title(book_id: str, book_titles: dict[str, str] | None) -> str:
    return (book_titles or {}).get(book_id) or book_id


def book_infos(book_titles: dict[str, str] | None,
               books: dict[str, BookInfo] | None) -> dict[str, BookInfo]:
    """Every known book: the rows where there are any, a title-only entry
    (no story position) for a book known only by title."""
    merged = {k: BookInfo(title=v) for k, v in (book_titles or {}).items()}
    merged.update(books or {})
    return merged


def story_plan(claims: Sequence[Claim], passages: Iterable[Passage],
               book_titles: dict[str, str] | None, books: dict[str, BookInfo] | None,
               groups: Sequence[Sequence[int]] | None = None):
    """(claims' indices in story order, each claim's position or None, the
    unknown-order line). Claims are ordered by their passage's position; one
    whose passage is not among `passages` goes last, in its given order.

    With `groups` (lists of claim indices, 0-based) the claims are listed group
    by group, each in story order: a claim goes in the first group that has it,
    and any in no group come last."""
    by_number = {p.n: p for p in passages}
    cited = [by_number[n] for n in dict.fromkeys(c.passage for c in claims) if n in by_number]
    order = order_passages(cited, book_infos(book_titles, books))
    rank = {pos.n: i for i, pos in enumerate(order.ordered)}
    indices = sorted(range(len(claims)), key=lambda i: (rank.get(claims[i].passage, len(rank)), i))
    if groups:
        placed: list[int] = []
        for group in groups:
            members = set(group)
            placed += [i for i in indices if i in members and i not in placed]
        indices = placed + [i for i in indices if i not in placed]
    return indices, [order.positions.get(c.passage) for c in claims], order.note()


def part_texts(question: str, sub_questions: Sequence[str]) -> list[str]:
    """The question's parts; a question with none listed is its own part 1."""
    return list(sub_questions) or [question]


def writer_prompt(question: str, sub_questions: Sequence[str], claims: Sequence[Claim],
                  passages: Iterable[Passage], book_titles: dict[str, str] | None,
                  books: dict[str, BookInfo] | None = None,
                  shape: "interpret.Shape | None" = None,
                  length: str | None = None, covered: Sequence[str] = (),
                  avoid: Sequence[str] = (), repair: Repair | None = None) -> str:
    """`repair`: the repair round (COVERAGE, story prompt only): the draft and
    what it left out, added after the facts (`repair_block`).
    `avoid`: sentences an earlier draft wrote that the check rejected (AVOID_RULE).
    `covered`: the headings of the sections written before this one (a lens
    section's writer), listed so it does not re-explain them (COVERED_RULE).
    `shape`: the interpretive answer's shape (interpret.py), only with
    STORY_ORDER. The facts are then listed under an "Evidence for:" heading per
    lens, and the shape's rule and the viewpoint replace the readings rule.
    `length` ("section", "short", "lens", "recap" or "recap_short", only with STORY_ORDER): the part of a
    deep answer this writes, which sizes its prose (LENGTH_RULES)."""
    passages = list(passages)
    parts = "\n".join(f"{i}. {s}" for i, s in enumerate(part_texts(question, sub_questions), start=1))
    if STORY_ORDER:
        groups = shape.groups() if shape is not None else []
        indices, positions, note = story_plan(claims, passages, book_titles, books,
                                              [members for _, members in groups] or None)
        heading = {k: question_of for question_of, members in reversed(groups) for k in members}
        lines, last = [], None
        for shown, i in enumerate(indices, start=1):
            if heading and heading.get(i) != last and i in heading:
                last = heading[i]
                lines.append(f"Evidence for: {last}")
            where = f" ({positions[i].label()})" if positions[i] else ""
            lines.append(f"{shown}. {claims[i].text.strip()}{where}\n   quote: {claims[i].quote.strip()}")
        if shape is not None:
            parts = "\n".join(interpret.part_labels(shape))
            rules = interpret.writer_rule(shape)
        else:  # a deep answer's section or short answer states facts
            rules = (_READINGS_RULE if readings_on() and length is None and not fidelity_on()
                     else "")
        if fidelity_on():
            rules += FACT_RULE + (READING_HOME_RULE if shape is not None and shape.interpretive
                                  else NO_READINGS_RULE)
        if reader_prose_on():
            rules += reader_rule(length)
        if story_order_prose_on(length, shape):
            rules += EVENT_ORDER_RULE
        if attribution_on():
            rules += ATTRIBUTION_RULE
        before = (COVERED_RULE.format(headings="\n".join(f"  - {h}" for h in covered))
                  if covered else "")
        after = (AVOID_RULE.format(sentences="\n".join(f"  - {t}" for t in avoid))
                 if avoid else "")
        prompt = STORY_WRITER_PROMPT.format(question=question, parts=parts, facts="\n".join(lines),
                                            order_note=note, readings=rules,
                                            length=length_rule(length) + before + after)
        if repair is not None:
            prompt += repair_block(repair, {i + 1: shown for shown, i in enumerate(indices, start=1)})
        return prompt
    by_number = {p.n: p for p in passages}
    lines = []
    for number, claim in enumerate(claims, start=1):
        p = by_number.get(claim.passage)
        where = (f" ({_title(p.book_id, book_titles)}"
                 f"{chapter_words(books, p.book_id, p.chapter_seq)})" if p else "")
        lines.append(f"{number}. {claim.text.strip()}{where}\n   quote: {claim.quote.strip()}")
    return WRITER_PROMPT.format(question=question, parts=parts, facts="\n".join(lines))


def _kind(sentence, shape: "interpret.Shape | None" = None) -> str:
    """"reading" (a stray "judgement" is one: it folded into reading), or
    "counter" when the answer has an interpretive part, only when the writer
    said so; anything else is a fact. "limit" is never the writer's."""
    kind = str(getattr(sentence, "kind", "")).strip().lower()
    if kind in ("reading", "judgement"):
        return "reading"
    if kind in ("counter", "summary") and shape is not None and shape.interpretive:
        return kind
    return "fact"


async def write_answer(question: str, sub_questions: Sequence[str], claims: Sequence[Claim],
                       passages: Iterable[Passage], generate: Generate, *,
                       book_titles: dict[str, str] | None = None,
                       books: dict[str, BookInfo] | None = None,
                       shape: "interpret.Shape | None" = None,
                       length: str | None = None, covered: Sequence[str] = (),
                       avoid: Sequence[str] = (), repair: Repair | None = None) -> Prose | None:
    """The writer's prose, or None on any failure: a failed extra step must
    never cost the user the checked claims (they are the fallback).

    With STORY_ORDER the facts reach the writer in story order, so the
    numbers it cites are positions in that list; they are converted back to
    the claims' own numbers here, before anything else sees them. A number
    outside the list becomes 0, which `verify_prose` drops with its
    sentence, as it drops any out-of-range citation."""
    passages = list(passages)
    # A deep answer's section (`length`) states facts only: no readings rule, no
    # kinds in the reply, and a stray reading is dropped, not relabelled. Its short
    # answer may carry a reading when it is given a shape (interpret.py).
    part = length is not None
    # FACT_FIDELITY: an answer with no interpretive part has no readings, so its
    # sentences carry no kind.
    kinds = (readings_on() and not part and not fidelity_on()) or shape is not None
    try:
        reply = await generate(
            writer_prompt(question, sub_questions, claims, passages, book_titles, books, shape,
                          length, covered, avoid, repair),
            (Prose if kinds else _StoryProse) if STORY_ORDER else _PlainProse)
    except Exception:  # noqa: BLE001 -- see the docstring
        return None
    if not (isinstance(reply, _PlainProse) and reply.sentences):
        return None
    back = None
    if STORY_ORDER:
        groups = shape.groups() if shape is not None else []
        indices = story_plan(claims, passages, book_titles, books,
                             [members for _, members in groups] or None)[0]
        back = {shown: i + 1 for shown, i in enumerate(indices, start=1)}
    # Every sentence leaves here as a `Sentence` with a kind; a reply asked
    # for without readings (or a model that gave none) is all facts.
    sentences = [
        Sentence(text=s.text, new_paragraph=s.new_paragraph,
                 claims=[back.get(k, 0) for k in s.claims] if back else list(s.claims),
                 kind=_kind(s, shape) if kinds else "fact")
        for s in reply.sentences
        if not (part and shape is None and str(getattr(s, "kind", "fact")).strip().lower() != "fact")]
    if not sentences:
        return None
    return Prose(sentences=sentences, unanswered=reply.unanswered, gaps=getattr(reply, "gaps", []))


_REST = r"[^\s,()\[\]]*"
# a title-like lead: capitalised words, with small connectors between them
_CAP = rf"[A-Z]{_REST}"
_TITLE = rf"{_CAP}(?:\s+(?:(?:of|the|and|in|a|an|to|for|at|on)|{_CAP}))*"
_NUMS = r"\d+(?:\s*(?:,|and|&|-|\u2013)\s*\d+)*"
_RESIDUE_PAREN = re.compile(rf"\(\s*(?:{_TITLE}\s*,\s*)?(?:(?:chapters?|ch\.?)\s*)?{_NUMS}\s*\)")
_RESIDUE_BRACKET = re.compile(r"\[\s*\d+(?:\s*,\s*\d+)*\s*\]")
_YEAR = re.compile(r"\(\s*\d{4}\s*\)")


def strip_residue(text: str) -> str:
    """Remove citation residue the writer copied into a sentence: "(Book, 1,
    2)", "(1, 2)", "(chapter 3)", "[3]". A parenthetical with ordinary words,
    or a lone four-digit year, is kept."""
    text = _RESIDUE_PAREN.sub(lambda m: m.group(0) if _YEAR.fullmatch(m.group(0)) else "", text)
    text = _RESIDUE_BRACKET.sub("", text)
    text = re.sub(r"\s{2,}", " ", text)
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    return text.strip()


_FLAG_IN_TEXT = re.compile(r"^\s*new_paragraph\s*:\s*", re.I)
# Where a sentence ends (lore/query/sentences.py): never after "Mr.", "M." or an initial.
_SENTENCE_END = SENTENCE_END


_STOP = frozenset("""a an the and or but of to in on at by for with from as is was were be been
his her their its he she they it him them that this which who whom what not no
had has have did do does would could should said says so than then there""".split())


def _content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 2 and w not in _STOP}


def _claims_used(piece: str, cited: list[int], claim_texts: Sequence[str]) -> list[int]:
    """The cited claims a split-off sentence actually draws on: those sharing
    at least half as many content words with it as the best match. Sharing
    none with any keeps them all -- the check then judges it against all."""
    words = _content_words(piece)
    scores = {k: len(words & _content_words(claim_texts[k - 1])) for k in cited}
    best = max(scores.values(), default=0)
    return [k for k in cited if scores[k] * 2 >= best and scores[k] > 0] if best else list(cited)


def split_items(prose: Prose, claim_texts: Sequence[str] | None = None) -> list[Sentence]:
    """One sentence per item. Measured 2026-10-28: asked for long answers,
    the writer packed a whole paragraph into one item, so one unsupported
    clause sank the paragraph. Each piece cites the item's claims, so the
    check judges it against exactly the facts the item rested on. A
    `new_paragraph:` the writer typed into the text becomes the flag."""
    out = []
    for item in prose.sentences:
        text, flag = item.text, item.new_paragraph
        if _FLAG_IN_TEXT.match(text):
            text, flag = _FLAG_IN_TEXT.sub("", text), True
        pieces = [p.strip() for p in _SENTENCE_END.split(text.strip()) if p.strip()]
        if (readings_on() or interpret.active()) and getattr(item, "kind", "fact") == "reading":
            # Never split a reading: its pieces would lose the hedge and the
            # citations that make it one. `limit_readings` drops one that is
            # more than a single sentence.
            out.append(item.model_copy(update={"text": text.strip(), "new_paragraph": flag}))
            continue
        narrow = claim_texts is not None and len(pieces) > 1 and all(
            1 <= k <= len(claim_texts) for k in item.claims)
        for i, piece in enumerate(pieces):
            claims = _claims_used(piece, item.claims, claim_texts) if narrow else item.claims
            out.append(item.model_copy(update={"text": piece, "claims": claims,
                                               "new_paragraph": flag and i == 0}))
    return out


def verify_prose(prose: Prose, n_claims: int,
                 claim_texts: Sequence[str] | None = None,
                 shape: "interpret.Shape | None" = None) -> list[Sentence]:
    """Sentences (one per item, see split_items) that cite at least one
    claim, all within 1..n_claims, with stray citation residue stripped from
    the text (a sentence left with no words is dropped). With the shape of an
    interpretive answer, its guards apply (interpret.limit_interpretive)."""
    out = []
    for s in split_items(prose, claim_texts):
        if not (s.claims and all(1 <= k <= n_claims for k in s.claims)):
            continue
        text = strip_residue(s.text)
        if re.search(r"\w", text):
            out.append(s.model_copy(update={"text": text}))
    if shape is not None and shape.interpretive:
        return interpret.limit_interpretive(out, shape)
    return limit_readings(out) if readings_on() else out


# A reading must be worded visibly as one. A small, general list of stems:
# "suggests", "shows", "seems", "appears", "reflects", "indicates", "implies",
# "reveals", "hints" -- as whole words, so "showroom" or "seemly" do not count.
_HEDGE = re.compile(r"\b(?:suggest|show|seem|appear|reflect|reveal|hint)(?:s|ed|ing|n)?\b"
                    r"|\bindicat(?:e|es|ed|ing)\b|\bimpl(?:y|ies|ied|ying)\b", re.I)


def limit_readings(sentences: Sequence[Sentence]) -> list[Sentence]:
    """The sentences with the readings that break a rule removed: one with no
    hedge word, one citing fewer than MIN_READING_CLAIMS distinct claims, one
    that is more than a single sentence, and any past the first MAX_READINGS.
    Facts are never touched. (An interpretive answer has its own guards:
    interpret.limit_interpretive.)"""
    out, kept = [], 0
    for s in sentences:
        if getattr(s, "kind", "fact") == "reading":
            single = len([p for p in _SENTENCE_END.split(s.text.strip()) if p.strip()]) == 1
            sound = (bool(_HEDGE.search(s.text))
                     and len(set(s.claims)) >= MIN_READING_CLAIMS and single)
            if not sound or kept >= MAX_READINGS:
                continue
            kept += 1
        out.append(s)
    return out


MAX_GAPS = 2
MAX_GAP_WORDS = 15


def clean_gaps(gaps: Iterable[str]) -> list[str]:
    """The writer's gaps as the answer may carry them: citations stripped,
    cut to MAX_GAP_WORDS words, no trailing punctuation, no empty or repeated
    phrase, at most MAX_GAPS of them."""
    out: list[str] = []
    for gap in gaps:
        words = strip_residue(str(gap)).split()
        text = " ".join(words[:MAX_GAP_WORDS]).strip().rstrip(".;:,!?").strip()
        if re.search(r"\w", text) and text.casefold() not in {g.casefold() for g in out}:
            out.append(text)
    return out[:MAX_GAPS]


def valid_unanswered(prose: Prose, n_parts: int) -> list[int]:
    """In-range, deduplicated part numbers, in the order given."""
    seen: list[int] = []
    for k in prose.unanswered:
        if 1 <= k <= n_parts and k not in seen:
            seen.append(k)
    return seen


def assemble(sentences: Sequence[Sentence], written: int, claim_ok: Sequence[bool],
             sentence_ok: Sequence[bool], passage_of: Sequence[int], *,
             lenient: bool = False) -> tuple[ProseSentence, ...] | None:
    """The prose to show, or None to fall back to the claim list.

    `lenient` (GENTLE_FALLBACK, after a failed repair round only): any number of
    rejected sentences may be removed, as long as half of what was written stands.

    `written`: how many sentences the writer produced (split_items), before
    verify_prose.
    `claim_ok`/`passage_of`: per claim given to the writer (1-based order).
    `sentence_ok`: per sentence in `sentences`.
    """
    if len(sentence_ok) != len(sentences) or len(claim_ok) != len(passage_of):
        return None
    survivors_index = {}
    for k, ok in enumerate(claim_ok, start=1):
        if ok:
            survivors_index[k] = len(survivors_index) + 1
    standing = [(s, ok) for s, ok in zip(sentences, sentence_ok)
                if all(k in survivors_index for k in s.claims)]
    # One unsupported sentence is removed; more falls back -- except that a
    # long answer may lose a quarter (amended 2026-10-28 to one in five, and
    # again to a quarter with the deep sections: two weak clauses in eight
    # sentences should not cost the prose; a deep section gets one rewrite
    # before it falls back, `synthesize._finish`).
    # Only facts count: a reading or counter-case is an optional extra, and one
    # the check rejects is simply dropped (2026-10-29).
    facts = [ok for s, ok in standing if getattr(s, "kind", "fact") == "fact"]
    if not lenient and sum(not ok for ok in facts) > max(1, len(facts) // 4):
        return None
    kept = [s for s, ok in standing if ok]
    if not kept or 2 * len(kept) < written:
        return None
    if all(getattr(s, "kind", "fact") != "fact" for s in kept):
        return None  # prose of interpretation alone: the facts are what it rests on
    return tuple(
        ProseSentence(text=s.text.strip(),
                      claims=tuple(survivors_index[k] for k in s.claims),
                      passages=tuple(sorted({passage_of[k - 1] for k in s.claims})),
                      new_paragraph=s.new_paragraph and i > 0, kind=getattr(s, "kind", "fact"))
        for i, s in enumerate(kept))


def coverage_gaps(prose: Sequence[ProseSentence], part_claims: Sequence[Sequence[int]]) -> list[int]:
    """0-based parts that have surviving claims but whose claims no prose
    sentence cites. `part_claims`: per part, its claims' survivor numbers
    (1-based, as in `ProseSentence.claims`)."""
    cited = {k for s in prose for k in s.claims}
    return [i for i, ks in enumerate(part_claims) if ks and not cited.intersection(ks)]


def cite_restated(sentences: Sequence[Sentence], claim_ok: Sequence[bool],
                  sentence_ok: Sequence[bool], restated: Sequence[int] | None) -> list[Sentence]:
    """COVERAGE: a kept claim that no passing sentence cites, but that the check
    says a passing fact sentence restates (`restated`, per claim: that
    sentence's 1-based number, or 0), is cited by that sentence: it says the
    claim already, so the claim is covered without being said twice."""
    out = list(sentences)
    if not restated or len(restated) != len(claim_ok) or len(sentence_ok) != len(out):
        return out
    passing = [ok and all(1 <= k <= len(claim_ok) and claim_ok[k - 1] for k in s.claims)
               for s, ok in zip(out, sentence_ok)]
    cited = {k for s, ok in zip(out, passing) if ok for k in s.claims}
    for k, at in enumerate(restated, start=1):
        if (claim_ok[k - 1] and k not in cited and 1 <= at <= len(out) and passing[at - 1]
                and getattr(out[at - 1], "kind", "fact") == "fact"):
            out[at - 1] = out[at - 1].model_copy(update={"claims": [*out[at - 1].claims, k]})
            cited.add(k)
    return out


def _as_sentence(text: str) -> str:
    text = " ".join(text.split())
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    return text if text[-1:] in ".!?\"'”’" else text + "."


def place_uncited(prose: Sequence[ProseSentence], claim_texts: Sequence[str],
                  claim_passages: Sequence[int],
                  same: Callable[[ProseSentence, int], bool] | None = None,
                  ) -> tuple[ProseSentence, ...]:
    """COVERAGE's last step: every claim (1-based, as in `ProseSentence.claims`)
    that no sentence cites is added as its own fact sentence, the claim's text
    with its citation, after the last fact sentence of the paragraph whose fact
    sentences cite its passage most often (the earliest such paragraph on a
    tie), or of the last paragraph when none does; a reading or counter-case
    stays after the facts it follows. Nothing else changes.

    `same(sentence, k)` (DEDUP_SENTENCES): whether a shown fact sentence, or one
    placed before, already says claim k. Such a claim is cited by the first
    sentence that says it instead of being said again."""
    out = list(prose)
    if not out:
        return ()
    cited = {k for s in out for k in s.claims}
    for k in range(1, len(claim_texts) + 1):
        if k in cited or not claim_texts[k - 1].strip():
            continue
        if same is not None:
            at = next((i for i, s in enumerate(out) if s.kind == "fact" and same(s, k)), None)
            if at is not None:
                s = out[at]
                out[at] = replace(s, claims=(*s.claims, k),
                                  passages=tuple(sorted({*s.passages, claim_passages[k - 1]})))
                cited.add(k)
                continue
        paragraphs: list[list[int]] = []
        for i, s in enumerate(out):
            if i == 0 or s.new_paragraph:
                paragraphs.append([i, i])
            else:
                paragraphs[-1][1] = i
        passage = claim_passages[k - 1]
        scores = [sum(passage in s.passages for s in out[a:b + 1] if s.kind == "fact")
                  for a, b in paragraphs]
        best = (max(range(len(paragraphs)), key=lambda j: (scores[j], -j)) if any(scores)
                else len(paragraphs) - 1)
        first, last = paragraphs[best]
        facts = [i for i in range(first, last + 1) if out[i].kind == "fact"]
        out.insert((facts[-1] if facts else last) + 1, ProseSentence(
            text=_as_sentence(claim_texts[k - 1]), claims=(k,), passages=(passage,)))
        cited.add(k)
    return tuple(out)


def coverage(prose: Sequence[ProseSentence], n_claims: int) -> float | None:
    """The share of the kept claims (1..n_claims) that the prose cites; None
    when there is no prose or no claim."""
    if not prose or n_claims <= 0:
        return None
    cited = {k for s in prose for k in s.claims if 1 <= k <= n_claims}
    return round(len(cited) / n_claims, 3)


def answer_coverage(answer) -> float | None:
    """`coverage` of an answer as shown: a prose answer's prose and short answer
    over its claims; a sectioned answer's prose sections over their own claims
    (a section shown as its claim list, the close and the short answer do not
    count). None for an answer with no prose."""
    style = getattr(answer, "answer_style", "claims")
    if style == "prose":
        return coverage((*answer.prose, *answer.short_answer), len(answer.claims))
    if style == "sectioned":
        own = cited = 0
        for x in answer.sections:
            if x.style != "prose" or x.kind != "section" or x.claims_end < x.claims_start or x.claims_start < 1:
                continue
            span = set(range(x.claims_start, x.claims_end + 1))
            own += len(span)
            cited += len(span & {k for s in x.prose for k in s.claims})
        return round(cited / own, 3) if own else None
    return None


def paragraphs_by_book(prose: Sequence[ProseSentence],
                       book_of: dict[int, str]) -> tuple[ProseSentence, ...]:
    """In an answer drawn from more than one book, paragraphs follow the
    books: a sentence whose passages are all in a different book from the
    previous sentence's opens a paragraph, and no other does. Measured
    2026-10-28: the writer's own new_paragraph landed mid-book. A one-book
    answer keeps the writer's paragraphs."""
    books = [frozenset(book_of.get(n, "") for n in s.passages) for s in prose]
    if len(set().union(*books)) < 2:
        return tuple(prose)
    return tuple(replace(s, new_paragraph=i > 0 and not (books[i] & books[i - 1]))
                 for i, s in enumerate(prose))


def compose_text(prose: Sequence[ProseSentence], unanswered: Sequence[str] = (),
                 gaps: Sequence[str] = ()) -> str:
    """The prose with its citations, then one closing line naming what the
    passages do not answer: whole parts first, then gaps within a part. A
    reading is just its sentence: its own wording ("suggests", "seems") is
    what marks it in plain text."""
    paragraphs: list[list[str]] = [[]]
    for s in prose:
        if s.new_paragraph and paragraphs[-1]:
            paragraphs.append([])
        # A sentence code wrote (kind "limit") cites nothing.
        cites = "".join(f"[{n}]" for n in s.passages)
        lead = f"{s.label}: " if s.label else ""
        paragraphs[-1].append(lead + s.text + (" " + cites if cites or s.kind != "limit" else ""))
    text = "\n\n".join(" ".join(p) for p in paragraphs)
    closing = [*unanswered, *(g for g in gaps if g not in unanswered)]
    if closing:
        text += f"\n\n{UNANSWERED_LEAD} " + "; ".join(closing)
    return text


SHORT_ANSWER_HEADING = "Short answer"


def compose_answer(short: Sequence[ProseSentence], prose: Sequence[ProseSentence],
                   unanswered: Sequence[str] = (), gaps: Sequence[str] = ()) -> str:
    """`compose_text` with an interpretive answer's short answer first, under its
    heading, one paragraph per interpretive part."""
    body = compose_text(prose, unanswered, gaps)
    if not short:
        return body
    lead = SHORT_ANSWER_HEADING + "\n" + compose_text(short)
    return lead + ("\n\n" + body if body else "")


CONTENTS_HEADING = "Contents"


def compose_sections(sections: Sequence, short: Sequence[ProseSentence] = ()) -> str:
    """A deep answer as text: the short answer under its heading, a numbered
    contents list, then each section under a markdown heading (`## heading`). A
    section is anything with `heading` and `text` (models.AnswerSection); the
    text of each is its own prose with its citations, or its claim list when the
    prose did not pass."""
    blocks = [SHORT_ANSWER_HEADING + "\n" + compose_text(short)] if short else []
    if len(sections) > 1:
        blocks.append(CONTENTS_HEADING + "\n" + "\n".join(
            f"{i}. {s.heading}" for i, s in enumerate(sections, start=1)))
    blocks += [f"## {s.heading}\n\n{s.text}" for s in sections]
    return "\n\n".join(blocks)
