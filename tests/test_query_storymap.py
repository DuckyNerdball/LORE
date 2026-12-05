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
        unsettled=["  where the road ends ", ""], settled=False)
    got = validate_selection(raw, story)
    assert [a.heading for a in got.arcs] == ["The meeting at the gate", "Later"]
    assert [b.id for b in got.arcs[0].beats] == [story.ids[s].id for s in sids[:3]]
    assert [b.id for b in got.arcs[1].beats] == [story.ids[sids[3]].id]  # b1 already used
    assert len(got.inferences) == 1 and [b.id for b in got.inferences[0].beats] == [
        story.ids[sids[0]].id, story.ids[sids[3]].id]
    assert got.unsettled == ("where the road ends",)


def test_a_settled_answer_says_nothing_is_left_open(config) -> None:
    story, _ = _map(config)
    raw = MapSelection(answerable=True, settled=True, unsettled=["where the road ends"],
                       sections=[MapSection(heading="At the gate", focus="f",
                                            beats=[list(story.ids)[0]])])
    assert validate_selection(raw, story).unsettled == ()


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
        self.not_direct: tuple[str, ...] = ()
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
        if schema is storymap.Direct:
            self.calls.append(("direct", prompt))
            text = prompt.split("Short answer:", 1)[1]
            return storymap.Direct(answers=not any(r in text for r in self.not_direct),
                                   why="It does not say what was asked.")
        if schema is storymap.Restated:
            # Restated without what the check rejected.
            self.calls.append(("restate", prompt))
            lines = re.findall(r"^\d+\. reading: (.*)$", prompt, re.M)
            for r in self.reject:
                lines = [line.replace(r, "").replace("  ", " ") for line in lines]
            return storymap.Restated(readings=lines)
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
                quote = body.split(" ", 1)[1][:60].rsplit(" ", 1)[0]
                claims.append({"text": f"At {marker}: {quote}.", "passage": int(n),
                               "quote": quote})
            return Synthesis(can_answer=True, claims=claims)
        if "sentences" in schema.model_fields:
            self.calls.append(("write", prompt))
            # One sentence per fact, in the fact's own (distinct) words: its quote.
            quotes = re.findall(r"^\s+quote: (.*)$", prompt.split("Facts:")[-1], re.M)
            return Prose(sentences=[Sentence(text=self.sentence(q), claims=[i + 1])
                                    for i, q in enumerate(quotes)])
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

    def sentence(self, quote: str) -> str:
        return quote.rstrip(".") + "."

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
        unsettled=["where Mira was born", "what happened before her birth", "the mill's ale"],
        settled=False)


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
    # Only the main part of the question no claim speaks to is said to be open, by code:
    # not the part the answer told (Mira), not a sub-detail of no part of the question.
    assert answer.short_answer[-1].kind == "limit"
    assert answer.short_answer[-1].text == (
        "The story so far doesn't settle: what happened before her birth.")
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
    answer, _ = await ask(config, scripted, question="What has happened to Dorn Vale?")
    assert answer.template == "storymap"
    assert "hb1:3:0" in {p.chunk_id for p in answer.passages}
    assert answer.sections[0].heading == "What the story says about Dorn Vale"
    # The keyword passages answered it, so nothing is said to be unsettled.
    assert not any(s.kind == "limit" and "settle" in s.text for s in answer.short_answer)


async def test_story_map_off_changes_nothing(config, monkeypatch) -> None:
    monkeypatch.setattr(storymap, "STORY_MAP", False)
    scripted = MapModels(two_arcs)
    answer, events = await ask(config, scripted)
    assert not scripted.prompts("selection")
    assert answer.template != "storymap"
    assert not any(e["type"] == "step" and e["name"] == "storymap" for e in events)


def test_the_story_map_is_on_by_default() -> None:
    assert storymap.STORY_MAP is True


async def test_a_question_for_one_fact_is_answered_by_the_story_map_with_its_nearest_passages(
        config, story_map_on) -> None:
    scripted = MapModels(two_arcs)
    answer, events = await ask(config, scripted, question="Where did Old Tam meet Mira Cole?")
    assert scripted.prompts("selection") and answer.template == "storymap"
    assert not scripted.prompts("select")  # one path: the ordinary one never ran
    # The passages nearest the question (as the ordinary path retrieves them) that no
    # section reads join the first section's evidence: here the keep in winter.
    assert "MARK-hb2-2" in scripted.prompts("claims")[0]
    assert "MARK-hb2-2" not in " ".join(scripted.prompts("claims")[1:2])


async def test_a_question_for_one_fact_the_map_has_no_beat_for_still_reads_its_nearest_passages(
        config, story_map_on) -> None:
    # The selection finds nothing on the map: the books' passages naming the
    # question's words are the section, and the passages nearest it join them.
    scripted = MapModels(lambda prompt, ids: MapSelection(answerable=True, sections=[]))
    answer, _ = await ask(config, scripted, question="Where did Old Tam meet Mira Cole?")
    assert answer.template == "storymap"
    assert "MARK-hb2-2" in scripted.prompts("claims")[0]


async def test_a_question_for_one_fact_never_reads_a_nearest_passage_past_the_position(
        config, story_map_on) -> None:
    position(config, "hb1", 2)
    scripted = MapModels(lambda prompt, ids: MapSelection(answerable=True, sections=[
        MapSection(heading="At the gate", focus="f", beats=[_beat_line(prompt, "greets")])]))
    await ask(config, scripted, question="Where did Old Tam meet Mira Cole?")
    seen = "\n".join(p for k, p in scripted.calls if k != "decompose")
    assert "MARK-hb1-3" not in seen and "MARK-hb2" not in seen


def test_the_nearest_passages_join_the_first_section_once() -> None:
    beat = Beat(id="x", book_id="hb1", chapter_seq=1, chunk_id="hb1:1:0", entities=(),
                kind="action", text="x", quote="x")
    arcs = [storymap.Arc("One", "f", (beat,)), storymap.Arc("Two", "f", (), (("hb2:1:0", "hb2", 1),))]
    got = storymap.with_retrieved(arcs, [("hb1:1:0", "hb1", 1), ("hb2:1:0", "hb2", 1),
                                         ("hb1:3:0", "hb1", 3)])
    assert got[0].extra == (("hb1:3:0", "hb1", 3),) and got[1] == arcs[1]


async def test_a_broad_question_goes_to_the_story_map(config, story_map_on) -> None:
    scripted = MapModels(two_arcs)
    answer, _ = await ask(config, scripted, question="What happened to Mira Cole?")
    assert scripted.prompts("selection")
    assert answer.template == "storymap"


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


class StubbornRestate(MapModels):
    """Restates a reading in the same words."""

    async def generate(self, prompt, schema):
        if schema is storymap.Restated:
            self.calls.append(("restate", prompt))
            return storymap.Restated(readings=re.findall(r"^\d+\. reading: (.*)$", prompt, re.M))
        return await super().generate(prompt, schema)


async def test_a_conclusion_whose_reading_fails_the_check_twice_is_dropped(config) -> None:
    scripted = StubbornRestate(reject=("trust the stranger",))
    section, _, _ = await _piece(config, _inference_inputs(config, (1, 2)), scripted)
    assert section is None
    assert len(scripted.prompts("restate")) == 1  # restated once, then dropped


async def test_a_conclusion_left_with_one_checked_passage_is_dropped(config) -> None:
    section, _, _ = await _piece(config, _inference_inputs(config, (1, 2)),
                                 MapModels(reject_claims=("MARK-hb1-2",)))
    assert section is None


def test_a_conclusion_is_always_worded_as_an_inference() -> None:
    assert storymap.hedged("He appears to be her son.") == "He appears to be her son."
    assert storymap.hedged("He is likely her son.") == "He is likely her son."
    assert storymap.hedged("The boy is her son.") == "The story suggests that the boy is her son."
    assert storymap.hedged("Old Tam is Ren.") == "The story suggests that Old Tam is Ren."


# --- round 2: no repeats ------------------------------------------------------------------

from lore.query.models import Claim, ProseSentence  # noqa: E402
from lore.query.storymap import (  # noqa: E402
    drop_retold, internal, open_questions, question_kind, retells, unpreambled,
)


def _ps(text, claims=(1,), kind="fact", new_paragraph=False):
    return ProseSentence(text=text, claims=tuple(claims), passages=(1,), kind=kind,
                         new_paragraph=new_paragraph)


def test_a_sentence_that_retells_an_earlier_one_is_dropped_whatever_passage_it_cites() -> None:
    earlier = [_ps("Mira Cole married the miller Dorn Vale in the spring at the hollow gate.",
                   claims=(1,))]
    prose = (_ps("In the spring Mira Cole married Dorn Vale, the miller, at the hollow gate.",
                 claims=(7,), new_paragraph=True),
             _ps("Dorn Vale later left the valley to fight in the northern war.", claims=(8,)),
             _ps("Dorn Vale left the valley later, to fight in the northern war.", claims=(9,)),
             _ps("The story suggests the miller married for money.", kind="reading"))
    kept = drop_retold(prose, earlier)
    assert [s.claims for s in kept] == [(8,), ()] or [s.text for s in kept] == [
        "Dorn Vale later left the valley to fight in the northern war.",
        "The story suggests the miller married for money."]
    assert kept[0].new_paragraph  # the dropped opener passes its paragraph mark on


def test_retells_needs_most_of_the_words_of_one_sentence() -> None:
    assert retells("Mira Cole trusted Ren Ashby completely.", ["Ren Ashby was trusted by Mira Cole."])
    assert not retells("Mira Cole met Dorn Vale at the gate.", ["Mira Cole walked the long road."])
    assert not retells("Mira wept.", ["Mira wept."])  # too short to judge


def test_a_claim_restating_an_earlier_section_from_another_passage_is_skipped() -> None:
    from lore.query.deep import Registry
    from lore.query.models import Passage
    registry = Registry()
    registry.add([Claim(text="Mira Cole married Dorn Vale in the spring.", passage=1,
                        quote="married in the spring")],
                 {1: Passage(n=1, chunk_id="c1", book_id="b", chapter_seq=1, text="")})
    keep = storymap._unseen_anywhere(registry)
    passages = [Passage(n=1, chunk_id="c9", book_id="b", chapter_seq=5, text="")]
    got = keep([Claim(text="In the spring Mira Cole married Dorn Vale.", passage=1, quote="q q q q"),
                Claim(text="Dorn Vale went to the northern war.", passage=1, quote="q q q q")],
               passages)
    assert [c.text for c in got] == ["Dorn Vale went to the northern war."]
    assert keep.dropped == 1


class RetellingModels(MapModels):
    """Every section writer also retells the first fact of the first section, and
    the short answer copies the sections' sentences one by one."""

    def sentence(self, quote: str) -> str:
        return quote.rstrip(".") + "."

    async def generate(self, prompt, schema):
        if "sentences" in getattr(schema, "model_fields", {}) and "Facts:" in prompt:
            self.calls.append(("write", prompt))
            quotes = re.findall(r"^\s+quote: (.*)$", prompt.split("Facts:")[-1], re.M)
            sentences = [Sentence(text=self.sentence(q), claims=[i + 1])
                         for i, q in enumerate(quotes)]
            sentences.append(Sentence(text="Old Tam met Mira Cole at the gate of the hollow.",
                                      claims=[1]))
            return Prose(sentences=sentences)
        return await super().generate(prompt, schema)


async def test_sections_and_the_short_answer_do_not_retell_each_other(config, story_map_on) -> None:
    scripted = RetellingModels(two_arcs)
    answer, _ = await ask(config, scripted)
    body = [p.text for s in answer.sections for p in s.prose]
    assert body.count("Old Tam met Mira Cole at the gate of the hollow.") <= 1
    seen: list[str] = []
    for s in answer.sections:
        for p in s.prose:
            if p.kind == "fact":
                assert not retells(p.text, seen), p.text
            seen.append(p.text)
    # The short answer (a broad question: the gist) shares no fact with the body.
    assert len([s for s in answer.short_answer if s.kind != "limit"]) <= storymap.LEAD_SENTENCES[
        storymap.BROAD]
    # No body sentence after a section's first restates a short-answer sentence.
    lead = [s for s in answer.short_answer if s.kind == "fact"]
    for sec in answer.sections:
        assert not any(storymap.retells_sentence(p, lead) for p in sec.prose[1:]
                       if p.kind == "fact")
    # A later section's writer is shown what the earlier ones told.
    later = scripted.prompts("write")[1]
    assert "Already covered in earlier sections:" in later
    assert "Old Tam met Mira Cole at the gate of the hollow" in later.split("Facts:")[0]


async def test_the_short_answer_is_asked_for_the_answer_itself_not_a_summary(
        config, story_map_on) -> None:
    scripted = MapModels(two_arcs)
    await ask(config, scripted)
    lead = [p for p in scripted.prompts("write") if "this is the short answer that opens" in p]
    flat = " ".join(lead[0].split())
    assert "it gives the gist" in flat and "Write one or two sentences" in flat
    assert "no single remark, no who-said-what" in flat
    assert "Do not summarise the sections" in flat
    assert 'No preamble ("On balance"' in flat


# --- round 2: what is said to be unsettled ----------------------------------------------------

def test_an_open_question_the_answer_speaks_to_is_not_shown() -> None:
    claims = [Claim(text="The mill is the Old Wheel, run by Dorn Vale.", passage=1,
                    quote="the Old Wheel")]
    q = "What is the name of the mill, and who runs it?"
    assert open_questions(["the mill's name", "who runs the mill"], claims, q, True) == []
    # Answerable: a phrase about no part of the question is a sub-detail, never shown.
    assert open_questions(["the colour of the sign"], claims, q, True) == []
    # Not answerable: a phrase no claim speaks to is shown.
    assert open_questions(["the colour of the sign"], claims, q, False) == ["the colour of the sign"]
    assert open_questions(["what the map never states"], [], q, False) == []


# --- round 2: plain statements, no preamble, no internal words --------------------------------

def test_a_preamble_is_stripped_from_a_fact_sentence_and_a_map_sentence_dropped() -> None:
    got = unpreambled((_ps("On balance, Mira Cole trusted Ren."), _ps("In short, she left."),
                       _ps("Her birth is never stated in the story map."),
                       _ps("On balance, the story suggests she was wrong.", kind="reading")))
    assert [s.text for s in got] == ["Mira Cole trusted Ren.", "She left.",
                                     "On balance, the story suggests she was wrong."]


def test_internal_words_are_caught_and_the_books_own_maps_and_beats_are_not() -> None:
    for text in ("not stated in the map", "beyond the map's end", "no beat confirms it",
                 "the story map", "see b12", "beat ids"):
        assert internal(text), text
    for text in ("a convict's map of a buried hoard", "he beat the drum", "she beat him at cards",
                 "the map of the fort", "221B"):
        assert not internal(text), text


async def test_no_internal_word_reaches_the_answer(config, story_map_on) -> None:
    def leaky(prompt, ids):
        got = two_arcs(prompt, ids)
        got.sections[1].heading = "What the map shows next"
        got.unsettled = ["her age, never given in the map", "what happened before her birth"]
        got.connections.append(MapConnection(conclusion="No beat says so, but b3 is b4.",
                                             beats=got.connections[0].beats))
        return got
    answer, _ = await ask(config, MapModels(leaky))
    text = answer.text + " ".join(s.heading + " " + s.title for s in answer.sections)
    assert not internal(text), text
    assert "The long road together" not in text  # the leaky heading gave way to its focus
    assert "Where they walk" in text


def test_the_writer_is_told_to_state_plainly() -> None:
    from lore.query.write import ARC_LENGTH_RULE
    flat = " ".join(ARC_LENGTH_RULE.split())
    assert 'no "appears to", "seems" or "suggests"' in flat and "no preamble" in flat


def test_the_selection_prompt_puts_an_event_s_outcome_and_means_first(config) -> None:
    story, _ = _map(config)
    flat = " ".join(storymap.selection_prompt("What happened at the gate?", story).split())
    assert "the first section must carry the event's outcome" in flat
    assert "how it was done (the trick, the weapon, the means)" in flat
    assert 'never use the words "map", "beat" or "id"' in flat


# --- round 2: judgements and comparisons --------------------------------------------------

def test_question_kind_reads_only_a_comparison_s_words() -> None:
    assert question_kind("Compare Mira and Ren.") == "comparison"
    assert question_kind("Which of them is closer to the truth?") == "comparison"
    # The decomposer's part kinds are not read: whether a question is weighed is
    # the selection's to say.
    assert question_kind("Is Ren a good man?", ["interpretive"]) == "factual"
    assert question_kind("Who is Ren really?", ["factual", "interpretive"]) == "factual"


def test_the_selection_decides_the_answer_first_and_weighs_only_what_is_open(config) -> None:
    story, _ = _map(config)
    flat = " ".join(storymap.selection_prompt("Is Ren good?", story).split())
    assert "First decide the answer, then plan only what shows it" in flat
    assert '"answer"' in flat and '"settled"' in flat and '"scope"' in flat
    assert 'only when "settled" is false' in flat and "the grounds on each side" in flat
    assert "one per person or thing compared" in flat
    assert "A cover story, a false name or a rumour the story later sees through" in flat


class JudgingModels(MapModels):
    """The decomposer finds an interpretive part with lenses (the old lens path)."""

    async def decompose(self, prompt, schema):
        self.calls.append(("decompose", prompt))
        return schema.model_validate({"sub_questions": [{
            "question": "Is Ren Ashby a good man?", "kind": "interpretive", "stance": "verdict",
            "lenses": [{"question": "What does Ren do for Mira?", "label": "For Mira"},
                       {"question": "What does Ren hide?", "label": "Secrets"}]}],
            "depth": "deep"})


def judged(prompt, ids):
    got = two_arcs(prompt, ids)
    first, second = got.sections[0].beats, got.sections[1].beats
    got.connections = []
    got.settled = False
    got.position = MapConnection(conclusion="On the evidence so far, Ren appears to be kind to Mira.",
                                 beats=[first[0], second[1]])
    got.counter = MapConnection(conclusion="Ren seems to hide who he is from Mira.",
                                beats=[first[1], second[0]])
    return got


async def test_a_judgement_is_answered_from_the_story_map_with_a_position_and_its_counter(
        config, story_map_on) -> None:
    scripted = JudgingModels(judged)
    answer, _ = await ask(config, scripted, question="Is Ren Ashby a good man?")
    assert answer.template == "storymap"
    # The checked position opens the short answer; the counter-case closes the answer.
    assert answer.short_answer[0].kind == "reading"
    assert "kind to Mira" in answer.short_answer[0].text
    assert answer.sections[-1].heading == "The case against"
    assert [p.kind for p in answer.sections[-1].prose] == ["reading"]
    assert "hide who he is" in answer.sections[-1].prose[0].text
    # The position is said once: in the short answer, not again in a section.
    assert not any("kind to Mira" in p.text for s in answer.sections for p in s.prose)


async def test_a_comparison_is_answered_from_the_story_map(config, story_map_on) -> None:
    scripted = JudgingModels(judged)
    answer, _ = await ask(config, scripted, question="Compare Ren Ashby and Mira Cole.")
    assert answer.template == "storymap"
    assert answer.sections[-1].heading == storymap.WEIGH_HEADING["comparison"]


async def test_a_judgement_whose_position_fails_the_check_has_no_position(
        config, story_map_on) -> None:
    scripted = JudgingModels(judged, reject=("kind to Mira",))
    answer, _ = await ask(config, scripted, question="Is Ren Ashby a good man?")
    assert answer.template == "storymap"
    assert not any("kind to Mira" in s.text for s in answer.short_answer)


async def test_a_judgement_s_short_answer_writer_is_asked_for_facts_only(
        config, story_map_on) -> None:
    scripted = JudgingModels(judged)
    await ask(config, scripted, question="Is Ren Ashby a good man?")
    lead = [p for p in scripted.prompts("write") if "this is the short answer that opens" in p]
    assert storymap.FACTS_FOR_JUDGEMENT.strip() in lead[0]


# --- round 3: paraphrased retelling, story order, section length, the short answer's form ----

from dataclasses import replace  # noqa: E402

from lore.query.storymap import (  # noqa: E402
    BROAD, PINPOINT, RELATION, answer_form, capped_prose, retells_sentence,
)


def test_a_paraphrase_of_an_earlier_sentence_is_a_retelling() -> None:
    told = _ps("Mr. Pell said Garrow had been obliged to go to town on business the day before.",
               claims=(1,))
    again = _ps("Mr. Pell told the group that Garrow had gone to town on business the day before.",
                claims=(5,))
    assert retells_sentence(again, [told])
    # Citing the same passage, less overlap is enough...
    near = ProseSentence(text="Garrow vanished from the ballroom early, unnoticed.", claims=(6,),
                         passages=(1,))
    far = replace(near, passages=(9,))
    earlier = ProseSentence(text="Garrow left the ballroom before supper.", claims=(1,),
                            passages=(1,))
    assert retells_sentence(near, [earlier]) and not retells_sentence(far, [earlier])
    # ...but different facts about the same people are not retellings.
    other = _ps("Mr. Pell danced twice with Lucy Arden and then left early.", claims=(7,))
    assert not retells_sentence(other, [told])


def test_the_answer_form_comes_from_the_question() -> None:
    assert answer_form("What was the ferryman's sister called?") == PINPOINT
    assert answer_form("Who was Tessa Marlow?") == PINPOINT
    assert answer_form("Where did Ann Vole hide the letter?") == PINPOINT
    assert answer_form("Which ship did Ann sail on, and who owned it?") == PINPOINT
    assert answer_form("How is Edwin Tarr connected to Mara Hale?") == RELATION
    assert answer_form("What is Edwin Tarr to Mara Hale?") == RELATION
    assert answer_form("What is the relationship between Ann and Tessa?") == RELATION
    assert answer_form("What happened at the harvest fair?") == BROAD
    assert answer_form("Tell me everything about Ann so far.") == BROAD
    assert answer_form("Why does Ann distrust Edwin?") == BROAD
    assert answer_form("How did Ann escape the tower?") == BROAD
    assert answer_form("Who is the better leader?", "comparison") == BROAD


def test_a_section_is_cut_to_six_sentences_keeping_what_serves_the_question() -> None:
    texts = ["Ann Vole reached the harvest fair at noon.",          # the opening: stays
             "The weather was fine and the stalls were busy.",
             "Ann Vole saw the stolen ring on Edwin's hand.",
             "Children were playing near the well.",
             "He hid it in his sleeve.",                            # leans on the one before
             "A fiddler played three jigs.",
             "Ann Vole told the bailiff about the stolen ring.",
             "Bread was sold by the baker's wife.",
             "Ann Vole went home before dusk."]
    prose = tuple(_ps(t, claims=(i + 1,), new_paragraph=i == 0) for i, t in enumerate(texts))
    cut = capped_prose(prose, storymap.content_words("What did Ann Vole do about the stolen ring?", 3))
    kept = [s.text for s in cut]
    assert len(kept) == 6 and kept[0] == texts[0]
    assert texts[2] in kept and texts[6] in kept and texts[8] in kept
    assert kept == [t for t in texts if t in kept]  # order kept


def later_first(prompt, ids):
    got = two_arcs(prompt, ids)
    got.sections.reverse()
    return got


async def test_narrative_sections_are_told_in_story_order(config, story_map_on) -> None:
    answer, _ = await ask(config, MapModels(later_first))
    assert [s.heading for s in answer.sections][:2] == [
        "A meeting at the hollow gate", "The long road together"]


async def test_a_comparison_keeps_its_sides_in_the_planned_order(config, story_map_on) -> None:
    def sides(prompt, ids):
        got = judged(prompt, ids)
        got.sections.reverse()
        return got
    answer, _ = await ask(config, JudgingModels(sides), question="Compare Ren Ashby and Mira Cole.")
    assert [s.heading for s in answer.sections][:2] == [
        "The long road together", "A meeting at the hollow gate"]


class OffPointLeadModels(MapModels):
    """The short answer's writer first gives a sentence that names the question's
    people but does not answer it; told why, it answers."""

    async def generate(self, prompt, schema):
        if "sentences" in getattr(schema, "model_fields", {}) and \
                "this is the short answer that opens" in prompt:
            self.calls.append(("lead", prompt))
            if "A first draft did not answer the question directly" in prompt:
                return Prose(sentences=[Sentence(
                    text="Old Tam was truly Ren Ashby, who betrayed Mira Cole.", claims=[1])])
            return Prose(sentences=[Sentence(text="Ren Ashby held the keep through the winter.",
                                             claims=[1])])
        return await super().generate(prompt, schema)


class GuidedLeadModels(MapModels):
    """The short answer's writer opens with the fact that best matches the answer
    it is told (as a writer given the planned answer does)."""

    async def generate(self, prompt, schema):
        if "sentences" in getattr(schema, "model_fields", {}) and \
                "this is the short answer that opens" in prompt:
            self.calls.append(("lead", prompt))
            told = set(re.findall(r"\w+", prompt.split("What the story shows", 1)[1]
                                  .split(")", 1)[0].casefold()))
            quotes = re.findall(r"^\s+quote: (.*)$", prompt.split("Facts:")[-1], re.M)
            best = max(range(len(quotes)),
                       key=lambda i: len(told & set(re.findall(r"\w+", quotes[i].casefold()))))
            return Prose(sentences=[Sentence(text=self.sentence(quotes[best]), claims=[best + 1])])
        return await super().generate(prompt, schema)


def revealed(prompt, ids):
    """Sections that tell the long cover story first; the answer rests on the reveal."""
    got = two_arcs(prompt, ids)
    got.answer = storymap.MapAnswer(text="Old Tam is truly Ren Ashby.",
                                    beats=[_beat_line(prompt, "LATEBEAT")])
    return got


async def test_an_identity_question_s_short_answer_states_the_real_identity(
        config, story_map_on) -> None:
    scripted = GuidedLeadModels(revealed)
    answer, _ = await ask(config, scripted, question="Who is Old Tam really?")
    lead = scripted.prompts("lead")[0]
    # Told the selection's answer, and given the reveal's own passage.
    assert "What the story shows" in lead and "Old Tam is truly Ren Ashby." in lead
    assert "MARK-hb1-3" in lead.split("Facts:")[-1]
    assert "truly Ren Ashby" in answer.short_answer[0].text


async def test_a_sentence_that_only_shares_a_name_never_stays_the_short_answer(
        config, story_map_on) -> None:
    scripted = OffPointLeadModels(revealed)
    scripted.not_direct = ("held the keep",)
    answer, _ = await ask(config, scripted, question="Who is Old Tam really?")
    assert scripted.prompts("direct")
    texts = [s.text for s in answer.short_answer]
    assert "Ren Ashby held the keep through the winter." not in texts
    assert texts[0] == "Old Tam was truly Ren Ashby, who betrayed Mira Cole."


class UncheckedLeadModels(MapModels):
    """The short answer's first draft fails the check; told so, the next stands."""

    async def generate(self, prompt, schema):
        if "sentences" in getattr(schema, "model_fields", {}) and \
                "this is the short answer that opens" in prompt:
            self.calls.append(("lead", prompt))
            if "did not stand the check" in prompt:
                return Prose(sentences=[Sentence(text="Old Tam was truly Ren Ashby.", claims=[1])])
            return Prose(sentences=[Sentence(text="Old Tam was a king in the far north.",
                                             claims=[1])])
        return await super().generate(prompt, schema)


async def test_a_short_answer_that_fails_the_check_is_written_once_more(
        config, story_map_on) -> None:
    scripted = UncheckedLeadModels(revealed, reject=("far north",))
    answer, _ = await ask(config, scripted, question="Who is Old Tam really?")
    assert len(scripted.prompts("lead")) == 2
    assert answer.short_answer[0].text == "Old Tam was truly Ren Ashby."


async def test_a_settled_question_has_no_case_against(config, story_map_on) -> None:
    def settled(prompt, ids):
        got = judged(prompt, ids)
        got.settled = True  # the story settles it: a position and counter are not kept
        return got
    answer, _ = await ask(config, JudgingModels(settled), question="Who is Old Tam really?")
    assert answer.template == "storymap"
    assert not any(s.heading in storymap.WEIGH_HEADING.values() for s in answer.sections)
    assert not any("hide who he is" in p.text for s in answer.sections for p in s.prose)
    assert answer.short_answer[0].kind == "fact"


async def test_a_narrow_question_gets_the_sections_its_plan_needs_and_no_cap_cuts_one(
        config, story_map_on) -> None:
    def one(prompt, ids):
        return MapSelection(answerable=True, scope="One scene shows where they met.",
                            answer=storymap.MapAnswer(text="At the hollow gate.",
                                                      beats=[_beat_line(prompt, "greets")]),
                            sections=[MapSection(heading="At the hollow gate", focus="f",
                                                 beats=[_beat_line(prompt, "greets")])])

    def three(prompt, ids):
        got = two_arcs(prompt, ids)
        got.sections.append(MapSection(heading="An extra arc", focus="More.",
                                       beats=[_beat_line(prompt, "EARLYBEAT")]))
        return got
    question = "Where did Old Tam meet Mira Cole?"
    narrow, _ = await ask(config, MapModels(one), question=question)
    assert len([s for s in narrow.sections if s.title != storymap.PIECE_TITLE]) == 1
    # No cap by the question's form: a plan of three keeps its three.
    wide, _ = await ask(config, MapModels(three), question=question)
    assert len([s for s in wide.sections if s.title != storymap.PIECE_TITLE]) == 3


async def test_an_answer_beat_no_section_holds_joins_the_nearest_section(
        config, story_map_on, monkeypatch) -> None:
    monkeypatch.setattr(storymap, "keyword_candidates", lambda *a, **k: ([], []))

    def apart(prompt, ids):
        return MapSelection(answerable=True,
                            answer=storymap.MapAnswer(text="Old Tam is truly Ren Ashby.",
                                                      beats=[_beat_line(prompt, "LATEBEAT")]),
                            sections=[MapSection(heading="At the hollow gate", focus="f",
                                                 beats=[_beat_line(prompt, "greets")])])
    scripted = GuidedLeadModels(apart)
    answer, _ = await ask(config, scripted, question="Who is Old Tam really?")
    assert len(scripted.prompts("claims")) >= 1 and "MARK-hb1-3" in scripted.prompts("claims")[0]
    assert "truly Ren Ashby" in answer.short_answer[0].text


async def test_a_relationship_question_names_the_relationship_first(config, story_map_on) -> None:
    scripted = MapModels(two_arcs)
    await ask(config, scripted, question="How is Old Tam connected to Mira Cole?")
    lead = [p for p in scripted.prompts("write") if "this is the short answer that opens" in p]
    flat = " ".join(lead[0].split())
    assert "The first sentence names the relationship itself" in flat
    assert "State it plainly when the facts state it" in flat


# --- round 4: the best answer moves up, echoes go, two people together, rarer words first ------

from lore.query.models import AnswerSection  # noqa: E402
from lore.query.storymap import (  # noqa: E402
    co_mentions, drop_echoes, pair_names,
)


def _section(*sentences, heading="H", title="") -> AnswerSection:
    prose = tuple(sentences)
    return AnswerSection(heading=heading, prose=prose, text=" ".join(s.text for s in prose),
                         claims_start=1, claims_end=9, title=title)


def test_a_body_sentence_echoing_the_short_answer_goes_unless_it_opens_its_section() -> None:
    short = (ProseSentence(text="Edwin Tarr is Ann Vole's former employer.", claims=(1,),
                           passages=(1,), short=True),)
    opener = _ps("Edwin Tarr was Ann Vole's employer at the mill.", claims=(1,), new_paragraph=True)
    echo = ProseSentence(text="Ann Vole had worked for Edwin Tarr as her employer.", claims=(2,),
                         passages=(1,))
    other = _ps("Ann Vole left the mill in the winter.", claims=(3,))
    (after,) = drop_echoes([_section(opener, echo, other)], short)
    assert [p.text for p in after.prose] == [opener.text, other.text]


def test_a_relationship_question_finds_the_moments_naming_both(config) -> None:
    story, _ = _map(config)
    pair = pair_names(story, ["h_ren", "h_mira"])
    assert [i for i, _ in pair] == ["h_ren", "h_mira"]
    both = co_mentions(story, pair)
    assert any("greets Mira Cole" in b.text for b in both)
    assert all(("Mira" in b.text or "h_mira" in b.entity_ids) for b in both)


def test_passages_naming_both_are_found_by_keyword(config) -> None:
    from lore.query.keyword import KeywordIndex
    with open_stores(config) as s:
        index = KeywordIndex(s.conn)
        got = index.search_together([["tam"], ["mira", "cole"]], 10)
        index.close()
    assert {c for c, _, _ in got} >= {"hb1:1:0", "hb1:2:0"}
    assert "hb2:2:0" not in {c for c, _, _ in got}


def test_the_selection_is_told_to_follow_a_surname_title_or_role(config) -> None:
    story, _ = _map(config)
    flat = " ".join(storymap.selection_prompt("Who was the colonel?", story).split())
    assert "names a person by a surname, a title or a role" in flat
    assert "give such a link as a connection (an inference)" in flat


async def test_a_relationship_answer_reads_the_moments_naming_both_first(
        config, story_map_on) -> None:
    def one_arc(prompt, ids):
        return MapSelection(answerable=True, sections=[MapSection(
            heading="Ren keeps the keep", focus="Ren's winter.",
            beats=[_beat_line(prompt, "SEQUELBEAT")])])
    scripted = MapModels(one_arc)
    answer, _ = await ask(config, scripted, question="How is Ren Ashby connected to Mira Cole?")
    selection = " ".join(scripted.prompts("selection")[0].split())
    assert "These beats name both Ren Ashby and Mira Cole" in selection
    first_claims = scripted.prompts("claims")[0]
    assert "Question: How is Ren Ashby connected to Mira Cole?" in first_claims
    assert "MARK-hb1-1" in first_claims  # the meeting that names both was added to section 1


async def test_a_counter_case_restating_a_ground_is_left_out(config, story_map_on) -> None:
    def restating(prompt, ids):
        got = judged(prompt, ids)
        got.counter = MapConnection(conclusion="Old Tam walked the long road with Mira Cole.",
                                    beats=got.counter.beats)
        return got
    answer, _ = await ask(config, JudgingModels(restating), question="Is Ren Ashby a good man?")
    assert answer.template == "storymap"
    assert answer.sections[-1].heading != "The case against"


# --- what the answer never says, and how long it is ------------------------------------------

@pytest.mark.parametrize("text,dropped", [
    ("The facts do not name where Mira was born.", True),
    ("The passage names no sister of hers.", True),
    ("The story never says outright who the stranger is.", True),
    ("This text does not give his age.", True),
    ("The story so far is silent on the ring.", True),
    ("Mira tells the story of the flood.", False),
    ("The book of hours lies open on the table.", False),
    ("The passage under the keep leads to the river.", False)])
def test_a_sentence_saying_what_the_source_does_not_say_is_found(text, dropped) -> None:
    assert bool(storymap.ABOUT_THE_SOURCE.search(text)) is dropped


class AbsentSection(MapModels):
    """Every section's writer opens with what the facts do not give."""

    async def generate(self, prompt, schema):
        got = await super().generate(prompt, schema)
        if ("sentences" in getattr(schema, "model_fields", {})
                and "this is the short answer that opens" not in prompt and got.sentences):
            got.sentences.insert(0, Sentence(text="The facts do not describe how they met.",
                                             claims=[1]))
        return got


async def test_a_section_never_says_what_the_facts_do_not_give(config, story_map_on) -> None:
    answer, _ = await ask(config, AbsentSection(two_arcs))
    assert answer.template == "storymap"
    assert "do not describe" not in answer.text
    assert all("do not describe" not in p.text for s in answer.sections for p in s.prose)


def _identity(prompt, ids):
    selection = two_arcs(prompt, ids)
    selection.identity = True
    return selection


async def test_who_someone_really_is_is_guarded_by_its_length_not_its_sections(
        config, story_map_on, monkeypatch) -> None:
    arcs = ("A meeting at the hollow gate", "The long road together")
    answer, _ = await ask(config, MapModels(two_arcs))
    assert [s.heading for s in answer.sections if s.heading in arcs] == list(arcs)
    # Who someone really is: once the answer holds IDENTITY_CLAIMS claims, no
    # further section is written.
    monkeypatch.setattr(storymap, "IDENTITY_CLAIMS", 1)
    answer, events = await ask(config, MapModels(_identity))
    told = [s for s in answer.sections if s.heading in arcs]
    assert [s.heading for s in told] == [arcs[0]]
    assert told[0].claims_end - told[0].claims_start + 1 <= 1
    assert not any(e.get("type") == "section" and e.get("state") == "skipped" for e in events)


async def test_a_question_asking_where_has_its_short_answer_name_the_place(
        config, story_map_on) -> None:
    scripted = MapModels(two_arcs)
    await ask(config, scripted, question="Where did Mira Cole meet Old Tam?")
    short = [p for p in scripted.prompts("write") if "this is the short answer that opens" in p]
    assert short and "The question asks where" in short[0]
    scripted = MapModels(two_arcs)
    await ask(config, scripted)
    short = [p for p in scripted.prompts("write") if "this is the short answer that opens" in p]
    assert short and "The question asks where" not in short[0]
    assert "names no place does not answer a question asking where" in " ".join(
        storymap.DIRECT_PROMPT.split())
