"""Talk with Jarvis without a window: say "Jarvis" or click the icon.

Runs in its own process, so that a sound driver or speech model problem never
stops the alerts. The icon sends one command per line on stdin (``talk``, ``on``,
``off``) and reads the microphone's state on stdout. Closing stdin ends it.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from typing import Any, Callable, Optional

from openjarvis.core.config import load_config
from openjarvis.core.paths import get_config_dir
from openjarvis.home.listening import (
    Ear,
    Recognizer,
    after_wake_word,
    chosen_microphone,
    is_yes,
)

logger = logging.getLogger("openjarvis.home.voice")

_ANSWER_SECONDS = 7.0  # to start speaking after the chime
_PAUSE_SECONDS = 1.5  # after the name alone, before asking "Yes?"
_RETRY_SECONDS = 10.0
_KEEP_READY_SECONDS = 240.0  # Ollama forgets a model after 5 minutes
_MAX_TURNS = 12  # then "Jarvis" must be said again

_TEXT = {
    "en": {
        "getting_ready": "I am getting ready…",
        "listening": "I am listening…",
        "understanding": "One moment…",
        "thinking": "I am thinking…",
        "nothing": "I heard nothing.",
        "yes": "Yes?",
        "failed_to_answer": "I could not answer. Check that Ollama is running.",
        "failed_to_load": "My voice could not start.",
    },
    "fr": {
        "getting_ready": "Je me prépare…",
        "listening": "Je t'écoute…",
        "understanding": "Un instant…",
        "thinking": "Je réfléchis…",
        "nothing": "Je n'ai rien entendu.",
        "yes": "Oui ?",
        "failed_to_answer": "Je n'ai pas pu répondre. Vérifie qu'Ollama est ouvert.",
        "failed_to_load": "Ma voix n'a pas pu démarrer.",
    },
}


def spoken(text: str) -> str:
    """Remove the formatting marks that a voice would read aloud."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`#>|]+", " ", text)
    return re.sub(r"\s+", " ", text.replace("°C", " degrés")).strip()


def in_full_screen() -> bool:
    """True while a full-screen game or film runs (Windows)."""
    if sys.platform != "win32":
        return False
    import ctypes

    state = ctypes.c_int()
    ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    return state.value in (2, 3)  # busy, or full-screen Direct3D


def _log_time(step: str, started: float) -> None:
    """Durations only: what is said near the microphone is never logged."""
    logger.info("%s took %.1f s.", step, time.monotonic() - started)


class Mouth:
    """Speak with the local Kokoro voice."""

    def __init__(self, speech: Any) -> None:
        from openjarvis.speech.kokoro_tts import KokoroTTSBackend

        self._backend = KokoroTTSBackend()
        self._voice = {"voice_id": speech.voice_id, "speed": speech.voice_speed}
        self._quiet = threading.Event()

    def load(self) -> None:
        self._backend.synthesize("Ok.", **self._voice)

    def chime(self) -> None:
        import numpy as np
        import sounddevice as sd

        time = np.arange(int(0.16 * 24000)) / 24000
        tone = np.sin(2 * np.pi * np.where(time < 0.08, 660, 880) * time)
        sd.play((0.15 * tone * np.hanning(len(time))).astype(np.float32), 24000)
        sd.wait()

    def say(self, text: str) -> None:
        from openjarvis.speech.voice_io import play_wav

        self._quiet.clear()
        started: Optional[float] = time.monotonic()
        for sentence in re.split(r"(?<=[.!?…])\s+", spoken(text)):
            if sentence and not self._quiet.is_set():
                audio = self._backend.synthesize(sentence, **self._voice).audio
                if started is not None:
                    _log_time("Preparing the voice", started)
                    started = None
                if audio and not self._quiet.is_set():
                    play_wav(audio)

    def stop(self) -> None:
        import sounddevice as sd

        self._quiet.set()
        sd.stop()


class Voice:
    """The conversation loop: wait to be called, listen, think, answer."""

    def __init__(
        self,
        *,
        ear: Any,
        recognizer: Any,
        mouth: Any,
        make_assistant: Callable[[Callable[[str], bool]], Any],
        bubble: Any,
        words: dict[str, str],
        report: Callable[[str], None] = lambda state: None,
    ) -> None:
        self._ear, self._recognizer, self._mouth = ear, recognizer, mouth
        self._make_assistant = make_assistant
        self._assistant: Any = None
        self._bubble, self._words, self._report = bubble, words, report
        self._always = False
        self._talk = False
        self._closing = False
        self._change = threading.Condition()
        self._busy = threading.Lock()  # one use of the language model at a time

    # -- Commands, from any thread ------------------------------------------

    def command(self, name: str) -> None:
        with self._change:
            if name == "talk":
                self._talk = True
            elif name in ("on", "off"):
                self._always = name == "on"
            elif name == "close":
                self._closing = True
            self._change.notify_all()

    def _interrupted(self) -> bool:
        return self._talk or self._closing or not self._always

    def prepare(self) -> bool:
        """Load the language model, which is slow, before it is needed.

        Returns False when it could not be loaded.
        """
        if not self._busy.acquire(blocking=False):
            return True  # in use, so it is loaded or loading
        try:
            if self._assistant is None:
                self._assistant = self._make_assistant(self._confirm)
            started = time.monotonic()
            self._assistant.prepare()
            if time.monotonic() - started > 1:
                _log_time("Loading the language model", started)
            return True
        except Exception as exc:
            # Ollama may still be starting. The first question tries again.
            logger.info("Not ready to answer yet: %s", type(exc).__name__)
            return False
        finally:
            self._busy.release()

    def keep_ready(self) -> None:
        """Keep the language model loaded, except during a full-screen game."""
        while not self._closing:
            ready = not self._always or in_full_screen() or self.prepare()
            wait = _KEEP_READY_SECONDS if ready else _RETRY_SECONDS
            with self._change:
                self._change.wait_for(lambda: self._closing, wait)

    def _called(self) -> None:
        """Show at once that the name was heard, and load the model meanwhile."""
        logger.info("Called by name.")
        self._bubble.reset()
        self._bubble.show("listening", self._words["listening"])
        threading.Thread(target=self.prepare, daemon=True).start()

    # -- The loop -----------------------------------------------------------

    def run(self) -> None:
        while not self._closing:
            try:
                self._turn()
            except Exception:
                # Often a microphone that was unplugged.
                logger.exception("Voice problem. Trying again soon.")
                self._report("error")
                self._bubble.hide(0)
                self._ear.close()
                with self._change:
                    self._change.wait_for(
                        lambda: self._talk or self._closing, _RETRY_SECONDS
                    )
                self._ear.reset()

    def _turn(self) -> None:
        if not self._always and not self._talk:
            self._ear.close()
            self._report("off")
            with self._change:
                self._change.wait_for(
                    lambda: self._always or self._talk or self._closing
                )
            return
        if self._talk:
            self._talk = False
            self._ear.open()
            self._bubble.reset()
            self.converse(self._listen())
            return
        self._ear.open()
        self._report("on")
        samples = self._ear.wait_for_call(
            self._recognizer.named, self._interrupted, self._called
        )
        if samples is None:
            return
        self._bubble.show("waiting", self._words["understanding"])
        started = time.monotonic()
        question = self._recognizer.question(samples)
        _log_time("Understanding", started)
        if self._always:
            self.converse(question or self._after_name())
        else:
            self._bubble.hide(0)
        self._ear.flush()

    def _after_name(self) -> str:
        """Only the name was said: hear the rest, or answer "Yes?" and listen."""
        # Nothing is thrown away here: many people go on after a short pause.
        rest = self._hear(_PAUSE_SECONDS)
        if rest or self._bubble.dismissed or self._closing:
            return rest
        self._mouth.say(self._words["yes"])
        self._ear.flush()
        return self._hear(_ANSWER_SECONDS)

    def _listen(self) -> str:
        self._mouth.chime()
        self._ear.flush()
        return self._hear(_ANSWER_SECONDS)

    def _hear(self, seconds: float) -> str:
        """Return what is said, or an empty text when nobody speaks."""
        self._bubble.show("listening", self._words["listening"])
        samples = self._ear.next_utterance(
            lambda: self._closing or self._bubble.dismissed, seconds
        )
        if samples is None:
            logger.info("Heard nothing in %.0f s.", seconds)
            return ""
        self._bubble.show("waiting", self._words["understanding"])
        started = time.monotonic()
        text = self._recognizer.text(samples)
        _log_time("Understanding", started)
        return text

    def _confirm(self, question: str) -> bool:
        """Ask aloud; only a clear yes, or the button, allows the change."""
        self._bubble.ask(question)
        self._mouth.say(self._aloud(question))
        self._ear.flush()
        samples = self._ear.next_utterance(
            lambda: self._closing or self._bubble.answer is not None, _ANSWER_SECONDS
        )
        if self._bubble.answer is not None:
            allowed = self._bubble.answer
        else:
            allowed = samples is not None and is_yes(self._recognizer.text(samples))
        self._bubble.show("waiting", self._words["thinking"])
        return allowed

    def converse(self, question: str) -> None:
        """Answer, and keep listening as long as Jarvis asks something back."""
        if not question and not self._bubble.dismissed and not self._closing:
            self._bubble.show("on", self._words["nothing"])
            self._bubble.hide(3)
            return
        for _ in range(_MAX_TURNS):
            if not question or self._bubble.dismissed or self._closing:
                self._bubble.hide(0)
                return
            answer = self._answer(question)
            if self._bubble.dismissed:
                continue
            self._bubble.show("on", answer, question)
            self._mouth.say(self._aloud(answer))
            if not answer.rstrip().endswith("?"):
                break
            reply = self._listen()
            called = after_wake_word(reply)
            question = reply if called is None else called
        self._bubble.hide(6)

    def _aloud(self, text: str) -> str:
        change = getattr(self._assistant, "aloud", None)
        return change(text) if change else text

    def _answer(self, question: str) -> str:
        self._bubble.show("waiting", self._words["thinking"], question)
        try:
            started = time.monotonic()
            with self._busy:
                if self._assistant is None:
                    self._assistant = self._make_assistant(self._confirm)
                answer = self._assistant.ask(question)
            _log_time("Answering", started)
            return answer
        except Exception:
            logger.exception("No answer.")
            self._assistant = None
            return self._words["failed_to_answer"]


class Microphone(Ear):
    def reset(self) -> None:
        """Look for the sound devices again, after one was unplugged."""
        import sounddevice as sd

        sd._terminate()
        sd._initialize()


def main() -> None:
    handler = RotatingFileHandler(
        get_config_dir() / "home_voice.log",
        maxBytes=500_000,
        backupCount=1,
        encoding="utf-8",
    )
    logging.basicConfig(
        level=logging.WARNING, format="%(asctime)s %(message)s", handlers=[handler]
    )
    logger.setLevel(logging.INFO)
    # A spoken conversation is short. A smaller context loads faster and leaves
    # more of the graphics card free.
    os.environ.setdefault("JARVIS_NUM_CTX", "8192")
    # Libraries print warnings; stdout is for the icon only.
    icon = sys.stdout
    sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    state: Optional[str] = None

    def report(new: str) -> None:
        nonlocal state
        if new != state:
            state = new
            print(new, file=icon, flush=True)

    from openjarvis.home.assistant import Assistant
    from openjarvis.home.bubble import Bubble

    config = load_config()
    words = _TEXT.get(config.tools.home_assistant.language, _TEXT["en"])
    bubble = Bubble(config.tools.home_assistant.language)

    recognizer, mouth = Recognizer(config.speech), Mouth(config.speech)
    voice = Voice(
        ear=Microphone(config.speech.microphone or chosen_microphone()),
        recognizer=recognizer,
        mouth=mouth,
        make_assistant=Assistant,
        bubble=bubble,
        words=words,
        report=report,
    )
    bubble.on_dismiss = mouth.stop
    ready = threading.Event()

    def read_commands() -> None:
        for line in sys.stdin:
            command = line.strip()
            voice.command(command)
            if command == "talk" and not ready.is_set():
                bubble.reset()
                bubble.show("waiting", words["getting_ready"])
        voice.command("close")
        bubble.close()

    def work() -> None:
        report("loading")
        try:
            recognizer.load()
            mouth.load()
        except Exception:
            logger.exception("The voice could not be loaded.")
            report("error")
            bubble.show("on", words["failed_to_load"])
            bubble.hide(6)
            return
        ready.set()
        threading.Thread(target=voice.keep_ready, daemon=True).start()
        voice.run()

    threading.Thread(target=read_commands, daemon=True).start()
    threading.Thread(target=work, daemon=True).start()
    bubble.run()
    # Sound and speech libraries can hang while the process winds down.
    os._exit(0)


if __name__ == "__main__":
    main()
