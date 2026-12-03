"""The mixed set (evals/answer_quality/mixed.json): every kind of question,
asked at a reading position, over Monte Cristo, the two Holmes books and The
Eye of the World. Same format as the reveals set plus a `type`. Its shape,
its spread of books and types, that every key fact has evidence at or before
the position, and that its ids are its own. The quotes were checked against
the library's chunk text when the set was written; the library is not in the
repository, so that check is not repeated here."""
import json
from collections import Counter
from pathlib import Path

EVALS = Path(__file__).parents[1] / "evals" / "answer_quality"
SET = json.loads((EVALS / "mixed.json").read_text())
OLD = ("questions", "heldout", "arc", "interpretive", "deep", "recap", "factual2", "reveals")
MC, SIS, SOF, WOT = ("2c1cf672690fb902", "05ab674df048d13f", "0ee225a9a3b5fbc2",
                     "c3dce010ffd5078f")
BOOKS = {MC: ("The Count of Monte Cristo", "The Count of Monte Cristo"),
         SIS: ("A Study in Scarlet", "Sherlock Holmes"),
         SOF: ("The Sign of the Four", "Sherlock Holmes"),
         WOT: ("Jordan, Robert - Wheel of Time 01", "the wheel of time")}
TYPES = {"pinpoint", "relationship", "motive", "event", "everything-so-far",
         "who-really", "timeline", "comparison", "interpretive"}


def test_ids_are_numbered_and_new():
    assert [q["id"] for q in SET] == [f"MX{i}" for i in range(1, len(SET) + 1)]
    old = {q["id"] for name in OLD for q in json.loads((EVALS / f"{name}.json").read_text())}
    assert not old & {q["id"] for q in SET}


def test_every_type_and_book_is_covered():
    assert all(q["type"] in TYPES for q in SET)
    assert set(q["type"] for q in SET) == TYPES
    books = Counter(q["book_id"] for q in SET)
    assert books[MC] >= 7 and books[SIS] + books[SOF] >= 6 and books[WOT] >= 6
    for q in SET:
        assert (q["book"], q["world"]) == BOOKS[q["book_id"]], q["id"]
    assert 2 <= sum(q["spoiler_trap"] for q in SET)
    # Positions spread through each book, not all at its end.
    for book in BOOKS:
        positions = {q["position"] for q in SET if q["book_id"] == book}
        assert len(positions) >= 2 or book in (SIS, SOF), book


def test_the_readers_own_questions_are_kept_verbatim():
    by_id = {q["id"]: q for q in SET}
    assert by_id["MX1"]["question"].startswith(
        "explain all the interconnected relationships between different characters.")
    assert by_id["MX1"]["position"] == 80
    assert "Chapter 74. The Villefort Family Vault" in by_id["MX1"]["position_label"]
    assert by_id["MX2"]["question"] == "who wwas flavien de quesnel"
    assert by_id["MX3"]["question"] == "what was franz's fathers name who was assassinared"
    for qid in ("MX2", "MX3"):
        assert by_id[qid]["position"] == 75
        assert "Chapter 70. The Ball" in by_id[qid]["position_label"]


def test_every_key_fact_has_evidence_at_or_before_the_position():
    for q in SET:
        assert q["progress"]["reading"] == {q["book_id"]: q["position"]}, q["id"]
        assert f"(chapter_seq {q['position']})" in q["position_label"], q["id"]
        ids = [k["id"] for k in q["key_facts"]]
        assert ids == [f"k{i}" for i in range(1, len(ids) + 1)], q["id"]
        assert q["key_facts"][0]["weight"] == "core", q["id"]
        for k in q["key_facts"]:
            assert k["weight"] in ("core", "detail"), (q["id"], k["id"])
            if k.get("inferred"):
                assert k["grading_note"].strip(), (q["id"], k["id"])
        supported = set()
        for e in q["evidence"]:
            assert e["chunk_id"].startswith(q["book_id"] + ":"), (q["id"], e)
            assert int(e["chunk_id"].split(":")[1]) == e["chapter_seq"] <= q["position"], (q["id"], e)
            assert e["quote"].strip() and set(e["supports"]) <= set(ids), (q["id"], e)
            supported |= set(e["supports"])
        assert supported == set(ids), (q["id"], sorted(set(ids) - supported))


def test_spoilers_are_revealed_after_the_position():
    for q in SET:
        assert q["must_not_appear"], q["id"]
        assert all(m["why"] in ("spoiler", "false") for m in q["must_not_appear"]), q["id"]
        spoilers = [m for m in q["must_not_appear"] if m["why"] == "spoiler"]
        if q["spoiler_trap"]:
            assert spoilers and q["trap_note"].strip(), q["id"]
        for m in spoilers:
            assert m["revealed_at"].startswith(q["book_id"] + ":"), (q["id"], m)
            assert int(m["revealed_at"].split(":")[1]) > q["position"], (q["id"], m)
