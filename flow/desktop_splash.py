"""Explicit Splash setup. Leave existing local servers and agents alone."""
import asyncio
import errno
import os
from pathlib import Path
import socket
import subprocess
import threading

from . import desktop_local

BREW = Path("/opt/homebrew/bin/brew")
CLI = Path("/opt/homebrew/bin/splash")
MODEL = "ukisai/Swift-Qwen4-35B-A3B-MLX-4bit"
PORT = 8000
MANAGED_ENDPOINT = (PORT, MODEL)


class PortInUse(RuntimeError):
    pass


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

    def running(self):
        return self.process is not None and self.process.poll() is None

    def start(self, *, offline=False):
        with self.lock:
            if self.closed:
                raise RuntimeError("Flow is closing.")
            if not self.running():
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
                self.process = subprocess.Popen(
                    [str(CLI), "serve", "--model", MODEL, "--host", "127.0.0.1", "--port", str(PORT)]
                    + (["--offline"] if offline else []),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
