"""Local playback through installed Mac voices or a managed Qwen pack."""
from __future__ import annotations

from contextlib import suppress
import json
from pathlib import Path
import re
import select
import subprocess
import threading

from .speak import say_safe

_SOCIAL = {
    "Yes, I can hear you.", "You're welcome.", "Hello!", "I'm good, thanks. How are you?",
    "I'm here to help. What's on your mind?",
}
_DIGITS = "zero one two three four five six seven eight nine".split()


def _runtime() -> Path | None:
    from .live_models import pack_path
    return pack_path("qwen")


def _spoken(text: str) -> str:
    def version(match):
        return " point ".join(" ".join(_DIGITS[int(d)] for d in part)
                              for part in match[0].split("."))

    text = re.sub(r"(```|~~~).*?(?:\1|\Z)", " ", text, flags=re.S)
    text = re.sub(r"!?\[([^]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+|`[^`]*`|\*\*|__|(?m:^[#>*-]+\s+)", " ", text)
    text = re.sub(r"[0-9]+(?:\.[0-9]+){2,}", version, text)
    return " ".join(text.split())


def _neural(folder: Path, speaker="ryan"):
    from .live_runtime import launch
    return launch("_live_talker.py", folder, speaker)


class LiveSpeech:
    """One playback worker per Live session. A new utterance supersedes an old one."""

    def __init__(self, selection=None):
        self.selection = selection or ""
        self._lock = threading.Condition()
        self._epoch = 0
        self._pending = ""
        self._active = None
        self._helper = None
        self._closed = self.busy = self.playing = False
        threading.Thread(target=self._work, name="ask-live-speech", daemon=True).start()

    def speak(self, text: str, *, social: bool = False):
        line = text.strip().replace("’", "'")
        if social and line not in _SOCIAL:
            return
        line = _spoken(line)
        with self._lock:
            if not line or self._closed:
                return
            self.stop()
            self._pending = line
            self.busy = True
            self._lock.notify()

    def stop(self):
        with self._lock:
            self._epoch += 1
            self._pending = ""
            self.busy = self.playing = False
            if self._active is not None:
                with suppress(OSError):
                    self._active.kill()

    def close(self):
        with self._lock:
            self._closed = True
            self.stop()
            self._lock.notify()

    def _work(self):
        try:
            while True:
                with self._lock:
                    self._lock.wait_for(lambda: self._pending or self._closed)
                    if self._closed:
                        return
                    line, token = self._pending, self._epoch
                    self._pending = ""
                try:
                    self._play(_runtime(), line, token)
                finally:
                    with self._lock:
                        if token == self._epoch:
                            self.playing = self.busy = False
                        self._active = None
        finally:
            self._discard_helper()

    def _discard_helper(self):
        if self._helper is not None:
            with self._helper as proc:
                with suppress(OSError):
                    proc.kill()
            self._helper = None

    def _play(self, folder, line, token):
        if self.selection.startswith("say:"):
            name = self.selection[4:]
            if self._native(["/usr/bin/say", "-v", name], say_safe(line).encode(), token, 12 + len(line) / 5):
                return
        elif folder and self._synthesize(folder, line, token):
            return
        self._native(["/usr/bin/say"], say_safe(line).encode(), token, 12 + len(line) / 5)

    def _native(self, argv, payload, token, timeout):
        try:
            with self._lock:
                if token != self._epoch:
                    return False
                self.playing = True
                proc = self._active = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                proc.communicate(input=payload, timeout=timeout)
                return proc.returncode == 0
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                return False
        except OSError:
            return False

    def _synthesize(self, folder, line, token):
        # Keep the model warm across replies. Only this thread reads the
        # protocol. A stopped generation discards the entire process.
        started = False
        try:
            if self._helper is None or self._helper.poll() is not None:
                self._discard_helper()
                self._helper = _neural(folder, self.selection.removeprefix("qwen:") or "ryan")
            proc = self._helper
            if proc is None:
                return False
            with self._lock:
                if token != self._epoch:
                    return True
                self._active = proc
            proc.stdin.write((json.dumps(line, ensure_ascii=False) + "\n").encode())
            for expected in (b"playing\n", b"done\n"):
                timeout = 12 + len(line) / 5 if started else 8
                if not select.select([proc.stdout], [], [], timeout)[0] or proc.stdout.readline() != expected:
                    raise OSError("local speaker unavailable")
                with self._lock:
                    if token != self._epoch:
                        return True
                    self.playing = started = True
            return True
        except (OSError, ValueError):
            self._discard_helper()
            # Do not repeat a partial answer through another voice.
            return started
