from lore.extract.prompts import PREFERRED_PREDICATES, build_prompt


def test_prompt_embeds_the_chunk_text() -> None:
    prompt = build_prompt("Elizabeth walked to Netherfield.")
    assert "Elizabeth walked to Netherfield." in prompt


def test_prompt_steers_toward_the_curated_predicates() -> None:
    prompt = build_prompt("text")
    for predicate in ("ALLEGIANCE_TO", "INTERACTS_WITH", "BECOMES"):
        assert predicate in prompt
    assert "ALLEGIANCE_TO" in PREFERRED_PREDICATES


def test_prompt_demands_evidence_quoted_from_the_passage() -> None:
    prompt = build_prompt("text").lower()
    assert "evidence" in prompt
    assert "verbatim" in prompt


def test_prompt_is_deterministic() -> None:
    assert build_prompt("same text") == build_prompt("same text")


def test_every_preferred_predicate_has_a_meaning_in_the_prompt() -> None:
    from lore.extract.prompts import PREDICATE_MEANINGS

    prompt = build_prompt("text")
    assert set(PREDICATE_MEANINGS) == set(PREFERRED_PREDICATES)
    for predicate, meaning in PREDICATE_MEANINGS.items():
        assert f"{predicate}: {meaning}" in prompt


def test_prompt_says_what_becomes_is_not() -> None:
    prompt = build_prompt("text")
    assert "identity, name, title, role or state" in prompt
    assert "event is EXPERIENCES" in prompt
    assert "joining a group is MEMBER_OF" in prompt
    assert "LOCATED_IN" in prompt
    assert "Skip a relationship the passage doesn't state." in prompt
