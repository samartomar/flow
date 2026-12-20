"""Flow Home's listeners: tuning and the accuracy check on the Voice page, and the first
run's microphone test.

Each is a person talking for a while, and each borrows the microphone from the pill
for exactly that while (`Session.lend_mic`): capture stops, the pill refuses to arm and
says why, and the task opens a stream of its own. Whatever happens — done, failed,
cancelled, an exception — the microphone goes back (`return_mic`), because a pill that
stays refused after a crash in a settings page is a broken product.

Each task runs on a thread of its own and keeps its state in plain fields the page reads
every quarter second; decoding goes through the session's own transcriber, so the check
measures the pipeline Flow pastes from — the models in use and the dictionary included.
Anything that changes the session — the calibration saved into the profile and applied
to the live gate, the loan and its return — is posted to the session's thread.
"""

from __future__ import annotations

import json
import math
import threading
import time

import numpy as np

from .. import SAMPLE_RATE, accuracy, calibrate
from ..audio import BLOCK, Mic, SpeechGate, rms_db

#: The longest one accuracy sentence may take to read. The gate ends a take on its own
#: once the speaker stops; this is the ceiling for somebody who never starts.
CHECK_MAX_SEC = 20.0

#: How long the first run's microphone test listens before it stops on its own: time to
#: say a sentence into two microphones, and short enough that a page left open does not
#: keep the pill's microphone.
LISTEN_MAX_SEC = 45.0

#: What counts as a voice on the microphone test: blocks this far above the room, the
#: room being the quietest tenth of what was heard, for at least `HEARD_SEC`. The Voice
#: page's `calibrate.heard` split is not used here because it always splits — a silent
#: room still has a louder half — and "Hearing you" said over silence would be the one
#: lie this step exists to prevent. Fifteen decibels is under half the gap a voice at a
#: normal distance made over this machine's room (`calibrate`'s readings, 25-40 dB).
HEARD_OVER_ROOM_DB = 15.0
HEARD_SEC = 0.6


def _accuracy_path(home):
    profile = home.profile
    return profile.path.parent / "accuracy.json" if profile is not None else None


def accuracy_measurements(home) -> list[dict]:
    from ..history import KEEP

    path = _accuracy_path(home)
    if path is None or getattr(home.profile, "history", None) != KEEP:
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw[-12:]:
        if not isinstance(item, dict):
            continue
        at, errors = item.get("at"), item.get("errors_per_hundred")
        if (isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at)
                or isinstance(errors, bool) or not isinstance(errors, (int, float))
                or not math.isfinite(errors) or not 0 <= errors <= 100):
            continue
        out.append({"at": at, "errors_per_hundred": errors})
    return out


def record_accuracy(home, errors: float) -> None:
    from ..history import KEEP

    path = _accuracy_path(home)
    if path is None or getattr(home.profile, "history", None) != KEEP \
            or isinstance(errors, bool) or not isinstance(errors, (int, float)) \
            or not math.isfinite(errors):
        return
    items = accuracy_measurements(home)
    items.append({"at": round(time.time(), 3), "errors_per_hundred": errors})
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items[-12:], separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def accuracy_summary(home) -> dict:
    items = accuracy_measurements(home)
    current = home.voice.check.public().get("per_hundred")
    if not items and current is not None:
        items = [{"at": time.time(), "errors_per_hundred": current}]
    if not items:
        return {"percent": None, "previous_percent": None, "trend": "", "measured_at": None}
    latest = items[-1]
    errors = latest["errors_per_hundred"]
    previous = items[-2]["errors_per_hundred"] if len(items) > 1 else None
    return {"percent": round(100 - errors),
            "previous_percent": round(100 - previous) if previous is not None else None,
            "errors_per_hundred": errors, "measured_at": latest["at"],
            "trend": "" if previous is None else
                     "up" if errors < previous else "down" if errors > previous else "steady"}


def voice_seconds(levels: list[float]) -> float:
    """Seconds of blocks loud enough over the room to be somebody talking."""
    if len(levels) < 8:
        return 0.0
    room = sorted(levels)[len(levels) // 10]
    loud = sum(1 for level in levels if level >= room + HEARD_OVER_ROOM_DB)
    return loud * BLOCK / SAMPLE_RATE

def worth_offering(sentence: str, missed: list[str]) -> list[str]:
    """The missed words worth offering for the dictionary: names and terms, which in
    these sentences are the words capitalised mid-sentence.

    Never the opening word and never a lower-case one, however badly it was heard.
    """
    firsts = {sentence.split()[0].strip(".,!?;:").lower()} if sentence.split() else set()
    out = []
    for word in missed:
        if word and word[0].isupper() and word.lower() not in firsts and word not in out:
            out.append(word)
    return out


class _Task:
    """What both tasks share: the loan, the thread, and a state the page can read."""

    WHY = "Flow Home is using the microphone"

    def __init__(self, home) -> None:
        self.home = home
        self.state = "idle"
        self.error = ""
        self.level_db = -90.0
        self._stop = threading.Event()
        self._lent = False
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        return self.state not in ("idle", "done", "failed")

    def _mic(self) -> Mic:
        """A stream of the task's own, on the microphone the pill uses."""
        factory = getattr(self.home, "mic_factory", None)
        if factory is not None:
            return factory()
        pill_mic = getattr(self.home.session, "mic", None)
        mic = Mic(device=getattr(pill_mic, "pinned", None))
        mic.want = getattr(pill_mic, "want", None)
        return mic

    def _borrow(self) -> str:
        """Lend the microphone, on the session's thread. "" when it is ours."""
        why = self.home.bridge.call(lambda: self.home.session.lend_mic(self.WHY))
        if not why:
            self._lent = True
        return why

    def _give_back(self) -> None:
        if self._lent:
            self._lent = False
            self.home.session.post(self.home.session.return_mic)

    def _gate(self) -> SpeechGate:
        """A speech gate tuned the way the pill's is, so "you stopped" means the same."""
        gate = SpeechGate()
        profile = self.home.profile
        if profile is not None and profile.calibrated:
            calibrate.apply(profile, gate)
        return gate


class Tune(_Task):
    """Tune Flow to this room and this voice: the `flow --calibrate` minute, in a window."""

    WHY = "Flow is being tuned to your voice"

    def __init__(self, home) -> None:
        super().__init__(home)
        self.seconds = calibrate.LISTEN_SEC
        self.elapsed = 0.0
        self.enough = False
        self.result: dict | None = None
        self._cancel = threading.Event()

    def start(self) -> str:
        """Begin listening. "" when it started, otherwise why not."""
        with self._lock:
            if self.busy:
                return "already listening"
            if self.home.profile is None:
                return "Flow was started with --no-profile, so a tuning has nowhere to be saved"
            why = self._borrow()
            if why:
                return why
            self.state, self.error, self.result = "listening", "", None
            self.elapsed, self.enough, self.level_db = 0.0, False, -90.0
            self._stop.clear()
            self._cancel.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="tune")
            self._thread.start()
        return ""

    def finish(self) -> None:
        """"Done reading": measure what was heard. Only once there is enough of it."""
        if self.state == "listening" and self.enough:
            self._stop.set()

    def cancel(self) -> None:
        with self._lock:
            if self.busy:
                self._cancel.set()
                self._stop.set()

    def _run(self) -> None:
        levels: list[float] = []

        def on_level(level: float, elapsed: float) -> None:
            levels.append(level)
            self.level_db, self.elapsed = level, elapsed
            if len(levels) % 16 == 0:
                self.enough = calibrate.enough(levels)

        def measuring() -> None:
            self.state = "measuring"

        mic = None
        try:
            mic = self._mic()
            mic.start()
            # The session's own transcriber decodes what was read, so the confidence
            # baseline is the one `--calibrate` stores, measured on the models in use.
            # A cancel ends the listening; whatever `measure` still works out is dropped.
            asr = getattr(self.home.session, "asr", None)
            result = calibrate.measure(
                mic, asr=asr, seconds=self.seconds, on_level=on_level,
                stop=self._stop.is_set,
                on_decode=lambda: None if self._cancel.is_set() else measuring(),
            ) if not self._cancel.is_set() else None
            mic.stop()
            mic = None
            if self._cancel.is_set() or result is None:
                self.state = "idle"
                return
            if not result.usable:
                self.state = "failed"
                self.error = (f"not enough to measure - it needs at least "
                              f"{calibrate.MIN_SPEECH_SEC:.0f} seconds of reading and "
                              f"{calibrate.MIN_QUIET_SEC:.0f} of pauses between sentences")
                return
            device = getattr(getattr(self.home.session, "mic", None), "device_name", "") or None
            self.home.bridge.call(lambda: self._save(result, device))
            self.result = _describe(result)
            self.state = "done"
        except Exception as exc:
            self.state = "failed"
            self.error = f"tuning stopped: {exc}"
        finally:
            if mic is not None:
                try:
                    mic.stop()
                except Exception:
                    pass
            self._give_back()

    def _save(self, result, device) -> None:
        """On the session's thread: store the reading and apply it to the live gate."""
        profile = self.home.profile
        profile.record_calibration(result.floor_db, result.speech_db, result.confidence,
                                   device=device)
        profile.save()
        gate = getattr(self.home.session, "gate", None)
        if gate is not None:
            calibrate.apply(profile, gate)

    def public(self) -> dict:
        return {"state": self.state, "error": self.error, "elapsed": round(self.elapsed, 1),
                "seconds": self.seconds, "enough": self.enough,
                "level_db": round(self.level_db, 1), "result": self.result,
                "passage": calibrate.PASSAGE}


def _describe(result) -> dict:
    return {"floor_db": round(result.floor_db, 1), "speech_db": round(result.speech_db, 1),
            "gap_db": round(result.speech_db - result.floor_db, 1),
            "confidence": result.confidence,
            "speech_sec": round(result.speech_sec), "quiet_sec": round(result.quiet_sec)}


class Check(_Task):
    """Five sentences, read and scored: how well Flow hears this voice, and what it missed."""

    WHY = "Flow is checking how well it hears you"

    def __init__(self, home) -> None:
        super().__init__(home)
        self.sentences = accuracy.SENTENCES
        self._cancel = threading.Event()
        self.index = 0
        self.scores: list[accuracy.Score] = []
        self.note = ""
        self.last: accuracy.Score | None = None

    @property
    def busy(self) -> bool:
        return self.state in ("recording", "decoding")

    def start(self) -> str:
        with self._lock:
            if self.busy or self.state == "ready":
                return "the check is already running"
            self.state, self.error, self.note = "ready", "", ""
            self.index, self.scores, self.last = 0, [], None
        return ""

    def record(self) -> str:
        """Record the current sentence. It ends on its own when the reader stops."""
        with self._lock:
            if self.state != "ready":
                return "start the check first" if self.state in ("idle", "done", "failed") \
                    else "already listening"
            # Reading the prompt must never reserve the microphone. The page
            # can be closed or left between sentences for an arbitrary time.
            why = self._borrow()
            if why:
                return why
            self._cancel.clear()
            self.state, self.note, self.level_db = "recording", "", -90.0
            self._stop.clear()
            self._thread = threading.Thread(target=self._take, daemon=True, name="check")
            self._thread.start()
        return ""

    def stop(self) -> None:
        """End the take now — the reader finished and the pause has not yet been long
        enough for the gate to say so."""
        if self.state == "recording":
            self._stop.set()

    def cancel(self) -> None:
        with self._lock:
            if self.state == "ready":
                self.state = "idle"
            elif self.busy:
                self._cancel.set()
                self._stop.set()

    def _finish(self, state: str) -> None:
        # On the session thread, after the worker closes its stream. Release
        # ownership before advertising that a new take can be started.
        with self._lock:
            if self._lent:
                self._lent = False
                self.home.session.return_mic()
            self.state = "idle" if self._cancel.is_set() else state

    def _take(self) -> None:
        sentence = self.sentences[self.index]
        mic = None
        outcome = "ready"
        try:
            mic = self._mic()
            gate = self._gate()
            mic.start()
            blocks: list[np.ndarray] = []
            spoke = False
            began = time.monotonic()
            while not self._stop.is_set() and time.monotonic() - began < CHECK_MAX_SEC:
                done = False
                for block in mic.drain():
                    self.level_db = rms_db(block)
                    blocks.append(block)
                    _started, stopped = gate.push(block)
                    spoke = spoke or gate.speaking or _started
                    if spoke and stopped:
                        done = True
                if done:
                    break
                time.sleep(0.02)
            mic.stop()
            mic = None
            if self._cancel.is_set():  # cancelled while recording
                return
            if not spoke or not blocks:
                self.note = "Flow heard nothing - check the microphone on Settings, then try again"
                return
            self.state = "decoding"
            heard = self.home.session.asr.text(np.concatenate(blocks), final=True)
            if self._cancel.is_set():
                return
            score = accuracy.align(sentence, heard)
            self.scores.append(score)
            self.last = score
            self.index += 1
            if self.index >= len(self.sentences):
                record_accuracy(self.home, accuracy.per_hundred(self.scores))
                outcome = "done"
        except Exception as exc:
            outcome = "failed"
            self.error = f"the check stopped: {exc}"
        finally:
            if mic is not None:
                try:
                    mic.stop()
                except Exception:
                    pass
            self.home.session.post(lambda: self._finish(outcome))

    def public(self) -> dict:
        def score(s: accuracy.Score) -> dict:
            return {"reference": s.reference, "heard": s.heard, "errors": s.errors,
                    "total": s.total,
                    "steps": [{"op": st.op, "said": st.said, "heard": st.heard}
                              for st in s.steps],
                    "offer": worth_offering(s.reference, s.missed)}

        offers: list[str] = []
        for s in self.scores:
            for word in worth_offering(s.reference, s.missed):
                if word not in offers:
                    offers.append(word)
        return {
            "state": self.state, "error": self.error, "note": self.note,
            "index": self.index, "total": len(self.sentences),
            "sentence": self.sentences[self.index] if self.index < len(self.sentences) else "",
            "level_db": round(self.level_db, 1),
            "scores": [score(s) for s in self.scores],
            "per_hundred": accuracy.per_hundred(self.scores),
            "offers": offers,
        }


class Listen(_Task):
    """The first run's microphone test: is this microphone hearing you?

    Opens the microphone the pill uses, reports its level every block for the page's
    meter, and says `heard` once somebody has talked into it (`voice_seconds`). Nothing
    is decoded and nothing is kept. It stops on its own after `LISTEN_MAX_SEC`, and
    `stop` waits for the stream to close — switching the microphone refreshes PortAudio,
    which is only safe with no stream open anywhere in the process (`audio.refresh_devices`).
    """

    WHY = "Flow is testing your microphone"

    def __init__(self, home) -> None:
        super().__init__(home)
        self.heard = False
        self.peak_db = -90.0
        self.device = ""
        self._thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        return self.state == "listening"

    def start(self) -> str:
        """Begin listening. "" when it is listening, otherwise why not."""
        with self._lock:
            if self.busy:
                return ""
            why = self._borrow()
            if why:
                return why
            self.state, self.error, self.device = "listening", "", ""
            self.heard, self.peak_db, self.level_db = False, -90.0, -90.0
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="listen")
            self._thread.start()
        return ""

    def stop(self, wait: float = 2.0) -> None:
        """Stop, and wait for the stream to be closed and the microphone given back."""
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(wait)

    cancel = stop

    def _run(self) -> None:
        mic = None
        levels: list[float] = []
        try:
            mic = self._mic()
            mic.start()
            self.device = str(getattr(mic, "device_name", "") or "")
            began = time.monotonic()
            while not self._stop.is_set() and time.monotonic() - began < LISTEN_MAX_SEC:
                for block in mic.drain():
                    level = rms_db(block)
                    self.level_db = level
                    self.peak_db = max(self.peak_db, level)
                    levels.append(level)
                if not self.heard and voice_seconds(levels) >= HEARD_SEC:
                    self.heard = True
                time.sleep(0.03)
            self.state = "idle"
        except Exception as exc:
            self.state = "failed"
            self.error = f"the microphone did not open: {exc}"
        finally:
            if mic is not None:
                try:
                    mic.stop()
                except Exception:
                    pass
            self.level_db = -90.0
            self._give_back()

    def public(self) -> dict:
        return {"state": self.state, "error": self.error, "heard": self.heard,
                "level_db": round(self.level_db, 1), "peak_db": round(self.peak_db, 1),
                "device": self.device}


class ChainTest(_Task):
    """One explicit utterance through capture, decode, corrections and landing."""

    WHY = "Flow is testing the whole dictation chain"

    def __init__(self, home) -> None:
        super().__init__(home)
        self.heard = ""
        self.fixed = ""
        self.practice = False
        self.steps = self._fresh_steps()
        self._cancel = threading.Event()

    @staticmethod
    def _fresh_steps() -> list[dict]:
        return [{"name": name, "state": "waiting", "detail": ""}
                for name in ("Microphone", "Hearing", "Corrections", "Landing")]

    @property
    def busy(self) -> bool:
        return self.state not in ("idle", "done", "failed")

    def start(self, *, practice: bool = False) -> str:
        with self._lock:
            if self.busy:
                return "the whole-chain test is already running"
            why = self._borrow()
            if why:
                return why
            self.state, self.error = "listening", ""
            self.heard = self.fixed = ""
            self.practice = practice
            self.steps = self._fresh_steps()
            self.steps[0]["state"] = "active"
            self._stop.clear()
            self._cancel.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="chain-test")
            self._thread.start()
        return ""

    def cancel(self) -> None:
        with self._lock:
            self._cancel.set()
            self._stop.set()
            if self.busy:
                self.state = "idle"

    def _finish(self, final_state: str, error: str = "") -> None:
        with self._lock:
            if self._cancel.is_set():
                self.state = "idle"
            elif final_state == "failed":
                self.error = error
                self.state = "failed"
                for step in self.steps:
                    if step["state"] == "active":
                        step.update(state="failed", detail=error)
                        break
            else:
                self.state = final_state
            self._give_back()

    def refine(self, style: str, complete) -> bool:
        with self._lock:
            if not self.practice or self.state != "done" or not self.fixed:
                return False
            self.state = "refining"
            text = self.fixed
        if not self.home.session.refine_writing(text, style, complete=complete):
            with self._lock:
                if self.state == "refining":
                    self.state = "done"
            return False
        return True

    def refined(self, text: str | None, error: str) -> None:
        with self._lock:
            if text is not None:
                self.fixed = text
                self.state = "done"
            else:
                self.error = error or "The practice prompt could not be refined"
                self.state = "failed"

    def _step(self, index: int, state: str, detail: str = "") -> None:
        self.steps[index].update(state=state, detail=detail)

    def _run(self) -> None:
        mic = None
        outcome = "idle"
        err = ""
        try:
            mic = self._mic()
            gate = self._gate()
            mic.start()
            blocks: list[np.ndarray] = []
            spoke = False
            began = time.monotonic()
            while not self._stop.is_set() and time.monotonic() - began < CHECK_MAX_SEC:
                done = False
                for block in mic.drain():
                    self.level_db = rms_db(block)
                    blocks.append(block)
                    _started, stopped = gate.push(block)
                    spoke = spoke or gate.speaking or _started
                    if spoke and stopped:
                        done = True
                if done:
                    break
                time.sleep(0.02)
            mic.stop()
            mic = None
            if self._cancel.is_set():
                return
            if not spoke or not blocks:
                raise RuntimeError("Flow heard nothing through this microphone")
            self._step(0, "done", "Audio arrived")
            with self._lock:
                if self._cancel.is_set():
                    return
                self.state = "decoding"
            self._step(1, "active")
            heard = self.home.session.asr.text(np.concatenate(blocks), final=True).strip()
            if self._cancel.is_set():
                return
            self.heard = heard
            if not self.heard:
                raise RuntimeError("The speech model returned no words")
            self._step(1, "done", "The model returned words")
            self._step(2, "active")
            from ..lexicon import entries, substitute

            path = self.home.lexicon_path
            try:
                text = path.read_text(encoding="utf-8", errors="replace") if path else ""
            except FileNotFoundError:
                text = ""
            fixed = substitute(self.heard, entries(text)[1])
            if self._cancel.is_set():
                return
            self.fixed = fixed
            self._step(2, "done", "Corrections applied")
            self._step(3, "active")
            if not self.practice:
                if self._cancel.is_set():
                    return
                surface = self.home.surface
                paste = getattr(surface, "_paste_last", None)
                if callable(paste):
                    self.home.bridge.call(lambda: paste(text=fixed), cancelled=self._cancel)
                elif self.home.mic_factory is not None:
                    self.home.bridge.call(lambda: self.home.session.delivered(fixed),
                                          cancelled=self._cancel)
                else:
                    raise RuntimeError("There is no landing to test; open Home from the pill")
            if self._cancel.is_set():
                return
            self._step(3, "done", "The corrected words landed in the practice box"
                      if self.practice else "The corrected words landed")
            outcome = "done"
        except Exception as exc:
            if not self._cancel.is_set():
                outcome = "failed"
                err = str(exc)
        finally:
            if mic is not None:
                try:
                    mic.stop()
                except Exception:
                    pass
            self._finish(outcome, err)

    def public(self) -> dict:
        return {"state": self.state, "error": self.error, "heard": self.heard,
                "fixed": self.fixed, "practice": self.practice,
                "level_db": round(self.level_db, 1),
                "steps": [dict(step) for step in self.steps]}


class VoiceTasks:
    """Flow Home's listeners, one of each per Home."""

    def __init__(self, home) -> None:
        self.tune = Tune(home)
        self.check = Check(home)
        self.listen = Listen(home)
        self.chain = ChainTest(home)

    def busy(self) -> str:
        """Which of them is using the microphone, for a refusal to start another."""
        if self.tune.busy:
            return "tuning is still listening"
        if self.check.busy:
            return "the accuracy check is still running"
        if self.listen.busy:
            return "the microphone test is still listening"
        if self.chain.busy:
            return "the whole-chain test is still running"
        return ""

    def stop_all(self, wait: float = 2.0) -> None:
        """Signal all active voice tasks to stop and bound-join their worker threads."""
        self.tune.cancel()
        self.check.cancel()
        self.listen.stop(wait=wait)
        self.chain.cancel()
        deadline = time.monotonic() + wait
        for task in (self.tune, self.check, self.listen, self.chain):
            thread = getattr(task, "_thread", None)
            if thread is not None and thread.is_alive() and thread is not threading.current_thread():
                thread.join(max(0.0, deadline - time.monotonic()))
