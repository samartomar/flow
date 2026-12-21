"""Opt-in conversation microphone for Ask. Only Flow dispatches work and produces answers."""
from contextlib import suppress
import json
import re
import select
import subprocess
import threading
from time import monotonic


# Only whole utterances can take a local shortcut. A greeting followed by a
# request must reach Ask in full.
_CHECK_IN = re.compile(
    r"(?:(?:hey|hi|hello)(?: flow)? )?how (?:are you|s it going)(?: doing)?(?: today)?"
)


class ConversationVoice:
    """Use the configured system or Piper voice without owning the session speaker."""

    def __init__(self, speaker):
        self.speaker = self.active = speaker
        self.fallback = None
        self.attempt = None
        self.owned = False
        self.failed = False

    @property
    def playing(self):
        return self.owned and self.active.speaking

    busy = playing

    def speak(self, text, *, retry=False):
        from .speak import Speaker
        if self.playing:
            self.active.stop()
        if retry and self.fallback is None:
            self.fallback = Speaker()
        self.active = self.fallback if retry else self.speaker
        self.attempt = (monotonic(), text, retry)
        self.failed = False
        try:
            self.owned = bool(self.active.say(text))
        except (OSError, RuntimeError, ValueError):
            self.owned = False

    def check(self, diag, sent, op=None):
        """Track each chunk independently, including replay and the system retry."""
        if self.attempt is None:
            return
        when, text, retry = self.attempt
        started = getattr(self.active, "playback_started", None)
        if isinstance(started, (float, int)) and started >= when:
            diag.write("ask_mic", effect="playback_start", op=op,
                       ms=round((started - (sent or when)) * 1000))
            self.attempt = None
        elif not self.playing or monotonic() - when >= 5:
            self.stop()
            if retry:
                self.failed = True
                diag.write("ask_mic", effect="playback_failed", op=op)
            else:
                diag.write("ask_mic", effect="playback_retry", op=op)
                self.speak(text, retry=True)

    def stop(self):
        if self.playing:
            self.active.stop()
        self.attempt = None
        self.owned = False

    def close(self):
        self.stop()
        if self.fallback is not None:
            self.fallback.close()


def _norm_sentence(text: str) -> str:
    text = re.sub(r"!?\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    return re.sub(r"\s+", " ", text).strip().casefold()


class AskLive:
    def __init__(self, session, window, *, capture_factory=None, speech_factory=None):
        from .live_capture import LiveCapture
        from .live_speech import LiveSpeech

        self.session, self.window = session, window
        self._capture_factory = capture_factory or LiveCapture
        self._speech_factory = speech_factory or LiveSpeech
        self.voice_choice = getattr(session.profile, "ask_live_voice", None)
        self.enabled = False
        self.hands_free = False
        self._sent_at = None
        self._playback_wait = self._reply_op = None
        self._sending = None
        self._go = None
        self._submitted = ""
        self._speech_end = self._last_words = ""
        self._custom_voice = speech_factory is not None
        self.status = ""
        self.draft = self.reflection = ""
        self._reflector = None
        self._reflect_at = None
        self._reflection_to_say = ""
        self.auto_reflect = getattr(session.profile, "ask_live_auto_reflect", True) is not False
        self._models = {}
        self._check_after = 0
        self._pack_checking = False
        self._voice = self._capture = None
        self._own_speaker = False
        self._started_in_home = False
        self._reflect_helper = None
        self._reflect_lock = threading.Lock()
        self._op = None
        self._spoken_prefix = ""
        self._interrupted = False
        self._last_spoken_text = ""
        self._last_spoken_until = 0.0

    @property
    def speaking(self):
        return self.enabled and self._voice.busy

    @property
    def available(self):
        return self.hands_free or getattr(self.session.profile, "ask_live_enabled", False) is True

    def _pack(self, name):
        from .live_models import pack_path

        now = monotonic()
        if self._check_after == 0:
            self._models = {key: pack_path(key) for key in ("amphion", "qwen")}
            self._check_after = now + 5
        elif now >= self._check_after and not self._pack_checking:
            self._check_after = now + 5
            self._pack_checking = True

            def refresh():
                try:
                    found = {key: pack_path(key) for key in ("amphion", "qwen")}
                    self._models = found
                finally:
                    self._pack_checking = False

            threading.Thread(target=refresh, daemon=True, name="live-pack-check").start()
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

    def owns_answer(self, op):
        return self.enabled and op is not None and self._op == op

    def touch_home(self):
        self._home_seen = monotonic()

    @property
    def enter_phrase(self):
        from .voice_turn import trigger_words
        return trigger_words(self.session)[1]

    def send_now(self):
        """A deliberate click may finish current audio, never wait for a busy agent."""
        if not self.enabled or not self.hands_free or self.session.agent_busy:
            return False
        if self._sending is not None:
            return True
        finish = getattr(self._capture, "finish_input", None)
        try:
            pending = finish and finish()
        except ValueError as exc:
            self.status = self._notice = str(exc)
            return False
        if pending:
            self._sending = (monotonic() + 6, self.window.view.capture_input())
            self.status = "Finishing speech…"
            return True
        self._hearing = False
        return self.handoff()

    def handoff(self, *, spoken=False):
        """The sole Live path into Ask. Never queue a send for a future time."""
        if self.hands_free:
            self.draft = self.window.view.capture_input().strip()
        if not self.can_handoff:
            if self.enabled:
                self._notice = ("Nothing to send yet" if not self.draft else
                                "Wait for Flow, then ask again")
            return False
        why = self.window.ask(self.draft, spoken=True) if spoken else self.window.ask(self.draft)
        if why or not self.session.asking:
            self._notice = why or "Couldn't send · try again"
            return False
        if self.hands_free:
            self.window.view.set_capture_input("")
        if self.hands_free:
            self.session.diag.write("ask_mic", effect="submitted", op=self.session._ask_op,
                                    source="voice" if spoken else "manual")
        self._playback_wait = None
        self._first_chunk = False
        self._confirm_send = False
        self._sent_at = self._requested_at = monotonic()
        self._go = None
        self._retry = self._last_audio = ""
        self._uncertain = None
        self._submitted = self.draft
        self._speech_end = self._last_words = ""
        self._op = self._reply_op = self.session._ask_op
        self._answer = ""
        self.clear_draft()
        self.interrupt()
        self._interrupted = False
        self._spoken_prefix = ""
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

    def _discard_reflect_helper(self):
        with self._reflect_lock:
            proc, self._reflect_helper = self._reflect_helper, None
        if proc is not None:
            for pipe in (getattr(proc, "stdin", None), getattr(proc, "stdout", None)):
                if pipe is not None:
                    with suppress(OSError):
                        pipe.close()
            with suppress(OSError):
                proc.kill()
            with suppress(OSError, subprocess.SubprocessError):
                proc.wait(timeout=0.5)

    def _cancel_reflection(self):
        self._reflect_at = None
        self._reflection_to_say = ""
        self.reflection = ""
        token, self._reflector = self._reflector, None
        if token is not None:
            # An in-flight generation must be interrupted; an idle warm helper stays alive.
            self._discard_reflect_helper()

    def reflect(self):
        if not self.can_reflect:
            return
        self._reflect_at = None
        from .live_runtime import launch
        folder = self._models["amphion"] / "thinker_mlx"
        with self._reflect_lock:
            proc = self._reflect_helper
            if proc is not None and proc.poll() is not None:
                self._reflect_helper = None
                proc = None
        if proc is None:
            try:
                proc = launch("_live_reflect.py", folder, "--worker")
            except OSError:
                self.reflection = "Local model unavailable · check Settings"
                return
            with self._reflect_lock:
                self._reflect_helper = proc
        token = object()
        self._reflector = token
        self.reflection = "Thinking locally…"
        payload = (json.dumps(self.draft[-3000:], ensure_ascii=False) + "\n").encode()

        def work():
            result = ""
            failed = False
            try:
                proc.stdin.write(payload)
                proc.stdin.flush()
                if hasattr(select, "select") and proc.stdout is not None:
                    try:
                        ready, _, _ = select.select([proc.stdout], [], [], 30)
                    except (OSError, TypeError, ValueError):
                        ready = [proc.stdout]
                else:
                    ready = [proc.stdout] if proc.stdout is not None else []
                if not ready:
                    raise TimeoutError("reflection timed out")
                raw = proc.stdout.readline()
                if not isinstance(raw, (bytes, bytearray)) or not raw:
                    raise OSError("reflection worker closed")
                text = raw.decode(errors="replace").strip()
                try:
                    decoded = json.loads(text)
                    result = decoded if isinstance(decoded, str) else ""
                except ValueError:
                    result = text
            except (OSError, TimeoutError, subprocess.SubprocessError):
                failed = True
            if failed:
                self._discard_reflect_helper()

            def display():
                if self._reflector is token:
                    self._reflector = None
                    self._reflection_to_say = result
                    self.reflection = result or "Couldn't generate a local question. Try again."
            self.session.post(display)

        threading.Thread(target=work, daemon=True, name="live-reflect").start()

    @property
    def level_db(self):
        return getattr(self._capture, "level_db", -180.0)

    def toggle(self, *, hands_free=False):
        if self.enabled:
            self.stop()
            return
        if not hands_free and not self.available:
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
        self.hands_free = hands_free
        self._sent_at = None
        self._requested_at = self._reply_op = None
        self._first_chunk = False
        self._recoveries = self._blanks = 0
        self._uncertain = None
        self._confirm_send = self._fragmented = False
        self._workspace = s.workspace
        self._home_seen = monotonic()
        self._started_in_home = bool(self.window.in_home)
        self._own_speaker = False
        self.enabled = True
        self._conversation = s.conversation
        self._ready = self._hearing = self._heard_words = False
        self._last_reflection = float("-inf")
        self._answer = self._pending = self._notice = ""
        self._last_spoken_text = ""
        self._last_spoken_until = 0.0
        if hands_free and isinstance(self.window.current_answer, str):
            self._answer = self.window.current_answer
        self._last_audio = self._retry = ""
        self._pending_since = self._playback_wait = None
        self.status = "Starting microphone…"
        try:
            device = getattr(s.mic, "want", None) or getattr(s.mic, "pinned", None)
            if hands_free and not self._custom_voice:
                from .speak import Speaker
                self._voice = ConversationVoice(s.speaker or Speaker())
                self._own_speaker = s.speaker is None
            else:
                self._voice = self._speech_factory(self.voice_choice)
            self._capture = self._capture_factory(s.asr, device=device, profile=s.profile)
            if hands_free:
                self._capture.interruptible = True
            self._capture.start()
            s.diag.write("ask_mic", effect="opening")
        except Exception:
            self.stop()
            self.status = "Live couldn't start · check microphone"

    def stop(self):
        self.status = ""
        if not self.enabled:
            return
        self.enabled = self.hands_free = False
        self._uncertain = None
        self._go = None
        self._submitted = ""
        self._speech_end = self._last_words = ""
        self._sending = None
        self.window.live_stopped()
        self._op = None
        self.clear_draft()
        self._answer = self._pending = ""
        self._last_spoken_text = ""
        self._last_spoken_until = 0.0
        try:
            if self._capture:
                self._capture.stop()
        except Exception:
            self.status = "Check microphone · unable to close input"
        finally:
            self._close_voice()
            self._discard_reflect_helper()
            self._capture = None
            self.session.return_mic()
            self.session.diag.write("ask_mic", effect="stopped")

    def _close_voice(self):
        voice, self._voice = self._voice, None
        own, self._own_speaker = self._own_speaker, False
        if voice is not None:
            with suppress(Exception):
                voice.close()
                if isinstance(voice, ConversationVoice) and own:
                    voice.speaker.close()

    def choose_voice(self, choice):
        if not self.enabled or self.voice_choice == choice:
            return
        replacement = self._speech_factory(choice)
        self._close_voice()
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
            self._interrupted = True
            self._pending = ""
            self._reflect_at = None
            self._reflection_to_say = ""
            self._voice.stop()

    def read_aloud(self, text):
        if self.enabled:
            if self.hands_free:
                from .voice_turn import spoken_digest
                self._pending = spoken_digest(text)
            else:
                self._pending = text if len(text) <= 480 else "The full answer is in Ask."
            return True
        return False

    @property
    def recovery(self):
        if not self.hands_free or self.session.agent_busy or self.speaking:
            return ""
        if self._uncertain:
            if self.window.view.capture_input() == self._uncertain[0]:
                return "Keep words"
            self._uncertain = None
        if self._retry and self.window.view.capture_input().strip() == self._retry:
            return "Retry"
        return "Replay" if self._answer or self._last_audio else ""

    def recover_answer(self, action):
        if action == "Keep words" and self.recovery == action:
            _, words = self._uncertain
            self._uncertain = None
            self._append(words)
            return True
        if not action or action != self.recovery:
            return False
        return self.send_now() if action == "Retry" else self.replay()

    def replay(self):
        if self.recovery == "Replay":
            return self.read_aloud(self._answer or self._last_audio)
        return False

    def _note_spoken(self, text):
        norm = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()
        if norm:
            self._last_spoken_text = norm
            self._last_spoken_until = monotonic() + 8.0

    def _speak(self, text, **kw):
        self._note_spoken(text)
        self._voice.speak(text, **kw)

    def _speak_answer(self, text, *, track_echo=True):
        self._last_audio = text
        if track_echo:
            self._note_spoken(text)
        self._voice.speak(text)
        if self._capture is not None and getattr(self._voice, "failed", False) is not True:
            self._capture.playback(True)
        if self.hands_free and self._sent_at is not None and getattr(self._voice, "failed", False) is not True:
            if isinstance(self._voice, ConversationVoice):
                self._playback_wait = self._sent_at
            self.session.diag.write("ask_mic", effect="voice_dispatch", op=self._reply_op,
                                    ms=round((monotonic() - self._sent_at) * 1000))
            self._sent_at = None

    def partial(self, op, answer):
        """Read one stable leading sentence while the rest of the answer arrives."""
        if self.owns_answer(op) and self._sent_at is not None and not self._first_chunk:
            self._first_chunk = True
            self.session.diag.write("ask_mic", effect="first_chunk", op=op,
                                    ms=round((monotonic() - self._sent_at) * 1000))
        if (not self.hands_free or not self.owns_answer(op) or self._interrupted
                or getattr(self._capture, "receiving", False) is True
                or self._spoken_prefix or self._hearing or self.speaking or self._pending):
            return
        match = re.match(r"[^\n`]{2,260}?[.!?](?=\s|$)", answer.strip())
        if (match and not answer.lstrip().startswith("--- a/") and not self.session.talking
                and not re.search(r"(?i)https?://|\b(?:mr|dr|vs|etc|e\.g|i\.e)\.$", match[0])):
            self._spoken_prefix = match[0]
            from .voice_turn import spoken_digest
            self._speak_answer(spoken_digest(self._spoken_prefix))
            if getattr(self._voice, "failed", False) is True:
                self._spoken_prefix = ""

    def completed(self, op, answer, reason=""):
        if self.enabled and self._op == op and self.session.conversation == self._conversation:
            self._op = None
            submitted, self._submitted = self._submitted, ""
            self._answer = answer or ""
            if self.hands_free and not answer:
                self._retry = submitted
                if submitted and not self.window.view.capture_input():
                    self.window.view.set_capture_input(submitted)
                if not self._interrupted:
                    self._pending = ("The agent reached its usage limit. Your question is in Ask."
                                     if "usage limit" in reason else
                                     "I couldn't get an answer. Your question is in Ask.")
                return
            if self.hands_free and self._interrupted:
                return
            answer_text = self._answer.strip()
            remaining = answer_text
            if self._spoken_prefix:
                if answer_text.startswith(self._spoken_prefix):
                    remaining = answer_text[len(self._spoken_prefix):].strip()
                else:
                    lead = re.match(r"[^\n]{2,320}?[.!?](?=\s|$)", answer_text)
                    if lead and _norm_sentence(lead[0]) == _norm_sentence(self._spoken_prefix):
                        remaining = answer_text[lead.end():].strip()
            if remaining or not self._answer:
                self.read_aloud(remaining or "I couldn't get an answer. Your question is in Ask.")

    def _append(self, words, decode=None):
        from .clean import continued_speech, draft_speech
        from .voice_turn import terminology
        words = terminology(draft_speech(words, decode, self.session.profile, self.session.asr))
        view = self.window.view
        before = view.capture_input()
        if (decode and self._speech_end == before and self._last_words
                and getattr(self.session.profile, "cleanup_level", None) != "none"):
            words = continued_speech(self._last_words, words)
        if not words:
            return
        gap = " " if before and not before[-1].isspace() else ""
        self._last_words = words if decode else ""
        self._speech_end = before + gap + words
        view.set_capture_input(self._speech_end)
        self._notice = ""

    def _enter_command(self, text):
        from .voice_turn import split_turn, trigger_words
        return split_turn(text, trigger_words(self.session))[1] == "send"

    def _turn(self, text, decode=None):
        key = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
        if (key and (self.speaking or monotonic() <= self._last_spoken_until)
                and self._last_spoken_text
                and f" {key} " in f" {self._last_spoken_text} "):
            return
        if self.hands_free:
            from .voice_turn import blocks_send, split_turn, spoken_turn, trigger_words
            triggers = trigger_words(self.session)
            if not self._fragmented and key in ("stop speaking", "stop talking", "stop voice"):
                self._go = None
                self.interrupt()
                return
            words, action = spoken_turn(text, triggers)
            # The recognizer describes the entire utterance. Keep only the draft
            # portion in both versions so cleanup cannot put a command back.
            if action and words and decode and decode.get("corrected") == text:
                suffix = text[len(words):]
                heard = decode.get("heard", "")
                raw = heard.removesuffix(suffix).strip() if heard.endswith(suffix) else words
                decode = {"corrected": words, "heard": raw}
            prior_draft = self.window.view.capture_input()
            prefix, self._go = self._go, None
            if action == "stop" and not self._fragmented:
                if words:
                    self._append(words, decode)
                self.stop()
                return
            if (action == "retry" and not self._fragmented
                    and (words or prior_draft.strip())
                    and not blocks_send(prior_draft)
                    and not (words and blocks_send(words))):
                if words:
                    self._append(words, decode)
                self._sending = None
                self._uncertain = (self.window.view.capture_input(), text[len(words):].strip())
                self._notice = f'Did you mean “{self.enter_phrase}”? Repeat it to send'
                return
            if action in ("retry", "stop"):
                if self._sending is not None:
                    self._sending = None
                    self._confirm_send = True
                words, action = text, ""
            if prefix and not self._fragmented and key in (triggers[0], "tengo"):
                deadline, original, displayed = prefix
                if (monotonic() <= deadline and prior_draft == displayed
                        and not blocks_send(original)
                        and split_turn("go " + key, triggers)[1] == "send"):
                    self.window.view.set_capture_input(original)
                    prior_draft = original
                    words, action = "", "send"
            fragmented, self._fragmented = self._fragmented, False
            if not fragmented and key in ("repeat that", "say that again", "replay") and self.replay():
                return
            if not fragmented and key == "retry" and self.recovery == "Retry":
                words, action = "", "send"
            if words:
                if key == "go" and not fragmented and self._sending is None:
                    before = self.window.view.capture_input()
                    self._append(words, decode)
                    if before.strip():
                        self._go = monotonic() + 2, before, self.window.view.capture_input()
                else:
                    self._append(words, decode)
            if self._sending is not None:
                deadline, expected = self._sending
                current = self.window.view.capture_input()
                if (fragmented or self._confirm_send or prior_draft != expected
                        or (words and blocks_send(words)) or blocks_send(current)):
                    self._sending = None
                    self._confirm_send = True
                    self._notice = "Draft changed · review and send again"
                elif words and current != expected:
                    self._sending = (deadline, current)
                return
            if action == "send" and (self._confirm_send or fragmented):
                self._confirm_send = False
                self._notice = f"Check your draft · repeat {self.enter_phrase} to send"
                self._pending = f"Check the draft, then say {self.enter_phrase} again."
            elif action == "send":
                if (blocks_send(prior_draft) or (words and blocks_send(words))
                        or blocks_send(self.window.view.capture_input())):
                    self._notice = "Send paused · review the draft and click Send"
                    return
                self.handoff(spoken=True)
            return
        if key in ("stop live", "end live", "turn off live"):
            self.stop()
        elif key in ("stop talking", "stop speaking"):
            self.interrupt()
        elif self._enter_command(text):
            from .voice_turn import blocks_send
            if self._confirm_send or blocks_send(self.draft) or blocks_send(text):
                self._confirm_send = False
                self._notice = "Send paused · review the draft and click Send"
                return
            self.handoff()
        elif re.fullmatch(r"(?:(?:hey|hello|hi) )?(?:flow? )?(?:can you hear me|are you there|are you listening)(?: now| flow?)?", key):
            self._speak("Yes, I can hear you.", social=True)
        elif _CHECK_IN.fullmatch(key):
            self._speak("I'm good, thanks. How are you?", social=True)
        elif key in ("what are you doing today", "what are you up to today"):
            if self.session.asking:
                self._speak("Still working on it.")
            else:
                self._speak("I'm here to help. What's on your mind?", social=True)
        elif key in ("hello", "hi", "hey flow", "hello flow", "hi flow", "hello there", "hello there how are you doing"):
            self._speak("Hello!", social=True)
        elif key in ("thanks", "thank you", "thank you flow", "thanks flow", "thanks that s great"):
            self._speak("You're welcome.", social=True)
        elif key in ("are you done", "any updates", "any update", "have you finished",
                     "repeat that", "say that again"):
            if self.session.asking and key not in ("repeat that", "say that again"):
                self._speak("Still working on it.")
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
        if self.window.in_home:
            if (not self._started_in_home
                    or getattr(self.window, "library_mode", "ask") != "ask"
                    or monotonic() - self._home_seen > 4):
                self.stop()
                return
        else:
            self._started_in_home = False
        if self.hands_free and self._workspace != self.session.workspace:
            self.stop()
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
        if isinstance(self._voice, ConversationVoice):
            self._voice.check(s.diag, self._playback_wait, self._reply_op)
            if self._voice.attempt is None:
                self._playback_wait = None
        if self._op is not None and self._op != s._ask_op:
            self._op = None
            self.interrupt()
        if self._sending is not None:
            deadline, expected = self._sending
            if monotonic() >= deadline or self.window.view.capture_input() != expected:
                self._sending = None
                self._notice = "Draft changed or timed out · review and send again"
                self._confirm_send = True
        self._capture.playback(getattr(self._voice, "busy", False) or self._voice.playing or s.talking)
        for kind, value, *metadata in self._capture.poll():
            s.diag.write("ask_mic", effect=kind)
            if kind == "flushed" and self._sending is not None:
                from .voice_turn import blocks_send
                _deadline, expected = self._sending
                current = self.window.view.capture_input()
                self._sending = None
                self._hearing = self._fragmented = False
                if current != expected or self._confirm_send or blocks_send(expected):
                    self._confirm_send = True
                    self._notice = "Draft changed · review and send again"
                else:
                    self.handoff()
                continue
            if kind == "recover":
                self._sending = None
            if kind == "recover" and self.hands_free and self._recoveries < 2:
                # LiveCapture has already closed its old queues and input. Keep
                # the same device, loan, conversation, draft and reply owner.
                self._recoveries += 1
                self._confirm_send = True
                self._ready = self._hearing = self._fragmented = False
                self._notice = "Input interrupted · check draft and repeat missing words"
                self.status = "Reconnecting microphone…"
                from . import audio
                if self.speaking:
                    self._voice.stop()
                live_voice = getattr(s, "live", None)
                if live_voice is not None:
                    live_voice.release_speaker()
                try:
                    audio.refresh_devices()
                finally:
                    if live_voice is not None:
                        live_voice.reopen_speaker()
                self._capture.start()
                return
            if kind in ("error", "recover"):
                self.stop()
                self.status = value
                return
            if kind == "stop_session" and self.hands_free:
                self.stop()
                return
            if kind == "interrupt" and self.hands_free:
                self.interrupt()
                if value:
                    self._sending = self._go = None
                    # A partial may include speaker echo. Never append or execute it.
                    self._confirm_send = True
                    self._notice = "Speech interrupted · repeat your correction"
                continue
            if kind == "ready":
                self._ready = True
            if kind == "quiet" and not self._heard_words:
                self._notice = value
            if kind == "fragment":
                self._fragmented = True
                if value:
                    self._append(value, *metadata)
                else:
                    self._confirm_send = True
                continue
            if kind == "empty":
                self._fragmented = False
                self._blanks += 1
                if not self.hands_free:
                    self._notice = "Didn't catch that · please repeat"
                elif not s.asking and not self._pending and self._blanks >= 3:
                    self._notice = f"Listening · No clear speech · Say “{self.enter_phrase}” to send"
            if kind == "speech":
                self._hearing = True
                self._notice = ""
            if kind in ("text", "empty"):
                self._hearing = False
            if kind == "text":
                self._blanks = self._recoveries = 0
                self._heard_words = True
                self._cancel_reflection()
                self._turn(value, *metadata)
                if not self.enabled:
                    return
        if self._sending is not None:
            self.status = "Finishing speech…"
            return
        if self.hands_free and hasattr(self._capture, "receiving"):
            self._hearing = self._capture.receiving is True
        if not self._pending or self.speaking:
            self._pending_since = None
        elif self.hands_free and self._hearing:
            if self._pending_since is None:
                self._pending_since = monotonic()
            elif monotonic() - self._pending_since >= 1.2:
                # Preserve ongoing input as a fragment, never a send command.
                if hasattr(self._capture, "save_fragment"):
                    self._capture.save_fragment()
                self._hearing = False
        if not self._hearing and not s.talking and not (self.hands_free and self.speaking):
            if self._pending:
                self._pending_since = None
                confirm_prompt = f"Check the draft, then say {self.enter_phrase} again."
                self._speak_answer(self._pending, track_echo=self._pending != confirm_prompt)
                self._pending = ""
                self._reflection_to_say = ""
            elif self._reflection_to_say and not self.speaking:
                self._speak(self._reflection_to_say)
                if self._capture is not None and getattr(self._voice, "failed", False) is not True:
                    self._capture.playback(True)
                self._reflection_to_say = ""
                self._last_reflection = monotonic()
                s.diag.write("ask_mic", effect="reflection_voice")
            elif self._reflect_at is not None and monotonic() >= self._reflect_at:
                self._reflect_at = None
                if self.can_reflect and not self.speaking and not s.agent_busy:
                    self.reflect()
        if isinstance(self._voice, ConversationVoice) and self._voice.attempt:
            self.status = "Starting voice…" if not self._voice.attempt[2] else "Trying system voice…"
        elif self._voice.playing or s.talking:
            self._hearing = False
            self.status = ('Speaking · Say “Stop speaking”' if self.hands_free
                           else "Speaking · mic paused")
        elif self.hands_free and getattr(self._capture, "settling", False) is True:
            self.status = "Resuming microphone…"
        elif self.hands_free and getattr(self._voice, "failed", False) is True:
            self.status = "Playback failed · check output and Replay"
        elif self.hands_free and s.asking and self._op is not None and self._requested_at is not None:
            elapsed = max(0, int(monotonic() - self._requested_at))
            stage = getattr(getattr(s, "_voice_conversation", None), "progress", "") or (
                "Answering" if self._first_chunk else "Waiting for reply")
            self.status = f"{stage} · {elapsed}s"
        elif self.hands_free and getattr(self._capture, "transcribing", False) is True:
            self.status = "Transcribing…"
        elif self._hearing:
            self.status = "Hearing you…"
        elif not self._ready:
            self.status = "Starting microphone…"
        elif self._notice:
            self.status = self._notice
        else:
            self.status = "Thinking · Listening" if s.asking else "Listening"
            if self.hands_free and not s.asking:
                self.status += f' · Say “{self.enter_phrase}” to send'
