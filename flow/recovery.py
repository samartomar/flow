"""The supervisor-owned Home endpoint used only while the core is stopped."""

from __future__ import annotations

import json
from pathlib import Path

from . import fs_safe
from .failure import ladder
from .home.server import HomeServer


def save_connection(profile, server) -> None:
    if profile is None:
        return
    path = Path(profile.path).parent / "recovery.json"
    payload = json.dumps({"token": server.token, "port": server.port})
    fs_safe.atomic_write_private(path, payload)


def clear_connection(profile=None, *, path: Path | None = None) -> None:
    """Remove a saved recovery connection record when Flow shuts down or recovery ends."""
    if path is None:
        if profile is None:
            return
        path = Path(profile.path).parent / "recovery.json"
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def load_connection(path: Path) -> dict | None:
    try:
        data = json.loads(fs_safe.open_read_nofollow(path).decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    token = data.get("token")
    port = data.get("port")
    if (isinstance(token, str) and token
            and not isinstance(port, bool) and isinstance(port, int)
            and 1 <= port <= 65535):
        return {"token": token, "port": port}
    return None


def stopped_state() -> dict:
    return {
        "health": "stopped",
        "mode": "dictate",
        "mic": {"name": "", "level": 0.0},
        "model": {"build": "", "state": "missing", "progress": 0.0},
        "agent": {"name": "", "state": "missing"},
        "pill": {"shown": False, "pinned": False, "target": ""},
        "draft": "",
        "failures": [ladder("core_crashed", False)],
        "capturing": False,
        "hearing": False,
        "level_db": -90.0,
        "activity": "",
        "speaking": False,
        "muted": True,
        "workspace": None,
        "loading": False,
        "models": None,
        "engine": "parakeet",
        "cli": "",
        "lent": "",
        "asking": False,
        "conversation": "",
        "exchanges": 0,
        "mic_check": {"state": "idle"},
        "last_silent_blocks": None,
        "navigate": None,
        "version": "",
        "lite": False,
    }


class RecoveryServer(HomeServer):
    timeout = 10.0

    def __init__(self, restart, report, *, token: str, port: int = 0) -> None:
        self.restart = restart
        self.report = report
        super().__init__(self._handle, token=token, port=port)
        self.timeout = 10.0
        try:
            self.socket.settimeout(self.timeout)
        except OSError:
            pass

    def _handle(self, method: str, path: str, body: dict):
        if (method, path) == ("GET", "/api/state"):
            return 200, stopped_state()
        if (method, path) == ("POST", "/api/failure/fix"):
            action = body.get("action")
            if action == "restart_dictation":
                self.restart()
                return 200, {"ok": True}
            if action == "report_crash":
                self.report()
                return 200, {"ok": True}
            return 400, {"error": "that fix is not available"}
        return 503, {"error": "Flow is stopped. Restart dictation to use this page."}
