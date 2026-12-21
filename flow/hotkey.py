"""System-wide hotkeys via `RegisterHotKey` (stdlib ctypes).

tkinter can only see keystrokes when it has focus, and the whole point of a dictation
pill is that focus is somewhere else. `RegisterHotKey` needs a message loop on the
thread that registered, so registration lives on its own thread and presses are handed
back through a queue for the UI thread to drain — Tk must only ever be touched from the
thread that created it.

This is why no `keyboard`/`pynput` dependency is needed (R16).
"""

from __future__ import annotations

import collections
import ctypes
import queue
import threading
import time
from concurrent.futures import Future
from ctypes import wintypes

from .hold import (
    BREAK,
    DOUBLE_TAP,
    IDLE,
    LATCH,
    MOD_DOWN,
    MOD_UP,
    OTHER_DOWN,
    OTHER_UP,
    START,
    STOP,
    TOGGLE,
    Hold,
)
from .inject import INPUT_MARK

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Declared for the same reason as in inject.py: an undeclared ctypes signature passes
# and returns 32-bit ints, which silently corrupts 64-bit WPARAM/LPARAM values.
user32.RegisterHotKey.argtypes = [
    wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT
]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT
]
user32.GetMessageW.restype = ctypes.c_int
user32.PeekMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
]
user32.PeekMessageW.restype = wintypes.BOOL
user32.PostThreadMessageW.argtypes = [
    wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
]
user32.PostThreadMessageW.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
# What AltGr types on each installed keyboard layout — see `altgr_types`.
user32.GetKeyboardLayoutList.argtypes = [ctypes.c_int, ctypes.POINTER(wintypes.HKL)]
user32.GetKeyboardLayoutList.restype = ctypes.c_int
user32.MapVirtualKeyExW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.HKL]
user32.MapVirtualKeyExW.restype = wintypes.UINT
user32.ToUnicodeEx.argtypes = [
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_ubyte), wintypes.LPWSTR,
    ctypes.c_int, wintypes.UINT, wintypes.HKL,
]
user32.ToUnicodeEx.restype = ctypes.c_int
kernel32.LCIDToLocaleName.argtypes = [wintypes.DWORD, wintypes.LPWSTR, ctypes.c_int,
                                      wintypes.DWORD]
kernel32.LCIDToLocaleName.restype = ctypes.c_int

MOD_NOREPEAT = 0x4000
PM_NOREMOVE = 0x0000
ERROR_INVALID_THREAD_ID = 1444
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
WM_FLOW_STYLE = 0x0400 + 53
WM_FLOW_CAPTURE = 0x0400 + 54

from .shortcuts import (  # noqa: F401 - the shared table, re-exported
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    MOD_WIN,
    VK_SPACE,
    VK_RETURN,
    VK_ESCAPE,
    _MOD_NAMES,
    _VK_NAMES,
    _MOD_BITS,
    CHORD_NAMES,
    describe,
    describe_chord,
    VK_BACKSLASH,
    VK_SEMICOLON,
    VK_M,
    VK_Q,
    VK_S,
    VK_C,
    VK_V,
    VK_X,
    VK_Z,
    DEFAULT_BINDINGS,
    KEYS,
    IGNORED_LINE,
    BAD_BLOCK_LINE,
    MAX_ECHO,
    _echo,
    parse,
    parse_chord,
    overridden,
    person_bindings,
)


def _ensure_message_queue() -> None:
    """Force Windows to allocate this thread's message queue before `_ready.set()`."""
    peek = getattr(user32, "PeekMessageW", None)
    if peek is None:
        return
    try:
        msg = wintypes.MSG()
        peek(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
    except (AttributeError, OSError, TypeError, ValueError, ctypes.ArgumentError):
        pass


def _post_thread_message(tid: int | None, msg: int, wparam: int = 0, lparam: int = 0) -> bool:
    """Post a message to `tid`, retrying briefly if Windows has not spun up its queue yet."""
    if tid is None:
        return False
    post = getattr(user32, "PostThreadMessageW", None)
    if post is None:
        return False
    for attempt in range(5):
        ctypes.set_last_error(0)
        try:
            if post(tid, msg, wparam, lparam):
                return True
        except (OSError, TypeError, ValueError, ctypes.ArgumentError):
            return False
        if ctypes.get_last_error() != ERROR_INVALID_THREAD_ID or attempt == 4:
            return False
        time.sleep(0.01)
    return False


def _unhook(hook) -> None:
    if not hook:
        return
    unhook = getattr(user32, "UnhookWindowsHookEx", None)
    if unhook is None:
        return
    try:
        unhook(hook)
    except (AttributeError, OSError, TypeError, ValueError, ctypes.ArgumentError):
        pass


# These actions are opt-in on Windows. Ctrl+1 and Ctrl+2 switch browser tabs.
CAPTURE_ACTIONS = ("refine_once", "ask_once")


class Hotkeys:
    """Registers combos and reports presses by name.

    Each action gets an ordered list of alternatives, because a combo can already be
    owned by another process — measured on this machine, where ctrl+alt+space was taken
    and would otherwise have been a dead shortcut with no explanation.

    `overrides` is the `hotkeys` table from the profile, and it goes in *front* of those
    alternatives rather than in place of them: a person who picks a combo another app
    already owns must still end up with a working Flow, and the fallbacks are the only
    thing that can give them one. Anything unusable in there is refused and named in
    `ignored`, never applied and never silently dropped.
    """

    def __init__(self, bindings: dict[str, list[tuple[int, int]]],
                 overrides: dict | None = None) -> None:
        #: What the OS will be asked for, in order. A copy, because it is the shipped
        #: table with this person's choices inserted into it — mutating the caller's
        #: `DEFAULT_BINDINGS` would make the second `Hotkeys` of a process inherit the
        #: first one's overrides.
        names = {key.strip().lower() for key in (overrides or {}) if isinstance(key, str)}
        optional = {name: [] for name in CAPTURE_ACTIONS if name in names}
        self.bindings, self.ignored = overridden(overrides, {**bindings, **optional})
        #: action -> the binding this person chose for it, which is registered even
        #: when it collides with AltGr: a choice is a decision, and is said out loud
        #: rather than overruled (`altgr_lines`).
        self._chosen_by_person = person_bindings(overrides)
        # Ctrl+Shift+Esc belongs to Task Manager. Keep Cancel reachable when
        # another app also owns Ctrl+Alt+Esc.
        if "cancel" in self.bindings:
            self.bindings["cancel"].append((MOD_CONTROL | MOD_ALT | MOD_SHIFT, VK_ESCAPE))
        #: What registration said about AltGr, one line each, for the startup block:
        #: a shipped combo passed over for its fallback, or a chosen one kept despite
        #: the character it takes. Filled on the hotkey thread before `start` returns.
        self.altgr_lines: list[str] = []
        self.presses: queue.Queue[str] = queue.Queue()
        self._lock = threading.RLock()
        self.failed: list[str] = []
        #: action name -> the combo that actually registered, e.g. "ctrl+alt+space"
        self.chosen: dict[str, str] = {}
        #: The modifier-only `Chord`, once one has been installed, or None.
        #:
        #: It hangs here rather than being tracked separately because the pill already
        #: calls `hotkeys.stop()` on the way out and there is exactly one thing that
        #: should own the teardown of "global key input". A chord left installed after
        #: the window is gone is a hook the OS still calls into a dead interpreter.
        self._chord = None
        #: Ask's own chord (ctrl+alt+win), or None. It rides `chord`'s hook when there
        #: is one, and installs its own only when the talk chord is off — see
        #: `Chord.riders`.
        self._ask_chord = None
        self.button_hook = MouseHook(self.presses, on_listeners_changed=self._sync_button_hook)
        self._ids: dict[int, str] = {}
        self._next_id = 1
        self._style_keys: dict[str, str] = {}
        self._style_updates: queue.SimpleQueue = queue.SimpleQueue()
        self._rebinds = queue.SimpleQueue()
        self._tid: int | None = None
        self._started = False
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="hotkeys")

    @property
    def chord(self):
        return self._chord

    @chord.setter
    def chord(self, value) -> None:
        self.replace_chord(value)

    def replace_chord(self, new):
        """Replace `self.chord` while preserving/transferring any riding chords."""
        previous = self._chord
        riders = []
        if previous is not None and previous is not new:
            riders = list(getattr(previous, "riders", ()))
            if hasattr(previous, "riders"):
                previous.riders.clear()
            if isinstance(new, Chord):
                for rider in riders:
                    if rider is not new and rider not in new.riders:
                        new.riders.append(rider)
            else:
                for rider in riders:
                    if isinstance(rider, Chord) and not rider.installed:
                        rider._stopped = False
                        rider.start()
        if isinstance(new, Chord) and new.installed and isinstance(self._ask_chord, Chord):
            if self._ask_chord.installed:
                self._ask_chord.stop()
            self._ask_chord._stopped = False
            if self._ask_chord is not new and self._ask_chord not in new.riders:
                new.riders.append(self._ask_chord)
        elif (
            not isinstance(new, Chord)
            and isinstance(self._ask_chord, Chord)
            and self._ask_chord is not previous
            and self._ask_chord not in riders
            and not self._ask_chord.installed
        ):
            self._ask_chord._stopped = False
            self._ask_chord.start()
        self._chord = new
        return previous

    @property
    def ask_chord(self):
        return self._ask_chord

    @ask_chord.setter
    def ask_chord(self, value) -> None:
        self.replace_ask_chord(value)

    def replace_ask_chord(self, new):
        """Replace `self.ask_chord`, updating any riding attachment on `self.chord`."""
        previous = self._ask_chord
        talk = self._chord
        if previous is not None and previous is not new and hasattr(talk, "riders"):
            talk.riders = [rider for rider in talk.riders if rider is not previous]
        if isinstance(new, Chord) and isinstance(talk, Chord) and talk.installed:
            if new.installed:
                new.stop()
            new._stopped = False
            if new is not talk and new not in talk.riders:
                talk.riders.append(new)
        self._ask_chord = new
        return previous

    def _sync_button_hook(self) -> None:
        if not self._started:
            return
        listeners = list(self.button_hook.listeners)
        recording = self.button_hook.recording
        if not listeners and not recording:
            if self.button_hook.installed or self.button_hook._thread.is_alive():
                self.button_hook.stop()
            return
        want_mouse = recording or any(
            getattr(listener, "button", "") != "headset_call" for listener in listeners
        )
        want_keyboard = recording or any(
            getattr(listener, "button", "") == "headset_call" for listener in listeners
        )
        self.button_hook.ensure_started(mouse=want_mouse, keyboard=want_keyboard)

    def start(self, timeout: float = 2.0) -> bool:
        self._thread.start()
        if not self._ready.wait(timeout):
            self.stop()
            return False
        self._started = True
        self._sync_button_hook()
        return True

    def stop(self) -> None:
        self._started = False
        self.button_hook.stop()
        for chord in (self._chord, self.ask_chord):
            if chord is not None:
                chord.stop()
        if self._thread.is_alive():
            _post_thread_message(self._tid, WM_QUIT, 0, 0)
            if threading.current_thread() is not self._thread:
                self._thread.join(timeout=2.0)

    @property
    def hook(self):
        """The chord whose keyboard hook is running, or None.

        The one that knows whether a key went down since Flow last looked
        (`Chord.touched`) — which is what a correction after a Type paste stands on.
        A rider has no hook of its own, so it is never the answer.
        """
        for chord in (self._chord, self.ask_chord):
            if (isinstance(chord, Chord) or hasattr(chord, "touched")) \
                    and getattr(chord, "installed", False):
                return chord
        return None

    def drain(self) -> list[str]:
        out = []
        while True:
            try:
                out.append(self.presses.get_nowait())
            except queue.Empty:
                return out

    def rebind_capture(self, action: str, shortcut: str) -> bool:
        """Register on the owning thread before Home saves the shortcut."""
        if action not in CAPTURE_ACTIONS or self._tid is None:
            return False
        result = Future()
        self._rebinds.put((action, shortcut, result))
        if not _post_thread_message(self._tid, WM_FLOW_CAPTURE, 0, 0):
            result.cancel()
            return False
        try:
            return result.result(timeout=1.0)
        except TimeoutError:
            # Never apply a timed-out request later. If registration already
            # began, wait briefly for its actual result before giving up.
            if result.cancel():
                return False
            try:
                return result.result(timeout=1.0)
            except TimeoutError:
                return False

    def _register_capture(self, action: str, shortcut: str) -> bool:
        with self._lock:
            previous = next((key for key, name in self._ids.items() if name == action), None)
            if shortcut:
                binding, _ = parse(shortcut)
                if binding is None:
                    return False
                mods, vk = binding
                if self.chosen.get(action) == describe(mods, vk):
                    return True
                if not user32.RegisterHotKey(None, self._next_id, mods | MOD_NOREPEAT, vk):
                    return False
                self._ids[self._next_id] = action
                self._next_id += 1
                self.chosen[action] = describe(mods, vk)
            else:
                self.chosen.pop(action, None)
            if previous is not None:
                user32.UnregisterHotKey(None, previous)
                del self._ids[previous]
            if action in self.failed:
                self.failed.remove(action)
            return True

    def rebind_styles(self, style_keys: dict[str, str]) -> None:
        snapshot = dict(style_keys)
        with self._lock:
            self._style_keys = snapshot
            self._style_updates.put(snapshot)
        _post_thread_message(self._tid, WM_FLOW_STYLE, 0, 0)

    def _register_style_keys(self) -> None:
        from .shortcuts import with_style_keys

        with self._lock:
            style_keys = dict(self._style_keys)
            while not self._style_updates.empty():
                try:
                    style_keys = self._style_updates.get_nowait()
                except queue.Empty:
                    break
            self._style_keys = dict(style_keys)
            for ident, action in list(self._ids.items()):
                if action.startswith("style:"):
                    user32.UnregisterHotKey(None, ident)
                    self._ids.pop(ident, None)
                    self.chosen.pop(action, None)
            self.failed = [name for name in self.failed if not name.startswith("style:")]
            for action, alternatives in with_style_keys({}, style_keys).items():
                mods, vk = alternatives[0]
                if user32.RegisterHotKey(None, self._next_id, mods | MOD_NOREPEAT, vk):
                    self._ids[self._next_id] = action
                    self.chosen[action] = describe(mods, vk)
                    self._next_id += 1
                else:
                    self.failed.append(action)

    def _run(self) -> None:
        self._tid = kernel_thread_id()
        types: dict[int, tuple[str, str] | None] = {}
        with self._lock:
            for name, alternatives in self.bindings.items():
                for mods, vk in alternatives:
                    if mods & MOD_CONTROL and mods & MOD_ALT:
                        # Ctrl+Alt *is* AltGr: registering it takes whatever AltGr+key types
                        # on this machine's layouts away for as long as Flow runs.
                        if vk not in types:
                            types[vk] = altgr_types(vk)
                        clash = types[vk]
                        if clash is not None:
                            combo = describe(mods, vk)
                            if self._chosen_by_person.get(name) == (mods, vk):
                                self.altgr_lines.append(ALTGR_KEPT_LINE.format(
                                    action=name, combo=combo, key=_key_name(vk),
                                    char=_spell(clash[0]), layout=clash[1]))
                            else:
                                self.altgr_lines.append(ALTGR_SKIPPED_LINE.format(
                                    action=name, combo=combo, key=_key_name(vk),
                                    char=_spell(clash[0]), layout=clash[1]))
                                continue
                    if user32.RegisterHotKey(None, self._next_id, mods | MOD_NOREPEAT, vk):
                        self._ids[self._next_id] = name
                        self.chosen[name] = describe(mods, vk)
                        self._next_id += 1
                        break
                else:
                    # Every alternative is owned by another app. Report it rather than
                    # leaving the user wondering why a shortcut silently does nothing.
                    self.failed.append(name)
        _ensure_message_queue()
        self._ready.set()

        try:
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    with self._lock:
                        name = self._ids.get(msg.wParam)
                    if name:
                        self.presses.put(name)
                elif msg.message == WM_FLOW_CAPTURE:
                    while not self._rebinds.empty():
                        action, shortcut, result = self._rebinds.get()
                        if result.set_running_or_notify_cancel():
                            result.set_result(self._register_capture(action, shortcut))
                elif msg.message == WM_FLOW_STYLE:
                    self._register_style_keys()
        finally:
            with self._lock:
                for i in list(self._ids):
                    user32.UnregisterHotKey(None, i)
                self._ids.clear()
            self._tid = None


def kernel_thread_id() -> int:
    return kernel32.GetCurrentThreadId()


# -- AltGr ------------------------------------------------------------------
#
# On a keyboard with AltGr, Windows sends the key as **left Ctrl plus right Alt**. So a
# `RegisterHotKey` for ctrl+alt+<key> is also AltGr+<key> — and on a German keyboard
# AltGr+Q is @, on a Hungarian one AltGr+V is @ and AltGr+M is <, on US-International
# AltGr+Q is ä. A global shortcut on any of those takes the character away for as long as
# Flow runs, and on quit's combo, typing an email address closes Flow.
#
# Which keys are dangerous depends on the layouts a person has installed, not on a table
# written here, so it is asked of Windows at registration: `ToUnicodeEx` with Ctrl and
# Alt held, once per layout in `GetKeyboardLayoutList`. A shipped ctrl+alt alternative
# that types something on any of them is passed over for the next one — every action has
# a ctrl+shift fallback, which AltGr cannot reach — and the startup block says which and
# why. A combo the person chose in `profile.json` is registered anyway and warned about:
# their choice, their keyboard, and now their information. On a machine whose layouts
# have no AltGr (US, UK without the extended keys) nothing changes at all.

#: The keyboard state AltGr leaves behind: left Ctrl and right Alt, and the two generic
#: codes that report them.
_ALTGR_KEYS = (0x11, 0xA2, 0x12, 0xA5)  # VK_CONTROL, VK_LCONTROL, VK_MENU, VK_RMENU
_MAPVK_VK_TO_VSC = 0
#: `ToUnicodeEx`'s "leave the keyboard state alone" (Windows 10 1607 on). Without it,
#: asking about a dead key would leave its accent pending on the thread that asked.
_TU_KEEP_STATE = 0x4
#: What `altgr_types` reports for a key that is a dead key under AltGr: it types nothing
#: on its own, and an accent onto the next letter — which is still a key in use.
DEAD_KEY = "dead"

#: The two things registration can say about AltGr, ASCII only for the reason
#: `TestEveryRefusalIsOneAsciiLine` gives: the character is named, never printed raw.
ALTGR_SKIPPED_LINE = ("hotkey  {action:8s} not {combo} - AltGr+{key} types {char} "
                      "on the {layout} keyboard")
ALTGR_KEPT_LINE = ("hotkey  {action:8s} {combo} kept as chosen - AltGr+{key} "
                   "({char}, {layout}) runs it too")


def installed_layouts() -> list:
    """The keyboard layouts this person has installed, as HKLs. [] when Windows will not
    say, which reads as "no AltGr anywhere" — the behaviour before this check existed."""
    get = getattr(user32, "GetKeyboardLayoutList", None)
    if get is None:
        return []
    try:
        count = get(0, None)
        if count <= 0:
            return []
        found = (wintypes.HKL * count)()
        got = get(count, found)
        return [found[i] for i in range(min(count, max(0, got)))]
    except (OSError, TypeError, ValueError, ctypes.ArgumentError):
        return []


def layout_name(hkl) -> str:
    """A layout's language as Windows names it — "de-DE" — for the startup line."""
    lang = int(hkl or 0) & 0xFFFF
    buf = ctypes.create_unicode_buffer(85)
    try:
        if kernel32.LCIDToLocaleName(lang, buf, len(buf), 0):
            return buf.value
    except (OSError, AttributeError, ctypes.ArgumentError):
        pass
    return f"0x{lang:04x}"


def altgr_types(vk: int) -> tuple[str, str] | None:
    """What AltGr+`vk` types on one of this machine's keyboard layouts, and that layout's
    name — or None when it types nothing on any of them.

    A plain space is not counted: a layout that maps AltGr+Space to a space loses
    nothing to a shortcut. A non-breaking space is — French typography uses it — and so
    is a dead key, which types an accent onto the next letter.
    """
    to_unicode = getattr(user32, "ToUnicodeEx", None)
    scan_of = getattr(user32, "MapVirtualKeyExW", None)
    if to_unicode is None or scan_of is None:
        return None
    state = (ctypes.c_ubyte * 256)()
    for key in _ALTGR_KEYS:
        state[key] = 0x80
    for hkl in installed_layouts():
        buf = ctypes.create_unicode_buffer(8)
        try:
            scan = scan_of(vk, _MAPVK_VK_TO_VSC, hkl)
            got = to_unicode(vk, scan, state, buf, len(buf), _TU_KEEP_STATE, hkl)
        except (OSError, TypeError, ValueError, ctypes.ArgumentError):
            continue
        if got < 0:
            return DEAD_KEY, layout_name(hkl)
        text = buf.value[:got] if got > 0 else ""
        if text and text != " " and all(ch >= " " and ch != "\x7f" for ch in text):
            return text, layout_name(hkl)
    return None


def _spell(char: str) -> str:
    """A character as an ASCII startup line can say it."""
    if char == DEAD_KEY:
        return "an accent (a dead key)"
    if char == " ":
        return "a non-breaking space"
    if char.isascii() and char.isprintable():
        return char
    return " ".join(f"U+{ord(ch):04X}" for ch in char)


def _key_name(vk: int) -> str:
    return _VK_NAMES.get(vk, f"vk{vk:#x}")


# -- the modifier-only chord ------------------------------------------------
#
# `RegisterHotKey` cannot express "ctrl+win, and no third key". It takes a virtual key
# and there is no VK for "nothing" — so every combo above the fold has to end in a key
# somebody presses with their other hand. That third key is the whole complaint: ctrl,
# shift and win sit together at the bottom-left and are one *shape*, while ctrl+shift+z
# is a shape plus a reach.
#
# Which leaves the low-level keyboard hook, and R16 said no to exactly that — no
# `keyboard`, no `pynput`, nothing sitting on the global input path. This narrows R16
# rather than reversing it, and the narrowing is the thing to check when reading:
#
#   **It never learns which key you pressed.** `vkCode` is compared against `_CHORD_VKS`
#   — eleven modifier constants — and against nothing else. A key that is not in that set
#   sets a *boolean*. It is not stored, not logged, not compared to anything, and does
#   not leave the callback. That is a materially smaller claim than "Flow can see your
#   keystrokes", and it is small enough to audit in one sitting, which is the point.
#
#   **It is allocation-free on the hot path.** This callback runs on the input path of
#   every keystroke on the machine, and a slow one makes *all* typing feel late — the
#   worst possible failure for a dictation tool, because it would look like the OS. So
#   the steady state is integer comparisons and attribute writes. The one allocation is
#   `presses.put`, which happens when the chord actually fires.
#
#   **It never swallows anything.** `CallNextHookEx` is called on every event, including
#   the ones that fire the chord. Ctrl and Win are real keys with real jobs and Flow does
#   not get to keep them.
#
# **Why the "some other key" flag is correctness and not only privacy.** Windows already
# uses ctrl+win as a *prefix*: ctrl+win+d makes a virtual desktop, ctrl+win+left and
# +right switch between them. Every one of those presses a third key, so requiring a
# clean release — both modifiers held, nothing else touched, then let go — is what keeps
# switching desktops from also starting dictation. It is the same flag serving both ends.
#
# Start never opens on the release either, and that is Windows' own rule rather than
# something arranged here: the Start menu comes up on a Win keyup only when Win was
# pressed alone, and holding Ctrl is already enough to suppress it.

WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105

VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
VK_LWIN, VK_RWIN = 0x5B, 0x5C
VK_LSHIFT, VK_RSHIFT = 0xA0, 0xA1
VK_LCONTROL, VK_RCONTROL = 0xA2, 0xA3
VK_LMENU, VK_RMENU = 0xA4, 0xA5

#: vk -> which modifier name it is. The hook reads `vkCode` against this and nothing
#: else; see the block above for why that sentence is the design and not a detail.
#:
#: Both the generic constants (`VK_CONTROL`) and the sided ones (`VK_LCONTROL`) are in
#: here because the hook is fed the *sided* code for a physical press, while an injected
#: keystroke — `SendInput`, which `flow/inject.py` itself uses — may carry the generic
#: one. Listening for only one of the two would make the chord's behaviour depend on
#: whether a human or a program pressed it.
_CHORD_VKS: dict[int, str] = {
    VK_CONTROL: "ctrl", VK_LCONTROL: "ctrl", VK_RCONTROL: "ctrl",
    VK_LWIN: "win", VK_RWIN: "win",
    VK_SHIFT: "shift", VK_LSHIFT: "shift", VK_RSHIFT: "shift",
    VK_MENU: "alt", VK_LMENU: "alt", VK_RMENU: "alt",
}

#: The shipped chord — two modifiers, one hand, no reach, which is the entire reason
#: this code path exists rather than a sixth entry in `DEFAULT_BINDINGS` — lives in
#: `flow/profile.py` as `CHORD_DEFAULT`, because that module can be imported on a Mac
#: and this one cannot. What a chord *means* is judged here; what it defaults to is
#: written there, the same split `hotkeys` already uses.

#: The two gestures a chord can be. `"hold"` is push-to-talk — press to start capturing,
#: speak while it is down, release to send what was said. `"toggle"` is the original:
#: a clean press-and-release starts hands-free listening, and the next one stops it.
#:
#: Both ship because they are good at different things and neither replaces the other.
#: A hold is the better gesture for a sentence — it needs no decision about when you are
#: finished, and it cannot leave a microphone running. A toggle is the only one of the
#: two that survives a paragraph, a long thought with pauses in it, or a pair of hands
#: that cannot hold two keys down for a minute. Shipping only the hold, which is what
#: this did first, took the second case away from everybody who had it.
GESTURES = ("hold", "toggle")

#: **A no-op, and its being a function is the whole point.**
#:
#: `hold.Hold` skips its entire tap path when neither callback is set — measured at
#: `hold.py:348`, which returns early rather than doing the arithmetic. The callbacks are
#: therefore the switch: setting one is what turns the tap question on.
#:
#: **`LATCH` is what asks, and one press is the gesture.** This was `on_double_tap`,
#: on the reasoning that a single tap made "the fast way in" and "the deliberate way in"
#: the same gesture wearing two names: someone reaching for a double tap got a toggle
#: that had already fired before they finished the first tap.
#:
#: That reasoning was sound and the gesture still could not be made, because a trace off
#: the owner's own machine said why: of 74 deliberate presses the median hold was
#: **626 ms** and only 28% came in under `TAP_MAX_MS` (400). A two-modifier tap on that
#: keyboard is a ~600 ms press, so most presses were classified as *sentences*, and a
#: double tap is two of those inside a 500 ms window — which no hand produces twice in a
#: row. It was never a race; the gesture asked for something the timing rules classified
#: against, and widening the pairing window (the previous commit) could not change that.
#:
#: One press has no window to miss. Holding past `TAP_MAX_MS` is still a sentence, so the
#: two gestures stay distinct by *duration* rather than by count — a rule a hand can
#: satisfy where two presses inside half a second is one it cannot.
#:
#: So this function still does nothing at all: the effect is dispatched from the value
#: `Hold` *returns*, not from here, because the callback runs inside `feed` before the
#: caller has queued anything, and wiring it here put `toggle` between `talk` and
#: `talk-end`. The function exists to be not-`None`, which is the switch `Hold` reads.
def _tap_enabled() -> None:
    """Present so `Hold` will do the tap arithmetic. Deliberately does nothing."""
GESTURE_DEFAULT = "hold"

#: Said when the hook cannot be installed. Shaped like the `hotkey` lines beside it,
#: because that block is where somebody looks when a shortcut is dead — and unlike a
#: taken combo, this one has a working answer to point at.
CHORD_UNAVAILABLE = ("chord   unavailable (keyboard hook refused); "
                     "the toggle hotkey still works")

#: Said when the `chord` value in profile.json could not be read. Same shape as
#: `IGNORED_LINE` and for the same reason: a setting that silently reverts is
#: indistinguishable from one that never saved (P2).
CHORD_IGNORED_LINE = "chord   in profile.json ignored: {combo} - {reason}"

#: Ask's chord, in the same block (decisions.md 2026-09-23, "Ask's own hold"). The
#: action names are the talk chord's with "ask" in front, so the surfaces can tell
#: which hand is down: `ask` starts a hold that always asks, `ask-end` sends the
#: question, `ask-break` is Windows meaning something else.
#: `toggle_action` is `ask-toggle`: a tap of Ask's chord talks freely with the live
#: voice (decisions.md 2026-12-04). It did nothing from 2026-11-24, when it stopped
#: switching hands-free on, which belongs to the talk chord alone and only dictates;
#: the session refuses the tap silently when the live voice is off, so a brushed key
#: still opens no microphone.
ASK_ACTIONS = {"action": "ask", "end_action": "ask-end", "break_action": "ask-break",
               "toggle_action": "ask-toggle"}
ASK_CHORD_LINE = "chord   ask      {keys}  (hold to ask, release to send the question)"
ASK_CHORD_IGNORED_LINE = "chord   ask_chord in profile.json ignored: {combo} - {reason}"
ASK_CHORD_UNAVAILABLE = ("chord   ask unavailable (keyboard hook refused); "
                         "tap the pill to Ask instead")


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        # ULONG_PTR, read as the integer it is: Flow's own keystrokes carry
        # `inject.INPUT_MARK` here, and nobody else's do.
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_HOOKPROC = ctypes.WINFUNCTYPE(
    wintypes.LPARAM, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
)

user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int, _HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD
]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = [
    wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
]
user32.CallNextHookEx.restype = wintypes.LPARAM


class Chord:
    """Fires `action` when `mods` are held together and released with nothing else hit.

    Writes into a queue the caller owns — `Hotkeys.presses` in practice — so the session
    drains one stream and cannot tell a chord from a registered combo. The chord is a
    second *way in*, not a second thing to handle, and every consumer downstream already
    knows what "toggle" means.
    """

    def __init__(self, presses, mods=frozenset({"ctrl", "win"}),
                 action: str = "talk", warm_action: str = "warm",
                 end_action: str = "talk-end", break_action: str = "talk-break",
                 gesture: str = None, toggle_action: str = "toggle") -> None:
        self.presses = presses
        self.mods = mods
        #: Put when the chord forms: start capturing, the hold is the utterance.
        self.action = action
        #: Put immediately before `action`, so the models load during the hold rather
        #: than inside the first sentence. `Session.warm` carries that argument in full.
        self.warm_action = warm_action
        #: Put when a chord modifier is released and the hold was clean — stop, and send
        #: what was said.
        self.end_action = end_action
        #: Put when a third key lands *during* a hold that had already started. Windows
        #: owns `ctrl+win+d` and `ctrl+win+arrow`, so this is the common case and not the
        #: exotic one, and it has to stop the capture the press-down opened. Distinct
        #: from `end_action` because what happens to the audio differs: this one does not
        #: paste, and the session decides between dropping it and keeping it on screen
        #: based on how much of it there is.
        self.break_action = break_action
        #: Which gesture this chord *is* — `"hold"` for push-to-talk, `"toggle"` for the
        #: press-and-release that starts and stops hands-free listening.
        #:
        #: **A plain attribute, read inside the hook, so it can be changed at runtime.**
        #: Rebuilding the `Chord` to switch would mean tearing down a `WH_KEYBOARD_LL`
        #: hook and installing another one, which is the one operation in this file the
        #: OS is entitled to refuse — and being refused *while changing a setting* would
        #: leave somebody with no chord at all and no obvious way back. One string
        #: assignment cannot fail.
        #:
        #: The two are genuinely different gestures rather than one with a flag, and the
        #: reason they are both here is that they are good at different things: a hold is
        #: better for a sentence, and a toggle is the only one of the two that works for
        #: a paragraph, a phone call, or anybody who cannot hold two keys down.
        self.gesture = gesture if gesture in GESTURES else GESTURE_DEFAULT
        #: What a `"toggle"` chord puts, on the release and nowhere else. Kept separate
        #: from `action` so the two gestures do not have to agree about a word: a hold
        #: starts capture and a toggle flips it, and calling both "talk" would make the
        #: dispatch table lie about one of them.
        self.toggle_action = toggle_action
        #: Read on every feed, because a tap is a *duration* and a duration is a clock.
        #:
        #: `hold.Hold` is handed this rather than reading `time` itself, for the reason
        #: its own `feed` documents: a test drives the timing rules without sleeping.
        #: One function attribute rather than a `time.monotonic()` call on the input
        #: path of every keystroke on the machine, which is the rule the rest of this
        #: file is written around — a swap here is what makes that possible.
        self.clock = time.monotonic
        self.installed = False
        self._stopped = False
        #: Which of `mods` are down right now. A set is the honest shape and the wrong
        #: one here — this is touched on the input path of every keystroke on the
        #: machine, so it is a plain dict of name -> bool, written in place.
        self._down = {name: False for name in mods}
        #: True once a key outside `mods` went down while the chord was forming. The only
        #: thing this file ever learns about that key.
        self._other = False
        #: The modifiers this chord does *not* want, and whether each is held right now.
        #:
        #: Tracked separately from `_other` because the two answer different questions,
        #: and one flag answering both got it wrong in exactly one direction. `_other` is
        #: "was something pressed *during* this hold", and it has to reset when the chord
        #: forms — otherwise holding Ctrl to click a link, tapping a key, then adding Win
        #: would be refused for a keystroke that had nothing to do with the chord. But a
        #: modifier that is *still down* when the chord forms is not history, it is part
        #: of the shape: ctrl+shift+win is a different chord from ctrl+win, and telling
        #: them apart means asking what is held, not what was pressed.
        #:
        #: Only modifiers get this treatment, and that is the privacy line holding: a
        #: modifier's identity is already in `_CHORD_VKS`, while every other key on the
        #: board still collapses to the single boolean above.
        self._extra = {name: False for name in CHORD_NAMES if name not in mods}
        #: True while every modifier in `mods` is held. Latched rather than recomputed so
        #: that releasing them one at a time still fires exactly once.
        self._armed = False
        #: True between the press-down that started capturing and whatever ends it — a
        #: release, or a third key. Separate from `_armed` because a hold that formed
        #: with an unwanted modifier already down arms without ever starting, and the end
        #: has to know whether there is anything to end. Nothing about it is a keystroke:
        #: it is the same single boolean `_other` is, and for the same reason.
        self._talking = False
        #: The extracted state machine, and the reason this `_feed` below is short.
        #:
        #: **`Chord` keeps its own booleans and `Hold` keeps its own, deliberately.**
        #: `test_chord.py` asserts the exact field set of this object
        #: (`test_the_only_fields_it_has_are_the_ones_the_state_machine_needs`) and
        #: pokes `_down`, `_armed` and `_talking` directly from three modules, so
        #: making those properties over a `Hold` would have meant rewriting the suite
        #: that is holding the extraction honest. Instead `Hold` is fed and its *verdict*
        #: is read, and the booleans here are written to agree — `_sync` is the one
        #: place that does it, so there is no second copy of a rule anywhere.
        #:
        #: What this buys is the thing `hold.py` exists for: every decision below now
        #: has a copy that runs on the macOS leg, and this equivalence test is what says
        #: the two agree. What it costs is one attribute per chord and one dict copy per
        #: key event on the input path, which is why `_sync` writes only the three
        #: fields that changed rather than re-deriving them.
        #: A chord with no `toggle_action` has no tap. Ask's chord had none from
        #: 2026-11-24 (its quick tap used to switch hands-free on *and* turn the pill to
        #: Ask, so a hand that brushed it found the microphone open with nothing said);
        #: since 2026-12-04 its tap talks freely, and only with the live voice on.
        self._hold = Hold(self.mods, gesture=self.gesture,
                          on_latch=_tap_enabled if self.toggle_action else None)
        #: **Where the machine's verdict goes, when something is listening.** A callable
        #: taking `Diag.write`'s shape, or None. Set from `__main__` because this object
        #: is built before the session is, and the trace is a property of the run rather
        #: than of the chord.
        #:
        #: **It records the machine's *decisions*, never a key.** `effect=`, `armed=`,
        #: `other=` are all derived state; the virtual key code is deliberately not among
        #: them, because "Flow cannot tell you what you typed" is a property this file
        #: argues for in `Chord` and it would be odd to break it in its own trace. The
        #: question a stuck gesture actually needs answered — *did the hook see two taps,
        #: and what did it decide* — is answerable without one.
        self.trace = None
        #: The state the last chord line recorded, so a repeat that changed nothing is
        #: not written again (see `_on_event`).
        self._traced: tuple | None = None
        #: Chords fed by *this* chord's hook rather than one of their own — Ask's
        #: ctrl+alt+win riding the talk chord's ctrl+win. One hook on the input path of
        #: every keystroke is the cost R16 was narrowed to accept; two would be twice the
        #: work per key for the same thing seen twice. A rider sees exactly what its host
        #: sees — the virtual key, compared against `_CHORD_VKS` — and nothing more.
        self.riders: list = []
        #: True once a key outside the modifiers went down that Flow did not send, since
        #: the surface last set it False. The one other thing this hook keeps, and it is
        #: the same shape as `_other`: a boolean, never which key. A correction after a
        #: Type paste stands on it — taking back the characters Flow put in a window is
        #: only safe while nobody has typed there since (`inject.INPUT_MARK` is how
        #: Flow's own keystrokes are told apart).
        self.touched = False
        #: True while a shortcut of Flow's own is being held down, as far as the surface
        #: has said (`CompactPill._rewrite_last`). `RegisterHotKey` keeps that key - no
        #: window receives it, however long it repeats - so while this is set a key
        #: going down is not `touched`. The first key to come *up* clears it, whichever
        #: key that is: this hook still compares a key against the modifiers and
        #: nothing else, so it cannot know the shortcut's own key and does not need to.
        #: If its key came up, nothing more goes down; if a modifier did, what follows
        #: is no longer the shortcut and counts again.
        self.own_key = False
        self._hook = None
        self._tid = None
        self._ready = threading.Event()
        #: The callback is handed to the OS, which does not keep a Python reference to
        #: it. Without this attribute it would be collected while still installed, and
        #: the process would die inside a keystroke somewhere unrelated.
        self._proc = _HOOKPROC(self._on_key)
        self._thread = threading.Thread(target=self._run, daemon=True, name="chord")

    def start(self, timeout: float = 2.0) -> bool:
        # A standalone Ask hook may have spent a turn riding Dictate's hook.
        if self._thread.ident is not None:
            if self._thread.is_alive():
                return self.installed and not self._stopped
            self._ready.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="chord")
        self._stopped = False
        self._thread.start()
        if not self._ready.wait(timeout) or not self.installed:
            self.stop()
            return False
        return True

    def _install(self):
        """Ask for the hook, and treat every way of not getting one the same.

        `SetWindowsHookExW` answers NULL when the OS refuses — policy, another process,
        a desktop this one cannot reach into. It is *also* the call that would raise if
        this build ever ran somewhere the symbol is missing. Both are the same event to
        everyone upstream: there is no chord, the registered toggle still works, and the
        startup block says so on one line.
        """
        try:
            return user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, None, 0)
        except (AttributeError, OSError, ValueError):
            return None

    def stop(self) -> None:
        self._stopped = True
        if self._thread.is_alive():
            _post_thread_message(self._tid, WM_QUIT, 0, 0)
            if threading.current_thread() is not self._thread:
                self._thread.join(timeout=2.0)
        if self._hook:
            _unhook(self._hook)
            self._hook = None
        self.installed = False

    def describe(self) -> str:
        return describe_chord(self.mods)

    def _on_key(self, code, wparam, lparam):
        # Negative `code` means "pass it on without looking", and it is not advice.
        if code >= 0:
            info = ctypes.cast(lparam, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
            vk = info.vkCode
            self._feed(wparam, vk)
            for rider in list(self.riders):
                rider._feed(wparam, vk)
            if wparam == WM_KEYDOWN or wparam == WM_SYSKEYDOWN:
                if (vk not in _CHORD_VKS and info.dwExtraInfo != INPUT_MARK
                        and not self.own_key):
                    self.touched = True
            elif self.own_key:
                # Something came up: Flow's own shortcut is not held any more.
                self.own_key = False
        return user32.CallNextHookEx(self._hook, code, wparam, lparam)

    #: The effect words `hold.Hold` answers with, and what this chord puts for each.
    #:
    #: `START` is the only one that is not one put: the warm and then the capture, in
    #: that order, and the order is the feature — a model load must never land inside the
    #: first sentence.
    #:
    #: **`LATCH` is `toggle_action`, and one press is the gesture.** This was
    #: `DOUBLE_TAP` with `LATCH` unmapped, on the reasoning that a single tap made "the
    #: fast way in" and "the deliberate way in" the same gesture wearing two names — so a
    #: lone tap reported nothing at all, and the shipped gesture was two taps.
    #:
    #: That is gone, for the measured reason set out at `_tap_enabled`: a median
    #: deliberate hold of 626 ms against a 400 ms tap window meant two presses inside
    #: 500 ms was not a gesture the hand produced. One press has no window to miss, and a
    #: press past `TAP_MAX_MS` is still a sentence — so the two stay distinct by duration
    #: rather than by count.
    #:
    #: `DOUBLE_TAP` stays mapped: `Hold` still emits it for anything that registers
    #: `on_double_tap`, and a rider that wants the pair can have it. Unmapping it would
    #: have made that path silently fall through to no word at all.
    #:
    #: Dispatched from the effect, not from the callback. Measured, not assumed: the
    #: callback runs *inside* `Hold.feed`, so wiring it put `toggle` on the queue between
    #: `talk` and `talk-end` — the draft closed by the wrong word.
    _EFFECTS = {START: None, STOP: "end_action", BREAK: "break_action",
                TOGGLE: "toggle_action", LATCH: "toggle_action",
                DOUBLE_TAP: "toggle_action", IDLE: None}

    def _feed(self, wparam, vk) -> None:
        """One key event, against this chord's shape.

        Split from `_on_key` so a rider can be fed by its host's hook: the hook is the
        OS's business and there is one of it; the shape is each chord's own.

        **This is a translation, not a state machine.** Every decision below used to be
        spelled out here, and every one of them is now `hold.Hold`'s, which is a module
        that imports nothing but the standard library — so the part of Flow that is
        genuinely hard to get right is finally the part the macOS leg can run. What is
        left is the part that genuinely is Win32: which virtual key is which modifier,
        and what the words on the queue are called.
        """
        if self._stopped:
            return
        # Mirrored rather than read from the machine, because `self.gesture` is a plain
        # attribute precisely so that switching it at runtime is one assignment that
        # cannot fail — `Chord`'s own docstring argues for it. A property over
        # `Hold.gesture` would put a setter on the input path of every keystroke, and
        # would move `gesture` out of `vars(self)`, which is a field this file's own
        # suite holds to an exact list.
        self._hold.gesture = self.gesture
        name = _CHORD_VKS.get(vk)
        #: **A reading for every event except the release of an ordinary key.**
        #:
        #: The bug this replaces is worth recording, because it was green in every test
        #: and dead on every machine: `Hold` timestamps the *press* (`armed_at`), and a
        #: clock read only on the release left `armed_at` at 0.0, so a real 150 ms tap
        #: computed as `time.monotonic()` — about four hours — and no tap could ever
        #: latch. A test whose fake clock also starts at zero cannot see it, which is
        #: the whole argument for handing `Hold` the clock rather than letting it read
        #: one: the seam is where a test has to be honest about where time starts.
        #:
        #: `OTHER_UP` is the one event that provably needs no reading — `Hold` answers it
        #: `(IDLE,)` without writing a timestamp or comparing one — so ordinary typing,
        #: which is most of the input path, skips the call. Everything else is read,
        #: because everything else can stamp a time or judge one.
        up = wparam == WM_KEYUP or wparam == WM_SYSKEYUP
        now = 0.0 if (up and name is None) else self.clock()

        if wparam == WM_KEYDOWN or wparam == WM_SYSKEYDOWN:
            # A modifier this chord wants, one it does not, and every other key on the
            # board, are three different events. `Hold` decides which is which from the
            # name alone — it is given the same `_CHORD_VKS` answer Win32 gave — so this
            # side does not have to know which of the three it is looking at.
            event = OTHER_DOWN if name is None else MOD_DOWN
            effects = self._hold.feed(event, name, now)
        elif up:
            event = OTHER_UP if name is None else MOD_UP
            effects = self._hold.feed(event, name, now)
        else:
            effects = ()

        self._sync()
        if self.trace is not None and effects:
            # Idle key repeats leave the chord unchanged and can fill the trace
            # before the first holds of a run can be diagnosed.
            if not (effects == (IDLE,) and self._traced is not None
                    and self._armed is self._traced[0]
                    and self._other is self._traced[1]
                    and self._talking is self._traced[2]
                    and round(self._hold.last_tap_at, 3) == self._traced[3]):
                last_tap = round(self._hold.last_tap_at, 3)
                reading = (self._armed, self._other, self._talking, last_tap)
                if tuple(effects) != (IDLE,) or reading != self._traced:
                    self._traced = reading
                    self.trace("chord", effect=".".join(effects), armed=self._armed,
                               other=self._other, talking=self._talking, last_tap=last_tap)
        for effect in effects:
            if effect == START:
                self.presses.put(self.warm_action)
                self.presses.put(self.action)
                continue
            action = self._EFFECTS.get(effect, "")
            if action:
                self.presses.put(getattr(self, action))

    def _sync(self) -> None:
        """Copy the machine's verdict into the fields this file and its suite read.

        The three booleans and the two dicts, in place, every event. `Chord` holds them
        because the suite, `test_talk.py` and `test_ask_chord.py` all read `_down`,
        `_armed` and `_talking` directly, and a property over the machine would have
        meant rewriting the tests that hold the extraction honest. The duplication is
        deliberate and it is confined to this one function: `Hold` decides, this copies,
        and there is no third place where a rule is written down.
        """
        machine = self._hold
        self._down = machine.down
        self._extra = machine.extra
        self._armed = machine.armed
        self._other = machine.other
        self._talking = machine.talking

    def _run(self) -> None:
        self._tid = kernel_thread_id()
        try:
            # `hMod` NULL with a thread id of 0 is the documented shape for a low-level
            # hook: unlike the other WH_ hooks it is not injected into other processes,
            # so it needs no module handle and the callback stays on this thread.
            self._hook = self._install()
            self.installed = bool(self._hook)
            _ensure_message_queue()
        finally:
            # Set in `finally` and not after, because `start()` is *waiting* on it. An
            # exception on the line above would otherwise leave the launch blocked for
            # the full timeout and then report "unavailable" for a reason nobody could
            # find — the traceback goes to a daemon thread's stderr, which on a windowed
            # build is nowhere at all.
            self._ready.set()
        if not self._hook:
            self._tid = None
            return
        try:
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            _unhook(self._hook)
            self._hook = None
            self.installed = False
            self._tid = None


# -- mouse and headset holds ---------------------------------------------------------

WH_MOUSE_LL = 14
WM_LBUTTONDOWN, WM_RBUTTONDOWN = 0x0201, 0x0204
WM_MBUTTONDOWN, WM_MBUTTONUP = 0x0207, 0x0208
WM_XBUTTONDOWN, WM_XBUTTONUP = 0x020B, 0x020C
VK_MEDIA_PLAY_PAUSE = 0xB3
_WATCHED_MOUSE_MSGS = frozenset({
    WM_LBUTTONDOWN, WM_RBUTTONDOWN,
    WM_MBUTTONDOWN, WM_MBUTTONUP,
    WM_XBUTTONDOWN, WM_XBUTTONUP,
})
_WATCHED_KEY_MSGS = frozenset({WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP})


def headset_event(message: int, virtual_key: int) -> tuple[str, str] | None:
    if virtual_key != VK_MEDIA_PLAY_PAUSE:
        return None
    if message in (WM_KEYDOWN, WM_SYSKEYDOWN):
        return "b", "headset_call"
    if message in (WM_KEYUP, WM_SYSKEYUP):
        return "B", "headset_call"
    return None


def button_event(message: int, mouse_data: int = 0) -> tuple[str, str] | None:
    if message == WM_LBUTTONDOWN:
        return "b", "mouse1"
    if message == WM_RBUTTONDOWN:
        return "b", "mouse2"
    if message in (WM_MBUTTONDOWN, WM_MBUTTONUP):
        return ("b" if message == WM_MBUTTONDOWN else "B"), "mouse3"
    if message in (WM_XBUTTONDOWN, WM_XBUTTONUP):
        button = "mouse4" if (mouse_data >> 16) == 1 else "mouse5"
        return ("b" if message == WM_XBUTTONDOWN else "B"), button
    return None


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _BoundedEventQueue:
    """Non-blocking bounded queue that keeps the most recent events."""

    def __init__(self, maxlen: int = 16) -> None:
        self._items: collections.deque = collections.deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def put(self, item) -> None:
        with self._lock:
            self._items.append(item)

    def put_nowait(self, item) -> None:
        self.put(item)

    def get_nowait(self):
        with self._lock:
            if not self._items:
                raise queue.Empty
            return self._items.popleft()

    def empty(self) -> bool:
        with self._lock:
            return not self._items

    def qsize(self) -> int:
        with self._lock:
            return len(self._items)


class _ListenerList(list):
    """List of button listeners that notifies its owner when mutated."""

    def __init__(self, items=(), on_change=None) -> None:
        super().__init__(items)
        self._on_change = on_change

    def _changed(self) -> None:
        if self._on_change is not None:
            self._on_change()

    def append(self, item) -> None:
        super().append(item)
        self._changed()

    def extend(self, items) -> None:
        super().extend(items)
        self._changed()

    def insert(self, index, item) -> None:
        super().insert(index, item)
        self._changed()

    def remove(self, item) -> None:
        super().remove(item)
        self._changed()

    def pop(self, index: int = -1):
        value = super().pop(index)
        self._changed()
        return value

    def clear(self) -> None:
        super().clear()
        self._changed()


class MouseHook:
    """Win32 mouse-button events translated into the shared ButtonHold protocol."""

    def __init__(self, presses, *, on_listeners_changed=None) -> None:
        self.presses = presses
        self._on_listeners_changed = on_listeners_changed
        self._listeners = _ListenerList(on_change=self._notify_listeners)
        self.button_events = _BoundedEventQueue()
        self.recorder_events = _BoundedEventQueue()
        self.installed = False
        self.recording = False
        self._want_mouse = True
        self._want_keyboard = False
        self._hook = None
        self._key_hook = None
        self._tid = None
        self._ready = threading.Event()
        self._proc = _HOOKPROC(self._on_mouse)
        self._key_proc = _HOOKPROC(self._on_key)
        self._thread = threading.Thread(target=self._run, daemon=True, name="mouse-holds")

    @property
    def listeners(self) -> _ListenerList:
        return self._listeners

    @listeners.setter
    def listeners(self, value) -> None:
        self._listeners = _ListenerList(value, on_change=self._notify_listeners)
        self._notify_listeners()

    def _notify_listeners(self) -> None:
        if self._on_listeners_changed is not None:
            self._on_listeners_changed()

    def start_recording(self) -> bool:
        self.recording = True
        return self.ensure_started(mouse=True, keyboard=True)

    def stop_recording(self) -> None:
        self.recording = False
        if self._on_listeners_changed is not None:
            self._on_listeners_changed()
        elif not self._listeners:
            self.stop()

    def ensure_started(self, *, mouse: bool, keyboard: bool, timeout: float = 2.0) -> bool:
        if (self._thread.is_alive() and self.installed
                and self._want_mouse == mouse and self._want_keyboard == keyboard):
            return True
        if self._thread.is_alive() or self.installed:
            self.stop()
        return self.start(timeout=timeout, mouse=mouse, keyboard=keyboard)

    def start(self, timeout: float = 2.0, *, mouse: bool | None = None,
              keyboard: bool | None = None) -> bool:
        listeners = list(self._listeners)
        if mouse is None:
            mouse = self.recording or not listeners or any(
                getattr(listener, "button", "") != "headset_call" for listener in listeners
            )
        if keyboard is None:
            keyboard = self.recording or any(
                getattr(listener, "button", "") == "headset_call" for listener in listeners
            )
        if not mouse and not keyboard:
            return False
        if self._thread.is_alive():
            self.stop()
        self._want_mouse = mouse
        self._want_keyboard = keyboard
        if self._thread.ident is not None:
            self._ready = threading.Event()
            self._thread = threading.Thread(target=self._run, daemon=True, name="mouse-holds")
        else:
            self._ready.clear()
        self._thread.start()
        if not self._ready.wait(timeout) or not self.installed:
            self.stop()
            return False
        return True

    def stop(self) -> None:
        if self._thread.is_alive():
            _post_thread_message(self._tid, WM_QUIT, 0, 0)
            if threading.current_thread() is not self._thread:
                self._thread.join(timeout=2.0)
        for attr in ("_hook", "_key_hook"):
            hook = getattr(self, attr)
            if hook:
                setattr(self, attr, None)
                _unhook(hook)
        self.installed = False

    def feed(self, kind: str, name: str) -> None:
        self.button_events.put((kind, name))
        self.recorder_events.put((kind, name))
        for listener in list(self._listeners):
            listener.feed(kind, name)

    def headset(self, down: bool) -> None:
        self.feed("b" if down else "B", "headset_call")

    def _on_mouse(self, code, wparam, lparam):
        if code >= 0 and wparam in _WATCHED_MOUSE_MSGS:
            info = ctypes.cast(lparam, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
            event = button_event(wparam, info.mouseData)
            if event is not None:
                self.feed(*event)
        return user32.CallNextHookEx(self._hook, code, wparam, lparam)

    def _on_key(self, code, wparam, lparam):
        if code >= 0 and wparam in _WATCHED_KEY_MSGS:
            info = ctypes.cast(lparam, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
            event = headset_event(wparam, info.vkCode)
            if event is not None:
                self.feed(*event)
        return user32.CallNextHookEx(self._key_hook, code, wparam, lparam)

    def _run(self) -> None:
        self._tid = kernel_thread_id()
        try:
            if self._want_mouse:
                self._hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc, None, 0)
            if self._want_keyboard:
                self._key_hook = user32.SetWindowsHookExW(
                    WH_KEYBOARD_LL, self._key_proc, None, 0)
            self.installed = bool(self._hook or self._key_hook)
            _ensure_message_queue()
        finally:
            self._ready.set()
        if not self._hook and not self._key_hook:
            self._tid = None
            return
        try:
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            for attr in ("_hook", "_key_hook"):
                hook = getattr(self, attr)
                if hook:
                    setattr(self, attr, None)
                    _unhook(hook)
            self.installed = False
            self._tid = None
