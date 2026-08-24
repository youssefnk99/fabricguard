"""Deterministic text normalisation used before any comparison.

Normalisation has one job: make two spellings of the same intent comparable
without ever making two different things look identical. Every function here is
pure, stdlib-only and free of locale or randomness, so the same input yields the
same output on any machine.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

__all__ = [
    "normalize_identifier",
    "normalize_name",
    "similarity",
    "tokenize",
]

_NON_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")
_WHITESPACE = re.compile(r"\s+")


def _strip_accents(value: str) -> str:
    """Decompose to NFKD and drop combining marks, so 'Repartition' == 'Répartition'."""
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def normalize_name(raw: str) -> str:
    """Reduce a display name to its comparable form.

    The transformation is: strip accents, casefold, replace every run of
    non-alphanumeric characters with a single space, then collapse and trim.

    ``"Ventes  Régionales_2026 (v2)"`` becomes ``"ventes regionales 2026 v2"``.

    Note what this deliberately does *not* do: it does not remove environment
    decorations, version suffixes or team prefixes. Those tokens genuinely
    distinguish artifacts often enough that silently deleting them would merge
    unrelated things. When a team's convention differs per environment, the
    correct answer is an explicit source mapping in the fixture, not a smarter
    normaliser.
    """
    folded = _strip_accents(raw).casefold()
    spaced = _NON_ALPHANUMERIC.sub(" ", folded)
    return _WHITESPACE.sub(" ", spaced).strip()


def normalize_identifier(raw: str | None) -> str | None:
    """Reduce a logical or technical identifier to its comparable form.

    Identifiers are compared case-insensitively with surrounding whitespace
    removed, but are otherwise left intact: their internal punctuation carries
    meaning. A blank or whitespace-only value is treated as absent, because an
    empty string is not an identity claim.
    """
    if raw is None:
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    return stripped.casefold()


def tokenize(raw: str) -> tuple[str, ...]:
    """Split a name into normalised word tokens."""
    normalized = normalize_name(raw)
    if not normalized:
        return ()
    return tuple(normalized.split(" "))


def similarity(left: str, right: str) -> float:
    """Ratio between 0.0 and 1.0 describing how close two names read.

    Backed by :class:`difflib.SequenceMatcher` over the normalised forms, which is
    deterministic and dependency-free. The result is rounded to four decimals so
    that it serialises identically across platforms and never introduces a
    floating-point diff between two runs of the same scan.

    This score is only ever used to *propose* a candidate for human review. It is
    never sufficient to place two artifacts in the same match group.
    """
    left_normalized = normalize_name(left)
    right_normalized = normalize_name(right)
    if not left_normalized or not right_normalized:
        return 0.0
    if left_normalized == right_normalized:
        return 1.0
    ratio = SequenceMatcher(None, left_normalized, right_normalized).ratio()
    return round(ratio, 4)
