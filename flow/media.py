"""The optional media-pause action taken when a capture begins."""

from __future__ import annotations

import subprocess
import sys
import threading


# Some Windows players interpret even APPCOMMAND_MEDIA_PAUSE as a toggle.
# Use the current media session's explicit pause operation, independent of focus.
_PAUSE_SESSION = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$manager = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetGenericArguments().Count -eq 1
} | Select-Object -First 1
$request = $asTask.MakeGenericMethod($manager).Invoke($null, @($manager::RequestAsync()))
$session = $request.GetAwaiter().GetResult().GetCurrentSession()
if ($session) {
    $pause = $asTask.MakeGenericMethod([bool]).Invoke($null, @($session.TryPauseAsync()))
    $pause.GetAwaiter().GetResult() | Out-Null
}
"""
_pausing = threading.Lock()


def _pause_windows() -> None:
    from .speak import _stock_host

    if not _pausing.acquire(blocking=False):
        return
    try:
        subprocess.run([_stock_host(), "-NoProfile", "-NonInteractive", "-Command", _PAUSE_SESSION],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        _pausing.release()


def _pause_macos() -> None:
    if not _pausing.acquire(blocking=False):
        return
    try:
        subprocess.run(
            ["/usr/bin/osascript", "-e", 'if application "Music" is running then tell application "Music" to pause'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=False, timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        _pausing.release()


def pause(profile) -> bool:
    if not bool(getattr(profile, "pause_media", False)):
        return False
    try:
        if sys.platform == "win32":
            # Opening the microphone must not wait for PowerShell startup.
            threading.Thread(target=_pause_windows, name="pause-media", daemon=True).start()
        elif sys.platform == "darwin":
            threading.Thread(target=_pause_macos, name="pause-media", daemon=True).start()
        else:
            return False
    except (OSError, subprocess.SubprocessError, AttributeError, RuntimeError):
        return False
    return True
