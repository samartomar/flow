"""The one core-owned snapshot read by Home, the pill and Flow.app (R1)."""

from __future__ import annotations

import time

from .failure import ladder
from .session import CONVERSE, DICTATE, REFINE

_MODES = {DICTATE: "dictate", REFINE: "refine", CONVERSE: "ask"}


def _number(value, default: float) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) \
        else default


def _shown(surface) -> bool:
    if surface is None:
        return True
    if getattr(surface, "_hidden", False) is True:
        return False
    if getattr(surface, "menu_bar", False) is True:
        return bool(getattr(surface, "pill_wanted", False)
                    or getattr(surface, "_panel_open", False))
    return True


def _failure(entry, shown: bool) -> dict | None:
    if isinstance(entry, str):
        entry = {"code": entry}
    elif not isinstance(entry, dict):
        return None
    code = entry.get("code", "")
    if not isinstance(code, str):
        return None
    try:
        return ladder(
            code,
            shown,
            holding=bool(entry.get("holding", False)),
            agent_used=bool(entry.get("agent_used", False)),
        )
    except ValueError:
        return None


def build_snapshot(session, surface=None, *, access: dict | None = None,
                   extra_failures=()) -> dict:
    """Read one consistent, JSON-safe picture without choosing surface loudness."""
    asr = getattr(session, "asr", None)
    names = getattr(asr, "names", None)
    loading = bool(getattr(asr, "loading", False))
    loaded = bool(getattr(asr, "loaded", False))
    build = names[1] if isinstance(names, tuple) and len(names) > 1 else \
        str(getattr(asr, "engine", "") or "")
    level_db = _number(getattr(session, "level_db", -90.0), -90.0)
    mic = getattr(session, "mic", None)
    mic_value = getattr(mic, "device_name", "")
    mic_name = mic_value if isinstance(mic_value, str) else "Microphone" if mic is not None else ""
    shown = _shown(surface)
    active = getattr(session, "failures", ())
    entries = list(active) if isinstance(active, (list, tuple)) else []
    entries.extend(extra_failures)
    if access and any(access.get(name) == "off" for name in ("mic", "listen", "ax")):
        entries.append({"code": "permission_off"})
    if asr is not None and not loading and not loaded:
        entries.append({"code": "model_missing"})
    if not mic_name:
        entries.append({"code": "mic_gone",
                        "holding": bool(getattr(session, "capturing", False))})
    hotkeys = getattr(surface, "hotkeys", None)
    helper = getattr(hotkeys, "helper", None)
    if (helper is not None and getattr(helper, "proc", None) is not None
            and getattr(helper, "alive", True) is False):
        entries.append({"code": "key_helper_exited"})
    failures = []
    seen = set()
    for entry in entries:
        failure = _failure(entry, shown)
        if failure is not None and failure["code"] not in seen:
            failures.append(failure)
            seen.add(failure["code"])
    codes = {f["code"] for f in failures}
    previous_value = getattr(session, "_snapshot_failure_codes", set())
    previous = previous_value if isinstance(previous_value, (set, frozenset)) else set()
    added = sorted(codes - previous)
    if added:
        history_value = getattr(session, "failure_history", [])
        history = list(history_value) if isinstance(history_value, (list, tuple)) else []
        now = time.time()
        history.extend({"code": code, "at": now} for code in added)
        session.failure_history = history[-20:]
    if codes != previous:
        session._snapshot_failure_codes = set(codes)
    if "core_crashed" in codes or getattr(session, "stopped", False) is True:
        health = "stopped"
    elif any(f["level"] >= 3 for f in failures) or "mic_gone" in codes:
        health = "needs_you"
    elif getattr(live := getattr(session, "ask_live", None), "enabled", False) is True:
        health = ("working" if getattr(live, "speaking", False)
                  or getattr(session, "talking", False) else "listening")
    elif getattr(session, "capturing", False) is True:
        health = "listening"
    elif (getattr(session, "talking", False) is True
          or getattr(session, "asking", False) is True
          or getattr(session, "activity", None) is not None):
        health = "working"
    else:
        health = "ready"
    draft_value = getattr(getattr(session, "draft", None), "text", "")
    draft = draft_value if isinstance(draft_value, str) else ""
    provider_value = getattr(session, "provider", "")
    provider = provider_value if isinstance(provider_value, str) else ""
    agent_state = "busy" if getattr(session, "asking", False) is True else \
        "ready" if provider else "missing"
    pinned = bool(getattr(surface, "pinned", 0)) if surface is not None else False
    target = str(getattr(surface, "pinned_name", "") or "") if pinned else ""
    return {
        "health": health,
        "mode": _MODES.get(getattr(session, "mode", DICTATE), "dictate"),
        "mic": {"name": mic_name,
                "level": round(max(0.0, min(1.0, (level_db + 60.0) / 50.0)), 2)},
        "model": {"build": build,
                  "state": "loading" if loading else "ready" if loaded else "missing",
                  "progress": _number(getattr(asr, "progress", None),
                                      1.0 if loaded else 0.0)},
        "agent": {"name": provider, "state": agent_state},
        "pill": {"shown": shown, "pinned": pinned, "target": target},
        "draft": draft,
        "failures": failures,
    }
