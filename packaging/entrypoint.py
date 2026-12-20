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
_ORIG_WEBBROWSER_OPEN = webbrowser.open


def _recovery_path() -> Path:
    return Path.home() / ".flow" / "recovery.json"


def _connection() -> dict | None:
    from flow.recovery import load_connection

    return load_connection(_recovery_path())


def _clear_connection() -> None:
    from flow.recovery import clear_connection

    clear_connection(path=_recovery_path())


def _restart_requested() -> bool:
    path = Path.home() / ".flow" / "restart.request"
    if not path.exists():
        return False
    try:
        path.unlink()
    except OSError as exc:
        print(f"could not remove restart request {path}: {exc}",
              file=sys.stderr, flush=True)
        return False
    return True


def _open_recovery_home(connection: dict, server, page: str) -> None:
    origin = f"http://127.0.0.1:{connection['port']}"
    url = f"{origin}/#token={connection['token']}&page={page}"
    if webbrowser.open is not _ORIG_WEBBROWSER_OPEN:
        webbrowser.open(url)
        return
    from flow.home import window

    window_query = getattr(server, "window_query", None)
    app_url = (
        f"{origin}/?{window_query}#token={connection['token']}&page={page}"
        if isinstance(window_query, str) and window_query
        else None
    )
    if not window.launch(url, app_url=app_url):
        print(f"Flow Home: {origin}/#page={page}", file=sys.stderr, flush=True)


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
        except OSError as exc:
            print(f"recovery server port {connection['port']} unavailable ({exc}); "
                  "falling back to ephemeral port", file=sys.stderr, flush=True)
            try:
                server = RecoveryServer(restart.set, report.set,
                                        token=connection["token"], port=0)
                server.start()
            except OSError as fallback_exc:
                print(f"recovery server failed to start: {fallback_exc}",
                      file=sys.stderr, flush=True)
                server = None
                _clear_connection()
        if server is not None:
            port = getattr(server, "port", None)
            if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535:
                connection = {"token": connection["token"], "port": port}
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
                        _open_recovery_home(connection, server, page)
                    elif event == tray.QUIT:
                        return status
    finally:
        if icon is not None:
            icon.stop()
        if server is not None:
            server.stop()
        _clear_connection()
    return None


def _supervise_windows() -> int:
    from flow.supervisor import run_supervised

    class _SpawnFailed:
        def wait(self) -> int:
            return 1

    attempt = 0
    while True:
        def start():
            nonlocal attempt
            env = dict(os.environ)
            env[CHILD_ENV] = "1"
            raw_args = sys.argv[1:]
            args = raw_args if attempt == 0 else [
                arg for arg in raw_args if arg not in ("--home", "--arm")
            ]
            attempt += 1
            try:
                return subprocess.Popen([sys.executable, *args], env=env)
            except OSError as exc:
                print(f"could not start Flow core: {exc}", file=sys.stderr, flush=True)
                return _SpawnFailed()

        status = run_supervised(start, time.monotonic, lambda _status: None,
                                lambda _code: None)
        if status == 0 and not _restart_requested():
            _clear_connection()
            return 0
        if status == 0:
            continue
        outcome = _recover(status)
        if outcome is not None:
            return outcome


def main() -> int:
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")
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
