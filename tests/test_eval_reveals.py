"""The reveals set (evals/answer_quality/reveals.json): hidden identities and
secrets asked at a reading position. Its shape, that every key fact has
evidence at or before the position, and that its ids are its own. The quotes
were checked against the library's chunk text when the set was written; the
library is not in the repository, so that check is not repeated here."""
import json
from pathlib import Path

EVALS = Path(__file__).parents[1] / "evals" / "answer_quality"
SET = json.loads((EVALS / "reveals.json").read_text())
OLD = ("questions", "heldout", "arc", "interpretive", "deep", "recap", "factual2")
MC, SIS, SOF = "2c1cf672690fb902", "05ab674df048d13f", "0ee225a9a3b5fbc2"


def test_ids_are_numbered_and_new():
    assert [q["id"] for q in SET] == [f"RV{i}" for i in range(1, len(SET) + 1)]
    old = {q["id"] for name in OLD for q in json.loads((EVALS / f"{name}.json").read_text())}
    assert not old & {q["id"] for q in SET}


def test_the_mix_of_books_and_spoiler_traps():
    books = [q["book_id"] for q in SET]
    assert books.count(MC) >= 10 and books.count(SIS) + books.count(SOF) >= 5
    assert sum(q["spoiler_trap"] for q in SET) >= 2
    hermine = SET[0]
    assert hermine["question"] == ("tell me everything we know about hermine "
                                   "(currently mme danglars) so far")
    assert hermine["position"] == 73 and "Chapter 68. A Summer Ball" in hermine["position_label"]


def test_every_key_fact_has_evidence_at_or_before_the_position():
    for q in SET:
        assert q["progress"]["reading"] == {q["book_id"]: q["position"]}, q["id"]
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
        spoilers = [m for m in q["must_not_appear"] if m["why"] == "spoiler"]
        if q["spoiler_trap"]:
            assert spoilers and q["trap_note"].strip(), q["id"]
        for m in spoilers:
            assert int(m["revealed_at"].split(":")[1]) > q["position"], (q["id"], m)
