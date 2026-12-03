"""Story-map answers (lore/query/storymap.py): the map of the story so far within
the reading position, its budget, the selection and its validation, a section's
passages in story order, the keyword hits for a name, the pieced-together
conclusions and their check, the fallback, and nothing changed with STORY_MAP off.

Real SQLite, Kuzu and LanceDB over tests/position_fixtures.py (invented books);
the models are scripted and no test reaches one.
"""
from __future__ import annotations

import re

import pytest

from lore.beats.store import Beat, save_beats
from lore.db.sqlite import open_db
from lore.ingest.registry import book_rows, list_books
from lore.mcp.stores import open_stores
from lore.query import storymap
from lore.query import visible as visible_module
from lore.query.agent import answer_question
from lore.query.scope import resolve_scopes
from lore.query.storymap import (
    Inference, MapConnection, MapSection, MapSelection, arc_evidence, build_map,
    keyword_candidates, name_words, piece_together, validate_selection,
)
from lore.query.synthesize import Faithfulness, Judgement, Synthesis
from lore.query.write import Prose, Sentence
from lore.reading_position import ReadingPosition, set_position
from tests.position_fixtures import HOLLOW, build_position_library
from tests.worlds_fixtures import QUESTION_VECTOR

QUESTION = "Who is Mira Cole, and what has happened to her?"


@pytest.fixture
def config(tmp_path):
    config = build_position_library(tmp_path)
    conn = open_db(config.sqlite_path)
    # Beats in every chapter of the series, one of the unknown-order book, and one
    # that names the reader's unmet name for Old Tam.
    extra = [("hb1", 1, "Ren Ashby greets Mira Cole at the gate", "Ren Ashby"),
             ("hb1", 2, "BEAT-hb1-2 Mira walks the road", "Mira Cole"),
             ("hb2", 2, "BEAT-hb2-2 Mira waits", "Mira Cole"),
             ("hb2", 3, "BEAT-hb2-3 Mira leaves", "Mira Cole"),
             ("hb3", 1, "BEAT-hb3-1 Pip crosses", "Pip Marsh")]
    for i, (book, chapter, text, who) in enumerate(extra):
        beat = Beat(id=f"extra-{i}", book_id=book, chapter_seq=chapter,
                    chunk_id=f"{book}:{chapter}:0", entities=(who,), kind="action", text=text,
                    quote=f"MARK-{book}-{chapter}")
        save_beats(conn, book, chapter, 1 + i, [beat])
        conn.execute("UPDATE beat_entities SET entity_id = ? WHERE beat_id = ?",
                     ({"Ren Ashby": "h_ren", "Mira Cole": "h_mira"}.get(who), beat.id))
    conn.commit()
    conn.close()
    return config


def position(config, book="hb1", chapter=2, read=()):
    conn = open_db(config.sqlite_path)
    try:
        wid = conn.execute("SELECT id FROM worlds WHERE name = ?", (HOLLOW,)).fetchone()[0]
        set_position(conn, ReadingPosition(wid, book, chapter, tuple(read), True))
    finally:
        conn.close()


def _map(config, question=QUESTION, named=(), budget=None):
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        titles = {b["id"]: b["title"] for b in list_books(s.conn)}
        titles = {b: t for b, t in titles.items() if scope.allows(b)}
        return build_map(s.conn, s.kuzu, scope=scope, titles=titles, books=book_rows(s.conn),
                         question=question, named_ids=named, budget_tokens=budget), scope


# --- the map: story order and the reading position ---------------------------------------

def test_the_map_is_every_visible_beat_in_story_order_under_chapter_markers(config) -> None:
    story, _ = _map(config)
    text = story.text
    # No position: every book of the world, the series in order.
    assert text.index("EARLYBEAT") < text.index("BEAT-hb1-2") < text.index("LATEBEAT") \
        < text.index("SEQUELBEAT") < text.index("BEAT-hb2-3")
    assert "# Book: Hollow Gate" in text and "## Chapter 1" in text
    assert re.search(r"^b1 ", text, re.M)
    assert all(re.match(r"b\d+$", sid) for sid in story.ids)
    assert not story.thinned and story.total == len(story.beats)


def test_the_map_never_holds_a_beat_past_the_position_or_of_an_unread_book(config) -> None:
    position(config, "hb1", 2)
    story, _ = _map(config)
    for late in ("LATEBEAT", "SEQUELBEAT", "BEAT-hb2", "BEAT-hb3"):
        assert late not in story.text
    assert "EARLYBEAT" in story.text and "BEAT-hb1-2" in story.text
    # Under the position the reader has met Ren Ashby as Old Tam: the map says so.
    assert "Old Tam greets Mira Cole" in story.text and "Ren Ashby" not in story.text

    position(config, "hb2", 2)  # Hollow Gate finished; Wanderer Road (unknown order) not marked read
    story, _ = _map(config)
    assert "LATEBEAT" in story.text and "BEAT-hb2-2" in story.text
    assert "BEAT-hb2-3" not in story.text and "BEAT-hb3" not in story.text

    position(config, "hb2", 2, read=("hb3",))  # marked read: now it is visible
    story, _ = _map(config)
    assert "BEAT-hb3-1" in story.text


@pytest.mark.parametrize("book,chapter", [("hb1", 1), ("hb1", 2), ("hb1", 3), ("hb2", 1),
                                          ("hb2", 2), ("hb2", 3)])
def test_no_later_beat_can_appear_at_any_position(config, book, chapter) -> None:
    position(config, book, chapter)
    story, scope = _map(config)
    assert story.beats
    for b in story.beats:
        assert visible_module.sees(scope.books, b.book_id, b.chapter_seq)
        assert b.book_id != "hb3"
        if b.book_id == book:
            assert b.chapter_seq <= chapter
        if book == "hb1":
            assert b.book_id == "hb1"


def test_no_beats_in_scope_is_no_map(tmp_path) -> None:
    config = build_position_library(tmp_path)
    conn = open_db(config.sqlite_path)
    conn.execute("DELETE FROM beat_entities")
    conn.execute("DELETE FROM beats")
    conn.commit()
    conn.close()
    story, _ = _map(config)
    assert story is None


# --- the budget -------------------------------------------------------------------------

def _many_beats(config, per_chapter=30) -> None:
    conn = open_db(config.sqlite_path)
    for book, chapters in (("hb1", 3), ("hb2", 3)):
        for chapter in range(1, chapters + 1):
            beats = []
            for i in range(per_chapter):
                who = "Mira Cole" if i % 10 == 0 else "Dorn Vale"
                # One passage each, so no two are restatements of one moment.
                beats.append(Beat(id=f"many-{book}-{chapter}-{i}", book_id=book, chapter_seq=chapter,
                                  chunk_id=f"{book}:{chapter}:{i + 1}", entities=(who,), kind="action",
                                  text=f"FILL-{book}-{chapter}-{i} {who} does a long and"
                                       f" distinct thing number {i} on the road today",
                                  quote="q"))
            save_beats(conn, book, chapter, 50, beats)
    conn.commit()
    conn.close()


def test_over_the_budget_the_question_s_beats_stay_and_the_rest_are_spread(config) -> None:
    _many_beats(config)
    position(config, "hb2", 2)
    full, _ = _map(config)
    story, scope = _map(config, budget=full.tokens // 3)
    assert story.thinned and story.tokens <= full.tokens // 3
    assert story.total == full.total and len(story.beats) < len(full.beats)
    # Every beat naming the question's person stays.
    mira = [b.id for b in full.beats if "Mira" in b.text]
    assert set(mira) <= {b.id for b in story.beats}
    # Every chapter is still represented, and nothing past the position appears.
    assert {(b.book_id, b.chapter_seq) for b in story.beats} == {
        ("hb1", 1), ("hb1", 2), ("hb1", 3), ("hb2", 1), ("hb2", 2)}
    assert "FILL-hb2-3" not in story.text and "BEAT-hb2-3" not in story.text
    assert all(visible_module.sees(scope.books, b.book_id, b.chapter_seq) for b in story.beats)


def test_a_tiny_budget_still_never_shows_a_later_beat(config) -> None:
    _many_beats(config)
    position(config, "hb1", 2)
    story, _ = _map(config, budget=60)
    assert story is None or (story.tokens <= 60 and "FILL-hb1-3" not in story.text
                             and "LATEBEAT" not in story.text)


def test_name_words_are_the_capitalised_words_or_all_words_of_a_lower_case_question() -> None:
    assert name_words("Who is Mira Cole, and what has happened to her?") == ["mira", "cole"]
    assert name_words("who was flavien de quesnel") == ["flavien", "quesnel"]
    assert name_words("What was Franz's father's name?") == ["franz"]


# --- the selection ----------------------------------------------------------------------

def test_the_selection_prompt_holds_the_map_and_forbids_outside_knowledge(config) -> None:
    story, _ = _map(config)
    prompt = storymap.selection_prompt(QUESTION, story)
    flat = " ".join(prompt.split())
    assert story.text in prompt
    assert "Never use anything you may know about the book" in flat
    assert "central facts first in importance" in flat
    assert prompt.index(story.text) < prompt.index(QUESTION)  # the map before the question


def test_validate_selection_keeps_known_ids_in_story_order_once_each(config) -> None:
    story, _ = _map(config)
    sids = list(story.ids)
    raw = MapSelection(answerable=True, sections=[
        MapSection(heading="**The meeting** at the gate [3]", focus="How they meet.",
                   beats=[sids[2], "B1", "[b2]", "b999", sids[2]]),
        MapSection(heading="Later", focus="What follows.", beats=[sids[0], sids[3]]),
        MapSection(heading="Nothing", focus="Unknown ids only.", beats=["b999"]),
    ], connections=[MapConnection(conclusion="Two names appear to mean one man.",
                                  beats=[sids[3], sids[0]]),
                    MapConnection(conclusion="One beat is not enough.", beats=[sids[0]])],
        unsettled=["  where the road ends ", ""])
    got = validate_selection(raw, story)
    assert [a.heading for a in got.arcs] == ["The meeting at the gate", "Later"]
    assert [b.id for b in got.arcs[0].beats] == [story.ids[s].id for s in sids[:3]]
    assert [b.id for b in got.arcs[1].beats] == [story.ids[sids[3]].id]  # b1 already used
    assert len(got.inferences) == 1 and [b.id for b in got.inferences[0].beats] == [
        story.ids[sids[0]].id, story.ids[sids[3]].id]
    assert got.unsettled == ("where the road ends",)


def test_validate_selection_caps_the_sections_and_rejects_a_malformed_reply(config) -> None:
    story, _ = _map(config)
    sids = list(story.ids)
    raw = MapSelection(answerable=True, sections=[
        MapSection(heading=f"Arc {i}", focus="f", beats=[s]) for i, s in enumerate(sids)])
    assert len(validate_selection(raw, story).arcs) == storymap.MAX_SECTIONS
    assert validate_selection(None, story) is None
    assert validate_selection({"sections": []}, story) is None


# --- a section's passages ---------------------------------------------------------------

def test_a_section_s_passages_are_in_story_order_whatever_order_they_come_in(config) -> None:
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        beats = [Beat(id=f"x{i}", book_id=b, chapter_seq=c, chunk_id=f"{b}:{c}:0",
                      entities=("Mira Cole",), kind="action", text=f"t{i}", quote=f"MARK-{b}-{c}")
                 for i, (b, c) in enumerate([("hb2", 2), ("hb1", 3), ("hb1", 1)])]
        evidence = arc_evidence(s.conn, beats, scope=scope, books=book_rows(s.conn),
                                extra=[("hb2:1:0", "hb2", 1), ("hb1:2:0", "hb1", 2)])
    assert [p.chunk_id for p in evidence.passages] == [
        "hb1:1:0", "hb1:2:0", "hb1:3:0", "hb2:1:0", "hb2:2:0"]
    assert [p.n for p in evidence.passages] == [1, 2, 3, 4, 5]
    assert {t.chunk_id for t in evidence.timeline} == {"hb2:2:0", "hb1:3:0", "hb1:1:0"}


def test_a_section_reads_nothing_past_the_position_even_from_a_keyword_hit(config) -> None:
    position(config, "hb1", 2)
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        beat = Beat(id="x", book_id="hb1", chapter_seq=1, chunk_id="hb1:1:0", entities=(),
                    kind="action", text="t", quote="MARK-hb1-1")
        evidence = arc_evidence(s.conn, [beat], scope=scope, books=book_rows(s.conn),
                                extra=[("hb1:3:0", "hb1", 3)])
    assert [p.chunk_id for p in evidence.passages] == ["hb1:1:0"]


# --- keyword hits for a name ------------------------------------------------------------

def test_a_rare_name_in_the_question_finds_its_passages(config) -> None:
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        hits, words = keyword_candidates(s.conn, "who was dorn vale", scope.books)
    assert "dorn" in words and [h[0] for h in hits][:1] == ["hb1:3:0"]


def test_keyword_hits_stay_within_the_reading_position(config) -> None:
    position(config, "hb1", 2)
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        hits, _ = keyword_candidates(s.conn, "Who was Dorn Vale?", scope.books)
    assert all(h[0] != "hb1:3:0" for h in hits)


# --- scripted models --------------------------------------------------------------------

class MapModels:
    """Scripted models: the decomposer gives one focused part; the selection reply
    comes from `selection` (a callable gets the prompt and the map's ids); every
    claims call quotes each passage after its marker; the writer writes one
    sentence per fact; the check supports everything except text in `reject`."""

    def __init__(self, selection=None, *, reject=(), reject_claims=(), fail_selection=False):
        self.selection = selection
        self.reject = tuple(reject)
        self.reject_claims = tuple(reject_claims)
        self.fail_selection = fail_selection
        self.calls: list[tuple[str, str]] = []

    def prompts(self, kind):
        return [p for k, p in self.calls if k == kind]

    async def embed(self, texts):
        return [QUESTION_VECTOR for _ in texts]

    async def decompose(self, prompt, schema):
        self.calls.append(("decompose", prompt))
        return schema.model_validate({"sub_questions": [{"question": QUESTION}], "depth": "focused"})

    async def select(self, prompt, schema):
        from lore.query.select import TemplateChoice
        self.calls.append(("select", prompt))
        return TemplateChoice(template="neighbours", entities=[1])

    async def generate(self, prompt, schema):
        if schema is MapSelection:
            self.calls.append(("selection", prompt))
            if self.fail_selection:
                raise RuntimeError("selection failed")
            ids = re.findall(r"^(b\d+) ", prompt, re.M)
            return self.selection(prompt, ids)
        if schema is Synthesis:
            self.calls.append(("claims", prompt))
            claims = []
            block = prompt.split("\nPassages:\n", 1)[1]
            for n in re.findall(r"^\[(\d+)\]", block, re.M):
                body = block.split(f"[{n}] (", 1)[1].split("\n", 2)[1]
                marker = re.search(r"MARK-\w+-\d+", body).group(0)
                claims.append({"text": f"Event at {marker}.", "passage": int(n),
                               "quote": body.split(" ", 1)[1][:60].rsplit(" ", 1)[0]})
            return Synthesis(can_answer=True, claims=claims)
        if "sentences" in schema.model_fields:
            self.calls.append(("write", prompt))
            count = len(re.findall(r"^\d+\. ", prompt.split("Facts:")[-1], re.M))
            return Prose(sentences=[Sentence(text=f"Mira Cole does thing {i + 1}.", claims=[i + 1])
                                    for i in range(count)])
        self.calls.append(("check", prompt))
        claim_lines = re.findall(r"^\d+\. claim: (.*)$", prompt, re.M)
        lines = re.findall(r"^\d+\. sentence(?: \(\w+\))?: (.*)$", prompt, re.M)
        return Faithfulness(
            judgements=[Judgement(claim=i, verdict=("not_supported" if any(
                r in line for r in self.reject_claims) else "supported"))
                for i, line in enumerate(claim_lines, start=1)],
            sentence_judgements=[Judgement(claim=i, verdict=(
                "not_supported" if any(r in line for r in self.reject) else "supported"))
                for i, line in enumerate(lines, start=1)])

    def models(self):
        from lore.query.agent import QueryModels

        async def aclose():
            return None
        return QueryModels(self.embed, self.select, self.generate, lambda: "writer", aclose,
                           lambda: "chooser", decompose=self.decompose, check=self.generate,
                           write=self.generate, evidence_chars=36_000)


def _beat_line(prompt: str, marker: str) -> str:
    return re.search(rf"^(b\d+) .*(?:{marker})", prompt, re.M).group(1)


def two_arcs(prompt, ids):
    first = [_beat_line(prompt, "Old Tam greets|Ren Ashby greets"), _beat_line(prompt, "BEAT-hb1-2")]
    second = [_beat_line(prompt, "LATEBEAT"), _beat_line(prompt, "SEQUELBEAT")]
    return MapSelection(
        answerable=True,
        sections=[MapSection(heading="A meeting at the hollow gate", focus="How Mira meets Tam.",
                             beats=first),
                  MapSection(heading="The long road together", focus="Where they walk.",
                             beats=second)],
        connections=[MapConnection(conclusion="Mira Cole appears to trust the man she met.",
                                   beats=[first[0], second[1]])],
        unsettled=["where Mira was born"])


async def ask(config, scripted, question=QUESTION, **kw):
    events: list[dict] = []
    with open_stores(config) as s:
        answer = await answer_question(s.conn, s.kuzu, s.lance, question, scripted.models(),
                                       world=HOLLOW, on_event=events.append, **kw)
    return answer, events


@pytest.fixture
def story_map_on(monkeypatch):
    monkeypatch.setattr(storymap, "STORY_MAP", True)


# --- end to end ---------------------------------------------------------------------------

async def test_an_answer_from_the_story_map_renders_as_sections_with_claims(
        config, story_map_on) -> None:
    from lore.mcp.shapes import to_search_result
    position(config, "hb2", 2)
    scripted = MapModels(two_arcs)
    answer, events = await ask(config, scripted)
    assert answer.template == "storymap" and answer.answer_style == "sectioned"
    headings = [s.heading for s in answer.sections]
    assert headings == ["A meeting at the hollow gate", "The long road together",
                        storymap.PIECE_HEADING]
    assert answer.claims and all(c.quote for c in answer.claims)
    assert all(s.style == "prose" and s.prose for s in answer.sections)
    for s in answer.sections:
        for sentence in s.prose:
            assert all(s.claims_start <= k <= s.claims_end for k in sentence.claims)
    piece = answer.sections[-1]
    assert [p.kind for p in piece.prose] == ["reading"]
    assert "appears to" in piece.prose[0].text and len(piece.prose[0].passages) >= 2
    # The short answer leads, and the unsettled part is said as a limit, by code.
    assert answer.short_answer and answer.short_answer[0].short
    assert answer.short_answer[-1].kind == "limit"
    assert "doesn't settle: where Mira was born" in answer.short_answer[-1].text
    assert answer.text.startswith("Short answer")
    # Nothing past the position reached any prompt.
    seen = "\n".join(p for k, p in scripted.calls if k != "decompose")
    for late in ("MARK-hb2-3", "BEAT-hb2-3", "MARK-hb3", "BEAT-hb3"):
        assert late not in seen
    # The steps the app shows: the story read, the plan, then the sections.
    steps = [(e["name"], e["state"]) for e in events if e["type"] == "step"]
    assert steps.index(("storymap", "start")) < steps.index(("storymap", "done")) \
        < steps.index(("plan", "done")) < steps.index(("section", "start"))
    assert ("seeds", "start") not in steps
    plan = next(e for e in events if e["type"] == "plan")
    assert [s["heading"] for s in plan["sections"]] == headings[:2]
    assert [e["type"] for e in events][-1] == "short_answer"
    shaped = to_search_result(answer, {"hb1": "Hollow Gate"})
    assert shaped is not None


async def test_the_sections_writer_is_asked_for_a_connected_thread_in_story_order(
        config, story_map_on) -> None:
    scripted = MapModels(two_arcs)
    await ask(config, scripted)
    write = " ".join(scripted.prompts("write")[0].split())
    assert "one connected account in story order" in write
    assert "Never write a list of separate facts" in write
    claims = " ".join(scripted.prompts("claims")[0].split())
    assert "This section tells one thread of the story" in claims
    assert "Story beats:" in claims
    # The second section is told what the first covered.
    assert "A meeting at the hollow gate" in scripted.prompts("write")[1]


async def test_a_failed_selection_answers_the_ordinary_way(config, story_map_on) -> None:
    scripted = MapModels(fail_selection=True)
    answer, events = await ask(config, scripted)
    assert answer.template != "storymap"
    assert ("plan", "done", "failed") in [(e["name"], e["state"], e.get("detail"))
                                         for e in events if e["type"] == "step"]
    assert scripted.prompts("select")  # the existing path ran


async def test_a_selection_with_no_usable_section_answers_the_ordinary_way(
        config, story_map_on) -> None:
    scripted = MapModels(lambda prompt, ids: MapSelection(
        answerable=True, sections=[MapSection(heading="x", focus="y", beats=["b999"])]))
    answer, _ = await ask(config, scripted)
    assert answer.template != "storymap"


async def test_no_beats_in_scope_answers_the_ordinary_way(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(storymap, "STORY_MAP", True)
    config = build_position_library(tmp_path)
    conn = open_db(config.sqlite_path)
    conn.execute("DELETE FROM beat_entities")
    conn.execute("DELETE FROM beats")
    conn.commit()
    conn.close()
    scripted = MapModels(two_arcs)
    answer, events = await ask(config, scripted)
    assert not scripted.prompts("selection")
    assert answer.template != "storymap"


async def test_a_name_no_beat_mentions_is_answered_from_its_keyword_passages(
        config, story_map_on) -> None:
    scripted = MapModels(lambda prompt, ids: MapSelection(answerable=False, unsettled=["Dorn Vale"]))
    answer, _ = await ask(config, scripted, question="Who was Dorn Vale?")
    assert answer.template == "storymap"
    assert "hb1:3:0" in {p.chunk_id for p in answer.passages}
    assert answer.sections[0].heading == "What the story says about Dorn Vale"
    # The keyword passages answered it, so nothing is said to be unsettled.
    assert not any(s.kind == "limit" and "settle" in s.text for s in answer.short_answer)


async def test_story_map_off_changes_nothing(config) -> None:
    assert storymap.STORY_MAP is False
    scripted = MapModels(two_arcs)
    answer, events = await ask(config, scripted)
    assert not scripted.prompts("selection")
    assert answer.template != "storymap"
    assert not any(e["type"] == "step" and e["name"] == "storymap" for e in events)


# --- putting it together ----------------------------------------------------------------

def _inference_inputs(config, chapters):
    beats = [Beat(id=f"i{c}", book_id="hb1", chapter_seq=c, chunk_id=f"hb1:{c}:0",
                  entities=("Mira Cole",), kind="action", text=f"t{c}", quote=f"MARK-hb1-{c}")
             for c in chapters]
    return Inference("Mira Cole appears to trust the stranger.", tuple(beats))


async def _piece(config, inference, scripted):
    from lore.query.deep import Registry
    with open_stores(config) as s:
        (scope,) = resolve_scopes(s.conn, HOLLOW)
        return await piece_together(QUESTION, [inference], conn=s.conn, scope=scope,
                                    books=book_rows(s.conn), titles={"hb1": "Hollow Gate"},
                                    models=scripted.models(), registry=Registry())


async def test_a_conclusion_resting_on_two_checked_passages_is_a_hedged_reading(config) -> None:
    section, claims, added = await _piece(config, _inference_inputs(config, (1, 2)), MapModels())
    assert section is not None and section.heading == storymap.PIECE_HEADING
    (reading,) = section.prose
    assert reading.kind == "reading" and len(reading.passages) == 2
    assert reading.text == "Mira Cole appears to trust the stranger."
    assert len(claims) == 2 and {p.chunk_id for p in added} == {"hb1:1:0", "hb1:2:0"}


async def test_a_conclusion_on_one_passage_is_dropped(config) -> None:
    section, _, _ = await _piece(config, _inference_inputs(config, (1,)), MapModels())
    assert section is None


async def test_a_conclusion_whose_reading_fails_the_check_is_dropped(config) -> None:
    section, _, _ = await _piece(config, _inference_inputs(config, (1, 2)),
                                 MapModels(reject=("trust the stranger",)))
    assert section is None


async def test_a_conclusion_left_with_one_checked_passage_is_dropped(config) -> None:
    section, _, _ = await _piece(config, _inference_inputs(config, (1, 2)),
                                 MapModels(reject_claims=("MARK-hb1-2",)))
    assert section is None


def test_a_conclusion_is_always_worded_as_an_inference() -> None:
    assert storymap.hedged("He appears to be her son.") == "He appears to be her son."
    assert storymap.hedged("He is likely her son.") == "He is likely her son."
    assert storymap.hedged("The boy is her son.") == "The story suggests that the boy is her son."
    assert storymap.hedged("Old Tam is Ren.") == "The story suggests that Old Tam is Ren."
