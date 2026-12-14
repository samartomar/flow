"""Opt-in Mac microphone for Ask. Only Flow dispatches work and produces answers."""
import subprocess
import threading
from contextlib import suppress
import re
from time import monotonic


# Only whole utterances can take a local shortcut. A greeting followed by a
# request must reach Ask in full.
_CHECK_IN = re.compile(
    r"(?:(?:hey|hi|hello)(?: flow)? )?how (?:are you|s it going)(?: doing)?(?: today)?"
)


class AskLive:
    def __init__(self, session, window, *, capture_factory=None, speech_factory=None):
        from .live_capture import LiveCapture
        from .live_speech import LiveSpeech

        self.session, self.window = session, window
        self._capture_factory = capture_factory or LiveCapture
        self._speech_factory = speech_factory or LiveSpeech
        self.voice_choice = getattr(session.profile, "ask_live_voice", None)
        self.enabled = False
        self.status = ""
        self.draft = self.reflection = ""
        self._reflector = None
        self._reflect_at = None
        self._reflection_to_say = ""
        self.auto_reflect = getattr(session.profile, "ask_live_auto_reflect", True) is not False
        self._models = {}
        self._check_after = 0
        self._voice = self._capture = None
        self._op = None

    @property
    def speaking(self):
        return self.enabled and self._voice.busy

    @property
    def available(self):
        return getattr(self.session.profile, "ask_live_enabled", False) is True

    def _pack(self, name):
        from .live_models import pack_path

        if monotonic() >= self._check_after:
            self._models = {key: pack_path(key) for key in ("amphion", "qwen")}
            self._check_after = monotonic() + 1
        return self._models.get(name)

    @property
    def has_qwen(self):
        return self._pack("qwen") is not None

    @property
    def has_amphion(self):
        return self._pack("amphion") is not None

    @property
    def can_handoff(self):
        return bool(self.enabled and self.available and self.draft and not self._hearing
                    and not self.session.agent_busy and self.window.visible
                    and not self.window.minimised and self.session.conversation == self._conversation)

    def clear_draft(self):
        self.draft = self._notice = ""
        self._cancel_reflection()

    def handoff(self):
        """The sole Live path into Ask. Never queue a send for a future time."""
        if not self.can_handoff:
            if self.enabled:
                self._notice = ("Nothing to send yet" if not self.draft else
                                "Wait for Flow, then ask again")
            return False
        why = self.window.ask(self.draft)
        if why or not self.session.asking:
            self._notice = why or "Couldn't send · try again"
            return False
        self._op = self.session._ask_op
        self._answer = ""
        self.clear_draft()
        self.interrupt()
        return True

    @property
    def can_reflect(self):
        return bool(self.enabled and self.available and self.draft and not self._hearing
                    and self._reflector is None and self.has_amphion)

    def set_auto_reflect(self, enabled):
        self.auto_reflect = enabled
        if not enabled:
            self._cancel_reflection()
        profile = self.session.profile
        if profile is not None:
            profile.ask_live_auto_reflect = enabled
            if not profile.save():
                self._notice = "Changed for this session only"

    def _cancel_reflection(self):
        self._reflect_at = None
        self._reflection_to_say = ""
        self.reflection = ""
        proc, self._reflector = self._reflector, None
        if proc is not None:
            with suppress(OSError):
                proc.kill()

    def reflect(self):
        if not self.can_reflect:
            return
        self._reflect_at = None
        from .live_runtime import launch
        try:
            proc = launch("_live_reflect.py", self._models["amphion"] / "thinker_mlx")
        except OSError:
            self.reflection = "Local model unavailable · check Settings"
            return
        self._reflector = proc
        self.reflection = "Thinking locally…"
        excerpt = self.draft[-3000:].encode()

        def work():
            result = ""
            try:
                data, _ = proc.communicate(excerpt, timeout=30)
                result = data.decode(errors="replace").strip()
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()

            def display():
                if self._reflector is proc:
                    self._reflector = None
                    self._reflection_to_say = result
                    self.reflection = result or "Couldn't generate a local question. Try again."
            self.session.post(display)

        threading.Thread(target=work, daemon=True, name="live-reflect").start()

    @property
    def level_db(self):
        return getattr(self._capture, "level_db", -180.0)

    def toggle(self):
        if self.enabled:
            self.stop()
            return
        if not self.available:
            return
        s = self.session
        if (s.capturing or s.opening_mic or s.busy or s.free_talk or s.live is not None
                or s._holding):
            self.status = "Finish the current recording first"
            return
        if self.window.current is None:
            self.window.open_conversation()
        if not self.window.visible or self.window.minimised or self.window.current.kind != "conversation":
            return
        why = s.lend_mic("Ask Live is using the microphone")
        if why:
            self.status = why
            return
        self.enabled = True
        self._conversation = s.conversation
        self._ready = self._hearing = self._heard_words = False
        self._last_reflection = float("-inf")
        self._answer = self._pending = self._notice = ""
        self.status = "Starting microphone…"
        try:
            device = getattr(s.mic, "want", None) or getattr(s.mic, "pinned", None)
            self._voice = self._speech_factory(self.voice_choice)
            self._capture = self._capture_factory(s.asr, device=device, profile=s.profile)
            self._capture.start()
            s.diag.write("ask_mic", effect="opening")
        except Exception:
            self.stop()
            self.status = "Live couldn't start · check microphone"

    def stop(self):
        self.status = ""
        if not self.enabled:
            return
        self.enabled = False
        self._op = None
        self.clear_draft()
        self._answer = self._pending = ""
        try:
            if self._capture:
                self._capture.stop()
        except Exception:
            self.status = "Check microphone · unable to close input"
        finally:
            if self._voice:
                with suppress(Exception):
                    self._voice.close()
            self._capture = self._voice = None
            self.session.return_mic()
            self.session.diag.write("ask_mic", effect="stopped")

    def choose_voice(self, choice):
        if not self.enabled or self.voice_choice == choice:
            return
        replacement = self._speech_factory(choice)
        self._voice.close()
        self._voice = replacement
        self.voice_choice = choice
        profile = self.session.profile
        if profile is not None:
            profile.ask_live_voice = choice
            if not profile.save():
                self._notice = "Voice changed for this session only"

    def preview_voice(self):
        if self.enabled and not self._pending and not self.session.asking:
            self.read_aloud("Hi, this is how I sound in Flow.")

    def interrupt(self):
        if self.enabled:
            self._pending = ""
            self._reflect_at = None
            self._reflection_to_say = ""
            self._voice.stop()

    def read_aloud(self, text):
        if self.enabled:
            self._pending = text if len(text) <= 480 else "The full answer is in Ask."
            return True
        return False

    def completed(self, op, answer):
        if self.enabled and self._op == op and self.session.conversation == self._conversation:
            self._op = None
            self._answer = answer or ""
            self.read_aloud(self._answer or "I don't have a confirmed result yet.")

    def _turn(self, text):
        key = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
        if key in ("stop live", "end live", "turn off live"):
            self.stop()
        elif key in ("stop talking", "stop speaking"):
            self.interrupt()
        elif re.fullmatch(r"ask\s+flow[.!?]*", text.strip(), re.I):
            self.handoff()
        elif re.fullmatch(r"(?:(?:hey|hello|hi) )?(?:flow? )?(?:can you hear me|are you there|are you listening)(?: now| flow?)?", key):
            self._voice.speak("Yes, I can hear you.", social=True)
        elif _CHECK_IN.fullmatch(key):
            self._voice.speak("I'm good, thanks. How are you?", social=True)
        elif key in ("what are you doing today", "what are you up to today"):
            if self.session.asking:
                self._voice.speak("Still working on it.")
            else:
                self._voice.speak("I'm here to help. What's on your mind?", social=True)
        elif key in ("hello", "hi", "hey flow", "hello flow", "hi flow", "hello there", "hello there how are you doing"):
            self._voice.speak("Hello!", social=True)
        elif key in ("thanks", "thank you", "thank you flow", "thanks flow", "thanks that s great"):
            self._voice.speak("You're welcome.", social=True)
        elif key in ("are you done", "any updates", "any update", "have you finished",
                     "repeat that", "say that again"):
            if self.session.asking and key not in ("repeat that", "say that again"):
                self._voice.speak("Still working on it.")
            else:
                self.read_aloud(self._answer or "I don't have a confirmed result yet.")
        elif text.strip():
            self.draft = (self.draft + " " + text.strip()).strip()
            # Wait for a natural pause. Never launch work from this timer.
            if (self.auto_reflect and not self.session.agent_busy and len(text.split()) >= 3
                    and not re.search(r"\b(?:uh|um|and|then|because|but|so|to)$", key)
                    and monotonic() - self._last_reflection >= 12):
                self._reflect_at = monotonic() + 2
            self._notice = ""

    def tick(self):
        if not self.enabled:
            return
        if (not self.available or not self.window.visible or self.window.minimised
                or self.session.conversation != self._conversation):
            self.stop()
            return
        try:
            self._pump()
        except Exception:
            self.stop()
            self.status = "Live stopped · check audio and retry"

    def _pump(self):
        s = self.session
        if self._op is not None and self._op != s._ask_op:
            self._op = None
            self.interrupt()
        self._capture.playback(self._voice.playing or s.talking)
        for kind, value in self._capture.poll():
            s.diag.write("ask_mic", effect=kind)
            if kind == "error":
                self.stop()
                self.status = value
                return
            if kind == "ready":
                self._ready = True
            if kind == "quiet" and not self._heard_words:
                self._notice = value
            if kind == "empty":
                self._notice = "Didn't catch that · please repeat"
            if kind == "speech":
                self._hearing = True
                self._notice = ""
            if kind in ("text", "empty"):
                self._hearing = False
            if kind == "text":
                self._heard_words = True
                self._cancel_reflection()
                self._turn(value)
                if not self.enabled:
                    return
        if not self._hearing and not s.talking:
            if self._pending:
                self._voice.speak(self._pending)
                self._pending = ""
                self._reflection_to_say = ""
            elif self._reflection_to_say and not self.speaking:
                self._voice.speak(self._reflection_to_say)
                self._reflection_to_say = ""
                self._last_reflection = monotonic()
                s.diag.write("ask_mic", effect="reflection_voice")
            elif self._reflect_at is not None and monotonic() >= self._reflect_at:
                self._reflect_at = None
                if self.can_reflect and not self.speaking and not s.agent_busy:
                    self.reflect()
        if self._voice.playing or s.talking:
            self._hearing = False
            self.status = "Speaking · mic paused"
        elif self._hearing:
            self.status = "Hearing you…"
        elif not self._ready:
            self.status = "Starting microphone…"
        elif self._notice:
            self.status = self._notice
        else:
            self.status = "Waiting for Flow · Listening" if s.asking else "Listening"
