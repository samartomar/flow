"""Home API for one-shot previews and explicit, target-checked replacement."""

import secrets
import sys
import threading

from ... import transforms as tx
from ...recorder import validate
from ...refine import STYLE_MAX
from ..api import ApiError
from . import SERVICES


MAX_CHARS = 48000


@SERVICES.register
class TransformService:
    METHODS = ("transforms_page", "save_transform", "preview_transform",
               "transform_source", "replace_selection", "cancel_transform")

    def __init__(self, api):
        self.api = api
        self.lock = threading.Lock()
        self.active = None

    def transforms_page(self, body):
        profile = self.api.profile
        keys = getattr(profile, "style_shortcuts", {})
        chosen = getattr(self.api.home.hotkeys, "chosen", {}) or {}
        palette = keys.get(tx.PALETTE, chosen.get("style:tx:palette", ""))
        defaults = tx.builtins()
        failed = getattr(self.api.home.hotkeys, "failed", ()) or ()
        unavailable = [key[6:] for key in failed if key.startswith("style:tx:")]
        return {"items": [dict(row, key=k, shortcut=keys.get(k, ""), original=defaults.get(k))
                          for k, row in tx.catalog(profile).items()],
                "note_priorities": tx.NOTE_PRIORITIES,
                "note_actions": tx.NOTE_ACTIONS,
                "rules": {k: label for k, (label, _) in tx.RULES.items()},
                "unavailable": unavailable, "palette": palette, "max_chars": MAX_CHARS}

    def save_transform(self, body):
        profile = self.api._need_profile()

        def save():
            rows = tx.catalog(profile)
            key = body.get("key")
            shortcut = body.get("shortcut", "")
            if not isinstance(key, str) or not isinstance(shortcut, str):
                raise ApiError("Choose a transform and shortcut.")
            if key and key != tx.PALETTE and key not in rows:
                raise ApiError("That transform is no longer available.")
            entries = dict(profile.transforms)
            shortcuts = dict(profile.style_shortcuts)
            if body.get("delete"):
                if key not in entries or key in tx.builtins():
                    raise ApiError("Only custom transforms can be deleted.")
                entries.pop(key)
                shortcut = ""
            elif key != tx.PALETTE:
                if not tx.valid(body):
                    raise ApiError("Enter a name and instructions within the character limits.")
                name = body["name"].strip()
                if any(k != key and row["name"].casefold() == name.casefold() for k, row in rows.items()):
                    raise ApiError("That transform name is taken.")
                if len(tx.instructions(body)) > STYLE_MAX:
                    raise ApiError("Shorten your instructions to leave room for the selected rules.")
                key = key or "tx:custom-" + secrets.token_hex(8)
                entries[key] = dict(name=name, rules=body["rules"], instructions=body["instructions"].strip())
            if shortcut and shortcut != shortcuts.get(key):
                result = validate(shortcut, owned=self.api._owned_bindings(), allow_buttons=False)
                if not result["accepted"]:
                    raise ApiError(result["reason"])
                shortcut = result["binding"]
            if shortcut or (key == tx.PALETTE and sys.platform == "darwin"):
                shortcuts[key] = shortcut
            else:
                shortcuts.pop(key, None)
            old = profile.transforms, profile.style_shortcuts
            profile.transforms, profile.style_shortcuts = entries, shortcuts
            try:
                if not profile.save():
                    raise ApiError("Could not save transforms.")
            except Exception:
                profile.transforms, profile.style_shortcuts = old
                raise
            return old[1] != shortcuts

        if self.api._call(save):
            self.api._refresh_style_keys()
        return self.transforms_page({})

    def cancel_transform(self, body):
        active = self.active
        if active and active[0] and body.get("id") == active[0]:
            active[1].set()
        return {}

    def preview_transform(self, body):
        from ... import agents
        from ...refine import refine
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS or len(text.split()) > 3000:
            raise ApiError(f"Choose 1–3,000 words, up to {MAX_CHARS} characters. The original is unchanged.")
        if not tx.valid(body) or len(tx.instructions(body)) > STYLE_MAX:
            raise ApiError("Check the name, instructions and rewrite rules.")
        if not self.lock.acquire(False):
            raise ApiError("A rewrite is in progress.")
        try:
            cancel = threading.Event()
            self.active = (body.get("id"), cancel)

            def snapshot():
                s = self.api.session
                return dict(cwd=getattr(s, "_refine_cwd", None), **agents.config(s),
                            timeout=getattr(s, "_cli_timeout", 30),
                            health=getattr(s, "cli_health", None), use_acp=getattr(s, "use_acp", False))

            config = self.api._call(snapshot)
            result, reason = refine(text, "", polish=True, instructions=tx.instructions(body),
                                    full_text=True, cancel=cancel,
                                    fast_profile=self.api.profile, **config)
            if cancel.is_set():
                raise ApiError("Rewrite cancelled")
            if not result or not result.strip():
                raise ApiError(reason or "The agent returned no text.")
            if "\x00" in result:
                raise ApiError("The rewrite contains invalid characters. Your original is unchanged.")
            # The agent trims its output. Keep the separators included in a
            # selection so double-clicking a word never joins adjacent words.
            result = text[:len(text) - len(text.lstrip())] + result.strip() + text[len(text.rstrip()):]
            return {"text": result}
        finally:
            self.active = None
            self.lock.release()

    def transform_source(self, body):
        if body.get("last") is True:
            return {"text": self.api._call(lambda: getattr(self.api.session, "last_handed", ""))}
        request = getattr(self.api.home, "transform_request", None)
        if not request or request.token != body.get("id") or request.expired():
            raise ApiError("Selection expired. Select the text again.")
        return {"id": request.token, "key": request.key,
                "text": request.selection.text if request.selection else ""}

    def replace_selection(self, body):
        def apply():
            request = getattr(self.api.home, "transform_request", None)
            text = body.get("text")
            if (not request or request.token != body.get("id") or not request.selection
                    or request.expired() or not isinstance(text, str)
                    or not text.strip() or "\x00" in text or len(text) > MAX_CHARS
                    or not request.selection.replace(text)):
                raise ApiError("Could not verify the selection. Copy the result instead.")
            self.api.home.transform_request = None
            return {"applied": True}

        return self.api._call(apply)
