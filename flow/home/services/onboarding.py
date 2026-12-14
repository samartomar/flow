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
from ..models import BY_NAME, BY_VARIANT, human
from . import SERVICES


@SERVICES.register
class OnboardingService:
    METHODS = ('start_page', '_mac_link', '_mac_access', 'start_access', '_send_word', 'start_listen', 'start_mic', '_gpu_first_run', '_gpu_model', 'start_models', 'start_step', 'start_done')

    def __init__(self, api) -> None:
        self.api = api

    def start_page(self, _body: dict) -> dict:
        """The eight proofs, their live state, local records and the model send-off."""
        from ...audio import input_devices

        s = self.api.session
        profile = self.api.profile

        def read() -> dict:
            mic = getattr(s, "mic", None)
            asr = getattr(s, "asr", None)
            names = getattr(asr, "names", None) if asr is not None else None
            last = None
            if profile is not None and profile.calibrated:
                last = {"floor_db": profile.floor_db, "speech_db": profile.speech_db,
                        "gap_db": round(profile.speech_db - profile.floor_db, 1)}
            return {
                "mic": getattr(mic, "device_name", "") or "",
                "names": names if isinstance(names, tuple) and len(names) == 2 else None,
                "loaded": bool(getattr(asr, "loaded", False)),
                "engine": getattr(asr, "engine", "whisper"),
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
        partial, final = live["names"] or (speech["automatic"]["partial"],
                                           speech["automatic"]["final"])

        def model(name: str) -> dict:
            row = rows.get(name) or {"name": name, "installed": True, "size_text": "",
                                     "speed": None, "download": None}
            return {"name": name, "installed": bool(row.get("installed")),
                    "size_text": row.get("size_text", ""), "speed": row.get("speed"),
                    "download": row.get("download")}

        tiers = {"partial": model(partial), "final": model(final)}
        # The smaller pair — the CPU's own defaults — offered where the recommendation
        # is something bigger: "short on space or time" (the canvas's step 3).
        from ...asr import default_models
        from ..models import complete

        small = default_models("cpu")
        alternative = None
        if final not in small and all(n in BY_NAME for n in small):
            missing = sum(BY_NAME[n].size for n in small if not complete(BY_NAME[n].repo))
            alternative = {"partial": small[0], "final": small[1],
                           "size_text": human(missing) if missing else ""}
        if alternative:
            for tier in tiers.values():
                download = tier.get("download") or {}
                if download.get("slow"):
                    download["actions"] = [*download.get("actions", []), "smaller"]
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
            "model": {
                **tiers,
                "ready": tiers["partial"]["installed"] and tiers["final"]["installed"],
                "downloading": any((t["download"] or {}).get("state") == "running"
                                   for t in tiers.values()),
                "loaded": live["loaded"],
                "loading": speech["loading"],
                "device": speech["device"],
                "gpu": speech["gpu"],
                "measured_on": speech["measured_on"],
                "alternative": alternative,
            },
            "tune": {**self.api.home.voice.tune.public(), "last": live["last"],
                     "profile": profile is not None},
            "history": {**self.api._history_state(), "path": str(self.api._history().path or "")},
            "languages": self.api._languages(),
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
            row = rows[BY_VARIANT[key].name]
            builds = self.api._call(self.api._speech_builds)
            loaded = bool(live["loaded"]) and builds["active"] == key
            status = builds["switch"] or {}
            single = model(row["name"])
            smaller = BY_VARIANT["int8"] if key != "int8" and "int8" in self.api.home.build_choices \
                else None
            page["model"] = {
                "partial": single, "final": single, "single": True,
                "ready": row["installed"] and status.get("state") not in ("downloading", "failed"),
                "loaded": loaded, "loading": status.get("state") in ("waiting", "loading"),
                "downloading": status.get("state") == "downloading",
                "alternative": {"partial": smaller.name, "final": smaller.name,
                                "size_text": human(smaller.size)} if smaller else None,
                "device": row["backend"].lower() if key == "gpu" else "cpu",
                "gpu": speech["gpu"], "measured_on": speech["measured_on"],
                "switch": status,
            }
            if smaller and (single["download"] or {}).get("slow"):
                single["download"]["actions"] = [*single["download"]["actions"], "smaller"]
        elif self.api._gpu_first_run():
            page["model"] = self.api._gpu_model(live, speech)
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
        if not self.api._call(lambda: self.api.session.set_microphone(name or None)):
            raise ApiError("the microphone did not change - the note on the pill says why")
        if was_listening:
            task.start()
        return self.api.start_page({})

    def _gpu_first_run(self) -> bool:
        """Whether this launch's model step is Parakeet's GPU build and not Whisper's pair.

        `Home.gpu_auto` is `--engine auto`'s own answer for the launch, and a person who has
        since said no (`_cancel_download`, or choosing Whisper) has a saved "whisper" and
        gets Whisper's step back. Nothing here re-derives the precedence.
        """
        saved = getattr(self.api.profile, "engine", "") if self.api.profile is not None else ""
        return bool(self.api.home.gpu_auto) and saved in ("", "parakeet")

    def _gpu_model(self, live: dict, speech: dict) -> dict:
        """`start_page`'s model step on a PC where Parakeet's GPU build is the engine.

        One model does the preview and the pasted words, so the page draws one line
        (`single`). Its download is the job the background fetch started - read, never
        started a second time - and "ready" is the build being installed. The smaller
        alternative is the CPU Whisper pair, as everywhere else.
        """
        from ... import parakeet
        from ...asr import default_models
        from ..models import PARAKEET_GPU, complete

        row = next(m for m in speech["models"] if m["name"] == PARAKEET_GPU.name)
        job = self.api.home.models.downloads.jobs().get(PARAKEET_GPU.name)
        shown = {"name": PARAKEET_GPU.name, "installed": bool(row["installed"]),
                 "size_text": row["size_text"], "speed": row["speed"],
                 "download": row["download"]}
        small = default_models("cpu")
        missing = sum(BY_NAME[n].size for n in small if not complete(BY_NAME[n].repo))
        return {
            "partial": shown, "final": shown, "single": True,
            "ready": shown["installed"],
            "downloading": job is not None and job.state == "running",
            "loaded": bool(live["loaded"]) and live["engine"] == "parakeet",
            "loading": speech["loading"],
            "device": parakeet.gpu_backend()[0] or speech["device"],
            "gpu": speech["gpu"],
            "measured_on": speech["measured_on"],
            "alternative": {"partial": small[0], "final": small[1],
                            "size_text": human(missing) if missing else ""},
        }

    def start_models(self, body: dict) -> dict:
        """Get the speech models ready: the ones this PC will use, or the smaller pair.

        "download" fetches whichever of the session's own models are missing — without
        pinning them, so a later GPU still gets what suits it — and warms the session
        once they are all here. "smaller" is a choice, and is saved as one, through the
        Models page's own route. "cancel" stops what is downloading.
        """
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
                self.api._call(lambda: self.api.home.stage_build(self.api.home.default_build))
            elif action == "smaller" and self.api.home.default_build != "int8" \
                    and "int8" in self.api.home.build_choices:
                self.api._call(lambda: self.api.home.stage_build("int8"))
            elif action == "cancel":
                self.api._call(self.api.home.cancel_build)
            else:
                raise ApiError("the action is download, a validated smaller build or cancel")
            return self.api.start_page({})
        names = self.api._call(lambda: getattr(getattr(self.api.session, "asr", None), "names", None))
        names = names if isinstance(names, tuple) else ()
        from ..models import PARAKEET_GPU, complete

        if self.api._gpu_first_run() and action in ("download", "cancel"):
            # Parakeet's GPU build is this launch's model: the same download the background
            # fetch started (`start` returns the running job rather than a second one), with
            # the same switch when it lands. Whisper's `warm` is not this engine's business.
            if action == "download":
                from ... import parakeet

                if parakeet.model_present("gpu"):
                    warm = getattr(self.api.session, "warm", None)
                    if callable(warm):
                        self.api._call(warm)
                else:
                    self.api.home.models.downloads.start(PARAKEET_GPU, then_use="engine")
            else:
                self.api._cancel_download(PARAKEET_GPU)
            return self.api.start_page({})
        if action == "download":
            missing = [BY_NAME[n] for n in names if n in BY_NAME and not complete(BY_NAME[n].repo)]
            if missing:
                self.api.home.warm_when_ready = True
                for spec in missing:
                    self.api.home.models.downloads.start(spec)
            else:
                warm = getattr(self.api.session, "warm", None)
                if callable(warm):
                    self.api._call(warm)
        elif action == "smaller":
            from ...asr import default_models

            partial, final = default_models("cpu")
            if self.api._gpu_first_run():
                # Asking for the smaller Whisper pair declines the Parakeet build, the way
                # cancelling its download does.
                self.api._cancel_download(PARAKEET_GPU)
                self.api._remember_whisper()
            self.api.model_use({"partial": partial, "final": final})
        elif action == "cancel":
            self.api.home.warm_when_ready = False
            for name in names:
                if name in BY_NAME:
                    self.api.home.models.downloads.cancel(name)
        else:
            raise ApiError("the action is download, smaller or cancel")
        return self.api.start_page({})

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
        elif step == "languages" and action == "save":
            self.api.set_languages({"selected": body.get("selected")})
            records.record(step, "passed")
        elif step == "style" and action == "choose":
            key = body.get("key")
            self.api.set_writing({"default": key})
            app = body.get("app")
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

            started = self.api._call(lambda: task.refine(key, complete))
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

        if not self.api._call(apply):
            raise ApiError(f"could not save {profile.path}")
        return self.api.start_page({})
