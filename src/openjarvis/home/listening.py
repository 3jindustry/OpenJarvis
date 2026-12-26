"""Hear "Jarvis, ..." through the microphone, on this computer only.

Sound is kept in memory just long enough to recognize it. It is never written to
disk or sent anywhere, and words not addressed to Jarvis are not logged.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import tarfile
import tempfile
import unicodedata
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any, Callable, Optional

from openjarvis.core.paths import get_config_dir

SAMPLE_RATE = 16000
BLOCK = 512  # 32 ms, the size the voice detector needs
_BLOCKS_PER_SECOND = SAMPLE_RATE / BLOCK
_PRE_ROLL = round(0.5 * _BLOCKS_PER_SECOND)
_START_BLOCKS = 3  # about 0.1 s of voice
_SILENCE_BLOCKS = round(0.8 * _BLOCKS_PER_SECOND)
_MAX_BLOCKS = round(15 * _BLOCKS_PER_SECOND)
# Waiting for the name: how much sound is searched, and how often.
_CALL_BLOCKS = round(1.6 * _BLOCKS_PER_SECOND)
_CHECK_BLOCKS = round(0.5 * _BLOCKS_PER_SECOND)
_PAUSE_BLOCKS = round(0.2 * _BLOCKS_PER_SECOND)
_LATE_BLOCKS = round(0.5 * _BLOCKS_PER_SECOND)
_LONGEST_WAIT = _CALL_BLOCKS - round(
    0.8 * _BLOCKS_PER_SECOND
)  # the name fits in the rest
_VOICE = 0.5  # probability
# A television is quieter at the microphone than the person who calls.
_BACKGROUND = 0.25
_FAINT = 0.4  # of the loudest moment, while searching for the name
_NO_SOUND_SECONDS = 5.0
_THREADS = min(8, max(4, (os.cpu_count() or 4) // 2))

PARAKEET = "parakeet"
_PARAKEET_FOLDER = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
_PARAKEET_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    f"{_PARAKEET_FOLDER}.tar.bz2"
)
_PARAKEET_SHA256 = "45894326b0394a80b928be7f80dad937e94275acd0ebbd8de356c95f4d539f9d"
_CHOICE_FILE = "home_microphone.json"

# How speech recognition writes the name, after removing accents and case.
_WAKE = re.compile(
    r"\b(?:[dg]?jarvi(?:s|ss|sse|ce|x|e)?|charvis|jarviste|j[ae]rb(?:i[es]?|y)"
    r"|g?jervi[es]?|gervi[es]?|[dg]?javis|j arvi[es]?)\b"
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


def after_wake_word(text: str, anywhere: bool = False) -> Optional[str]:
    """Return what follows "Jarvis", or None when it was not said.

    "Bonjour Jarvis" is a greeting to answer, so there the greeting is returned.
    Unless ``anywhere``, only near the start: a name inside a longer sentence is
    not a call.
    """
    text = unicodedata.normalize("NFC", text)
    match = _WAKE.search(_plain(text).replace("'", " ").replace("’", " "))
    if match is None:
        return None
    words = text[: match.start()].split()
    if len(words) > 2 and not anywhere:
        return None
    after = text[match.end() :].strip()
    again = after_wake_word(after)  # "Jarvis... Jarvis, ferme la lumière"
    if after:
        return after if again is None else again
    for count in (2, 1):
        before = " ".join(words[-count:]).strip(" ,.!?:;-")
        if is_greeting(before):
            return before
    return ""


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


def loudest(samples: Any) -> Any:
    """Fade everything but the loudest voice, so that a television stays behind."""
    import numpy as np

    blocks = samples[: len(samples) // BLOCK * BLOCK].reshape(-1, BLOCK)
    if len(blocks) < 5:
        return samples
    blocks = blocks.astype(np.float32)
    smooth = np.full(5, 0.2)
    loudness = np.convolve(np.sqrt((blocks**2).mean(axis=1)), smooth, "same")
    gain = np.where(loudness > _FAINT * loudness.max(), 1.0, 0.1)
    gain = np.convolve(gain, smooth, "same")
    return (blocks * gain[:, None]).reshape(-1).astype(np.int16)


class VoiceDetector:
    """Tell a voice from any other sound, with the Silero model on this computer."""

    def __init__(self) -> None:
        import numpy as np
        from faster_whisper.vad import get_vad_model

        self._session = get_vad_model().session
        self._memory = [np.zeros((1, 1, 128), np.float32) for _ in range(2)]
        self._context = np.zeros(64, np.float32)

    def __call__(self, block: Any) -> bool:
        import numpy as np

        sound = np.concatenate([self._context, block.astype(np.float32) / 32768.0])
        self._context = sound[-64:]
        h, c = self._memory
        chance, h, c = self._session.run(None, {"input": sound[None], "h": h, "c": c})
        self._memory = [h, c]
        return float(chance.reshape(-1)[0]) > _VOICE


def inputs() -> dict[str, int]:
    """Return the microphones by name, once each."""
    import sounddevice as sd

    host = sd.query_hostapis(sd.default.hostapi)
    devices = {number: sd.query_devices(number) for number in host["devices"]}
    return {
        device["name"]: number
        for number, device in devices.items()
        if device["max_input_channels"] > 0
    }


def chosen_microphone() -> str:
    """Return the microphone kept by the voice test, or an empty name."""
    try:
        text = (get_config_dir() / _CHOICE_FILE).read_text(encoding="utf-8")
        return str(json.loads(text).get("microphone", ""))
    except (OSError, ValueError, AttributeError):
        return ""


def choose_microphone(name: str) -> None:
    (get_config_dir() / _CHOICE_FILE).write_text(
        json.dumps({"microphone": name}), encoding="utf-8"
    )


class Ear:
    """Read the microphone without a break, and cut its sound into utterances.

    The sound driver fills a queue from its own thread, so nothing said while
    Jarvis recognizes earlier words is lost.
    """

    def __init__(
        self, microphone: str = "", voiced: Optional[Callable[[Any], bool]] = None
    ) -> None:
        self._microphone = microphone
        self._voiced = voiced
        self._blocks: queue.SimpleQueue = queue.SimpleQueue()
        self._stream: Any = None

    def hear(self, block: Any) -> None:
        self._blocks.put(block)

    def _device(self) -> Optional[int]:
        if not self._microphone:
            return None
        wanted = self._microphone.lower()
        for name, number in inputs().items():
            if wanted in name.lower():
                return number
        return None  # unplugged: the usual microphone is better than none

    def open(self) -> None:
        if self._stream is None:
            import sounddevice as sd

            if self._voiced is None:
                self._voiced = VoiceDetector()
            self.flush()
            stream = sd.InputStream(
                device=self._device(),
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=BLOCK,
                callback=lambda data, *_: self.hear(data[:, 0].copy()),
            )
            stream.start()
            self._stream = stream

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()

    def flush(self) -> None:
        """Forget what was heard while Jarvis was busy or speaking."""
        while not self._blocks.empty():
            self._blocks.get()

    def _next(self) -> tuple[Any, bool]:
        try:
            block = self._blocks.get(timeout=_NO_SOUND_SECONDS)
        except queue.Empty:
            raise OSError("The microphone sends no sound.") from None
        return block, self._voiced(block)

    def _finish(
        self, kept: list, voices: list, stopped: Callable[[], bool], quiet: int = 0
    ) -> Any:
        """Add blocks to *kept* until the person stops talking.

        *quiet* is the number of silent blocks already at the end of *kept*.
        """
        import numpy as np

        # Compare with how loud this person is, so other voices can go on.
        enough = _BACKGROUND * float(np.percentile(voices, 80)) if voices else 0.0
        for _ in range(_MAX_BLOCKS):
            if stopped():
                return None
            block, voiced = self._next()
            kept.append(block)
            quiet = 0 if voiced and level(block) > enough else quiet + 1
            if quiet >= _SILENCE_BLOCKS:
                break
        return np.concatenate(kept)

    def wait_for_call(
        self,
        named: Callable[[Any], bool],
        interrupted: Callable[[], bool],
        on_call: Callable[[], None] = lambda: None,
    ) -> Any:
        """Wait until *named* finds the name in the last seconds of sound.

        The name is found even in the middle of other talk. Returns the sound
        from a little before the name to the end of the sentence.
        """
        import numpy as np

        recent: deque = deque(maxlen=_CALL_BLOCKS)
        fresh = quiet = unchecked = 0
        due = False
        while not interrupted():
            block, voiced = self._next()
            recent.append((block, voiced))
            fresh += voiced
            unchecked += 1
            quiet = 0 if voiced else quiet + 1
            # Twice after a pause: a single word is easily misheard once.
            ended = quiet in (_PAUSE_BLOCKS, 2 * _PAUSE_BLOCKS)
            if fresh >= _CHECK_BLOCKS or (
                ended and sum(voice for _, voice in recent) >= _START_BLOCKS
            ):
                due = True
            # After a slow check, catch up, but never skip over any sound.
            late = self._blocks.qsize() > _LATE_BLOCKS and unchecked < _LONGEST_WAIT
            if not due or late:
                continue
            fresh, unchecked, due = 0, 0, False
            if named(np.concatenate([sound for sound, _ in recent])):
                on_call()
                voices = [level(sound) for sound, voiced in recent if voiced]
                return self._finish(
                    [sound for sound, _ in recent], voices, lambda: False, quiet
                )
        return None

    def next_utterance(
        self,
        interrupted: Callable[[], bool] = lambda: False,
        wait_seconds: Optional[float] = None,
    ) -> Any:
        """Return one utterance as int16 samples.

        Returns None when interrupted, or when nobody spoke in ``wait_seconds``.
        """
        before: deque = deque(maxlen=_PRE_ROLL)
        started = waited = 0
        while not interrupted():
            block, voiced = self._next()
            before.append(block)
            waited += 1
            started = started + 1 if voiced else 0
            if started >= _START_BLOCKS:
                voices = [level(sound) for sound in list(before)[-started:]]
                return self._finish(list(before), voices, interrupted)
            if wait_seconds and waited >= wait_seconds * _BLOCKS_PER_SECOND:
                return None
        return None


def parakeet_folder() -> Path:
    """Return the Parakeet model's folder, after downloading it the first time."""
    models = get_config_dir() / "models"
    folder = models / _PARAKEET_FOLDER
    if not (folder / "tokens.txt").exists():
        models.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=models) as temporary:
            archive = Path(temporary) / "model.tar.bz2"
            urllib.request.urlretrieve(_PARAKEET_URL, archive)  # noqa: S310
            with archive.open("rb") as file:
                found = hashlib.file_digest(file, "sha256").hexdigest()
            if found != _PARAKEET_SHA256:
                raise OSError("The speech model's file is not the expected one.")
            with tarfile.open(archive) as packed:
                packed.extractall(temporary, filter="data")
            (Path(temporary) / _PARAKEET_FOLDER).rename(folder)
    return folder


class Recognizer:
    """Turn utterances into text with models on this computer.

    A model is ``parakeet`` (fast, for the name) or the name of a Whisper model.
    """

    def __init__(self, speech: Any) -> None:
        self._speech = speech
        self._language = (speech.language or "").strip() or None
        self._models: dict[str, Any] = {}

    def load(self) -> None:
        import numpy as np

        for name in {self._speech.model, self._speech.wake_word_model}:
            self.transcribe(name, np.zeros(SAMPLE_RATE, np.int16))

    def _model(self, name: str) -> Any:
        if name not in self._models:
            if name == PARAKEET:
                import sherpa_onnx

                folder = parakeet_folder()
                model = sherpa_onnx.OfflineRecognizer.from_transducer(
                    **{
                        part: str(folder / f"{part}.int8.onnx")
                        for part in ("encoder", "decoder", "joiner")
                    },
                    tokens=str(folder / "tokens.txt"),
                    num_threads=4,
                    model_type="nemo_transducer",
                )
            else:
                from faster_whisper import WhisperModel

                model = WhisperModel(
                    name,
                    device=self._speech.device,
                    compute_type=self._speech.compute_type,
                    cpu_threads=_THREADS,
                )
            self._models[name] = model
        return self._models[name]

    def transcribe(self, name: str, samples: Any) -> str:
        import numpy as np

        model, sound = self._model(name), samples.astype(np.float32) / 32768.0
        if name == PARAKEET:
            stream = model.create_stream()
            stream.accept_waveform(SAMPLE_RATE, sound)
            model.decode_stream(stream)
            return stream.result.text.strip()
        # The VAD filter drops sound without a voice, in which Whisper would
        # otherwise invent words, "Jarvis" first because of the hint.
        segments, _ = model.transcribe(
            sound,
            language=self._language,
            hotwords="Jarvis",
            vad_filter=True,
            beam_size=1,
            condition_on_previous_text=False,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()

    def named(self, samples: Any) -> bool:
        """True when somebody says "Jarvis"."""
        heard = self.transcribe(self._speech.wake_word_model, loudest(samples))
        return after_wake_word(heard, anywhere=True) is not None

    def question(self, samples: Any) -> str:
        """Return the words after "Jarvis"; empty when only the name was said."""
        for name in (self._speech.model, self._speech.wake_word_model):
            after = after_wake_word(self.transcribe(name, samples), anywhere=True)
            if after is not None:
                return after
        return ""

    def text(self, samples: Any) -> str:
        return self.transcribe(self._speech.model, samples)


__all__ = [
    "Ear",
    "Recognizer",
    "after_wake_word",
    "choose_microphone",
    "chosen_microphone",
    "inputs",
    "is_greeting",
    "is_yes",
]
