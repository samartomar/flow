"""Optional capture-start and capture-stop tones, independent of reply speech."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"


def _play(path: Path) -> None:
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
    elif sys.platform == "darwin":
        subprocess.Popen(["afplay", str(path)], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)


def capture(name: str, profile, player=_play) -> bool:
    if name not in ("start", "stop") or not bool(getattr(profile, "sounds", False)):
        return False
    path = ASSETS / f"{name}.wav"
    if not path.is_file():
        return False
    try:
        player(path)
    except (OSError, RuntimeError):
        return False
    return True
