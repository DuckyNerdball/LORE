"""A sync server's position as LORE's reading position.

LORE's position for a book is Finished, or Reading up to a chapter_seq (the
chapter the reader has reached, shown in full, as the chapter picker means
it: "Chapter you have reached"), or Not started (lore/query/visible.py). A
synced position is just such a position, worked out here:

1. Finished at 99% or more, or when the place found is past the book's last
   story chapter (in its back matter).
2. EPUB: KOReader's `progress` is an xpointer, `/body/DocFragment[N]/...`
   (or `/body/DocFragment[N].0`), N being the 1-based spine item, every
   <spine> itemref counted, non-linear ones included; `[N]` is left out when
   the book has a single spine item. Each chapter's starting spine item is
   recorded at ingest (`chapter_anchors`), so N names the chapters that
   overlap item N: the one still running when it starts, and those starting
   in it. When several do, the percentage picks among them, never outside
   them; without one, the earliest (it never shows more than the reader read).
3. PDF: `progress` is the page number; each chapter's first page is recorded
   at ingest the same way.
4. Otherwise (a book ingested before chapter starts were recorded, or a
   `progress` LORE cannot read): the percentage of the book's text, by
   characters of its chunks in story order; the chapter holding that point.
5. A place before the first chapter starts is Reading at 0 ("Before
   chapter 1"). Not started is never set by a sync.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

FINISHED, READING = "finished", "reading"
FINISHED_AT = 0.99

_XPOINTER = re.compile(r"^/body/DocFragment(?:\[(\d+)\])?(?:[/.]|$)")


@dataclass(frozen=True)
class Target:
    state: str
    chapter: int = 0
    how: str = "percentage"  # spine, page, percentage, finished


def spine_index(progress: str | None) -> int | None:
    """The 1-based spine item an EPUB xpointer is in; None when it is not one."""
    m = _XPOINTER.match((progress or "").strip())
    if not m:
        return None
    n = int(m.group(1)) if m.group(1) else 1
    return n if n >= 1 else None


def page_number(progress) -> int | None:
    """A PDF position: the page number KOReader sends (1-based)."""
    if isinstance(progress, bool):
        return None
    text = str(progress).strip() if progress is not None else ""
    if not re.fullmatch(r"\d{1,7}", text):
        return None
    n = int(text)
    return n if n >= 1 else None


def place_at(sizes: Sequence[tuple[int, int]], fraction: float) -> tuple[int, float] | None:
    """(chapter_seq, how far through it, 0-1) at `fraction` of the book's text;
    `sizes` is (chapter_seq, characters) in story order."""
    total = sum(max(0, n) for _, n in sizes)
    if not sizes or total <= 0:
        return None
    point = min(max(fraction, 0.0), 1.0) * total
    run = 0
    for seq, n in sizes:
        n = max(0, n)
        if point < run + n:
            return seq, (point - run) / n
        run += n
    return sizes[-1][0], 1.0


def chapter_at_fraction(sizes: Sequence[tuple[int, int]], fraction: float) -> int | None:
    """The chapter_seq holding `fraction` of the book's text."""
    at = place_at(sizes, fraction)
    return at[0] if at else None


def fraction_at(sizes: Sequence[tuple[int, int]], seq: int, within: float) -> float | None:
    """The inverse of `place_at`: the share of the book's text before a point
    `within` (0-1) of chapter `seq`; None for a chapter the book lacks."""
    total = sum(max(0, n) for _, n in sizes)
    before = 0
    for s, n in sizes:
        if s == seq:
            return (before + min(max(within, 0.0), 1.0) * max(0, n)) / total if total > 0 else None
        before += max(0, n)
    return None


def unit_of_chapter(anchors: Sequence[tuple[int, int]], seq: int) -> int | None:
    """The spine item (or page) a chapter starts in."""
    return next((start for s, start in anchors if s == seq), None)


def chapter_in_unit(anchors: Sequence[tuple[int, int]], unit: int,
                    hint: int | None = None) -> int:
    """The chapter_seq for a reader somewhere in spine item (or page) `unit`.
    `anchors` are (chapter_seq, first unit) in chapter order. 0 when the unit
    comes before the first chapter starts."""
    ordered = sorted(anchors)
    running = [seq for seq, start in ordered if start < unit]
    candidates = ([running[-1]] if running else []) + [seq for seq, start in ordered
                                                       if start == unit]
    if not candidates:
        return 0
    low, high = min(candidates), max(candidates)
    if hint is None:
        return low
    return min(max(hint, low), high)


def target(*, progress: str | None, percentage: float | None, anchor_kind: str | None,
           anchors: Sequence[tuple[int, int]], sizes: Sequence[tuple[int, int]],
           last_story: int | None) -> Target | None:
    """Where the server says the reader is, or None when it says nothing usable."""
    if percentage is not None and percentage >= FINISHED_AT:
        return Target(FINISHED, 0, "finished")
    hint = chapter_at_fraction(sizes, percentage) if percentage is not None else None
    chapter: int | None = None
    how = "percentage"
    unit = None
    if anchors and anchor_kind == "spine":
        unit, how = spine_index(progress), "spine"
    elif anchors and anchor_kind == "page":
        unit, how = page_number(progress), "page"
    if unit is not None:
        chapter = chapter_in_unit(anchors, unit, hint)
    elif hint is not None:
        chapter, how = hint, "percentage"
    if chapter is None:
        return None
    if last_story is not None and chapter > last_story:
        return Target(FINISHED, 0, "finished")
    return Target(READING, chapter, how)
