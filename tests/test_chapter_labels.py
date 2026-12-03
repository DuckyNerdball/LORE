"""Passages shown to a model are labelled with the book's own chapter number (the
reader's numbering, front matter not counted: registry.story_chapters), never the
raw chapter_seq. A book known only by title keeps its chapter_seq."""
from __future__ import annotations

from lore.db.sqlite import open_db
from lore.ingest.registry import book_rows
from lore.query.models import BookInfo, Claim, EdgeRow, Evidence, Passage
from lore.query.position import chapter_words, order_passages
from lore.query.synthesize import _build_prompt, faithfulness_prompt
from lore.query.write import writer_prompt

# chapter_seq -> the book's own chapter number: seq 3 is front matter.
INFO = BookInfo(title="The Long Night", chapters=((5, 1), (6, 2), (9, 3)))
BOOKS = {"bk": INFO}
P = Passage(n=1, chunk_id="bk:9:0", book_id="bk", chapter_seq=9, text="Ann Vole crossed the ford at dusk.")


def test_a_position_is_labelled_with_the_book_s_own_chapter_number() -> None:
    order = order_passages([P], BOOKS)
    assert order.positions[1].label() == "The Long Night, chapter 3"
    assert order.positions[1].chapter == 9  # ordering still reads chapter_seq


def test_a_chapter_outside_the_story_has_no_number_and_a_title_only_book_keeps_its_seq() -> None:
    front = Passage(n=2, chunk_id="bk:3:0", book_id="bk", chapter_seq=3, text="Contents")
    assert order_passages([front], BOOKS).positions[2].label() == "The Long Night"
    assert order_passages([P], {"bk": BookInfo(title="X")}).positions[1].label() == "X, chapter 9"
    assert chapter_words(BOOKS, "bk", 9) == ", chapter 3"
    assert chapter_words(BOOKS, "bk", 3) == ""
    assert chapter_words({}, "bk", 9) == ", chapter 9"


def test_every_prompt_shows_the_book_s_chapter_number() -> None:
    edge = EdgeRow(subject="Ann Vole", predicate="CROSSES", predicate_raw="crossed",
                   object="the ford", evidence="", confidence=1.0, book_id="bk",
                   chapter_seq=9, chunk_id="bk:9:0")
    evidence = Evidence(edges=(edge,), passages=(P,), truncated=False)
    claim = Claim(text="Ann Vole crossed the ford.", passage=1, quote="Ann Vole crossed the ford")
    prompts = [_build_prompt("Where did Ann go?", evidence, {"bk": "The Long Night"}, books=BOOKS),
               faithfulness_prompt([claim], [P], {"bk": "The Long Night"}, books=BOOKS),
               writer_prompt("Where did Ann go?", [], [claim], [P], {"bk": "The Long Night"}, BOOKS)]
    for prompt in prompts:
        assert "chapter 3" in prompt and "chapter 9" not in prompt, prompt


def test_book_rows_carries_each_book_s_chapter_numbers(tmp_path) -> None:
    conn = open_db(tmp_path / "lore.db")
    conn.execute("INSERT INTO books (id, title, file_path) VALUES ('bk', 'The Long Night', 'x')")
    for i, seq in enumerate((4, 7, 7, 12)):
        conn.execute("INSERT INTO chunks (id, book_id, chapter_seq, scene_seq, seq, text)"
                     " VALUES (?, 'bk', ?, 0, ?, 't')", (f"bk:{seq}:{i}", seq, i))
    conn.commit()
    info = book_rows(conn)["bk"]
    assert info.chapter_number(7) == 2 and info.chapter_number(12) == 3
    assert info.chapter_number(5) is None
