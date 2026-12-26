"""Dictate, corrections and voice services behind Home's public API router."""

from __future__ import annotations

import time
from pathlib import Path

from ... import clean, portable
from ..api import ApiError
from ..voice import accuracy_summary
from . import SERVICES, call_mutating


@SERVICES.register
class DictateService:
    METHODS = ('dictate_cleanup', 'dictate_cleanup_preview',
               'dictate_page', 'dictate_snippet', 'dictate_routine', 'dictate_correction', 'chain_test', '_lexicon_path',
               '_writable_lexicon', '_routines_path', 'voice_page',
               'add_correction', 'remove_correction', 'learned', 'tune', 'check', 'auto_train')

    def __init__(self, api) -> None:
        self.api = api

    def dictate_page(self, _body: dict) -> dict:
        return self._dictate_page(self.api.voice_page({}))

    def _dictate_page(self, page: dict) -> dict:
        from ..voice import accuracy_measurements
        from flow import snippets

        dictionary = page["dictionary"]
        counts = {key.casefold(): value for key, value in
                  (getattr(self.api.profile, "pairs", {}) or {}).items()} \
            if self.api.profile is not None else {}
        learned = {(row["wrong"].casefold(), row["right"].casefold())
                   for row in dictionary["learned"] if row["status"] == "fixed"}
        pairs = [{"wrong": row["wrong"], "right": row["right"],
                  "used": counts.get(f"{row['wrong']} -> {row['right']}".casefold(), 0),
                  "source": ("From your fixes" if (row["wrong"].casefold(),
                                                   row["right"].casefold()) in learned
                             else "You added it")}
                 for row in dictionary["corrections"]]
        chain = getattr(self.api.home.voice, "chain", None)
        chain_public = chain.public() if chain is not None else {
            "state": "idle", "error": "",
            "steps": [{"name": name, "state": "waiting", "detail": ""}
                      for name in ("Microphone", "Hearing", "Corrections", "Landing")],
        }
        workspace = getattr(self.api.session, "workspace", "") or ""
        project = workspace.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        commands = [
            {"say": "scratch that", "does": "Removes what you just said"},
            {"say": "change Tuesday to Thursday", "does": "Fixes a word in what landed"},
            {"say": "polish that", "does": "Refines what just landed"},
            {"say": "make it shorter", "does": "Refines it shorter"},
            {"say": "new line · new paragraph", "does": "Breaks the line"},
            {"say": page["send"]["word"], "does": "Sends a held draft"},
            {"say": page["send"]["enter_word"], "does": "Sends and presses Enter"},
            {"say": "done", "does": "Ends one piece of writing"},
        ]
        path = self.api._lexicon_path()
        try:
            saved = snippets.read(path) if path else {}
        except (OSError, ValueError, RecursionError):
            saved = None
        return {
            "cleanup_level": getattr(self.api.profile, "cleanup_level", clean.DEFAULT_CLEANUP),
            "snippets": [{"phrase": p, "text": t} for p, t in saved.items()] if saved is not None else None,
            "routines": self._read_routines(),
            "corrections": {
                "enabled": dictionary["enabled"], "pairs": pairs,
                "learned": dictionary["learned"], "used": dictionary["used"],
                "project": project,
            },
            "commands": commands, "send": page["send"],
            "shortcuts": self.api._shortcut_names(),
            "voice": {"tune": page["tune"], "check": page["check"],
                      "auto_train": page["auto_train"],
                      "history": accuracy_measurements(self.api.home),
                      "accuracy": accuracy_summary(self.api.home),
                      "language": self.api._speech_card()["label"]},
            "chain": chain_public,
        }

    def dictate_cleanup_preview(self, body: dict) -> dict:
        text = body.get("text")
        if not isinstance(text, str) or len(text) > 1000:
            raise ApiError("Enter up to 1,000 characters.")
        return {"cleanup_examples": clean.cleanup_examples(text)}

    def dictate_cleanup(self, body: dict) -> dict:
        level = body.get("level")
        if level not in clean.CLEANUP_LEVELS:
            raise ApiError("Choose None, Light, Medium or Smart.")
        profile = self.api.profile
        if profile is None:
            raise ApiError("A profile is needed to save this setting.")

        def save():
            previous = profile.cleanup_level
            profile.cleanup_level = level
            if not profile.save():
                profile.cleanup_level = previous
                raise ApiError("Could not save cleanup. Check storage and try again.")
            return {"cleanup_level": level}

        return call_mutating(self.api, save)

    def _routines_path(self) -> Path:
        from ... import routines

        profile = getattr(self.api, "profile", None)
        if profile is not None and getattr(profile, "path", None) is not None:
            return Path(profile.path).with_name("routines.json")
        return routines.DEFAULT_PATH

    def _read_routines(self) -> list[dict]:
        from ... import routines

        return routines.read(self._routines_path())

    def dictate_routine(self, body: dict) -> dict:
        from ... import routines

        try:
            routines.change(self._routines_path(), body)
        except (OSError, UnicodeError, RecursionError) as exc:
            raise ApiError("Could not update your local routines file.") from exc
        except ValueError as exc:
            raise ApiError(str(exc)) from exc
        return self.api.dictate_page({})

    def dictate_snippet(self, body: dict) -> dict:
        from flow import snippets

        try:
            snippets.change(self.api._writable_lexicon(), body)
        except (OSError, UnicodeError, RecursionError) as exc:
            raise ApiError("Could not update your local snippets file.") from exc
        except ValueError as exc:
            raise ApiError(str(exc)) from exc
        return self.api.dictate_page({})

    def dictate_correction(self, body: dict) -> dict:
        from ...lexicon import append_pair

        wrong, right = body.get("wrong"), body.get("right")
        if not isinstance(wrong, str) or not isinstance(right, str):
            raise ApiError("a correction is what Flow writes, and what to write instead")
        why = append_pair(self.api._writable_lexicon(), wrong, right)
        if why:
            raise ApiError(why)
        return self.api.dictate_page({})

    def chain_test(self, body: dict) -> dict:
        action = body.get("action")
        task = self.api.home.voice.chain
        if action == "start":
            self.api.home.voice.listen.stop()
            busy = self.api.home.voice.busy()
            if busy:
                raise ApiError(busy)
            why = task.start(practice=body.get("practice") is True)
            if why:
                raise ApiError(why)
        elif action == "cancel":
            task.cancel()
        else:
            raise ApiError("the action is start or cancel")
        return self.api.dictate_page({})

    def _lexicon_path(self) -> Path | None:
        from ...lexicon import NUL_PATH

        path = self.api.home.lexicon_path
        if path is None or Path(path) == NUL_PATH:
            return None
        return Path(path)

    def _writable_lexicon(self) -> Path:
        path = self.api._lexicon_path()
        if path is None:
            raise ApiError("the dictionary is off for this launch (--no-lexicon)")
        return path

    def voice_page(self, _body: dict) -> dict:
        from ...help import COMMANDS
        from ...lexicon import entries

        path = self.api._lexicon_path()
        corrections: list[tuple[str, str]] = []
        exists = False
        if path is not None:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
                exists = True
            except OSError:
                text = ""
            _, corrections = entries(text)
        profile = self.api.profile
        declared = {w.lower() for w, _r in corrections}

        def read() -> dict:
            if profile is None:
                return {"learned": [], "last": None}
            rows = []
            for wrong, right, times in profile.learned_pairs():
                key = f"{wrong.lower()} -> {right}"
                status = ("fixed" if wrong.lower() in declared
                          else "declined" if key in profile.dismissed else "offer")
                rows.append({"wrong": wrong, "right": right, "times": times, "status": status})
            last = None
            if profile.calibrated:
                last = {"floor_db": profile.floor_db, "speech_db": profile.speech_db,
                        "gap_db": round(profile.speech_db - profile.floor_db, 1),
                        "confidence": profile.confidence,
                        "at": (time.strftime("%d %b %Y", time.localtime(profile.calibrated_at))
                               if profile.calibrated_at else ""),
                        "device": profile.calibrated_device or ""}
            return {"learned": rows, "last": last}

        live = self.api._call(read)
        s = self.api.session
        check = self.api.home.voice.check.public()
        known = {right.lower() for _, right in corrections}
        check["offers"] = [w for w in check["offers"] if w.lower() not in known]
        for score in check["scores"]:
            score["offer"] = [w for w in score["offer"] if w.lower() not in known]
        from ...history import AUDIO_RETENTION_DAYS

        hist = getattr(s, "history", None)
        auto_train_state = {
            "enabled": bool(getattr(profile, "auto_train", True)) if profile is not None else False,
            "playback_enabled": hist.playback_epoch is not None if hist is not None else False,
            "keeping": bool(getattr(hist, "keeping", False)) if hist is not None else False,
            "retention_days": AUDIO_RETENTION_DAYS,
            "clips": len(hist.playable_ids()) if hist is not None else 0,
            "last": dict(getattr(profile, "auto_train_last", {}) or {}) if profile is not None else {},
        }
        return {
            "dictionary": {
                "enabled": path is not None,
                "exists": exists,
                "path": str(path) if path is not None else "",
                "corrections": [{"wrong": w, "right": r} for w, r in corrections],
                "used": len(corrections),
                "learned": live["learned"],
            },
            "tune": {**self.api.home.voice.tune.public(), "last": live["last"],
                     "profile": profile is not None},
            "check": check,
            "auto_train": auto_train_state,
            "commands": [{"say": say, "does": does} for say, does, _route in COMMANDS],
            "send": {"word": s.send_words[0], "enter_word": s.send_words[1],
                     "pastes": bool(getattr(s, "pastes", True))},
        }

    def add_correction(self, body: dict) -> dict:
        from ...lexicon import append_pair

        wrong, right = body.get("wrong"), body.get("right")
        if not isinstance(wrong, str) or not isinstance(right, str):
            raise ApiError("a correction is what Flow hears, and what to write instead")
        why = append_pair(self.api._writable_lexicon(), wrong, right)
        if why:
            raise ApiError(why)
        return self.api.voice_page({})

    def remove_correction(self, body: dict) -> dict:
        from ...lexicon import remove_entry

        wrong = body.get("wrong")
        if not isinstance(wrong, str) or not wrong.strip():
            raise ApiError("name the correction to remove")
        expected_right = body.get("expected_right")
        if "expected_right" in body:
            if not isinstance(expected_right, str) or not expected_right.strip():
                raise ApiError("name the correction to undo")
            wrong = " ".join(wrong.split())
            expected_right = " ".join(expected_right.split())
        why = remove_entry(self.api._writable_lexicon(), wrong=wrong, expected_right=expected_right)
        if why:
            raise ApiError(why)
        sync = getattr(self.api.home, "sync", None)
        if sync:
            sync.removed(portable.pair_key(wrong))
        return self.api.voice_page({})

    def learned(self, body: dict) -> dict:
        from ...lexicon import append_pair

        wrong, right, action = body.get("wrong"), body.get("right"), body.get("action")
        if not isinstance(wrong, str) or not isinstance(right, str):
            raise ApiError("name the pair")
        profile = self.api._need_profile()
        if action == "fix":
            why = append_pair(self.api._writable_lexicon(), wrong, right)
            if why:
                raise ApiError(why)
        elif action == "never":
            call_mutating(self.api, lambda: profile.dismiss_pair(wrong, right))
            self.api._save()
        elif action == "forget":
            if not call_mutating(self.api, lambda: profile.forget_pair(wrong, right)):
                raise ApiError("Flow had not learned that one")
            self.api._save()
        else:
            raise ApiError("the action is fix, never or forget")
        return self.api.dictate_page({}) if body.get("page") == "dictate" \
            else self.api.voice_page({})

    def tune(self, body: dict) -> dict:
        task = self.api.home.voice.tune
        action = body.get("action")
        if action == "start":
            self.api.home.voice.listen.stop()
            busy = self.api.home.voice.busy()
            if busy:
                raise ApiError(busy)
            why = task.start()
            if why:
                raise ApiError(why)
        elif action == "finish":
            task.finish()
        elif action == "cancel":
            task.cancel()
        else:
            raise ApiError("the action is start, finish or cancel")
        return self.api.dictate_page({}) if body.get("page") == "dictate" \
            else self.api.voice_page({})

    def check(self, body: dict) -> dict:
        task = self.api.home.voice.check
        action = body.get("action")
        if action == "start":
            self.api.home.voice.listen.stop()
            busy = self.api.home.voice.busy()
            if busy:
                raise ApiError(busy)
            why = task.start()
        elif action == "record":
            why = task.record()
        elif action == "stop":
            task.stop()
            why = ""
        elif action == "cancel":
            task.cancel()
            why = ""
        else:
            raise ApiError("the action is start, record, stop or cancel")
        if why:
            raise ApiError(why)
        if body.get("page") == "dictate":
            return self.api.dictate_page({})
        legacy = self.api.voice_page({})
        return {**legacy, **self._dictate_page(legacy)}

    def auto_train(self, body: dict) -> dict:
        from ... import auto_train as trainer

        action = body.get("action")
        profile = self.api._need_profile()
        if action == "toggle":
            enabled = body.get("enabled")
            if not isinstance(enabled, bool):
                raise ApiError("Choose whether to enable 7-day auto-training.")

            def save_toggle() -> bool:
                profile.auto_train = enabled
                return profile.save()

            if not call_mutating(self.api, save_toggle):
                raise ApiError("Could not save auto-training setting.")
            return self.api.dictate_page({}) if body.get("page") == "dictate" else {"enabled": enabled}
        if action == "run":
            hist = getattr(self.api.session, "history", None)
            if hist is None or not hist.keeping:
                raise ApiError("Turn on History and resume it first.")
            analysis = trainer.analyze(hist, profile, lexicon_path=self.api._lexicon_path())

            def commit() -> dict:
                mic = getattr(self.api.session, "mic", None)
                dev = getattr(mic, "device_name", "") or None
                gate = getattr(self.api.session, "gate", None)
                receipt = trainer.apply_result(analysis, profile, gate=gate, device=dev)
                profile.save()
                return receipt

            receipt = call_mutating(self.api, commit)
            page = self.api.dictate_page({}) if body.get("page") == "dictate" else self.api.voice_page({})
            return {**page, "receipt": receipt}
        raise ApiError("the action is toggle or run")
