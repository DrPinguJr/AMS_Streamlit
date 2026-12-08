"""Conservative text normalisation. Nothing here discards name components."""

from __future__ import annotations

import re
import unicodedata

_DASHES = re.compile(r"[‐‑‒–—―−]")
_SPACES = re.compile(r"[\s   ]+")


def clean(value: str) -> str:
    """NFC, unify non-breaking spaces and runs of whitespace, strip. Case is kept."""
    return _SPACES.sub(" ", unicodedata.normalize("NFC", value)).strip()


def key(value: str) -> str:
    """Comparison key: ``clean`` plus casefold. Punctuation is preserved."""
    return clean(value).casefold()


def label_key(value: str) -> str:
    """Key for sheet labels: also unifies the various hyphen/dash characters."""
    return key(_DASHES.sub("-", value))


def same(a: str | None, b: str | None) -> bool:
    return a is not None and b is not None and key(a) == key(b)
