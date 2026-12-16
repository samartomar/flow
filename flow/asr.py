"""Speech-to-text.

Kept behind a deliberately tiny surface (`Transcriber.text`) so the engine can be
swapped for whisper.cpp later without touching the session logic — that swap is the
documented escape hatch if the ~384 MB faster-whisper footprint ever matters more
than build time.
"""

from __future__ import annotations

import os
import sys
import threading
from collections import deque
from pathlib import Path
from typing import NamedTuple, Protocol

import numpy as np

from . import SAMPLE_RATE
from .clean import clean_speech, invented_reason
from .lexicon import MAX_TERMS, Lexicon, as_hotwords

#: How many recent drops to keep. Bounded because R8 says a long session must cost what
#: a short one costs; 100 is enough for the UI to explain what just vanished.
DROP_HISTORY = 100

#: The two tiers, split because one model cannot serve both paths on this CPU.
#:
#: `small.en` is 16–23% relative better than `base.en` on four of five accent groups
#: (largest on Japanese, the worst-served: 0.306 → 0.234) — but the R4 gate measured it
#: at 2.66–3.78 s per partial *at every prefix length from 1 s up*, against a 1.5 s
#: budget, because Whisper pads every input to one 30 s mel window and there is no
#: short-utterance regime where the tier is fast. It cannot drive partials here.
#:
#: Finals are not bound that way — the draft is held on screen while they run (R5) — so
#: the accuracy goes where the text that actually gets pasted is decided: 3.65 s median
#: (4.87 s worst) for a full 10–20 s utterance.
#:
#: The cost is a visible partial→final rewrite, since the tiers disagree on roughly one
#: word in five of accented speech. That is the trade the numbers force, and it is the
#: same one Wispr makes.
PARTIAL_MODEL = "base.en"
FINAL_MODEL = "small.en"

#: One model for both paths, on a machine with a GPU.
#:
#: Everything the two tiers above argue is a *CPU* argument, and the GPU answers it
#: rather than refining it. Measured on this machine (GTX 1070, int8), same 300-clip
#: EdAcc slice (5 155 reference words) and the same decode options the app uses:
#:
#:     small.en            WER 0.194   RTF 0.070   ns 0.84-0.92
#:     medium.en           WER 0.183   RTF 0.131
#:     distil-large-v3     WER 0.181   RTF 0.111
#:     large-v3-turbo      WER 0.178   RTF 0.116   ns 0.000   <- guard dead
#:     large-v2            WER 0.170   RTF 0.211
#:     large-v3            WER 0.168   RTF 0.190   ns 0.81-0.85
#:     distil-large-v3.5   WER 0.160   RTF 0.104   ns 0.13-0.20  <- guard dead
#:
#: **The winner on word error is not the choice, and the `ns` column is why.** The
#: hallucination guard in clean.py gates on `no_speech_prob` before it looks at anything
#: else, and `distil-large-v3.5` and `large-v3-turbo` do not produce that signal — they
#: report near-zero on three seconds of digital silence. So the guard never fires for
#: them and Whisper's silence-hallucination goes into the draft: measured, both models
#: return "you" / "Thank you." on silence, room noise and fan noise, all three kept,
#: where `small.en` and `large-v3` have all three dropped as `filler`. P2 calls an
#: invented word a defect, and 1.6 fewer word errors per hundred does not buy one.
#:
#: `large-v3` is therefore the tier: best of the models whose signals still work, 13.4%
#: relatively better than the `small.en` the CPU ran, and 3.9x faster than it despite
#: being the largest thing here. `reports_no_speech()` keeps the rest of that list
#: usable — a model without the signal now falls back rather than losing the guard.
#:
#: The partial budget `small.en` could never meet on CPU — 2.66-3.78 s per prefix
#: against 1.5 s — `large-v3` meets: 0.75 s at a 1 s prefix rising to 1.30 s at 13 s,
#: median of three. That is inside the budget but it is the tightest number on this
#: page; if partials start arriving late under load, this is the line to revisit.
#:
#: Which means the split itself goes away here, and with it the cost the split was
#: paying: the visible partial->final rewrite, where the two tiers disagreed on roughly
#: one word in five of accented speech. One model cannot disagree with itself.
CUDA_MODEL = "large-v3"

#: The partial tier on a GPU — and the reason the split comes back one model wide.
#:
#: The paragraph above chose one model for both paths so the two tiers could not
#: disagree, and the price was measured only after it shipped: **795 ms median per
#: partial, 1 357 ms at p90** over 5 169 partials in this machine's own trace. Whisper
#: pads every input to a 30 s window, so `large-v3`'s encoder costs the same for one
#: word as for twenty, and a partial that lands eight tenths of a second after the words
#: it describes is not live — it is a delayed caption. Worse, the final queues behind
#: whichever partial is running (`DecodeWorker` has one thread), so the release paid
#: for that partial *and then* the final.
#:
#: `small` — the multilingual one, so `task="translate"` still lands Hindi dictation as
#: English — is roughly an eighth of the encoder and measured at RTF 0.070 on this GPU
#: against `large-v3`'s 0.190. A partial→final rewrite is back, on a dim line that says
#: it is provisional; the final is unchanged, and the words that get pasted are still
#: `large-v3`'s.
CUDA_PARTIAL_MODEL = "small"

#: Models that do not produce a usable `no_speech_prob`, and therefore cannot be trusted
#: to gate clean.py's hallucination filter.
#:
#: `invented_reason` treats a low `no_speech_prob` as "this is speech" and returns before
#: it consults the filler list at all, which is right for a model that reports the signal
#: and catastrophic for one that does not: the guard does not weaken, it switches off.
#: Measured on three seconds of digital silence — `small.en` 0.878, `large-v3` 0.849,
#: `large-v3-turbo` **0.000**, `distil-large-v3.5` **0.130**. The distilled and turbo
#: decoders drop the no-speech token behaviour along with the layers.
#:
#: Prefix-matched, because this is a property of a model *family* and the names are
#: versioned: `distil-large-v3`, `distil-large-v3.5` and `distil-small.en` all behave the
#: same way, and the next distil release will too.
_NO_SPEECH_BLIND = ("distil-", "large-v3-turbo", "turbo")


def reports_no_speech(name: str) -> bool:
    """False when this model's `no_speech_prob` must be treated as absent.

    Absent, not zero — `clean.invented_reason` has a documented path for an engine that
    cannot report it, and falling into that path keeps a narrow whole-utterance filler
    check. Passing the model's own 0.000 through instead keeps nothing.
    """
    base = name.rsplit("/", 1)[-1].lower()
    return not any(base.startswith(p) or p in base for p in _NO_SPEECH_BLIND)


#: Which commit of each Whisper model Flow loads: name -> (Hugging Face repo, commit).
#: The same reason `parakeet.REVISION` gives — a branch can be re-uploaded under every
#: user, a commit hash cannot. Declined twice while Flow had no public release; reversed
#: once the downloads became strangers' (decisions.md 2026-11-08). Each is the repo's `main`
#: as `huggingface.co/api/models/<repo>` reported it on 2026-11-08, and every one of them
#: is older than that by a year or more — so a model downloaded unpinned before this is
#: almost certainly this exact snapshot already, and loads from the cache without a byte
#: fetched. The repo ids are faster-whisper's own (`faster_whisper.utils._MODELS`), which
#: is what names the cache folder; `mobiuslabsgmbh/...` now redirects to
#: `dropbox-dash/...`, which the hub follows, and the commit is the same history.
#: `flow/home/models.py` reads its `Spec.revision` from here so there is one table.
WHISPER_PINS: dict[str, tuple[str, str]] = {
    "large-v3": ("Systran/faster-whisper-large-v3",
                 "edaa852ec7e145841d8ffdb056a99866b5f0a478"),
    "small.en": ("Systran/faster-whisper-small.en",
                 "d1d751a5f8271d482d14ca55d9e2deeebbae577f"),
    "small": ("Systran/faster-whisper-small",
              "536b0662742c02347bc0e980a01041f333bce120"),
    "base.en": ("Systran/faster-whisper-base.en",
                "3d3d5dee26484f91867d81cb899cfcf72b96be6c"),
    # Retired from the page (models.RETIRED) but still loadable from a profile or a flag.
    "large-v2": ("Systran/faster-whisper-large-v2",
                 "f0fe81560cb8b68660e564f55dd99207059c092e"),
    "distil-large-v3.5": ("distil-whisper/distil-large-v3.5-ct2",
                          "9793ccc07920e0f830e1dba0343efcdf0ef8c903"),
    "large-v3-turbo": ("mobiuslabsgmbh/faster-whisper-large-v3-turbo",
                       "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"),
    "distil-large-v3": ("Systran/faster-distil-whisper-large-v3",
                        "c3058b475261292e64a0412df1d2681c06260fab"),
    "medium.en": ("Systran/faster-whisper-medium.en",
                  "a29b04bd15381511a9af671baec01072039215e3"),
}

#: The same commits by repo id, for the cache checks that only know a repo.
WHISPER_REVISIONS: dict[str, str] = {repo: rev for repo, rev in WHISPER_PINS.values()}


def whisper_revision(name: str) -> str | None:
    """The pinned commit for model `name`, or None for anything Flow does not pin.

    None is what faster-whisper reads as "main": a local directory or a repo id somebody
    passed with `--model` is theirs to choose, and is loaded exactly as before.
    """
    pin = WHISPER_PINS.get(name)
    return pin[1] if pin else None

#: Where a decode runs. "auto" means CUDA when this machine has a working one and CPU
#: otherwise — see `cuda_ready()` for what "working" has to mean on Windows, and
#: `CUDA_MODEL` above for what the GPU buys. CPU stays a first-class configuration:
#: `default_models("cpu")` is unchanged and a failed GPU build demotes to it.
DEVICE = "auto"


#: Partials pay for no retries at all. faster-whisper re-decodes a segment at rising
#: temperatures whenever `avg_logprob` falls under its −1.0 threshold, and accented
#: speech fails that check constantly: a 1 s Japanese-accented prefix scores −1.15 and
#: costs **2.40 s median (1.48–3.69 s, nondeterministic) against a 1.5 s R4 budget**,
#: versus 0.75 s greedy. A partial is provisional — the final replaces it within
#: seconds — so buying quality with latency is the wrong trade on this path.
PARTIAL_TEMPERATURES = (0.0,)

#: Finals are what gets pasted, so they can afford a bounded retry; the draft is held
#: on screen while they run (R5). Bounded, not open-ended: the library's full six-step
#: ladder costs **7.6 s and 8.5 s on 5 s of room noise** (measured, `.bench/room.wav`
#: and `fan55_quiet.wav`), which the three-step cap cuts to 5.3 s and 6.2 s.
FINAL_TEMPERATURES = (0.0, 0.2, 0.4)

#: Beam width. Partials are greedy — they get replaced. Finals use the library default
#: of 5 rather than the 2 this build shipped with: measured at +0.25 s median on a full
#: utterance for base.en (1.12 → 1.37 s), off the latency path entirely.
PARTIAL_BEAM = 1
FINAL_BEAM = 5


#: P2, defect 2: faster-whisper drops a segment *inside the library*, before Flow ever
#: sees it, when `no_speech_prob > 0.6` and `avg_logprob < -1.0` — and accented speech
#: scores worse on exactly those two signals. Measured on 280 short clips: 5 of 9
#: silent deletions happened there, unlogged and unattributable. `None` turns that
#: second, invisible filter off. Flow then has exactly one filter — its own, in
#: clean.py, which records what it drops and why.
#:
#: The cost is real and bounded: `no_speech_threshold` also suppresses the temperature
#: fallback on probable silence, so a *final* decoded from noise may now retry up to
#: its three capped steps. The speech gate means that is a rare path.
NO_SPEECH_THRESHOLD = None

#: `None` means: never retry a decode merely because the model was unsure. It still
#: retries when the output is *degenerate* — `compression_ratio_threshold` stays at the
#: library default and is what catches repetition loops, which is the case where a
#: hotter sample genuinely helps.
#:
#: Measured, and this is the whole argument: on the 300-clip accent slice the retry
#: buys nothing — base.en scores 0.233 / 0.283 / 0.173 / 0.189 / 0.276 across the five
#: groups without it versus 0.231 / 0.281 / 0.178 / 0.187 / 0.276 with it, differences
#: smaller than the run-to-run noise of the sampling itself. It costs, though: leaving
#: it at −1.0 turned one 5 s noise clip from 0.84 s into 3.66 s, because low confidence
#: on near-silence is exactly what a retry cannot fix.
LOG_PROB_THRESHOLD = None

#: Every decode targets English *output*, whatever language was spoken.
#:
#: On the multilingual GPU tier this is Whisper's trained X->English task: Hindi — or
#: the Hinglish code-switching a dictation session actually sounds like — comes out as
#: English text by design. The pinned `language: "en"` below was already doing this
#: emergently, because forcing the `<|en|>` token on non-English audio behaves like
#: translation; emergent is the problem, though — on longer monolingual stretches it
#: can flip to Latin-script transliteration ("main keh raha tha...") instead.
#: `<|translate|>` is the switch the model was trained on for this output contract.
#:
#: `language` stays pinned all the same (R2). Under `translate` that token names the
#: *source*, so for Hindi audio it is knowingly wrong — accepted, because both tokens
#: still point the output at English, and unpinning it would buy a per-utterance
#: detection pass plus its known flakiness on short clips, which a dictation
#: utterance usually is.
#:
#: The CPU tiers are unchanged by construction, not by luck: `base.en` / `small.en`
#: are English-only, and faster-whisper's Tokenizer emits no task token at all for a
#: non-multilingual model (the `multilingual=False` branch sets it to None) — the
#: option is ignored there, not an error.
#:
#: Unmeasured: `<|en|><|translate|>` on *English* audio is rare in Whisper's training
#: mix (translate pairs were non-English -> English). Nothing observed wrong yet; if
#: GPU English accuracy ever looks off, `scripts/accent_bench.py` with this reverted
#: to "transcribe" is the first experiment to run.
TASK = "translate"


#: **The send word is never biased toward. This is a safety rule, not a tuning choice.**
#:
#: `hotwords` is not a scoring hint. faster-whisper encodes it into the
#: `<|startofprev|>` prompt slot (`transcribe.py:get_prompt`) — the same context
#: `condition_on_previous_text=False` above exists to keep empty, and the one Whisper
#: parrots out of when the audio is short or unsure. Putting the trigger there does not
#: teach the decoder a word; it hands it a word to guess with.
#:
#: Measured on EdAcc with "boom"/"enter boom" as the bias against no bias at all:
#:
#:   - `small.en`, 300 conversational clips: the send word appears in text nobody said
#:     4 times against 0. Pooled WER moves -0.007, which is inside the run-to-run noise
#:     of the temperature fallback and points the other way on two of five groups.
#:   - `small.en`, 280 **short** clips, which is what a trigger actually looks like: 26
#:     against 0, WER 0.534 -> 0.624, and **6 decode to exactly "boom"** — a
#:     whole-utterance match, which is a Send. "MM HMM", "UM", "YEAH THAT'S COOL",
#:     "MM HMM TRUE", "I THINK THAT WAS WHAT HAPPEND".
#:   - `large-v3-turbo`, the same 280: **the stronger model is no safer**. 14 against 0,
#:     WER 0.458 -> 0.501, and the same **6 false sends** — "UM", "TOODLES", "OF
#:     AZKABAN", "I DON'T KNOW", "TWO MONTHS", "NO NO NO NO". Model quality is not the
#:     variable; a prompt on a low-information utterance is.
#:   - `large-v3-turbo`, 300 conversational clips: **the bias helps here**, and not by a
#:     little — 0.179 -> 0.157 (0.157-0.158 across runs), same sign on all five
#:     groups, 1 invented and 0 false
#:     sends. That is a real effect and it is not an argument for this: it is an
#:     argument that *some* prompt suits long conversational audio, and the send word
#:     was never the reason. Worth a neutral-prompt experiment; not worth six sends.
#:
#: Six filler sounds in 280 pasting a draft into a terminal and pressing Enter is not a
#: word-error rate, it is the irreversible action this grammar is built to make rare.
#: A gain on long utterances cannot buy it, because the two do not trade: the utterances
#: that gain are the ones that could never have fired a Send anyway.
#: The whole-utterance rule was doing its job; the bias was manufacturing whole
#: utterances for it to match. `Session._note_near_miss` is the half of that change that
#: costs nothing and stays: it reads phonetic similarity off text the decoder produced
#: on its own, and it only ever speaks.
#:
#: A first attempt gated the bias to utterances short enough to *be* a trigger, on the
#: reasoning that a long one can never fire a Send. That is true and it is backwards:
#: short is where the prompt dominates, so the gate kept the bias exactly where all six
#: false sends were. Recorded because the reasoning is tempting and the numbers are the
#: only thing that catches it.


#: The CUDA runtime libraries CTranslate2 reaches for, dependencies first.
#:
#: These ship as pip wheels (`nvidia-cublas-cu12`, `nvidia-cudnn-cu12`) that drop their
#: DLLs under `site-packages/nvidia/*/bin`, and nothing on Windows puts that directory on
#: the loader path. `os.add_dll_directory` is *not* enough on its own either: it steers
#: resolution for a Python extension's own imports, and CTranslate2 asks for cuBLAS with
#: a plain runtime `LoadLibrary` long after import, which searches PATH and the modules
#: already in the process. So the directory goes on PATH and the libraries are loaded by
#: absolute path up front — after which the later lookup finds them by name.
_CUDA_LIBS = ("cublasLt64_12.dll", "cublas64_12.dll", "cudnn_ops64_9.dll")

#: Resolved once and remembered, because probing costs a DLL load and the answer cannot
#: change inside a session. None means "not asked yet".
_cuda_ok: bool | None = None

#: Which of `cuda_ready`'s three checks said no, in the words the startup line says out
#: loud. Set beside `_cuda_ok`, and empty whenever the GPU is actually in use.
_cuda_why = ""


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


_cuda_lock = threading.Lock()


def cuda_ready() -> bool:
    """`_cuda_probe`, once, however many threads ask.

    The startup line and the preload both resolve the device now, on threads of their
    own, and the probe mutates process state (`PATH`, the DLL directories) — serialised
    so the second asker waits for the first's answer rather than probing beside it.
    """
    with _cuda_lock:
        return _cuda_probe()


def _cuda_probe() -> bool:
    """True when a decode can actually run on this machine's GPU.

    Three things have to line up and only the first is visible from `nvidia-smi`: a
    device has to exist, CTranslate2 has to see it, and the CUDA runtime has to be
    loadable. The third is the one that fails on Windows, and it fails *late* — the
    model builds happily on `cuda` and then the first encode raises `Library
    cublas64_12.dll is not found`. Checking the libraries here rather than trusting the
    device count is what turns that into a fallback instead of a broken session.
    """
    global _cuda_ok, _cuda_why
    if _cuda_ok is not None:
        return _cuda_ok
    _cuda_ok = False
    # Each stage names itself on the way in and the next one overwrites it, so whichever
    # stage a failure stops at is the one still holding the reason — including the
    # `except` below, which cannot see how far it got.
    _cuda_why = "CUDA could not be probed"
    if sys.platform == "darwin":
        # Not "no NVIDIA device": that reads as something missing from this machine, and a
        # Mac is not missing anything - CTranslate2, which runs Whisper, has no Metal
        # backend, so Whisper is a CPU engine here by construction. The GPU on a Mac is
        # Parakeet's (`parakeet.gpu_backend`, Metal), and the line says where to find it.
        _cuda_why = ("Whisper runs on the CPU on a Mac (CTranslate2 has no Metal backend); "
                     "Parakeet's GPU build uses the Mac's GPU")
        return _cuda_ok
    try:
        import ctypes

        import ctranslate2

        if ctranslate2.get_cuda_device_count() < 1:
            _cuda_why = "no NVIDIA device"
            return _cuda_ok
        if sys.platform == "win32":
            dirs = _wheel_dll_dirs()
            for d in dirs:
                os.add_dll_directory(d)
            if dirs:
                os.environ["PATH"] = os.pathsep.join(
                    dirs + [os.environ.get("PATH", "")])
            _cuda_why = ('GPU found, CUDA runtime not installed: '
                         'uv pip install -e ".[cuda]"')
            for name in _CUDA_LIBS:
                ctypes.CDLL(name)  # by name: PATH, then what is already loaded
        _cuda_ok = True
        _cuda_why = ""
    except Exception:
        # Any of it missing means CPU, and CPU is a working configuration rather than a
        # degraded one — this is a speed and accuracy ceiling, not a dependency.
        _cuda_ok = False
    return _cuda_ok


def cuda_reason() -> str:
    """Why the GPU is not in use, or "" when it is.

    Split out because the two failures want different things from whoever reads the
    line. A machine with no NVIDIA card has nothing to do about it; a machine with one
    is a single install away from the strongest model driving both tiers. The startup
    line said "no usable CUDA device found" for both, and the first owner to read that
    with a GTX 1070 in the machine reasonably concluded the message was simply wrong —
    it was not, but "device" is the word it puts the weight on and the device was never
    the problem.

    ASCII, like every other startup line: `say()` documents why a redirected stdout on a
    legacy code page cannot encode anything else.
    """
    cuda_ready()
    return _cuda_why


def resolve_device(device: str = DEVICE) -> str:
    """"auto" becomes "cuda" or "cpu"; anything else is taken literally.

    `cuda_ready()` is called for an explicit "cuda" too, and discarded. It is not only a
    question — it is where the runtime libraries get put on the loader path, and asking
    for the GPU by name has to work at least as well as being given it by default. This
    was a real defect first: `--decode-device cuda` skipped the probe and every decode
    died on `cublas64_12.dll is not found` while `auto` on the same machine was fine.
    """
    if device == "cuda":
        cuda_ready()
        return "cuda"
    if device != "auto":
        return device
    return "cuda" if cuda_ready() else "cpu"


def default_models(device: str) -> tuple[str, str]:
    """(partial, final) for a resolved device.

    Kept as a function rather than two more constants because the answer is not two
    independent choices — the partial tier is chosen *for* the final it precedes, and a
    reader who changes one half of that should have to see the other. See
    `CUDA_PARTIAL_MODEL` for why the GPU no longer runs one model twice.
    """
    if device == "cuda":
        return CUDA_PARTIAL_MODEL, CUDA_MODEL
    return PARTIAL_MODEL, FINAL_MODEL


def decode_options(final: bool, hotwords: str | None = None) -> dict:
    """The decode parameters, in one place.

    Exported because the benchmarks in scripts/ decode with them too; a bench that
    quietly drifts from the app measures a build nobody runs.
    """
    if hotwords:
        return {**decode_options(final), "hotwords": hotwords}
    return {
        "language": "en",  # R2: never spend compute on language detection
        "task": TASK,  # English out regardless of language in — see TASK above
        "beam_size": FINAL_BEAM if final else PARTIAL_BEAM,
        "temperature": FINAL_TEMPERATURES if final else PARTIAL_TEMPERATURES,
        "vad_filter": False,  # SpeechGate already decided this is speech
        # Critical for R8: with context carry-over, a long session can fall into
        # repetition loops where the model echoes earlier text forever.
        "condition_on_previous_text": False,
        "no_speech_threshold": NO_SPEECH_THRESHOLD,
        "log_prob_threshold": LOG_PROB_THRESHOLD,
    }


#: What each rejection reason means to a person. For a surface that can only speak,
#: and for anyone who has to read the note on the classic panel.
#:
#: The filter's own words are for the filter. `unconfident` names a token probability
#: nobody outside this module has an opinion about, and `empty` does not say what was
#: wrong — the *text* was not empty, the words were the model's own invention, which is
#: the one thing worth saying plainly. Read aloud, "empty" sounds like a bug report
#: about the microphone.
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


class WhisperTranscriber:
    """faster-whisper on CPU, int8, in two tiers.

    A fast model for partials and a stronger one for finals — see PARTIAL_MODEL and
    FINAL_MODEL for the measurements that forced the split. Pin both to one name
    (`WhisperTranscriber("base.en", "base.en")`) to benchmark a single tier.

    Loading is lazy *per tier*, so importing this module (and therefore starting the
    UI) pays nothing, and a session that only ever shows partials never loads the
    finals model at all.
    """

    #: Which engine this is, as `Session.engine`, the profile and the Models page name it.
    engine = "whisper"

    def __init__(
        self,
        partial_model: str | None = None,
        final_model: str | None = None,
        compute_type: str = "int8",
        lexicon: Lexicon | None = None,
        baseline: float | None = None,
        device: str = DEVICE,
    ) -> None:
        #: P8: this speaker's own clean-speech `avg_logprob`, from calibration. None
        #: keeps the shipped absolute bar. See clean.confidence_floor.
        self.baseline = baseline
        #: None means "whatever this device should run" — resolved with the device, not
        #: here, because picking it needs to know whether there is a GPU and asking that
        #: loads DLLs. An explicit name is always honoured, on either device.
        self._asked = {False: partial_model, True: final_model}
        self._names_cache: dict[bool, str] | None = None
        #: The user's own words, biasing both tiers (P4). Re-read when the file
        #: changes, so a name added mid-session lands on the next utterance.
        self.lexicon = lexicon if lexicon is not None else Lexicon()
        self._compute_type = compute_type
        #: Resolved lazily rather than here, so constructing a Transcriber still costs
        #: nothing — `cuda_ready()` loads DLLs, and the UI builds one of these at start.
        self._device = device
        self._resolved: str | None = None
        self._models: dict[bool, object | None] = {False: None, True: None}
        #: The name each loaded model was built from. Kept beside the model rather than
        #: re-read from `names`, because `swap` can change `names` while a decode is
        #: running on the model built under the old one — and the hallucination guard
        #: has to be judged by the model that actually produced the segments.
        self._built: dict[bool, str] = {False: "", True: ""}
        # Guards the model dict and the drop log — both touched from the decode
        # thread and the UI thread. Never held across a model build.
        self._lock = threading.Lock()
        # Two threads can race to load: the background preload started by
        # Session.start() and the decode worker calling text() lazily. Without a lock
        # both build a model and one is thrown away, so each tier gets its own.
        self._locks = {False: threading.Lock(), True: threading.Lock()}
        #: Which tiers are being built right now. A first decode of a tier is a model
        #: load and not a slow decode, and those are a second apart in cost — so the UI
        #: has to be able to say which one the user is waiting on rather than showing
        #: the same indicator for both.
        self._loading: set[bool] = set()
        #: Recent rejections, newest last. Written on the decode thread and drained on
        #: the UI thread, so it is a deque with a maxlen rather than a growing list.
        self._drops: deque[Drop] = deque(maxlen=DROP_HISTORY)
        #: Worst avg_logprob of the last decode's kept segments. Drained
        #: by take_confidence(); see there for why it is not a mean.
        self._confidence: float | None = None
        self._decode: dict | None = None

    def take_decode(self) -> dict | None:
        """Expose accepted speech before cleanup to the same consumer as Parakeet."""
        with self._lock:
            decode, self._decode = self._decode, None
        return decode

    def take_drops(self) -> list[Drop]:
        """Return and clear the recorded rejections.

        Draining rather than indexing, for the reason PROGRESS.md records about the
        soak test: a bounded deque stops growing once saturated, so "everything since
        last time" computed from a length silently returns nothing forever.
        """
        with self._lock:
            out = list(self._drops)
            self._drops.clear()
            return out

    def load(self, final: bool | None = None, *, local_files_only: bool = False) -> None:
        """Load one tier, or both when called with no argument.

        `Session.start()` preloads both on a background thread. The order matters:
        partials are what the user waits on, and the finals model is the bigger
        download, so the fast tier is ready first even on a cold first run.
        """
        tiers = (False, True) if final is None else (final,)
        for tier in tiers:
            # One lock *per tier*, held across the build. Per tier, so that preloading
            # the finals model does not block a partial that only needs the fast one;
            # held across the build, because without that the preload thread and the
            # decode worker each construct a model and one is thrown away.
            with self._locks[tier]:
                if self._models[tier] is not None:
                    continue
                from faster_whisper import WhisperModel

                with self._lock:
                    self._loading.add(tier)
                try:
                    name = self.names[tier]
                    try:
                        # `revision` pins a catalog name to its commit; a path or
                        # an unpinned repo id gets None, which is faster-whisper's own
                        # default. Already-cached snapshots of that commit load offline.
                        model = WhisperModel(
                            name, device=self.device,
                            compute_type=self._compute_type,
                            revision=whisper_revision(name),
                            local_files_only=local_files_only,
                        )
                    except Exception:
                        # A GPU that will not build a model is a GPU this session does
                        # not have. Demote once, for every tier, rather than retrying
                        # per load — and never fail the session over it, because CPU is
                        # a working configuration.
                        if self.device == "cpu":
                            raise
                        self._resolved = "cpu"
                        # The names go with the device: the GPU tier is a model this CPU
                        # cannot decode inside any budget, so falling back to it would
                        # trade a broken session for an unusable one.
                        self._names_cache = None
                        name = self.names[tier]
                        model = WhisperModel(
                            name, device="cpu",
                            compute_type=self._compute_type,
                            revision=whisper_revision(name),
                            local_files_only=local_files_only,
                        )
                    with self._lock:
                        self._models[tier] = model
                        self._built[tier] = name
                finally:
                    # Cleared after the model is published, not before, so there is no
                    # frame in which a tier is neither loading nor loaded and the UI
                    # reports the wait as an ordinary decode.
                    with self._lock:
                        self._loading.discard(tier)

    def warmup(self) -> None:
        """Run one throwaway decode through every loaded tier.

        `load()` builds the model and nothing else, and the first real decode then pays
        for everything the build deferred — CTranslate2's kernel selection, cuDNN's
        autotuning on the GPU, the mel filter bank — inside the user's first sentence.
        One second of digital silence through each tier moves that cost to the preload
        thread, where nobody is waiting on it.

        Straight to `model.transcribe`, deliberately not through `text()`: silence is
        exactly what the hallucination guard rejects, and rejections it recorded here
        would surface as notes about words nobody said. Best-effort — a failure here is
        a slower first decode, not a broken session — and a tier that is not loaded is
        skipped rather than built, because building is `load()`'s job and its lock.
        """
        with self._lock:
            tiers = [(tier, m) for tier, m in self._models.items() if m is not None]
        silence = np.zeros(SAMPLE_RATE, dtype=np.float32)
        for tier, model in tiers:
            try:
                segments, _info = model.transcribe(silence, **decode_options(tier))
                for _segment in segments:
                    pass
            except Exception:
                pass

    def take_confidence(self) -> float | None:
        """The worst `avg_logprob` among the segments the last decode kept.

        Worst, not mean: an utterance the model was sure about for four words and lost
        on the fifth is exactly the case the guardrail exists for, and a mean would
        hide it. None when the decode produced nothing, or when the model reported no
        score — callers must treat that as "unknown", never as "confident".

        Drained like `take_drops()`, because a stale reading is worse than no reading:
        it would let one confident utterance vouch for the next one.
        """
        with self._lock:
            out, self._confidence = self._confidence, None
        return out

    def unload(self) -> None:
        """Release both models after a long idle period (R8)."""
        with self._lock:
            self._models = {False: None, True: None}

    def installed_replacement(self, partial: str | None, final: str | None,
                              device: str | None) -> "WhisperTranscriber":
        """Prepare both tiers offline while this transcriber keeps decoding."""
        candidate = WhisperTranscriber(partial, final, self._compute_type, self.lexicon,
                                       self.baseline, device or self._device)
        if candidate._device == self._device:
            candidate._resolved = self.device
        initial_device = candidate.device
        if initial_device == self.device:
            with self._lock:
                for tier in (False, True):
                    if candidate.names[tier] == self._built[tier]:
                        candidate._models[tier] = self._models[tier]
                        candidate._built[tier] = self._built[tier]
        for tier in (False, True):
            candidate.load(tier, local_files_only=True)
            if candidate.device != initial_device:
                # This tier fell back to CPU. The other may still hold a GPU model.
                candidate._models[not tier] = None
                candidate.load(not tier, local_files_only=True)
                break
        candidate.warmup()
        return candidate

    def swap(self, partial_model: str | None, final_model: str | None,
             device: str | None = None) -> bool:
        """Change what the tiers load, mid-session. True if anything will load differently.

        Flow Home's Models page is the caller (through `Session.set_models`), and the
        change is live rather than promised for the next launch: a tier whose model
        changed is dropped, and the next `load()` — which the session starts at once —
        builds the new one. A tier whose name did not change keeps the model it has, so
        choosing a new final model does not also reload the partial one.

        `device` of None keeps the device as asked at launch; "auto", "cuda" or "cpu"
        re-resolve it, which drops both tiers because a model is built for one device.

        **Blocks while a tier is being built**, on purpose: both tier locks are taken
        first, so a swap can never land in the middle of a build and be undone by the
        old model being published after it. On a first run that build can be a
        three-gigabyte download, which is why this is never called on the UI thread.
        """
        with self._locks[False], self._locks[True]:
            before = self.names, self.device
            self._asked = {False: partial_model or None, True: final_model or None}
            if device is not None and device != self._device:
                self._device = device
                self._resolved = None
            self._names_cache = None
            after = self.names, self.device
            with self._lock:
                for tier in (False, True):
                    if before[1] != after[1] or before[0][int(tier)] != after[0][int(tier)]:
                        self._models[tier] = None
                        self._built[tier] = ""
            return before != after

    def _model(self, final: bool) -> tuple[object, str]:
        """The loaded model for a tier and the name it was built from, loading it if needed.

        A loop rather than one `load()`, because `swap` may drop the model in the moment
        between `load()` returning and the model being read — `load()` holds its tier
        lock only while building. The next pass builds the model the swap asked for, and
        a load that fails raises out of here as it always has.
        """
        while True:
            self.load(final)
            with self._lock:
                model, name = self._models[final], self._built[final]
            if model is not None:
                return model, name

    @property
    def loaded(self) -> bool:
        """True once *any* tier is resident — this is what the idle-unload check reads,
        and it must fire while either model is still holding memory."""
        with self._lock:
            return any(m is not None for m in self._models.values())

    @property
    def loading(self) -> bool:
        """True while a tier is being built, so the UI can name that wait.

        Measured at roughly a second per tier on a warm cache, and the whole download on
        a cold one. Both are indistinguishable from a slow decode without this, which is
        why the first utterance of a session used to look like the app had hung.
        """
        with self._lock:
            return bool(self._loading)

    @property
    def device(self) -> str:
        """"cuda" or "cpu", decided once and then fixed for the session.

        Named rather than assumed, because the startup diagnostic has to be able to say
        which one the user got: the difference is a 3.7 s final decode against ~0.3 s,
        and somebody whose GPU silently did not engage deserves to see that rather than
        wonder why it feels the same.
        """
        if self._resolved is None:
            self._resolved = resolve_device(self._device)
        return self._resolved

    @property
    def asked(self) -> tuple[str | None, str | None]:
        """(partial, final) as chosen — a name, or None for "what the device should run".

        Not `names`, which answers what will actually load: Flow Home has to show
        "automatic" as a choice somebody made, and a resolved name cannot say that.
        """
        return self._asked[False], self._asked[True]

    @property
    def names(self) -> tuple[str, str]:
        """(partial, final) model names, for startup diagnostics.

        Resolving these resolves the device, since what a tier should be depends on it.
        """
        if self._names_cache is None:
            partial, final = default_models(self.device)
            self._names_cache = {
                False: self._asked[False] or partial,
                True: self._asked[True] or final,
            }
        return self._names_cache[False], self._names_cache[True]

    def _standing_bias(self) -> str | None:
        """The lexicon, and only ever the lexicon.

        The send words used to ride in front of this on every final decode. They do not
        any more, and the block above `decode_options` is the measurement that took them
        out — six of 280 short clips decoded to exactly "boom" and would have sent the
        draft. What the user has taught Flow is different in kind: those are words they
        actually say, the file they live in prices the bias in its own comments, and
        adding one is a thing they chose.
        """
        return as_hotwords(self.lexicon.terms()[:MAX_TERMS])

    #: Read by `DecodeWorker`: this transcriber honours `cancelled` below, so a partial
    #: that a final has overtaken can be abandoned between segments rather than run to
    #: the end while the final waits behind it.
    cancellable = True

    def text(
        self, audio: np.ndarray, *, final: bool = False, hotwords: str = "",
        cancelled=None,
    ) -> str:
        """Transcribe `audio`. `cancelled`, when given, is asked between segments.

        faster-whisper decodes lazily — the generator runs the encoder on its first
        step and one decoder pass per segment after that — so a partial the worker no
        longer wants can stop at the next segment boundary. Whatever was decoded is
        returned as "" and never shown: the caller has already decided the final is
        the text that matters.
        """
        with self._lock:
            self._decode = None
        if audio.size == 0:
            return ""
        # Only the tier being used: a partial must never wait on the finals model.
        model, built = self._model(final)
        # A caller-supplied bias wins over the standing lexicon rather than joining
        # it: a rescue decode is aimed at one utterance, and the lexicon measurement
        # says a longer prompt full of terms that are not being said costs accuracy.
        bias = hotwords or self._standing_bias()
        segments, _ = model.transcribe(audio, **decode_options(final, bias))
        trusts_ns = reports_no_speech(built or self.names[final])
        kept = []
        worst: float | None = None
        for s in segments:
            if cancelled is not None and cancelled():
                with self._lock:
                    self._confidence = None
                return ""
            # Drop segments the model invented rather than heard, and record every one
            # with the evidence used (P2). See flow/clean.py for the measurements
            # behind the thresholds.
            ns = getattr(s, "no_speech_prob", None)
            # A model that cannot report this must not be read as reporting *zero*:
            # `invented_reason` gates on it first, so a false 0.000 does not soften the
            # hallucination filter, it removes it. See `reports_no_speech`.
            if not trusts_ns:
                ns = None
            lp = getattr(s, "avg_logprob", None)
            reason = invented_reason(s.text, ns, lp, self.baseline)
            if reason is not None:
                with self._lock:
                    self._drops.append(Drop(s.text, reason, ns, lp, final))
                continue
            kept.append(s.text.strip())
            if lp is not None:
                worst = lp if worst is None else min(worst, lp)
        with self._lock:
            self._confidence = worst
        # Corrections last, and on the joined text: the router, the undo stack and the
        # paste all read what this returns, so a name the user has declared has to be
        # right by here or it is wrong everywhere. After `normalise`, so a declared
        # phrase matches tidied words rather than decoder markers and double spaces.
        heard = " ".join(kept)
        corrected = self.lexicon.apply(clean_speech(heard))
        if corrected:
            with self._lock:
                self._decode = {"heard": heard, "corrected": corrected, "word_scores": []}
        return corrected
