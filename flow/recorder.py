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


def _canonical(shortcut: str, *, allow_fn: bool = False) -> str:
    binding, _why = shortcuts.parse(shortcut)
    if binding is not None:
        mods, vk = binding
        return shortcuts.describe(mods, vk)
    mods, _why = shortcuts.parse_chord(shortcut, allow_aliases=True, allow_fn=allow_fn)
    if mods is not None:
        return shortcuts.describe_chord(mods)
    mod_set: set[str] = set()
    rest: list[str] = []
    for raw in shortcut.split("+"):
        part = shortcuts._MOD_ALIASES.get(raw.strip().lower(), raw.strip().lower())
        if not part:
            continue
        if part in shortcuts.CHORD_NAMES:
            mod_set.add(part)
        else:
            rest.append(part)
    ordered_mods = [name for name in shortcuts.CHORD_NAMES if name in mod_set]
    return "+".join([*ordered_mods, *rest])


def validate(shortcut, *, platform: str | None = None, owned=(),
             allow_modifier_only: bool = False, allow_voiceover: bool = False,
             allow_buttons: bool = True) -> dict:
    platform = platform or sys.platform
    allow_fn = platform == "darwin"
    if not isinstance(shortcut, str) or not shortcut.strip():
        return {"accepted": False, "code": "invalid", "reason": REFUSALS["invalid"]}
    shortcut = shortcut.strip().lower()
    if shortcut in ("mouse1", "mouse2"):
        code = "mouse_left" if shortcut == "mouse1" else "mouse_right"
        return {"accepted": False, "code": code, "reason": REFUSALS[code]}
    owned_items = [item.strip() for item in owned if isinstance(item, str) and item.strip()]
    if shortcut in BUTTONS:
        if not allow_buttons:
            return {"accepted": False, "code": "invalid", "reason": REFUSALS["invalid"]}
        if shortcut in {item.lower() for item in owned_items}:
            return {"accepted": False, "code": "button_in_use",
                    "reason": REFUSALS["button_in_use"]}
        return {"accepted": True, "binding": shortcut}
    canonical = _canonical(shortcut, allow_fn=allow_fn)
    owned_keys = {_canonical(item, allow_fn=allow_fn).lower() for item in owned_items}
    defaults = shortcuts.mac_bindings(None) if platform == "darwin" else shortcuts.DEFAULT_BINDINGS
    owned_keys.update(shortcuts.describe(mods, vk).lower()
                      for choices in defaults.values()
                      for mods, vk in choices[:1])
    if canonical.lower() in owned_keys:
        return {"accepted": False, "code": "flow_key", "reason": REFUSALS["flow_key"]}
    reserved = {entry.lower() for entry in RESERVED.get(platform, ())}
    if canonical.lower() in reserved:
        return {"accepted": False, "code": "os_reserved", "reason": REFUSALS["os_reserved"]}
    binding, why = shortcuts.parse(shortcut)
    if binding is None:
        chord_why = ""
        if allow_modifier_only:
            mods, chord_why = shortcuts.parse_chord(
                shortcut, allow_aliases=True, allow_fn=allow_fn
            )
            if mods is not None:
                if platform == "darwin" and "ctrl" in mods and "alt" in mods \
                        and not allow_voiceover:
                    return {"accepted": False, "code": "voiceover",
                            "reason": REFUSALS["voiceover"]}
                if platform == "win32" and "ctrl" in mods and "alt" in mods:
                    return {"accepted": False, "code": "altgr", "reason": REFUSALS["altgr"]}
                return {"accepted": True, "binding": shortcuts.describe_chord(mods)}
        code = "no_modifier" if "needs ctrl" in why else "invalid"
        if code == "no_modifier":
            reason = REFUSALS[code]
        elif allow_modifier_only and chord_why:
            reason = chord_why
        else:
            reason = why
        return {"accepted": False, "code": code, "reason": reason}
    mods, _vk = binding
    if platform == "darwin" and mods & shortcuts.MOD_CONTROL and mods & shortcuts.MOD_ALT \
            and not allow_voiceover:
        return {"accepted": False, "code": "voiceover", "reason": REFUSALS["voiceover"]}
    if platform == "win32" and mods & shortcuts.MOD_CONTROL and mods & shortcuts.MOD_ALT:
        return {"accepted": False, "code": "altgr", "reason": REFUSALS["altgr"]}
    return {"accepted": True, "binding": canonical}
