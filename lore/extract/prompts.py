"""Extraction prompt. Imported by both tiers — never duplicated in the kernel."""
from __future__ import annotations

PREFERRED_PREDICATES: tuple[str, ...] = (
    "ALLEGIANCE_TO",
    "MEMBER_OF",
    "LOCATED_IN",
    "POSSESSES",
    "INTERACTS_WITH",
    "OPPOSES",
    "LOVES",
    "KILLS",
    "BECOMES",
    "EXPERIENCES",
    "PARENT_OF",
    "CHILD_OF",
    "SIBLING_OF",
    "SPOUSE_OF",
)

# One line per preferred predicate: what it means and which kinds it joins.
# The extractor used BECOMES for anything near "turns up at" or "ends up in"
# without these (a person BECOMES a festival, a city, a political party).
PREDICATE_MEANINGS: dict[str, str] = {
    "ALLEGIANCE_TO": "Character/Faction -> Character/Faction: is loyal to, serves or "
                     "works for",
    "MEMBER_OF": "Character -> Faction: belongs to or joins a group, family, order "
                 "or army",
    "LOCATED_IN": "any -> Place: is, lives, stays or arrives somewhere",
    "POSSESSES": "Character/Faction -> Object/Place: owns, holds or carries",
    "INTERACTS_WITH": "Character -> Character: meets, talks to or deals with",
    "OPPOSES": "Character/Faction -> Character/Faction: fights, hates, works "
               "against or distrusts",
    "LOVES": "Character -> Character (or a place or thing): loves or is in love "
             "with",
    "KILLS": "Character/Faction -> Character: causes the death of (not \"dies\", "
             "not \"is killed by\")",
    "BECOMES": "Character -> Character/Concept: turns into another identity, "
               "name, title, role or state (\"the apprentice becomes the master\")",
    "EXPERIENCES": "Character -> Event/Concept: attends, goes through or "
                   "witnesses an event or condition",
    "PARENT_OF": "Character -> Character: is the father or mother of",
    "CHILD_OF": "Character -> Character: is the son or daughter of",
    "SIBLING_OF": "Character -> Character: is the brother or sister of",
    "SPOUSE_OF": "Character -> Character: is married to (the husband or wife of)",
}

_TEMPLATE = """You extract a knowledge graph from a passage of a novel.

Read the PASSAGE and return every entity it names and every relationship it \
states or clearly implies.

Rules:
- Use the entity's fullest name as written in the passage.
- Prefer these predicates when one fits (subject kind -> object kind: meaning):
{predicates}
  Otherwise use a short SCREAMING_SNAKE_CASE verb phrase.
- BECOMES is only for a change of identity, name, title, role or state. \
Attending or going through an event is EXPERIENCES; joining a group is \
MEMBER_OF; being or arriving somewhere is LOCATED_IN.
- The subject is the one doing it: "A was killed by B" is B KILLS A.
- Skip a relationship the passage doesn't state.
- `evidence` must be a verbatim span copied from the passage that supports the \
relationship. Never invent or paraphrase it.
- `confidence` is 0.0-1.0: use 0.9+ when the passage states it outright, 0.5-0.7 \
when it is implied, below 0.5 when it is a guess.
- Extract only what this passage supports. Return empty lists rather than \
speculating.

PASSAGE:
{chunk_text}
"""


def build_prompt(chunk_text: str) -> str:
    return _TEMPLATE.format(
        predicates="\n".join(f"  - {p}: {PREDICATE_MEANINGS[p]}"
                              for p in PREFERRED_PREDICATES),
        chunk_text=chunk_text
    )
