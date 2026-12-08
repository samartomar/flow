"""Drive the whole app from synthesised speech and check what it actually did.

Every other harness here tests one layer. `command_bench` routes strings, `gate_bench`
gates audio, the unit tests drive the state machine with a fake transcriber. None of
them answers the question a user asks, which is *does the thing work*: speak, watch the
draft change, speak again, send.

This does. A Windows SAPI voice speaks each utterance to a WAV; the WAV is fed to the
real `Session` as microphone blocks, through the real gate, the real two-tier decoder,
the real router and the real apply. The assertions are on the draft text afterwards.

SAPI is not an accented speaker and this proves nothing about P1 or P3 — those need the
recordings. What it proves is that the wiring holds end to end, which is exactly what
kept breaking by hand: a chip whose label the grammar rejected, a mode with no way to
turn the voice on, a window that placed itself off the screen.

Usage:  uv run python scripts/selfdrive.py [--only NAME] [--keep]
"""

from __future__ import annotations

import argparse
import gc
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow import SAMPLE_RATE  # noqa: E402
from flow.audio import BLOCK  # noqa: E402
from flow.session import (  # noqa: E402
    AUTO_ASK_SEC, CONVERSE, DEAF_DB, DICTATE, Session, State,
)

CACHE = Path(__file__).resolve().parent.parent / ".bench" / "selfdrive"

#: The message every correction scenario starts from, dictated rather than pasted in,
#: so the draft under test is one this pipeline actually produced.
#:
#: The names are the corpus's and stay that way. This string is synthesised and put
#: through the real decoder, `scenario_undo` records how it comes back (3/3 each way,
#: 2026-08-04), and "Sameer" already arrives as "Samir" — a second name a phoneme away
#: from either would be a new variable in the one harness whose only known flake is a
#: name check. Display copy uses the owner's name; anything a decoder hears does not.
OPENING = ("hi Priya, the deploy is scheduled for Tuesday afternoon. "
           "Sameer is writing the release notes.")


def synth(text: str, name: str) -> Path:
    """Speak `text` to a cached 16 kHz mono WAV."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{name}.wav"
    if path.exists():
        return path
    if sys.platform == "darwin":
        # macOS's `say` in place of SAPI: the same 16 kHz mono 16-bit WAV, the text on
        # stdin so nothing in it is an argument.
        subprocess.run(["/usr/bin/say", "-o", str(path), "--file-format=WAVE",
                        "--data-format=LEI16@16000", "-f", "-"],
                       input=text, text=True, check=True, capture_output=True)
        return path
    safe = text.replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo("
        "16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, "
        "[System.Speech.AudioFormat.AudioChannel]::Mono); "
        f"$s.SetOutputToWaveFile('{path}', $f); "
        f"$s.Speak('{safe}'); $s.Dispose()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        check=True, capture_output=True,
    )
    return path


def blocks(path: Path, lead_ms: int = 400, tail_ms: int = 1400) -> list[np.ndarray]:
    """A WAV as microphone blocks, padded so the gate opens and then closes.

    The tail matters: the gate needs `hang_ms` of quiet to decide the utterance ended,
    and without it the session never commits a final. Real room noise rather than
    digital silence, because digital zeros are excluded from training the noise floor
    and would leave the gate calibrated on nothing.
    """
    with wave.open(str(path), "rb") as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    audio = pcm.astype(np.float32) / 32768.0
    rng = np.random.default_rng(abs(hash(path.name)) % (2**32))
    room = lambda n: rng.normal(0, 10 ** (-70 / 20), n).astype(np.float32)  # noqa: E731
    padded = np.concatenate([
        room(int(SAMPLE_RATE * lead_ms / 1000)),
        audio,
        room(int(SAMPLE_RATE * tail_ms / 1000)),
    ])
    n = len(padded) // BLOCK
    return [padded[i * BLOCK:(i + 1) * BLOCK] for i in range(n)]


class ScriptedMic:
    """Replays blocks on demand; the session cannot tell it from a real device."""

    def __init__(self) -> None:
        self._queue: list[np.ndarray] = []
        self.level_db = -70.0

    def start(self) -> None: ...

    def stop(self) -> None: ...

    @property
    def active(self) -> bool:
        return True

    def restart(self) -> None: ...

    def say(self, text: str, name: str) -> None:
        self._queue.extend(blocks(synth(text, name)))

    def drain(self) -> list[np.ndarray]:
        out, self._queue = self._queue[:64], self._queue[64:]
        return out

    @property
    def empty(self) -> bool:
        return not self._queue


#: Every session built this run and not yet released, so `main` can reclaim them between
#: scenarios.
#:
#: **This is a leak fix, and the symptom it fixes looked like something else entirely.**
#: Each `Driver` loads the decoder onto the GPU and nothing ever released it, so a full
#: run accumulated models until CUDA ran out — measured 2026-08-05, sixth scenario in.
#: What that *looked* like was a flaky agent CLI: `speak()` raised `RuntimeError: CUDA
#: failed with error out of memory`, the draft was therefore never set, `send()` found
#: nothing to send, and the report read "the CLI answered: ✗" with an empty detail.
#: Three CLI-shaped failures with no CLI involved, and every one of those scenarios
#: passed alone — which is exactly what makes a leak read as load-related flake.
#:
#: **`close()` alone does not do it, and the first version of this fix wrongly assumed it
#: would.** `Session.close` gives back what `start()` took — the microphone, the worker,
#: the speaker, the preload — and deliberately not the models, because on the path it was
#: written for (quit) the process is about to end, and on the path that *does* release
#: them (R8's idle unload) the session is still alive. Dropping the last reference does
#: not help either: CTranslate2 hands nothing back to the driver on `__del__`. Measured
#: over four create/close cycles, `close()` + `gc.collect()` read **+3870, +5179, +5195,
#: +5219 MiB** — a plateau rather than a release, which is why the suite went green
#: without anything having been freed. Adding `asr.unload()` reads **+104, +371, +341,
#: +357 MiB** over the same four cycles: ~3.8 GB actually returned each time.
#:
#: So the harness calls the R8 release path itself, which is the harness's business
#: rather than the product's: nothing in Flow runs a dozen sessions in one process, and
#: this does.
#:
#: Reclaimed between scenarios rather than at the end of each one: `Session.close` is
#: idempotent and total (round nine, item 57), and a scenario that asserts on its driver
#: after speaking must not have had it torn down underneath.
_LIVE: list = []


class Driver:
    """One session, driven by speech, with the real decoder behind it."""

    def __init__(self, converse: bool = False, speaker=None, cwd=None) -> None:
        self.mic = ScriptedMic()
        self.session = Session(mic=self.mic, speaker=speaker, profile=None,
                               refine_cwd=cwd)
        _LIVE.append(self.session)
        self.session.start()
        if converse:
            self.session.toggle_mode()

    def speak(self, text: str, name: str, timeout: float = 90.0) -> None:
        """Say one utterance and pump until the session has finished with it."""
        self.mic.say(text, name)
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            self.session.tick()
            if self.mic.empty and not self.session.worker.busy:
                if self.session.state in (State.REFINING, State.ASKING):
                    time.sleep(0.05)
                    continue
                if not self.session._utter:
                    time.sleep(0.15)
                    self.session.tick()
                    if not self.session.worker.busy:
                        return
            time.sleep(0.02)
        raise TimeoutError(f"session never settled after {text!r}")

    def speak_decoded(self, text: str, name: str, timeout: float = 90.0) -> None:
        """Say one utterance to the decoder directly, skipping the room and the gate.

        `speak` is the honest path and is what 63 of the 64 checks use: the cached WAV is
        padded with generated room noise, handed to `ScriptedMic`, and `_pump_audio` decides
        block by block — under whatever CPU load the machine is carrying — where the gate
        opens, what preroll it takes and where the utterance ends. The WAV on disk is
        identical every run; the array that reaches the model is assembled fresh, and for a
        *marginal* decode a different slice is a different answer. That is Rule 2's tripwire,
        fired twice on `capitalize sameer` and fixed here rather than quarantined
        (decisions.md, "Five words from the owner").

        What is skipped is the padding, the gate and the block pump. What is **not** skipped
        is everything the check is actually about: this goes in at `submit_final`, which is
        the seam `Session._finalise` itself uses, so the real decoder, the real router and
        the real apply are all still under test. `_last_audio` is set for the same reason
        `_finalise` sets it — the rescue path re-decodes it, and a harness whose session
        disagreed with the shipped one about what was last heard would be a fake.
        """
        with wave.open(str(synth(text, name)), "rb") as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        audio = pcm.astype(np.float32) / 32768.0
        self.session._last_audio = audio
        self.session.worker.submit_final(audio)
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            self.session.tick()
            if not self.session.worker.busy:
                if self.session.state in (State.REFINING, State.ASKING):
                    time.sleep(0.05)
                    continue
                # The same settle the mic path uses: one more tick after a pause, because
                # the route runs on the tick that drains the decode rather than on the one
                # that finished it.
                time.sleep(0.15)
                self.session.tick()
                if not self.session.worker.busy:
                    return
            time.sleep(0.02)
        raise TimeoutError(f"session never settled after {text!r}")

    def notes(self) -> list[str]:
        return [e.text for e in self.session.events()]


# -- scenarios ---------------------------------------------------------------

def scenario_dictate(report) -> None:
    """Speech becomes a held draft, and a second utterance extends it."""
    d = Driver()
    d.speak(OPENING, "opening")
    report("dictation produces a draft", bool(d.session.draft.text),
           d.session.draft.text)
    before = d.session.draft.text
    d.speak("I attached the summary from the standup.", "second")
    report("a second utterance extends it",
           len(d.session.draft.text) > len(before), d.session.draft.text)


#: A draft with the defects the case commands exist to fix.
#:
#: Seeded rather than dictated, and the first run of this harness is why: Whisper
#: writes well-formed English, so a *dictated* opening comes back with "Samir" already
#: capitalised and "release notes" already lowercase. "capitalize Sameer" against it is
#: a correct no-op, and a test that calls that a failure is testing the transcriber's
#: manners rather than the command. The seeded text is what a real mis-transcription
#: looks like; the command itself still arrives as speech.
MALFORMED = ("hi priya, the deploy is scheduled for Tuesday afternoon. sameer is "
             "writing the RELEASE NOTES. tell me if Tuesday still works.")


#: The one correction case that decodes without the gate, and why it is only this one.
#:
#: `capitalize sameer` is marginal by design — that is what makes it worth checking — and
#: Rule 2's same-check tripwire fired on it twice, on 2026-08-01 and 2026-08-02, both times
#: after sustained CPU load and both times green on the rerun. Nothing had regressed: the
#: decoder, the gate and the router were untouched by every item in between. What varies is
#: the *input*, because `speak` rebuilds it every run out of generated room noise and
#: whatever boundaries a timing-sensitive pump happened to choose.
#:
#: So this one submits the cached WAV as one final utterance and the other four keep the
#: acoustic loop, which is what this harness exists for. Owner-decided: fix, not quarantine.
#: `scenario_learning` also says "sameer" and is deliberately **not** included — it is a
#: different check, about a correction said twice becoming a decode bias, and speech
#: arriving repeatedly is its whole subject.
_DECODES_DIRECTLY = {"cap"}


def scenario_corrections(report) -> None:
    """Each correction shape, spoken, applied to a draft that needs it."""
    cases = [
        ("change every Tuesday to Wednesday", "repl_all",
         lambda t: "Tuesday" not in t and t.count("Wednesday") == 2),
        ("capitalize sameer", "cap", lambda t: "Sameer" in t),
        ("lowercase release notes", "lower", lambda t: "release notes" in t),
        ("delete the last sentence", "del_last",
         lambda t: "still works" not in t),
        ("insert draft before release notes", "ins",
         lambda t: "draft RELEASE NOTES" in t),
    ]
    for text, name, check in cases:
        d = Driver()
        d.session.draft.set(MALFORMED)
        start = d.session.draft.text
        say = d.speak_decoded if name in _DECODES_DIRECTLY else d.speak
        say(text, f"cmd_{name}")
        after = d.session.draft.text
        report(f"spoken: {text!r}", check(after) and after != start, after)


def scenario_undo(report) -> None:
    """Undo takes back the last change rather than the whole draft.

    **"delete the last two words" rather than "the last sentence", and that is a
    measurement rather than a preference** (2026-08-04). The opening decodes as one
    sentence or two depending on whether the decoder is given *any* hotword bias at all:
    with an empty prompt it produces "Tuesday afternoon. Samir …", and with one word in
    the prompt — a lexicon term, a trigger word, it makes no difference which — it
    produces "Tuesday afternoon Samir …", deterministically, 3/3 each way. So a
    sentence-level delete emptied the whole draft the moment item 69 put the send words
    in the bias, and undo then had nothing to restore. The bias is not the defect: any
    user who has ever taught Flow a word was already in that configuration, and this
    harness was the only place still running without one. A word-level delete is stable
    under both.
    """
    d = Driver()
    d.speak(OPENING, "opening")
    original = d.session.draft.text
    d.speak("delete the last two words", "cmd_del_last_two")
    shortened = d.session.draft.text
    d.speak("undo that", "cmd_undo")
    report("undo restores the previous draft",
           d.session.draft.text == original and shortened != original,
           d.session.draft.text)


def scenario_rescue(report) -> None:
    """The button's own phrase, spoken, re-reads the last dictation as a command."""
    d = Driver()
    d.speak(OPENING, "opening")
    # Something that will be heard as dictation, then reclassified. A word-level delete
    # for the reason `scenario_undo` records: a sentence-level one empties the draft
    # under any hotword bias, and a rescue on an empty draft is an append.
    d.speak("delete the last two words", "cmd_del_last_two")
    d.speak("was a command", "cmd_rescue")
    report("'was a command' is not appended as text",
           "was a command" not in d.session.draft.text.lower(),
           d.session.draft.text)


def scenario_send(report) -> None:
    """Dictate mode hands the caller text; converse mode hands it nothing."""
    d = Driver()
    d.speak(OPENING, "opening")
    out = d.session.send()
    report("dictate send returns the draft to paste", bool(out), out[:60])

    c = Driver(converse=True)
    report("converse mode is announced on the session", c.session.mode == CONVERSE,
           c.session.mode)


def scenario_converse(report) -> None:
    """A spoken question reaches the agent CLI and the answer comes back."""
    spoken: list[str] = []

    class Recorder:
        """Records what was spoken, and models `speaking` because the session gates the
        microphone on it — a fake without it drives a Flow that can still hear itself.

        Deliberately goes quiet immediately: the harness feeds audio far faster than an
        engine speaks, and a fake that stayed "speaking" would swallow the follow-up
        this scenario is here to test.
        """

        speaking = False

        def say(self, text: str) -> bool:
            spoken.append(text)
            return True

        def stop(self) -> None: ...

    d = Driver(converse=True, speaker=Recorder())
    d.speak("what does the acronym WER stand for", "ask_wer")
    d.session.send()
    deadline = time.perf_counter() + 90.0
    while time.perf_counter() < deadline and d.session.state is State.ASKING:
        d.session.tick()
        time.sleep(0.05)
    report("the CLI answered", bool(d.session.reply), (d.session.reply or "")[:70])
    report("the answer was spoken", spoken == [d.session.reply],
           (spoken[0] if spoken else "")[:50])
    report("the exchange is in the thread",
           any(t.startswith("(reply)") for t in d.session.thread.turns),
           f"{len(d.session.thread.turns)} turns")


def scenario_followup(report) -> None:
    """A second spoken question inherits the first exchange.

    The claim P9 rests on: continuity is re-sent from the thread rather than held in a
    CLI process. If that works, a question with no subject in it still gets answered
    about the right subject.
    """
    d = Driver(converse=True)
    for text, name in (("what does the acronym WER stand for", "ask_wer"),
                       ("and what is a typical value for a good system", "ask_typ")):
        d.speak(text, name)
        d.session.send()
        deadline = time.perf_counter() + 90.0
        while time.perf_counter() < deadline and d.session.state is State.ASKING:
            d.session.tick()
            time.sleep(0.05)
    answer = (d.session.reply or "").lower()
    # The second question never says what it is about. An answer that mentions the
    # subject or a rate can only have come from the thread.
    report("the follow-up was answered in context",
           any(w in answer for w in ("wer", "word error", "%", "percent")),
           (d.session.reply or "")[:74])


def scenario_notes(report) -> None:
    """P9's notes loop, spoken: keep an exchange, keep a dictated note, wrap up.

    The unit tests route strings and the grammar was priced on written corpora; neither
    answers the question that decides whether this feature exists for a user, which is
    **do the two verbs survive being said out loud and decoded**. A command the router
    handles perfectly and the decoder never delivers is a feature nobody has.

    The file is the assertion rather than the buffer. Everything before it — the gate,
    the decode, the router, the workspace stamp, the render — is upstream of a document
    on disk, so a document with the right words in it is the whole chain reported once.
    """
    import tempfile

    from flow.notes import NOTES_DIR

    work = Path(tempfile.mkdtemp(prefix="flow-notes-"))
    d = Driver(converse=True, cwd=str(work))

    d.speak("what does the acronym WER stand for", "ask_wer")
    d.session.send()
    deadline = time.perf_counter() + 90.0
    while time.perf_counter() < deadline and d.session.state is State.ASKING:
        d.session.tick()
        time.sleep(0.05)
    answered = bool(d.session.reply)
    report("the CLI answered, so there is an exchange to keep", answered,
           (d.session.reply or "")[:60])

    d.speak("keep note", "keep_note")
    report("'keep note' was heard and kept the exchange", len(d.session.notes) == 1,
           f"{len(d.session.notes)} held")
    if d.session.notes.all:
        kept = d.session.notes.all[0]
        # The pairing is the value: an answer filed without its question reads later as
        # an assertion from nowhere.
        report("and it kept the question with it", bool(kept.question),
               kept.question[:60])

    # An empty draft is the state an answer arrives into, which is the state the payload
    # form is legal in — so this also proves the gate is the right way round.
    d.speak("note that the release goes out on Tuesday", "note_payload")
    report("a dictated note was kept too", len(d.session.notes) == 2,
           f"{len(d.session.notes)} held")

    d.speak("wrap up", "wrap_up")
    files = sorted((work / NOTES_DIR).glob("*.md"))
    report("'wrap up' was heard and wrote one file", len(files) == 1,
           files[0].name if files else "none")
    if files:
        body = files[0].read_text(encoding="utf-8")
        report("the file carries the dictated note", "Tuesday" in body,
               body.splitlines()[0][:60])
        report("and the buffer emptied into it", len(d.session.notes) == 0,
               f"{len(d.session.notes)} left")


def scenario_asking_ui(report) -> None:
    """The conversation card holds the question while the CLI is answering.

    Asking clears the draft, and the draft-empty event used to hide the bubble — so the
    ten seconds the CLI takes were spent looking at nothing at all. Since round ten this
    is the *card's* job: converse has its own surface, the question is pinned rather than
    merely surviving, and the draft bubble stays shut throughout (decisions.md
    2026-08-03, "two surfaces, two jobs").
    """
    from flow.ui import Pill

    class Dead:
        level_db = -70.0

        def start(self) -> None: ...

        def stop(self) -> None: ...

        @property
        def active(self) -> bool:
            return True

        def restart(self) -> None: ...

        def drain(self) -> list:
            return []

    class NoAsr:
        def load(self, final=None) -> None: ...

        def text(self, a, *, final=False, hotwords="") -> str:
            return ""

    session = Session(asr=NoAsr(), mic=Dead(), profile=None)
    pill = Pill(session, hotkeys=None)
    try:
        session.toggle_mode()
        session.draft.set("what does WER stand for")
        session._emit("draft", session.draft.text)  # set() alone emits nothing
        pill._frame()
        report("the card shows the forming question", pill.card._visible, "visible")
        report("and the draft bubble stays shut", not pill.bubble._visible, "withdrawn")
        # Send without letting the ask thread finish, so the wait is what is observed.
        session._set_state(State.ASKING)
        session._emit("draft", "")
        session._emit("note", "asking...")
        pill._frame()
        report("the question is pinned once it has gone",
               pill.card._question == "what does WER stand for", pill.card._question)
        session._emit("reply", "Word Error Rate.")
        pill._frame()
        report("the answer lands under it", pill.card._answer == "Word Error Rate.",
               pill.card._answer)
        report("with the question still on screen",
               pill.card._question == "what does WER stand for", pill.card._question)
        session._emit("draft", "and a typical value")
        pill._frame()
        report("the answer stays while the next question is dictated",
               pill.card._answer == "Word Error Rate.", pill.card._answer)
    finally:
        pill.destroy()


def scenario_calibrate(report) -> None:
    """Calibration, driven by a spoken passage rather than by synthetic noise.

    The unit tests feed `measure` generated gaussians, which is the one input whose
    room/voice split is guaranteed to be clean. This is speech with the pauses real
    reading has in it.
    """
    from flow.calibrate import PASSAGE, apply, measure
    from flow.profile import Profile

    # Hands over the whole passage at once. ScriptedMic deliberately drips 64 blocks
    # per drain to imitate a real device, and `measure(seconds=0)` drains once — which
    # fed calibration 3 s of a 45 s reading and made it judge the room on a sentence.
    class WholeReading:
        def __init__(self, blocks_):
            self._b = blocks_

        def drain(self):
            out, self._b = self._b, []
            return out

    from flow.asr import WhisperTranscriber

    mic = WholeReading(blocks(synth(PASSAGE, "passage")))
    result = measure(mic, asr=WhisperTranscriber(), seconds=0.0)
    report("the reading is usable", result.usable, result.describe())
    report("room and voice are separated by a real margin",
           result.speech_db - result.floor_db > 15.0,
           f"gap {result.speech_db - result.floor_db:.1f} dB")
    report("this speaker's confidence was read", result.confidence is not None,
           str(result.confidence))
    report("it heard the passage",
           "deploy" in result.text.lower() or "migration" in result.text.lower(),
           result.text[:70])

    prof = Profile(CACHE / "selfdrive-profile.json")
    prof.record_calibration(result.floor_db, result.speech_db, result.confidence)
    gate = __import__("flow.audio", fromlist=["SpeechGate"]).SpeechGate()
    report("the profile drives a live gate", apply(prof, gate),
           f"floor {gate.floor_db:.1f} dB, margin {gate.margin_db:.1f} dB")


def scenario_learning(report) -> None:
    """A correction said twice becomes a decode bias (P8/P4).

    Once is deliberately not enough, so this has to say it twice — and the whole point
    is that the second time is what promotes it.
    """
    from flow.lexicon import NUL_PATH, Lexicon
    from flow.profile import Profile

    prof = Profile(CACHE / "selfdrive-learn.json")
    prof.pairs.clear()
    d = Driver()
    d.session.profile = prof
    for i in range(2):
        d.session.draft.set(MALFORMED)
        d.speak("change sameer to Samir", f"cmd_learn{i}")
    report("the pair was recorded from speech", bool(prof.pairs), dict(prof.pairs))
    report("saying it twice promotes it", prof.learned_terms(), prof.learned_terms())
    lex = Lexicon(NUL_PATH, learned=prof.learned_terms)
    report("it reaches the decoder as a hotword", bool(lex.hotwords()), lex.hotwords())


def scenario_window(report) -> None:
    """Both windows land wholly inside the desktop work area, and take no focus."""
    import ctypes

    from flow.ui import GWL_EXSTYLE, PILL_H, WS_EX_NOACTIVATE, Pill, toplevel_hwnd

    class Dead:
        level_db = -70.0

        def start(self) -> None: ...

        def stop(self) -> None: ...

        @property
        def active(self) -> bool:
            return True

        def restart(self) -> None: ...

        def drain(self) -> list:
            return []

    class NoAsr:
        def load(self, final=None) -> None: ...

        def text(self, a, *, final=False, hotwords="") -> str:
            return ""

    pill = Pill(Session(asr=NoAsr(), mic=Dead(), profile=None), hotkeys=None)
    try:
        left, top, right, bottom = pill.work
        # Off the window, not off `PILL_W`: the row is as wide as the shell it sits in,
        # and `window_geometry` is the one reading `_sync_shell` itself compares against.
        pw, px, py = pill.window_geometry()
        report("the pill is inside the work area",
               left <= px and px + pw <= right and top <= py and py + PILL_H <= bottom,
               f"pill {pw}x{PILL_H}+{px}+{py} in {pill.work}")
        # The bubble is a band inside the pill's window now, not a window of its own
        # (`Pill._sync_shell`), so there is no `geometry()` to parse. Its place on the
        # desktop is its own `winfo_root*`, read after a full `update`: `place` sizes a
        # child at idle, and until the toplevel has been mapped that child is 1x1 —
        # which is the shape of a band that was never placed, and what this used to
        # find before `Bubble.show` learned to place itself on a first show.
        pill.bubble.show("a draft long enough to make the bubble size itself properly")
        pill.update()
        pill.update_idletasks()
        bubble = pill.bubble
        bx, by = bubble.winfo_rootx(), bubble.winfo_rooty()
        bw, bh = bubble.winfo_width(), bubble.winfo_height()
        geo = f"{bw}x{bh}+{bx}+{by}"
        report("the bubble is placed at all",
               bool(bubble.winfo_ismapped()) and bw > 1 and bh > 1, geo)
        inside = (left <= bx and bx + bw <= right and top <= by and by + bh <= bottom)
        report("the bubble is inside the work area", inside, geo)

        # Read off the window, not off the flag the app set: `SetWindowLongPtr` hands
        # back the previous style word either way, so "it worked" and "it did nothing"
        # are the same return value. Read after a float-up, too — Tk writes the extended
        # style word on every step of that animation to set -alpha. One window to read
        # since the merge: `toplevel_hwnd` of the bubble's frame is the pill's own
        # child HWND, which never carries the style and would fail for the wrong reason.
        get = getattr(ctypes.windll.user32, "GetWindowLongPtrW", None) \
            or ctypes.windll.user32.GetWindowLongW
        get.restype = ctypes.c_ssize_t
        bits = get(ctypes.c_void_p(toplevel_hwnd(pill)),
                   ctypes.c_int(GWL_EXSTYLE)) & 0xFFFFFFFF
        report("the window is out of the activation chain",
               bool(bits & WS_EX_NOACTIVATE), f"exstyle {bits:#010x}")
        report("and the pill knows it", pill.no_activate, str(pill.no_activate))
    finally:
        pill.destroy()


#: Scenarios that build a Tk root. Each needs its own process.
#:
#: Two `tk.Tk` roots in one interpreter end the run with "Tcl_AsyncDelete: async
#: handler deleted by the wrong thread" — an abort, not an exception, which killed the
#: process before stdout flushed and took every result line with it while still
#: reporting exit 0. The real app only ever has one root, so this is a property of the
#: harness rather than of the product, and the fix belongs here.
def scenario_chips(report) -> None:
    """Actually press the buttons, and read what the pill is claiming while you do.

    Every other harness reaches past the UI and calls `session.send()` directly, so the
    chips were bound in `ui.py` and clicked by nothing at all — the one part of the app
    a user touches first. This clicks them where they are drawn, through Tk, so a chip
    that is mislabelled, unbound, or off the edge of the bubble fails here.

    The second half reads the indicator and the level meter the same way: off the
    canvas, in each state, because a UI that only claims to work is not worth much. The
    meter is the reason: it was driven straight from `Mic._level`, which the PortAudio
    callback writes on every block regardless of whether anything reads them — so while
    Flow talked, the echo guard discarded every block and eighteen bars went on dancing
    to Flow's own voice.
    """
    from unittest import mock

    from flow.inject import owned_by_flow
    from flow.ui import CARD_W, DEAF_COLLAPSE_FRAMES, Pill, chip_tag, toplevel_hwnd

    class Dead:
        #: Loud, and it stays loud. That is not a convenience: a real microphone keeps
        #: reporting the room — the reply coming out of the speakers included — whether
        #: or not the session is reading its blocks.
        level_db = -20.0

        def start(self) -> None: ...

        def stop(self) -> None: ...

        @property
        def active(self) -> bool:
            return True

        def restart(self) -> None: ...

        def drain(self) -> list:
            return []

    class NoAsr:
        #: Both settable, so the two waits that have no other way to be held open — a
        #: decode in flight and a model being built — can be observed rather than
        #: inferred.
        loading = False
        hold = False

        def load(self, final=None) -> None: ...

        def text(self, a, *, final=False, hotwords="") -> str:
            while self.hold:
                time.sleep(0.005)
            return ""

    class Talker:
        """A speech engine whose `speaking` the harness controls.

        Goes quiet the instant it is asked to speak, for the same reason the recorder
        in `scenario_converse` does: this runs far faster than an engine talks, and a
        fake that stayed speaking would gate the microphone — and hold off the auto-ask
        countdown — for the rest of the scenario. The one place the deaf state is under
        test raises the flag by hand, which is the honest way to hold a state open.
        """

        speaking = False

        def say(self, text: str) -> bool:
            return True

        def stop(self) -> None:
            self.speaking = False

    def indicator(pill) -> str:
        """What the indicator says, read off the canvas — the way a user reads it.

        Empty when the bubble is withdrawn. A hidden Tk window keeps its last drawing,
        and reading that back would let a frame nobody can see pass for a live one —
        which is how the first draft of these checks reported an indicator that had been
        off screen for seconds.
        """
        if not pill.bubble._visible:
            return ""
        found = pill.bubble.canvas.find_withtag("indicator")
        return pill.bubble.canvas.itemcget(found[0], "text") if found else ""

    def settle(pill, check, timeout: float = 5.0) -> bool:
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            pill.update()
            if check():
                return True
            time.sleep(0.01)
        return False

    def click(pill, label, win=None) -> bool:
        """Press the chip where it is actually drawn. False if there is no such chip.

        `win` because there are two surfaces now: converse chips are on the conversation
        card and dictation chips are on the draft bubble (decisions.md 2026-08-03).

        False, too, for a chip on a surface that is not on screen. Both surfaces are
        bands inside the pill's window now, and only the mode's own is placed; a hidden
        canvas keeps its drawing, so `find_withtag` still finds the chip, and a click
        generated on an unmapped widget picks no item and binds to nothing. That is how
        Refine got "pressed" on a bubble that converse mode had never put up, and read
        back as a chip that armed nothing.
        """
        canvas = (win or pill.bubble).canvas
        if not canvas.winfo_ismapped() or not canvas.find_withtag(chip_tag(label)):
            return False
        x1, y1, x2, y2 = canvas.bbox(chip_tag(label))
        canvas.event_generate("<Button-1>", x=int((x1 + x2) / 2), y=int((y1 + y2) / 2))
        # Take the hand away again. Tk treats the generated press as the pointer
        # arriving and delivers `<Enter>` to the canvas, and both surfaces hold their
        # chip row and geometry still for as long as the pointer is in (`Bubble._frozen`,
        # "nothing moves under the hand") — right for a hand, wrong for a harness that
        # has none. Left in, the row after Send was still Refine / Continue / Edit / Send
        # and "Bring it back" never came. A hand that clicked and stayed would see the
        # same until it moved; `<Leave>` is that move, and `_leave` is where the surface
        # catches up.
        canvas.event_generate("<Leave>")
        pill.update()
        return True

    #: (text, target window) per Send. The target is the whole of stage 12: the pill
    #: has to hand `paste` a window, because `paste` asking for itself asks after the
    #: click that got it there.
    sends: list[tuple[str, int | None]] = []

    def record_send(text: str, target: int | None = None) -> str:
        sends.append((text, target))
        return ""

    def pasted() -> list[str]:
        return [text for text, _target in sends]

    asr, talker = NoAsr(), Talker()
    session = Session(asr=asr, mic=Dead(), speaker=talker, profile=None)
    pill = Pill(session, on_send=record_send, hotkeys=None)
    try:
        session.toggle_mode()
        session.draft.set("can you hear me")
        pill.card.show_partial(session.draft.text)
        pill.update()

        report("converse mode offers Ask on the card, not Send on the bubble",
               bool(pill.card.canvas.find_withtag("chip-Ask"))
               and not pill.bubble.canvas.find_withtag("chip-Send"),
               f"mode={session.mode}")

        # The card is `CARD_W` wide and the chips are laid out left to right; a chip
        # that runs off the end is drawn but unreachable.
        edges = []
        for label in ("Ask", "New conversation"):
            if pill.card.canvas.find_withtag(f"chip-{label}"):
                edges.append(pill.card.canvas.bbox(f"chip-{label}")[2])
        report("every chip is inside the card", edges and max(edges) <= CARD_W,
               f"rightmost edge {max(edges) if edges else '?'} of {CARD_W}")

        with mock.patch("flow.session.ask",
                        return_value=("Yes, I can hear you.", "codex")):
            report("the Ask chip was clickable", click(pill, "Ask", pill.card))
            # Either state proves the question went: `ask` is mocked here, so the answer
            # can be collected by the very pump `click` runs on its way out. Asserting
            # ASKING alone was a race, and it lost about one run in three.
            report("clicking Ask put the question to the CLI",
                   session.state is State.ASKING or bool(session.reply),
                   f"{session.state.value}, reply={session.reply!r}")
            report("clicking Ask pasted nothing", pasted() == [], str(pasted()))
            deadline = time.perf_counter() + 20.0
            while time.perf_counter() < deadline and not session.reply:
                session.pump_results()
                pill.update()
            report("the answer came back", session.reply == "Yes, I can hear you.",
                   session.reply)

        # Drain what that left queued. The wait above calls `pump_results` directly, so
        # the answer is collected without a frame ever running, and its `reply` event
        # sits in the queue — where, left alone, it lands on whichever frame comes next
        # and renders the old answer over whatever is on screen by then. That is a
        # property of reaching past the UI, not of the UI, but it made every check below
        # depend on whether a 30 ms timer happened to fire.
        for _ in range(3):
            pill._frame()

        session.draft.set("some words")
        session.toggle_mode()
        pill.bubble.show(session.draft.text)
        pill.update()
        report("dictate mode offers Send, not Ask",
               bool(pill.bubble.canvas.find_withtag("chip-Send"))
               and not pill.bubble.canvas.find_withtag("chip-Ask"),
               f"mode={session.mode}")
        # Pressed in dictate mode, after the toggle, because that is the only mode the
        # bubble is up in: converse puts the draft on the card and leaves the bubble
        # unplaced (`Pill._swap_surfaces`), so a Refine pressed there was pressed on
        # nothing — see `click`. The user cannot reach it there either.
        pressed = click(pill, "Refine")
        report("the Refine chip arms the next utterance",
               pressed and session.force_next == "edit",
               f"pressed={pressed}, force_next={session.force_next}")
        click(pill, "Refine")
        report("pressing it again disarms it", session.force_next is None,
               str(session.force_next))
        click(pill, "Send")
        report("clicking Send handed the draft over", pasted() == ["some words"],
               str(pasted()))

        # Where it was aimed. `event_generate` does not move the real foreground, so
        # this is not the focus-theft measurement — that one needs a real mouse and
        # lives in `scripts/send_check.py`. What it does check is that the pill picked a
        # window at all, and that the window is not one of Flow's own: before this,
        # nothing was passed and `paste` resolved the target itself, at the one moment
        # the answer was guaranteed to be wrong.
        target = sends[-1][1]
        report("Send was aimed at a window",
               isinstance(target, int) and target != 0, f"target {target!r}")
        report("and not at one of Flow's own",
               bool(target) and not owned_by_flow(target)
               and target not in (toplevel_hwnd(pill), toplevel_hwnd(pill.bubble)),
               f"target {target if target is None else hex(target)}, "
               f"pill {toplevel_hwnd(pill):#x}, bubble {toplevel_hwnd(pill.bubble):#x}")

        # R5: the words survive the send long enough to try again. The bubble used to
        # be withdrawn on the same line that sent them, so a Send that went nowhere and
        # a Send that worked left exactly the same empty screen behind.
        for _ in range(5):
            pill._frame()
        report("the bubble is still up after Send", pill.bubble._visible,
               f"sent={pill.bubble._sent!r}")
        report("it still shows what was sent", pill.bubble._sent == "some words",
               pill.bubble._sent)
        found = pill.bubble.canvas.find_withtag(chip_tag("Bring it back"))
        report("and offers a way back to the draft", bool(found), chip_tag("Bring it back"))
        label = pill.bubble.canvas.itemcget(found[1], "text") if found else ""
        report("whose countdown does not rename its tag",
               label.startswith("Bring it back ") and label.endswith("s"), label)
        click(pill, "Bring it back")
        pill._frame()
        report("pressing it puts the words back in the draft",
               session.draft.text == "some words", session.draft.text)
        report("and the sent card gives way to them",
               not pill.bubble._sent and pill.bubble._visible, pill.bubble._text)
        session.draft.clear()

        # P9 auto-ask: the countdown has to be on the button, and it has to fire. On
        # the card now, which is the surface converse mode owns.
        session.toggle_mode()
        session.draft.set("what is the time")
        session._after_draft_change()
        pill._frame()
        found = pill.card.canvas.find_withtag("chip-Ask")
        label = pill.card.canvas.itemcget(found[1], "text") if found else ""
        report("the Ask button shows the countdown", label.startswith("Ask ")
               and label.endswith("s"), label)
        session.hold_auto_ask()
        report("a chip press buys the time back",
               session.auto_ask_in > AUTO_ASK_SEC - 1.0,
               f"{session.auto_ask_in:.1f}s left of {AUTO_ASK_SEC:.0f}")
        with mock.patch("flow.session.ask", return_value=("Half past four.", "codex")):
            session._settled_at -= AUTO_ASK_SEC + 0.1
            session.tick()
            report("the pause asked it without a press",
                   session.state is State.ASKING, session.state.value)
            report("nothing was pasted by the pause", pasted() == ["some words"],
                   str(pasted()))
            # Read off the card rather than the bubble, and as a note rather than as
            # the marching-dots indicator: converse owns its own surface now, and the
            # egress note is the signal there — it names the provider and the workspace,
            # which is strictly more than three dots said. Painted without pumping,
            # because `_frame` would collect the answer on its way past and the state
            # under test would be gone before it was read.
            said = " | ".join(e.text for e in session.events() if e.kind == "note")
            report("the wait for an answer says so", "asking" in said, said)
            settle(pill, lambda: session.state is not State.ASKING)

        # -- what Flow is doing, in each state it can be waiting in ------------
        #
        # Armed directly rather than through _toggle: the click path opens a real
        # microphone, and what is under test is the meter, not the device.
        session.draft.clear()
        session.toggle_mode()          # back to dictate, so no countdown is running
        pill.armed = True
        pill._frame()

        # One eased level for the whole bloom now, not a bar per frame: every bar reads
        # `Pill._meter_level` through `_bar_half_height`, so "the bars move" is that
        # level being off the floor.
        pill._frame()
        loud = pill._meter_level
        report("a live microphone moves the bars", loud > 0.0, f"level {loud:.2f}")
        report("and says nothing it does not need to", indicator(pill) == "",
               indicator(pill))

        talker.speaking = True
        pill._frame()
        report("a reply playing says it is not listening",
               "not listening" in indicator(pill), indicator(pill))
        # The meter no longer drops to nothing in one frame; it settles as one shape
        # over `DEAF_COLLAPSE_FRAMES` (`Pill._flatten`). What must still be true is
        # that it starts falling in the frame the reply starts — a level that held for
        # even one frame is the meter dancing to Flow's own voice — and that it is flat
        # before the collapse is over.
        report("the bars start collapsing in the same frame", pill._meter_level < loud,
               f"level {loud:.2f} -> {pill._meter_level:.2f}")
        for _ in range(DEAF_COLLAPSE_FRAMES):
            pill._frame()
        report("and are flat within the collapse", pill._meter_level == 0.0,
               f"level {pill._meter_level:.2f} after {DEAF_COLLAPSE_FRAMES} more frames")
        report("and the level the meter reads is silence",
               session.level_db == DEAF_DB, f"{session.level_db:.0f} dB")
        talker.stop()

        asr.loading = True
        pill._frame()
        report("a model build is named as one",
               indicator(pill) == "loading the model", indicator(pill))
        asr.loading = False

        asr.hold = True
        session.worker.submit_final(np.zeros(BLOCK, dtype=np.float32))
        settle(pill, lambda: session.worker.busy)
        pill._frame()
        report("a decode in flight is visible", indicator(pill) == "decoding",
               indicator(pill))
        asr.hold = False
        settle(pill, lambda: not session.worker.busy)
        # `busy` goes false while the result is still queued for the next pump, and that
        # pump sets the state itself. Let it land before staging another state on top.
        for _ in range(3):
            pill._frame()

        session._set_state(State.REFINING)
        pill._frame()
        report("a CLI rewrite is visible", indicator(pill) == "refining",
               indicator(pill))

        session._set_state(State.IDLE)
        for _ in range(3):
            pill._frame()
        report("and the indicator goes away when the waiting does",
               indicator(pill) == "", indicator(pill) or "gone")
    finally:
        pill.armed = False
        pill.destroy()


TK_SCENARIOS = {"asking_ui", "window", "chips"}

SCENARIOS = {
    "dictate": scenario_dictate,
    "corrections": scenario_corrections,
    "undo": scenario_undo,
    "rescue": scenario_rescue,
    "send": scenario_send,
    "converse": scenario_converse,
    "followup": scenario_followup,
    "notes": scenario_notes,
    "asking_ui": scenario_asking_ui,
    "chips": scenario_chips,
    "calibrate": scenario_calibrate,
    "learning": scenario_learning,
    "window": scenario_window,
}


def _run_isolated(name: str, report) -> None:
    """Run one scenario in a fresh interpreter and replay its verdicts."""
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--only", name],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    seen = False
    for line in (proc.stdout or "").splitlines():
        stripped = line.strip()
        for word, ok in (("PASS ", True), ("FAIL ", False)):
            if stripped.startswith(word):
                report(stripped[len(word):].strip(), ok)
                seen = True
                break
    if not seen:
        report(f"{name} produced no verdicts", False,
               (proc.stderr or proc.stdout or "").strip()[:78])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None, help="run one scenario by name")
    args = ap.parse_args()

    results: list[tuple[bool, str, str]] = []

    def report(what: str, ok: bool, detail: str = "") -> None:
        results.append((ok, what, str(detail).replace(chr(10), " ")[:78]))
        # Flushed: a run takes minutes, and Python block-buffers stdout when it is
        # redirected, so an unflushed harness looks identical to a hung one.
        print(f"  {'PASS' if ok else 'FAIL'}  {what}", flush=True)
        if detail:
            print(f"        {str(detail).replace(chr(10), ' ')[:78]}", flush=True)

    names = [args.only] if args.only else list(SCENARIOS)
    for name in names:
        fn = SCENARIOS.get(name)
        if fn is None:
            print(f"no such scenario: {name}", file=sys.stderr)
            raise SystemExit(2)
        print(f"\n== {name}", flush=True)
        if name in TK_SCENARIOS and args.only is None:
            _run_isolated(name, report)
            continue
        try:
            fn(report)
        except Exception as exc:  # a scenario that dies is a failure, not a crash
            report(f"{name} raised", False, f"{type(exc).__name__}: {exc}")
        finally:
            # Whatever the scenario did, its models go back. In the `finally` because the
            # scenario most worth reclaiming from is the one that just died.
            #
            # Both calls, in this order: `close()` stops the worker so nothing is mid-
            # decode when the models vanish, and `unload()` is the one that actually
            # returns the memory. Either alone is a no-op for this purpose — see `_LIVE`.
            while _LIVE:
                session = _LIVE.pop()
                for step in (session.close, session.asr.unload):
                    try:
                        step()
                    except Exception:  # noqa: BLE001 - a stuck teardown is not this
                        pass           # run's verdict; the next scenario needs the GPU
            gc.collect()

    bad = [r for r in results if not r[0]]
    print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
    for _, what, detail in bad:
        print(f"  FAILED  {what}\n          {detail}")
    raise SystemExit(1 if bad else 0)


if __name__ == "__main__":
    main()
