"""Refine styles, per-app choices and real agent previews behind Home's API."""

from __future__ import annotations

import threading

from .. import api as _api
from . import SERVICES

SAMPLE = ("so the release is slipping to thursday because uh the decode bug isn’t fixed yet, "
          "can you let the team know and ask if anyone can pair on it tomorrow")
TUNE_CLAUSES = {
    "keep": "Keep my wording where it already works.",
    "shorter": "Make it shorter without dropping any facts or requests.",
    "separate": "Put each ask on its own line.",
    "like": "Write like me, preserving my usual vocabulary and tone.",
}
TUNE_DEFAULT = {"keep": True, "shorter": False, "separate": True, "like": False}


def tuned_instructions(text: str, switches: dict) -> str:
    if not isinstance(switches, dict) or set(switches) - set(TUNE_CLAUSES) \
            or any(not isinstance(value, bool) for value in switches.values()):
        raise ApiError("the four tune switches are true or false")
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
    METHODS = ('refine_page', '_refresh_style_keys', 'set_refine_key', 'run_refine',
               'set_app', '_styles_changed', 'set_style', 'new_style', 'set_writing')

    def __init__(self, api) -> None:
        self.api = api

    def refine_page(self, _body: dict) -> dict:
        writing = _writing(self.api.profile)
        shortcuts = getattr(self.api.profile, "style_shortcuts", {}) \
            if self.api.profile is not None else {}
        previews = getattr(self.api.home, "refine_previews", {})
        styles = [{**row, "result": previews.get(row["key"], ""),
                   "shortcut": shortcuts.get(row["key"]) or None,
                   "tune": tuning(row)} for row in writing["styles"]]
        pending = getattr(self.api.home, "refine_preview_pending", set())
        return {**writing, "styles": styles, "sample": SAMPLE,
                "apps": _app_rows(self.api.profile),
                "preview_pending": [row["key"] for row in styles if row["key"] in pending],
                "preview_errors": dict(getattr(self.api.home, "refine_preview_errors", {}))}

    def _refresh_style_keys(self) -> None:
        from flow.shortcuts import DEFAULT_BINDINGS, with_style_keys

        hotkeys = self.api.home.hotkeys
        if hotkeys is None:
            return
        table = getattr(hotkeys, "shortcuts", None)
        if table is not None:
            table.bindings = with_style_keys(DEFAULT_BINDINGS, self.api.profile.style_shortcuts)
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
        if shortcut:
            result = validate(shortcut, owned=self.api._owned_bindings())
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

    def set_app(self, body: dict) -> dict:
        profile = self.api._need_profile()
        exe = str(body.get("exe") or "").strip().lower()
        text = body.get("instruction")
        kind = body.get("kind")
        if not exe.endswith(".exe") or len(exe) > 80 or "\\" in exe or "/" in exe:
            raise ApiError("name the program as its file is called, like code.exe")
        if text is not None and (not isinstance(text, str) or len(text) > 400):
            raise ApiError("keep the instruction to a sentence or two")
        if kind is not None and kind not in ("", kinds.AUTO) and not kinds.valid(kind):
            raise ApiError("that is not one of your styles")

        def apply() -> None:
            if text is not None or kind is None:
                table = dict(profile.apps)
                if text and text.strip():
                    table[exe] = text.strip()
                else:
                    table.pop(exe, None)
                profile.apps = table
            if kind is not None:
                chosen = dict(getattr(profile, "kinds", {}) or {})
                if kinds.valid(kind):
                    chosen[exe] = kind
                else:
                    chosen.pop(exe, None)
                profile.kinds = chosen

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

    def _styles_changed(self) -> None:
        kinds.register(getattr(self.api.profile, "styles", None))

    def set_style(self, body: dict) -> dict:
        profile = self.api._need_profile()
        key = body.get("key")
        text, name = body.get("instructions"), body.get("name")
        if key not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if text is not None and (not isinstance(text, str) or not text.strip()
                                 or len(text) > STYLE_MAX):
            raise ApiError(f"a style needs instructions, at most {STYLE_MAX} characters")
        if text is not None and "tune" in body:
            text = tuned_instructions(text, body["tune"])
            if len(text) > STYLE_MAX:
                raise ApiError(f"a style needs instructions, at most {STYLE_MAX} characters")
        builtin = key in kinds.ORDER
        if name is not None:
            if builtin:
                raise ApiError("a built-in style keeps its name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > kinds.NAME_MAX:
                raise ApiError(f"give it a name of at most {kinds.NAME_MAX} characters")
        if body.get("delete") and builtin:
            raise ApiError("a built-in style cannot be deleted - put it back to the original")

        def apply() -> None:
            if body.get("delete"):
                profile.styles = [e for e in profile.styles if e["key"] != key]
                profile.kinds = {exe: k for exe, k in profile.kinds.items() if k != key}
                profile.style_used.pop(key, None)
                if profile.refine_kind == key:
                    profile.refine_kind = kinds.PROMPT
                return
            if builtin:
                edits = dict(profile.style_edits)
                if body.get("reset"):
                    edits.pop(key, None)
                elif text is not None:
                    edits[key] = text.strip()
                profile.style_edits = edits
                return
            for entry in profile.styles:
                if entry["key"] == key:
                    if text is not None:
                        entry["instructions"] = text.strip()
                    if name is not None:
                        entry["name"] = " ".join(name.split())

        self.api._call(apply)
        self.api._styles_changed()
        self.api._save()
        return self.api.settings({})

    def new_style(self, body: dict) -> dict:
        profile = self.api._need_profile()
        name, text = body.get("name"), body.get("instructions")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > kinds.NAME_MAX:
            raise ApiError(f"give it a name of at most {kinds.NAME_MAX} characters")
        if not isinstance(text, str) or not text.strip() or len(text) > STYLE_MAX:
            raise ApiError(f"a style needs instructions, at most {STYLE_MAX} characters")
        if len(profile.styles) >= STYLES_MAX:
            raise ApiError(f"that is {STYLES_MAX} styles already - delete one first")
        clean = " ".join(name.split())
        if any(e["name"].lower() == clean.lower() for e in profile.styles) or any(
                kinds.KINDS[k].label.lower() == clean.lower() for k in kinds.ORDER):
            raise ApiError("there is a style with that name already")
        base = key = kinds.custom_key(clean)
        n = 2
        while key in profile.style_keys():
            key = f"{base}-{n}"
            n += 1

        def apply() -> None:
            profile.styles = [*profile.styles,
                              {"key": key, "name": clean, "instructions": text.strip()}]

        self.api._call(apply)
        self.api._styles_changed()
        self.api._save()
        return self.api.settings({})

    def set_writing(self, body: dict) -> dict:
        profile = self.api._need_profile()
        default, name = body.get("default"), body.get("name")
        if default is not None and default not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if name is not None and (not isinstance(name, str) or len(name.strip()) > NAME_MAX):
            raise ApiError(f"keep the name under {NAME_MAX} characters")

        def apply() -> None:
            if default is not None:
                profile.refine_kind = default
            if name is not None:
                profile.name = " ".join(name.split())

        self.api._call(apply)
        self.api._save()
        return self.api.settings({})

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
