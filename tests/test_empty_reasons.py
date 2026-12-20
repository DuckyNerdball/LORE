"""An empty answer says why: the reason is in the answer data (the search
result the UI and the trace carry) and in one WARNING line of the server log."""
import logging
from dataclasses import replace

from lore.mcp.shapes import to_search_result
from lore.query.agent import RELEVANCE_FLOOR, answer_question
from lore.query.models import EmptyReason
from lore.query.synthesize import Synthesis
from tests.test_query_agent import EDGE, SEED_ROW, FakeKuzu, FakeLance, _conn, _local


class NoEntities(FakeKuzu):
    """A graph with no entity at all: nothing to seed from."""

    def execute(self, cypher, params=None):
        return []

    def entity_counts(self):
        return {}


class Unlinked(NoEntities):
    """Entities exist for the book, but the passages found mention none of them."""

    def entity_counts(self):
        return {"b1": 4}


def near(distance=0.1):
    return {**SEED_ROW, "_distance": distance}


async def test_nothing_over_the_floor_names_the_best_score_the_floor_and_the_model(tmp_path, caplog):
    conn = _conn(tmp_path)
    _, models = _local()
    models = replace(models, embed_model="nomic-embed-text-v1")
    far = near(2 * (1 - 0.58))
    with caplog.at_level(logging.WARNING, logger="lore.query.agent"):
        answer = await answer_question(conn, FakeKuzu(EDGE), FakeLance([far]), "q", models)
    reason = answer.empty_reason
    assert answer.mode == "empty"
    assert (reason.kind, reason.floor, reason.embed_model) == (
        "below_floor", RELEVANCE_FLOOR, "nomic-embed-text-v1")
    assert reason.best == 0.58
    lines = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(lines) == 1
    assert "below_floor" in lines[0].getMessage() and "best=0.58" in lines[0].getMessage()
    assert "nomic-embed-text-v1" in lines[0].getMessage()


async def test_no_passages_in_scope(tmp_path):
    conn = _conn(tmp_path)
    _, models = _local()
    answer = await answer_question(conn, FakeKuzu(EDGE), FakeLance([]), "q", models)
    assert answer.empty_reason.kind == "no_passages"


async def test_no_entities_in_the_graph(tmp_path):
    conn = _conn(tmp_path)
    _, models = _local()
    answer = await answer_question(conn, NoEntities([]), FakeLance([near()]), "q", models)
    assert answer.mode == "empty" and answer.empty_reason.kind == "no_entities"


async def test_passages_not_tied_to_an_entity(tmp_path):
    conn = _conn(tmp_path)
    _, models = _local()
    answer = await answer_question(conn, Unlinked([]), FakeLance([near()]), "q", models)
    assert answer.mode == "empty" and answer.empty_reason.kind == "not_linked"


async def test_passages_found_but_the_model_kept_no_claim(tmp_path):
    conn = _conn(tmp_path)
    _, models = _local(synthesis=Synthesis(claims=[], can_answer=False))
    answer = await answer_question(conn, FakeKuzu(EDGE), FakeLance([near()]), "q", models)
    assert answer.empty_reason.kind == "no_claims" and answer.empty_reason.passages


async def test_an_answered_question_has_no_reason(tmp_path, caplog):
    conn = _conn(tmp_path)
    _, models = _local()
    with caplog.at_level(logging.WARNING, logger="lore.query.agent"):
        answer = await answer_question(conn, FakeKuzu(EDGE), FakeLance([near()]), "q", models)
    assert answer.claims and answer.empty_reason is None
    assert not [r for r in caplog.records if r.levelno == logging.WARNING]


def test_the_reason_reaches_the_search_result_the_ui_and_the_trace_keep(tmp_path):
    reason = EmptyReason("below_floor", best=0.58, floor=0.62, embed_model="m")
    result = to_search_result(
        replace(_empty_answer(), empty_reason=reason), {}).model_dump()
    assert result["empty_reason"] == {"kind": "below_floor", "best": 0.58, "floor": 0.62,
                                      "embed_model": "m", "model": None, "passages": None}


def test_the_log_line_holds_facts_only():
    line = EmptyReason("no_claims", model="qwen", passages=5).summary()
    assert line == "no_claims model=qwen passages=5"


def _empty_answer():
    from lore.query.models import Answer
    return Answer(text="x", passages=(), mode="empty", template=None, note=None)
