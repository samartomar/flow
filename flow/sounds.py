"""Optional capture-start and capture-stop tones, independent of reply speech."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"


def _reap(proc: subprocess.Popen) -> None:
    try:
        proc.wait()
    except OSError:
        pass


def _play(path: Path) -> bool:
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        return True
    if sys.platform == "darwin":
        proc = subprocess.Popen(
            ["/usr/bin/afplay", str(path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        threading.Thread(target=_reap, args=(proc,), name="flow-sound-reap", daemon=True).start()
        return True
    return False


def capture(name: str, profile, player=_play) -> bool:
    if name not in ("start", "stop") or not bool(getattr(profile, "sounds", False)):
        return False
    path = ASSETS / f"{name}.wav"
    if not path.is_file():
        return False
    try:
        return player(path) is not False
    except (OSError, RuntimeError):
        return False
