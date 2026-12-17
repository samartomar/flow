"""The supervisor-owned Home endpoint used only while the core is stopped."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .failure import ladder
from .home.server import HomeServer


def save_connection(profile, server) -> None:
    if profile is None:
        return
    path = Path(profile.path).parent / "recovery.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"token": server.token, "port": server.port}),
                         encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def load_connection(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data.get("token"), str) and isinstance(data.get("port"), int):
        return {"token": data["token"], "port": data["port"]}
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
    def __init__(self, restart, report, *, token: str, port: int = 0) -> None:
        self.restart = restart
        self.report = report
        super().__init__(self._handle, token=token, port=port)

    def _handle(self, method: str, path: str, body: dict):
        if (method, path) == ("GET", "/api/state"):
            return 200, stopped_state()
        if (method, path) == ("POST", "/api/failure/fix"):
            action = body.get("action")
            if action == "restart_dictation":
                self.restart(True)
                return 200, {"ok": True}
            if action == "report_crash":
                self.report(True)
                return 200, {"ok": True}
            return 400, {"error": "that fix is not available"}
        return 503, {"error": "Flow is stopped. Restart dictation to use this page."}
