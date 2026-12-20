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


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def runtime_python() -> Path | None:
    root = _root()
    marker = root / ".flow-runtime"
    python = root / "bin/python"
    if (_linked(root.parent) or _linked(root) or _linked(marker) or _linked(python.parent)
            or not marker.is_file() or not python.is_file()):
        return None
    return python


def remove_runtime():
    """Called only when the user removes the last managed pack."""
    with _lock:
        root = _root()
        if not _linked(root.parent) and not _linked(root) and runtime_python():
            shutil.rmtree(root)


def ensure_runtime():
    with _lock:
        if runtime_python():
            return
        if sys.platform != "darwin" or platform.machine() != "arm64":
            raise ValueError("Live models require an Apple Silicon Mac.")
        from .refine import trusted

        uv = trusted(shutil.which("uv")) or next((str(p) for p in (
            Path("/opt/homebrew/bin/uv"), Path.home() / ".local/bin/uv",
            Path("/usr/local/bin/uv")) if p.is_file() and not _linked(p) and trusted(str(p))), None)
        if not uv:
            raise ValueError("Install uv to add local models. Built-in Mac voices still work.")
        root = _root()
        if _linked(root) or _linked(root.parent):
            raise ValueError("Choose a local model folder.")
        if root.exists():
            installing = root / ".flow-installing"
            marker = root / ".flow-runtime"
            if _linked(installing) or _linked(marker):
                raise ValueError("Choose a local model folder.")
            if installing.is_file():
                shutil.rmtree(root)
            elif not marker.is_file():
                raise ValueError("The Live runtime folder already exists.")
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        (root / ".flow-installing").touch()
        commands = [
            [uv, "--no-config", "venv", "--python", "3.12", str(root)],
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
