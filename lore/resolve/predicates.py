"""Map free-text predicates onto the curated vocabulary.

The extraction model prefers literal verbs (COMMANDS, DISTRUSTS) over the
curated set. Traversal queries need a small closed vocabulary, so each raw
predicate is mapped to its nearest curated type by embedding similarity —
but the raw string is always preserved alongside it, because DISTRUSTS and
KILLS both collapsing to OPPOSES would destroy real meaning.

Three predicates are high-stakes: BECOMES, KILLS and LOVES state an identity
change, a death and a love, and a wrong one is a false fact a reader will
believe. Similarity alone never maps a raw predicate onto them (it mapped
RESEMBLES and FOLLOWS onto BECOMES, KILLED_BY and DIED onto KILLS, HATES onto
LOVES); they take an exact match or a listed synonym (`PREDICATE_SYNONYMS`).

And an edge must fit its endpoints' kinds (`shown_predicate`): a person
BECOMES an event means they went through it (EXPERIENCES), a group means they
joined it (MEMBER_OF), a place means they are there (LOCATED_IN). The rules
are applied when edges are READ (`cypher_predicate`, in every query that shows
or uses an edge) as well as when a book is loaded, so a library loaded before
them is fixed without reprocessing.
"""
from __future__ import annotations

import math
from collections.abc import Awaitable, Callable

CURATED_PREDICATES: tuple[str, ...] = (
    "ALLEGIANCE_TO", "MEMBER_OF", "LOCATED_IN", "POSSESSES",
    "INTERACTS_WITH", "OPPOSES", "LOVES", "KILLS", "BECOMES", "EXPERIENCES",
)
UNCATEGORIZED = "UNCATEGORIZED"

# The only raw predicates that may map onto a high-stakes predicate: the
# predicate itself and these spellings of it. Nothing else reaches them.
PREDICATE_SYNONYMS: dict[str, frozenset[str]] = {
    "BECOMES": frozenset({
        "BECOMES", "BECAME", "BECOME", "TURNS_INTO", "TURNED_INTO",
        "TRANSFORMS_INTO", "TRANSFORMED_INTO", "IS_RENAMED", "RENAMED",
        "RENAMED_TO", "RENAMED_AS", "BECOMES_KNOWN_AS", "TAKES_THE_NAME",
        "TAKES_NAME", "ASSUMES_NAME", "ASSUMES_THE_NAME", "ASSUMES_IDENTITY",
        "ASSUMES_THE_IDENTITY_OF", "IS_PROMOTED_TO", "PROMOTED_TO",
    }),
    "KILLS": frozenset({
        "KILLS", "KILLED", "KILL", "MURDERS", "MURDERED", "SLAYS", "SLEW",
        "SLAIN", "ASSASSINATES", "ASSASSINATED", "EXECUTES", "EXECUTED",
        "BEHEADS", "BEHEADED",
    }),
    "LOVES": frozenset({
        "LOVES", "LOVED", "LOVE", "IS_IN_LOVE_WITH", "IN_LOVE_WITH",
        "FALLS_IN_LOVE_WITH", "FELL_IN_LOVE_WITH", "ADORES", "ADORED",
        "LOVES_DEEPLY", "IS_ENAMOURED_OF", "IS_ENAMORED_OF",
    }),
}
HIGH_STAKES: tuple[str, ...] = tuple(PREDICATE_SYNONYMS)
_SYNONYM_OF = {raw: curated for curated, raws in PREDICATE_SYNONYMS.items() for raw in raws}

# The entity kinds the extractor assigns. An edge with any other kind at an
# end (a legacy node, an empty kind) is shown as stored: the rules below only
# act on a mismatch they can see.
KINDS = frozenset({"Character", "Faction", "Place", "Object", "Event", "Concept"})
# BECOMES from a person, by the object's kind: kept (a new name, identity,
# title or role), or recast as what the extractor meant. Every other BECOMES
# between known kinds is hidden.
_BECOMES_FROM_PERSON = {
    "Character": "BECOMES", "Concept": "BECOMES",
    "Event": "EXPERIENCES", "Faction": "MEMBER_OF", "Place": "LOCATED_IN",
}
# Conservative: a group of people can be killed and can love, so Faction
# counts with Character; a place, an object, an event or an idea cannot.
_PEOPLE = ("Character", "Faction")

Embed = Callable[[list[str]], Awaitable[list[list[float]]]]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


async def normalize_predicates(
    raws: list[str], embed: Embed, threshold: float = 0.75
) -> dict[str, str]:
    mapping: dict[str, str] = {}
    unknown: list[str] = []
    for raw in raws:
        if raw in mapping:
            continue
        if raw in CURATED_PREDICATES:
            mapping[raw] = raw
        elif raw.upper() in _SYNONYM_OF:
            mapping[raw] = _SYNONYM_OF[raw.upper()]
        elif raw not in unknown:
            unknown.append(raw)
    if not unknown:
        return mapping

    vectors = await embed(list(CURATED_PREDICATES) + unknown)
    expected = len(CURATED_PREDICATES) + len(unknown)
    if len(vectors) != expected:
        raise ValueError(
            f"embedder returned {len(vectors)} vectors for {expected} inputs; "
            "refusing to map predicates from a truncated response"
        )
    curated_vectors = vectors[: len(CURATED_PREDICATES)]
    unknown_vectors = vectors[len(CURATED_PREDICATES) :]
    for raw, vector in zip(unknown, unknown_vectors):
        scores = [cosine(vector, cv) for cv in curated_vectors]
        best = max(range(len(scores)), key=lambda i: scores[i])
        curated = CURATED_PREDICATES[best]
        # A high-stakes predicate is never reached by similarity alone.
        mapping[raw] = (
            curated if scores[best] >= threshold and curated not in PREDICATE_SYNONYMS
            else UNCATEGORIZED
        )
    return mapping


def _raw_fits(predicate: str, raw: str | None) -> bool:
    """Whether a stored high-stakes `predicate` is backed by its raw verb. An
    edge written before predicate_raw existed has none, and is trusted."""
    return not raw or raw.upper() in PREDICATE_SYNONYMS[predicate]


def shown_predicate(predicate: str, raw: str | None, subject_kind: str | None,
                    object_kind: str | None) -> str | None:
    """The predicate an edge is shown and used with, or None to hide it.

    A high-stakes predicate whose raw verb is not one of its synonyms was put
    there by similarity (before that was refused) and is UNCATEGORIZED. Then
    the kind rules: BECOMES keeps person->person and person->concept (a title
    or role), recasts person->event/faction/place, and hides the rest; KILLS
    needs a person or group as its object, LOVES as its subject.
    """
    predicate = predicate or ""
    if predicate in PREDICATE_SYNONYMS and not _raw_fits(predicate, raw):
        return UNCATEGORIZED
    if subject_kind not in KINDS or object_kind not in KINDS:
        return predicate
    if predicate == "BECOMES":
        if subject_kind != "Character":
            return None
        return _BECOMES_FROM_PERSON.get(object_kind)
    if predicate == "KILLS" and object_kind not in _PEOPLE:
        return None
    if predicate == "LOVES" and subject_kind not in _PEOPLE:
        return None
    return predicate


def display_predicate(predicate: str, raw: str | None) -> str:
    """What a reader sees: the extracted verb when the edge is UNCATEGORIZED
    ("resembles", not "uncategorized"), else the predicate."""
    return raw if predicate == UNCATEGORIZED and raw else predicate


def _list(values) -> str:
    return "[" + ", ".join(f"'{v}'" for v in sorted(values)) + "]"


def cypher_predicate(r: str = "r", subject: str = "a", obj: str = "b") -> str:
    """`shown_predicate` as a Cypher expression over the edge `r` from node
    `subject` to node `obj`: the predicate to show, NULL when hidden.

    Built from module constants only (no value is interpolated), so query
    text that embeds it stays read-only and parameter-free.
    """
    kinds = _list(KINDS)
    people = _list(_PEOPLE)
    # coalesce: a NULL kind or predicate must pass through, never hide an edge
    sk, ok = f"coalesce({subject}.kind, '')", f"coalesce({obj}.kind, '')"
    known = f"{sk} IN {kinds} AND {ok} IN {kinds}"
    whens = [
        f"WHEN {r}.predicate = '{p}' AND {r}.predicate_raw IS NOT NULL"
        f" AND {r}.predicate_raw <> '' AND NOT upper({r}.predicate_raw) IN {_list(raws)}"
        f" THEN '{UNCATEGORIZED}'"
        for p, raws in sorted(PREDICATE_SYNONYMS.items())
    ]
    whens.append(f"WHEN NOT ({known}) THEN coalesce({r}.predicate, '')")
    for kind, shown in sorted(_BECOMES_FROM_PERSON.items()):
        whens.append(f"WHEN {r}.predicate = 'BECOMES' AND {sk} = 'Character'"
                     f" AND {ok} = '{kind}' THEN '{shown}'")
    whens += [
        f"WHEN {r}.predicate = 'BECOMES' THEN NULL",
        f"WHEN {r}.predicate = 'KILLS' AND NOT {ok} IN {people} THEN NULL",
        f"WHEN {r}.predicate = 'LOVES' AND NOT {sk} IN {people} THEN NULL",
    ]
    return f"(CASE {' '.join(whens)} ELSE coalesce({r}.predicate, '') END)"


def shown_clause(r: str = "r", subject: str = "a", obj: str = "b") -> str:
    """The Cypher condition keeping only the edges `cypher_predicate` shows."""
    return f"{cypher_predicate(r, subject, obj)} IS NOT NULL"
