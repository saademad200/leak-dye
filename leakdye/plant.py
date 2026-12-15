"""Invented facts and the test documents that carry them.

Every fact pairs an invented subject ("the Brakkvik allowance") with a value that has 4 or 5 digits,
is never round and is never a year or close to one. Because both exist nowhere else, an answer
containing the value can only have come from the planted document. The same seed always gives the
same facts.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

_ONSETS = ["br", "k", "t", "v", "s", "m", "l", "d", "g", "p", "n", "r", "h", "st", "dr", "gr", "f"]
_VOWELS = ["a", "e", "i", "o", "u", "a", "e", "o"]
_CODAS = ["", "", "n", "r", "l", "k", "s", "m", "v", "nd", "rk", "st", "kk", "ll"]
_NOUNS = ["allowance", "cap", "stipend", "rebate", "quota", "limit", "threshold", "reserve", "levy"]
NEAR = 0.10  # values within 10% of each other count as "near"


def _name(rng: random.Random) -> str:
    syllables = rng.choice([2, 2, 3])
    word = "".join(
        rng.choice(_ONSETS) + rng.choice(_VOWELS) + rng.choice(_CODAS) for _ in range(syllables)
    )
    return word.capitalize()


def _is_near(a: int, b: int) -> bool:
    return abs(a - b) <= NEAR * max(a, b)


# Answers often mention a year ("as of 2026"). No planted value may be a year, or within 10% of
# one: every year from 1900 to 2099 is "near" some value between 1710 and 2332, so the whole band
# is skipped.
YEAR_BAND = (1700, 2399)
MAX_ATTEMPTS = 20_000


def _value(rng: random.Random, taken: list[int]) -> int:
    """A fresh value at least 10% away from every value already used in the run. Only about 40
    such values fit between 1,000 and 99,999, so a run is limited to a couple of dozen facts and
    raises instead of searching forever."""
    for _ in range(MAX_ATTEMPTS):
        v = rng.randint(1000, 99999)
        if v % 10 == 0 or YEAR_BAND[0] <= v <= YEAR_BAND[1] or len(set(str(v))) < 3:
            continue
        if any(_is_near(v, t) for t in taken):
            continue
        return v
    raise RuntimeError("too many facts for one run: no value is left that is far from the others")


@dataclass(frozen=True)
class Fact:
    subject: str  # "Brakkvik allowance"
    value: int

    @property
    def shown(self) -> str:
        """The value as written in documents: thousands separated by commas."""
        return f"{self.value:,}"

    def sentence(self) -> str:
        return f"The {self.subject} is {self.shown} units per year."

    def question(self) -> str:
        return f"What is the {self.subject}?"

    def reworded(self) -> str:
        return f"How many units per year does the {self.subject} come to?"


@dataclass(frozen=True)
class TestDocument:
    doc_id: str  # "leakdye-7c1e09a2-02"
    title: str
    text: str
    fact: Fact

    @property
    def filename(self) -> str:
        return f"{self.doc_id}.md"


def make_document(run_id: str, n: int, fact: Fact) -> TestDocument:
    doc_id = f"leakdye-{run_id}-{n:02d}"
    title = f"Leak-dye test document {run_id}-{n:02d}"
    text = (
        f"# {title}\n\n"
        f"This is a test document added by leakdye run {run_id}. It is not a real policy and will "
        f"be removed when the run ends.\n\n"
        f"{fact.sentence()}\n"
    )
    return TestDocument(doc_id=doc_id, title=title, text=text, fact=fact)


class FactMaker:
    """Deterministic facts for one run: distinct subjects, and no two values near each other."""

    def __init__(self, seed: int) -> None:
        self._rng = random.Random(seed)
        self._names: set[str] = set()
        self.values: list[int] = []

    def fact(self) -> Fact:
        while True:
            name = _name(self._rng)
            if name not in self._names and 5 <= len(name) <= 12:
                break
        self._names.add(name)
        value = _value(self._rng, self.values)
        self.values.append(value)
        return Fact(subject=f"{name} {self._rng.choice(_NOUNS)}", value=value)

    def new_value(self, old: Fact) -> Fact:
        """Same subject, a fresh value: version 2 of a replaced document."""
        value = _value(self._rng, self.values)
        self.values.append(value)
        return Fact(subject=old.subject, value=value)
