"""A full, content-free setup report for the user to preview before copying."""

from __future__ import annotations

import json
import platform
import time
from pathlib import Path

from ..version import version


def _failure_codes(path) -> list[tuple[float, str]]:
    if not path:
        return []
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    failures = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("kind") != "failure":
            continue
        code, at = row.get("reason"), row.get("t")
        if isinstance(code, str) and isinstance(at, (int, float)) \
                and not isinstance(at, bool):
            failures.append((float(at), code[:40]))
    return failures[-20:]


def build(home, access: dict | None) -> str:
    session = home.session
    mic = getattr(session, "mic", None)
    asr = getattr(session, "asr", None)
    hotkeys = getattr(home, "hotkeys", None)
    permissions = access or {}
    load_seconds = getattr(asr, "load_seconds", None)
    if load_seconds is None:
        load_seconds = getattr(home, "model_load_seconds", None)
    load = f"{load_seconds:.2f} s" if isinstance(load_seconds, (int, float)) \
        and not isinstance(load_seconds, bool) else "not measured"
    lines = [
        "Flow setup report",
        f"OS: {platform.system()} {platform.release()}",
        f"Flow: {version()}",
        f"Microphone permission: {permissions.get('mic', 'not applicable')}",
        f"Input Monitoring permission: {permissions.get('listen', 'not applicable')}",
        f"Accessibility permission: {permissions.get('ax', 'not applicable')}",
        f"Key helper: {getattr(hotkeys, 'helper_state', None) or ('running' if hotkeys else 'not running')}",
        f"Mic: {getattr(mic, 'device_name', '') or 'None'}",
        f"Model build: {getattr(asr, 'variant', '') or getattr(asr, 'engine', '') or 'None'}",
        f"Model load time: {load}",
        "Last 20 failure codes:",
    ]
    failures = _failure_codes(getattr(home, "trace_path", None))
    failures.extend((float(row["at"]), str(row["code"])[:40])
                    for row in getattr(session, "failure_history", [])
                    if isinstance(row, dict) and isinstance(row.get("at"), (int, float))
                    and isinstance(row.get("code"), str))
    failures = sorted(failures)[-20:]
    lines.extend(f"Failure {code} at {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(at))}"
                 for at, code in failures)
    if not failures:
        lines.append("None recorded")
    home_path = str(Path.home())
    return "\n".join(lines).replace(home_path, "~")
