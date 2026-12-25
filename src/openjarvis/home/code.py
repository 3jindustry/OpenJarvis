"""The owner's code, asked before every change.

The program checks it, never a language model. The code is typed in a window rather
than spoken, so it is not overheard and never enters a conversation. It keeps other
people from changing things through Jarvis; it cannot stop someone who already uses
the owner's Windows or Linux account, who can change these files.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from openjarvis.core.config import load_config
from openjarvis.core.paths import get_config_dir
from openjarvis.security.file_utils import secure_write_text

logger = logging.getLogger(__name__)

MIN_LENGTH = 4
_MAX_FAILURES = 5
_LOCK_SECONDS = 15 * 60
WINDOW_SECONDS = 60
_ALLOWED = 10  # exit code of the window; a crash can never look like it


def _hash(code: str, salt: bytes) -> str:
    return hashlib.scrypt(
        code.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26
    ).hex()


class ChangeCode:
    """The saved code, as a salted hash, with a limit on wrong tries."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path or get_config_dir() / "home_code.json"

    def _load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: Dict[str, Any]) -> None:
        secure_write_text(self._path, json.dumps(data))

    @property
    def is_set(self) -> bool:
        return bool(self._load().get("hash"))

    def seconds_locked(self) -> int:
        """Return how long to wait after too many wrong codes."""
        left = float(self._load().get("locked_until", 0)) - time.time()
        # A clock set back must not lock the owner out for longer.
        return round(min(max(left, 0), _LOCK_SECONDS))

    def choose(self, code: str) -> None:
        if len(code) < MIN_LENGTH:
            raise ValueError("The code is too short.")
        salt = os.urandom(16)
        self._save({"salt": salt.hex(), "hash": _hash(code, salt)})

    def check(self, code: str) -> bool:
        data = self._load()
        if not data.get("hash") or self.seconds_locked():
            return False
        good = hmac.compare_digest(
            _hash(code, bytes.fromhex(data["salt"])), data["hash"]
        )
        failures = 0 if good else int(data.get("failures", 0)) + 1
        data.update(failures=failures, locked_until=0)
        if failures >= _MAX_FAILURES:
            data.update(failures=0, locked_until=time.time() + _LOCK_SECONDS)
        self._save(data)
        return good


def required() -> bool:
    return load_config().tools.home_assistant.require_code


def approve(question: str) -> bool:
    """Show *question* in a window and return True only for the right code.

    Without a saved code, or without a screen, the answer is no.
    """
    if not ChangeCode().is_set:
        return False
    python = Path(sys.executable)
    if sys.platform == "win32":
        python = python.with_name("pythonw.exe")
    try:
        result = subprocess.run(
            [str(python), "-P", "-m", "openjarvis.home.code_window"],
            input=question,
            text=True,
            encoding="utf-8",
            cwd=get_config_dir(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=WINDOW_SECONDS + 15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("The code could not be asked: %s", type(exc).__name__)
        return False
    return result.returncode == _ALLOWED


__all__ = ["MIN_LENGTH", "WINDOW_SECONDS", "ChangeCode", "approve", "required"]
