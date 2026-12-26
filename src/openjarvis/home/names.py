"""How Jarvis says people's names aloud.

The French voice reads some names as English words. A name keeps its spelling on
the screen; only the voice gets another one, which the person can correct.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Dict, List

# Said with an English J in Québec, and with a sounded final "n".
_ENGLISH_J = frozenset(
    "jack jackson jason jayden jennifer jessica jimmy joey johnny jordan justin".split()
)
_COMPLAINT = re.compile(
    r"\b(?:prononc\w*|pronounc\w*|dis\w* mal|say\w* .*wrong)\b.*\b(?:noms?|names?)\b"
    r"|\b(?:noms?|names?)\b.*\b(?:prononc\w*|pronounc\w*|mal dit)\b"
)
_NO = re.compile(r"^(?:non|no|nope|pas|toujours pas|encore mal|c est pas|still)\b")


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFD", text.casefold())
    return re.sub(r"[^a-z]+", " ", re.sub(r"[\u0300-\u036f]", "", text)).strip()


def says_name_badly(text: str) -> bool:
    return _COMPLAINT.search(_plain(text)) is not None


def is_no(text: str) -> bool:
    return _NO.search(_plain(text)) is not None


def sounds(name: str) -> List[str]:
    """Return spellings that make a French voice say *name* in different ways."""
    simple = re.sub(r"(?i)th", lambda m: "T" if m[0][0] == "T" else "t", name)
    sounded = re.sub(r"an$", "ane", simple)
    found = [name]
    if _plain(name) in _ENGLISH_J:
        found = [re.sub(r"^J", "Dj", sounded), sounded, re.sub(r"^J", "Dj", simple)]
    elif simple != name:
        # "Jonathan" is French too, and is then said "Jonatan".
        found = [simple, sounded, re.sub(r"^J", "Dj", sounded)]
    return list(dict.fromkeys([*found, simple, name]))


def aloud(text: str, known: Dict[str, str]) -> str:
    """Replace the names in *text* with the spelling for the voice."""
    for name, sound in known.items():
        text = re.sub(rf"\b{re.escape(name)}\b", lambda _, to=sound: to, text)
    return text


__all__ = ["aloud", "is_no", "says_name_badly", "sounds"]
