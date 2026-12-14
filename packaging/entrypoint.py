"""PyInstaller entry point and the Windows core supervisor (R4)."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

CHILD_ENV = "FLOW_CORE"


def _connection() -> dict | None:
    from flow.recovery import load_connection

    return load_connection(Path.home() / ".flow" / "recovery.json")


def _restart_requested() -> bool:
    path = Path.home() / ".flow" / "restart.request"
    if not path.exists():
        return False
    try:
        path.unlink()
    except OSError:
        pass
    return True


def _recover(status: int) -> int | None:
    """Keep Stopped, its notification and Home's recovery actions alive."""
    from flow import tray
    from flow.failure import ladder
    from flow.recovery import RecoveryServer

    restart = threading.Event()
    report = threading.Event()
    connection = _connection()
    server = None
    if connection is not None:
        try:
            server = RecoveryServer(restart.set, report.set,
                                    token=connection["token"], port=connection["port"])
            server.start()
        except OSError:
            server = None
    icon = None
    if tray.available():
        icon = tray.Tray()
        if icon.start():
            icon.set_health("stopped", ladder("core_crashed", False))
            icon.notify(ladder("core_crashed", False))
        else:
            icon = None
    if server is None and icon is None and sys.platform == "win32":
        import ctypes

        answer = ctypes.windll.user32.MessageBoxW(
            None, "Dictation has stopped. Restart it before your next hold.",
            "Flow: Stopped", 0x1 | 0x30)
        return None if answer == 1 else status
    try:
        while not restart.wait(0.1):
            if report.is_set():
                report.clear()
                webbrowser.open("https://github.com/samartomar/flow/issues/new")
            if icon is not None:
                while True:
                    try:
                        event = icon.events.get_nowait()
                    except queue.Empty:
                        break
                    if event == tray.RESTART:
                        restart.set()
                    elif event == tray.REPORT:
                        webbrowser.open("https://github.com/samartomar/flow/issues/new")
                    elif event in (tray.HOME, tray.SETTINGS) and connection is not None:
                        page = "settings" if event == tray.SETTINGS else "home"
                        webbrowser.open(
                            f"http://127.0.0.1:{connection['port']}/"
                            f"#token={connection['token']}&page={page}")
                    elif event == tray.QUIT:
                        return status
    finally:
        if icon is not None:
            icon.stop()
        if server is not None:
            server.stop()
    return None


def _supervise_windows() -> int:
    from flow.supervisor import run_supervised

    while True:
        def start():
            env = dict(os.environ)
            env[CHILD_ENV] = "1"
            return subprocess.Popen([sys.executable, *sys.argv[1:]], env=env)

        status = run_supervised(start, time.monotonic, lambda _status: None,
                                lambda _code: None)
        if status == 0 and not _restart_requested():
            return 0
        if status == 0:
            continue
        outcome = _recover(status)
        if outcome is not None:
            return outcome


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--install-cuda-runtime":
        from flow.cuda_setup import install

        install(Path(sys.argv[2]), Path(sys.executable).parent)
        return 0
    if sys.platform == "win32" and os.environ.get(CHILD_ENV) != "1":
        return _supervise_windows()
    from flow.__main__ import main as core_main

    return core_main()


if __name__ == "__main__":
    raise SystemExit(main())
