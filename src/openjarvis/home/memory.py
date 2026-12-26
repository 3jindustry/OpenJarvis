"""Who Jarvis talks with, and what they said. Kept in one file on this computer.

Fixed rules decide what is kept: the person's own words, never a model's summary,
so nothing here is invented. Nothing is kept about someone who gave no name.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.home.names import sounds
from openjarvis.security.file_utils import secure_write_text

logger = logging.getLogger(__name__)

FILE_NAME = "home_memory.json"
_MAX_TALKS = 1000
_MAX_FACTS = 100  # for each person
_MAX_RECALLED = 5
_MAX_CHARS = 250

_PART = r"[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+(?:[-'’][A-Za-zÀ-ÖØ-öø-ÿ]+)*"
_NAME = rf"(?P<name>{_PART}(?: {_PART})?)"
_INTRODUCTION = re.compile(
    r"(?:\b(?i:je m['’]appelle|mon nom(?: à moi)?,? (?:c['’])?est|moi,? c['’]est"
    r"|ici,? c['’]est|je te présente|tu parles (?:avec|à)"
    r"|my name is|this is|you are talking (?:with|to)) "
    + _NAME
    + r"|\b(?i:c['’]est) "
    + _NAME.replace("?P<name>", "?P<caller>")
    + r" (?i:qui (?:te )?parle|à l['’]appareil))"
)
_BEFORE_NAME = re.compile(
    r"^(?:(?:oui|allô|allo|bonjour|salut|ben|euh|c['’]est|moi|ici|it['’]s|hi|hello)"
    r"\b[\s,.!]*)+",
    re.IGNORECASE,
)
_NOT_A_NAME = frozenset(
    "personne rien non oui peu merci stop arrete laisse quelqu devine pourquoi "
    "comment quoi quel quelle est qui bon jarvis ok okay nobody nothing no yes "
    "what why how who thanks".split()
)
_KEEP = re.compile(
    r"^(?:(?:oui|non|ok|bon|hey|jarvis|je veux|j['’]aimerais|il faut|faut|peux[- ]tu"
    r"|tu peux|tu dois|essaie de|que tu|te|ça|please|i want you to)[\s,]+)*"
    r"(?:souviens[- ]toi|(?:te )?souviennes?|souvenir|rappelle[- ]toi"
    r"|retien(?:s|nes?)|retenir|appren(?:ds|dre|nes?)|mémorise[rs]?"
    r"|(?:garde|mets)(?: ça)? (?:en|dans ta) mémoire|note|n['’]oublie pas"
    r"|remember|learn|don['’]t forget)"
    r"(?: (?:bien|ça|ceci))*[\s,:]*(?:que |qu['’]|that |[:,] ?)(?P<fact>.+)",
    re.IGNORECASE,
)
_ABOUT_SOMEONE = re.compile(
    r"\bs['’]appelle(?:nt)? |\bj['’](?:aime|adore|habite)\b|\bje (?:préfère|déteste"
    r"|travaille|suis (?:allergique|né))|\bm(?:a fête|on anniversaire)\b"
    r"|\b(?:mon|ma|mes|notre|nos)\b[^?]{2,40}?(?:\b(?:est|sont|a|ont|aime|travaille"
    r"|habite|fait|vient)\b|\bc['’]est\b)"
    r"|\bj['’]ai (?:un|une|deux|trois|quatre|cinq|six|des|\d+)\b"
    r"|\bje (?:suis (?:un|une|le|la|propriétaire|marié|né)|m['’]occupe|possède|gère)\b"
    r"|\bis called |\bI (?:like|love|hate|prefer|live|work)\b|\bmy birthday\b",
    re.IGNORECASE,
)
# "Non, la salle mécanique est au sous-sol": Jarvis is being corrected.
_CORRECTION = re.compile(
    r"^(?:non|tu te trompes|c['’]est pas ça|no|you are wrong)[\s,.]+"
    r"(?P<fact>(?:\S+\s+){3,}\S+)",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"\?\s*$|^(?:comment|est-ce|qu['’]|que |quel|qui |où |quand|pourquoi|what|who"
    r"|how|where|when|why|do |does |is )",
    re.IGNORECASE,
)
_COMMON = frozenset(
    "avec avait avais avoir cette dans depuis elle est-ce etait etre faire fait "
    "mais meme nous parle parler peux plus pour pourquoi quand quel quelle quelque "
    "quoi sont sur tout toute tres vous about have that this what when where which "
    "with would your jarvis".split()
)


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFD", text.casefold())
    return "".join(char for char in text if not unicodedata.combining(char))


def _words(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9-]{4,}", _plain(text))
    return {word.rstrip("s") for word in words} - _COMMON


def introduction(text: str, expected: bool = False) -> Optional[Tuple[str, str]]:
    """Return the name someone gives and the rest of what they say.

    With *expected*, Jarvis just asked who is speaking, so a bare name counts.
    """
    text = unicodedata.normalize("NFC", text).strip()
    match = _INTRODUCTION.search(text)
    if match:
        name = match.group("name") or match.group("caller")
        rest = f"{text[: match.start()]} {text[match.end() :]}"
        if _plain(name).split()[0] not in _NOT_A_NAME:
            return name, rest.strip(" ,.!;")
    if expected:
        bare = _BEFORE_NAME.sub("", text).strip(" ,.!")
        if re.fullmatch(_NAME, bare) and _plain(bare).split()[0] not in _NOT_A_NAME:
            return bare, ""
    return None


def asks_to_remember(text: str) -> bool:
    return _KEEP.search(text.strip()) is not None


class Memory:
    """People, what they asked to remember, and past conversations.

    With *days* at 0, nothing is written and all is forgotten on exit.
    """

    def __init__(self, path: Path, days: int) -> None:
        self._path, self._days = path, days
        self._unsaved: Dict[str, Any] = {}

    # -- The file, read each time: the memory window can change it ----------

    def _load(self) -> Dict[str, Any]:
        data: Any = self._unsaved
        if self._days > 0:
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                data = {}
            except ValueError:
                # Keep the damaged file: it may hold things worth recovering.
                logger.warning("The memory file was damaged and has been set aside.")
                self._path.replace(self._path.with_suffix(".damaged"))
                data = {}
        if not isinstance(data, dict):
            data = {}
        data.setdefault("people", {})
        data.setdefault("talks", [])
        return data

    def _save(self, data: Dict[str, Any], now: datetime) -> None:
        if self._days <= 0:
            self._unsaved = data
            return
        oldest = (now - timedelta(days=self._days)).isoformat()
        data["talks"] = [t for t in data["talks"] if t["at"] >= oldest][-_MAX_TALKS:]
        text = json.dumps(data, ensure_ascii=False, indent=1)
        secure_write_text(self._path, text)

    def expire(self, now: datetime) -> None:
        """Drop the conversations that are too old."""
        if self._days > 0 and self._path.exists():
            self._save(self._load(), now)

    # -- People -------------------------------------------------------------

    def people(self) -> List[str]:
        return list(self._load()["people"])

    def knows(self, name: str) -> bool:
        people = [_plain(known) for known in self.people()]
        return bool(difflib.get_close_matches(_plain(name), people, 1, 0.85))

    def meet(self, name: str, now: datetime) -> Tuple[str, bool]:
        """Return the known spelling of *name*, and whether it was known."""
        data = self._load()
        by_plain = {_plain(known): known for known in data["people"]}
        close = difflib.get_close_matches(_plain(name), by_plain, n=1, cutoff=0.85)
        if close:
            return by_plain[close[0]], True
        data["people"][name] = {"since": now.isoformat(), "facts": []}
        self._save(data, now)
        return name, False

    def set_sound(self, name: str, sound: str, now: datetime) -> None:
        """Keep how to say this name aloud."""
        data = self._load()
        if name in data["people"]:
            data["people"][name]["sound"] = sound
            self._save(data, now)

    def sounds(self) -> Dict[str, str]:
        """How to say each known name aloud."""
        return {
            name: person.get("sound") or sounds(name)[0]
            for name, person in self._load()["people"].items()
        }

    def last_speaker(self, since: datetime) -> str:
        """Who Jarvis talked with last, unless that was before *since*."""
        talks = self._load()["talks"]
        if talks and talks[-1]["at"] >= since.isoformat():
            return talks[-1]["with"]
        return ""

    def forget(self, name: Optional[str] = None) -> None:
        """Forget one person, or everything."""
        if name is None:
            self._unsaved = {}
            self._path.unlink(missing_ok=True)
            self._path.with_suffix(".damaged").unlink(missing_ok=True)
            return
        data = self._load()
        data["people"].pop(name, None)
        data["talks"] = [talk for talk in data["talks"] if talk["with"] != name]
        self._save(data, datetime.now())

    # -- What was said ------------------------------------------------------

    def keep_fact(self, name: str, text: str, now: datetime) -> bool:
        """Keep a sentence worth remembering. True when it was asked for."""
        asked = _KEEP.search(text.strip())
        corrected = _CORRECTION.search(text.strip())
        if not asked and (
            _QUESTION.search(text) or not (corrected or _ABOUT_SOMEONE.search(text))
        ):
            return False
        said = asked or corrected
        fact = (said.group("fact") if said else text).strip()[:_MAX_CHARS]
        data = self._load()
        if name in data["people"]:
            facts = data["people"][name]["facts"]
            if fact not in [known["text"] for known in facts]:
                facts.append({"at": now.isoformat(), "text": fact})
                data["people"][name]["facts"] = facts[-_MAX_FACTS:]
                self._save(data, now)
        return bool(asked)

    def keep_talk(self, name: str, question: str, answer: str, now: datetime) -> None:
        data = self._load()
        data["talks"].append(
            {
                "at": now.isoformat(),
                "with": name,
                "question": question[:_MAX_CHARS],
                "answer": answer[:_MAX_CHARS],
            }
        )
        self._save(data, now)

    def facts(self, name: str) -> List[Dict[str, str]]:
        return self._load()["people"].get(name, {}).get("facts", [])

    def recall(self, name: str, question: str, now: datetime) -> List[Dict[str, str]]:
        """Past exchanges with this person about the same words or that day."""
        plain, days = _plain(question), 0
        if "avant-hier" in plain or "avant hier" in plain:
            days = 2
        elif re.search(r"\b(?:hier|yesterday)\b", plain):
            days = 1
        day = (now - timedelta(days=days)).date().isoformat() if days else ""
        last_time = re.search(
            r"derniere fois|on a parle|on parlait|we talk|last time", plain
        )
        wanted = _words(question)
        found = []
        for talk in self._load()["talks"]:
            if talk["with"] != name:
                continue
            score = len(wanted & _words(f"{talk['question']} {talk['answer']}"))
            if day:
                score = 1 + score if talk["at"].startswith(day) else 0
            elif last_time:
                score += 1
            if score:
                found.append((score, talk["at"], talk))
        best = sorted(found, key=lambda item: item[:2])[-_MAX_RECALLED:]
        return sorted((talk for *_, talk in best), key=lambda talk: talk["at"])

    def as_text(self, words: Dict[str, str]) -> str:
        """Everything kept, for the person to read."""
        data, lines = self._load(), []
        for name, person in data["people"].items():
            lines += [name, "-" * len(name)]
            lines += [f"• {fact['text']}" for fact in person["facts"]]
            for talk in reversed([t for t in data["talks"] if t["with"] == name]):
                at = talk["at"][:16].replace("T", " ")
                answer = talk["answer"] or words["not_kept"]
                lines += [f"{at}  {talk['question']}", f"    Jarvis : {answer}"]
            lines.append("")
        return "\n".join(lines) or words["empty"]


__all__ = ["FILE_NAME", "Memory", "asks_to_remember", "introduction"]
