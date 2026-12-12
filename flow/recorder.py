"""Shortcut-recording validation shared by Home and both native key helpers."""

from __future__ import annotations

import sys

from . import shortcuts

BUTTONS = {"mouse3", "mouse4", "mouse5", "headset_call"}
REFUSALS = {
    "flow_key": "Flow already uses those keys.",
    "os_reserved": "The operating system reserves those keys.",
    "altgr": "Ctrl+Alt is AltGr on Windows keyboards, so it can take a typing key away.",
    "voiceover": "Ctrl+Option belongs to VoiceOver on a Mac.",
    "no_modifier": "Add Ctrl, Alt, Shift or Win so Flow does not take an ordinary typing key.",
    "mouse_left": "The left mouse button is needed for ordinary clicking.",
    "mouse_right": "The right mouse button is needed for ordinary menus.",
    "button_in_use": "Flow already uses that button.",
    "invalid": "That is not a shortcut Flow can record.",
}
RESERVED = {
    "win32": {"ctrl+esc", "alt+tab", "alt+shift+tab", "win+l", "ctrl+alt+del"},
    "darwin": {"win+space", "win+tab", "win+shift+tab", "ctrl+win+q", "win+alt+esc"},
}


def _canonical(combo: str) -> str:
    binding, why = shortcuts.parse(combo)
    if binding is None:
        return "+".join(shortcuts._MOD_ALIASES.get(part.strip().lower(), part.strip().lower())
                        for part in combo.split("+"))
    mods, vk = binding
    return shortcuts.describe(mods, vk)


def validate(combo, *, platform: str | None = None, owned=(),
             allow_modifier_only: bool = False) -> dict:
    platform = platform or sys.platform
    if not isinstance(combo, str) or not combo.strip():
        return {"accepted": False, "code": "invalid", "reason": REFUSALS["invalid"]}
    combo = combo.strip().lower()
    if combo in ("mouse1", "mouse2"):
        code = "mouse_left" if combo == "mouse1" else "mouse_right"
        return {"accepted": False, "code": code, "reason": REFUSALS[code]}
    if combo in BUTTONS:
        if combo in owned:
            return {"accepted": False, "code": "button_in_use",
                    "reason": REFUSALS["button_in_use"]}
        return {"accepted": True, "binding": combo}
    canonical = _canonical(combo)
    owned_keys = {_canonical(str(item)) for item in owned if isinstance(item, str)}
    owned_keys.update(shortcuts.describe(mods, vk)
                      for choices in shortcuts.DEFAULT_BINDINGS.values()
                      for mods, vk in choices)
    if canonical in owned_keys:
        return {"accepted": False, "code": "flow_key", "reason": REFUSALS["flow_key"]}
    if canonical in RESERVED.get(platform, ()):
        return {"accepted": False, "code": "os_reserved", "reason": REFUSALS["os_reserved"]}
    binding, why = shortcuts.parse(combo)
    if binding is None:
        if allow_modifier_only:
            parts = [part.strip() for part in combo.split("+")]
            if len(parts) > 1 and all(part in shortcuts._MOD_BITS
                                      or part in shortcuts._MOD_ALIASES for part in parts):
                return {"accepted": True, "binding": canonical}
        code = "no_modifier" if "needs ctrl" in why else "invalid"
        return {"accepted": False, "code": code,
                "reason": REFUSALS[code] if code == "no_modifier" else why}
    mods, _vk = binding
    if platform == "darwin" and mods & shortcuts.MOD_CONTROL and mods & shortcuts.MOD_ALT:
        return {"accepted": False, "code": "voiceover", "reason": REFUSALS["voiceover"]}
    if platform == "win32" and mods & shortcuts.MOD_CONTROL and mods & shortcuts.MOD_ALT:
        return {"accepted": False, "code": "altgr", "reason": REFUSALS["altgr"]}
    return {"accepted": True, "binding": canonical}
