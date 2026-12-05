"""Who a subject is, as far as the reader has read: their names, the threads
bound up with their story, and where each thread leads.

One module for every consumer that tells a subject's story: the story map's
answers (storymap.py) and, next, the codex profiles. Given a subject (an
entity id) and what the reader may see (a visibility predicate's `books`:
None, whole books, or a reading position's VisibleBooks), it gives:

- `known_names`: the subject's names and aliases the reader has met, each with
  the passages (chunk ids, in story order) that name the subject so. A name no
  visible passage gives is left out: it would be a spoiler.
- `ties`: the people and things the graph ties to the subject (kinship and
  marriage first, then love, harm, possession, a change of identity or a
  thing hidden), and the kin of the closest of them (a lover's or a spouse's
  child is the subject's thread too), from relationships the reader has
  reached; with the passages those ties are stated in.
- `tied_beats`: the story beats about those ties, also beats that never name
  the subject (a scene where they are only "the stranger", or absent).
- `same_event`: where each of the subject's names begins (`name_origins`), the
  scenes elsewhere in the story that tell the same event: they share its rare
  words (the place, the thing, what is done), never naming the subject. One
  scene may give the birth, another who the child's parents were, and the
  chain then has a passage for every link.
- Threads and chains: a thread is one thing bound up with the subject's story
  (a child, a secret, a wrong done, a lost thing, a former name, a victim) with
  every beat about it; its chain follows it to what it became ("whose child,
  found by whom, raised as whom, who it appears to be now"). A model names
  them from the beats: the story map asks for them in its selection
  (THREADS_FIELD, MapThread), and any other consumer can ask with
  `threads_prompt` and the `ThreadsReply` schema; `parse_threads` turns either
  reply into Threads over known beats.

Nothing here knows any library, book or question, and nothing reaches past
what the reader may see.
"""
from __future__ import annotations

import logging
import math
import re
import sqlite3
import statistics
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Mapping, Sequence

from pydantic import BaseModel

from lore.beats.store import Beat
from lore.query import visible as visible_module
from lore.resolve.predicates import KINSHIP, shown_predicate

log = logging.getLogger(__name__)

# The ties shown: at most TIE_ENTITIES, then TIE_KIN kin of the closest ones.
TIE_ENTITIES = 6
TIE_KIN = 3
# Passages kept per known name, and threads kept per reply.
NAME_PASSAGES = 3
MAX_THREADS = 4

# A tie by kinship or marriage weighs most; by love, harm, possession, a change
# of identity or something hidden, next; anything else (met, spoke with, was in)
# not at all. Words of the relation, matched on a predicate's own words, so
# IS_FATHER_OF and FOSTER_MOTHER_OF count and PRISONER_OF does not.
_KIN = re.compile(
    r"(?:^|_)(?:GRAND|STEP|FOSTER_|HALF_)?(?:CHILD|CHILDREN|PARENTS?|FATHER(?:S|ED)?"
    r"|MOTHER(?:S|ED)?|SONS?|DAUGHTERS?|MARRI(?:ED|ES|AGE)|MARRY|SPOUSES?|WIFE|HUSBAND"
    r"|SIBLINGS?|BROTHERS?|SISTERS?|BETROTHED|LOVERS?|MISTRESS|ADOPT(?:S|ED)?|GUARDIAN"
    r"|NEPHEW|NIECE|UNCLE|AUNT|HEIR|GRANDSON|GRANDDAUGHTER|GRANDCHILD)(?:_|$)")
_BOUND = re.compile(
    r"(?:^|_)(?:LOVES?|KILLS?|KILLED|MURDER\w*|POISON\w*|ABANDON\w*|BUR(?:Y|IES|IED)"
    r"|BETRAY\w*|RESCUE\w*|SAVE[SD]?|STOLE|STEALS?|HID|HIDES?|CONCEAL\w*|DISGUIS\w*"
    r"|IMPERSONAT\w*|POSSESS\w*|OWNS?|BECOMES?|BECAME|IDENTIFIED_AS|SEDUC\w*)(?:_|$)")
KIN_WEIGHT, BOUND_WEIGHT = 3, 2


def tie_weight(predicate: str, raw: str, subject_kind: str | None = None,
               object_kind: str | None = None) -> int:
    """How strongly one relationship ties two entities, read with the graph's kind
    rules (shown_predicate: kinship only between two people, and so on): kinship
    first (PARENT_OF, CHILD_OF, SIBLING_OF, SPOUSE_OF, or a kin verb those do
    not spell, _KIN), then the binding verbs (_BOUND)."""
    shown = shown_predicate(predicate, raw, subject_kind, object_kind)
    if shown is None:
        return 0
    if shown in KINSHIP:
        return KIN_WEIGHT
    words = re.sub(r"[^A-Z_]", "_", f"{shown} {raw or ''}".upper())
    spelled_kin = shown_predicate(predicate, raw, None, None) in KINSHIP
    if not spelled_kin and _KIN.search(words) and shown != "MEMBER_OF":
        return KIN_WEIGHT
    return BOUND_WEIGHT if _BOUND.search(words) and not spelled_kin else 0


# --- the subject's names ---------------------------------------------------------------------

@dataclass(frozen=True)
class NameLink:
    """One name the reader has met for the subject, and the passages (chunk ids,
    story order) that name the subject so."""
    name: str
    passages: tuple[str, ...]


def subject_ids(kuzu, subject_id: str) -> list[str]:
    """The subject and the alias stubs the graph folds into it (ALIAS_OF)."""
    try:
        aliases = [r[0] for r in kuzu.execute(
            "MATCH (a:Entity)-[:ALIAS_OF]->(c:Entity) WHERE c.id = $id RETURN a.id",
            {"id": subject_id})]
    except Exception:  # noqa: BLE001 -- a graph without alias edges has no aliases
        aliases = []
    return [subject_id, *aliases]


def _said(name: str) -> re.Pattern:
    return re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.I)


def reader_names(conn: sqlite3.Connection, kuzu, subject_id: str, books,
                 seed: Sequence[str] = (), seed_passages: Sequence[str] = (),
                 ) -> tuple[list[NameLink], set[str]]:
    """The subject's names as the reader knows them, and the passages (chunk ids)
    where the reader meets the subject by one of them.

    The graph folds every name a character goes by into one entity, from the
    whole book, so its aliases (and the passages it says mention the subject)
    may hold a name the reader cannot yet link to the subject. A name is known
    here only through the text read: `seed` (the names the reader uses: the
    question's; else the entity's own name), then each name that a visible
    passage gives together with a name already known, and so on. Each name comes
    with up to NAME_PASSAGES passages, the one that linked it first. Given
    `seed_passages` instead (the passages that state a tie to the subject), the
    seed is the subject's names those passages use, and with none, no name."""
    ids = subject_ids(kuzu, subject_id)
    try:
        rows = sorted(kuzu.execute(
            "MATCH (e:Entity) WHERE e.id IN $ids RETURN e.id, e.name, e.aliases", {"ids": ids}),
            key=lambda r: r[0] != subject_id)  # the subject's own name first
        names: list[str] = []
        for _, name, aliases in rows:
            names += [name, *(aliases or [])]
        chunks = [(c, b, int(ch)) for c, b, ch in kuzu.execute(
            "MATCH (c:Chunk)-[:MENTIONS]->(e:Entity) WHERE e.id IN $ids "
            "RETURN DISTINCT c.id, c.book_id, c.chapter_seq", {"ids": ids})
            if visible_module.sees(books, b, int(ch))]
    except Exception:  # noqa: BLE001 -- a graph without these tables knows no names
        log.exception("the subject's names could not be read")
        return [], set()
    chunks.sort(key=lambda c: (c[1], c[2], c[0]))
    text = _texts(conn, [c for c, _, _ in chunks])
    candidates = list(dict.fromkeys(n.strip() for n in names if n and n.strip()))
    pattern = {n: _said(n) for n in candidates}
    said = {c: {n for n in candidates if pattern[n].search(text.get(c, ""))}
            for c, _, _ in chunks}
    if seed_passages:
        given = " ".join(_texts(conn, list(seed_passages)).values())
        known = [n for n in candidates if pattern[n].search(given)]
    else:
        seeds = {x.casefold() for x in seed if x and x.strip()}
        known = [n for n in candidates if n.casefold() in seeds] or candidates[:1]
    linked: dict[str, str] = {}
    grown = True
    while grown:
        grown = False
        for c, _, _ in chunks:
            if said[c] & set(known):
                for n in candidates:
                    if n in said[c] and n not in known:
                        known.append(n)
                        linked[n] = c
                        grown = True
    out = []
    for name in known:
        found = tuple(dict.fromkeys(
            [*([linked[name]] if name in linked else []),
             *(c for c, _, _ in chunks if name in said[c])]))[:NAME_PASSAGES]
        if found:
            out.append(NameLink(name, found))
    met = {c for c, _, _ in chunks if said[c] & set(known)}
    return out, met


def known_names(conn: sqlite3.Connection, kuzu, subject_id: str, books,
                seed: Sequence[str] = ()) -> list[NameLink]:
    """The subject's names the reader knows (reader_names), each with passages."""
    return reader_names(conn, kuzu, subject_id, books, seed)[0]


def _texts(conn: sqlite3.Connection, ids: Sequence[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    ids = list(dict.fromkeys(ids))
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        out.update(conn.execute(f"SELECT id, text FROM chunks WHERE id IN"
                                f" ({','.join('?' * len(batch))})", batch).fetchall())
    return out


# --- the subject's ties -----------------------------------------------------------------------

def _edges_of(kuzu, ids: Sequence[str], books) -> list[tuple[str, str, int, str]]:
    """(this id, other id, weight, chunk id) for each relationship of `ids` the
    reader has reached."""
    if not ids:
        return []
    mine = set(ids)
    out = []
    for a, b, predicate, raw, book, chapter, chunk, a_kind, b_kind in kuzu.execute(
            "MATCH (a:Entity)-[r:REL]->(b:Entity) WHERE a.id IN $ids OR b.id IN $ids "
            "RETURN a.id, b.id, r.predicate, r.predicate_raw, r.book_id, r.chapter_seq, "
            "r.chunk_id, a.kind, b.kind", {"ids": list(ids)}):
        if not visible_module.sees(books, book, int(chapter)):
            continue
        this, other = (a, b) if a in mine else (b, a)
        if other not in mine:
            out.append((this, other, tie_weight(predicate, raw, a_kind, b_kind), chunk))
    return out


def ties(kuzu, subject_id: str, books,
         about: set[str] | None = None) -> tuple[list[str], set[str]]:
    """`_ties` without each tie's own passages."""
    tied, chunks, _ = _ties(kuzu, subject_id, books, about)
    return tied, chunks


def _ties(kuzu, subject_id: str, books, about: set[str] | None = None,
          ) -> tuple[list[str], set[str], dict[str, set[str]]]:
    """The entities the graph ties to the subject (or an alias of it), strongest
    first: up to TIE_ENTITIES by kinship, love, harm, possession or identity,
    then up to TIE_KIN kin of the subject's kin and lovers; and the passages
    (chunk ids) those ties are stated in. Only relationships the reader has
    reached count, so nothing here points past the reading position; and, given
    `about` (the passages where the reader meets the subject by a name they know
    it by: reader_names), only the subject's own relationships stated in one.
    And, for each tied entity, the passages its tie is stated in."""
    stated: dict[str, set[str]] = {}
    try:
        subject = subject_ids(kuzu, subject_id)
        weight: dict[str, int] = {}
        close: set[str] = set()
        chunks: set[str] = set()
        for _, other, w, chunk in _edges_of(kuzu, subject, books):
            if w and (about is None or chunk in about):
                weight[other] = weight.get(other, 0) + w
                chunks.add(chunk)
                stated.setdefault(other, set()).add(chunk)
                if w == KIN_WEIGHT:
                    close.add(other)
        first = sorted(weight, key=lambda e: (-weight[e], e))[:TIE_ENTITIES]
        kin: dict[str, int] = {}
        for _, other, w, chunk in _edges_of(kuzu, sorted(close & set(first)), books):
            if w == KIN_WEIGHT and other not in subject and other not in first:
                kin[other] = kin.get(other, 0) + w
                chunks.add(chunk)
                stated.setdefault(other, set()).add(chunk)
        second = sorted(kin, key=lambda e: (-kin[e], e))[:TIE_KIN]
    except Exception:  # noqa: BLE001 -- a graph without these tables has no ties to show
        log.exception("the subject's ties could not be read")
        return [], set(), {}
    tied = [*first, *second]
    return tied, chunks, {t: stated.get(t, set()) for t in tied}


def _name_words(names: Sequence[str]) -> set[str]:
    from lore.query.deep import _name_words as words
    return set().union(*(words(n) for n in names)) if names else set()


def tied_beats(beats: Sequence[Beat], subject_id: str, tied: Sequence[str],
               chunks: set[str], known_as: Sequence[str] = (),
               tied_as: Mapping[str, Sequence[str]] | None = None,
               ) -> tuple[list[Beat], list[str]]:
    """The beats (of `beats`, which the reader may see) about the tied entities:
    linked to one, naming one by a name the beats give it, or in a passage that
    states a tie; those not naming the subject first, each part in story order.
    And the tied entities' names as the beats give them (as the reader met them).
    Given `known_as` (the subject's names the reader knows), a beat the graph puts
    the subject in is the subject's only when it uses one of them; given
    `tied_as` (each tied entity's names the reader knows), likewise a beat is a
    tied entity's only when it uses one of its, and those are the names given."""
    tied = [t for t in tied if t != subject_id]
    if tied_as is None:
        names = list(dict.fromkeys(
            name for b in beats for name, e in zip(b.entities, b.entity_ids)
            if e in tied and name))
    else:
        names = list(dict.fromkeys(n for t in tied for n in tied_as.get(t, ()) if n))
    their = {t: [_said(n) for n in tied_as.get(t, ()) if n and n.strip()]
             for t in tied} if tied_as is not None else None
    words = _name_words(names)
    ids_tied = set(tied)
    known = [_said(n) for n in known_as if n and n.strip()]
    hits, others = [], []
    for beat in beats:
        ids = set(beat.entity_ids)
        blob = f"{beat.text} {' '.join(beat.entities)}"
        said = set(re.findall(r"\w+", blob.casefold()))
        mine = subject_id in ids and (not known or any(p.search(blob) for p in known))
        theirs = ids & ids_tied if their is None else {
            t for t in ids & ids_tied if any(p.search(blob) for p in their[t])}
        if theirs or said & words or beat.chunk_id in chunks:
            (others if mine else hits).append(beat)
    return hits + others, names


# --- the whole picture ------------------------------------------------------------------------

@dataclass(frozen=True)
class Identity:
    """What identity_of found: the subject's names the reader has met, the tied
    entities (strongest first) and the passages their ties are stated in."""
    subject_id: str
    names: tuple[NameLink, ...] = ()
    tied: tuple[str, ...] = ()
    tie_passages: frozenset[str] = frozenset()
    # Each tied entity's names the reader knows (reader_names, seeded by the
    # passages that state its tie), in `tied` order.
    tie_names: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # The passages where the reader meets the subject by a name they know.
    met: frozenset[str] = frozenset()


def identity_of(conn: sqlite3.Connection, kuzu, subject_id: str, books,
                seed: Sequence[str] = ()) -> Identity:
    """The subject's known names and ties, within what the reader may see and
    as the text read links them (reader_names: `seed` is the names the reader
    uses for the subject, such as the question's)."""
    names, about = reader_names(conn, kuzu, subject_id, books, seed)
    tied, chunks, stated = _ties(kuzu, subject_id, books, about=about)
    tie_names = tuple(
        (t, tuple(n.name for n in reader_names(conn, kuzu, t, books,
                                               seed_passages=sorted(stated[t]))[0]))
        for t in tied)
    return Identity(subject_id, tuple(names), tuple(tied), frozenset(chunks), tie_names,
                    frozenset(about))


# --- the same event told elsewhere ------------------------------------------------------------

# A passage's scene: it and EVENT_WINDOW passages either side in its chapter. A
# word is rare when at most EVENT_RARE of the visible passages use it. A scene
# tells the same event as an origin's when the rare words they share put it
# EVENT_Z standard deviations above the other scenes, more than EVENT_GAP
# chapters away (nearer, it is the same telling going on), in a passage that does
# not name the subject. At most EVENT_SCENES scenes, the closest first.
EVENT_WINDOW = 3
EVENT_RARE = 0.05
EVENT_Z = 5.0
EVENT_GAP = 3
EVENT_SCENES = 4
_WORD = re.compile(r"[^\W\d_]{3,}")


def _place(chunk_id: str) -> tuple[str, int]:
    head, _, seq = str(chunk_id).rpartition(":")
    return head, int(seq) if seq.isdigit() else 0


def _scene(chunk_id: str, present: Mapping[str, object], width: int = EVENT_WINDOW) -> list[str]:
    head, n = _place(chunk_id)
    return [c for c in (f"{head}:{i}" for i in range(max(0, n - width), n + width + 1))
            if c in present]


def _where(conn: sqlite3.Connection, ids: Sequence[str]) -> dict[str, tuple[str, int, int]]:
    """Each passage's (book, chapter, place in the chapter)."""
    out: dict[str, tuple[str, int, int]] = {}
    ids = list(dict.fromkeys(ids))
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        for c, book, ch in conn.execute(
                f"SELECT id, book_id, chapter_seq FROM chunks WHERE id IN"
                f" ({','.join('?' * len(batch))})", batch):
            out[c] = (book, int(ch), _place(c)[1])
    return out


def name_origins(conn: sqlite3.Connection, names: Sequence[NameLink]) -> list[str]:
    """Where each of the subject's names begins: the earliest of its passages,
    one per passage, in story order."""
    where = _where(conn, [c for n in names for c in n.passages])
    firsts = {min((c for c in n.passages if c in where), key=where.__getitem__)
              for n in names if any(c in where for c in n.passages)}
    return sorted(firsts, key=where.__getitem__)


def same_event(conn: sqlite3.Connection, origins: Sequence[str], books,
               met: frozenset[str] | set[str] = frozenset(),
               ) -> list[tuple[tuple[str, ...], tuple[str, ...]]]:
    """For the passages where the subject's names begin (`origins`), the scenes
    elsewhere in the story the reader has read that tell the same event: each as
    (the origin's scene, the other scene), passage ids in story order, the
    closest pair first. A scene is matched by the rare words it shares with the
    origin's (tf-idf over the visible passages of the origin's book), never one
    with a passage that names the subject (`met`): the reader already links it."""
    out: list[tuple[float, tuple[str, ...], tuple[str, ...]]] = []
    by_book: dict[str, list[str]] = {}
    for o, (book, _, _) in sorted(_where(conn, origins).items(), key=lambda kv: kv[1]):
        by_book.setdefault(book, []).append(o)
    for book, mine in by_book.items():
        rows = [(c, int(ch), text) for c, ch, text in conn.execute(
            "SELECT id, chapter_seq, text FROM chunks WHERE book_id = ?", (book,))
            if visible_module.sees(books, book, int(ch))]
        if not rows:
            continue
        counts = {c: Counter(_WORD.findall(text.casefold())) for c, _, text in rows}
        chapter = {c: ch for c, ch, _ in rows}
        df = Counter(w for t in counts.values() for w in t)
        total, rare = len(counts), EVENT_RARE * len(counts)

        def weights(tf: Counter) -> dict[str, float]:
            v = {w: (1 + math.log(n)) * math.log(total / df[w])
                 for w, n in tf.items() if df[w] <= rare}
            norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
            return {w: x / norm for w, x in v.items()}

        vectors = {c: weights(t) for c, t in counts.items()}
        for origin in mine:
            if origin not in counts:
                continue
            own = _scene(origin, counts)
            joined: Counter = Counter()
            for c in own:
                joined.update(counts[c])
            target = weights(joined)
            near = {c: sum(x * target.get(w, 0.0) for w, x in v.items())
                    for c, v in vectors.items()}
            score = {c: statistics.fmean(near[x] for x in scene) for c in counts
                     if abs(chapter[c] - chapter[origin]) > EVENT_GAP
                     and not met.intersection(scene := _scene(c, counts))}
            if len(score) < 2:
                continue
            mean, spread = statistics.fmean(score.values()), statistics.pstdev(score.values())
            best = max(score, key=lambda c: (score[c], c))
            z = (score[best] - mean) / spread if spread else 0.0
            if z >= EVENT_Z:
                out.append((z, tuple(own), tuple(_scene(best, counts))))
    out.sort(key=lambda t: -t[0])
    seen: set[tuple[str, ...]] = set()
    pairs = []
    for _, own, other in out:
        if other in seen:
            continue
        seen.add(other)
        pairs.append((own, other))
    return pairs[:EVENT_SCENES]


# --- threads and chains -----------------------------------------------------------------------

class MapThread(BaseModel):
    thread: str = ""
    beats: list[str] = []
    chain: str = ""


class ThreadsReply(BaseModel):
    """A model's threads, asked for on their own (threads_prompt)."""
    threads: list[MapThread] = []


@dataclass(frozen=True)
class Thread:
    """One thread bound up with the subject's story: its name, its beats (story
    order), and its chain (one sentence, an inference where the story only
    implies a link; "" when the thread leads nowhere yet)."""
    name: str
    beats: tuple[Beat, ...]
    chain: str = ""


# The threads, as a reply field: for the story map's selection (THREADS_FIELD)
# and for a prompt of their own (threads_prompt).
_THREAD_ITEMS = """- "threads": the threads bound up with the story of {who}: their child, a
  secret, a wrong they did or suffered, a lost or hidden thing, a former
  identity or name, a victim. Each has:
  - "thread": a short phrase naming it, such as "her lost brother" or "the
    stolen seal".
  - "beats": the ids of every beat about it, in story order, also beats that
    never name {short} (where they are only a description such as "the
    stranger" or "the woman in grey", or not there at all).
  - "chain": one sentence that follows the thread from where it begins to
    what it became, link by link (for example "Ann Vole's lost son appears to have been
    found by a miller, raised as Tom Reed, and to be the clerk who now serves
    her husband"), worded as an inference ("appears to", "the story strongly
    suggests") wherever the story only implies a link; "" when the thread
    leads nowhere yet. The chain is checked against its beats only, so they
    must hold a beat for every link, the last one included (the moment that
    shows what it became).
  Follow each thread both ways. Back: for each name {short} has gone by, say
  where it begins in the story and who it began with (a birth, a rescue, a
  naming, the parents as the story names them). Forward: what it became, who
  found it, what it was called, where it appears now. A thread that leads to
  another person or identity in the story must be followed to that person.
"""
THREADS_FIELD = _THREAD_ITEMS.format(
    who="the person or thing the question is about", short="the person asked about") + """\
  Give each thread its own section, or put its beats in the section it belongs
  to, in story order. Empty when the question is not about a person or thing
  with such threads.
- When threads join up across the story, also give the whole chain as one
  connection, link by link (whose child, who found it, what it was called, who
  it appears to be now), with the beats of every link.
"""

THREADS_PROMPT = """You are tracing the threads of one person's story, from the story beats a
reader has read, in story order. Each beat has a short id (such as b12) and one
sentence saying what happens. Use nothing from outside these beats.

Person: {subject}{names}

Beats:
{beats}
{tied}
Return JSON with:
{field}"""


def names_note(names: Sequence[NameLink]) -> str:
    """" (also known to the reader as A, B)", or "" with one name or none."""
    others = [n.name for n in names[1:]]
    return f" (also known to the reader as {', '.join(others)})" if others else ""


def threads_prompt(subject: str, beats_text: str, *, names: Sequence[NameLink] = (),
                   tied_ids: Sequence[str] = ()) -> str:
    """A prompt asking for the subject's threads alone (ThreadsReply), for a
    consumer that has no selection of its own to put THREADS_FIELD in.
    `beats_text`: the beats, one per line, each starting with its short id."""
    field = _THREAD_ITEMS.format(who="this person", short="this person")
    tied = (f"\nThese beats are about people and things tied to {subject}: "
            f"{', '.join(tied_ids)}\n") if tied_ids else ""
    return THREADS_PROMPT.format(subject=subject, names=names_note(names), beats=beats_text,
                                 tied=tied, field=field)


def parse_threads(raw: Sequence[MapThread], resolve: Callable[[Sequence[str]], list[Beat]],
                  clean: Callable[[str], str] = lambda s: " ".join(str(s).split()),
                  order: Mapping[str, int] | None = None,
                  limit: int = MAX_THREADS) -> list[Thread]:
    """The reply's threads over known beats: `resolve` turns its ids into beats
    (dropping unknown ones, and so any past what the reader may see), `clean`
    its phrases ("" drops one). A thread with no known beat or no name is
    dropped; a chain needs two beats, or it is dropped."""
    out = []
    for item in raw or []:
        beats = resolve(item.beats)
        name = clean(item.thread)
        if not beats or not name:
            continue
        if order is not None:
            beats = sorted(beats, key=lambda b: order.get(b.id, 0))
        chain = clean(item.chain) if item.chain and len(beats) >= 2 else ""
        out.append(Thread(name, tuple(beats), chain))
    return out[:limit]
