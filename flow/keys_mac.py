"""The chord and the paste on macOS, through `native/flow_keys.swift`.

**What was missing.** On a Mac Flow ran Lite: no global hotkey, hold the pill instead.
`hotkey.py` is `RegisterHotKey` plus a `WH_KEYBOARD_LL` hook and binds `user32` at import,
so none of it can load here. What *was* portable is the hard part: `hold.Hold` is the
chord's whole state machine with no operating system in it, built so that "a second
platform can feed it later without a second machine" (hold.py). This module is that
second platform's feed.

**Why a Swift helper and not ctypes.** docs/mac-plan.md, Phase 2: a `CGEventTap` needs a
CFRunLoop, and a run loop driven from Python through ctypes is fragile in the way that
takes the interpreter down with it. `pynput` breaks R16. So the tap lives in a ~300-line
binary compiled on first use, exactly as `native.py` does for `flow_stt.swift`, and a
crash there is an exit code and a line here.

**The privacy line is unchanged.** The helper reports `d ctrl` / `u ctrl` for the four
modifiers and a bare `k` / `K` for every other key — no key code, no character. That is
the property `hotkey.py` argues for its hook ("it never learns which key you pressed"),
held on the far side of the pipe so nothing on this side could break it by accident.

**The permission is the part that will actually bite, so it is named.** A listen-only
tap needs Input Monitoring; posting Cmd-V needs Accessibility. macOS attributes both to
the *responsible* process — the terminal Flow was started from — and neither can be
requested by a prompt that helps (the prompt names the terminal, and the grant only
takes effect after a restart). So the helper only *preflights*, never asks, and every
refusal is a sentence with the System Settings path in it. With no grant, Flow falls
back to exactly what it was: Lite, hold the pill.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from . import fs_safe, shortcuts

from .hold import (
    BREAK,
    DOUBLE_TAP,
    IDLE,
    LATCH,
    MOD_DOWN,
    MOD_NAMES,
    MOD_UP,
    OTHER_DOWN,
    OTHER_UP,
    START,
    STOP,
    TOGGLE,
    GESTURE_DEFAULT,
    GESTURES,
    Hold,
)

#: The helper's source, and where its build lands — `native.py`'s choices, for its
#: reasons: the user's cache rather than the checkout, so a read-only checkout works and
#: a binary is never committed by accident.
SOURCE = Path(__file__).resolve().parent.parent / "native" / "flow_keys.swift"
BUILD_DIR = Path.home() / ".flow" / "bin"
BINARY = BUILD_DIR / "flow-keys"

#: Measured on an M-series Mac with Xcode Command Line Tools (Swift 6.4): 4.4 s cold.
#: The bound is `native.BUILD_TIMEOUT_SEC`'s, for a toolchain that is slower than that.
BUILD_TIMEOUT_SEC = 120.0

#: How long `Helper.start` waits for the helper's first two lines (`access`, `keys`).
#: They are written before the run loop starts, so this is process start-up and
#: nothing else; the bound is for a helper that never answers at all.
START_TIMEOUT_SEC = 3.0

#: How long a paste may take end to end inside the helper: up to 0.8 s for the target
#: to come forward, up to 1 s for the hand to leave the modifiers, then the keys. The
#: outer bound sits above both so a slow answer is not mistaken for a dead helper.
PASTE_TIMEOUT_SEC = 4.0
#: How long taking or giving back one shortcut may take. The helper answers at once; a
#: bound, so a wedged helper cannot hold startup.
SHORTCUT_TIMEOUT_SEC = 1.0


class NotAvailable(RuntimeError):
    """This Mac cannot run the key helper, with the reason in the message.

    `native.NotAvailable`'s shape: every way of not having it — wrong platform, no
    toolchain, a failed build — means the same thing to the caller, which is Lite and
    this sentence.
    """


# -- the build ----------------------------------------------------------------------

#: One build at a time per process. Two launches inside one interpreter (the test
#: suite does this dozens of times) would otherwise race two `swiftc` runs onto one
#: output path.
_build_lock = threading.Lock()


def _run(argv: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                          check=False)


def stale(binary: Path | None = None, source: Path | None = None) -> bool:
    """Whether the binary is missing, unsafe, or mismatches source/binary digests."""
    import hashlib
    import hmac

    # Read at call time, not bound as defaults: a default is fixed at import, so a
    # patched `BINARY` (the tests) would still be judged against the real ~/.flow/bin.
    binary = BINARY if binary is None else binary
    source = SOURCE if source is None else source
    stamp = binary.with_name("flow-keys.sha256")
    bin_stamp = binary.with_name("flow-keys-bin.sha256")
    if (fs_safe.is_link(binary) or fs_safe.is_link(source)
            or fs_safe.is_link(stamp) or fs_safe.is_link(bin_stamp)):
        return True
    try:
        want = hashlib.sha256(fs_safe.open_read_nofollow(source)).hexdigest()
        have = fs_safe.open_read_nofollow(stamp, max_bytes=256).decode("utf-8").strip()
        if not have or not hmac.compare_digest(want, have):
            return True
        have_bin = fs_safe.open_read_nofollow(bin_stamp, max_bytes=256).decode("utf-8").strip()
        if not have_bin:
            return True
        fs_safe.verify_owned_executable(binary, expected_sha256=have_bin)
        return False
    except (OSError, ValueError, UnicodeDecodeError):
        return True


def bundled(source: Path | None = None) -> Path | None:
    """The helper Flow.app carries (`FLOW_KEYS`), when it was built from this source.

    Flow.app is built once and the repo moves on, so the copy inside it is trusted only
    when running under Flow.app (`mac_app.active()`) and while the source/binary digests
    recorded beside it match; otherwise the usual compile into `~/.flow/bin` runs."""
    import hashlib
    import hmac
    from . import mac_app

    if not mac_app.active():
        return None
    path = os.environ.get("FLOW_KEYS", "")
    if not path:
        return None
    binary = Path(path)
    src = source or SOURCE
    stamp = binary.parent.parent / "Resources" / "flow-keys.sha256"
    bin_stamp = binary.parent.parent / "Resources" / "flow-keys-bin.sha256"
    if (fs_safe.is_link(binary) or fs_safe.is_link(src)
            or fs_safe.is_link(stamp) or fs_safe.is_link(bin_stamp)):
        return None
    try:
        want = fs_safe.open_read_nofollow(stamp, max_bytes=256).decode("utf-8").strip()
        have = hashlib.sha256(fs_safe.open_read_nofollow(src)).hexdigest()
        if not want or not hmac.compare_digest(want, have):
            return None
        want_bin: str | None = None
        if bin_stamp.is_file():
            want_bin = fs_safe.open_read_nofollow(bin_stamp, max_bytes=256).decode("utf-8").strip()
            if not want_bin:
                return None
        fs_safe.verify_owned_executable(binary, expected_sha256=want_bin)
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return binary


def build(force: bool = False, on_compile=None) -> Path:
    """Compile the helper if it is missing or stale. Returns the binary's path.

    `on_compile` is called just before `swiftc` starts, so the caller can say why the
    first launch is a few seconds slower than the rest — a pause nobody is told about
    reads as a hang.

    Written to a temporary name and renamed into place: a launch killed mid-compile must
    not leave a truncated binary at the path the next launch will trust.
    """
    import hashlib

    if sys.platform != "darwin":
        raise NotAvailable("the key helper is macOS only")
    if not force:
        inside = bundled()
        if inside is not None:
            return inside
    with _build_lock:
        if not force and not stale():
            return BINARY
        if not SOURCE.exists():
            raise NotAvailable(f"helper source missing: {SOURCE}")
        try:
            which = _run(["/usr/bin/xcrun", "--find", "swiftc"], 20.0)
        except (OSError, subprocess.SubprocessError) as exc:
            raise NotAvailable(f"no Swift toolchain: {exc}") from exc
        if which.returncode != 0:
            raise NotAvailable("no Swift toolchain - run: xcode-select --install")
        try:
            fs_safe.ensure_private_dir(BUILD_DIR)
        except OSError as exc:
            raise NotAvailable(f"build directory unsafe: {exc}") from exc
        if on_compile is not None:
            on_compile()
        partial = BINARY.with_name(f"{BINARY.name}.{uuid.uuid4().hex}.partial")
        try:
            # `-parse-as-library` for `flow_stt`'s reason: `@main` and script mode are
            # mutually exclusive in a single-file build.
            built = _run(["/usr/bin/xcrun", "swiftc", "-O", "-parse-as-library",
                          "-o", str(partial), str(SOURCE)], BUILD_TIMEOUT_SEC)
        except (OSError, subprocess.SubprocessError) as exc:
            partial.unlink(missing_ok=True)
            raise NotAvailable(f"build failed: {exc}") from exc
        if built.returncode != 0 or not partial.exists():
            partial.unlink(missing_ok=True)
            detail = (built.stderr or built.stdout or "").strip().splitlines()
            raise NotAvailable("build failed: " + (detail[-1] if detail else "no output"))
        if os.name == "posix":
            os.chmod(partial, 0o700)
        if fs_safe.is_link(BINARY):
            partial.unlink(missing_ok=True)
            raise NotAvailable(f"refusing symlinked helper path: {BINARY}")
        bin_digest = hashlib.sha256(fs_safe.open_read_nofollow(partial)).hexdigest()
        src_digest = hashlib.sha256(fs_safe.open_read_nofollow(SOURCE)).hexdigest()
        os.replace(partial, BINARY)
        stamp = BINARY.with_name("flow-keys.sha256")
        bin_stamp = BINARY.with_name("flow-keys-bin.sha256")
        fs_safe.atomic_write_private(stamp, src_digest + "\n")
        fs_safe.atomic_write_private(bin_stamp, bin_digest + "\n")
        return BINARY


def check(binary: Path = BINARY) -> tuple[bool | None, bool | None]:
    """`(input monitoring, accessibility)` as the OS reports them, or None for unknown.

    The helper's `--check` uses the preflight calls only, so this never raises a
    permission dialog — it is safe to ask from a diagnostic or a test on a real Mac.
    """
    try:
        done = _run([str(binary), "--check"], 10.0)
    except (OSError, subprocess.SubprocessError):
        return None, None
    fields = dict(part.split("=", 1) for part in done.stdout.split() if "=" in part)
    def flag(name):
        return {"1": True, "0": False}.get(fields.get(name))
    return flag("listen"), flag("post")


# -- names ----------------------------------------------------------------------------

#: What a Mac person may write in profile.json, mapped onto Flow's modifier names.
#:
#: **One vocabulary, two keyboards.** Flow's names are Windows' (`ctrl+win`), and
#: profile.json is the same file on both machines, so `win` has to mean something here.
#: It means Command: Command sits where Win sits on a PC keyboard, and macOS maps a PC
#: keyboard's Win key to Command. The shipped `CHORD_DEFAULT` ("ctrl+win") is therefore
#: Control+Command on a Mac with no per-platform default, and a chord written on one
#: machine is the same two physical keys on the other.
#:
#: Why Control+Command is a good Mac chord and not merely the mapped one: neither key
#: alone, nor the pair held without a third, does anything in macOS; every system
#: shortcut on the pair needs a third key (Ctrl-Cmd-Q locks the screen, -F full screen,
#: -Space the emoji picker, -D look up), and a third key is exactly what `hold.Hold`
#: treats as "the OS meant something else" — the same reason ctrl+win+d is safe on
#: Windows. Control+Option was the alternative and is VoiceOver's modifier.
#:
#: Fn/Globe is a key of its own, never part of a chord. It is the talk key a Mac
#: dictation app reaches for (FreeFlow ships "hold Fn to talk"), and it needs no click:
#: a trackpad with tap-to-click cannot hold the pill down (traced 2026-12-08). It is
#: also macOS's own key (emoji picker, or dictation on a double press), which is why the
#: startup line names the setting that quiets it rather than Flow racing the system.
ALIASES = {
    "ctrl": "ctrl", "control": "ctrl", "ctl": "ctrl",
    "alt": "alt", "opt": "alt", "option": "alt",
    "shift": "shift",
    "win": "win", "cmd": "win", "command": "win",
}

#: How each name is said on a Mac, in Apple's modifier order (Control, Option, Shift,
#: Command). ASCII for the reason `__main__.say` gives: a legacy console cannot draw ⌃⌘.
MAC_NAMES = {"ctrl": "ctrl", "alt": "opt", "shift": "shift", "win": "cmd", "fn": "fn"}

#: Every key the helper reports by name: the four modifiers, then Fn.
KEY_NAMES = MOD_NAMES + ("fn",)


def parse_chord(text) -> tuple[frozenset | None, str]:
    """`hotkey.parse_chord`'s rules with the Mac's names: two or three modifiers.

    Duplicated rather than imported because `flow.hotkey` binds `user32` at import and
    cannot load here; the rules are three lines and `tests/test_keys_mac.py` holds the
    two to the same answers.
    """
    if not isinstance(text, str):
        return None, "not a string"
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if not parts:
        return None, "empty"
    if [p for p in parts if p in ("fn", "globe")]:
        if len(parts) == 1:
            return frozenset({"fn"}), ""
        return None, "fn is a key on its own - it does not join a chord"
    seen = set()
    for part in parts:
        name = ALIASES.get(part)
        if name is None:
            return None, f"'{part[:32]}' is not a modifier"
        seen.add(name)
    if len(seen) < 2:
        return None, "a chord needs two modifiers"
    if len(seen) > 3:
        return None, "a chord of four modifiers cannot be held"
    return frozenset(seen), ""


def describe_chord(mods) -> str:
    return "+".join(MAC_NAMES[name] for name in KEY_NAMES if name in mods)


# -- the chord ------------------------------------------------------------------------

#: The `tap` that turns hands-free on, as `hotkey._tap_enabled`: a function whose only
#: job is to be not-None, because `Hold` skips its tap arithmetic without one and the
#: word itself is dispatched from the returned effect.
def _tap_enabled() -> None:
    """Present so `Hold` will do the tap arithmetic. Deliberately does nothing."""


class MacChord:
    """`hotkey.Chord`'s contract — the same words on the same queue — fed by the helper.

    Everything the UI, Home and `__main__` read off a `Chord` is here under the same
    name (`mods`, `gesture`, `describe`, `trace`, `riders`, `installed`, the action
    words), so a surface cannot tell which platform built it. What is *not* here is the
    hook: there is none in this process.
    """

    #: `Chord._EFFECTS`, copied because `flow.hotkey` cannot be imported here. The test
    #: suite compares the two on Windows, where both load.
    _EFFECTS = {START: None, STOP: "end_action", BREAK: "break_action",
                TOGGLE: "toggle_action", LATCH: "toggle_action",
                DOUBLE_TAP: "toggle_action", IDLE: None}

    def __init__(self, presses, mods=frozenset({"ctrl", "win"}),
                 action: str = "talk", warm_action: str = "warm",
                 end_action: str = "talk-end", break_action: str = "talk-break",
                 gesture: str | None = None, toggle_action: str = "toggle") -> None:
        self.presses = presses
        self.mods = frozenset(mods)
        self.action = action
        self.warm_action = warm_action
        self.end_action = end_action
        self.break_action = break_action
        #: A plain attribute, read on every event, for `Chord.gesture`'s reason: Home
        #: switches it with one assignment (`api.set_gesture`).
        self.gesture = gesture if gesture in GESTURES else GESTURE_DEFAULT
        self.toggle_action = toggle_action
        self.clock = time.monotonic
        #: True once the helper reported its tap running. Read by nothing on the hot
        #: path; it is what `Chord.installed` says, under the same name.
        self.installed = False
        #: `Chord.trace`: the machine's verdict, never a key.
        self.trace = None
        self._traced: tuple | None = None
        #: Always empty here — every chord is fed by the one helper — and present
        #: because `__main__._ask_chord`'s shape appends to it on Windows.
        self.riders: list = []
        self._hold = Hold(self.mods, gesture=self.gesture,
                          on_latch=_tap_enabled if self.toggle_action else None)

    def describe(self) -> str:
        return describe_chord(self.mods)

    def stop(self) -> None:
        """Nothing to stop: the helper belongs to `MacHotkeys`."""

    def feed(self, kind: str, name: str | None = None) -> None:
        """One helper line, as `Chord._feed` handles one hook event.

        `kind` is the helper's word: `d`/`u` for a modifier by name, `k`/`K` for any
        other key down/up. A modifier this chord does not want is still `MOD_DOWN` with
        its name — `Hold` decides from the name alone, exactly as on Windows.
        """
        self._hold.gesture = self.gesture
        if kind == "d":
            event = MOD_DOWN
        elif kind == "u":
            event = MOD_UP
        elif kind == "k":
            event, name = OTHER_DOWN, None
        elif kind == "K":
            # `Chord._feed`'s rule: the release of an ordinary key needs no clock.
            self._hold.feed(OTHER_UP, None, 0.0)
            return
        else:
            return
        effects = self._hold.feed(event, name, self.clock())
        self._dispatch(effects)

    def _dispatch(self, effects) -> None:
        if self.trace is not None and effects:
            machine = self._hold
            last_tap = round(machine.last_tap_at, 3)
            reading = (machine.armed, machine.other, machine.talking, last_tap)
            if tuple(effects) != (IDLE,) or reading != self._traced:
                self._traced = reading
                self.trace("chord", effect=".".join(effects), armed=machine.armed,
                           other=machine.other, talking=machine.talking,
                           last_tap=last_tap)
        for effect in effects:
            if effect == START:
                # Warm, then capture: the order is the feature (hold.py).
                self.presses.put(self.warm_action)
                self.presses.put(self.action)
                continue
            action = self._EFFECTS.get(effect, "")
            if action:
                self.presses.put(getattr(self, action))


# -- the helper process -----------------------------------------------------------------

#: What each one-word refusal from the helper's `paste` means, as the bubble says it.
#: `inject_mac` adds "not pasted:" and the clipboard sentence; these are the reasons.
PASTE_REASONS = {
    "gone": "{name} quit before Send",
    "front": "the target window changed before Send",
    "held": "a modifier key stayed down, and Cmd-V would have arrived as something else",
    "access": "",  # `inject_mac.permission_note`, which carries its own path
    "secure": "Secure Keyboard Entry is on",
    "submit": "",  # pasted; only the Return was declined
    "window": "that window is not in front any more",
    "usage": "the key helper did not understand the request",
    # Not "refused": the helper may still post the Cmd-V after Python stops waiting.
    # The clipboard is left holding Flow's text (`inject_mac._release`), so a late paste
    # lands these words and never the user's old clipboard.
    "timeout": "the key helper did not answer in time, so it may still paste",
    "busy": "the key helper was still finishing the last paste",
    "exited": "the key helper stopped",
}


class Helper:
    """One long-lived `flow-keys` process: key events out, paste requests in.

    Long-lived for `NativeTranscriber`'s reason — a process launch per paste costs more
    than the paste — and because the tap has to be running *before* the chord is
    pressed, not started by it.

    `_line` is the whole protocol and takes a string, so the suite drives every rule
    here without a process; `popen` is injectable for the one test that wants the pipe.
    """

    def __init__(self, binary: Path | str | None = None, *, tap: bool = True,
                 popen=subprocess.Popen, own_pid: int | None = None) -> None:
        self.binary = Path(binary) if binary else BINARY
        self.tap = tap
        self._popen = popen
        #: Flow's own pids: the Tk window belongs to this Python process, and under
        #: Flow.app its parent is Flow.app's own process, so an `app` line naming either
        #: is Flow coming to the front, never a paste target.
        if own_pid is None:
            from . import mac_app

            pid = os.getpid()
            self.own_pid = pid
            self.own_pids = {pid}
            if mac_app.active():
                self.own_pids.add(os.getppid())
        else:
            self.own_pid = own_pid
            self.own_pids = {own_pid}
        self.proc = None
        #: `ready`, `denied`, `refused`, `off`, or "" before the helper has said.
        self.keys = ""
        #: What the helper's preflight said at start, None until it has.
        self.listen: bool | None = None
        self.post: bool | None = None
        #: The last app that came to the front and was not Flow: `(pid, bundle, name)`.
        #: This is the paste target, and it is why a click on the pill no longer costs
        #: the paste — the pill taking the front does not change it.
        self.front: tuple[int, str, str] | None = None
        #: Flow's modifiers held right now, by name, from the helper's own lines.
        self.held: set[str] = set()
        #: Called as `listener(kind, name)` for every key line, on the reader thread.
        self.listeners: list = []
        self.button_events: queue.Queue[tuple[str, str]] = queue.Queue()
        self.recorder_events: queue.Queue[tuple[str, str]] = queue.Queue()
        #: Whether VoiceOver is on, as the helper last said (`vo 0|1`); None before.
        self.voiceover: bool | None = None
        #: Called when a restore found somebody had copied since (`kept`).
        self.on_kept = lambda: None
        self._clips = 0
        #: Two threads may write a line (a paste, a shortcut taken back when VoiceOver
        #: starts); a line is one write, never two interleaved.
        self._write_lock = threading.Lock()
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._pending: dict[str, list] = {}
        self._next = 0
        self._shortcut_seq = 0
        #: One paste at a time: two Cmd-Vs interleaved over one pipe would be answered
        #: in an order nobody could match up, and the clipboard is one thing anyway.
        #: Re-entrant so `inject_mac` can hold it across clip -> paste -> restore/forget.
        self._paste_lock = threading.RLock()
        self._thread: threading.Thread | None = None

    # -- lifecycle --------------------------------------------------------------

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def next_shortcut_id(self) -> int:
        """Allocate a monotonic positive Carbon shortcut ID for this helper."""
        with self._lock:
            self._shortcut_seq += 1
            return self._shortcut_seq

    def start(self, timeout: float = START_TIMEOUT_SEC) -> str:
        """Start the helper and wait for it to say whether it has a tap.

        Returns the `keys` word (`ready`, `denied`, `refused`, `off`), or `exited` /
        `timeout` when it never said one. Never raises: every failure is a word the
        caller turns into a startup line.
        """
        self._ready.clear()
        self.keys = ""
        self.held.clear()
        self.front = None
        self.listen = None
        self.post = None
        self.voiceover = None
        with self._lock:
            pending, self._pending = self._pending, {}
        for slot in pending.values():
            slot[1] = "exited"
            slot[0].set()
        argv = [str(self.binary)] + ([] if self.tap else ["--no-tap"])
        try:
            self.proc = self._popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                    encoding="utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError):
            return "exited"
        self._thread = threading.Thread(target=self._read, daemon=True, name="flow-keys")
        self._thread.start()
        if not self._ready.wait(timeout):
            return "exited" if not self.alive else "timeout"
        return self.keys or "exited"

    def stop(self) -> None:
        """Close the pipe, which is the helper's way out, then make sure."""
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=1.0)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        if proc.poll() is None:
            proc.kill()

    def _read(self) -> None:
        proc = self.proc
        try:
            for line in proc.stdout:
                self._line(line)
        except (OSError, ValueError):
            pass
        # Whatever was waiting on an answer gets one: a helper that died mid-paste is a
        # reason on the bubble, not a send that hangs for `PASTE_TIMEOUT_SEC`.
        self._ready.set()
        with self._lock:
            pending, self._pending = self._pending, {}
        for slot in pending.values():
            slot[1] = "exited"
            slot[0].set()

    # -- the protocol ------------------------------------------------------------

    def _line(self, line: str) -> None:
        """One line from the helper. The only parser, so the only thing to test."""
        line = line.rstrip("\n")
        head, _, rest = line.partition(" ")
        if head in ("d", "u"):
            if rest not in KEY_NAMES:
                return
            if head == "d":
                self.held.add(rest)
            else:
                self.held.discard(rest)
            self._tell(head, rest)
        elif head in ("k", "K"):
            self._tell(head, None)
        elif head == "h":
            try:
                self._tell("h", int(rest.strip()))
            except ValueError:
                return
        elif head == "kept":
            try:
                self.on_kept()
            except Exception:
                pass
        elif head == "vo":
            self.voiceover = rest.strip() == "1"
            self._tell("vo", self.voiceover)
        elif head in ("b", "B"):
            name = rest.split(" ", 1)[0].strip()
            if name in ("mouse1", "mouse2", "mouse3", "mouse4", "mouse5", "headset_call"):
                self.button_events.put((head, name))
                self.recorder_events.put((head, name))
                self._tell(head, name)
        elif head == "c":
            # A mouse button went down, over this window number. Anything else on the
            # line is a helper this file does not know, and is read as "a window Flow
            # cannot place" rather than dropped: a click it cannot place still counts.
            try:
                window = int(rest.strip() or 0)
            except ValueError:
                window = 0
            self._tell("c", window)
        elif head == "app":
            fields = rest.split(" ", 2)
            if len(fields) < 2:
                return
            try:
                pid = int(fields[0])
            except ValueError:
                return
            if pid in self.own_pids:
                return
            bundle = "" if fields[1] == "-" else fields[1]
            self.front = (pid, bundle, fields[2] if len(fields) > 2 else "")
        elif head == "access":
            fields = dict(p.split("=", 1) for p in rest.split() if "=" in p)
            self.listen = fields.get("listen") == "1"
            self.post = fields.get("post") == "1"
        elif head == "keys":
            self.keys = rest.strip()
            self._ready.set()
        elif head in ("ok", "no"):
            ident, _, why = rest.partition(" ")
            with self._lock:
                slot = self._pending.pop(ident, None)
            if slot is not None:
                slot[1] = None if head == "ok" else (why.strip() or "usage")
                slot[0].set()

    def _tell(self, kind: str, name: str | None) -> None:
        for listener in self.listeners:
            listener(kind, name)

    def ask(self, verb: str, ident: str, *args,
            timeout: float = SHORTCUT_TIMEOUT_SEC) -> str | None:
        """One `verb ident args` command, waited for: None for `ok`, else its word.
        Never on the reader thread, which is the thread that would answer it."""
        if not self.alive:
            return "exited"
        done = threading.Event()
        slot = [done, "timeout"]
        with self._lock:
            self._pending[ident] = slot
        try:
            with self._write_lock:
                self.proc.stdin.write(" ".join([verb, ident, *map(str, args)]) + "\n")
                self.proc.stdin.flush()
        except (OSError, ValueError, AttributeError):
            with self._lock:
                self._pending.pop(ident, None)
            return "exited"
        done.wait(timeout)
        with self._lock:
            self._pending.pop(ident, None)
        return slot[1]

    #: How long a picture of a window may take: ScreenCaptureKit lists the windows,
    #: then renders one, which is well under a second on an M-series Mac.
    SHOT_TIMEOUT_SEC = 8.0

    def shot(self, window: int, path: str, edge: int) -> str | None:
        """Picture window `window` into `path` (Ask's eye): None when written."""
        import base64

        with self._lock:
            self._clips += 1
            ident = f"p{self._clips}"
        return self.ask("shot", ident, int(window),
                        base64.b64encode(path.encode("utf-8")).decode("ascii"), int(edge),
                        timeout=self.SHOT_TIMEOUT_SEC)

    def clipboard(self, verb: str, *args) -> str | None:
        """`clip`, `restore` or `forget` (the helper's NSPasteboard), waited for."""
        with self._lock:
            self._clips += 1
            ident = f"c{self._clips}"
        return self.ask(verb, ident, *args)

    def held_now(self) -> bool:
        """Whether a modifier is down, as far as the tap has said. False without one."""
        return bool(self.held) and self.keys == "ready"

    def paste(self, pid: int, submit: bool = False,
              timeout: float = PASTE_TIMEOUT_SEC, *, back: int = 0, window: int = 0,
              v: bool = True) -> str | None:
        """Ask the helper to bring `pid` forward and press Cmd-V there. None on success,
        else one word from `PASTE_REASONS`.

        `back` Backspaces go in first, and the helper posts them only while window
        number `window` is the one in front (`window` otherwise); `v` False is a
        take-back with no paste after it. An explicit window also guards a plain
        paste. Without these options, the line is the short form every
        helper since 2026-12-06 understands."""
        if not self.alive:
            return "exited"
        with self._paste_lock:
            done = threading.Event()
            slot = [done, "timeout"]
            with self._lock:
                self._next += 1
                ident = str(self._next)
                self._pending[ident] = slot
            try:
                tail = (f" {int(back)} {int(window)} {1 if v else 0}"
                        if back or window or not v else "")
                with self._write_lock:
                    self.proc.stdin.write(
                        f"paste {ident} {int(pid)} {1 if submit else 0}{tail}\n")
                    self.proc.stdin.flush()
            except (OSError, ValueError, AttributeError):
                with self._lock:
                    self._pending.pop(ident, None)
                return "exited"
            done.wait(timeout)
            with self._lock:
                self._pending.pop(ident, None)
            return slot[1]


# -- what the pill and `__main__` hold ------------------------------------------------

class MacHook:
    """`hotkey.Chord`'s hook as far as a paste run reads it, fed by the helper's tap.

    `touched` is the Windows hook's boolean under the same name: a key Flow did not send
    went down since the surface last set it False. The helper already drops Flow's own
    keys (its `INPUT_MARK`) and names no key, so this keeps the same promise Windows'
    keeps — that a key was typed, never which. `own_key` is Windows' too: while Flow's
    own shortcut is held, a key going down is not typing, and the first key up ends it.

    `clicked` is the Mac's answer to `GetAsyncKeyState` on the mouse buttons: the
    window number under the last mouse press since the surface reset `touched`, or None.
    Windows asks the buttons live every frame; the tap tells of a press once, so here it
    is kept until read, and resetting `touched` (a paste going in) forgets it too.
    """

    def __init__(self) -> None:
        self._touched = False
        self._first_down = False
        self.own_key = False
        self.clicked: int | None = None

    @property
    def touched(self) -> bool:
        return self._touched

    @touched.setter
    def touched(self, value: bool) -> None:
        self._first_down = False
        self._touched = bool(value)
        if not value:
            self.clicked = None

    def feed(self, kind: str, value) -> None:
        # The tap reports an anonymous down just before Carbon identifies a
        # shortcut. Only reclaim that one down, never earlier edits or clicks.
        if kind == "h" and value == "toggle" and self._first_down:
            self._touched = False
        self._first_down = kind == "k" and not self._touched and not self.own_key
        if kind == "k":
            if not self.own_key:
                self._touched = True
        elif kind in ("K", "u"):
            # Windows' rule: anything coming up ends Flow's own shortcut.
            self.own_key = False
        elif kind == "c":
            self.clicked = int(value or 0)


#: What a shortcut's key is called to the helper: Windows' virtual key, by name.
def _key_name(vk: int) -> str:
    return shortcuts._VK_NAMES.get(vk, "").lower()


def _ctrl_opt(binding: tuple[int, int]) -> bool:
    """A combo with both Control and Option in it: VoiceOver's modifier."""
    mods, _vk = binding
    return bool(mods & shortcuts.MOD_CONTROL and mods & shortcuts.MOD_ALT)


#: macOS's own Input Sources shortcuts, which a Flow shortcut can collide with: 60
#: "Select the previous input source" (⌃Space) and 61 "Select next source in Input menu"
#: (⌃⌥Space, the same keys as hands-free). Read from the user's own preferences.
SYMBOLIC_INPUT_SOURCES = {"60": "Select the previous input source",
                          "61": "Select next source in Input menu"}
SYMBOLIC_PLIST = Path.home() / "Library" / "Preferences" / "com.apple.symbolichotkeys.plist"
#: Carbon's key codes for Flow's fixed keys, to compare against what macOS stores.
_FIXED_KEYS = {"space": 49, "enter": 36, "esc": 53}
#: The modifier bits macOS stores for a symbolic hot key, by Flow's names.
_SYMBOLIC_MODS = {0x20000: shortcuts.MOD_SHIFT, 0x40000: shortcuts.MOD_CONTROL,
                  0x80000: shortcuts.MOD_ALT, 0x100000: shortcuts.MOD_WIN}


def system_clashes(chosen: dict[str, tuple[int, int]], path: Path | None = None) -> dict:
    """action -> a sentence, for each chosen shortcut macOS's Input Sources shortcuts
    also use while switched on. Never raises: no file, or one shaped differently, is no
    clash anybody can be told about."""
    import plistlib

    try:
        with open(path or SYMBOLIC_PLIST, "rb") as f:
            table = plistlib.load(f).get("AppleSymbolicHotKeys", {})
    except Exception:
        return {}
    out = {}
    for key, what in SYMBOLIC_INPUT_SOURCES.items():
        entry = table.get(key)
        try:
            if not entry or not entry.get("enabled", False):
                continue
            _char, code, bits = entry["value"]["parameters"][:3]
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        mods = sum(flow for mac, flow in _SYMBOLIC_MODS.items() if int(bits) & mac)
        for action, (want_mods, vk) in chosen.items():
            if want_mods == mods and _FIXED_KEYS.get(_key_name(vk)) == int(code):
                out[action] = (f"macOS also uses these keys to {what[0].lower()}{what[1:]}"
                               " - switch it off in System Settings > Keyboard > "
                               "Keyboard Shortcuts > Input Sources")
    return out


class MacShortcuts:
    """`hotkey.Hotkeys`' registration on a Mac: the same table, in the same order, taken
    through the helper's Carbon hot keys.

    `chosen`, `failed` and `ignored` mean what they mean on Windows (`chosen` spelled
    with the Mac's names). `voiceover` lists the actions given up while VoiceOver runs,
    and `clashes` the ones macOS's own Input Sources shortcuts also use.
    """

    def __init__(self, helper: Helper, presses, overrides: dict | None = None,
                 bindings: dict | None = None) -> None:
        self.helper = helper
        self.presses = presses
        self.bindings, self.ignored = shortcuts.overridden(overrides, bindings)
        self.chosen: dict[str, str] = {}
        self.taken: dict[str, tuple[int, int]] = {}
        self.failed: list[str] = []
        self.voiceover: list[str] = []
        self.clashes: dict[str, str] = {}
        self._ids: dict[int, str] = {}
        self._next = 0
        self._lock = threading.Lock()

    def register(self, voiceover: bool | None = None) -> None:
        """Take every action's first free alternative, as `Hotkeys._run` does. With
        VoiceOver on, an action whose combo would be ctrl+opt is given up instead."""
        vo = bool(self.helper.voiceover if voiceover is None else voiceover)
        with self._lock:
            self._release()
            for action, alternatives in self.bindings.items():
                for binding in alternatives:
                    if vo and _ctrl_opt(binding):
                        self.voiceover.append(action)
                        break
                    name = _key_name(binding[1])
                    if not name:
                        continue
                    alloc = getattr(self.helper, "next_shortcut_id", None)
                    if callable(alloc):
                        n = alloc()
                    else:
                        self._next += 1
                        n = self._next
                    why = self.helper.ask("hotkey", f"s{n}", binding[0], name)
                    if why is None:
                        self._ids[n] = action
                        self.taken[action] = binding
                        self.chosen[action] = shortcuts.describe(*binding, mac=True)
                        break
                else:
                    self.failed.append(action)
            self.clashes = system_clashes(self.taken)

    def release(self) -> None:
        with self._lock:
            self._release()

    def _release(self) -> None:
        for n in list(self._ids):
            self.helper.ask("unhotkey", f"s{n}")
        self._ids.clear()
        self.chosen.clear()
        self.taken.clear()
        self.failed.clear()
        self.voiceover.clear()
        self.clashes = {}

    def pressed(self, n: int) -> str | None:
        with self._lock:
            action = self._ids.get(n)
        if action:
            self.presses.put(action)
        return action

    def lines(self) -> list[str]:
        """The startup block's `hotkey` lines, in Windows' shape."""
        out = list(self.ignored)
        for action, combo in self.chosen.items():
            out.append(f"hotkey  {action:8s} {combo}"
                       + (f"  ({self.clashes[action]})" if action in self.clashes else ""))
        if self.voiceover:
            out.append("hotkey  VoiceOver is on, so these wait until it stops (they use "
                       f"its ctrl+opt keys): {self.voiceover}")
        if self.failed:
            out.append(f"hotkeys unavailable (every alternative taken): {self.failed}")
        return out


class MacHotkeys:
    """`hotkey.Hotkeys`' surface — the part the pill, Home and Help read — on a Mac.

    `presses`/`drain` carry the same words; `chord` and `ask_chord` are `MacChord`s;
    `chosen` and `failed` are the shortcuts' (`MacShortcuts`), taken through the helper.

    **Shortcuts are Carbon hot keys, not the tap** (decisions.md 2026-12-09).
    `RegisterHotKey` *takes* its key: no app sees ctrl+alt+Q while Flow holds it. A
    listen-only tap cannot take anything, and an active tap that swallows keys is a
    larger claim than this file makes; Carbon's `RegisterEventHotKey` takes the key as
    Windows does and needs no permission, so the helper holds them and says `h <n>`.
    The chords stay on the tap: a modifier-only hold is harmless to pass through.

    **`hook` is a `MacHook` while the tap runs** (2026-12-09, Mac parity slice 1). On
    Windows it is what a voice correction after a Type paste stands on — whether a key
    was typed since — and the correction takes characters back with Backspace, which
    the helper now posts (`Helper.paste(back=...)`). With no tap there is nothing to
    say a key was typed, so there is no hook, and every surface that asks
    (`ui_compact._key_hook`, Home's `corrects`) hears that a paste can't be changed.
    """

    def __init__(self, helper: Helper) -> None:
        self.helper = helper
        self.button_events = helper.button_events
        self.recorder_events = helper.recorder_events
        self._hook = MacHook()
        self.presses: queue.Queue[str] = queue.Queue()
        self.transform_cancelled = threading.Event()
        self.chord: MacChord | None = None
        #: Fn held alone: a second way to talk, beside `chord` (decisions.md 2026-12-08).
        self.fn_chord: MacChord | None = None
        self.ask_chord: MacChord | None = None
        #: The shortcuts, once `take_shortcuts` has run; None means none were asked for.
        self.shortcuts: MacShortcuts | None = None
        self.ignored: list[str] = []
        self.altgr_lines: list[str] = []
        self._shortcuts_lock = threading.Lock()
        self._escape_lock = threading.Lock()
        self._escape_queue: queue.Queue = queue.Queue()
        self._escape_thread: threading.Thread | None = None
        helper.listeners.append(self._on_key)

    @property
    def chosen(self) -> dict[str, str]:
        return self.shortcuts.chosen if self.shortcuts is not None else {}

    @property
    def failed(self) -> list[str]:
        return self.shortcuts.failed if self.shortcuts is not None else []

    def take_shortcuts(self, overrides: dict | None, bindings: dict | None = None) -> MacShortcuts:
        """Register the shortcut table through the helper, as `Hotkeys.start` does."""
        with self._shortcuts_lock:
            if self.shortcuts is not None:
                self.shortcuts.release()
            table = MacShortcuts(self.helper, self.presses, overrides, bindings)
            self.shortcuts = table
            self.ignored = table.ignored
            table.register()
            return table

    def _voiceover_changed(self, on: bool) -> None:
        """Off the reader thread: registering waits for answers that thread reads."""
        table = self.shortcuts
        if table is None:
            return

        def run() -> None:
            with self._shortcuts_lock:
                if table is self.shortcuts:
                    table.register(on)

        threading.Thread(target=run, daemon=True, name="flow-shortcuts").start()

    @property
    def hook(self) -> MacHook | None:
        """The paste run's hook, only while the helper's tap is running."""
        return self._hook if self.helper.keys == "ready" else None

    def _escape_worker(self) -> None:
        while True:
            item = self._escape_queue.get()
            if item is None:
                return
            try:
                verb, args = item
                self.helper.ask(verb, *args)
            except Exception:
                pass

    def transform_escape(self, enabled: bool) -> None:
        # Normal shortcut IDs start at 1. Reserve 0 only while a rewrite is running.
        if enabled:
            self.transform_cancelled.clear()
            cmd = ("hotkey", ("s0", 0, "esc"))
        else:
            cmd = ("unhotkey", ("s0",))
        with self._escape_lock:
            if self._escape_thread is None or not self._escape_thread.is_alive():
                self._escape_thread = threading.Thread(
                    target=self._escape_worker, daemon=True, name="flow-escape"
                )
                self._escape_thread.start()
        self._escape_queue.put(cmd)

    def _on_key(self, kind: str, name) -> None:
        if kind == "h" and name == 0:
            self.transform_cancelled.set()
            self.presses.put("cancel_transform")
            return
        if kind == "h":
            table = self.shortcuts
            if table is not None:
                self._hook.feed(kind, table.pressed(name))
            return
        if kind == "vo":
            self._voiceover_changed(bool(name))
            return
        self._hook.feed(kind, name)
        if kind == "c":
            return
        for chord in (self.chord, self.fn_chord, self.ask_chord):
            if chord is not None:
                chord.feed(kind, name)

    def drain(self) -> list[str]:
        out = []
        while True:
            try:
                out.append(self.presses.get_nowait())
            except queue.Empty:
                return out

    def detach(self) -> None:
        try:
            self.helper.listeners.remove(self._on_key)
        except (AttributeError, ValueError):
            pass

    def stop(self) -> None:
        self.detach()
        self._escape_queue.put(None)
        self.helper.stop()


# -- startup ----------------------------------------------------------------------------

#: The startup lines, in the `chord   ...` shape `__main__` already prints on Windows,
#: because that block is where somebody looks when a shortcut is dead.
HOLD_LINE = ("chord   {gesture:8s} {keys}  (hold to talk, release to send; "
             "tap for hands-free)")
TOGGLE_LINE = "chord   {gesture:8s} {keys}  (press to start, again to stop)"
ASK_LINE = "chord   ask      {keys}  (hold to ask, release to send the question)"
#: Fn, with the one setting that decides whether it is Flow's alone: macOS gives the key
#: a job of its own (the emoji picker, or dictation), and only the person can turn it off.
FN_LINE = ("chord   {gesture:8s} fn  (hold to talk, tap for hands-free) - if fn opens the "
           "emoji picker, set System Settings > Keyboard > Press fn key to: Do Nothing")
IGNORED_LINE = "chord   in profile.json ignored: {combo} - {reason}"
ASK_IGNORED_LINE = "chord   ask_chord in profile.json ignored: {combo} - {reason}"

#: Input Monitoring not granted. Names the terminal and the restart, because both are
#: the parts people get wrong: the grant is attached to the responsible process, and a
#: tap only sees events after the process that asked has started again.
DENIED_LINE = ("chord   unavailable: macOS has not granted Input Monitoring. Open System "
               "Settings > Privacy & Security > Input Monitoring, switch on the terminal "
               "you started Flow from, then restart Flow. Hold the pill to talk meanwhile.")
REFUSED_LINE = ("chord   unavailable (macOS would not start the key listener); "
                "hold the pill to talk")
UNAVAILABLE_LINE = "chord   unavailable ({why}); hold the pill to talk"


def name_host(text: str, host: str) -> str:
    """`text` with "the terminal you started Flow from" replaced by the app macOS really
    asks about (`audio.mac_host_app`). Run from the Claude app's terminal panel, the
    grant belongs to Claude, and "your terminal" sent people to Terminal (2026-12-06)."""
    if not host:
        return text
    return (text.replace("the terminal you started Flow from", host)
            .replace("your terminal", host).replace("that terminal", host))
COMPILING_LINE = "keys    compiling the macOS key helper (once, a few seconds)..."


def _echo(text) -> str:
    flat = "".join(c if " " <= c <= "~" else "?" for c in " ".join(str(text).split()))
    return f"'{flat[:29] + '...' if len(flat) > 32 else flat}'"


#: `__main__`'s line for a `hotkeys` value that is not a table, said here on a Mac.
BAD_BLOCK_LINE = shortcuts.BAD_BLOCK_LINE


def _take_shortcuts(hotkeys: MacHotkeys, profile, say) -> None:
    """Register the shortcut table and say the `hotkey` block, as a Windows launch does
    (`__main__`, "hotkeys"). Carbon hot keys need no permission, so this runs whether
    or not the tap was granted."""
    if profile is not None and "hotkeys" in getattr(profile, "faults", ()):
        say(BAD_BLOCK_LINE)
    overrides = getattr(profile, "hotkeys", None) if profile is not None else None
    bindings = shortcuts.mac_bindings(getattr(profile, "style_shortcuts", {}))
    table = hotkeys.take_shortcuts(overrides if isinstance(overrides, dict) else None,
                                   bindings)
    for line in table.lines():
        say(line)


def start(profile, say, *, keys: bool = True, paste: bool = True,
          chord_default: str = "ctrl+win", ask_default: str = "ctrl+alt+win",
          trace=None, helper_factory=Helper, builder=build):
    """Start the Mac's hands, say what happened, and return `(hotkeys, helper)`.

    `keys` is whether to listen for the chord (off for `--lite`, `--no-hotkeys`,
    `--no-chord`); `paste` is whether the helper should exist for Send at all. Either
    may be None: `hotkeys` is None when there is no chord to hold, and the pill is then
    the gesture, as it always was; `helper` is None when there is nothing to paste with,
    and `inject_mac` falls back to `osascript`.

    Every path out prints a line when `keys` was wanted — `__main__._chord`'s contract —
    because a chord that did not start looks exactly like one nobody pressed.
    """
    if not (keys or paste):
        return None, None
    talk_text = getattr(profile, "chord", chord_default) if profile is not None \
        else chord_default
    ask_text = getattr(profile, "ask_chord", ask_default) if profile is not None \
        else ask_default
    gesture = getattr(profile, "gesture", None) if profile is not None else None
    # An empty chord is how somebody turns it off in the file (`__main__._chord`).
    if keys and not (talk_text or "").strip() and not (
            isinstance(ask_text, str) and ask_text.strip()):
        keys = False
        if not paste:
            return None, None
    try:
        binary = builder(on_compile=lambda: say(COMPILING_LINE))
    except NotAvailable as exc:
        if keys:
            say(UNAVAILABLE_LINE.format(why=exc))
        return None, None
    helper = helper_factory(binary, tap=keys)
    status = helper.start()
    if status in ("exited", "timeout"):
        if keys:
            say(UNAVAILABLE_LINE.format(why=f"the key helper {status}"))
        helper.stop()
        return None, None
    if not keys:
        return None, helper
    hotkeys = MacHotkeys(helper)
    _take_shortcuts(hotkeys, profile, say)
    shortcuts_only = hotkeys if hotkeys.chosen else None
    if status == "denied":
        from .audio import mac_host_app

        say(name_host(DENIED_LINE, mac_host_app()))
        if shortcuts_only is None:
            hotkeys.detach()
        return shortcuts_only, helper
    if status != "ready":
        say(REFUSED_LINE)
        if shortcuts_only is None:
            hotkeys.detach()
        return shortcuts_only, helper

    talk = None
    if (talk_text or "").strip():
        from .recorder import BUTTONS

        if talk_text in BUTTONS:
            from .buttons import button_hold

            talk = button_hold(hotkeys.presses, talk_text, gesture=gesture)
            talk.start()
            hotkeys.chord = talk
            line = HOLD_LINE if talk.gesture == "hold" else TOGGLE_LINE
            say(line.format(gesture=talk.gesture, keys=talk.describe()))
            mods = None
        else:
            mods, reason = parse_chord(talk_text)
        if talk is None and mods is None:
            say(IGNORED_LINE.format(combo=_echo(talk_text), reason=reason))
        elif talk is None:
            talk = MacChord(hotkeys.presses, mods, gesture=gesture)
            talk.installed = True
            hotkeys.chord = talk
            if talk.mods == {"fn"}:
                say(FN_LINE.format(gesture=talk.gesture))
            else:
                line = HOLD_LINE if talk.gesture == "hold" else TOGGLE_LINE
                say(line.format(gesture=talk.gesture, keys=talk.describe()))
                # No Fn beside the chord. It was added on 2026-12-08 and taken off the
                # same day (Samar: "why do we need the function key here?"): the Mac
                # keeps the Windows workflow, ctrl+cmd for ctrl+win, and a default Fn
                # costs a macOS keyboard setting to keep the emoji picker away. Fn stays
                # one choice away, as the talk keys themselves (`chord: fn`).
    if isinstance(ask_text, str) and ask_text.strip():
        from .recorder import BUTTONS

        if ask_text in BUTTONS:
            from .buttons import button_hold

            ask = button_hold(hotkeys.presses, ask_text, ask=True)
            ask.start()
            hotkeys.ask_chord = ask
            say(ASK_LINE.format(keys=ask.describe()))
            mods = None
        else:
            mods, reason = parse_chord(ask_text)
        if hotkeys.ask_chord is None and mods is None:
            say(ASK_IGNORED_LINE.format(combo=_echo(ask_text), reason=reason))
        elif hotkeys.ask_chord is None and talk is not None and talk.mods == mods:
            say(ASK_IGNORED_LINE.format(combo=_echo(ask_text),
                                        reason="those are the talk keys"))
        elif hotkeys.ask_chord is None:
            # Always a hold, and a tap talks freely with the live voice:
            # `hotkey.ASK_ACTIONS`, spelled here because that module cannot load on a
            # Mac (decisions.md 2026-12-04; the Mac's tap since 2026-12-09).
            ask = MacChord(hotkeys.presses, mods, gesture="hold", action="ask",
                           end_action="ask-end", break_action="ask-break",
                           toggle_action="ask-toggle")
            ask.installed = True
            hotkeys.ask_chord = ask
            say(ASK_LINE.format(keys=ask.describe()))
    if hotkeys.chord is None and hotkeys.ask_chord is None and not hotkeys.chosen:
        hotkeys.detach()
        return None, helper
    if trace is not None:
        for chord in (hotkeys.chord, hotkeys.fn_chord, hotkeys.ask_chord):
            if chord is not None:
                chord.trace = trace
    return hotkeys, helper
