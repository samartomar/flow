"""Refine styles, per-app choices and real agent previews behind Home's API."""

from __future__ import annotations

import threading

from ... import clean
from .. import api as _api
from . import SERVICES

SAMPLE = "Tell the team the release moved to Thursday and ask who can help test on Wednesday."
SAMPLE_EXAMPLES = {
    "prompt": "Write a team update announcing Thursday’s release. Ask who can help test on Wednesday.",
    "email": "Hi team,\nThe release has moved to Thursday. Who can help with testing on Wednesday?",
    "message": "Release moved to Thursday. Anyone free to test on Wednesday?",
    "tidy": "Tell the team the release moved to Thursday. Ask who can help test on Wednesday.",
}
TUNE_CLAUSES = {
    "keep": "Keep my wording where it already works.",
    "shorter": "Make it shorter without dropping any facts or requests.",
    "separate": "Put each ask on its own line.",
}
TUNE_DEFAULT = {"keep": True, "shorter": False, "separate": True}


def tuned_instructions(text: str, switches: dict) -> str:
    if not isinstance(switches, dict) or set(switches) - set(TUNE_CLAUSES) \
            or any(not isinstance(value, bool) for value in switches.values()):
        raise ApiError("the three tune switches are true or false")
    chosen = {**TUNE_DEFAULT, **switches}
    lines = [line for line in text.splitlines()
             if line.strip() not in set(TUNE_CLAUSES.values())]
    lines.extend(clause for key, clause in TUNE_CLAUSES.items() if chosen[key])
    return "\n".join(line for line in lines if line.strip()).strip()


def tuning(row: dict) -> dict:
    if row["key"] == kinds.PROMPT and row["builtin"] and not row["edited"]:
        return dict(TUNE_DEFAULT)
    return {key: clause in row["instructions"] for key, clause in TUNE_CLAUSES.items()}


@SERVICES.register
class RefineService:
    METHODS = ('refine_page', '_refresh_style_keys', 'set_refine_key', 'run_refine')

    def __init__(self, api) -> None:
        self.api = api

    def refine_page(self, _body: dict) -> dict:
        writing = _writing(self.api.profile)
        shortcuts = getattr(self.api.profile, "style_shortcuts", {}) \
            if self.api.profile is not None else {}
        previews = getattr(self.api.home, "refine_previews", {})
        styles = [{**row, "result": previews.get(row["key"], ""),
                   "example": SAMPLE_EXAMPLES.get(row["key"], "")
                   if row["builtin"] and not row["edited"] else "",
                   "shortcut": shortcuts.get(row["key"]) or None,
                   "tune": tuning(row)} for row in writing["styles"]]
        pending = getattr(self.api.home, "refine_preview_pending", set())
        if sys.platform == "darwin":
            from flow.home.mac_apps import suggestions
            writing["mac_apps"] = suggestions()
            writing["delivery"] = getattr(self.api.profile, "refine_fallback", "notes")
        return {**writing, "styles": styles, "sample": SAMPLE,
                "cleanup_level": getattr(self.api.profile, "cleanup_level", clean.DEFAULT_CLEANUP),
                "cleanup_examples": clean.cleanup_examples(),
                "shortcuts": self.api._shortcut_names(),
                "apps": _app_rows(self.api.profile),
                "preview_pending": [row["key"] for row in styles if row["key"] in pending],
                "preview_errors": dict(getattr(self.api.home, "refine_preview_errors", {}))}

    def _refresh_style_keys(self) -> None:
        from flow.shortcuts import mac_bindings, overridden

        hotkeys = self.api.home.hotkeys
        if hotkeys is None:
            return
        table = getattr(hotkeys, "shortcuts", None)
        if table is not None:
            table.bindings, table.ignored = overridden(
                getattr(self.api.profile, "hotkeys", {}),
                mac_bindings(self.api.profile.style_shortcuts))
            table.register()
        elif callable(getattr(hotkeys, "rebind_styles", None)):
            hotkeys.rebind_styles(self.api.profile.style_shortcuts)

    def set_refine_key(self, body: dict) -> dict:
        from flow.recorder import validate

        profile = self.api._need_profile()
        key, shortcut = body.get("key"), _shortcut(body)
        if key not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if not isinstance(shortcut, str):
            raise ApiError("record a shortcut, or leave it unbound")
        shortcut = shortcut.strip().lower()
        if shortcut == profile.style_shortcuts.get(key, ""):
            return self.api.refine_page({})
        if shortcut:
            result = validate(shortcut, owned=self.api._owned_bindings(), allow_buttons=False)
            if not result["accepted"]:
                raise ApiError(result["reason"])
            shortcut = result["binding"]

        def apply() -> None:
            table = dict(profile.style_shortcuts)
            if shortcut:
                table[key] = shortcut
            else:
                table.pop(key, None)
            profile.style_shortcuts = table

        self.api._call(apply)
        self.api._save()
        self.api._refresh_style_keys()
        return self.api.refine_page({})

    def run_refine(self, body: dict) -> dict:
        profile = self.api._need_profile()
        style = body.get("style")
        if style not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if body.get("preview") is not True:
            self.api._call(lambda: self.api.session.rewrite_last(style))
            return self.api.refine_page({})

        instructions = body.get("instructions")
        if instructions is not None and (not isinstance(instructions, str)
                                       or not instructions.strip() or len(instructions) > STYLE_MAX):
            raise ApiError(f"a style needs instructions, at most {STYLE_MAX} characters")
        if instructions is not None and "tune" in body:
            instructions = tuned_instructions(instructions, body["tune"])
        home = self.api.home
        lock = getattr(home, "refine_preview_lock", None)
        if lock is None:
            lock = home.refine_preview_lock = threading.Lock()
        if not lock.acquire(blocking=False):
            raise ApiError("another preview is still running")
        session = self.api.session

        def start() -> dict:
            return {
                "cwd": getattr(session, "_refine_cwd", None),
                "cli": getattr(session, "_cli", None),
                "timeout": getattr(session, "_cli_timeout", 30),
                "model": getattr(session, "cli_model", ""),
                "effort": getattr(session, "cli_effort", "low"),
                "health": getattr(session, "cli_health", None),
                "use_acp": getattr(session, "use_acp", False),
                "name": getattr(profile, "name", ""),
                "instructions": instructions if instructions is not None
                else profile.style_instructions(style),
            }

        config = self.api._call(start)
        home.refine_previews = getattr(home, "refine_previews", {})
        home.refine_preview_pending = getattr(home, "refine_preview_pending", set())
        home.refine_preview_errors = getattr(home, "refine_preview_errors", {})
        home.refine_preview_pending.add(style)
        home.refine_preview_errors.pop(style, None)

        def work() -> None:
            from flow.refine import refine

            try:
                result, error = refine(SAMPLE, "", polish=True, kind=style, **config)
                if result is None:
                    home.refine_preview_errors[style] = error or "the agent returned nothing"
                else:
                    home.refine_previews[style] = result
            except Exception as exc:
                home.refine_preview_errors[style] = str(exc)
            finally:
                home.refine_preview_pending.discard(style)
                lock.release()

        threading.Thread(target=work, daemon=True, name="refine-preview").start()
        return self.api.refine_page({})


globals().update({name: value for name, value in vars(_api).items()
                  if name not in {"Api", "_page_services"}})
