import pytest

from lore.resolve.predicates import (
    CURATED_PREDICATES,
    UNCATEGORIZED,
    cosine,
    normalize_predicates,
)


def _vec(*values: float) -> list[float]:
    return list(values)


def test_cosine_basics() -> None:
    assert cosine(_vec(1, 0), _vec(1, 0)) == pytest.approx(1.0)
    assert cosine(_vec(1, 0), _vec(0, 1)) == pytest.approx(0.0)
    assert cosine(_vec(0, 0), _vec(1, 0)) == 0.0  # zero vector, no crash


@pytest.mark.asyncio
async def test_exact_curated_match_skips_the_embedder() -> None:
    calls: list[list[str]] = []

    async def embed(texts):
        calls.append(texts)
        return [[1.0, 0.0] for _ in texts]

    mapping = await normalize_predicates(["OPPOSES", "LOVES"], embed)
    assert mapping == {"OPPOSES": "OPPOSES", "LOVES": "LOVES"}
    assert calls == []  # nothing needed embedding


@pytest.mark.asyncio
async def test_near_predicate_maps_to_curated() -> None:
    # DISTRUSTS is made identical to OPPOSES; everything else orthogonal.
    async def embed(texts):
        out = []
        for text in texts:
            if text in ("OPPOSES", "DISTRUSTS"):
                out.append([1.0, 0.0])
            else:
                out.append([0.0, 1.0])
        return out

    mapping = await normalize_predicates(["DISTRUSTS"], embed)
    assert mapping["DISTRUSTS"] == "OPPOSES"


@pytest.mark.asyncio
async def test_unrelated_predicate_becomes_uncategorized() -> None:
    async def embed(texts):
        return [[1.0, 0.0] if t != "SMELLS_LIKE" else [0.0, 1.0] for t in texts]

    mapping = await normalize_predicates(["SMELLS_LIKE"], embed)
    assert mapping["SMELLS_LIKE"] == UNCATEGORIZED


@pytest.mark.asyncio
async def test_duplicate_raws_are_embedded_once() -> None:
    seen: list[list[str]] = []

    async def embed(texts):
        seen.append(texts)
        return [[0.0, 1.0] for _ in texts]

    await normalize_predicates(["FOO", "FOO", "FOO"], embed)
    embedded_raws = [t for batch in seen for t in batch if t == "FOO"]
    assert len(embedded_raws) == 1


def test_curated_list_is_the_documented_ten_plus_kinship() -> None:
    assert CURATED_PREDICATES == (
        "ALLEGIANCE_TO", "MEMBER_OF", "LOCATED_IN", "POSSESSES",
        "INTERACTS_WITH", "OPPOSES", "LOVES", "KILLS", "BECOMES", "EXPERIENCES",
        "PARENT_OF", "CHILD_OF", "SIBLING_OF", "SPOUSE_OF",
    )


@pytest.mark.asyncio
async def test_short_embedder_response_is_rejected_loudly() -> None:
    # A partial batch must never silently drop predicates from the mapping.
    async def embed(texts):
        return [[1.0, 0.0] for _ in CURATED_PREDICATES]  # missing the unknowns

    with pytest.raises(ValueError, match="truncated"):
        await normalize_predicates(["ALPHA", "BETA", "GAMMA"], embed)


# --- High-stakes predicates: never by similarity alone ----------------------

def _like(target: str, *raws: str):
    """An embedder that makes every one of `raws` identical to `target`."""
    async def embed(texts):
        return [[1.0, 0.0] if t == target or t in raws else [0.0, 1.0] for t in texts]
    return embed


@pytest.mark.asyncio
async def test_resembles_is_not_mapped_to_becomes() -> None:
    mapping = await normalize_predicates(["RESEMBLES"], _like("BECOMES", "RESEMBLES"))
    assert mapping["RESEMBLES"] == UNCATEGORIZED


@pytest.mark.asyncio
async def test_similarity_never_lands_on_kills_or_loves() -> None:
    mapping = await normalize_predicates(
        ["KILLED_BY", "DIES"], _like("KILLS", "KILLED_BY", "DIES"))
    assert mapping == {"KILLED_BY": UNCATEGORIZED, "DIES": UNCATEGORIZED}
    mapping = await normalize_predicates(["HATES"], _like("LOVES", "HATES"))
    assert mapping["HATES"] == UNCATEGORIZED


@pytest.mark.asyncio
async def test_explicit_synonyms_reach_high_stakes_predicates() -> None:
    async def embed(texts):
        raise AssertionError("a listed synonym needs no embedding")

    mapping = await normalize_predicates(["MURDERS", "TURNS_INTO", "IS_IN_LOVE_WITH"], embed)
    assert mapping == {"MURDERS": "KILLS", "TURNS_INTO": "BECOMES",
                       "IS_IN_LOVE_WITH": "LOVES"}


@pytest.mark.asyncio
async def test_similarity_still_maps_onto_ordinary_predicates() -> None:
    mapping = await normalize_predicates(["DISTRUSTS"], _like("OPPOSES", "DISTRUSTS"))
    assert mapping["DISTRUSTS"] == "OPPOSES"


# --- Kind rules, applied when an edge is read -------------------------------

from lore.resolve.predicates import (  # noqa: E402
    cypher_predicate, display_predicate, shown_predicate,
)


def test_person_becomes_event_is_recast_as_experiences() -> None:
    assert shown_predicate("BECOMES", "BECOMES", "Character", "Event") == "EXPERIENCES"


def test_person_becomes_person_is_kept() -> None:
    assert shown_predicate("BECOMES", "BECOMES", "Character", "Character") == "BECOMES"
    assert shown_predicate("BECOMES", "BECOMES", "Character", "Concept") == "BECOMES"


def test_becomes_into_a_group_or_place_is_recast() -> None:
    assert shown_predicate("BECOMES", "BECOMES", "Character", "Faction") == "MEMBER_OF"
    assert shown_predicate("BECOMES", "BECOMES", "Character", "Place") == "LOCATED_IN"


def test_other_becomes_pairs_are_hidden() -> None:
    assert shown_predicate("BECOMES", "BECOMES", "Object", "Event") is None
    assert shown_predicate("BECOMES", "BECOMES", "Character", "Object") is None
    assert shown_predicate("BECOMES", "BECOMES", "Place", "Faction") is None


def test_kills_needs_a_person_or_group_as_its_object() -> None:
    assert shown_predicate("KILLS", "KILLS", "Character", "Character") == "KILLS"
    assert shown_predicate("KILLS", "KILLS", "Faction", "Faction") == "KILLS"
    assert shown_predicate("KILLS", "KILLS", "Character", "Place") is None
    assert shown_predicate("KILLS", "KILLS", "Character", "Concept") is None


def test_loves_needs_a_person_or_group_as_its_subject() -> None:
    assert shown_predicate("LOVES", "LOVES", "Character", "Place") == "LOVES"
    assert shown_predicate("LOVES", "LOVES", "Object", "Character") is None


def test_a_stored_similarity_mapping_onto_a_high_stakes_predicate_is_undone() -> None:
    # Libraries loaded before the rule: raw KILLED_BY was stored as KILLS.
    assert shown_predicate("KILLS", "KILLED_BY", "Character", "Character") == UNCATEGORIZED
    assert shown_predicate("BECOMES", "RESEMBLES", "Character", "Character") == UNCATEGORIZED
    # A legacy edge with no raw predicate is trusted.
    assert shown_predicate("KILLS", "", "Character", "Character") == "KILLS"


def test_unknown_kinds_and_ordinary_predicates_pass_through() -> None:
    assert shown_predicate("BECOMES", "BECOMES", "", "Event") == "BECOMES"
    assert shown_predicate("OPPOSES", "OPPOSES", "Object", "Event") == "OPPOSES"


def test_display_predicate_shows_the_raw_verb_for_uncategorized() -> None:
    assert display_predicate(UNCATEGORIZED, "RESEMBLES") == "RESEMBLES"
    assert display_predicate(UNCATEGORIZED, "") == UNCATEGORIZED
    assert display_predicate("LOVES", "ADORES") == "LOVES"


def test_cypher_predicate_agrees_with_shown_predicate(tmp_path) -> None:
    """The Cypher form is the Python rule, edge for edge."""
    from lore.db.kuzu_store import KuzuStore

    store = KuzuStore(tmp_path / "g")
    kinds = ("Character", "Faction", "Place", "Object", "Event", "Concept", "")
    for k in kinds:
        store.execute("CREATE (:Entity {id: $id, name: $id, kind: $k})",
                      {"id": f"x{k}", "k": k})
    store.execute("CREATE (:Entity {id: 'xnull', name: 'xnull'})")  # a NULL kind
    kinds += ("null",)
    cases = [(p, raw) for p in ("BECOMES", "KILLS", "LOVES", "OPPOSES", "SPOUSE_OF",
                                "CHILD_OF", UNCATEGORIZED)
             for raw in (p, "RESEMBLES", "MURDERS", "", "is_son_of", "MARRIED")]
    n = 0
    expected = {}
    for a in kinds:
        for b in kinds:
            for pred, raw in cases:
                n += 1
                store.execute(
                    "MATCH (s:Entity), (o:Entity) WHERE s.id = $s AND o.id = $o "
                    "CREATE (s)-[:REL {predicate: $p, predicate_raw: $raw, chunk_id: $c}]->(o)",
                    {"s": f"x{a}", "o": f"x{b}", "p": pred, "raw": raw, "c": str(n)})
                expected[str(n)] = shown_predicate(pred, raw, None if a == "null" else a,
                                                   None if b == "null" else b)
    got = {row[0]: row[1] for row in store.execute(
        f"MATCH (a:Entity)-[r:REL]->(b:Entity) RETURN r.chunk_id, {cypher_predicate()}")}
    assert got == expected
    store.close()


# --- Kinship ------------------------------------------------------------------

@pytest.mark.asyncio
async def test_kinship_spellings_map_exactly_and_never_by_similarity() -> None:
    mapping = await normalize_predicates(
        ["IS_SON_OF", "WIFE_OF", "IS_GRANDFATHER_OF"],
        _like("PARENT_OF", "IS_GRANDFATHER_OF"))
    assert mapping == {"IS_SON_OF": "CHILD_OF", "WIFE_OF": "SPOUSE_OF",
                       "IS_GRANDFATHER_OF": UNCATEGORIZED}


def test_a_kinship_raw_verb_is_kinship_when_read() -> None:
    # Stored before kinship existed: CHILD_OF went to MEMBER_OF, MARRIED to LOVES.
    assert shown_predicate("MEMBER_OF", "CHILD_OF", "Character", "Character") == "CHILD_OF"
    assert shown_predicate("LOVES", "MARRIED", "Character", "Character") == "SPOUSE_OF"
    assert shown_predicate(UNCATEGORIZED, "IS_FATHER_OF", "Character", "Character") == "PARENT_OF"
    assert shown_predicate(UNCATEGORIZED, "IS_FATHER_OF", "", "Character") == "PARENT_OF"


def test_kinship_needs_two_people() -> None:
    # A child of a house belongs to it; a "child of the storm" is no family tie.
    assert shown_predicate("MEMBER_OF", "CHILD_OF", "Character", "Faction") == "MEMBER_OF"
    assert shown_predicate("MEMBER_OF", "CHILD_OF", "Character", "Event") == UNCATEGORIZED
    assert shown_predicate("SPOUSE_OF", "SPOUSE_OF", "Place", "Character") == UNCATEGORIZED


def test_the_entity_card_and_templates_show_edges_by_the_kind_rules(tmp_path) -> None:
    """A library loaded before the rules: the card, the relationship rows and
    the query templates all read it as if loaded after them."""
    from lore.db.kuzu_store import KuzuStore
    from lore.mcp.tools import _entity_card
    from lore.query.explore import _edge_rows
    from lore.query.models import TemplateCall
    from lore.query.subgraph import run_template

    store = KuzuStore(tmp_path / "g")
    for i, k in (("ann", "Character"), ("fair", "Event"), ("key", "Object"), ("tam", "Character")):
        store.execute("CREATE (:Entity {id: $id, name: $id, kind: $k})", {"id": i, "k": k})
    for n, (s, p, raw, o) in enumerate([("ann", "BECOMES", "BECOMES", "fair"),
                                        ("key", "BECOMES", "BECOMES", "fair"),
                                        ("ann", "MEMBER_OF", "CHILD_OF", "tam"),
                                        ("ann", "BECOMES", "RESEMBLES", "tam")]):
        store.execute(
            "MATCH (s:Entity), (o:Entity) WHERE s.id = $s AND o.id = $o CREATE (s)-[:REL "
            "{predicate: $p, predicate_raw: $raw, evidence: 'ev', confidence: 0.9, "
            "book_id: 'b', chapter_seq: 1, chunk_id: $c}]->(o)",
            {"s": s, "o": o, "p": p, "raw": raw, "c": f"b:1:{n}"})
    want = {("ann", "EXPERIENCES", "fair"), ("ann", "CHILD_OF", "tam"),
            ("ann", "UNCATEGORIZED", "tam")}
    card = _entity_card(store, "ann", 50)
    assert {(e.subject, e.predicate, e.object) for e in card.edges_out} == want
    assert card.edges_out_total == 3
    assert _entity_card(store, "fair", 50).edges_in_total == 1  # the key's edge is hidden
    assert {("ann", r["predicate"], r["other"]["id"]) for r in _edge_rows(store, "ann", None)} == want
    rows = run_template(store, TemplateCall(template="neighbours",
                                            slots={"entity_id": "fair", "limit": 10}))
    assert {(r.subject, r.predicate, r.object) for r in rows} == {("ann", "EXPERIENCES", "fair")}
    rows = run_template(store, TemplateCall(template="by_predicate", slots={
        "entity_id": "ann", "predicate": "CHILD_OF", "limit": 10}))
    assert [(r.subject, r.predicate, r.object) for r in rows] == [("ann", "CHILD_OF", "tam")]
    store.close()
