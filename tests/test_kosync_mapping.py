"""A server position as LORE's: xpointers, pages, the percentage, and real EPUBs."""
from pathlib import Path

from lore.ingest.epub import parse_epub
from lore.ingest.registry import chapter_anchors_of
from lore.kosync.mapping import (
    FINISHED, READING, Target, chapter_at_fraction, chapter_in_unit, page_number, spine_index,
    target,
)
from tests.fixtures import make_epub, make_raw_epub


def test_xpointers():
    assert spine_index("/body/DocFragment[12]/body/div/p[3]/text().45") == 12
    assert spine_index("/body/DocFragment[3].0") == 3
    assert spine_index("/body/DocFragment/body/p[2]/text().0") == 1  # one spine item
    assert spine_index("/body/DocFragment.0") == 1
    assert spine_index("57") is None and spine_index(None) is None
    assert spine_index("/body/DocFragmentX[2]") is None
    assert spine_index("/body/DocFragment[0].0") is None


def test_pages():
    assert page_number("57") == 57 and page_number(12) == 12
    assert page_number("0") is None and page_number("/body/x") is None and page_number(None) is None


def test_percentage_picks_the_chapter_holding_that_point():
    sizes = [(1, 100), (2, 300), (3, 600)]
    assert chapter_at_fraction(sizes, 0.0) == 1
    assert chapter_at_fraction(sizes, 0.05) == 1
    assert chapter_at_fraction(sizes, 0.10) == 2
    assert chapter_at_fraction(sizes, 0.399) == 2
    assert chapter_at_fraction(sizes, 0.4) == 3
    assert chapter_at_fraction(sizes, 1.0) == 3
    assert chapter_at_fraction([], 0.5) is None


def test_a_unit_names_the_chapters_overlapping_it():
    anchors = [(1, 2), (2, 3), (3, 3), (4, 5)]  # chapters 2 and 3 both start in item 3
    assert chapter_in_unit(anchors, 1) == 0          # before the first chapter
    assert chapter_in_unit(anchors, 2) == 1
    assert chapter_in_unit(anchors, 3) == 1          # chapter 1 still runs at its start
    assert chapter_in_unit(anchors, 3, hint=3) == 3  # the percentage picks within item 3
    assert chapter_in_unit(anchors, 3, hint=4) == 3  # ... never past it
    assert chapter_in_unit(anchors, 4) == 3          # item 4 continues chapter 3
    assert chapter_in_unit(anchors, 9) == 4


def test_target_rules():
    sizes = [(1, 10), (2, 10), (3, 10), (4, 10)]
    common = dict(anchors=[(1, 1), (2, 2), (3, 3), (4, 4)], sizes=sizes, last_story=3)
    assert target(progress="/body/DocFragment[2].0", percentage=0.3, anchor_kind="spine",
                  **common) == Target(READING, 2, "spine")
    assert target(progress="/body/DocFragment[3].0", percentage=0.995, anchor_kind="spine",
                  **common).state == FINISHED
    # past the last story chapter: back matter, so finished
    assert target(progress="/body/DocFragment[4].0", percentage=0.9, anchor_kind="spine",
                  **common).state == FINISHED
    # an older book (no chapter starts): the percentage
    assert target(progress="/body/DocFragment[4].0", percentage=0.30, anchor_kind=None,
                  anchors=[], sizes=sizes, last_story=None) == Target(READING, 2, "percentage")
    # a progress LORE cannot read falls back to the percentage too
    assert target(progress="garbage", percentage=0.55, anchor_kind="spine",
                  **common) == Target(READING, 3, "percentage")
    assert target(progress="garbage", percentage=None, anchor_kind="spine", **common) is None
    # PDF pages
    pdf = dict(anchors=[(1, 1), (2, 16), (3, 31)], sizes=sizes[:3], last_story=3)
    assert target(progress="20", percentage=0.4, anchor_kind="page", **pdf) == Target(READING, 2, "page")
    assert target(progress="16", percentage=None, anchor_kind="page", **pdf) == Target(READING, 1, "page")


def test_a_multi_spine_epub_counts_the_nav_document(tmp_path: Path):
    # make_epub puts the nav document first in the spine: chapters are items 2, 3, 4.
    path = make_epub(tmp_path / "b.epub", title="T", author="A", chapters=[
        ("One", "<p>Alpha text.</p>"), ("Two", "<p>Beta text.</p>"), ("Three", "<p>Gamma.</p>")])
    book = parse_epub(path)
    assert chapter_anchors_of(book.chapters) == [(1, "spine", 2), (2, "spine", 3), (3, "spine", 4)]
    anchors = [(s, n) for s, _, n in chapter_anchors_of(book.chapters)]
    assert target(progress="/body/DocFragment[3]/body/p[1]/text().4", percentage=0.5,
                  anchor_kind="spine", anchors=anchors, sizes=[(1, 1), (2, 1), (3, 1)],
                  last_story=3) == Target(READING, 2, "spine")


def test_a_non_linear_spine_item_still_counts(tmp_path: Path):
    docs = [("a.xhtml", "<h1>One</h1><p>First.</p>"),
            ("notes.xhtml", "<p>Footnotes, out of the reading order.</p>"),
            ("b.xhtml", "<h1>Two</h1><p>Second.</p>")]
    path = make_raw_epub(tmp_path / "n.epub", docs, nonlinear={1})
    book = parse_epub(path)
    starts = {c.title: c.spine_index for c in book.chapters}
    assert starts["One"] == 1 and starts["Two"] == 3  # not 2: item 2 is non-linear but counted


def test_a_one_item_epub_has_no_index_in_its_xpointer(tmp_path: Path):
    path = make_raw_epub(tmp_path / "one.epub",
                         [("only.xhtml", "<h1>One</h1><p>a.</p><h1>Two</h1><p>b.</p>")])
    book = parse_epub(path)
    anchors = [(s, n) for s, _, n in chapter_anchors_of(book.chapters)]
    assert anchors == [(1, 1), (2, 1)]
    hit = target(progress="/body/DocFragment/body/h1[2]/text().0", percentage=0.6,
                 anchor_kind="spine", anchors=anchors, sizes=[(1, 50), (2, 50)], last_story=2)
    assert hit == Target(READING, 2, "spine")
    early = target(progress="/body/DocFragment/body/p[1]/text().0", percentage=0.1,
                   anchor_kind="spine", anchors=anchors, sizes=[(1, 50), (2, 50)], last_story=2)
    assert early == Target(READING, 1, "spine")
