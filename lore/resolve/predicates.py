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
    "PARENT_OF", "CHILD_OF", "SIBLING_OF", "SPOUSE_OF",
)
# Family ties between people. Kept in the extracted direction: a CHILD_OF
# edge is not turned round into PARENT_OF, because the rules here run when an
# edge is read, and every query matches an edge in its stored direction.
KINSHIP: tuple[str, ...] = ("PARENT_OF", "CHILD_OF", "SIBLING_OF", "SPOUSE_OF")
UNCATEGORIZED = "UNCATEGORIZED"

# The only raw predicates that may map onto a high-stakes or kinship
# predicate: the predicate itself and these spellings of it. Nothing reaches
# them by similarity (it would make a grandfather a parent, a cousin a
# sibling). A kinship spelling is recognised from predicate_raw when an edge
# is read too, so a library loaded before kinship existed gains it.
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
    "PARENT_OF": frozenset({
        "PARENT_OF", "IS_PARENT_OF", "FATHER_OF", "IS_FATHER_OF", "MOTHER_OF",
        "IS_MOTHER_OF", "STEPFATHER_OF", "IS_STEPFATHER_OF", "STEPMOTHER_OF",
        "IS_STEPMOTHER_OF", "HAS_CHILD", "HAS_SON", "HAS_DAUGHTER", "FATHERED",
    }),
    "CHILD_OF": frozenset({
        "CHILD_OF", "IS_CHILD_OF", "SON_OF", "IS_SON_OF", "DAUGHTER_OF",
        "IS_DAUGHTER_OF", "STEPSON_OF", "IS_STEPSON_OF", "STEPDAUGHTER_OF",
        "IS_STEPDAUGHTER_OF", "HAS_FATHER", "HAS_MOTHER", "HAS_PARENT",
    }),
    "SIBLING_OF": frozenset({
        "SIBLING_OF", "IS_SIBLING_OF", "BROTHER_OF", "IS_BROTHER_OF",
        "SISTER_OF", "IS_SISTER_OF", "HAS_BROTHER", "HAS_SISTER", "HAS_SIBLING",
    }),
    "SPOUSE_OF": frozenset({
        "SPOUSE_OF", "IS_SPOUSE_OF", "MARRIED_TO", "IS_MARRIED_TO", "MARRIED",
        "MARRIES", "WIFE_OF", "IS_WIFE_OF", "HUSBAND_OF", "IS_HUSBAND_OF",
    }),
}
HIGH_STAKES: tuple[str, ...] = ("BECOMES", "KILLS", "LOVES")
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
        # A high-stakes or kinship predicate is never reached by similarity.
        mapping[raw] = (
            curated if scores[best] >= threshold and curated not in PREDICATE_SYNONYMS
            else UNCATEGORIZED
        )
    return mapping


def shown_predicate(predicate: str | None, raw: str | None, subject_kind: str | None,
                    object_kind: str | None) -> str | None:
    """The predicate an edge is shown and used with, or None to hide it.

    In order:
    - a raw verb that spells a kinship ("IS_SON_OF") is that kinship, between
      two people; a person and a group (a child of a house) is MEMBER_OF, any
      other pair UNCATEGORIZED;
    - a stored high-stakes or kinship predicate whose raw verb is not one of
      its spellings was put there by similarity, and is UNCATEGORIZED;
    - an edge with an unknown kind at either end is shown as stored;
    - kinship needs two people as above; BECOMES keeps person->person and
      person->concept (a title or role), recasts person->event, faction and
      place as EXPERIENCES, MEMBER_OF and LOCATED_IN, and hides the rest;
      KILLS needs a person or group as its object, LOVES as its subject.

    `cypher_predicate` is the same function in Cypher; a test holds them equal.
    """
    raw_u = (raw or "").upper()
    predicate = predicate or ""
    known = subject_kind in KINDS and object_kind in KINDS
    kin = _SYNONYM_OF.get(raw_u)
    if kin in KINSHIP:
        return _kinship(kin, subject_kind, object_kind) if known else kin
    if predicate in PREDICATE_SYNONYMS and raw_u and raw_u not in PREDICATE_SYNONYMS[predicate]:
        return UNCATEGORIZED
    if not known:
        return predicate
    if predicate in KINSHIP:
        return _kinship(predicate, subject_kind, object_kind)
    if predicate == "BECOMES":
        if subject_kind != "Character":
            return None
        return _BECOMES_FROM_PERSON.get(object_kind)
    if predicate == "KILLS" and object_kind not in _PEOPLE:
        return None
    if predicate == "LOVES" and subject_kind not in _PEOPLE:
        return None
    return predicate


def _kinship(predicate: str, subject_kind: str | None, object_kind: str | None) -> str:
    if subject_kind == "Character" and object_kind == "Character":
        return predicate
    if subject_kind == "Character" and object_kind == "Faction":
        return "MEMBER_OF"
    return UNCATEGORIZED


def display_predicate(predicate: str, raw: str | None) -> str:
    """What a reader sees: the extracted verb when the edge is UNCATEGORIZED
    ("resembles", not "uncategorized"), else the predicate."""
    return raw if predicate == UNCATEGORIZED and raw else predicate


def _list(values) -> str:
    return "[" + ", ".join(f"'{v}'" for v in sorted(values)) + "]"


def cypher_predicate(r: str = "r", subject: str = "a", obj: str = "b",
                     raw: str | None = None) -> str:
    """`shown_predicate` as a Cypher expression over the edge `r` from node
    `subject` to node `obj`: the predicate to show, NULL when hidden.

    Built from module constants only (no value is interpolated), so query
    text that embeds it stays read-only and parameter-free. One flat CASE: a
    nested CASE came back with other rows' values on Kuzu 0.11 (a kinship
    edge read as OPPOSES), so do not "tidy" this into nested form.

    `raw`, when given, is an expression already holding the upper-cased raw
    verb (`cypher_shown` binds it once): `upper` repeated in every WHEN was
    two thirds of the expression's cost.
    """
    kinds = _list(KINDS)
    # coalesce: a NULL kind, predicate or raw must pass through, never hide an edge
    sk, ok = f"coalesce({subject}.kind, '')", f"coalesce({obj}.kind, '')"
    pred = f"coalesce({r}.predicate, '')"
    raw = raw or f"upper(coalesce({r}.predicate_raw, ''))"
    known = f"({sk} IN {kinds} AND {ok} IN {kinds})"
    people = f"{sk} = 'Character' AND {ok} = 'Character'"
    joins = f"{sk} = 'Character' AND {ok} = 'Faction'"
    all_kin = _list(r for k in KINSHIP for r in PREDICATE_SYNONYMS[k])
    # A raw verb that spells a kinship.
    whens = [f"WHEN {raw} IN {_list(PREDICATE_SYNONYMS[k])} AND (NOT {known} OR {people})"
             f" THEN '{k}'" for k in KINSHIP]
    whens += [f"WHEN {raw} IN {all_kin} AND {joins} THEN 'MEMBER_OF'",
              f"WHEN {raw} IN {all_kin} THEN '{UNCATEGORIZED}'"]
    # A high-stakes or kinship predicate its raw verb does not back.
    whens += [f"WHEN {pred} = '{p}' AND {raw} <> '' AND NOT {raw} IN {_list(raws)}"
              f" THEN '{UNCATEGORIZED}'" for p, raws in sorted(PREDICATE_SYNONYMS.items())]
    whens.append(f"WHEN NOT {known} THEN {pred}")
    kinship = _list(KINSHIP)
    whens += [f"WHEN {pred} IN {kinship} AND {people} THEN {pred}",
              f"WHEN {pred} IN {kinship} AND {joins} THEN 'MEMBER_OF'",
              f"WHEN {pred} IN {kinship} THEN '{UNCATEGORIZED}'"]
    whens += [f"WHEN {pred} = 'BECOMES' AND {sk} = 'Character' AND {ok} = '{kind}'"
              f" THEN '{shown}'" for kind, shown in sorted(_BECOMES_FROM_PERSON.items())]
    people_or_groups = _list(_PEOPLE)
    whens += [
        f"WHEN {pred} = 'BECOMES' THEN NULL",
        f"WHEN {pred} = 'KILLS' AND NOT {ok} IN {people_or_groups} THEN NULL",
        f"WHEN {pred} = 'LOVES' AND NOT {sk} IN {people_or_groups} THEN NULL",
    ]
    return f"(CASE {' '.join(whens)} ELSE {pred} END)"


def cypher_shown(r: str = "r", subject: str = "a", obj: str = "b",
                 keep: str = "a, r, b", alias: str = "shown") -> str:
    """Two WITH clauses carrying `keep` on, binding the edge's shown predicate
    as `alias` (NULL when hidden): follow with `WHERE alias IS NOT NULL`."""
    return (f"WITH {keep}, upper(coalesce({r}.predicate_raw, '')) AS raw_upper "
            f"WITH {keep}, {cypher_predicate(r, subject, obj, raw='raw_upper')} AS {alias} ")
