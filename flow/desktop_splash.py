"""Explicit Splash setup. Leave existing local servers and agents alone."""
import asyncio
import os
from pathlib import Path
import subprocess
import threading

from . import desktop_local

BREW = Path("/opt/homebrew/bin/brew")
CLI = Path("/opt/homebrew/bin/splash")
MODEL = "ukisai/Swift-Qwen4-35B-A3B-MLX-4bit"


def install():
    if CLI.is_file():
        return True
    result = subprocess.run(
        [str(BREW), "install", "incoai/tap/splash"], timeout=900,
        env={**os.environ, "HOMEBREW_NO_AUTO_UPDATE": "1", "NONINTERACTIVE": "1"},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return result.returncode == 0 and CLI.is_file()


async def find():
    # Prefer the on-demand service, then the standalone CLI's default.
    for port in (18870, 8000):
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

    def running(self):
        return self.process is not None and self.process.poll() is None

    def start(self, *, offline=False):
        with self.lock:
            if self.closed:
                raise RuntimeError("Flow is closing.")
            return self._start(offline)

    def _start(self, offline):
        if not self.running():
            self.process = subprocess.Popen(
                [str(CLI), "serve", "--model", MODEL, "--host", "127.0.0.1", "--port", "8000"]
                + (["--offline"] if offline else []),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return self.process

    def stop(self):
        with self.lock:
            self.closed = True
            if self.process and self.process.poll() is None:
                self.process.terminate()
