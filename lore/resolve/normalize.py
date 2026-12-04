"""Surface-name normalization — where most false merges are won or lost.

Deliberately conservative: it strips the decorations that make one
character look like two (honorifics, possessives, punctuation, a leading
article) and nothing else. Honors the invariant: for input containing at least
one word character, never returns an empty string; for punctuation-only or
blank input, legitimately yields "" (callers skip such mentions).

Honorifics are stripped only when LEADING a name (a title prefix), never
mid-name, to avoid fusing unrelated characters: "King" and "Prince" are
common surnames and must survive in "Larry King" or "Martin Luther King".
"""
from __future__ import annotations

import hashlib
import re

HONORIFICS = frozenset({
    "mr", "mrs", "miss", "ms", "dr", "doctor", "sir", "madam", "lady", "lord",
    "captain", "colonel", "major", "general", "king", "queen", "prince",
    "princess", "st", "saint", "father", "mother", "uncle", "aunt",
})
# Titles of other languages ("M. Ann Vole", "Signora Vole", "Herr Vole").
# NOT stripped by `normalize_name`: an entity id is a hash of the normalized
# name (`entity_id`), so stripping them there would change the id of every
# existing entity named with one, and break the codex, beats and links that
# point at it. They act only where names are COMPARED: `match_name` (the
# resolver's exact-name pass), `leading_titles` (title conflicts) and the
# resolver's identity tokens. A bare "m" is a title only as "M." before a
# capitalised name (`_M_DOT`); "m" alone is never stripped.
FOREIGN_TITLES = frozenset({
    "monsieur", "madame", "mme", "mademoiselle", "mlle", "messieurs",
    "signor", "signore", "signora", "signorina",
    "señor", "senor", "señora", "senora", "señorita", "senorita",
    "don", "doña", "dona",
    "herr", "frau", "fräulein", "fraulein",
})
# "M." then a capitalised name, or a particle and one ("M. de Vole").
_M_DOT = re.compile(
    r"^\s*(?:(?:the|a|an)\s+)?M\.\s*(?:(?:de|du|des|d'|d’|le|la|van|von|di|da)\s*)?"
    r"[A-Z\u00C0-\u00DE]")
_ARTICLES = frozenset({"the", "a", "an"})
_POSSESSIVE = re.compile(r"['']s\b")
_NON_WORD = re.compile(r"[^\w\s]")


def normalize_name(name: str) -> str:
    text = _POSSESSIVE.sub("", name.casefold())
    text = _NON_WORD.sub(" ", text)
    tokens = [t for t in text.split() if t]

    # Remember state before stripping articles
    tokens_before_articles = tokens[:]

    # Strip leading articles
    while tokens and tokens[0] in _ARTICLES:
        tokens = tokens[1:]

    # Remember state before stripping honorifics
    tokens_before_honorifics = tokens[:]

    # Strip leading honorifics (a title prefix), not from anywhere in the name
    # to preserve common surnames like King, Prince, Lord, Major, Sir
    while tokens and tokens[0] in HONORIFICS:
        tokens = tokens[1:]

    # Fall back progressively to ensure non-empty for word-containing input,
    # and empty only for punctuation-only or blank input
    if tokens:
        return " ".join(tokens)
    elif tokens_before_honorifics:
        return " ".join(tokens_before_honorifics)
    elif tokens_before_articles:
        return " ".join(tokens_before_articles)
    else:
        return ""


# Two spellings of one title are one title ("Dr. Watson", "Doctor Watson"),
# in any language: "Mme Vole" and "Mrs. Vole" are one title, and "M. Vole"
# and "Mme Vole" two (a husband and a wife, by name alone).
_TITLE_SPELLINGS = {
    "dr": "doctor", "st": "saint", "ms": "miss",
    "m": "mr", "monsieur": "mr", "signor": "mr", "signore": "mr", "señor": "mr",
    "senor": "mr", "herr": "mr", "messieurs": "mr",
    "madame": "mrs", "mme": "mrs", "signora": "mrs", "señora": "mrs", "senora": "mrs",
    "frau": "mrs",
    "mademoiselle": "miss", "mlle": "miss", "signorina": "miss", "señorita": "miss",
    "senorita": "miss", "fräulein": "miss", "fraulein": "miss",
    "doña": "don", "dona": "don",
}


def _is_title(token: str, position: int, raw: str) -> bool:
    """Whether a leading `token` of `raw` is a title: an English honorific, a
    foreign title, or "m" written as "M." before a capitalised name."""
    if token in HONORIFICS or token in FOREIGN_TITLES:
        return True
    return token == "m" and position == 0 and bool(_M_DOT.match(raw))


def leading_titles(name: str) -> frozenset[str]:
    """The titles `normalize_name` strips from the front of a surface form.

    Task 11a. Stripping them is what lets "Mr. Darcy" and "Darcy" be one
    name — and also what makes "Major Sholto" and "Mr. Sholto", or "Captain
    Morstan" and "Miss Morstan", one name when they are two people. The
    resolver uses these to keep a conflicting title from joining an entity
    by name alone (see `resolve_mentions`).

    Empty for a name that is nothing but a title ("the Captain"): there the
    title IS the name, and `normalize_name` keeps it.
    """
    text = _NON_WORD.sub(" ", _POSSESSIVE.sub("", name.casefold()))
    tokens = text.split()
    while tokens and tokens[0] in _ARTICLES:
        tokens = tokens[1:]
    titles: set[str] = set()
    position = 0
    while tokens and _is_title(tokens[0], position, name):
        titles.add(_TITLE_SPELLINGS.get(tokens[0], tokens[0]))
        tokens = tokens[1:]
        position += 1
    return frozenset(titles) if tokens else frozenset()


def match_name(name: str) -> str:
    """`normalize_name` with foreign titles stripped too: the key the resolver
    COMPARES names by ("M. Ann Vole" and "Ann Vole" are one name). Never used
    for an id (see FOREIGN_TITLES). Never empty for a name with a word in it:
    a name that is nothing but titles keeps them."""
    normalized = normalize_name(name)
    tokens = normalized.split()
    position = 0
    while len(tokens) > 1 and _is_title(tokens[0], position, name) \
            and tokens[0] not in HONORIFICS:
        tokens = tokens[1:]
        position += 1
    return " ".join(tokens)


def entity_id(normalized_name: str, kind: str) -> str:
    digest = hashlib.sha256(f"{normalized_name}|{kind}".encode()).hexdigest()
    return f"e{digest[:12]}"
