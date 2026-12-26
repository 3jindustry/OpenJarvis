"""A few everyday Québec words, put in by fixed rules after the answer.

A small language model asked to "speak Québécois" makes a caricature and invents
words. These replacements never change what is said.
"""

from __future__ import annotations

import re

_CHANGES = [
    (r"du coup(?=,)", "faque"),
    (r"je t['’]en prie", "ça me fait plaisir"),
    (r"(?:petit[- ]déjeuner)", "déjeuner"),
    (r"(une|la|cette) voiture", r"\1 AUTO"),
    (r"(ma|ta|sa) voiture", r"\1 AUTO"),
    (r"e-?mails", "courriels"),
    (r"e-?mail", "courriel"),
    (r"shopping", "magasinage"),
    (r"parking", "stationnement"),
    (r"(mon|ton|son) petit (?:ami|copain)", r"\1 chum"),
    (r"(ma|ta|sa) petite (?:amie|copine)", r"\1 blonde"),
    (r"rien à foutre", "rien à faire"),
    (r"il n['’]y a (pas|rien|aucun|personne)", r"y a \1"),
    (r"(?<!s['’])il y (a|avait|aura)", r"y \1"),
    (r"ce n['’]est (pas|rien)", r"c'est \1"),
    (r"je ne suis pas", "je suis pas"),
    (r"je ne sais pas", "je sais pas"),
    (r"tu n['’](es|as) (pas|rien)", r"t'\1 \2"),
    (r"tu (es|as)", r"t'\1"),
]
_RULES = [
    (re.compile(rf"\b{pattern}\b", re.IGNORECASE), said) for pattern, said in _CHANGES
]
# The article changes with the word.
_ARTICLES = [
    ("une AUTO", "une auto"),
    ("cette AUTO", "cette auto"),
    ("la AUTO", "l'auto"),
    ("ma AUTO", "mon auto"),
    ("ta AUTO", "ton auto"),
    ("sa AUTO", "son auto"),
]

# Without "ne", "plus" would mean the opposite, so those sentences stay as they are.

_FEMININE = {
    **{"un": "une", "le": "la", "ce": "cette", "du": "de la", "au": "à la"},
    **{"mon": "ma", "ton": "ta", "son": "sa", "bon": "bonne", "beau": "belle"},
    **{"long": "longue", "petit": "petite", "gros": "grosse", "premier": "première"},
    **{"dernier": "dernière", "prochain": "prochaine", "passé": "passée"},
}
_BEFORE = "un|le|ce|du|au|mon|ton|son|bon|beau|long|petit|gros|premier|dernier|prochain"
_WEEKEND = re.compile(
    rf"\b(?P<before>(?:(?:{_BEFORE}) )*)week-?end(?P<many>s)?\b"
    r"(?P<after> (?:prochain|dernier|passé)\b)?",
    re.IGNORECASE,
)


def _weekend(match: re.Match[str]) -> str:
    """A "week-end" is masculine and a "fin de semaine" is feminine."""
    if match.group("many"):
        return f"{match.group('before')}fins de semaine{match.group('after') or ''}"
    before = [_FEMININE[word.lower()] for word in match.group("before").split()]
    after = [_FEMININE[word.lower()] for word in (match.group("after") or "").split()]
    new = " ".join([*before, "fin de semaine", *after])
    return new[0].upper() + new[1:] if match.group(0)[0].isupper() else new


def in_quebec(text: str) -> str:
    """Return *text* with everyday Québec words."""

    def change(match: re.Match[str], said: str) -> str:
        new = match.expand(said)
        for before, after in _ARTICLES:
            if new.lower() == before.lower():
                new = after
        return new[0].upper() + new[1:] if match.group(0)[0].isupper() else new

    text = _WEEKEND.sub(_weekend, text)
    for pattern, said in _RULES:
        text = pattern.sub(lambda match, said=said: change(match, said), text)
    return text


__all__ = ["in_quebec"]
