"""A full, content-free setup report for the user to preview before copying."""

from __future__ import annotations

import json
import os
import platform
import re
import time
from collections import deque
from pathlib import Path

from ..version import version


def _failure_codes(path) -> list[tuple[float, str]]:
    if not path:
        return []
    failures: deque[tuple[float, str]] = deque(maxlen=20)
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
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
    except OSError:
        return []
    return list(failures)


def _redact_mic(name: str, home: Path) -> str:
    if not name:
        return "None"
    home_str = str(home)
    redacted = name.replace(home_str, "~")
    if os.name == "nt" and home_str:
        redacted = re.sub(re.escape(home_str), "~", redacted, flags=re.IGNORECASE)
    # Redact possessive owner prefixes like "Samar's AirPods" / "Alice’s Mic".
    redacted = re.sub(r"^[^/\\\n]+?['\u2019]s\b", "[owner]'s", redacted)
    for candidate in (home.name, os.environ.get("USER", ""), os.environ.get("USERNAME", "")):
        if candidate and len(candidate) >= 2:
            redacted = re.sub(r"(?<!\w)" + re.escape(candidate) + r"(?!\w)",
                              "[user]", redacted, flags=re.IGNORECASE)
    return redacted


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
    home_dir = Path.home()
    mic_name = _redact_mic(getattr(mic, "device_name", "") or "", home_dir)
    lines = [
        "Flow setup report",
        f"OS: {platform.system()} {platform.release()}",
        f"Flow: {version()}",
        f"Microphone permission: {permissions.get('mic', 'not applicable')}",
        f"Input Monitoring permission: {permissions.get('listen', 'not applicable')}",
        f"Accessibility permission: {permissions.get('ax', 'not applicable')}",
        f"Key helper: {getattr(hotkeys, 'helper_state', None) or ('running' if hotkeys else 'not running')}",
        f"Mic: {mic_name}",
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
    home_path = str(home_dir)
    text = "\n".join(lines).replace(home_path, "~")
    if os.name == "nt" and home_path:
        text = re.sub(re.escape(home_path), "~", text, flags=re.IGNORECASE)
    return text
