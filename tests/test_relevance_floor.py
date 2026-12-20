"""The relevance floor is measured per library and embedding model from
off-topic probes: v1.5-like scores land near the old fixed 0.62, a model that
scores everything lower gets a lower floor under which its real questions pass."""
import math
from dataclasses import replace
from pathlib import Path

import pytest

from lore.db.sqlite import open_db
from lore.extract.embed import QUERY_PREFIX
from lore.query import floor as floor_module
from lore.query.agent import answer_question
from lore.query.floor import (
    DEFAULT_FLOOR, MAX_FLOOR, MIN_CHUNKS, MIN_FLOOR, OFF_TOPIC_PROBES, floor_from, library_floor,
)
from tests.test_query_agent import EDGE, SEED_ROW, FakeKuzu, _local
from tests.worlds_fixtures import unit

DIM = 768


def at(cos: float, k: int) -> list[float]:
    """A unit vector whose cosine to unit(0) is `cos` (k >= 1 picks the orthogonal part)."""
    v = [0.0] * DIM
    v[0], v[k] = cos, math.sqrt(1 - cos * cos)
    return v


class Lance:
    """Every passage lies along unit(0); distance is squared L2, as LanceDB's."""

    def __init__(self, n: int = MIN_CHUNKS):
        self.rows = [{**SEED_ROW, "chunk_id": f"b1:1:{i}"} for i in range(n)]

    def search_chunks(self, vector, limit=5):
        d = 2 * (1 - sum(a * b for a, b in zip(vector, unit(0))))
        return [{**r, "_distance": d} for r in self.rows[:limit]]

    def chunk_vectors(self, chunk_ids):
        return {c: unit(0) for c in chunk_ids}


def embedder(probe_cos: float, question_cos: float, calls: list | None = None):
    """A fake embedding model: every off-topic probe scores `probe_cos` against
    the library, any other question `question_cos`."""
    async def embed(texts):
        if calls is not None:
            calls.append(list(texts))
        return [at(probe_cos if t[len(QUERY_PREFIX):] in OFF_TOPIC_PROBES else question_cos,
                   1 + i) for i, t in enumerate(texts)]
    return embed


V15 = dict(probe_cos=0.568, question_cos=0.74)   # Holmes with v1.5: off-topic best 0.568
V1 = dict(probe_cos=0.40, question_cos=0.58)     # a v1 GGUF: everything scores lower


def library(tmp_path: Path, chunks: int = MIN_CHUNKS):
    conn = open_db(tmp_path / "lore.db")
    conn.execute("INSERT INTO books (id, title, author, source, file_path, status)"
                 " VALUES ('b1', 'T', NULL, 'upload', '/x', 'chunked')")
    for i in range(chunks):
        conn.execute("INSERT INTO chunks (id, book_id, chapter_seq, scene_seq, seq, text)"
                     " VALUES (?, 'b1', 1, 0, ?, 'text')", (f"b1:1:{i}", i))
    conn.commit()
    return conn


def test_floor_from_keeps_the_original_margin_and_stays_in_range():
    assert floor_from([0.568, 0.508]) == 0.62          # Holmes, v1.5
    assert floor_from([0.0]) == MIN_FLOOR
    assert floor_from([0.99]) == MAX_FLOOR


async def test_a_v15_like_model_lands_near_the_old_fixed_floor(tmp_path):
    conn = library(tmp_path)
    floor = await library_floor(conn, Lance(), embedder(**V15), "nomic-embed-text")
    assert floor.calibrated and abs(floor.value - 0.62) < 0.005
    assert len(floor.off_topic) == len(OFF_TOPIC_PROBES)


async def test_a_lower_scoring_model_gets_a_lower_floor(tmp_path):
    conn = library(tmp_path)
    floor = await library_floor(conn, Lance(), embedder(**V1), "nomic-embed-text-v1")
    assert floor.value == pytest.approx(0.452, abs=0.005)


async def test_it_is_stored_and_measured_again_only_when_the_model_or_the_books_change(tmp_path):
    conn, calls = library(tmp_path), []
    embed = embedder(**V15, calls=calls)
    first = await library_floor(conn, Lance(), embed, "m1")
    again = await library_floor(conn, Lance(), embed, "m1")
    assert not first.cached and again.cached and again.value == first.value
    assert len(calls) == 1                               # one batch of probes, no LLM
    await library_floor(conn, Lance(), embed, "m2")      # another model
    assert len(calls) == 2
    conn.execute("INSERT INTO chunks (id, book_id, chapter_seq, scene_seq, seq, text)"
                 " VALUES ('b1:2:0', 'b1', 2, 0, 0, 'more')")
    await library_floor(conn, Lance(), embed, "m2")      # a book's passages changed
    assert len(calls) == 3


@pytest.mark.parametrize("model, chunks, why", [
    (None, MIN_CHUNKS, "unknown"), ("m", MIN_CHUNKS - 1, "fewer"), ("m", 0, "fewer")])
async def test_it_falls_back_to_the_default_when_it_cannot_be_measured(tmp_path, model, chunks, why):
    floor = await library_floor(library(tmp_path, chunks), Lance(), embedder(**V15), model)
    assert (floor.value, floor.calibrated) == (DEFAULT_FLOOR, False) and why in floor.reason


async def test_a_failing_embedder_falls_back_without_raising(tmp_path):
    async def broken(texts):
        raise ConnectionError("down")
    floor = await library_floor(library(tmp_path), Lance(), broken, "m")
    assert floor.value == DEFAULT_FLOOR and not floor.calibrated


async def test_a_read_only_library_is_measured_without_storing(tmp_path):
    library(tmp_path).close()
    import sqlite3
    ro = sqlite3.connect(f"file:{tmp_path / 'lore.db'}?mode=ro", uri=True)
    floor = await library_floor(ro, Lance(), embedder(**V15), "m")
    assert floor.calibrated


def _models(embed_model, **scores):
    _, models = _local()
    return replace(models, embed=embedder(**scores), embed_model=embed_model)


async def test_the_real_question_passes_after_calibration_but_not_under_the_fixed_floor(tmp_path):
    # The v1-like model scores the real question 0.58: under 0.62, over its calibrated 0.45.
    conn = library(tmp_path)
    fixed = await answer_question(conn, FakeKuzu(EDGE), Lance(), "who is Vin", _models(None, **V1))
    assert fixed.mode == "empty" and fixed.empty_reason.kind == "below_floor"
    assert fixed.empty_reason.best == pytest.approx(0.58, abs=0.001)
    assert fixed.empty_reason.floor == DEFAULT_FLOOR
    answered = await answer_question(conn, FakeKuzu(EDGE), Lance(), "who is Vin",
                                     _models("v1", **V1))
    assert answered.mode != "empty" and answered.passages


async def test_nonsense_is_still_empty_after_calibration(tmp_path):
    conn = library(tmp_path)
    answer = await answer_question(conn, FakeKuzu(EDGE), Lance(), "zqxjkv",
                                   _models("v1", probe_cos=0.40, question_cos=0.40))
    assert answer.mode == "empty" and answer.empty_reason.floor == pytest.approx(0.452, abs=0.005)
    assert answer.empty_reason.embed_model == "v1"


def test_every_use_of_the_floor_goes_through_the_accessor():
    src = (Path(floor_module.__file__).parents[1] / "query" / "agent.py").read_text()
    uses = [ln for ln in src.splitlines()
            if "RELEVANCE_FLOOR" in ln and not ln.lstrip().startswith("#")]
    assert uses == ["RELEVANCE_FLOOR = floor_module.DEFAULT_FLOOR"]
