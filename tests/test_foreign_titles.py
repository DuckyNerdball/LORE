"""Foreign titles ("M.", "Mme", "Signora", "Herr", "Don") join names when they
are compared, and never change an entity id (lore/resolve/normalize.py)."""
import pytest

from lore.resolve.normalize import entity_id, leading_titles, match_name, normalize_name
from lore.resolve.resolver import Mention, resolve_mentions


async def _no_embed(texts):
    raise AssertionError("an exact-name join needs no embedding")


async def _never(canonical, mention) -> bool:
    return False


# Ids as the normalizer before foreign titles derived them (origin/main
# lore/resolve/normalize.py, computed there). A library loaded before this
# change holds exactly these; normalization must still produce them.
LEGACY_IDS = {
    "M. Ann Vole": ("m ann vole", "e256793b8120d"),
    "Ann Vole": ("ann vole", "e73b4abca4b5b"),
    "Mme Bo Tarn": ("mme bo tarn", "e9f9c5f7e9f89"),
    "Signora Lia Brun": ("signora lia brun", "e4d320234a80d"),
    "Herr Ott Kessel": ("herr ott kessel", "e967add7f1360"),
    "Don Ruy Salas": ("don ruy salas", "e3eb826ad02f0"),
    "Mr. Ed Pike": ("ed pike", "ef562f41b6d54"),
}


@pytest.mark.parametrize("name", sorted(LEGACY_IDS))
def test_an_existing_librarys_entity_ids_are_unchanged(name: str) -> None:
    normalized, legacy_id = LEGACY_IDS[name]
    assert normalize_name(name) == normalized
    assert entity_id(normalize_name(name), "Character") == legacy_id


@pytest.mark.asyncio
async def test_a_lone_titled_name_keeps_its_id_through_resolution() -> None:
    names = ["M. Ann Vole", "Mme Bo Tarn", "Signora Lia Brun", "Herr Ott Kessel",
             "Don Ruy Salas", "Mr. Ed Pike"]
    result = await resolve_mentions(
        [Mention(n, "Character", "b1", f"{n} spoke.") for n in names], _no_embed, _never)
    assert sorted(e.id for e in result.entities) == sorted(LEGACY_IDS[n][1] for n in names)


def test_match_name_strips_foreign_titles() -> None:
    assert match_name("M. Ann Vole") == "ann vole"
    assert match_name("Mme Bo Tarn") == "bo tarn"
    assert match_name("Mademoiselle Bo Tarn") == "bo tarn"
    assert match_name("Signora Lia Brun") == "lia brun"
    assert match_name("Señor Ruy Salas") == "ruy salas"
    assert match_name("Herr Ott Kessel") == "ott kessel"
    assert match_name("M. de Vole") == "de vole"


def test_a_bare_m_is_a_title_only_as_m_dot_before_a_capital() -> None:
    assert match_name("m. ann vole") == "m ann vole"
    assert match_name("M Ann") == "m ann"
    assert match_name("M.") == "m"
    assert leading_titles("M Ann") == frozenset()


def test_a_name_that_is_only_a_title_keeps_it() -> None:
    assert match_name("Monsieur") == "monsieur"
    assert match_name("Madame") == "madame"


def test_foreign_and_english_spellings_of_one_title_are_one_title() -> None:
    assert leading_titles("Mme Vole") == leading_titles("Mrs. Vole") == {"mrs"}
    assert leading_titles("M. Vole") == leading_titles("Monsieur Vole") == {"mr"}
    assert leading_titles("Mlle Vole") == {"miss"}


@pytest.mark.asyncio
async def test_honorific_merge_of_a_foreign_title() -> None:
    result = await resolve_mentions(
        [Mention("M. Ann Vole", "Character", "b1", "M. Ann Vole bowed."),
         Mention("Ann Vole", "Character", "b1", "Ann Vole left.")],
        _no_embed, _never)
    assert len(result.entities) == 1
    entity = result.entities[0]
    # The untitled name's id; the titled name's old id points at it.
    assert entity.id == LEGACY_IDS["Ann Vole"][1]
    assert set(entity.aliases) == {"ann vole", "m ann vole"}
    assert {(a.alias_id, a.canonical_id) for a in result.aliases} == {
        (LEGACY_IDS["M. Ann Vole"][1], entity.id)}
    assert result.mention_map[("M. Ann Vole", "Character", "b1")] == entity.id


@pytest.mark.asyncio
async def test_different_titles_stay_two_people() -> None:
    # A husband and a wife, by name alone.
    result = await resolve_mentions(
        [Mention("M. Vole", "Character", "b1", "M. Vole bowed."),
         Mention("Mme Vole", "Character", "b1", "Mme Vole smiled.")],
        _no_embed, _never)
    assert len(result.entities) == 2


async def _orthogonal(texts):
    return [[float(i == j) for j in range(len(texts))] for i in range(len(texts))]


@pytest.mark.asyncio
async def test_a_titled_surname_is_not_fused_into_a_full_name() -> None:
    # "Madame Vole" may be Arthur Vole's mother: a title joins exact names only.
    result = await resolve_mentions(
        [Mention("Arthur Vole", "Character", "b1", "Arthur Vole left."),
         Mention("Madame Vole", "Character", "b1", "Madame Vole waved.")],
        _orthogonal, _never)
    assert len(result.entities) == 2
