"""Shared speech recognition contract, runtime discovery and drop diagnostics."""

from pathlib import Path
from typing import NamedTuple, Protocol

import numpy as np

DROP_HISTORY = 100


def _wheel_dll_dirs() -> list[str]:
    """Directories inside the venv holding CUDA DLLs, or [] when the wheels are absent.

    Absent is an ordinary case, not a failure: a machine with a system-wide CUDA install
    needs nothing from here, and a CPU-only machine needs nothing at all.
    """
    import importlib.util

    spec = importlib.util.find_spec("nvidia")
    if spec is None or not spec.submodule_search_locations:
        return []
    out = []
    for root in spec.submodule_search_locations:
        for sub in sorted(Path(root).iterdir()):
            for cand in (sub / "bin", sub / "lib"):
                if cand.is_dir() and any(cand.glob("*.dll")):
                    out.append(str(cand))
    return out


_REASON_WORDS = {
    "empty": "that was the model talking, not you",
    "filler": "that was not speech",
    "unconfident": "that was too quiet to be sure of",
    # The Parakeet engine's rule (`clean.TOKEN_LOGPROB_MIN`), which has no silence
    # probability to be "quiet" against: it is the model's own doubt about the words.
    "unconfident-tokens": "that was too unclear to be sure of",
    "unconfident-words": "that was too unclear to be sure of",
    "unconfirmed-quiet-word": "the recording did not confirm the quiet word",
}


class Drop(NamedTuple):
    """One segment the filter rejected, with the evidence it used.

    P2 is "never loses words silently": a rejection is allowed, an *unexplained* one is
    not. Keeping the text is what makes a later rescue possible — the user cannot
    recover words they were never shown, but they can recover these.

    **Two forms, and the reason there are two is this bug.** `describe()` quotes the
    text and its evidence, which is right for a trace and for the History page. It is
    also what the `drop` event carries, and the compact surface *speaks* that event —
    so on a pill Flow read out "dropped 'Thank you for watching.' (empty, ns=0.85
    lp=-1.10, final)" in a room where nobody had said it. Whisper's sign-off
    hallucination is emitted on silence, and a burst of near-empty captures from a
    flaky tap gesture produced a burst of these, so the app said a sentence nobody
    spoke, repeatedly, out loud. `announce()` is the surface form: no quoted words, no
    bare numbers, one clause a person can act on.
    """

    text: str
    reason: str
    no_speech_prob: float | None
    avg_logprob: float | None
    final: bool
    #: Mean per-word confidence, for an engine that reports that instead of log-probs (the
    #: Parakeet GPU build). None for every other engine.
    conf: float | None = None

    def describe(self) -> str:
        ns = "?" if self.no_speech_prob is None else f"{self.no_speech_prob:.2f}"
        lp = "?" if self.avg_logprob is None else f"{self.avg_logprob:.2f}"
        kind = "final" if self.final else "partial"
        conf = "" if self.conf is None else f" conf={self.conf:.2f}"
        return f"dropped {self.text.strip()!r} ({self.reason}, ns={ns} lp={lp}{conf}, {kind})"

    def announce(self) -> str:
        """The same rejection, for a surface that reads it aloud or shows one line.

        **No quoted words, and the count is in words rather than the text.** A
        hallucination is by definition something the user did not say, and putting it
        back in front of them — in a bubble, or through the speaker — reproduces the
        defect the filter just prevented. The text is still kept on the History page for
        rescue, which is the only place reading it back is useful.

        **No bare numbers either.** "ns=0.85 lp=-1.10" read by a speech synthesiser is
        gibberish, and shown on a pill it is the one line that has to survive being read
        twice. The evidence is in `describe()` for whoever is diagnosing this.

        So this reports *that* a segment was refused and *why*, never *what it said* —
        except a count, which says nothing about the content and is the one number that
        tells a person whether the refusal was their microphone or the room.
        """
        reason = _REASON_WORDS.get(self.reason)
        if reason is None:
            # A reason added to `clean.py` without a word here must still
            # say something true rather than nothing: P2 is that a rejection is never
            # silent, and a dropped word is the wrong one to drop twice.
            reason = "that one did not sound like speech"
        words = len(self.text.split())
        span = "a word" if words == 1 else f"{words} words"
        return f"I did not catch {span} - {reason}"


class Transcriber(Protocol):
    def text(
        self, audio: np.ndarray, *, final: bool = False, hotwords: str = ""
    ) -> str:
        """Transcribe mono float32 audio at SAMPLE_RATE. Returns plain text.

        `hotwords` biases this one decode — used by the constrained re-decode of a
        suspected mis-heard command. It is passed only when non-empty, so a simpler
        Transcriber that does not accept it still satisfies the caller.
        """
        ...
