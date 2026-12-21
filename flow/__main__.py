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
from pathlib import Path
import sys

from .lexicon import DEFAULT_PATH, NUL_PATH, Lexicon
from .profile import DESIGN_DEFAULT, DESIGNS
from .refine import MAX_TIMEOUT_SEC
from .refine import TIMEOUT_SEC as REFINE_TIMEOUT_SEC
from .refine import CANDIDATES, EFFORT_DEFAULT, EFFORTS, available, named, unverified, unverified_note
from .stats import TYPING_WPM
from .version import check_update, version

# Deferred past `--help` / `--version` / `--check-update` / `--stats` and secondary
# launches so they do not pull in `.session`, `numpy`, or `sounddevice`; kept at module
# scope so `mock.patch.object(mod, "Session")` continues to work.
Session = None


class _VersionAction(argparse.Action):
    """Resolve `version()` only when `--version` is invoked, avoiding metadata scan otherwise."""

    def __init__(self, option_strings, dest=argparse.SUPPRESS,
                 default=argparse.SUPPRESS, help=None):
        super().__init__(option_strings=option_strings, dest=dest,
                         default=default, nargs=0, help=help)

    def __call__(self, parser, namespace, values, option_string=None):
        print(f"flow {version()}")
        parser.exit()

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


def _acquire_launch_guard():
    """Return the platform single-instance context manager, or None if unavailable."""
    guard = None
    if os.name == "nt" and sys.platform == "win32":
        from .desktop_launch import DesktopLaunch as guard
    elif os.name == "posix" and (sys.platform == "darwin" or sys.platform.startswith("linux")):
        from .desktop_launch import PosixDesktopLaunch as guard
    if guard is None:
        return None
    try:
        return guard()
    except OSError:
        return None
def _ask_about_updates() -> None:
    """The one automatic call to `check_update`, on a thread nobody waits for.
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
    from .recorder import BUTTONS

    if wanted in BUTTONS:
        from .buttons import button_hold

        gesture = getattr(profile, "gesture", None) if profile else None
        chord = button_hold(hotkeys.presses, wanted, gesture=gesture)
        chord.start()
        hotkeys.button_hook.listeners.append(chord)
        hotkeys.chord = chord
        if chord.gesture == "hold":
            say(f"chord   {'hold':8s} {chord.describe()}  (hold to talk, release to send)")
        else:
            say(f"chord   {'toggle':8s} {chord.describe()}  (press to start, again to stop)")
        return chord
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
    from .recorder import BUTTONS

    if wanted in BUTTONS:
        from .buttons import button_hold

        chord = button_hold(hotkeys.presses, wanted, ask=True)
        chord.start()
        hotkeys.button_hook.listeners.append(chord)
        hotkeys.ask_chord = chord
        say(ASK_CHORD_LINE.format(keys=chord.describe()))
        return chord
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
    if isinstance(talk, Chord):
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

    Import late so Windows never imports the Mac helper.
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
        "--lexicon", default=None,
        help=f"Dictionary corrections to apply after decoding (default {DEFAULT_PATH})",
    )
    ap.add_argument(
        "--no-lexicon", action="store_true",
        help="ignore the lexicon file without deleting it",
    )
    ap.add_argument(
        "--no-dev-vocab", action="store_true",
        help="disable contextual developer vocabulary corrections for this launch",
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
        "--version", action=_VersionAction,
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
        from .stats import report as stats_report

        report, counted = stats_report(no_profile=args.no_profile)
        for line in report:
            say(line)
        return 0 if counted else 1

    if args.calibrate and args.no_profile:
        say("--calibrate needs a profile; drop --no-profile")
        return 2

    launch_ctx = _acquire_launch_guard()
    if launch_ctx is not None:
        with launch_ctx as launch:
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


def _make_surface_builder(
    *, session, args, on_send, paste, hotkeys, lexicon, lite, home, diag,
    app_link, mac_app, Pill,
):
    def surface_lite(name: str) -> bool:
        """Lite for the pill: Lite, except the compact pill on a Mac that pastes."""
        return lite and not (sys.platform == "darwin" and paste is not None
                             and not args.lite and name == "compact")

    def build(name: str, arm: bool = False):
        """The surface `name` draws, over the session that is already running."""
        if name == "compact":
            from .ui_compact import CompactPill as cls
        else:
            cls = Pill
        surface = cls(
            session, on_send=on_send if paste is not None else None,
            hotkeys=hotkeys, arm=arm,
            settings_path=DEFAULT_PATH if args.no_lexicon else lexicon.path,
            lite=surface_lite(name),
        )
        home.surface = surface
        surface.trace = diag.write if diag is not None else None
        if type(surface) is cls and hasattr(surface, "deliver_to"):
            from .flow_notes import NoteStore
            from .flow_window import FlowWindow, PillLanding, attach_tk

            flow_window = getattr(session, "flow_window", None)
            if flow_window is None:
                flow_window = FlowWindow(session, NoteStore(), PillLanding(surface))
                session.flow_window = flow_window
            else:
                flow_window.landing = PillLanding(surface)
            if sys.platform in ("darwin", "win32"):
                from .ask_live import AskLive
                if (previous := vars(session).get("ask_live")) is not None:
                    previous.stop()
                session.ask_live = AskLive(session, flow_window)
            attach_tk(flow_window, surface)
            home.flow_window = flow_window
            flow_window.native_notes = app_link is not None and sys.platform == "darwin"
        if app_link is not None:
            app_link.attach(surface)
            mac_app.hide_from_dock()
        if sys.platform == "win32" and name == "compact":
            from . import tray

            tray.bind(surface)
        return surface

    return build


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

    clis = [c.name for c in available()]
    available_clis = list(clis)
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
        if pinned.manual_only:
            from .refine import selectable

            clis = [c.name for c in selectable()]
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

    from . import parakeet

    saved_build = getattr(profile, "speech_build", "")
    initial_build = (
        saved_build if saved_build in parakeet.VARIANTS
        else parakeet.preferred_build(True, cpu=True)
    )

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
    if profile is not None:
        # Flow's own agent sessions, kept beside the profile so a later run does not
        # take yesterday's side chat for the person's open session (`sessions.py`).
        acp.remember_own(profile.path.parent / "own-sessions.txt")
    if profile is not None and profile.acp:
        warm = [n for n in available_clis if acp.resolve_route(n)]
        cold = [n for n in available_clis if n not in warm]
        say("agents over ACP: " + (", ".join(warm) or "none")
            + (f" (one process per call: {', '.join(cold)})" if cold else ""))

    diag = None
    history = None
    session = None
    home = None
    mac_helper = None
    hotkeys = None
    startup_thread = None
    relaunch_timer = None
    relaunch_pill = None

    def cancel_relaunch_watch() -> None:
        nonlocal relaunch_timer, relaunch_pill
        if relaunch_timer is not None and relaunch_pill is not None:
            cancel = getattr(relaunch_pill, "after_cancel", None)
            if callable(cancel):
                try:
                    cancel(relaunch_timer)
                except Exception:
                    pass
        relaunch_timer = None
        relaunch_pill = None

    try:
        # `background=True`: written from a thread of its own. The trace records every
        # partial, route and state change from the UI thread, and each write was a file
        # open on the frame budget — see `Diag.__init__`.
        diag = None if args.no_profile else Diag(background=True)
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

        lexicon = Lexicon(NUL_PATH if args.no_lexicon else args.lexicon)
        if args.no_lexicon:
            say("lexicon: disabled")
        else:
            say(f"lexicon: {len(lexicon.pairs())} corrections from {lexicon.path}")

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

        session_cls = Session
        if session_cls is None:
            from .session import Session as session_cls
        from .session import CONVERSE

        dev_vocab = False if args.no_dev_vocab else (profile.dev_vocab if profile is not None else True)
        session = session_cls(
            asr=parakeet.make_transcriber(initial_build, lexicon, dev_vocab=dev_vocab),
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
        if args.cli_model is not None:
            session.cli_model = args.cli_model.strip()
        if args.cli_effort is not None:
            session.cli_effort = args.cli_effort

        def make_engine(name: str, variant: str | None = None):
            if name != "parakeet":
                raise ValueError("unknown speech engine")
            enabled = False if args.no_dev_vocab else (profile.dev_vocab if profile is not None else True)
            return parakeet.make_transcriber(variant, lexicon, dev_vocab=enabled)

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
            ok = calibrate_run(session.mic, profile, asr=session.asr, log=say)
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
            from .shortcuts import with_style_keys

            hotkeys = Hotkeys(with_style_keys(
                DEFAULT_BINDINGS, getattr(profile, "style_shortcuts", {})),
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
            """Defer CLI version probes until after the initial model load."""
            from .diag import record_identity

            def go() -> None:
                describe = getattr(session.asr, "identity", None)
                record_identity(diag, describe() if callable(describe) else ())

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
                if sys.platform == "darwin":
                    does = "choose a writing style from the pill menu"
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
        if profile is not None and sys.platform in ("darwin", "win32"):
            from . import sync
            sync.start(home)

        first_run = profile is not None and not profile.welcomed

        # Started by Flow.app on a Mac (docs/mac-app-plan.md): its menu-bar icon sends the
        # pill's own menu commands down stdin and shows what this core reports back. None
        # everywhere else, a terminal `uv run flow` on a Mac included.
        from . import mac_app
        app_link = mac_app.Link() if mac_app.active() else None
        if app_link is not None:
            app_link.start()

        build = _make_surface_builder(
            session=session, args=args, on_send=on_send, paste=paste,
            hotkeys=hotkeys, lexicon=lexicon, lite=lite, home=home, diag=diag,
            app_link=app_link, mac_app=mac_app, Pill=Pill,
        )

        say_gesture(design, args.arm)
        pill = build(design, arm=args.arm)

        home.default_build = initial_build

        def finish_build_setup() -> None:
            """Resolve GPU backend and stage/warm speech models off pre-pill startup."""
            selected_build = initial_build
            backend = ""
            build_choices: tuple[str, ...] = ()
            backend = parakeet.gpu_backend()[0]
            selected_build, build_choices = parakeet.language_choices(backend, saved_build)
            if selected_build not in build_choices and sys.platform in ("darwin", "win32"):
                # Keep the requested language visible when its runtime needs repair.
                build_choices = (selected_build, *build_choices)
            if build_choices:
                home.build_choices = build_choices
                home.default_build = selected_build
                if not args.no_warm and (profile is None or profile.warm):
                    home.stage_build(selected_build)
            if not args.no_warm and (profile is None or profile.warm):
                staging_current = build_choices and home.requested_build == selected_build
                if staging_current:
                    pass  # The verified download will load and activate the build.
                elif first_run:
                    if home.models_ready():
                        session.post(session.warm)
                    else:
                        say("models: not on this PC yet - the first run in Flow Home "
                            "downloads them, with progress")
                else:
                    session.warm()
            variant = parakeet.VARIANTS[selected_build]
            if parakeet.is_gpu(selected_build):
                device = parakeet.BACKEND_LABEL.get(backend, "GPU")
                say(f"engine: Parakeet ({variant.name}, parakeet.cpp) on the GPU via {device}")
            else:
                say(f"engine: Parakeet ({variant.name}, onnx-asr) on the CPU, "
                    f"{parakeet.default_threads()} threads")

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

        def schedule_relaunch_watch(surface, delay_ms: int) -> None:
            nonlocal relaunch_timer, relaunch_pill
            cancel_relaunch_watch()
            relaunch_pill = surface
            relaunch_timer = surface.after(delay_ms, lambda: watch_for_relaunch(surface))

        def watch_for_relaunch(surface) -> None:
            nonlocal relaunch_timer
            if surface is not pill:
                return
            relaunch_timer = None
            req_path = getattr(desktop_launch, "request_path", None)
            if not (isinstance(req_path, Path) and not req_path.exists()):
                if desktop_launch.requested():
                    home.open("start" if profile is not None and not profile.welcomed else "home")
            schedule_relaunch_watch(surface, 250)

        # Beside the window, not in front of it — see each one for what it used to cost.
        startup_thread = _threading.Thread(
            target=finish_build_setup, daemon=True, name="startup-lines")
        startup_thread.start()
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
        while True:
            if desktop_launch is not None:
                schedule_relaunch_watch(pill, 750)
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
            finally:
                cancel_relaunch_watch()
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
        cancel_relaunch_watch()
        if startup_thread is not None and startup_thread.is_alive():
            startup_thread.join(timeout=1.0)
        # The session is closed here as well as inside `quit_app`, and the duplicate call
        # is free because `close` is idempotent — `self._alive` is already False and the
        # join on an exited thread returns at once.
        #
        # `quit_app` still owns its own calls, because it is reachable from the menu and
        # the chord and must not depend on this block ever being reached.
        if session is not None:
            session.close()
        # The Mac's helper, for the hook's reason: `quit_app` stops it through
        # `hotkeys.stop()` when there is a chord, and when there is none nothing else
        # would. (It would exit on its own when this process's pipe closed; this is the
        # orderly half.)
        if mac_helper is not None:
            mac_helper.stop()
        # Close this run's Home window and server. Shared browser tabs can report
        # that Flow has quit at their next poll.
        if home is not None:
            home.close()
        from .recovery import clear_connection

        clear_connection(profile)
        # The last Send's entry is on a queue until the writer takes it, and the writer
        # is a daemon: without this, a quit right after a paste could lose that paste.
        if history is not None:
            history.flush()
        if diag is not None:
            diag.close()


if __name__ == "__main__":
    raise SystemExit(main())
