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
            from ctypes import wintypes

            # APPCOMMAND_MEDIA_PAUSE leaves paused players alone. A simulated
            # Play/Pause key could resume playback into the microphone.
            user = ctypes.windll.user32
            user.GetForegroundWindow.restype = wintypes.HWND
            user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                         wintypes.WPARAM, wintypes.LPARAM]
            target = user.GetForegroundWindow()
            if not target:
                return False
            return bool(user.PostMessageW(target, 0x0319, target, 47 << 16))
        elif sys.platform == "darwin":
            subprocess.run(["osascript", "-e", 'tell application "Music" to pause'],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=2)
    except (OSError, subprocess.SubprocessError, AttributeError):
        return False
    return True
