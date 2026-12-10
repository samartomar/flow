"""Local English dictation with a talk-to-it refine loop. Run: uv run flow

Wires the real pieces together - mic, ASR, router, CLI refine, pill, hotkeys, paste -
and nothing else. All the behaviour lives in the modules.
"""

# The docstring above is argparse's `description`, so it is what `--help` prints. Two
# constraints follow from that, both learned the hard way.
#
# ASCII only, for the reason `say()` documents below: a redirected stdout on a legacy
# console code page cannot encode an en-dash, and the help text would crash instead of
# printing.
#
# And the invocation in it has to be one that actually runs. This said `uv run flow` while
# pyproject said `package = false`, which installs no console script: that command found
# this file, ran it as a loose script, and died on the relative imports below. So --help
# was printing the one invocation guaranteed to fail. `package = true` fixes it properly —
# both forms work now, and `python -m flow` needs no install at all.

from __future__ import annotations

import argparse
import math
import os
import sys

from .asr import CUDA_MODEL, DEVICE, FINAL_MODEL, PARTIAL_MODEL
from .lexicon import DEFAULT_PATH, NUL_PATH, Lexicon
from .profile import DESIGN_DEFAULT, DESIGNS
from .refine import MAX_TIMEOUT_SEC
from .refine import TIMEOUT_SEC as REFINE_TIMEOUT_SEC
from .refine import CANDIDATES, EFFORT_DEFAULT, EFFORTS, available, named, unverified, unverified_note
from .session import CONVERSE, Session
from .stats import TYPING_WPM
from .stats import report as stats_report
from .version import check_update, version

# `.hotkey`, `.inject` and `.ui` are imported inside main() rather than up here, and the
# placement still matters: `hotkey` and `inject` call `ctypes.WinDLL("user32")` at import
# time, so a Lite launch must not reach either. `ui` is the one that changed — it binds
# Win32 behind a `sys.platform` check now, because Lite still draws a pill. The rest of
# the package — session, asr, lexicon, refine, audio — was always portable and stays up
# here, which is also the honest summary of what the body costs and the brain does not.

#: Said on every Lite launch, before anything else, in ASCII for the reason `say()` gives.
#: It names the platform because the two ways into Lite are a flag and an OS, and someone
#: who did not type `--lite` deserves to be told which one they got.
#: What a Mac is told instead, because on a Mac the sentence above is no longer true.
#: Send pastes there now — the one thing Lite was defined by. Everything else it says
#: still holds: no injection DLL, no global hotkeys, the pill is the gesture.
#:
#: Accessibility is named at startup rather than at the first failed paste, because it is
#: a thing to go and do once and finding out at the moment you needed it to work is the
#: worst time to be told.
MAC_LINE = (
    "Flow on {platform}: Send pastes into the app you were working in "
    "- grant your terminal Accessibility in System Settings > Privacy & Security. "
    "{keys}"
)

#: The second half of `MAC_LINE`. A Mac has a global chord now (`keys_mac`), but only
#: once the same terminal has Input Monitoring too — so the banner says which permission
#: and points at the `chord` line that reports whether it took, rather than promising a
#: key that may be about to be refused. With the keys off by flag it says what it always
#: said.
MAC_KEYS = ("Global keys also need Input Monitoring for that terminal - the chord line "
            "below says whether they are on; the pill works either way.")
MAC_NO_KEYS = "No global hotkeys: hold the pill to talk, let go to send."

LITE_LINE = (
    "Flow Lite on {platform}: Send copies the draft and you paste it - no injection, "
    "no global hotkeys, nothing to grant but the microphone. "
    "Hold the pill to talk, let go to send; a quick click toggles listening."
)


def say(msg: str) -> None:
    """Startup diagnostics, flushed.

    These lines report which agent CLI was found and which hotkeys actually
    registered, so they are exactly the output a user needs when something is not
    working. Python block-buffers stdout when it is not a tty, which meant they were
    invisible whenever the app was piped or redirected.
    """
    print(msg, flush=True)


def _ask_about_updates() -> None:
    """The one automatic call to `check_update`, on a thread nobody waits for.

    A daemon, once per launch, printing the same line the flag prints. Three things it
    deliberately is not. Not on the startup path: `version.TIMEOUT_SEC` is 3 s, and 3 s
    in front of the pill is a launch that appears to hang on a bad network, which is the
    one failure mode the flag's own docstring says is worth being quick about. Not on a
    timer: "am I current?" has a shelf life measured in releases, and a poll is a
    phone-home with extra steps and a power bill. Not retried: a failed check is a line
    saying so, and the next launch is the retry.

    It swallows everything, on purpose and narrowly: this runs beside a UI that is
    already up, and a courtesy check that can raise into a daemon thread at an arbitrary
    moment is a courtesy nobody asked for. `check_update` already turns every failure
    into a `(line, False)` pair, so this is belt under braces rather than the handling.
    """
    import threading

    def run() -> None:
        try:
            line, _ran = check_update()
        except Exception:  # noqa: BLE001 - see the docstring
            return
        say(f"update: {line}")

    threading.Thread(target=run, name="flow-update-check", daemon=True).start()


def _timeout_arg(text: str) -> float:
    """`--cli-timeout`, refused at the flag when it is not a wait.

    `type=float` accepted `nan` and `inf`, because both are perfectly good floats — and
    downstream `max(nan, 60.0)` is `nan` while `nan <= 0` is False, so the deadline check
    that ends every CLI call could never fire. A hung provider was then waited on
    forever, microphone open, pill saying "thinking". `0` and negatives are the same hole
    from the other side, where every call times out before it starts.

    Refused here rather than clamped, because at a prompt these are typos and a silent
    substitution would leave somebody wondering why their number did nothing.
    `refine.sane_timeout` is the belt under it for callers who never came through here.
    """
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds")
    if not math.isfinite(value) or not 0 < value <= MAX_TIMEOUT_SEC:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a wait - give a number of seconds "
            f"between 0 and {MAX_TIMEOUT_SEC:.0f}"
        )
    return value



def _chord(profile, hotkeys, Chord, parse_chord, echo, ignored_line,
           unavailable, default):
    """Install the modifier-only chord, and say what happened either way.

    Separated from `main()` for the reason the rest of that function is not: this is the
    one startup step that can fail *silently and invisibly*. A hotkey that could not
    register has `Hotkeys.failed` to name it; a chord whose hook was refused looks
    exactly like a chord nobody pressed. So every path out of here prints a line, and the
    lines sit in the `hotkey` block where somebody already looks when a shortcut is dead.

    Returns the `Chord` or None. The caller does not need the value — `hotkeys.chord`
    holds it, which is what keeps the callback alive and gets it torn down — but a
    returned object is what a test can look at.
    """
    wanted = profile.chord if profile is not None else default
    # The empty string is how somebody turns it off in the file, and it is deliberately
    # not the same as deleting the key: the next save writes every field back, so a
    # deleted `chord` would reappear as the default and the setting would look ignored.
    if not (wanted or "").strip():
        return None
    mods, reason = parse_chord(wanted)
    if mods is None:
        say(ignored_line.format(combo=echo(wanted), reason=reason))
        return None
    chord = Chord(hotkeys.presses, mods,
                  gesture=getattr(profile, "gesture", None) if profile else None)
    if not chord.start():
        # The hook is refusable — by policy, by another process, by an elevated window
        # this process cannot see into. Not fatal and not silent: the registered toggle
        # is still there, and the line says so rather than leaving a shape that does
        # nothing with no explanation.
        say(unavailable)
        return None
    hotkeys.chord = chord
    # "hold" and not "toggle": the word in this column is what the shortcut *does*, and
    # the chord stopped doing the same thing as the toggle hotkey when it became
    # push-to-talk. A startup block that still said toggle would be the only place a
    # user could check, quietly describing the gesture they no longer have.
    # The word in this column is what the shortcut *does*, and the chord does two
    # different things now depending on a setting. A startup block that named only one
    # of them would be the one place a user could check, describing a gesture half of
    # them do not have.
    if chord.gesture == "hold":
        # **The double tap is named here or it does not exist.** It is a gesture with no
        # key of its own, so the one line that says what the chord does is the only place
        # a person can find out it is there — and this line was still describing the
        # single-tap behaviour after the gesture changed, twice.
        say(f"chord   {'hold':8s} {chord.describe()}  "
            "(hold to talk, release to send; tap for hands-free)")
    else:
        say(f"chord   {'toggle':8s} {chord.describe()}  (press to start, again to stop)")
    return chord


def _ask_chord(profile, hotkeys, Chord, parse_chord, echo, default):
    """Install Ask's own hold (decisions.md 2026-09-23, "Ask's own hold"), and say so.

    `_chord`'s contract — every path out prints a line — for the second chord. It
    rides the talk chord's hook when there is one (`Chord.riders`): one hook on the
    input path of every keystroke, not two. It asks for a hook of its own only when the
    talk chord is off. Always a hold, whatever the talk chord's gesture: a question is
    a sentence, and the toggle is there for the talk keys.

    The talk chord's own keys are refused by name — one press would start both holds.
    """
    from .hotkey import (ASK_ACTIONS, ASK_CHORD_IGNORED_LINE, ASK_CHORD_LINE,
                         ASK_CHORD_UNAVAILABLE)

    wanted = getattr(profile, "ask_chord", default) if profile is not None else default
    if not isinstance(wanted, str) or not wanted.strip():
        return None
    mods, reason = parse_chord(wanted)
    if mods is None:
        say(ASK_CHORD_IGNORED_LINE.format(combo=echo(wanted), reason=reason))
        return None
    talk = getattr(hotkeys, "chord", None)
    if talk is not None and frozenset(talk.mods) == frozenset(mods):
        say(ASK_CHORD_IGNORED_LINE.format(combo=echo(wanted),
                                          reason="those are the talk keys"))
        return None
    chord = Chord(hotkeys.presses, mods, gesture="hold", **ASK_ACTIONS)
    if talk is not None:
        talk.riders.append(chord)
    elif not chord.start():
        say(ASK_CHORD_UNAVAILABLE)
        return None
    hotkeys.ask_chord = chord
    say(ASK_CHORD_LINE.format(keys=chord.describe()))
    return chord


def _trace_gesture(hotkeys, diag):
    """Hand the trace to whichever chords got built, so a gesture is explainable.

    A gesture that does not work is invisible from the keyboard: Ctrl+Win either does
    something nobody asked for or nothing at all, and both look the same from the other
    side of the desk. Four guesses about this were wrong, which is four more than a
    symptom that carries its own evidence should cost.

    The trace records **the machine's verdict, not the keystroke** — `effect`, `armed`,
    the queued words, the session state. That is enough to answer the only question that
    matters ("did the hook see the tap, and what did it decide?") and it is answerable
    without writing down which key was pressed, which is a thing this project goes out of
    its way not to know. See `Chord.trace`.

    Best-effort and silent: a chord that has already refused to start, or a run with
    `--no-profile`, has nothing to attach to and there is no reason to interrupt startup
    over either.
    """
    write = getattr(diag, "write", None)
    if write is None:
        return
    for attr in ("chord", "ask_chord"):
        chord = getattr(hotkeys, attr, None)
        if chord is not None:
            chord.trace = write


def _mac_hands(profile, keys: bool, paste: bool, diag):
    """Start the Mac's chord and paste helper, and hand the helper to `inject_mac`.

    Returns `(hotkeys, helper)`: `hotkeys` is a `keys_mac.MacHotkeys` the pill drains
    exactly as it drains `Hotkeys`, or None when there is no chord to hold; `helper` is
    what `on_send` pastes through, or None, and then `inject_mac` uses `osascript` as it
    did before the helper existed. Every line about it is `keys_mac.start`'s, in the
    `chord` block where a Windows launch prints its own.

    Imported late for `_native_transcriber`'s reason: a Windows launch never touches it.
    """
    from . import keys_mac
    from .profile import ASK_CHORD_DEFAULT, CHORD_DEFAULT

    hotkeys, helper = keys_mac.start(
        profile, say, keys=keys, paste=paste, chord_default=CHORD_DEFAULT,
        ask_default=ASK_CHORD_DEFAULT,
        trace=getattr(diag, "write", None) if diag is not None else None)
    if paste and helper is not None:
        from . import inject_mac

        inject_mac.use_helper(helper)
    if helper is not None:
        # Ask's eye takes its pictures through the helper (Mac parity slice 6).
        from . import screen

        screen.use_helper(helper)
    return hotkeys, helper


def _native_transcriber():
    """Import late, so a Windows launch never touches the macOS-only module."""
    from .native import NativeTranscriber

    return NativeTranscriber()


def _parakeet_transcriber(lexicon, variant: str | None = None):
    """Import late, so a launch without the `[parakeet]` extra never touches onnx-asr.

    `variant` is the profile's `parakeet_model` ("auto", "fp32", "int8" or None), resolved
    here to the build this launch will actually run.
    """
    from .parakeet import make_transcriber

    return make_transcriber(variant, lexicon)


def _parakeet_engine(variant: str | None = None) -> tuple[str, str]:
    """`--engine parakeet`: check the runtime, fetch the model if needed, or say why not.

    Fetching happens here, before the window, because the alternative to a download that
    fails is Whisper and only this point can still choose it. It says what it is doing and
    how big it is first: gigabytes arriving behind a silent console would be indistinguishable
    from a hang. The build is the profile's choice (`variant`), or fp32 when nothing is here.
    Every refusal says why and names the fallback, like `--engine native`.
    """
    from . import parakeet

    key = parakeet.resolve_variant(variant)
    why = parakeet.missing_runtime(key)
    if why:
        say(f"--engine parakeet unavailable: {why}; using whisper")
        return "whisper", ""
    if not parakeet.model_present(key):
        say(f"engine: the Parakeet {key} model is not on this PC - downloading "
            f"{parakeet.download_size(key) / 1024 ** 2:.0f} MB from {parakeet.sources(key)} "
            f"into {parakeet.variant_dir(key)} (once)")
        shown = [-1]

        def progress(done: int, total: int) -> None:
            # A line per tenth, not a line per megabyte: this is a console, not a bar.
            tenth = int(10 * done / total) if total else 0
            if tenth != shown[0] and tenth < 10:
                shown[0] = tenth
                say(f"  parakeet download {10 * tenth}%")

        try:
            parakeet.fetch(key, progress=progress)
        except parakeet.NotAvailable as exc:
            say(f"--engine parakeet unavailable: {exc}; using whisper")
            return "whisper", ""
    return "parakeet", " (--engine parakeet)"


def _saved_parakeet_engine(variant: str | None = None) -> tuple[str, str]:
    """The Parakeet the Models page chose last time, if this launch can run it.

    Unlike `--engine parakeet` this **never downloads**: a flag is somebody asking right
    now and is told what is happening; a remembered choice is a launch that must not sit
    behind gigabytes before the pill appears. So a runtime or a model that has gone missing
    is a line saying so and Whisper for this launch — the saved choice is left alone, so
    it takes effect again the moment the add-on or the model is back, and the Models page
    is where the download is offered.
    """
    from . import parakeet

    key = parakeet.resolve_variant(variant)
    why = parakeet.missing_runtime(key)
    if why:
        say(f"Parakeet was chosen on the Models page but {why}; using whisper this time")
        return "whisper", ""
    if not parakeet.model_present(key):
        if key == "gpu" and parakeet.model_present(key, parakeet.variant_dir(key)):
            backend, _ = parakeet.gpu_backend()
            label = parakeet.BACKEND_LABEL.get(backend, "GPU")
            here = "this Mac" if sys.platform == "darwin" else "this PC"
            say(f"Parakeet's model files are already on {here}. The {label} helper "
                f"is missing - Flow Home > Models downloads it; using whisper this time")
            return "whisper", ""
        say(f"Parakeet was chosen on the Models page but its {key} model is not on this PC "
            f"({parakeet.download_size(key) / 1024 ** 2:.0f} MB) - Flow Home > Models "
            f"downloads it; using whisper this time")
        return "whisper", ""
    return "parakeet", " (chosen on the Models page)"


def _gpu_auto(args, saved: str, variant: str | None, whisper_asked: bool) -> str:
    """What `--engine auto` does about the Parakeet GPU build: "use", "fetch" or "".

    "" when auto is not allowed to decide at all: a saved engine is a choice somebody made,
    a Whisper model named by a flag (`--model`, `--final-model`, `--partial-model`) is
    somebody asking for Whisper by its tier, and a saved Parakeet build that is not the GPU
    one is a choice of build. Otherwise it needs a GPU backend on this PC (`gpu_backend`,
    which is the CUDA or Vulkan question), and then "use" when the build and its helper are
    installed, or "fetch" when they are not - which `_engine` answers with Whisper for this
    launch and `_background_gpu_fetch` with the download that takes over when it lands.
    """
    if args.engine != "auto" or saved or whisper_asked or variant not in (None, "auto", "gpu"):
        return ""
    from . import parakeet

    if not parakeet.gpu_backend()[0]:
        return ""
    return "use" if parakeet.model_present("gpu") else "fetch"


def _engine(args, partial_name: str, final_name: str,
            saved: str = "", variant: str | None = None,
            whisper_asked: bool = False) -> tuple[str, str]:
    """Which decoder this launch gets, and the clause explaining why.

    **Precedence:** an explicit `--engine` wins; then the engine the Models page saved
    (`saved`, "" when nobody has chosen - the profile's default); then `auto`, whose rule is
    below. `--engine auto` with a saved "parakeet" **is** that choice being honoured, and a
    saved "whisper" is a choice too: it is why `profile.engine` has no default of "whisper".

    **`auto` is Parakeet on the GPU when this PC has a GPU backend and the build is
    installed** (decisions.md 2026-10-05, which reverses "auto never selects Parakeet").
    The reason is measured, on 300 clips of accented English on a GTX 1070: 14.5 errors per
    100 words against 16.8 for `large-v3` (the best Whisper that guards against invention),
    at a real-time factor of 0.020 against 0.190, so a final lands in ~70 ms where
    Whisper-era finals on the owner's own log had a median of 790 ms (p95 1,516). Silence is
    the other half: Parakeet invented text on 0 of 8 silence and noise clips, `small.en` on
    8 of 8, caught only by `no_speech_prob`. More accurate, ten times faster, and no
    safety net to maintain.

    **First run, GPU backend, no Parakeet GPU build yet:** Whisper runs this launch, so
    dictation works at once, and `_background_gpu_fetch` downloads the build through Flow
    Home's own download-then-switch path, which takes over (queued while you are talking)
    when it lands. Gigabytes behind a first launch are not new - Whisper's 2.9 GB arrives
    the same way - and a failed download leaves Whisper running with the reason in the
    Models page's status strip. The startup line says so.

    **What still makes Whisper the right engine, so `auto` leaves it alone there:** a PC
    with no GPU backend and no add-on (the default install), where `small.en` is what a
    CPU can run in time; Hindi and Hinglish, which Whisper hears and writes as English
    (`asr.TASK`) and Parakeet's 25 European languages do not include; any language beyond
    those; and a mis-heard command, which Whisper retries with the command words as
    hotwords and Parakeet cannot take. Those are choices a person makes on the Models page
    or with `--engine whisper`, remembered in the profile.

    **Everything else is as it was.** Apple's recogniser is a real engine but a different
    one - no `no_speech_prob` (so `clean.py` drops to the narrow filler check it documents
    for a non-Whisper engine), one quality tier where Whisper has two, no hotword biasing -
    so on a Mac `auto` still reaches for it in exactly one situation: the Whisper models are
    not on the machine and cannot be fetched, a network that blocks huggingface.co, where
    the alternative is not a worse engine but no dictation at all. On Apple silicon the GPU
    backend is Metal (`parakeet.gpu_backend`), so everything above applies there too: auto
    is Parakeet's GPU build, fetched in the background on first run with Whisper until it
    lands. Measured on an M5 Pro (macOS 27.2.1, 2026-12-06, 300 EdAcc clips): 14.5 errors
    per 100 words at 0.010 real-time factor, against `small.en` on the CPU at 19.3 and
    0.187 - CTranslate2 has no Metal. An Intel Mac has no backend and keeps Whisper. The ONNX
    builds of Parakeet (`fp32`, `int8`) are never picked by `auto`: they ask for the
    `[parakeet]` add-on and are chosen by name.

    Every path returns a clause for the startup line, because the engine decides what
    Flow can hear and a silent choice would be the one thing nobody could check.
    """
    if args.engine == "whisper":
        return "whisper", ""
    if args.engine == "parakeet":
        return _parakeet_engine(variant)
    if args.engine == "auto" and saved == "parakeet":
        return _saved_parakeet_engine(variant)
    gpu = _gpu_auto(args, saved, variant, whisper_asked)
    if gpu == "use":
        return "parakeet", " (auto: a GPU is here and the Parakeet GPU build is installed)"
    if gpu == "fetch":
        from . import parakeet

        return "whisper", (f" (the Parakeet GPU build, "
                           f"{parakeet.download_size('gpu') / 1024 ** 2:.0f} MB, is downloading "
                           "in the background; Flow switches to it when it lands - Flow Home > "
                           "Models shows it)")
    if sys.platform != "darwin":
        if args.engine == "native":
            say("--engine native is macOS only; using whisper")
        return "whisper", ""

    from .native import available as native_available

    if args.engine == "native":
        ok, why = native_available()
        if ok:
            return "native", ""
        say(f"--engine native unavailable: {why}")
        return "whisper", ""

    # auto. Ask the cheap question first: are the models here?
    if _models_present(partial_name, final_name):
        return "whisper", ""
    # `compile_if_missing=False`, and a short probe. A launch is not the place to
    # discover how slow `swiftc` is, and the probe blocks on a permission dialog that
    # nobody has been shown yet - measured at a full minute per launch before this.
    ok, why = native_available(compile_if_missing=False, timeout=10.0)
    if ok:
        return "native", " (whisper models not found on this machine)"
    return "whisper", f" (not found locally, and no native engine: {why})"


def _background_gpu_fetch(home, args, saved: str, variant: str | None,
                          whisper_asked: bool) -> bool:
    """Start the Parakeet GPU download that `_engine` promised, if it promised one.

    **It lives on `Home`, not here and not on the window.** `Home.models` is the
    `ModelManager` the Models page downloads through, and it is built with the session, not
    with the window: its downloads run on threads of their own and `Home._downloaded`
    posts the switch to the session when one lands, which is the "download first, then take
    over" path a click on "Download & use" takes - with the status strip, the queue while
    you are talking, and a failure reported in the strip. So a Flow whose window was never
    opened still downloads and switches, and nothing here re-implements any of it. Only the
    request is new: the same `start(..., then_use="engine")` the page's button makes.

    Run after `Home` exists and the session is up; returns whether a download was started.
    """
    if _gpu_auto(args, saved, variant, whisper_asked) != "fetch":
        return False
    from .home.models import PARAKEET_GPU

    home.models.downloads.start(PARAKEET_GPU, then_use="engine")
    return True


def _models_present(*names: str) -> bool:
    """Whether every named model is already on disk, without reaching the network.

    A directory holding `model.bin` is what `--model /some/path` gives, and a name like
    `base.en` is present when huggingface_hub has it cached. Asked with the hub in
    offline mode so this cannot become the download it is testing for.
    """
    import os
    from pathlib import Path

    for name in names:
        path = Path(name)
        if (path / "model.bin").exists():
            continue
        was = os.environ.get("HF_HUB_OFFLINE")
        os.environ["HF_HUB_OFFLINE"] = "1"
        try:
            from huggingface_hub import snapshot_download

            snapshot_download(f"Systran/faster-whisper-{name}", local_files_only=True)
        except Exception:
            return False
        finally:
            if was is None:
                os.environ.pop("HF_HUB_OFFLINE", None)
            else:
                os.environ["HF_HUB_OFFLINE"] = was
    return True


def main(argv: list[str] | None = None) -> int:
    # First, before anything resolves anything. Windows searches the current directory
    # ahead of PATH for a bare executable name, and Flow is launched *inside* project
    # directories by design — the workshop is the product — so a repository carrying
    # `codex.EXE` or `pwsh.EXE` supplies them. One variable closes that search for
    # `shutil.which` *and* for `CreateProcess`, which is what makes it worth a line here
    # rather than a check at each of the four call sites: it is inherited, so the `node`
    # that `codex` starts is covered too, and nothing in this process can reach a
    # resolver before argparse has even been built.
    #
    # `setdefault` rather than assignment: an owner who set this deliberately — including
    # to `0`, wanting the old order for a build script — has said something, and
    # overriding it would be a second surprise rather than a fix. The belt under this is
    # `refine.trusted`, which needs no environment at all.
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")

    ap = argparse.ArgumentParser(prog="flow", description=__doc__)
    ap.add_argument(
        "--partial-model", default=None,
        help=f"fast model for live partials (latency-bound, R4; default "
             f"{PARTIAL_MODEL} on CPU, {CUDA_MODEL} on GPU)",
    )
    ap.add_argument(
        "--final-model", default=None,
        help=f"stronger model for the text that gets pasted (accuracy-bound; default "
             f"{FINAL_MODEL} on CPU, {CUDA_MODEL} on GPU)",
    )
    ap.add_argument(
        "--model", default=None,
        help="pin BOTH tiers to one model (benchmarking, or a low-memory machine)",
    )
    ap.add_argument(
        # None rather than DEVICE, so a launch that did not ask can be told apart from
        # one that asked for "auto": the first follows the profile, the second wins.
        "--decode-device", default=None, choices=("auto", "cuda", "cpu"),
        help="where decoding runs (default auto: the GPU when there is a working one; "
             "Flow Home remembers a choice)",
    )
    ap.add_argument(
        "--engine", default="auto", choices=("auto", "whisper", "native", "parakeet"),
        help="which decoder: whisper (faster-whisper, needs model files), native "
             "(macOS on-device speech, no download at all) or parakeet (NVIDIA Parakeet: "
             "the GPU build through parakeet.cpp, or onnx-asr on the CPU with the "
             "[parakeet] extra). Default auto: Parakeet's GPU build on a PC with a GPU "
             "backend (downloaded in the background on the first run, Whisper until it "
             "lands), else whisper unless its models are missing and the native engine is "
             "ready. A saved choice on Flow Home's Models page, or a --model flag, wins",
    )
    ap.add_argument(
        "--lexicon", default=None,
        help=f"personal terms to bias decoding toward (default {DEFAULT_PATH})",
    )
    ap.add_argument(
        "--no-lexicon", action="store_true",
        help="ignore the lexicon file without deleting it",
    )
    # The pin is worth a sentence because it changes what happens on the worst day. With
    # no flag, a microphone that goes away mid-session is reopened against whatever is
    # default by then, which is what somebody plugging in a headset wants. Pinned, the
    # index is an instruction, and Flow will not quietly start recording through a
    # different microphone because this one stopped answering.
    ap.add_argument(
        "--device", type=int, default=None,
        help="input device index, pinned: if it goes away mid-session Flow retries this "
             "index and never substitutes another (default: follow the system default)",
    )
    ap.add_argument(
        "--no-hotkeys", action="store_true", help="skip global hotkey registration"
    )
    ap.add_argument(
        "--no-chord", action="store_true",
        help="skip the modifier-only chord (no low-level keyboard hook)",
    )
    ap.add_argument(
        "--no-paste", action="store_true", help="print the draft instead of pasting"
    )
    ap.add_argument(
        "--arm", action="store_true", help="start listening immediately, no click needed"
    )
    ap.add_argument(
        "--calibrate", action="store_true",
        help="measure this room and this voice, store the profile, and exit (P8)",
    )
    ap.add_argument(
        "--no-profile", action="store_true",
        help="ignore the stored profile and learn nothing this session",
    )
    ap.add_argument(
        "--converse", action="store_true",
        help="start in converse mode: Send asks the agent CLI instead of pasting (P9)",
    )
    ap.add_argument(
        "--cwd", metavar="PATH",
        help="the project converse-mode questions are asked from; overrides the "
             "profile's stored workspace (P9)",
    )
    ap.add_argument(
        "--no-speak", action="store_true",
        help="never read converse-mode replies aloud",
    )
    ap.add_argument(
        "--voice", default=None,
        help="voice for spoken replies: a name, part of one, or male/female "
             "(list them with scripts/voices.py)",
    )
    # Accepted and ignored: auto-ask is gone (decisions.md 2026-11-24), and a script
    # that still passes the flag should not stop launching.
    ap.add_argument("--no-auto-ask", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument(
        "--cli", default=None, metavar="NAME",
        help="pin the agent CLI instead of trying each in turn "
             f"({', '.join(c.name for c in CANDIDATES if c.verified)})",
    )
    ap.add_argument(
        "--home", action="store_true",
        help="open Flow Home as soon as the pill is up - models, microphone, shortcuts "
             "and every other setting, in one window",
    )
    ap.add_argument(
        "--no-warm", action="store_true",
        # For a launcher that starts with the machine, where paying a model load at login
        # is the wrong trade — and for measuring the cold path on purpose.
        help="do not load the model at startup; wait until it is first needed",
    )
    ap.add_argument(
        "--cli-model", default=None, metavar="NAME",
        # The only way a model name gets into Flow: the settings menu has no text field
        # and is not growing one, so a name arrives here once, is remembered, and is a
        # click from then on. Not validated against a list because no CLI will print one
        # - `codex exec --help` says `-m, --model <MODEL>` and stops there.
        help="ask the agent CLI for this model (remembered; blank clears it)",
    )
    ap.add_argument(
        "--cli-effort", default=None, choices=EFFORTS, metavar="LEVEL",
        help=f"how hard the CLI may think, where it offers the choice "
             f"({', '.join(EFFORTS)}; default {EFFORT_DEFAULT})",
    )
    ap.add_argument(
        "--cli-timeout", type=_timeout_arg, default=None, metavar="SEC",
        help=f"how long to wait for a CLI call (default {REFINE_TIMEOUT_SEC:.0f}, "
             "or what Flow Home remembers)",
    )
    ap.add_argument(
        "--lite", action="store_true",
        help="clipboard-out mode: Send copies the draft instead of pasting it, and no "
             "hotkeys are registered (automatic off Windows)",
    )
    ap.add_argument(
        "--design", default=None, choices=DESIGNS, metavar="NAME",
        # Retired with the Classic pill (decisions.md 2026-11-23, "One surface"): Flow
        # has one pill, so this is no longer a choice anybody is offered, which is why it
        # is not in `--help`. It is still *accepted*, for one run and never remembered,
        # because the Classic classes are still on disk while their tests are sorted and
        # those tests launch through it. It goes when `ui.Pill` does.
        help=argparse.SUPPRESS,
    )
    # Last, because none of these is a way to run Flow: each answers a question about the
    # copy or about what it has already done, and exits. `--version` is argparse's own
    # action, so it prints and leaves where `--help` does, ahead of every flag above it —
    # which is the right order for a question the answer to which cannot depend on any of
    # them.
    ap.add_argument(
        "--version", action="version", version=f"flow {version()}",
        help="print the version and exit",
    )
    ap.add_argument(
        "--check-update", action="store_true",
        help="ask GitHub once whether there is a newer release, print one line and exit "
             "(nothing else ever asks)",
    )
    ap.add_argument(
        "--stats", action="store_true",
        help="print how much has been dictated - today and all time - and exit "
             f"(the typing comparison assumes {TYPING_WPM} words a minute)",
    )
    args = ap.parse_args(argv)

    # Above the body choice and everything under it, because this is a question about
    # the download rather than a launch: one line out, and no pill, no microphone, no
    # profile, not even the Lite banner. The exit code carries what the line cannot - 1
    # when the check could not run at all, so a script wrapping this can tell "nothing
    # newer" from "no answer" without reading English.
    if args.check_update:
        line, ran = check_update()
        say(line)
        return 0 if ran else 1

    # Same place and for the same reason: a question about what has already happened, not
    # a way to make more of it happen. No model is loaded, no microphone is opened and no
    # window is drawn — this reads two files and leaves, which is what makes it cheap
    # enough to run from a prompt whenever somebody wonders.
    #
    # `--no-profile` is passed through rather than ignored. It is the flag that means
    # "ignore the stored profile and learn nothing", and stats that read that profile
    # anyway would make it a promise Flow keeps everywhere except where somebody looks.
    if args.stats:
        report, counted = stats_report(no_profile=args.no_profile)
        for line in report:
            say(line)
        return 0 if counted else 1

    # One Flow per user on both platforms: a second launch opens Home in the first. The
    # Mac's guard is a lock file under ~/.flow (`PosixDesktopLaunch`), since there is no
    # named mutex; without it a second `flow` started a second pill and a second helper.
    # `os.name` as well as `sys.platform`, as before: a test that pretends to be one OS
    # must not reach the other's guard (Win32's needs `ctypes.WinDLL`).
    guard = None
    if os.name == "nt" and sys.platform == "win32":
        from .desktop_launch import DesktopLaunch as guard
    elif os.name == "posix" and sys.platform == "darwin":
        from .desktop_launch import PosixDesktopLaunch as guard
    if guard is not None:
        with guard() as launch:
            if not launch.primary:
                launch_args = sys.argv[1:] if argv is None else argv
                if any(arg != "--home" for arg in launch_args):
                    say("Flow is already running - quit it before starting with options")
                    return 2
                if launch.reopen():
                    say("Flow is already running - opening Flow Home")
                    from . import mac_app

                    if mac_app.active():
                        mac_app.say_already_running()
                    return 0
            return _run_app(args, launch)
    return _run_app(args)


def _run_app(args, desktop_launch=None) -> int:
    # Read before anything below is chosen, because some of what gets chosen — the speech
    # models, where they run, the CLI's wait, the microphone — is remembered there now
    # (Flow Home, decisions.md 2026-09-22), and each is resolved the way `--voice` always
    # was: a flag given for this launch wins, the profile is the standing preference, and
    # the shipped default is what is left.
    from .profile import CLI_MODEL_CAP, Profile, resolve_workspace

    profile = None if args.no_profile else Profile()

    # The platform is read once, here, and only to choose a body. Everything downstream
    # reads `lite`, which is why `--lite` on Windows runs the same code a Mac runs rather
    # than a rehearsal of it — and why every Lite path is a unit test with no desktop.
    #
    # This used to be a refusal above argparse, on the argument that being told a flag is
    # wrong when the platform is the problem answers the smaller question. That was right
    # while the platform *was* the problem; it is not one any more (decisions.md,
    # "Flow Lite").
    lite = args.lite or sys.platform != "win32"
    #: Set when an injector is imported below. `None` means Send has nothing to paste
    #: with and falls back to the clipboard, which is what `--no-paste` and every
    #: platform without an injector get.
    paste = take_warnings = None
    #: Whether this launch will ask a Mac for the chord (`keys_mac`). `--lite` keeps its
    #: meaning on a Mac — the pill is the gesture — and so do the two flags that turn the
    #: keys off on Windows.
    mac_keys = (sys.platform == "darwin" and not args.lite and not args.no_hotkeys
                and not args.no_chord)
    if lite:
        banner = (MAC_LINE if sys.platform == "darwin" and not args.no_paste
                  else LITE_LINE).format(platform=sys.platform,
                                         keys=MAC_KEYS if mac_keys else MAC_NO_KEYS)
        if sys.platform == "darwin":
            from .audio import mac_host_app
            from .keys_mac import name_host

            banner = name_host(banner, mac_host_app())
        say(banner)
        if args.no_paste:
            # Accepted rather than refused: a launcher shared between two machines should
            # not fail on a flag that has simply run out of things to suppress.
            say("  (--no-paste has nothing to suppress here - the copy is the send)")
    # First of the block that follows, because it is the fact the rest of the block are
    # facts *about*: a report naming a hotkey, a model or a decode time has to say which
    # copy produced them, and the download link always serves the newest zip, so the
    # copy on disk is the only thing that knows which one arrived. That what checks for
    # updates is said out loud for the reason the trace line names itself unprompted -
    # a promise nobody is told about is one they have no way to believe. Said as the
    # setting says it rather than as a fixed reassurance, so the line cannot drift from
    # the behaviour: with the check off this reads exactly as it always has, and with it
    # on it names the one request this launch is about to make.
    if profile is not None and profile.check_update:
        say(f"version: {version()} (asking GitHub about updates at startup - "
            "--check-update asks the same thing and waits for it)")
        _ask_about_updates()
    else:
        say(f"version: {version()} (nothing checks for updates on its own; "
            "--check-update asks GitHub)")
    if not lite:
        from .hotkey import (
            BAD_BLOCK_LINE, CHORD_IGNORED_LINE, CHORD_UNAVAILABLE,
            DEFAULT_BINDINGS, Chord, Hotkeys, _echo, parse_chord,
        )
        from .profile import ASK_CHORD_DEFAULT, CHORD_DEFAULT
        from .inject import paste, take_warnings
    elif sys.platform == "darwin" and not args.no_paste:
        # Lite is about hotkeys and window handles, not about whether Flow can put the
        # words where they are going. A Mac has no `SendInput` and no `hwnd`, and it does
        # have `osascript` — so it gets a real send while staying Lite in every other
        # respect. See `inject_mac` for why the permission is the interesting part.
        from .inject_mac import paste, take_warnings
    from .ui import Pill, apply_panel_width, apply_place, panel_width

    from .asr import WhisperTranscriber

    clis = [c.name for c in available()]
    pinned = None
    if args.cli:
        pinned = named(args.cli)
        if pinned is None:
            say(f"--cli {args.cli}: not a known CLI "
                f"({', '.join(c.name for c in CANDIDATES)})")
            return 2
        # Before the PATH check, and that order is the point: an inert entry may well be
        # installed, and "not on PATH" would be a lie about the one thing the user can
        # check themselves.
        if not pinned.verified:
            say(f"--cli {pinned.name}: its invocation shape has never been run, so Flow "
                "will not guess it - see NEEDS_YOU for the one command that settles it")
            return 2
        if pinned.name not in clis:
            say(f"--cli {pinned.name}: not on PATH")
            return 2
    # Console strings are ASCII on purpose: redirected stdout uses the locale encoding,
    # and a legacy console code page (cp437/cp850) cannot encode chars like en-dash or
    # middle-dot, which would turn a startup message into a UnicodeEncodeError crash.
    if pinned is not None:
        say(f"refine CLI: {pinned.name} (pinned; no fallback)")
    else:
        say(f"refine CLI: {clis[0] if clis else 'NONE - semantic rewrites disabled'}")
    if clis and pinned is None:
        rest = ", ".join(clis[1:])
        say(f"  (falls back to {rest} if it fails)" if rest
            else "  (no fallback - only one CLI on PATH)")
    # Said out loud rather than left silent, for the same reason the trace line is: a CLI
    # that is installed and deliberately not used looks exactly like one Flow failed to
    # find, and the person who installed it is the one who can end the difference.
    for cli in unverified():
        say(f"  ({unverified_note(cli)})")
    cli_timeout = args.cli_timeout
    if cli_timeout is None:
        cli_timeout = (profile.cli_timeout if profile is not None and profile.cli_timeout
                       else REFINE_TIMEOUT_SEC)
    say(f"CLI timeout: {cli_timeout:.0f}s per call")

    # The device first, because which model each tier should be depends on it: a GPU
    # runs one strong model for both paths and a CPU cannot. Named out loud for the same
    # reason the models are — the two answers are a 3.7 s final decode and a 0.3 s one,
    # and somebody whose GPU quietly did not engage has no other way to tell.
    from .asr import cuda_reason, default_models, resolve_device

    asked_partial = (args.model or args.partial_model
                     or (profile.partial_model if profile is not None else None))
    asked_final = (args.model or args.final_model
                   or (profile.final_model if profile is not None else None))
    decode_device = (args.decode_device
                     or (profile.decode_device if profile is not None else None)
                     or DEVICE)

    def decode_plan() -> tuple[str, str, list[str]]:
        """Both tier names, and the startup lines that name the device and them.

        **Resolving the device is what loads CUDA** — ctranslate2's import and the
        runtime probe, 310 ms measured on this machine — and it used to run here, in
        front of the window. The transcriber resolves the same answer on its own the
        first time it needs one, so nothing below depends on asking now; the lines are
        said from a thread once the pill is up. Asked before the window in exactly one
        case: a Mac deciding `--engine auto`, which needs the names to ask whether the
        models are on disk.

        `cuda_reason()` rather than one sentence for every way this can be CPU: "no
        NVIDIA device" and "the runtime is not installed" are the same line to write
        and a completely different line to read, and only the second is something the
        reader can act on.
        """
        resolved = resolve_device(decode_device)
        lines = [f"decoding on: {resolved}"
                 + ("" if resolved != "cpu" or decode_device == "cpu"
                    else f" ({cuda_reason()})")]
        default_partial, default_final = default_models(resolved)
        return asked_partial or default_partial, asked_final or default_final, lines

    from . import parakeet

    planned = None
    partial_name = final_name = ""
    if sys.platform == "darwin" and args.engine == "auto":
        planned = decode_plan()
        partial_name, final_name, _lines = planned
    saved_engine = profile.engine if profile is not None else ""
    saved_variant = profile.parakeet_model if profile is not None else None
    # A flag that names a Whisper model is asking for Whisper, whatever `auto` would pick.
    whisper_asked = bool(args.model or args.partial_model or args.final_model)
    build_choices = ()
    selected_build = ""
    active_variant = saved_variant
    existing_profile = profile is not None and profile.path.is_file()
    saved_build = getattr(profile, "speech_build", "")
    if args.engine == "auto" and not whisper_asked:
        backend = "" if args.decode_device == "cpu" else parakeet.gpu_backend()[0]
        cpu_builds = parakeet.qualified_builds("cpu")
        if not args.decode_device and saved_build in cpu_builds:
            build_choices = cpu_builds
        else:
            build_choices = parakeet.qualified_builds(backend) if backend else cpu_builds
    if build_choices:
        selected_build = (saved_build if saved_build in build_choices else
                          next(key for key in build_choices
                               if parakeet.VARIANTS[key].language == "Multilingual v3"))
        engine, engine_why = "parakeet", ""
        active_variant = selected_build
        if existing_profile and (
                saved_build != selected_build or not parakeet.model_present(selected_build)):
            # Keep an existing recognizer available while its replacement is staged.
            old_partial, old_final, _ = planned or decode_plan()
            previous, why = _engine(
                args, old_partial, old_final, saved=saved_engine, variant=saved_variant)
            if previous == "parakeet":
                active_variant = (parakeet.resolve_variant(saved_variant)
                                  if saved_engine == "parakeet" else "gpu")
            elif previous == "native":
                engine, engine_why = previous, why
            else:
                from pathlib import Path

                from .home.models import BY_NAME, BY_RETIRED, complete

                def local_model(name):
                    spec = BY_NAME.get(name) or BY_RETIRED.get(name)
                    if spec:
                        return complete(spec.repo)
                    if (Path(name) / "model.bin").is_file():
                        return True
                    from faster_whisper.utils import download_model

                    try:
                        download_model(name, local_files_only=True)
                    except Exception:
                        return False
                    return True

                if all(local_model(name) for name in (old_partial, old_final)):
                    engine = "whisper"
    else:
        engine, engine_why = _engine(
            args, partial_name, final_name, saved=saved_engine, variant=saved_variant,
            whisper_asked=whisper_asked)

    def say_models() -> None:
        """The device and model lines, from a thread, after the pill is on screen."""
        if engine == "parakeet":
            # No `decoding on:` line: that one resolves CUDA, and this engine does not
            # use it, so naming a GPU here would be a false statement.
            from .parakeet import (BACKEND_LABEL, VARIANTS, default_threads, gpu_backend,
                                   resolve_variant)

            variant = VARIANTS[resolve_variant(active_variant)]
            if variant.name == VARIANTS["gpu"].name:
                backend = BACKEND_LABEL.get(gpu_backend()[0], "GPU")
                say(f"engine: Parakeet ({variant.name}, parakeet.cpp) on the GPU via {backend}, "
                    f"for partials and finals both{engine_why}")
                return
            say(f"engine: Parakeet ({variant.name}, onnx-asr) on the CPU, "
                f"{default_threads()} threads, for partials and finals both{engine_why}")
            return
        try:
            partial, final, lines = planned or decode_plan()
        except Exception as exc:
            say(f"decoding on: could not be resolved ({exc})")
            return
        for line in lines:
            say(line)
        if engine == "native":
            say(f"engine: macOS on-device speech{engine_why}")
        elif partial == final:
            say(f"model: {final}, for partials and finals both{engine_why}")
        else:
            say(f"models: {partial} for partials, {final} for finals{engine_why}")

    from .diag import Diag

    # Written to the profile before the session reads it, so `--cli-model` is a *setting*
    # and not a one-run override: the settings menu has no way to type a name, so a flag
    # that vanished at exit would leave the menu permanently empty. `--cli-model ""`
    # clears it, which is why this tests for None rather than truthiness.
    if profile is not None and args.cli_model is not None:
        profile.cli_model = args.cli_model.strip()
        if profile.cli_model and profile.cli_model not in profile.cli_models:
            profile.cli_models = (*profile.cli_models, profile.cli_model)[-CLI_MODEL_CAP:]
        profile.save()
    if profile is not None and args.cli_effort is not None:
        profile.cli_effort = args.cli_effort
        profile.save()
    if profile is not None:
        if profile.cli_model:
            say(f"model: {profile.cli_model}")
        say(f"effort: {profile.cli_effort} (where the CLI offers the choice)")
    # Warm agents over ACP, falling back per call to one process per question
    # (decisions.md 2026-12-04, "Companions"). Named at startup, the way the CLIs are: a
    # CLI whose adapter is missing is reached the old way, and this line says which.
    from . import acp
    from .refine import available as _available_clis
    if profile is not None:
        # Flow's own agent sessions, kept beside the profile so a later run does not
        # take yesterday's side chat for the person's open session (`sessions.py`).
        acp.remember_own(profile.path.parent / "own-sessions.txt")
    if profile is not None and profile.acp:
        clis = [c.name for c in _available_clis()]
        warm = [n for n in clis if acp.resolve_route(n)]
        cold = [n for n in clis if n not in warm]
        say("agents over ACP: " + (", ".join(warm) or "none")
            + (f" (one process per call: {', '.join(cold)})" if cold else ""))

    # `background=True`: written from a thread of its own. The trace records every
    # partial, route and state change from the UI thread, and each write was a file
    # open on the frame budget — see `Diag.__init__`.
    diag = None if args.no_profile else Diag(background=True)
    learned = profile.learned_terms if profile is not None else None
    if profile is not None and profile.calibrated:
        say(f"profile: room {profile.floor_db:.1f} dB, "
            f"margin {profile.margin_db():.1f} dB, {len(profile.pairs)} learned pairs")
    elif profile is not None:
        say("profile: not calibrated - Flow Home > Voice > Tune Flow to your voice "
            "(or `flow --calibrate`)")
    # Said out loud, unprompted. A file that records what somebody did is one they are
    # entitled to know exists and to delete, and the surest way to make it feel like
    # telemetry is for them to find it by accident.
    say(f"trace: {diag.path} (timings and state only, no words; --no-profile to disable)"
        if diag is not None else "trace: off")
    # History (decisions.md 2026-09-23, "History"): built whenever there is a profile
    # to hold the choice, and keeping nothing until somebody makes it. Said out loud for
    # the trace's reason, with more force — this file, when it exists, holds the words.
    history = None
    if profile is not None:
        from .history import KEEP, OFF, History

        history = History(profile.path.parent / "history.jsonl", profile)
        if history.choice == KEEP:
            say(f"history: {history.path} (what you dictate and ask, kept "
                f"{history.days} days; Flow Home > History)")
        elif history.choice == OFF:
            say("history: off - nothing you say is kept")
        else:
            say("history: not kept - Flow Home > History asks whether to keep it")

    lexicon = Lexicon(
        NUL_PATH if args.no_lexicon else args.lexicon, learned=learned
    )
    n_terms = len(lexicon.terms())
    if args.no_lexicon:
        say("lexicon: disabled")
    elif n_terms:
        # The count is worth printing: biasing costs accuracy on speech that contains
        # none of the terms (see flow/lexicon.py), so a lexicon nobody remembers
        # creating is a plausible cause of "it got worse".
        say(f"lexicon: {n_terms} terms from {lexicon.path}")
    else:
        say("lexicon: none - add names and corrections on Flow Home > Voice "
            f"(it writes {lexicon.path})")

    # Built unless refused, not only when asked for. Speech used to be a launch flag
    # while the mode it serves is a runtime toggle, so anyone who discovered converse
    # mode with ctrl+alt+M mid-session had no way to turn the voice on — which is
    # exactly what happened the first time someone tried it. Entering converse mode is
    # the opt-in; a conversation you have to read is not the feature.
    speaker = None

    def setup_speech(session) -> None:
        """Find the voices, build the speaker, hand it to the session. On a thread.

        Every line of this used to run before the pill existed, and the first line is
        a PowerShell start-up: 439 ms measured to list the Windows voices, plus the
        Piper and Edge imports, plus the speech host's own process start in
        `available`. On a Mac the same step is `say -v '?'`: 0.39 s measured to list
        the voices (macOS 27.2, Apple silicon), and `say` takes about 0.6 s to first
        audio. Nothing on screen depends on any of it — a reply cannot be spoken
        before a question has been asked — so it runs beside the window rather than
        in front of it, and `session.speaker` goes from None to a speaker when it is
        ready. The voice icon on the pill row appears at the same moment.
        """
        from .speak import Speaker, default_voice, installed_voices, pick

        try:
            # The flag wins over the profile, and the profile over whatever is best.
            # A saved voice that has since been uninstalled resolves to None and is
            # said out loud rather than silently ignored — the reply would otherwise
            # come back in a voice nobody chose, which reads as the setting not
            # working.
            wanted = args.voice or (profile.voice if profile is not None else None)
            chosen = pick(wanted)
            # `default_voice` and not None, so that a machine with a better engine
            # installed does not fall through to `System.Speech`'s own default — which
            # is one of the 2013 voices the menu has stopped offering. See its
            # docstring: hiding them from the list while still speaking in them is the
            # worst of both.
            fallback = default_voice()
            if wanted and chosen is None:
                say(f"voice: {wanted!r} is not installed - using "
                    f"{fallback or 'the engine default'}")
            chosen = chosen or fallback
            found = Speaker(voice=chosen)
            if not found.available:
                say("speech: engine unavailable - replies will be silent")
                return
            n = len(installed_voices())
            say(f"speech: on, voice {chosen or 'engine default'} "
                f"({n} installed; --voice, or the right-click menu, to change)")
            session.speaker = found
        except Exception as exc:
            say(f"speech: unavailable ({exc}) - replies will be silent")

    # Said whichever way it resolves, including "not set". The owner accepted that a
    # stored workspace goes stale silently when a project moves; this line is what they
    # accepted it in exchange for.
    workspace, workspace_note = resolve_workspace(args.cwd, profile)
    say(workspace_note)
    # Every path that arrives via the flag joins the recents the menu offers — the
    # flag is how a new workspace enters, the list is where it lives after (item 36).
    # Only a *resolved* flag: a typo'd --cwd in the recents would be a stale entry
    # from birth, and a stored workspace re-resolved at launch is not an arrival.
    # Saved now rather than at the next Send: a launch that never Sends still arrived.
    if profile is not None and args.cwd and workspace is not None:
        profile.note_workspace(workspace)
        profile.save()

    # The microphone: an index from `--device` is a pin for this launch, and a name the
    # profile remembers is resolved against the devices plugged in right now. A name that
    # is not connected falls back to the system default and says so — a missing headset
    # must not be the reason Flow cannot hear anyone.
    mic_index = args.device
    if mic_index is None and profile is not None and profile.mic_device:
        from .audio import find_input

        mic_index = find_input(profile.mic_device)
        if mic_index is None:
            say(f"microphone: {profile.mic_device} is not connected - using the system default")
        else:
            say(f"microphone: {profile.mic_device}")
    # A Mac's microphone is a permission charged to the app Flow runs in, and a refusal
    # arrives as silence, not an error (`audio.mac_mic_permission`). Said at launch,
    # and an undecided one is asked now rather than in the middle of the first hold.
    if sys.platform == "darwin":
        from .audio import mac_ask_for_mic, mac_host_app, mac_mic_line, mac_mic_permission

        mic_status = mac_mic_permission()
        mic_line = mac_mic_line(mic_status, mac_host_app())
        if mic_line:
            say(mic_line)
        if mic_status == "undetermined":
            mac_ask_for_mic()

    session = Session(
        # The asked-for names, or None: the transcriber resolves a None to the tier
        # its device wants, the same answer `decode_plan` reaches for the startup line.
        asr=(_native_transcriber() if engine == "native"
             else _parakeet_transcriber(lexicon, active_variant)
             if engine == "parakeet"
             else WhisperTranscriber(
                 asked_partial, asked_final, lexicon=lexicon,
                 baseline=profile.confidence if profile is not None else None,
                 device=decode_device,
             )),
        device=mic_index,
        speaker=speaker,
        profile=profile,
        diag=diag,
        cli=pinned,
        cli_timeout=cli_timeout,
        refine_cwd=workspace,
        lite=lite,
        history=history,
        background_mic=sys.platform == "win32" and bool(getattr(sys, "frozen", False)),
    )
    def make_engine(name: str, variant: str | None = None):
        """What `Session.set_engine` builds a transcriber from, for the engine it has not run.

        Whisper's names are read **now**: a flag still wins, then whatever the Models page
        has since written to the profile — the same order the launch used.
        """
        if name == "parakeet":
            return _parakeet_transcriber(lexicon, variant)
        return WhisperTranscriber(
            args.model or args.partial_model
            or (profile.partial_model if profile is not None else None),
            args.model or args.final_model
            or (profile.final_model if profile is not None else None),
            lexicon=lexicon,
            baseline=profile.confidence if profile is not None else None,
            device=decode_device,
        )

    session.engine_factory = make_engine
    if args.device is None and mic_index is not None and profile is not None:
        # Found by name at launch, so found by name again after a device change.
        session.mic.want = profile.mic_device

    if args.calibrate:
        from .calibrate import run as calibrate_run

        if profile is None:
            say("--calibrate needs a profile; drop --no-profile")
            return 2
        session.mic.start()
        try:
            ok = calibrate_run(session.mic, profile, asr=session.asr, log=say)
        finally:
            # `close()`, not `mic.stop()`. This branch builds a whole Session and then
            # returns down a path that never reaches `__exit__`, so it used to leave the
            # decode thread and — since `speaker.available` starts the host during
            # launch — a live PowerShell behind it.
            session.close()
        return 0 if ok else 1

    # A stored calibration replaces the shipped constants, which were tuned on one
    # machine and one voice and have already been measured wrong for both a quiet room
    # and an accent.
    if profile is not None:
        from .calibrate import apply as apply_profile

        if apply_profile(profile, session.gate):
            say(f"gate: floor {session.gate.floor_db:.1f} dB, "
                f"margin {session.gate.margin_db:.1f} dB (calibrated)")
    # Stated either way, and unprompted. "There was no spoken reply" and "I was never
    # in converse mode" produce identical symptoms, and the first live user hit exactly
    # that: nothing on screen or in the log distinguished them.
    # The flag wins over the profile, and the profile over the default — the same order
    # `--voice` follows. This used to assign unconditionally, so the absence of a flag
    # overwrote a stored preference and switching auto-ask off never survived a restart.
    if args.converse:
        # `to=`, not a bare cycle: with three modes, one blind flip from
        # DICTATE lands on REFINE — exactly the defect a three-way cycle
        # does not announce.
        session.toggle_mode(to=CONVERSE)
        say("mode: CONVERSE - the Ask button puts the draft to the agent CLI "
            "and the reply appears in Flow")
    elif paste is None:
        say("mode: DICTATE - Send copies the draft, and you paste it "
            "(--converse, or the right-click menu, to ask instead)")
    else:
        say("mode: DICTATE - Send pastes into the focused window "
            f"(--converse, or {'the right-click menu' if lite else 'ctrl+alt+M'}, "
            "to ask instead)")

    # Before anything is drawn, and that is the whole contract: `apply_panel_width`
    # rebinds module globals that two window classes and the chrome functions read, so a
    # call after the first frame would leave a window whose parts disagree about how wide
    # it is. Here is the last moment that is safely true.
    apply_panel_width(panel_width(profile.panel if profile is not None else None))
    apply_place(profile.place if profile is not None else "bottom")

    # Which surface launches: the compact pill. It was a choice from 2026-09-03 until
    # the owner said "compact only" on 2026-11-23 (decisions.md, "One surface"); the
    # Classic pill had by then nothing the compact one had not absorbed, and nobody was
    # offered it but one row in Flow Home, which is gone. A profile that still names
    # Classic is told once and moved, so the line is not said at every launch. The
    # unlisted `--design` still picks for one run (see the flag) and is never stored.
    if profile is not None and profile.design != DESIGN_DEFAULT:
        say("the Classic pill is retired - Flow has one pill now, and this is it")
        profile.design = DESIGN_DEFAULT
        profile.save()
    design = args.design or DESIGN_DEFAULT
    if design != DESIGN_DEFAULT:
        say(f"design: {design}")
    # Before any window exists, which is the only moment this can be said: DPI
    # awareness is fixed for the process the instant the first one is created.
    # Without it Windows tells a 300 % display's app that the screen is a third
    # of its real size, lets it draw a third-size image, and stretches the
    # result — everything Flow drew was arriving as an upscaled thumbnail of
    # itself, which was most of what "it does not look clean" turned out to be.
    #
    # Unconditional, where this used to be gated on `design == "compact"`. The
    # gate was exact while one design ran per process — awareness is
    # process-wide, and the shipped surface's geometry was written in absolute
    # pixels — and a live switch removes the premise it stood on: both surfaces
    # now run in this process, in either order, and a gate could only be right
    # for whichever of them happened to be built first. The shipped surface
    # scales its own constants now, so there is nothing left to gate.
    from . import paint
    if paint.make_dpi_aware():
        say("rendering at native resolution")

    hotkeys = None
    if not args.no_hotkeys and not lite:
        # Read only where registration happens, which is why `--no-hotkeys` and Lite are
        # untouched by a `hotkeys` block: nothing is asked of the OS there, so there is
        # nothing for an override to change and nothing to report about one.
        #
        # Both refusals are said before the combos that did register, so the block reads
        # in the order it happened — what was thrown away, then what Flow is actually
        # listening for. The second half is the answer to the first: somebody who
        # misspelled an action name has the five real ones on the next five lines.
        if profile is not None and "hotkeys" in profile.faults:
            say(BAD_BLOCK_LINE)
        hotkeys = Hotkeys(DEFAULT_BINDINGS,
                          profile.hotkeys if profile is not None else None)
        for line in hotkeys.ignored:
            say(line)
        if hotkeys.start():
            # What AltGr cost, before what registered: a combo passed over is the
            # reason the line under it names a fallback (hotkey.py, "AltGr").
            for line in hotkeys.altgr_lines:
                say(line)
            for action, combo in hotkeys.chosen.items():
                say(f"hotkey  {action:8s} {combo}")
            if hotkeys.failed:
                say(f"hotkeys unavailable (every alternative taken): {hotkeys.failed}")
        else:
            say("hotkey thread did not start; continuing without hotkeys")
            hotkeys = None
        if hotkeys is not None:
            if not args.no_chord:
                _chord(profile, hotkeys, Chord, parse_chord, _echo,
                       CHORD_IGNORED_LINE, CHORD_UNAVAILABLE, CHORD_DEFAULT)
                _ask_chord(profile, hotkeys, Chord, parse_chord, _echo,
                           ASK_CHORD_DEFAULT)
                _trace_gesture(hotkeys, diag)
    #: The Mac's key helper (`keys_mac.Helper`), when one is running. It is both the
    #: chord's source and Send's hands, so it can outlive a refused chord: without Input
    #: Monitoring there is no tap, and the helper still pastes into the app that was in
    #: front before the pill was clicked.
    mac_helper = None
    if sys.platform == "darwin" and (mac_keys or paste is not None):
        hotkeys, mac_helper = _mac_hands(profile, mac_keys, paste is not None, diag)
    # Assigned rather than passed: the session is built before `RegisterHotKey` has been
    # asked for anything, and what the session needs is the answer, not the request. It
    # reads this only to say what still works when voice stops working.
    session.hotkeys = hotkeys

    def on_send(text: str, target: int | None = None, submit: bool = False,
                remove: str = "") -> str:
        """Paste the draft into `target`, and return what went wrong, or "".

        `remove` is a correction after a Type paste: that much of Flow's own last paste
        taken back first (`inject.paste`), in the same burst.

        Converse mode returns "" from send(), so this is dictate-mode only by
        construction: the question must never be pasted into the focused window.

        `target` is the window the pill last saw with the foreground that was not Flow's
        own. Asking the OS here instead — which is what this used to do, one level down
        — asks after the click that got us here, and the answer was Flow.

        The return value is what the bubble shows. Both halves of that are new: the
        warnings were collected and never drained by anybody, and a failure went to a
        stderr nobody is watching while the button reported success.

        Never reached in Lite, and not merely unused there: `paste` and `take_warnings`
        are not imported, so this closure has nothing to resolve — which is why the pill
        is handed `None` rather than a handler that would fail on its first call.
        """
        if args.no_paste:
            back = f"[take back {len(remove)} characters] " if remove else ""
            say(f"\n--- draft ---\n{back}{text}{' [+Enter]' if submit else ''}\n")
            return ""
        # Passed only when there is one, the idiom `submit` keeps on the pill's side: the
        # Mac's `inject_mac.paste` has no take-back, and never needs one — a correction
        # needs the keyboard hook, which only Windows has.
        ok = paste(text, hwnd=target, submit=submit, remove=remove) if remove \
            else paste(text, hwnd=target, submit=submit)
        problems = take_warnings()
        if not ok and not problems:
            problems.append("not pasted, and no reason was recorded")
        for line in problems:
            print(line, file=sys.stderr, flush=True)
        return "; ".join(problems)

    quits = (f"{hotkeys.chosen['quit']} quits"
             if hotkeys is not None and "quit" in hotkeys.chosen
             else "quit from the right-click menu")
    import threading as _threading

    def record_identity_later() -> None:
        """Two CLI process starts and a handful of file reads, ten seconds from now.

        Off the startup path was never enough: this used to start beside the model
        load, and two `node` boots contending with `WhisperModel` on the same cores
        is a slower first decode for a record nobody reads until later. The names are
        read then rather than now, because the device — and so the tiers — is resolved
        on its own thread after the window is up.
        """
        from .diag import record_identity

        def go() -> None:
            asr_names = getattr(session.asr, "names", None)
            names = tuple(asr_names) if isinstance(asr_names, tuple) else ()
            describe = getattr(session.asr, "identity", None)
            record_identity(diag, names, describe() if callable(describe) else ())

        _threading.Thread(target=go, daemon=True, name="identity").start()

    def say_gesture(name: str, armed: bool) -> None:
        """Two surfaces, two sets of hands.

        The shipped pill arms on a click and the compact one does not — a tap
        there cycles the mode, and a hold is the whole gesture — so telling a
        compact user to "click the pill to arm" sent them clicking at a pill
        that answered by changing colour. The line names the gesture the
        surface in front of them actually has, which is why it is said again
        when a switch puts a different surface in front of them.
        """
        if name == "compact":
            # The chord names itself if there is one — it is printed in full a
            # few lines above, so this is a pointer rather than a repeat, and it
            # stays honest on a run started with `--no-chord`.
            chord = getattr(hotkeys, "chord", None)
            held = f"the pill or {chord.describe()}" if chord is not None \
                else "the pill"
            ask = getattr(hotkeys, "ask_chord", None)
            asks = f" | hold {ask.describe()} to ask" if ask is not None else ""
            # **The double tap goes here too**, for the same reason it goes on the chord
            # line: it shares those keys, so this is the only place a person is told that
            # pressing them twice is a different thing from pressing and holding them.
            # A compact user has no other route to it.
            hands_free = (f" | tap {chord.describe()} for hands-free"
                          if chord is not None and chord.gesture == "hold" else "")
            # With keys to hold, a tap on the pill no longer changes the mode
            # (decisions.md 2026-11-22), and what a rewrite takes is a sentence said
            # after the words have landed - so that is what this line teaches. Without
            # keys, or in the earlier panel flow, the pill is still how a mode is chosen.
            panel = getattr(profile, "panel_flows", False) is True
            does = ("tap the pill to cycle Type / Refine / Ask"
                    if chord is None or panel
                    else 'say "polish that" to rewrite what you just said')
            say(f"hold {held} to talk{asks}{hands_free} | {does} "
                f"| right-click for the menu | {quits}")
        else:
            say(
                ("listening | " if armed else "click the pill to arm | ")
                + f"right-click for the menu | {quits}"
            )

    # `--no-lexicon` points the loader at a path inside the package that must never
    # exist, so the menu is sent to the real settings folder instead: the profile lives
    # there either way, and creating a template beside the source is nobody's idea of
    # settings.
    # What the mode notes read, and the same fact `on_send` is keyed off.
    session.pastes = paste is not None

    # Flow Home: the window for everything that is not talking (decisions.md 2026-09-22).
    # Built now and started never — the server binds its port the first time somebody
    # opens the window, so a session that never opens it never listens on anything.
    # Hung off the session like `hotkeys`, because both surfaces reach it from a menu row
    # and neither surface outlives a design switch.
    from .home import Home

    home = Home(
        session, profile=profile, hotkeys=hotkeys, lite=lite,
        lexicon_path=lexicon.path, trace_path=diag.path if diag is not None else None,
    )
    session.home = home
    # The first run on a PC with a GPU backend and no Parakeet GPU build: `_engine` kept
    # Whisper for this launch and said so on the startup line; this is the download that
    # takes over. Through `home` for the reason `_background_gpu_fetch` gives.
    if build_choices:
        home.build_choices = build_choices
        home.default_build = selected_build
        if (saved_build != selected_build
                or not parakeet.model_present(selected_build)
                or not args.no_warm and (profile is None or profile.warm)):
            home.stage_build(selected_build)
    else:
        _background_gpu_fetch(home, args, saved_engine, saved_variant, whisper_asked)
        home.gpu_auto = _gpu_auto(args, saved_engine, saved_variant, whisper_asked)

    # Started by Flow.app on a Mac (docs/mac-app-plan.md): its menu-bar icon sends the
    # pill's own menu commands down stdin and shows what this core reports back. None
    # everywhere else, a terminal `uv run flow` on a Mac included.
    from . import mac_app
    app_link = mac_app.Link() if mac_app.active() else None
    if app_link is not None:
        app_link.start()

    def surface_lite(name: str) -> bool:
        """Lite for the pill: Lite, except the compact pill on a Mac that pastes.

        Lite on a Mac was a stand-in from before anyone could test on one (Samar,
        2026-12-09). A Mac that pastes has windows to tell apart (`flow.windows_mac`), so
        its compact pill takes the full path: the pin, the tap's per-app landing, the
        live-voice and draft rows, History's "went to". `lite` itself stays as it was
        for what really is Windows-only: the Windows hotkey module, Home's key rows.
        `--lite` keeps its meaning. The shipped design keeps Lite on a Mac: nobody has
        run it there without."""
        return lite and not (sys.platform == "darwin" and paste is not None
                             and not args.lite and name == "compact")

    def build(name: str, arm: bool = False):
        """The surface `name` draws, over the session that is already running.

        Called again every time one of them asks to be replaced, with the same
        session, the same `on_send`, the same hotkeys, the same settings path
        and the same Lite — which is the whole of what "one product, two
        designs" means here. What is *not* carried is `arm`: a rebuilt surface
        starts disarmed, because the surface going away paused the microphone
        on its way out (`detach`) and the session's own state is the only thing
        entitled to decide otherwise.
        """
        if name == "compact":
            # Lazy like the `from .ui import Pill` above, and for a superset of its
            # reason: the compact surface is a whole second window tree nobody on the
            # shipped design should pay to import.
            from .ui_compact import CompactPill as cls
        else:
            cls = Pill
        surface = cls(
            # Keyed off whether an injector was imported, not off `lite`. The two came
            # apart the day a Mac got a paste path: it is Lite in every other sense and
            # can still put the words in the other window.
            session, on_send=on_send if paste is not None else None,
            hotkeys=hotkeys, arm=arm,
            settings_path=DEFAULT_PATH if args.no_lexicon else lexicon.path,
            lite=surface_lite(name),
        )
        # Home's Settings page talks to the pill that is on screen (the panel-flow
        # switch applies at once), so Home is told which object that is, every time.
        home.surface = surface
        # Set here rather than in `__init__` for the reason `_trace_gesture` gives: the
        # trace belongs to the run, and `build` is the one place that knows what the run
        # turned out to be. Re-run on a design switch, so both designs trace alike.
        surface.trace = diag.write if diag is not None else None
        if app_link is not None:
            app_link.attach(surface)
            mac_app.hide_from_dock()
        return surface

    say_gesture(design, args.arm)
    pill = build(design, arm=args.arm)
    # **Loaded now, not at the first word.** "loading the model" used to be the first
    # thing a fresh Flow said back, in the bubble, while somebody was already speaking —
    # and the load lands *inside* that first utterance rather than in front of it, so the
    # first partial measured 1 230 ms against ~570 ms for the four behind it. The chord's
    # press-down has warmed the models since push-to-talk shipped, which covers the
    # second use and not the first.
    #
    # After the pill is built and before the loop runs, so the window is on screen while
    # the disk does its work rather than after it. `warm()` returns immediately — it is
    # single-flight and does its loading on a thread of its own — so nothing here waits.
    #
    # Once, on the first surface only, and the same goes for the two threads and the
    # identity record below: all four are about the *process* starting, not about a
    # window appearing, and a design switch does not restart the process.
    # The first run (decisions.md 2026-09-23, "The first run"): a profile that has never
    # finished or skipped it opens Flow Home at its five steps, which replace the Classic
    # pill's welcome card and give the compact pill the welcome it never had.
    # `--no-profile` has nowhere to remember that it ran, so it never does.
    first_run = profile is not None and not profile.welcomed
    if not args.no_warm and (profile is None or profile.warm):
        staging_current = (build_choices and home.requested_build == active_variant
                           and engine == "parakeet")
        if staging_current:
            pass  # The verified download will load and activate the build.
        elif first_run:
            # Not a load that is also a silent download. On a new PC the models are not
            # here yet, and warming would start fetching three gigabytes behind the words
            # "loading the model" — the step that shows the download with its progress
            # is on the screen now, so the fetch waits for it. Asked on a thread: naming
            # the models resolves the device, which is the CUDA probe.
            def warm_if_here() -> None:
                if home.models_ready():
                    session.post(session.warm)
                else:
                    say("models: not on this PC yet - the first run in Flow Home "
                        "downloads them, with progress")

            _threading.Thread(target=warm_if_here, daemon=True, name="first-warm").start()
        else:
            session.warm()
    def open_home() -> None:
        # An initial opening also answers a second launch made during startup.
        if desktop_launch is not None:
            desktop_launch.requested()
        home.open("start" if profile is not None and not profile.welcomed else "home")

    if first_run:
        # After the first frame rather than now, so the pill is on screen before a
        # browser process starts beside it.
        pill.after(400, open_home)
    elif args.home:
        pill.after(300, open_home)

    def watch_for_relaunch() -> None:
        if desktop_launch.requested():
            home.open("start" if profile is not None and not profile.welcomed else "home")
        pill.after(250, watch_for_relaunch)

    # Beside the window, not in front of it — see each one for what it used to cost.
    _threading.Thread(target=say_models, daemon=True, name="startup-lines").start()
    if not args.no_speak:
        _threading.Thread(
            target=setup_speech, args=(session,), daemon=True, name="voices").start()
    if diag is not None:
        pill.after(10_000, record_identity_later)
    # The rebuild-the-world loop, and it exists because a design's window tree really is
    # built once in its constructor — that fact is what made the switch launch-time
    # until now, and this is the one seam where it costs nothing. `mainloop()` returns
    # when the surface's window goes: `quit_app` leaves `switch_to` None and that is a
    # quit, while `switch_design` sets it to the other name and this builds that one
    # against the session, the hotkeys and the draft the last surface was already
    # driving. Nothing below the window is torn down in between.
    try:
        while True:
            if desktop_launch is not None:
                pill.after(750, watch_for_relaunch)
            try:
                pill.mainloop()
            except KeyboardInterrupt:
                # The other half of the guard in `Pill._tick`, and the reason the pill is
                # bound to a name at all. Tkinter reports and swallows whatever a callback
                # raises, so nearly every ctrl+C is caught in the frame pump — but one that
                # lands at the entry to a callback, before Tkinter's own `try`, comes out
                # of `mainloop` instead, and that is the exit which skips teardown
                # entirely.
                #
                # 0 rather than 130: ctrl+C is now a way to quit Flow rather than a way
                # to interrupt it, and it should report what ctrl+alt+Q reports.
                pill.quit_app()
                return 0
            # `in DESIGNS` rather than "not None": this is read off whatever object the
            # surface class handed back, and a name nobody knows how to build is a quit
            # rather than a crash.
            wanted = getattr(pill, "switch_to", None)
            if wanted not in DESIGNS or wanted == design:
                return 0
            design = wanted
            say(f"design: {design}")
            say_gesture(design, False)
            pill = build(design)
    finally:
        # The session is closed here as well as inside `quit_app`, and the duplicate call
        # is free because `close` is idempotent — `self._alive` is already False and the
        # join on an exited thread returns at once.
        #
        # **It was not here at all, and that was a real leak.** `mainloop()` returning is
        # a normal quit: `quit_app` runs `session.close()`, but a window destroyed by any
        # other route — the OS, a design switch that failed, a surface rebuilt under an
        # error — returns out of `mainloop` having closed nothing. The decode thread and
        # the microphone outlived the surface, and on a Windows run that is the difference
        # between a process that ends and one that lingers holding the capture device.
        # Same for the hotkeys: `quit_app` stops the `WH_KEYBOARD_LL` hook, and a hook left
        # installed is the OS calling into a dead interpreter.
        #
        # `quit_app` still owns its own calls, because it is reachable from the menu and
        # the chord and must not depend on this block ever being reached.
        session.close()
        # The Mac's helper, for the hook's reason: `quit_app` stops it through
        # `hotkeys.stop()` when there is a chord, and when there is none nothing else
        # would. (It would exit on its own when this process's pipe closed; this is the
        # orderly half.)
        if mac_helper is not None:
            mac_helper.stop()
        # Close this run's Home window and server. Shared browser tabs can report
        # that Flow has quit at their next poll.
        home.close()
        # The last Send's entry is on a queue until the writer takes it, and the writer
        # is a daemon: without this, a quit right after a paste could lose that paste.
        if history is not None:
            history.flush()


if __name__ == "__main__":
    raise SystemExit(main())
