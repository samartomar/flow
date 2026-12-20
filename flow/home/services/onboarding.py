"""First-run service behind Home's public API router."""

from __future__ import annotations

import os
import sys

from ..api import (
    DICTATE,
    MODE_KEYS,
    SPECS,
    ApiError,
    _key_name,
    _shortcut,
    access_all,
)
from ..models import BY_VARIANT
from . import SERVICES, call_mutating


@SERVICES.register
class OnboardingService:
    METHODS = ('start_page', '_mac_link', '_mac_access', 'start_access', '_send_word', 'start_listen', 'start_mic', 'start_models', 'start_step', 'start_done')

    def __init__(self, api) -> None:
        self.api = api

    def start_page(self, _body: dict) -> dict:
        """The seven proofs, their live state, local records and the model send-off."""
        from ... import parakeet
        from ...audio import input_devices

        s = self.api.session
        profile = self.api.profile

        def read() -> dict:
            mic = getattr(s, "mic", None)
            asr = getattr(s, "asr", None)
            last = None
            if profile is not None and profile.calibrated:
                last = {"floor_db": profile.floor_db, "speech_db": profile.speech_db,
                        "gap_db": round(profile.speech_db - profile.floor_db, 1)}
            return {
                "mic": getattr(mic, "device_name", "") or "",
                "loaded": bool(getattr(asr, "loaded", False)),
                "mode": MODE_KEYS.get(getattr(s, "mode", DICTATE), "dictate"),
                "last": last,
                "lent": getattr(s, "mic_on_loan", "") or "",
                "target_app": getattr(s, "target_app", "") or "",
            }

        live = self.api._call(read)
        if self.api.home.firstrun is not None:
            self.api.home.firstrun.refresh(s)
        speech = self.api.home.models.snapshot()
        rows = {m["name"]: m for m in speech["models"]}

        def model(name: str) -> dict:
            row = rows.get(name) or {"name": name, "installed": True, "size_text": "",
                                     "speed": None, "download": None}
            return {"name": name, "installed": bool(row.get("installed")),
                    "size_text": row.get("size_text", ""), "speed": row.get("speed"),
                    "download": row.get("download")}

        page = {
            "profile": profile is not None,
            "display_name": getattr(profile, "display_name", ""),
            "first_run": self.api.home.firstrun.public() if self.api.home.firstrun is not None else {
                "steps": [], "current": "done", "records": [], "last": None},
            "lite": bool(self.api.home.lite),
            "target_app": live["target_app"],
            "keys": self.api._shortcut_names(),
            "mode": live["mode"],
            "mic": {"current": live["mic"], "devices": input_devices(),
                    "chosen": getattr(profile, "mic_device", None) if profile else None,
                    "listen": self.api.home.voice.listen.public(), "lent": live["lent"]},
            "tune": {**self.api.home.voice.tune.public(), "last": live["last"],
                     "profile": profile is not None},
            "history": {**self.api._history_state(), "path": str(self.api._history().path or "")},
            "writing": self.api.refine_page({}),
            "practice": self.api.home.voice.chain.public(),
            # The send word, so step 5 can name the word this profile actually uses. The
            # onboarding sentence reads it rather than hardcoding "send": it is a setting
            # with a tested preset list behind it, and telling somebody to say a word they
            # changed teaches them the wrong one on their first evening. Read through
            # getattr off the live session for the same reason `settings()` does - the
            # session carries the resolved pair, the profile only the stored half.
            "send": {"word": self.api._send_word()},
            # Under Flow.app: the three Mac permissions, as the app reports them, for the
            # first run's own step (Mac parity slice 4). None anywhere else.
            "mac_access": self.api._mac_access(),
        }
        if getattr(self.api.home, "build_choices", ()):
            key = self.api.home.default_build
            spec = BY_VARIANT.get(key)
            if spec is not None:
                row = rows.get(spec.name) or {"name": spec.name, "backend": ""}
                builds = self.api._call(self.api._speech_builds)
                loaded = bool(live["loaded"]) and builds["active"] == key
                status = builds["switch"] or {}
                single = model(row["name"])
                page["model"] = {
                    "partial": single, "final": single, "single": True,
                    "ready": loaded,
                    "loaded": loaded, "loading": status.get("state") in ("waiting", "loading"),
                    "downloading": status.get("state") == "downloading",
                    "device": (row.get("backend") or "").lower() if parakeet.is_gpu(key) else "cpu",
                    "gpu": speech["gpu"], "measured_on": speech["measured_on"],
                    "switch": status,
                }
            else:
                single = model("Apple speech")
                page["model"] = {"partial": single, "final": single, "single": True,
                                 "ready": live["loaded"], "loaded": live["loaded"],
                                 "loading": speech["loading"], "device": speech["device"],
                                 "gpu": speech["gpu"], "downloading": False}
        else:
            key = getattr(s.asr, "variant", "")
            single = model(BY_VARIANT[key].name if key in BY_VARIANT else "Apple speech")
            page["model"] = {"partial": single, "final": single, "single": True,
                             "ready": live["loaded"], "loaded": live["loaded"],
                             "loading": speech["loading"], "device": speech["device"],
                             "gpu": speech["gpu"], "downloading": False}
        return page

    @staticmethod
    def _mac_link():
        if sys.platform != "darwin":
            return None
        from ... import mac_app

        return mac_app.current

    def _mac_access(self) -> dict | None:
        link = self.api._mac_link()
        access = getattr(link, "access", None)
        return dict(access) if isinstance(access, dict) else None

    def start_access(self, body: dict) -> dict:
        """Open microphone privacy settings on Windows, or ask Flow.app for access."""
        from ... import mac_app

        which = body.get("which")
        if sys.platform == "win32" and which == "windows-microphone":
            try:
                os.startfile("ms-settings:privacy-microphone")
            except OSError as exc:
                raise ApiError("Open Microphone privacy settings in Windows Settings.") from exc
            return self.api.start_page({})
        link = self.api._mac_link()
        if link is None:
            raise ApiError("Only Flow.app asks for Mac permissions")
        if which == "relaunch":
            link.emit("relaunch")
        elif which in mac_app.ACCESS:
            link.emit("ask", which)
        else:
            raise ApiError("Unknown permission")
        return self.api.start_page({})

    def _send_word(self) -> str:
        """The word that ends a hands-free utterance, defaulting to the shipped one.

        `SEND_WORD` is the fallback rather than a display of it: a first run with no
        profile still has to tell the truth, and the shipped default is the word that is
        actually going to work.
        """
        from ...edits import SEND_WORD

        words = getattr(self.session, "send_words", None)
        if isinstance(words, (tuple, list)) and words and isinstance(words[0], str):
            return words[0]
        return SEND_WORD

    def start_listen(self, body: dict) -> dict:
        """The microphone test: start listening, or stop."""
        task = self.api.home.voice.listen
        action = body.get("action")
        if action == "start":
            busy = self.api.home.voice.busy()
            if busy and not task.busy:
                raise ApiError(busy)
            why = task.start()
            if why:
                raise ApiError(why)
        elif action == "stop":
            task.stop()
        else:
            raise ApiError("the action is start or stop")
        return self.api.start_page({})

    def start_mic(self, body: dict) -> dict:
        """Choose the microphone from the first run, with the test listening to it after.

        The test is stopped — its stream closed — before the switch, because a switch
        refreshes PortAudio and that is only safe with no stream open (`Mic.use`).
        """
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            raise ApiError("a microphone is named by its name")
        task = self.api.home.voice.listen
        was_listening = task.busy
        task.stop()
        if not call_mutating(self.api, lambda: self.api.session.set_microphone(name or None)):
            raise ApiError("the microphone did not change - the note on the pill says why")
        if was_listening:
            task.start()
        return self.api.start_page({})

    def start_models(self, body: dict) -> dict:
        """Manage the selected build without changing language coverage."""
        action = body.get("action")
        if action in ("pause", "resume", "keep"):
            name = body.get("name")
            if name not in SPECS:
                raise ApiError("name the model download")
            changed = (self.api.home.models.downloads.pause(name) if action == "pause"
                       else self.api.home.models.downloads.resume(name) if action == "resume"
                       else self.api.home.models.downloads.keep_going(name))
            if not changed:
                raise ApiError("that download is not in a state for this action")
            return self.api.start_page({})
        if getattr(self.api.home, "build_choices", ()):
            if action == "download":
                if self.api.home.default_build not in BY_VARIANT:
                    raise ApiError("No speech build selected")
                call_mutating(self.api, lambda: self.api.home.stage_build(self.api.home.default_build))
            elif action == "cancel":
                call_mutating(self.api, self.api.home.cancel_build)
            else:
                raise ApiError("the action is download or cancel")
            return self.api.start_page({})
        raise ApiError("No speech build selected")

    def start_step(self, body: dict) -> dict:
        records = self.api.home.firstrun
        if records is None:
            raise ApiError("the first run needs a profile")
        step, action = body.get("step"), body.get("action")
        if step != records.public()["current"]:
            raise ApiError("finish the first-run steps in order")

        def failed(code: str) -> dict:
            records.record(step, "failed", code)
            return self.api.start_page({})

        if action == "skip":
            records.record(step, "skipped")
        elif step == "welcome" and action == "continue":
            if "display_name" in body:
                self.api._save_display_name(body["display_name"])
            records.record(step, "passed")
        elif step == "permissions" and action == "verify":
            access = self.api._mac_access()
            if sys.platform == "darwin" and not access_all(access):
                return failed("permission_off")
            records.record(step, "passed")
        elif step == "keys" and action == "pressed":
            expected = self.api._shortcut_names()["dictate"]
            if not expected or _key_name(_shortcut(body)) != _key_name(expected):
                return failed("key_mismatch")
            records.record(step, "passed")
        elif step == "mic" and action == "verify":
            from ...audio import input_devices

            listen = self.api.home.voice.listen
            error = listen.error.lower()
            if not input_devices():
                return failed("mic_gone")
            if "busy" in error or "in use" in error or "another app" in error:
                return failed("mic_busy")
            if listen.state == "failed":
                return failed("mic_open_failed")
            if not listen.heard:
                return failed("mic_silent")
            records.record(step, "passed")
        elif step == "style" and action == "choose":
            key = body.get("key")
            app = body.get("app")
            if sys.platform != "darwin" or app is None:
                self.api.set_writing({"default": key})
            if app is not None:
                if not isinstance(app, str) or not app.strip():
                    raise ApiError("name the app this style is for")
                self.api.set_app({"exe": app, "kind": key})
            records.record(step, "passed")
        elif step == "practice" and action == "land":
            chain = self.api.home.voice.chain.public()
            if chain["state"] != "done" or not chain["practice"]:
                return failed("practice_not_landed")
            records.record(step, "landed")
        elif step == "practice" and action == "refine":
            if records.public()["last"].get("outcome") != "landed":
                return failed("practice_not_landed")
            task = self.api.home.voice.chain
            key = body.get("key")
            if key not in self.api._need_profile().style_keys():
                raise ApiError("that is not one of your styles")
            def complete(text, error):
                task.refined(text, error)
                if text is not None:
                    records.record(step, "passed")
                else:
                    records.record(step, "failed", "practice_refine_failed")

            started = call_mutating(self.api, lambda: task.refine(key, complete))
            if not started:
                return failed("practice_refine_failed")
        elif step == "history" and action == "choose":
            self.api.history_choice({"choice": body.get("choice")})
            records.record(step, "passed")
        else:
            raise ApiError("that is not an action for this first-run step")
        return self.api.start_page({})

    def start_done(self, body: dict) -> dict:
        """The first run is over — finished or skipped. It does not open again.

        Whatever the steps left listening is stopped: a first run closed half-way
        through a tuning must not keep the pill's microphone.
        """
        profile = self.api._need_profile()
        self.api.home.voice.listen.stop()
        self.api.home.voice.tune.cancel()
        self.api.home.voice.chain.cancel()
        if body.get("skipped") is True and self.api.home.firstrun is not None:
            self.api.home.firstrun.skip_remaining()

        def apply() -> bool:
            profile.welcomed = True
            return profile.save()

        if not call_mutating(self.api, apply):
            raise ApiError(f"could not save {profile.path}")
        return self.api.start_page({})
