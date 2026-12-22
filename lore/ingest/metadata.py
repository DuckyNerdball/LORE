"""Put right a title and author that came from a file name rather than the book's own fields."""
from __future__ import annotations

import re

# "Lastname, Firstname - Rest": how many tools name a file, and what a converter then writes as the title.
_NAME = r"[A-Z][\w'’.]*"
_FILE_STYLE = re.compile(rf"^({_NAME}(?: {_NAME})?), ({_NAME}(?: {_NAME}){{0,2}}) [-–] (.+)$")
_NUMBERED = re.compile(r"^(.*\S) #?(\d{1,3})$")     # "Wheel of Time 01"
_TITLE_WORDS = re.compile(r"^(the|a|an) | (of|the|and) ", re.IGNORECASE)
_NOBODY = {"", "unknown", "unknown author"}


def tidy_metadata(title: str, author: str | None, series: str | None = None,
                  series_index: float | None = None) -> tuple[str, str | None, str | None, float | None]:
    """(title, author, series, series index). Anything that is not clearly a file-name title is returned as given.

    "Jordan, Robert - Wheel of Time 01" names the author and the place in a series; an author field that is not a
    person there but reads as a title ("The Eye of the World") is the book's title, filed in the wrong field."""
    unchanged = (title, author, series, series_index)
    found = _FILE_STYLE.match(title.strip())
    if not found:
        return unchanged
    last, first, rest = found.groups()
    numbered = _NUMBERED.match(rest)
    creator = (author or "").strip()
    named = last.casefold() in creator.casefold()
    nobody = creator.casefold() in _NOBODY
    misfiled = not named and not nobody and bool(_TITLE_WORDS.search(creator))
    # "Washington, George - A Life" by someone else is a real title.
    if not (named or nobody or misfiled or numbered):
        return unchanged
    if numbered and not series:
        series, series_index = numbered.group(1), float(numbered.group(2))
    if misfiled:
        return creator, f"{first} {last}", series, series_index
    return rest, f"{first} {last}" if nobody else creator, series, series_index
