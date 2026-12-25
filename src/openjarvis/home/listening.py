"""Hear "Jarvis, ..." through the microphone, on this computer only.

Sound is kept in memory just long enough to recognize it. It is never written to
disk or sent anywhere, and words not addressed to Jarvis are not logged.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections import deque
from typing import Any, Callable, Optional

SAMPLE_RATE = 16000
BLOCK = 512  # 32 ms
_BLOCKS_PER_SECOND = SAMPLE_RATE / BLOCK
_PRE_ROLL = round(0.4 * _BLOCKS_PER_SECOND)
_START_BLOCKS = 3  # about 0.1 s of sound, so a click is not a voice
_SILENCE_BLOCKS = round(0.9 * _BLOCKS_PER_SECOND)
_MAX_BLOCKS = round(15 * _BLOCKS_PER_SECOND)
_MIN_LEVEL = 250.0  # of 32768
_WAKE_SECONDS = 3.0
_THREADS = min(8, max(4, (os.cpu_count() or 4) // 2))

# How speech recognition writes the name, after removing accents and case.
_WAKE = re.compile(
    r"\b(?:d?jarvi(?:s|ss|sse|ce|x|e)?|charvis|jarviste|jervis|j arvi[es]?)\b"
    r"[\s,.!?:;-]*"
)
_YES = frozenset(
    {
        *("oui", "ouais", "ok", "okay", "d accord", "vas y", "c est bon", "correct"),
        *("oui vas y", "oui s il te plait", "oui oui", "oui jarvis"),
        *("yes", "yep", "go ahead", "yes please"),
    }
)

_GREETINGS = frozenset(
    {
        *("bonjour", "bonsoir", "salut", "allo", "coucou", "bon matin"),
        *("merci", "merci beaucoup", "bonne nuit", "bonne journee"),
        *("hello", "good morning", "good evening", "good night", "thank you"),
        "thanks",
    }
)


def _plain(text: str) -> str:
    """Lowercase, without accents, one character for one character."""
    return "".join(
        unicodedata.normalize("NFD", char)[0].lower() if char.isalpha() else char
        for char in unicodedata.normalize("NFC", text)
    )


def after_wake_word(text: str) -> Optional[str]:
    """Return what follows "Jarvis", or None when it was not said.

    "Bonjour Jarvis" is a greeting to answer, so there the greeting is returned.
    Only near the start: "Jarvis" inside a longer talk is not a call.
    """
    text = unicodedata.normalize("NFC", text)
    match = _WAKE.search(_plain(text).replace("'", " "))
    if match is None or len(text[: match.start()].split()) > 2:
        return None
    before = text[: match.start()].strip(" ,.!?:;-")
    return text[match.end() :].strip() or (before if is_greeting(before) else "")


def is_greeting(text: str) -> bool:
    """True when the whole text is a greeting or a thank you."""
    return re.sub(r"[^a-z]+", " ", _plain(text)).strip() in _GREETINGS


def is_yes(text: str) -> bool:
    """True only for a short, clear yes. Anything else means no."""
    words = re.sub(r"[^a-z]+", " ", _plain(text)).strip()
    return words in _YES


def level(block: Any) -> float:
    import numpy as np

    return float(np.sqrt(np.mean(np.square(block.astype(np.float32)))))


class Ear:
    """Cut the microphone's sound into utterances."""

    def __init__(self, stream: Any = None) -> None:
        self._stream = stream
        self._noise = _MIN_LEVEL / 3

    def open(self) -> None:
        if self._stream is None:
            import sounddevice as sd

            stream = sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=BLOCK
            )
            stream.start()
            self._stream = stream

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()

    def flush(self) -> None:
        """Forget what was heard while Jarvis was busy or speaking."""
        if self._stream is not None and self._stream.read_available:
            self._stream.read(self._stream.read_available)

    def next_utterance(
        self,
        interrupted: Callable[[], bool] = lambda: False,
        wait_seconds: Optional[float] = None,
    ) -> Any:
        """Return one utterance as int16 samples.

        Returns None when interrupted, or when nobody spoke in ``wait_seconds``.
        """
        import numpy as np

        before: deque = deque(maxlen=_PRE_ROLL)
        kept: list = []
        loud = quiet = waited = 0
        while not interrupted():
            data, _ = self._stream.read(BLOCK)
            block = np.array(data).reshape(-1)
            loudness = level(block)
            speaking = loudness > max(_MIN_LEVEL, 3 * self._noise)
            if not kept:
                before.append(block)
                waited += 1
                loud = loud + 1 if speaking else 0
                if not speaking:
                    # Follow the room's noise slowly.
                    self._noise += 0.05 * (loudness - self._noise)
                if loud >= _START_BLOCKS:
                    kept, quiet = list(before), 0
                elif wait_seconds and waited >= wait_seconds * _BLOCKS_PER_SECOND:
                    return None
                continue
            kept.append(block)
            quiet = 0 if speaking else quiet + 1
            if len(kept) >= _MAX_BLOCKS:
                # Steady sound such as a fan or music: accept it as the new noise.
                self._noise = max(self._noise, loudness / 3)
                break
            if quiet >= _SILENCE_BLOCKS:
                break
        else:
            return None
        return np.concatenate(kept)


class Recognizer:
    """Turn utterances into text with local Whisper models."""

    def __init__(self, speech: Any) -> None:
        self._speech = speech
        self._language = (speech.language or "").strip() or None
        self._models: dict[str, Any] = {}

    def load(self) -> None:
        # First, so that it keeps its threads when both names are the same model.
        self._model(self._speech.model)
        self._model(self._speech.wake_word_model, threads=2)

    def _model(self, size: str, threads: int = _THREADS) -> Any:
        if size not in self._models:
            from faster_whisper import WhisperModel

            self._models[size] = WhisperModel(
                size,
                device=self._speech.device,
                compute_type=self._speech.compute_type,
                cpu_threads=threads,
            )
        return self._models[size]

    def _text(self, size: str, samples: Any) -> str:
        import numpy as np

        # The VAD filter drops sound without a voice, in which Whisper would
        # otherwise invent words, "Jarvis" first because of the hint.
        segments, _ = self._model(size).transcribe(
            samples.astype(np.float32) / 32768.0,
            language=self._language,
            hotwords="Jarvis",
            vad_filter=True,
            beam_size=1,
            condition_on_previous_text=False,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()

    def called(self, samples: Any) -> Optional[str]:
        """Return the words after "Jarvis", or None when Jarvis was not called."""
        # A smaller model, when there is one, spares the better model most talk.
        if self._speech.wake_word_model != self._speech.model:
            start = samples[: int(_WAKE_SECONDS * SAMPLE_RATE)]
            heard = self._text(self._speech.wake_word_model, start)
            if after_wake_word(heard) is None:
                return None
        return after_wake_word(self.text(samples))

    def text(self, samples: Any) -> str:
        return self._text(self._speech.model, samples)


__all__ = ["Ear", "Recognizer", "after_wake_word", "is_greeting", "is_yes"]
