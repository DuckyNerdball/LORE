"""Where a sentence of written prose ends: the one splitter the writer's
guards (write.split_items) and the interpretive checks (interpret._single) use.

A sentence ends at . ! ? before a capital or an opening quote, unless the word
before the stop is a title or an abbreviation ("Mr.", "No.", "St.") or a single
capital letter: an initial ("J. Smith") or the French "M." (Monsieur). Graded
2026-12: without that, a name such as "M. Dupont" was split after "M." and the
citation landed inside it ("M. [11] Dupont").
"""
from __future__ import annotations

import re

# Each a fixed-width lookbehind (Python's `re` needs one per alternative).
TITLES = ("Mr", "Mrs", "Ms", "Dr", "St", "No", "Col", "Capt", "Maj", "Gen", "Jr", "Sr", "vs",
          "Mme", "Mmes", "Mlle", "Mlles", "MM", "Messrs", "Mons", "Prof", "Rev", "Hon", "Lt",
          "Sgt", "Gov", "Esq")
ABBREV = "".join(rf"(?<!\b{t}\.)" for t in TITLES) + r"(?<!\b[A-Z]\.)"
SENTENCE_END = re.compile(rf"{ABBREV}(?<=[.!?])\s+(?=[A-Z“\"'])")


def split_sentences(text: str) -> list[str]:
    """`text` cut into its sentences, stripped, empty pieces dropped."""
    return [p.strip() for p in SENTENCE_END.split(text.strip()) if p.strip()]
