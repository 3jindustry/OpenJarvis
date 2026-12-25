"""Find out which microphone and which speech model hear a person best.

The person reads a few sentences. Every microphone listens at once, so that the
comparison is fair. The sound stays in memory and is gone when the window closes.
Only the scores, and what the models understood of these sentences, are saved.
"""

from __future__ import annotations

import difflib
import json
import re
import threading
import time
from typing import Any

from openjarvis.core.config import load_config
from openjarvis.core.paths import get_config_dir
from openjarvis.home.listening import (
    BLOCK,
    PARAKEET,
    SAMPLE_RATE,
    Recognizer,
    _plain,
    after_wake_word,
    choose_microphone,
    inputs,
    level,
)

RESULT_FILE = "home_voice_test.json"
_SECONDS = 5
# Listening through one of these switches it to telephone sound.
_NOT_HERE = re.compile(r"hands.?free|mains.libres|bluetooth|mapp", re.I)

_TEXT = {
    "en": {
        "title": "Jarvis: voice test",
        "intro": "Sit where you usually talk to Jarvis. Read each sentence aloud, in "
        "your normal voice.\n\nThe sound is not saved. Only the result is kept.",
        "start": "Start",
        "speak": "Say now:",
        "wait": "I am comparing the microphones…",
        "done": "“Jarvis” was heard {count} times out of {total}.\n\nBest microphone: "
        "{microphone}. I will use it.",
        "failed": "The test did not work. Check the microphone.",
        "close": "Close",
        "sentences": [
            "Jarvis, is everything all right?",
            "Jarvis, turn on the garage light.",
            "Jarvis, how cold is it in the workshop?",
            "Jarvis!",
            "Hello Jarvis, how are you?",
        ],
    },
    "fr": {
        "title": "Jarvis : test de ta voix",
        "intro": "Place-toi où tu parles à Jarvis d'habitude. Lis chaque phrase à voix "
        "haute, avec ta voix normale.\n\nLe son n'est pas enregistré. Seul le "
        "résultat est gardé.",
        "start": "Commencer",
        "speak": "Dis maintenant :",
        "wait": "Je compare les micros…",
        "done": "« Jarvis » a été entendu {count} fois sur {total}.\n\nMeilleur "
        "micro : {microphone}. Je vais m'en servir.",
        "failed": "Le test n'a pas marché. Vérifie le micro.",
        "close": "Fermer",
        "sentences": [
            "Jarvis, est-ce que tout est correct ?",
            "Jarvis, allume la lumière du garage.",
            "Jarvis, fait-tu frette dans la salle mécanique ?",
            "Jarvis !",
            "Bonjour Jarvis, comment ça va ?",
        ],
    },
}


def closeness(expected: str, heard: str) -> float:
    """Return how much of the sentence was understood, from 0 to 1."""
    one, two = (re.findall(r"[a-z0-9]+", _plain(text)) for text in (expected, heard))
    return difflib.SequenceMatcher(None, one, two, autojunk=False).ratio()


def compare(
    sounds: dict[str, list[Any]], sentences: list[str], recognizer: Any, models: list
) -> dict[str, Any]:
    """Recognize every sentence with each microphone and model, and rank them."""
    results: dict[str, Any] = {}
    for microphone, recordings in sounds.items():
        results[microphone] = {
            "level": [round(level(sound)) for sound in recordings],
            "models": {},
        }
        for model in models:
            heard, started = [], time.monotonic()
            for sound in recordings:
                heard.append(recognizer.transcribe(model, sound))
            spent = time.monotonic() - started
            scores = [closeness(*pair) for pair in zip(sentences, heard)]
            results[microphone]["models"][model] = {
                "heard": heard,
                "named": sum(
                    after_wake_word(t, anywhere=True) is not None for t in heard
                ),
                "understood": round(sum(scores) / len(scores), 2),
                "seconds": round(spent / len(heard), 2),
            }

    def score(microphone: str) -> tuple[int, float]:
        found = results[microphone]["models"].values()
        return sum(m["named"] for m in found), sum(m["understood"] for m in found)

    return {"best": max(results, key=score), "microphones": results}


class Recorder:
    """Every microphone of this computer, at the same time."""

    def __init__(self) -> None:
        import sounddevice as sd

        self._kept: dict[str, list] = {}
        self._streams = []
        for name, number in inputs().items():
            if _NOT_HERE.search(name):
                continue
            blocks: list = []
            try:
                stream = sd.InputStream(
                    device=number,
                    samplerate=SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    blocksize=BLOCK,
                    callback=lambda data, *_, to=blocks: to.append(data[:, 0].copy()),
                )
                stream.start()
            except sd.PortAudioError:
                continue  # listed by the system, but not connected
            self._streams.append(stream)
            self._kept[name] = blocks

    def record(self, seconds: float) -> dict[str, Any]:
        import numpy as np

        for blocks in self._kept.values():
            blocks.clear()
        time.sleep(seconds)
        return {
            name: np.concatenate(blocks)
            for name, blocks in self._kept.items()
            if blocks
        }

    def close(self) -> None:
        for stream in self._streams:
            stream.close()


def main() -> None:
    import tkinter as tk
    from tkinter import ttk

    config = load_config()
    words = _TEXT.get(config.tools.home_assistant.language, _TEXT["en"])
    sentences = words["sentences"]
    models = list(dict.fromkeys([PARAKEET, config.speech.model]))

    root = tk.Tk()
    root.title(words["title"])
    root.geometry("620x300")
    root.attributes("-topmost", True)
    small = tk.StringVar(value="")
    large = tk.StringVar(value=words["intro"])
    ttk.Label(root, textvariable=small, font=("Segoe UI", 12)).pack(pady=(24, 6))
    text = ttk.Label(
        root,
        textvariable=large,
        font=("Segoe UI", 15),
        wraplength=560,
        justify="center",
    )
    text.pack(expand=True)
    progress = ttk.Progressbar(root, maximum=len(sentences), length=420)
    progress.pack()
    button = ttk.Button(root, text=words["start"])
    button.pack(pady=18)

    # Tk is only touched from its own thread.
    def show(above: str, sentence: str, step: int) -> None:
        def draw() -> None:
            small.set(above)
            large.set(sentence)
            progress["value"] = step

        root.after(0, draw)

    def work() -> None:
        try:
            recognizer = Recognizer(config.speech)
            recorder = Recorder()
            sounds: dict[str, list] = {}
            try:
                for step, sentence in enumerate(sentences):
                    show(words["speak"], sentence, step)
                    for name, sound in recorder.record(_SECONDS).items():
                        sounds.setdefault(name, []).append(sound)
            finally:
                recorder.close()
            show("", words["wait"], len(sentences))
            complete = {n: s for n, s in sounds.items() if len(s) == len(sentences)}
            result = compare(complete, sentences, recognizer, models)
            (get_config_dir() / RESULT_FILE).write_text(
                json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
            )
            best = result["best"]
            choose_microphone(best)
            found = result["microphones"][best]["models"].values()
            message = words["done"].format(
                count=max(m["named"] for m in found),
                total=len(sentences),
                microphone=best,
            )
        except Exception as exc:
            (get_config_dir() / RESULT_FILE).write_text(
                json.dumps({"error": type(exc).__name__}), encoding="utf-8"
            )
            message = words["failed"]
        show("", message, len(sentences))
        root.after(0, lambda: button.configure(state="normal"))

    def start() -> None:
        button.configure(text=words["close"], command=root.destroy, state="disabled")
        threading.Thread(target=work, daemon=True).start()

    button.configure(command=start)
    root.eval("tk::PlaceWindow . center")
    root.lift()
    root.mainloop()


if __name__ == "__main__":
    main()
