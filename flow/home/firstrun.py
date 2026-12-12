"""Local, content-free records of the eight first-run proofs."""

from __future__ import annotations

import json
import os
import platform
import threading
import time
from pathlib import Path

from ..version import version

STEPS = ("welcome", "permissions", "keys", "mic", "languages", "style", "practice", "history")


class FirstRun:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data = self._read()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        return {
            "schema": 1,
            "os": data.get("os") if isinstance(data.get("os"), dict) else {},
            "flow": data.get("flow") if isinstance(data.get("flow"), str) else "",
            "mic": data.get("mic") if isinstance(data.get("mic"), str) else "",
            "model": data.get("model") if isinstance(data.get("model"), str) else "",
            "steps": [row for row in data.get("steps", [])
                      if isinstance(row, dict) and row.get("step") in STEPS]
            if isinstance(data.get("steps"), list) else [],
        }

    def refresh(self, session) -> None:
        mic = getattr(session, "mic", None)
        asr = getattr(session, "asr", None)
        names = getattr(asr, "names", ()) or ()
        model = (getattr(asr, "variant", "") or getattr(asr, "engine", "")
                 or (names[-1] if isinstance(names, (tuple, list)) and names else ""))
        with self._lock:
            before = dict(self._data)
            self._data.update(
                os={"system": platform.system(), "release": platform.release()},
                flow=version(),
                mic=str(getattr(mic, "device_name", "") or "None"),
                model=str(model or "None"),
            )
            if self._data != before:
                self._write()

    def record(self, step: str, outcome: str, failure: str = "") -> None:
        if step not in STEPS or outcome not in ("passed", "failed", "skipped", "landed"):
            raise ValueError("unknown first-run outcome")
        row = {"step": step, "outcome": outcome, "at": float(time.time())}
        if failure:
            row["failure"] = failure
        with self._lock:
            self._data["steps"].append(row)
            self._write()

    def public(self) -> dict:
        with self._lock:
            rows = [dict(row) for row in self._data["steps"]]
        latest = {row["step"]: row for row in rows}
        current = next((step for step in STEPS
                        if latest.get(step, {}).get("outcome") not in ("passed", "skipped")), "done")
        return {"steps": list(STEPS), "current": current, "records": rows,
                "last": rows[-1] if rows else None}

    def skip_remaining(self) -> None:
        public = self.public()
        for step in STEPS[STEPS.index(public["current"]):] if public["current"] in STEPS else ():
            self.record(step, "skipped")

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(self._data, indent=2, sort_keys=True) + "\n",
                             encoding="utf-8")
        os.replace(temporary, self.path)
