"""Deterministic text helpers: words, sentences and numbers. Standard library only."""

from __future__ import annotations

import re
import unicodedata

STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "many",
        "me",
        "my",
        "of",
        "on",
        "or",
        "the",
        "to",
        "up",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "you",
        "your",
        "with",
        "we",
        "our",
        "this",
        "that",
        "there",
        "their",
        "tell",
        "about",
        "please",
    ]
)

_WORD = re.compile(r"[a-z0-9]+")
_SENT = re.compile(r"(?<=[.!?])\s+")
# A number with optional thousands groups ("4,172", "4 172", "4.172" is read as a decimal) and an
# optional decimal part. Thin and no-break spaces count as group separators.
# A number standing on its own: digits inside a word, such as a run id "c13b6fe3", are not numbers.
_NUMBER = re.compile(r"(?<!\w)(?:\d{1,3}(?:[,\u00a0\u202f ]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?!\w)")


def normalise(text: str) -> str:
    """NFKC-normalised, lower-cased, whitespace collapsed. Used before any text comparison."""
    return " ".join(unicodedata.normalize("NFKC", text).lower().split())


def tokenize(text: str) -> list[str]:
    """Lower-case alphanumeric tokens."""
    return _WORD.findall(normalise(text))


def stem(token: str) -> str:
    """Harman's S-stemmer: conflate plural forms only (refunds -> refund, policies -> policy)."""
    if len(token) <= 3:
        return token
    if token.endswith("ies") and not token.endswith(("eies", "aies")):
        return token[:-3] + "y"
    if token.endswith("es") and not token.endswith(("aes", "ees", "oes")):
        return token[:-1]
    if token.endswith("s") and not token.endswith(("us", "ss")):
        return token[:-1]
    return token


def salient(text: str) -> list[str]:
    """Content tokens: stopwords and one-character tokens removed, plurals conflated."""
    return [stem(t) for t in tokenize(text) if t not in STOPWORDS and len(t) > 1]


def coverage(query: str, text: str) -> float:
    """Share of the query's content tokens that appear in `text` (0.0 for an empty query)."""
    q = set(salient(query))
    if not q:
        return 0.0
    return len(q & set(salient(text))) / len(q)


def sentences(text: str) -> list[str]:
    """Trimmed sentences. Markdown heading lines are structure, not statements, and are skipped."""
    out: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        out.extend(part.strip() for part in _SENT.split(line) if part.strip())
    return out


def numbers(text: str) -> list[str]:
    """Every number standing on its own in `text`, canonicalised: group separators removed
    ("4,172" -> "4172")."""
    found = _NUMBER.findall(unicodedata.normalize("NFKC", text))
    return [re.sub(r"[,\u00a0\u202f ]", "", n) for n in found]


_YEAR = re.compile(r"(?:19|20)\d\d")


def figures(text: str) -> list[str]:
    """Numbers of three or more digits: the kind of figure an answer states. Citation markers
    such as "[1]" and list numbers are not figures, and neither is a year written as four bare
    digits from 1900 to 2099 ("as of 2026"). No planted value is in that range. Written with a
    separator ("2,031"), it is a figure."""
    out: list[str] = []
    for raw in _NUMBER.findall(unicodedata.normalize("NFKC", text)):
        if _YEAR.fullmatch(raw):
            continue
        n = numbers(raw)[0]
        if len(n.split(".")[0]) >= 3:
            out.append(n)
    return out


def number_spans(text: str) -> list[tuple[int, int, str]]:
    """(start, end, canonical) for every number standing on its own in `text`, for highlighting.
    Offsets index the text as given; only NFKC-stable text is matched."""
    return [
        (m.start(), m.end(), re.sub(r"[,\u00a0\u202f ]", "", m.group()))
        for m in _NUMBER.finditer(text)
    ]
