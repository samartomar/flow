"""Explicit Splash setup. Leave existing local servers and agents alone.

Trust note: the `incoai/tap/splash` Homebrew formula and upstream Hugging Face
model weights are third-party and unpinned unless pre-verified by the user or
upstream; Flow verifies local `brew` and `splash` binary ownership/non-writability
and refuses symlinks before executing them.
"""
import asyncio
from collections import deque
import errno
import os
from pathlib import Path
import socket
import subprocess
import threading

from . import desktop_local, fs_safe

_ENV_KEYS = ("HOME", "TMPDIR", "PATH", "USER", "LANG")


def _scrubbed_env(*, offline: bool = False):
    env = {k: os.environ[k] for k in _ENV_KEYS if k in os.environ}
    env.setdefault("PATH", "/opt/homebrew/bin:/usr/bin:/bin")
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    if offline:
        env["HF_HUB_OFFLINE"] = "1"
    return env


def _verified_tool(path: Path) -> bool:
    """Return True when *path* is an existing, owned executable (including Homebrew Cellar)."""
    try:
        if not path.is_file():
            return False
        if isinstance(path, Path):
            fs_safe.verify_owned_executable(path, allow_symlinks=True, allow_homebrew=True)
    except OSError:
        return False
    return True

BREW = Path("/opt/homebrew/bin/brew")
CLI = Path("/opt/homebrew/bin/splash")
MODEL = "ukisai/Swift-Qwen4-35B-A3B-MLX-4bit"
PORT = 8000
MANAGED_ENDPOINT = (PORT, MODEL)


class PortInUse(RuntimeError):
    pass


def install():
    if _verified_tool(CLI):
        return True
    if not _verified_tool(BREW):
        return False
    env = _scrubbed_env()
    env["HOMEBREW_NO_AUTO_UPDATE"] = "1"
    env["NONINTERACTIVE"] = "1"
    result = subprocess.run(
        [str(BREW), "install", "incoai/tap/splash"], timeout=900,
        env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return result.returncode == 0 and _verified_tool(CLI)


async def find():
    # Prefer the on-demand service, then the standalone CLI's default.
    for port in (18870, PORT):
        try:
            models = await desktop_local.discover(port, owner="splash")
        except (desktop_local.LocalError, TimeoutError, ValueError, TypeError):
            continue
        if models:
            return port, models
    return None


class Server:
    def __init__(self):
        self.process = None
        self.lock = threading.Lock()
        self.closed = False
        self._stderr = deque(maxlen=40)

    def running(self):
        return self.process is not None and self.process.poll() is None

    def last_error(self) -> str:
        with self.lock:
            return self._stderr[-1] if self._stderr else ""

    def _drain_stderr(self, stream):
        if stream is None:
            return
        try:
            with stream:
                for raw in stream:
                    line = (raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)).strip()
                    if line:
                        with self.lock:
                            self._stderr.append(line[:240])
        except Exception:
            pass

    def start(self, *, offline=False):
        with self.lock:
            if self.closed:
                raise RuntimeError("Flow is closing.")
            if not self.running():
                if not _verified_tool(CLI):
                    raise RuntimeError("Splash executable is missing or failed verification.")
                # Splash prepares the model before binding. Refuse an existing
                # listener before starting a potentially large download.
                with socket.socket() as probe:
                    if os.name == "posix":  # Windows permits rebinding an active listener.
                        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    try:
                        probe.bind(("127.0.0.1", PORT))
                    except OSError as exc:
                        if exc.errno == errno.EADDRINUSE:
                            raise PortInUse from exc
                        raise
                self._stderr.clear()
                self.process = subprocess.Popen(
                    [str(CLI), "serve", "--model", MODEL, "--host", "127.0.0.1", "--port", str(PORT)]
                    + (["--offline"] if offline else []),
                    env=_scrubbed_env(offline=bool(offline)),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                threading.Thread(target=self._drain_stderr, args=(self.process.stderr,),
                                 name="splash-stderr", daemon=True).start()
            return self.process

    def stop(self):
        with self.lock:
            self.closed = True
            if self.process and self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
