"""Threads tied to the subject: the selection's threads, the
graph's ties shown to it, a thread's section and its chain in "Putting it
together", and nothing past the reading position.

The story is invented: Mira Cole's buried newborn is dug up alive by a gardener in
a scene that never names her, and later comes to the keep as Kit Rowe.
"""
from __future__ import annotations

import re

import pytest

from lore.beats.store import Beat, save_beats
from lore.db.kuzu_store import KuzuStore
from lore.db.sqlite import open_db
from lore.inference.providers.schema import strict_schema
from lore.mcp.stores import open_stores
from lore.query import storymap
from lore.query.identity import (
    MapThread,
    Thread,
    ThreadsReply,
    identity_of,
    tied_beats,
    parse_threads,
    threads_prompt,
    tie_weight,
    ties,
)
from lore.query.scope import resolve_scopes
from lore.query.storymap import Arc, MapSection, MapSelection, with_threads
from tests.position_fixtures import HOLLOW
from tests.test_query_storymap import MapModels, _beat_line, ask, position
from tests.test_query_storymap import config as storymap_config  # noqa: F401

SUBJECT_Q = "Tell me everything about Mira Cole."
CHAIN = "Mira Cole's buried child appears to have been raised by the gardener as Kit Rowe."


@pytest.fixture
def config(storymap_config):  # noqa: F811
    config = storymap_config
    conn = open_db(config.sqlite_path)
    extra = [("hb1", 2, "CHILDBEAT a gardener digs a buried newborn out alive", "the gardener",
              None),
             ("hb2", 1, "KITBEAT Kit Rowe, the gardener's foster son, comes to the keep",
              "Kit Rowe", "h_kit"),
             ("hb2", 3, "LATEKIN Kit Rowe is named heir to the keep", "Kit Rowe", "h_kit")]
    for i, (book, chapter, text, who, entity) in enumerate(extra):
        beat = Beat(id=f"thread-{i}", book_id=book, chapter_seq=chapter,
                    chunk_id=f"{book}:{chapter}:0", entities=(who,), kind="action", text=text,
                    quote=f"MARK-{book}-{chapter}")
        save_beats(conn, book, chapter, 20 + i, [beat])
        conn.execute("UPDATE beat_entities SET entity_id = ? WHERE beat_id = ?", (entity, beat.id))
    conn.commit()
    conn.close()
    graph = KuzuStore(config.kuzu_dir / "graph")
    graph.execute("CREATE (:Entity {id: 'h_kit', name: 'Kit Rowe', kind: 'Character',"
                  " books: ['hb2'], aliases: []})")
    for subject, obj, book, chapter, raw in [
            ("h_mira", "h_kit", "hb1", 2, "IS_MOTHER_OF"),  # stated in the gardener's scene
            ("h_mira", "h_dorn", "hb2", 3, "MARRIED_TO")]:  # past the position below
        graph.execute(
            "MATCH (s:Entity {id: $s}), (o:Entity {id: $o}) CREATE (s)-[:REL {predicate:"
            " 'UNCATEGORIZED', predicate_raw: $p, evidence: 'x', confidence: 0.9, chunk_id: $c,"
            " book_id: $b, chapter_seq: $ch, run_id: 'r'}]->(o)",
            {"s": subject, "o": obj, "p": raw, "c": f"{book}:{chapter}:0", "b": book,
             "ch": chapter})
    graph.close()
    position(config, "hb2", 2)
    return config


@pytest.fixture
def threads_on(monkeypatch):
    monkeypatch.setattr(storymap, "STORY_MAP", True)


class ThreadModels(MapModels):
    async def decompose(self, prompt, schema):
        self.calls.append(("decompose", prompt))
        return schema.model_validate({"sub_questions": [{"question": SUBJECT_Q}],
                                      "depth": "focused"})

    async def generate(self, prompt, schema):
        if schema is MapSelection:
            self.calls.append(("selection", prompt))
            return self.selection(prompt, re.findall(r"^(b\d+) ", prompt, re.M))
        return await super().generate(prompt, schema)


def only_named(prompt, ids):
    """Sections from the scenes that name Mira only, and the child as a thread."""
    named = [_beat_line(prompt, "greets Mira Cole"), _beat_line(prompt, "BEAT-hb2-2")]
    return MapSelection(
        answerable=True,
        sections=[MapSection(heading="Mira on the road", focus="Mira's travels.", beats=named)],
        threads=[MapThread(thread="her buried child",
                           beats=[_beat_line(prompt, "CHILDBEAT"), _beat_line(prompt, "KITBEAT"),
                                  "b999"],
                           chain=CHAIN)])


async def _ask(config, scripted):
    return await ask(config, scripted, question=SUBJECT_Q)


# --- the ties the graph knows --------------------------------------------------------------

@pytest.mark.parametrize("predicate,raw,weight", [
    ("UNCATEGORIZED", "IS_FATHER_OF", 3), ("MEMBER_OF", "CHILD_OF", 3),
    ("UNCATEGORIZED", "FOSTER_MOTHER_OF", 3), ("LOVES", "MARRIED", 3),
    # LOVES or KILLS put on a verb that does not spell it is no such tie (the kind
    # rules read it as uncategorized).
    ("LOVES", "ADMIRES", 0), ("KILLS", "SHOT", 0), ("KILLS", "KILLED", 2),
    ("UNCATEGORIZED", "BURIED", 2),
    ("UNCATEGORIZED", "PRISONER_OF", 0), ("INTERACTS_WITH", "PERSONALLY_GREETS", 0),
    ("LOCATED_IN", "LIVES_IN", 0)])
def test_a_tie_weighs_by_what_the_relationship_is(predicate, raw, weight) -> None:
    assert tie_weight(predicate, raw) == weight


@pytest.mark.parametrize("predicate,raw,kinds,weight", [
    ("PARENT_OF", "IS_MOTHER_OF", ("Character", "Character"), 3),
    ("UNCATEGORIZED", "IS_SON_OF", ("Character", "Character"), 3),
    # The kind rules the graph is read with: a person's "child of" a house is
    # membership, and of a place no kinship at all.
    ("UNCATEGORIZED", "IS_SON_OF", ("Character", "Faction"), 0),
    ("UNCATEGORIZED", "IS_FATHER_OF", ("Character", "Place"), 0),
    ("BECOMES", "BECOMES", ("Faction", "Character"), 0)])
def test_a_tie_is_read_with_the_graph_s_kind_rules(predicate, raw, kinds, weight) -> None:
    assert tie_weight(predicate, raw, *kinds) == weight


def test_the_subject_s_ties_are_those_the_reader_has_reached(config) -> None:
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        tied, chunks = ties(s.kuzu, "h_mira", scope.books)
    assert tied[0] == "h_kit"  # kin first
    assert "h_ren" in tied  # betrayed her (chapter 3 of the first book, read)
    assert "h_dorn" not in tied  # married only past the position
    assert "hb1:2:0" in chunks and "hb2:3:0" not in chunks


# --- the selection --------------------------------------------------------------------------

def test_the_answer_and_threads_are_required_in_the_schema_the_model_is_given() -> None:
    schema = strict_schema(MapSelection)
    for name in ("answer", "settled", "scope", "identity", "threads"):
        assert name in schema["required"]
        assert "anyOf" not in schema["properties"][name], name  # not nullable
    got = MapSelection.model_validate({"answerable": True})
    assert got.threads == [] and got.settled is True and got.answer.text == ""
    assert got.identity is False


async def test_the_selection_is_shown_the_beats_tied_to_the_subject(config, threads_on) -> None:
    scripted = ThreadModels(only_named)
    await _ask(config, scripted)
    prompt = scripted.prompts("selection")[0]
    flat = " ".join(prompt.split())
    assert '"threads"' in prompt and "Follow each thread both ways" in flat
    assert "must be followed to that person" in flat
    hint = prompt.split("tied to Mira Cole", 1)[1].split("\n", 1)[0]
    # The gardener's scene never names Mira, but it states the tie: it is pointed out.
    assert _beat_line(prompt, "CHILDBEAT") in hint
    # The graph calls the child Kit Rowe, but no passage stating the tie does: who
    # the child became is the reader's (and the selection's) to piece together,
    # never handed over from the graph, which knows the whole book.
    assert "Kit Rowe" not in hint and _beat_line(prompt, "KITBEAT") not in hint
    # One the passage stating the tie names is given by that name.
    assert "Old Tam" in hint
    assert "LATEKIN" not in prompt and "h_dorn" not in prompt


async def test_a_thread_that_never_names_the_subject_is_told_and_its_chain_read(
        config, threads_on, monkeypatch) -> None:
    # No keyword passages: in this small library they would fill the first section
    # with every passage naming Mira, the thread's among them.
    monkeypatch.setattr(storymap, "keyword_candidates", lambda *a, **k: ([], []))
    scripted = ThreadModels(only_named)
    answer, _ = await _ask(config, scripted)
    assert answer.template == "storymap"
    headings = [s.heading for s in answer.sections]
    # Everything about someone: the thread is told in a section of its own.
    assert headings == ["Mira on the road", "Her buried child", storymap.PIECE_HEADING]
    told = answer.sections[1]
    chunks = {answer.claims[k - 1].passage for k in range(told.claims_start,
                                                          told.claims_end + 1)}
    cited = {p.chunk_id for p in answer.passages if p.n in chunks}
    assert {"hb1:2:0", "hb2:1:0"} <= cited
    piece = answer.sections[-1]
    assert any("Kit Rowe" in p.text and p.kind == "reading" and len(p.passages) >= 2
               for p in piece.prose)


async def test_who_someone_really_is_folds_a_thread_into_the_planned_sections(
        config, threads_on, monkeypatch) -> None:
    monkeypatch.setattr(storymap, "keyword_candidates", lambda *a, **k: ([], []))

    def identity(prompt, ids):
        selection = only_named(prompt, ids)
        selection.identity = True
        return selection
    answer, _ = await _ask(config, ThreadModels(identity))
    # The reveal, the chain and the evidence: the thread's beats join the planned
    # section, never adding one.
    assert [s.heading for s in answer.sections] == ["Mira on the road", storymap.PIECE_HEADING]
    told = answer.sections[0]
    chunks = {answer.claims[k - 1].passage for k in range(told.claims_start,
                                                          told.claims_end + 1)}
    assert {"hb1:2:0", "hb2:1:0"} <= {p.chunk_id for p in answer.passages if p.n in chunks}


async def test_a_chain_through_the_answer_s_beats_opens_the_short_answer(
        config, threads_on, monkeypatch) -> None:
    monkeypatch.setattr(storymap, "keyword_candidates", lambda *a, **k: ([], []))

    def answered(prompt, ids):
        selection = only_named(prompt, ids)
        selection.answer = storymap.MapAnswer(
            text="Her child appears to be Kit Rowe.",
            beats=[_beat_line(prompt, "CHILDBEAT"), _beat_line(prompt, "KITBEAT")])
        return selection
    answer, _ = await _ask(config, ThreadModels(answered))
    first = answer.short_answer[0]
    assert first.kind == "reading" and "Kit Rowe" in first.text


class AbsentLead(ThreadModels):
    """The short answer's writer says what the facts do not give, then a fact."""

    async def generate(self, prompt, schema):
        if "sentences" in getattr(schema, "model_fields", {}) and \
                "this is the short answer that opens" in prompt:
            from lore.query.write import Prose, Sentence
            return Prose(sentences=[
                Sentence(text="The facts do not name where Mira was born.", claims=[1]),
                Sentence(text="Mira Cole walked the long road.", claims=[1])])
        return await super().generate(prompt, schema)


async def test_the_short_answer_never_says_what_the_facts_do_not_give(
        config, threads_on) -> None:
    answer, _ = await _ask(config, AbsentLead(only_named))
    assert all("facts" not in s.text for s in answer.short_answer)
    assert any("long road" in s.text for s in answer.short_answer)


async def test_a_chain_that_says_more_than_its_facts_is_restated_once_and_stands(
        config, threads_on, monkeypatch) -> None:
    monkeypatch.setattr(storymap, "keyword_candidates", lambda *a, **k: ([], []))

    def overreaching(prompt, ids):
        selection = only_named(prompt, ids)
        selection.threads[0].chain = CHAIN.replace("raised by", "raised in disgrace by")
        return selection
    scripted = ThreadModels(overreaching, reject=("in disgrace",))
    answer, _ = await _ask(config, scripted)
    assert len(scripted.prompts("restate")) == 1
    together = [s for s in answer.sections if s.heading == storymap.PIECE_HEADING]
    assert together and "raised by the gardener as Kit Rowe" in together[0].text
    assert "disgrace" not in answer.text


async def test_a_thread_never_reaches_past_the_reading_position(config, threads_on) -> None:
    def reaching(prompt, ids):
        got = only_named(prompt, ids)
        got.threads[0].beats.append("b9999")
        return got
    scripted = ThreadModels(reaching)
    answer, _ = await _ask(config, scripted)
    seen = "\n".join(p for k, p in scripted.calls if k != "decompose")
    assert "LATEKIN" not in seen and "MARK-hb2-3" not in seen
    assert "hb2:3:0" not in {p.chunk_id for p in answer.passages}


# --- where a thread's beats go ----------------------------------------------------------------

def _beats(*ids):
    return tuple(Beat(id=i, book_id="x", chapter_seq=n, chunk_id=f"x:{n}:0", entities=(),
                      kind="action", text=i, quote=i) for n, i in enumerate(ids, start=1))


def test_a_thread_mostly_told_joins_its_section_and_another_gets_its_own() -> None:
    a, b, c, d, e = _beats("a", "b", "c", "d", "e")
    order = {x.id: i for i, x in enumerate((a, b, c, d, e))}
    arcs = [Arc("First", "f", (a, b)), Arc("Last", "l", (e,))]
    joined = with_threads(arcs, [Thread("told", (a, b, c))], order)
    assert [x.id for x in joined[0].beats] == ["a", "b", "c"] and len(joined) == 2
    own = with_threads(arcs, [Thread("untold", (c, d))], order)
    assert [x.heading for x in own] == ["First", "Untold", "Last"]  # story order


def test_a_full_plan_folds_a_thread_into_the_nearest_section() -> None:
    a, b, c, d, e = _beats("a", "b", "c", "d", "e")
    order = {x.id: i for i, x in enumerate((a, b, c, d, e))}
    arcs = [Arc("First", "f", (a,)), Arc("Last", "l", (e,))]
    got = with_threads(arcs, [Thread("thread", (b,))], order, most=2)
    assert len(got) == 2 and [x.id for x in got[0].beats] == ["a", "b"]


# --- the shared interface (identity.py), as the codex will use it ---------------------------

def test_the_subject_s_names_are_those_a_visible_passage_gives(config) -> None:
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        who = identity_of(s.conn, s.kuzu, "h_ren", scope.books, seed=("Old Tam",))
    names = {n.name: n.passages for n in who.names}
    # Met as Old Tam; the passage that names him both ways links Ren Ashby.
    assert names["Ren Ashby"][0] == "hb1:3:0" and "hb1:1:0" in names["Old Tam"]
    position(config, "hb1", 2)
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        who = identity_of(s.conn, s.kuzu, "h_ren", scope.books, seed=("Old Tam",))
    # Before chapter 3 no passage the reader has read calls him Ren Ashby.
    assert [n.name for n in who.names] == ["Old Tam"]


def _merged_early(config) -> None:
    """A passage in chapter 2 that uses the subject's other name alone, which the
    graph (built from the whole book) folds into the subject, with a tie in it."""
    conn = open_db(config.sqlite_path)
    conn.execute("INSERT INTO chunks (id, book_id, chapter_seq, scene_seq, seq, text) VALUES"
                 " ('hb1:2:1', 'hb1', 2, 0, 1, 'Ren Ashby buried Dorn Vale''s ledger in a field.')")
    conn.commit()
    conn.close()
    graph = KuzuStore(config.kuzu_dir / "graph")
    graph.execute("CREATE (:Chunk {id: 'hb1:2:1', book_id: 'hb1', chapter_seq: 2})")
    for node in ("h_ren", "h_dorn"):
        graph.execute("MATCH (c:Chunk {id: 'hb1:2:1'}), (e:Entity {id: $e})"
                      " CREATE (c)-[:MENTIONS]->(e)", {"e": node})
    graph.execute(
        "MATCH (s:Entity {id: 'h_ren'}), (o:Entity {id: 'h_dorn'}) CREATE (s)-[:REL {predicate:"
        " 'UNCATEGORIZED', predicate_raw: 'BURIED', evidence: 'x', confidence: 0.9,"
        " chunk_id: 'hb1:2:1', book_id: 'hb1', chapter_seq: 2, run_id: 'r'}]->(o)")
    graph.close()


def test_a_name_the_graph_merged_is_not_known_until_a_read_passage_links_it(config) -> None:
    _merged_early(config)
    position(config, "hb1", 2)
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        who = identity_of(s.conn, s.kuzu, "h_ren", scope.books, seed=("Old Tam",))
    # The reader has read "Ren Ashby" but nothing yet says Old Tam is he: not his
    # name, and what Ren Ashby did is no tie of Old Tam's.
    assert [n.name for n in who.names] == ["Old Tam"]
    assert "h_dorn" not in who.tied and "hb1:2:1" not in who.tie_passages
    position(config, "hb1", 3)
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        who = identity_of(s.conn, s.kuzu, "h_ren", scope.books, seed=("Old Tam",))
    assert "Ren Ashby" in [n.name for n in who.names] and "h_dorn" in who.tied


def test_a_beat_under_a_name_not_yet_linked_is_not_the_subject_s() -> None:
    def beat(i, text, names):
        return Beat(id=f"x{i}", book_id="hb1", chapter_seq=i, chunk_id=f"hb1:{i}:0",
                    entities=names, entity_ids=("h_ren",) * len(names), kind="action",
                    text=text, quote="q")
    met = beat(1, "Old Tam buries a ledger", ("Old Tam",))
    unlinked = beat(2, "Ren Ashby buries a ledger", ("Ren Ashby",))
    got, _ = tied_beats([met, unlinked], "h_ren", ["h_dorn"], {"hb1:1:0", "hb1:2:0"},
                        known_as=("Old Tam",))
    # Both passages state a tie; only the one naming him as the reader knows him is
    # his (the subject's own beats come last): the other is a tie's beat, not his.
    assert got == [unlinked, met]


def test_threads_can_be_asked_for_alone_and_parsed_over_known_beats() -> None:
    prompt = threads_prompt("Mira Cole", "b1 a gardener digs up a newborn\nb2 Kit Rowe comes",
                            tied_ids=["b1"])
    assert "Person: Mira Cole" in prompt and '"chain"' in prompt and "b1" in prompt
    assert "question" not in prompt
    beats = {f"b{i}": Beat(id=f"x{i}", book_id="x", chapter_seq=i, chunk_id=f"x:{i}:0",
                           entities=(), kind="action", text="t", quote="q") for i in (1, 2)}
    reply = ThreadsReply(threads=[MapThread(thread="her child", beats=["b2", "b1", "b9"],
                                            chain="Her child appears to be Kit Rowe."),
                                  MapThread(thread="nothing", beats=["b9"])])
    got = parse_threads(reply.threads, lambda ids: [beats[i] for i in ids if i in beats],
                        order={"x1": 0, "x2": 1})
    assert [(t.name, [b.id for b in t.beats], t.chain) for t in got] == [
        ("her child", ["x1", "x2"], "Her child appears to be Kit Rowe.")]


# --- the same event told elsewhere -----------------------------------------------------------

def _event_library(extra=()):
    """An invented book: forty chapters of eight passages, each passage with words
    of its own; the scene where a name begins (chapter 2) and a scene in chapter 9
    share rare words: a lantern, a spade, linen, an orchard, a cradle."""
    import sqlite3
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE chunks (id TEXT, book_id TEXT, chapter_seq INTEGER, text TEXT)")
    shared = "lantern spade linen orchard cradle midnight hollow buried"
    rows = {}
    for ch in range(1, 41):
        for i in range(8):
            rows[f"ev:{ch}:{i}"] = (ch, " ".join(f"w{ch}x{i}y{k} common words here"
                                                 for k in range(6)))
    rows["ev:2:1"] = (2, f"{shared} Wren is named at the gate " + rows["ev:2:1"][1])
    rows["ev:9:2"] = (9, f"{shared} the lady and her lord speak of the night " + rows["ev:9:2"][1])
    for chunk, text in extra:
        ch = int(chunk.split(":")[1])
        rows[chunk] = (ch, f"{shared} {text} " + rows[chunk][1])
    conn.executemany("INSERT INTO chunks VALUES (?, 'ev', ?, ?)",
                     [(c, ch, t) for c, (ch, t) in rows.items()])
    return conn


def test_a_scene_elsewhere_that_tells_the_same_event_is_found() -> None:
    from lore.query.identity import same_event
    pairs = same_event(_event_library(), ["ev:2:1"], None)
    assert len(pairs) == 1
    own, other = pairs[0]
    assert "ev:2:1" in own and "ev:9:2" in other


def test_the_same_telling_nearby_or_a_scene_naming_the_subject_is_not_another_scene() -> None:
    from lore.query.identity import same_event
    # Two chapters on, it is the same telling going on; a passage that names the
    # subject is one the reader already links.
    pairs = same_event(_event_library([("ev:4:2", "the tale goes on")]), ["ev:2:1"], None,
                       met={"ev:9:2"})
    assert all("ev:9:2" not in other and "ev:4:2" not in other for _, other in pairs)


def test_no_scene_past_the_reading_position_tells_the_event() -> None:
    from lore.query.identity import same_event
    from lore.query.visible import VisibleBooks
    assert same_event(_event_library(), ["ev:2:1"], VisibleBooks(["ev"], {"ev": 8})) == []


def test_a_name_begins_at_its_earliest_passage() -> None:
    from lore.query.identity import NameLink, name_origins
    conn = _event_library()
    names = [NameLink("Wren", ("ev:5:0", "ev:2:1")), NameLink("Kit", ("ev:7:3",)),
             NameLink("Wren Hale", ("ev:5:0",))]
    assert name_origins(conn, names) == ["ev:2:1", "ev:5:0", "ev:7:3"]


def test_the_selection_is_pointed_to_a_scene_that_may_tell_the_same_event(config) -> None:
    from tests.test_query_storymap import _map
    story, _ = _map(config, question=SUBJECT_Q)
    prompt = storymap.selection_prompt(SUBJECT_Q, story, subject="Mira Cole",
                                       events=[(["b1", "b2"], ["b5"])])
    flat = " ".join(prompt.split())
    assert "where a name of Mira Cole begins (b1, b2), and a scene elsewhere" in flat
    assert "(b5)" in flat and "give that link as an inference" in flat
    assert "a name of" not in storymap.selection_prompt(SUBJECT_Q, story,
                                                        events=[(["b1"], ["b5"])])
