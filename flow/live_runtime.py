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

from . import fs_safe

_REQUIREMENTS = Path(__file__).with_name("live-requirements.txt")
_BUILD = hashlib.sha256(_REQUIREMENTS.read_bytes()).hexdigest()[:16]
_MARKER_CONTENT = "flow-live-runtime-v1\n"
_lock = threading.Lock()

_UV_ENV_KEYS = (
    "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TERM",
    "TMPDIR", "TEMP", "TMP", "XDG_CACHE_HOME", "UV_CACHE_DIR",
    "UV_PYTHON_INSTALL_DIR", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
)


def _uv_env() -> dict[str, str]:
    from .refine import _PROXY_ENV_NAMES, _safe_proxy_url, _sanitize_path, search_path

    env = {k: os.environ[k] for k in _UV_ENV_KEYS if k in os.environ}
    env["PATH"] = _sanitize_path(search_path(os.environ.get("PATH", ""))) or "/usr/bin:/bin"
    env["UV_NO_CONFIG"] = "1"
    for key in (*_PROXY_ENV_NAMES, *(k.lower() for k in _PROXY_ENV_NAMES), "NO_PROXY", "no_proxy"):
        val = os.environ.get(key)
        if not val:
            continue
        if key.upper() == "NO_PROXY" or _safe_proxy_url(val):
            env[key] = val.strip()
    return env


def _root():
    return Path.home() / ".flow/models/live" / ("runtime-" + _BUILD)


def _linked(path: Path) -> bool:
    return fs_safe.is_link(path)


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
            target = fs_safe.resolve_deletable(
                root,
                allowed_root=root.parent,
                marker_name=".flow-runtime",
                expected_marker=None,
            )
            shutil.rmtree(target)


def ensure_runtime():
    with _lock:
        if runtime_python():
            return
        if sys.platform != "darwin" or platform.machine() != "arm64":
            raise ValueError("Live models require an Apple Silicon Mac.")
        from .refine import trusted

        def _trusted_uv(candidate: str | None) -> str | None:
            path = trusted(candidate)
            if not path:
                return None
            if _linked(Path(path)):
                try:
                    return str(fs_safe.verify_owned_executable(
                        path, allow_symlinks=True, allow_homebrew=True))
                except OSError:
                    return None
            return path

        uv = _trusted_uv(shutil.which("uv")) or next((
            res for p in (
                Path("/opt/homebrew/bin/uv"), Path.home() / ".local/bin/uv",
                Path("/usr/local/bin/uv"))
            if p.is_file() and (res := _trusted_uv(str(p))) is not None
        ), None)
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
                target = fs_safe.resolve_deletable(
                    root,
                    allowed_root=root.parent,
                    marker_name=".flow-installing",
                    expected_marker=None,
                )
                shutil.rmtree(target)
            elif not marker.is_file():
                raise ValueError("The Live runtime folder already exists.")
        fs_safe.ensure_private_dir(root)
        fs_safe.atomic_write_private(root / ".flow-installing", _MARKER_CONTENT)
        commands = [
            [uv, "--no-config", "venv", "--python", "3.12", str(root)],
            [uv, "--no-config", "pip", "install", "--python", str(root / "bin/python"),
             "--require-hashes", "--only-binary", ":all:", "-r", str(_REQUIREMENTS)],
            [str(root / "bin/python"), "-I", "-c",
             "import mlx_lm, sounddevice; from mlx_audio.tts.utils import load_model"],
        ]
        env = _uv_env()
        try:
            for cmd in commands:
                subprocess.run(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               check=True, timeout=600)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("Could not install the shared Live runtime. Check connection and macOS compatibility.") from exc
        (root / ".flow-installing").replace(root / ".flow-runtime")


def launch(script, folder, *args):
    python = runtime_python()
    if not python:
        raise OSError("Live runtime unavailable")
    env = dict(PATH="/usr/bin:/bin", HOME=str(_root()), HF_HOME=str(_root() / "hf"),
               HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false")
    return subprocess.Popen([str(python), "-I", "-u", str(Path(__file__).with_name(script)), *args],
                            cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, bufsize=0)
