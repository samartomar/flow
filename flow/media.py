"""The optional media-pause action taken when a capture begins."""

from __future__ import annotations

import subprocess
import sys


def pause(profile) -> bool:
    if not bool(getattr(profile, "pause_media", False)):
        return False
    try:
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.user32.keybd_event(0xB3, 0, 0, 0)
            ctypes.windll.user32.keybd_event(0xB3, 0, 2, 0)
        elif sys.platform == "darwin":
            subprocess.run(["osascript", "-e", 'tell application "Music" to pause'],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=2)
    except (OSError, subprocess.SubprocessError, AttributeError):
        return False
    return True
