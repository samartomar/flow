"""Optional Apple Silicon inference helpers. No ML dependency enters Flow's venv."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import threading

_REQUIREMENTS = Path(__file__).with_name("live-requirements.txt")
_BUILD = hashlib.sha256(_REQUIREMENTS.read_bytes()).hexdigest()[:16]
_lock = threading.Lock()


def _root():
    return Path.home() / ".flow/models/live" / ("runtime-" + _BUILD)


def runtime_python() -> Path | None:
    root = _root()
    python = root / "bin/python"
    if not root.is_symlink() and (root / ".flow-runtime").is_file() and python.is_file():
        return python
    return None


def remove_runtime():
    """Called only when the user removes the last managed pack."""
    with _lock:
        if runtime_python():
            shutil.rmtree(_root())


def ensure_runtime():
    with _lock:
        if runtime_python():
            return
        if sys.platform != "darwin" or platform.machine() != "arm64":
            raise ValueError("Live models require an Apple Silicon Mac.")
        uv = shutil.which("uv") or next((str(p) for p in (
            Path("/opt/homebrew/bin/uv"), Path.home() / ".local/bin/uv",
            Path("/usr/local/bin/uv")) if p.is_file()), None)
        if not uv:
            raise ValueError("Install uv to add local models. Built-in Mac voices still work.")
        root = _root()
        if root.is_symlink() or root.parent.is_symlink():
            raise ValueError("Choose a local model folder.")
        if root.exists():
            if not (root / ".flow-installing").is_file() and not (root / ".flow-runtime").is_file():
                raise ValueError("The Live runtime folder already exists.")
            # Resume a previously interrupted install in place.
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        (root / ".flow-installing").touch()
        commands = [
            [uv, "--no-config", "venv", "--allow-existing", "--python", "3.12", str(root)],
            [uv, "--no-config", "pip", "install", "--python", str(root / "bin/python"),
             "--require-hashes", "--only-binary", ":all:", "-r", str(_REQUIREMENTS)],
            [str(root / "bin/python"), "-I", "-c",
             "import mlx_lm, sounddevice; from mlx_audio.tts.utils import load_model"],
        ]
        try:
            for cmd in commands:
                subprocess.run(cmd, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, check=True, timeout=600)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("Could not install the shared Live runtime. Check connection and macOS compatibility.") from exc
        (root / ".flow-installing").rename(root / ".flow-runtime")


def launch(script, folder, *args):
    python = runtime_python()
    if not python:
        raise OSError("Live runtime unavailable")
    env = dict(PATH="/usr/bin:/bin", HOME=str(_root()), HF_HOME=str(_root() / "hf"),
               HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false")
    return subprocess.Popen([str(python), "-I", "-u", str(Path(__file__).with_name(script)), *args],
                            cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, bufsize=0)
