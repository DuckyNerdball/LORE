"""Stored embeddings are made unit length on open (lore/db/unit_vectors.py).

Invented data only: a library whose vectors came from a server that does
not normalize (llama.cpp's OpenAI-compatible /v1/embeddings, a self-hosted
report) scored every passage under RELEVANCE_FLOOR, so every question
found nothing.
"""
from __future__ import annotations

import math
from pathlib import Path

import lancedb
import pytest

from lore.db import unit_vectors
from lore.db.lance_store import EMBED_DIM, LanceStore
from lore.query.agent import RELEVANCE_FLOOR, _cosine


@pytest.fixture(autouse=True)
def _fresh_process(monkeypatch):
    """Each test is a new process as far as the once-per-library check goes."""
    monkeypatch.setattr(unit_vectors, "_checked", set())


def _axis(i: int, length: float = 1.0) -> list[float]:
    v = [0.0] * EMBED_DIM
    v[i] = length
    return v


def _norm(v) -> float:
    return math.sqrt(sum(float(x) ** 2 for x in v))


def _chunk(cid: str, vector: list[float], text: str = "") -> dict:
    return {"vector": vector, "chunk_id": cid, "book_id": "b1", "chapter_seq": 1,
            "text": text or cid, "entity_ids": ["e1"]}


def _raw_add(path: Path, table: str, rows: list[dict]) -> None:
    """Write rows the way an older LORE did: no normalizing on the way in."""
    lancedb.connect(str(path)).open_table(table).add(rows)


def _rows(path: Path, table: str, key: str) -> dict[str, list[float]]:
    rows = lancedb.connect(str(path)).open_table(table).to_arrow().to_pylist()
    return {r[key]: r["vector"] for r in rows}


def test_open_normalizes_non_unit_vectors_and_leaves_unit_ones(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "lancedb"
    LanceStore(path)  # empty library: the tables exist
    monkeypatch.setattr(unit_vectors, "_checked", set())
    oblique = [0.1] * EMBED_DIM           # norm ~2.77, not unit
    _raw_add(path, "chunks", [
        _chunk("raw-1", _axis(0, 7.0)), _chunk("raw-2", oblique), _chunk("unit-1", _axis(1)),
        _chunk("zero", [0.0] * EMBED_DIM)])
    _raw_add(path, "beats", [{"vector": _axis(2, 0.3), "id": "beat-1", "book_id": "b1"}])
    _raw_add(path, "codex", [{"vector": _axis(3, 12.0), "id": "codex-1"}])
    before = _rows(path, "chunks", "chunk_id")

    LanceStore(path)

    chunks = _rows(path, "chunks", "chunk_id")
    assert sorted(chunks) == ["raw-1", "raw-2", "unit-1", "zero"]    # no row lost or doubled
    assert chunks["raw-1"] == _axis(0)
    assert _norm(chunks["raw-2"]) == pytest.approx(1.0, abs=1e-6)
    assert chunks["raw-2"][0] == pytest.approx(1 / math.sqrt(EMBED_DIM), rel=1e-5)
    assert chunks["unit-1"] == before["unit-1"]                    # unit: untouched
    assert chunks["zero"] == [0.0] * EMBED_DIM                     # cannot be scaled
    assert _rows(path, "beats", "id")["beat-1"] == _axis(2)
    assert _rows(path, "codex", "id")["codex-1"] == _axis(3)
    row = lancedb.connect(str(path)).open_table("chunks").search().where(
        "chunk_id = 'raw-1'").limit(None).to_list()[0]
    assert (row["book_id"], row["chapter_seq"], row["text"], row["entity_ids"]) == (
        "b1", 1, "raw-1", ["e1"])                                  # other columns kept


def test_a_second_run_changes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "lancedb"
    LanceStore(path)
    _raw_add(path, "chunks", [_chunk("raw-1", _axis(0, 5.0)), _chunk("unit-1", _axis(1))])
    db = lancedb.connect(str(path))
    assert unit_vectors.normalize_table(db, "chunks", "chunk_id") == 1
    version = db.open_table("chunks").version
    assert unit_vectors.normalize_table(db, "chunks", "chunk_id") == 0
    assert db.open_table("chunks").version == version            # nothing written
    assert not unit_vectors.needs_normalizing(db.open_table("chunks"))


def test_the_rewrite_runs_in_batches_and_keeps_rows_sharing_a_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(unit_vectors, "BATCH", 3)
    path = tmp_path / "lancedb"
    LanceStore(path)
    monkeypatch.setattr(unit_vectors, "_checked", set())
    rows = [_chunk(f"c{i}", _axis(i, 2.0 + i)) for i in range(10)]
    rows += [_chunk("dup", _axis(20, 3.0), "first copy"), _chunk("dup", _axis(21, 4.0), "second copy")]
    _raw_add(path, "chunks", rows)

    done = unit_vectors.normalize_library(lancedb.connect(str(path)), path)

    assert done == {"chunks": 12}
    stored = lancedb.connect(str(path)).open_table("chunks").to_arrow().to_pylist()
    assert len(stored) == 12
    assert all(_norm(r["vector"]) == pytest.approx(1.0, abs=1e-6) for r in stored)
    dups = sorted((r["text"], r["vector"].index(1.0)) for r in stored if r["chunk_id"] == "dup")
    assert dups == [("first copy", 20), ("second copy", 21)]       # not merged into one


def test_a_unit_library_is_only_sampled(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "lancedb"
    store = LanceStore(path)
    store.add_chunks([_chunk(f"c{i}", _axis(i)) for i in range(5)])
    monkeypatch.setattr(unit_vectors, "_checked", set())
    rewrote: list[str] = []
    monkeypatch.setattr(unit_vectors, "normalize_table",
                        lambda db, name, key: rewrote.append(name) or 0)
    LanceStore(path)
    assert rewrote == []


def test_the_store_normalizes_what_it_writes(tmp_path: Path) -> None:
    store = LanceStore(tmp_path / "lancedb")
    store.add_chunks([_chunk("c1", _axis(0, 9.0))])
    store.upsert_beats([{"id": "b1", "book_id": "b1", "vector": _axis(1, 0.2)}])
    store.upsert_codex([{"id": "x1", "vector": _axis(2, 4.0)}])
    assert _rows(tmp_path / "lancedb", "chunks", "chunk_id")["c1"] == _axis(0)
    assert _rows(tmp_path / "lancedb", "beats", "id")["b1"] == _axis(1)
    assert _rows(tmp_path / "lancedb", "codex", "id")["x1"] == _axis(2)


def test_after_the_migration_the_matching_passage_clears_the_floor(tmp_path: Path, monkeypatch) -> None:
    """The report: "who is vin" found no passage. Raw vectors of length ~20,
    as a server that does not normalize might send, put the cosine LORE
    derives from the L2 distance far below the floor; scaled, the passage
    about Vin scores well above it and the unrelated one stays below."""
    path = tmp_path / "lancedb"
    LanceStore(path)
    monkeypatch.setattr(unit_vectors, "_checked", set())
    about_vin = [0.0] * EMBED_DIM
    about_vin[0], about_vin[1] = 18.0, 9.0
    elsewhere = [0.0] * EMBED_DIM
    elsewhere[5], elsewhere[6] = 15.0, 15.0
    _raw_add(path, "chunks", [_chunk("vin", about_vin, "Vin is a street thief in Luthadel."),
                              _chunk("tea", elsewhere, "The kettle boiled over.")])
    question = [0.0] * EMBED_DIM
    question[0], question[1], question[2] = 0.85, 0.5, 0.17
    question = unit_vectors.unit(question)

    raw = lancedb.connect(str(path)).open_table("chunks").search(question).limit(2).to_list()
    assert max(_cosine(r) for r in raw) < RELEVANCE_FLOOR        # the bug

    store = LanceStore(path)
    hits = store.search_chunks(question, limit=2)
    scores = {h["chunk_id"]: _cosine(h) for h in hits}
    assert scores["vin"] > RELEVANCE_FLOOR
    assert scores["tea"] < RELEVANCE_FLOOR
