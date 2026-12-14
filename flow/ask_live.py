"""Opt-in Mac microphone for Ask. Only Flow dispatches work and produces answers."""
from collections import deque
from contextlib import suppress
import re
from time import monotonic


# Only whole utterances can take a local shortcut. A greeting followed by a
# request must reach Ask in full.
_CHECK_IN = re.compile(
    r"(?:(?:hey|hi|hello)(?: flow)? )?how (?:are you|s it going)(?: doing)?(?: today)?"
)
_UNFINISHED = re.compile(
    r"(?:^| )(?:and then|because|cause|so that|in order to|can you|could you|i want to|"
    r"i was wondering if|i think that|what if)(?: (?:uh|um|erm))*$"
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
        self._queue = deque()
        self._fragment = ""
        self._voice = self._capture = None
        self._op = None

    @property
    def speaking(self):
        return self.enabled and self._voice.busy

    @property
    def queued(self):
        return len(self._queue)

    @property
    def level_db(self):
        return getattr(self._capture, "level_db", -180.0)

    def toggle(self):
        if self.enabled:
            self.stop()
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
        self._ready = self._hearing = False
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
        self._queue.clear()
        self._fragment = ""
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
        elif self._fragment:
            self._request(text, key)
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
        else:
            self._request(text, key)

    def _request(self, text, key):
        # A pause after a connector isn't a request. Keep it local and
        # short-lived so an abandoned thought never starts a job on a timer.
        text = (self._fragment + " " + text).strip()
        self._fragment = ""
        if _UNFINISHED.search(key):
            self._fragment = text
            self._expires = monotonic() + 6
        elif self.queued >= 3:
            self._notice = "Queue full · please repeat later"
        elif text.strip():
            self._queue.append(text.strip())

    def tick(self):
        if not self.enabled:
            return
        if (not self.window.visible or self.window.minimised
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
            # Cancellation also invalidates dependent follow-ups.
            self._op = None
            self._queue.clear()
            self._fragment = ""
            self.interrupt()
        if self._fragment and not self._hearing and monotonic() >= self._expires:
            self._fragment = ""
        self._capture.playback(self._voice.playing or s.talking)
        for kind, value in self._capture.poll():
            if kind != "text":
                s.diag.write("ask_mic", effect=kind)
            if kind == "error":
                self.stop()
                self.status = value
                return
            if kind == "ready":
                self._ready = True
            if kind == "quiet":
                self._notice = value
            if kind == "empty":
                self._notice = "Didn't catch that · please repeat"
            if kind == "speech":
                self._hearing = True
                self._notice = ""
            if kind in ("text", "empty"):
                self._hearing = False
            if kind == "text":
                self._turn(value)
                if not self.enabled:
                    return
        if not self._hearing and not self._fragment and not s.talking and self._pending:
            self._voice.speak(self._pending)
            self._pending = ""
        if self.queued and not (self._hearing or self._fragment or s.agent_busy or self.speaking):
            self._notice = self.window.ask(self._queue.popleft())
            if not self._notice and s.asking:
                self._op = s._ask_op
                self._answer = ""
        if self._voice.playing or s.talking:
            self._hearing = False
            self.status = "Speaking · mic paused"
        elif self._hearing:
            self.status = "Hearing you…"
        elif self._fragment:
            self.status = "Listening for the rest…"
        elif not self._ready:
            self.status = "Starting microphone…"
        elif self._notice:
            self.status = self._notice
        elif self.queued:
            self.status = f"{self.queued} queued · Listening"
        else:
            self.status = "Waiting for Flow · Listening" if s.asking else "Listening"
