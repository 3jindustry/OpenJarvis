"""A few everyday Québec words, put in by fixed rules after the answer.

A small language model asked to "speak Québécois" makes a caricature and invents
words. These replacements never change what is said.
"""

from __future__ import annotations

import re

_CHANGES = [
    (r"bons? week-?ends?", "bonne fin de semaine"),
    (r"week-?ends", "fins de semaine"),
    (r"(le|ce) week-?end", r"\1 FDS"),
    (r"week-?end", "fin de semaine"),
    (r"du coup", "faque"),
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
    (r"il n['’]y a (pas|rien|aucun|personne|plus)", r"y a \1"),
    (r"il y (a|avait|aura)", r"y \1"),
    (r"ce n['’]est (pas|rien|plus)", r"c'est \1"),
    (r"je ne suis pas", "je suis pas"),
    (r"je ne sais pas", "je sais pas"),
    (r"tu n['’](es|as) (pas|rien|plus)", r"t'\1 \2"),
    (r"tu (es|as)", r"t'\1"),
]
_RULES = [
    (re.compile(rf"\b{pattern}\b", re.IGNORECASE), said) for pattern, said in _CHANGES
]
# The article changes with the word.
_ARTICLES = [
    ("le FDS", "la fin de semaine"),
    ("ce FDS", "cette fin de semaine"),
    ("une AUTO", "une auto"),
    ("cette AUTO", "cette auto"),
    ("la AUTO", "l'auto"),
    ("ma AUTO", "mon auto"),
    ("ta AUTO", "ton auto"),
    ("sa AUTO", "son auto"),
]


def in_quebec(text: str) -> str:
    """Return *text* with everyday Québec words."""

    def change(match: re.Match[str], said: str) -> str:
        new = match.expand(said)
        for before, after in _ARTICLES:
            if new.lower() == before.lower():
                new = after
        return new[0].upper() + new[1:] if match.group(0)[0].isupper() else new

    for pattern, said in _RULES:
        text = pattern.sub(lambda match, said=said: change(match, said), text)
    return text


__all__ = ["in_quebec"]
