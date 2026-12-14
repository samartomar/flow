"""Interruptible, local-only playback for the opt-in Mac Ask Live prototype.

Only verified fixed acknowledgements use cached audio. Other words come from
Flow, piped over stdin to a local Qwen speaker or macOS say. No project text
is passed to a conversational model or written to an audio file.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import select
import subprocess
import threading

from .speak import say_safe

# The first sample is the bounded AmphionLive 1.7B social response. Only
# the exact files checked in the offline experiment may speak for Flow.
_CLIPS = {
    "You're welcome.": ("parallel-thanks", "e2531e98b30d1cdd0c6e387c434e6a2d2393750615bdb32a5dbe89128731ec7e"),
    "Hello!": ("greeting", "2535946b266a0925f2ad574d0c8e7be03c42dc269d3a71554c3a5ad91be360f1"),
    "Let me check.": ("ack", "f2e092d7f5f399cc20ab95d650ca62a68cea13a6ea9063a5a49ddde6f269016f"),
    "Still working on it.": ("progress", "641c1e4e2a01cdbac375750913a137947cf7dbdda4459aa992b956f6b74793a0"),
    "I don't have a confirmed result yet.": ("unconfirmed", "a4942675fe39ccb69c7d5093514eb9e9752106273575fbf3dda63f06d54c2770"),
    "I'm ready.": ("ready", "92f8820bc8c9c8423fd0e132aca0d2c8e6d5aecc43930014eeaa89ea848972c1"),
}
_SOCIAL = {
    "You're welcome.", "Hello!", "I'm good, thanks. How are you?",
    "I'm here to help. What's on your mind?",
}
_DIGITS = "zero one two three four five six seven eight nine".split()


def _runtime() -> Path | None:
    try:
        value = os.getenv("FLOW_LIVE_VOICE_DIR") or (Path.home() / ".flow/live-voice-dir").read_text()
        path = Path(value.strip())
        return path if path.is_absolute() and path.is_dir() else None
    except (OSError, ValueError):
        return None


def _clip(folder: Path, line: str) -> Path | None:
    name, digest = _CLIPS[line]
    path = folder / (name + ".wav")
    try:
        if path.stat().st_size < 1_000_000 and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            return path
    except OSError:
        pass
    return None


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
    runtime = folder.parent / "amphion4"
    python = runtime / ".venv/bin/python"
    if not (python.is_file() and (folder / "qwen/model.safetensors").is_file()
            and (runtime / "AmphionLive/mac/amphionlive_mlx/talker.py").is_file()):
        return None
    env = dict(PATH="/usr/bin:/bin", HOME=str(folder / "home"),
               HF_HOME=str(folder / "home/hf"), HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false")
    return subprocess.Popen([str(python), "-I", "-u", str(Path(__file__).with_name("_live_talker.py")), speaker],
                            cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, bufsize=0)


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
                self._active.kill()

    def close(self):
        with self._lock:
            self._closed = True
            self.stop()
            self._lock.notify()

    def _work(self):
        folder = _runtime()
        try:
            while True:
                with self._lock:
                    self._lock.wait_for(lambda: self._pending or self._closed)
                    if self._closed:
                        return
                    line, token = self._pending, self._epoch
                    self._pending = ""
                try:
                    self._play(folder, line, token)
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
                proc.kill()
            self._helper = None

    def _play(self, folder, line, token):
        if self.selection.startswith("say:"):
            name = self.selection[4:]
            if self._native(["/usr/bin/say", "-v", name], say_safe(line).encode(), token, 12 + len(line) / 5):
                return
        elif folder and not self.selection and line in _CLIPS:
            clip = _clip(folder, line)
            if clip and self._native(["/usr/bin/afplay", str(clip)], None, token, 10):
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
