"""System-wide hotkeys via `RegisterHotKey` (stdlib ctypes).

tkinter can only see keystrokes when it has focus, and the whole point of a dictation
pill is that focus is somewhere else. `RegisterHotKey` needs a message loop on the
thread that registered, so registration lives on its own thread and presses are handed
back through a queue for the UI thread to drain — Tk must only ever be touched from the
thread that created it.

This is why no `keyboard`/`pynput` dependency is needed (R16).
"""

from __future__ import annotations

import ctypes
import queue
import threading
import time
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

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 0x0001, 0x0002, 0x0004, 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

VK_SPACE, VK_RETURN, VK_ESCAPE = 0x20, 0x0D, 0x1B


_MOD_NAMES = ((MOD_CONTROL, "ctrl"), (MOD_ALT, "alt"), (MOD_SHIFT, "shift"), (MOD_WIN, "win"))
#: Letters are named by their letter. Without this the mode binding printed as
#: "ctrl+alt+vk0x4d" in the startup diagnostics, which is a key nobody can find.
#:
#: Digits joined them when combos became rebindable: nothing shipped binds one, but
#: `ctrl+alt+1` is a combo somebody may now write into their profile, and a key that can
#: be *asked* for and not named back would put "vk0x31" in the one line that exists to
#: tell them what registered. Wider than `KEYS` on purpose — this names whatever the OS
#: accepted, and `KEYS` is only what a person may type.
_VK_NAMES = {
    0x20: "space", 0x0D: "enter", 0x1B: "esc", 0xDC: "backslash", 0xBA: "semicolon",
    **{code: chr(code) for code in range(0x30, 0x3A)},
    **{code: chr(code) for code in range(0x41, 0x5B)},
}

#: name -> bit, read off the table `describe` writes with so the two cannot drift.
_MOD_BITS = {name: bit for bit, name in _MOD_NAMES}


def describe(mods: int, vk: int) -> str:
    parts = [name for bit, name in _MOD_NAMES if mods & bit]
    parts.append(_VK_NAMES.get(vk, f"vk{vk:#x}"))
    return "+".join(parts)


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
        self.bindings, self.ignored = overridden(overrides, bindings)
        #: action -> the binding this person chose for it, which is registered even
        #: when it collides with AltGr: a choice is a decision, and is said out loud
        #: rather than overruled (`altgr_lines`).
        self._chosen_by_person = person_bindings(overrides)
        #: What registration said about AltGr, one line each, for the startup block:
        #: a shipped combo passed over for its fallback, or a chosen one kept despite
        #: the character it takes. Filled on the hotkey thread before `start` returns.
        self.altgr_lines: list[str] = []
        self.presses: queue.Queue[str] = queue.Queue()
        self.failed: list[str] = []
        #: action name -> the combo that actually registered, e.g. "ctrl+alt+space"
        self.chosen: dict[str, str] = {}
        #: The modifier-only `Chord`, once one has been installed, or None.
        #:
        #: It hangs here rather than being tracked separately because the pill already
        #: calls `hotkeys.stop()` on the way out and there is exactly one thing that
        #: should own the teardown of "global key input". A chord left installed after
        #: the window is gone is a hook the OS still calls into a dead interpreter.
        self.chord = None
        #: Ask's own chord (ctrl+alt+win), or None. It rides `chord`'s hook when there
        #: is one, and installs its own only when the talk chord is off — see
        #: `Chord.riders`.
        self.ask_chord = None
        self._ids: dict[int, str] = {}
        self._tid: int | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="hotkeys")

    def start(self, timeout: float = 2.0) -> bool:
        self._thread.start()
        return self._ready.wait(timeout)

    def stop(self) -> None:
        for chord in (self.chord, self.ask_chord):
            if chord is not None:
                chord.stop()
        if self._tid is not None:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)

    @property
    def hook(self):
        """The chord whose keyboard hook is running, or None.

        The one that knows whether a key went down since Flow last looked
        (`Chord.touched`) — which is what a correction after a Type paste stands on.
        A rider has no hook of its own, so it is never the answer.
        """
        for chord in (self.chord, self.ask_chord):
            if chord is not None and getattr(chord, "installed", False):
                return chord
        return None

    def drain(self) -> list[str]:
        out = []
        while True:
            try:
                out.append(self.presses.get_nowait())
            except queue.Empty:
                return out

    def _run(self) -> None:
        self._tid = kernel_thread_id()
        next_id = 1
        types: dict[int, tuple[str, str] | None] = {}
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
                if user32.RegisterHotKey(None, next_id, mods | MOD_NOREPEAT, vk):
                    self._ids[next_id] = name
                    self.chosen[name] = describe(mods, vk)
                    next_id += 1
                    break
            else:
                # Every alternative is owned by another app. Report it rather than
                # leaving the user wondering why a shortcut silently does nothing.
                self.failed.append(name)
        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                name = self._ids.get(msg.wParam)
                if name:
                    self.presses.put(name)
        for i in self._ids:
            user32.UnregisterHotKey(None, i)


def kernel_thread_id() -> int:
    return kernel32.GetCurrentThreadId()


VK_BACKSLASH, VK_SEMICOLON = 0xDC, 0xBA
VK_M = 0x4D  # P9 mode toggle
VK_Q = 0x51  # quit
VK_C = 0x43  # rewrite, when X is taken
VK_V = 0x56  # paste last, when Z is taken
VK_X = 0x58  # rewrite what was just said
VK_Z = 0x5A  # paste last

#: Ordered alternatives per action. ctrl+alt+space is first because it is the most
#: natural, but it was already taken on the development machine, so toggle in
#: particular needs somewhere to fall back to.
DEFAULT_BINDINGS: dict[str, list[tuple[int, int]]] = {
    "toggle": [
        (MOD_CONTROL | MOD_ALT, VK_SPACE),
        (MOD_CONTROL | MOD_SHIFT, VK_SPACE),
        (MOD_CONTROL | MOD_ALT, VK_BACKSLASH),
        (MOD_WIN | MOD_ALT, VK_SPACE),
    ],
    "send": [
        (MOD_CONTROL | MOD_ALT, VK_RETURN),
        (MOD_CONTROL | MOD_SHIFT, VK_RETURN),
    ],
    "cancel": [
        (MOD_CONTROL | MOD_ALT, VK_ESCAPE),
        (MOD_CONTROL | MOD_SHIFT, VK_ESCAPE),
    ],
    # P9: dictate <-> converse. "One action" is the acceptance criterion, so it gets a
    # binding of its own rather than a menu item only.
    "mode": [
        (MOD_CONTROL | MOD_ALT, VK_M),
        (MOD_CONTROL | MOD_SHIFT, VK_M),
    ],
    # Quit used to be Escape, bound on the pill itself. Once the windows stopped taking
    # focus — WS_EX_NOACTIVATE, which is what makes a paste land in the right window —
    # a Tk key binding could never fire again, and the app went on documenting a
    # shortcut that did nothing. `RegisterHotKey` does not need focus, so it lives here
    # now, and if every alternative is taken the startup diagnostics say so.
    "quit": [
        (MOD_CONTROL | MOD_ALT, VK_Q),
        (MOD_CONTROL | MOD_SHIFT, VK_Q),
    ],
    # Paste the last thing a Send handed over, again, into the window in front
    # (decisions.md 2026-09-23, "Paste last moves to Alt+Shift+Z"). **Not the ctrl+alt
    # family the other five live in**, and three measurements say why: ctrl+alt+V is
    # Paste Special in Excel, Word and Outlook and Extract Variable in every JetBrains
    # IDE; and ctrl+alt *is* AltGr, so on a Hungarian, Czech or Slovak keyboard AltGr+V
    # types @ — a global ctrl+alt+V there takes the @ key away for as long as Flow
    # runs. alt+shift+Z is Wispr Flow's own default for this exact action on Windows,
    # so the people most likely to reach for it already have it in their hands, and no
    # AltGr layout can collide with a combo that has no Ctrl in it. V behind it, for
    # the machine where Wispr Flow itself is running and owns Z.
    "paste_last": [
        (MOD_ALT | MOD_SHIFT, VK_Z),
        (MOD_ALT | MOD_SHIFT, VK_V),
    ],
    # Have the agent CLI write what was just dictated properly, for the window it is
    # in, and put it where the words are: "polish that", pressed instead of said
    # (decisions.md 2026-11-22, "The pill is an indicator"). Every tool Flow was
    # compared against that day has a key for this, and a person in a meeting or an
    # open office will not say a command out loud. Beside Paste last on the keyboard
    # and in its family for its reasons: no Ctrl, so no AltGr layout can collide. C
    # behind it, for the machine where something else owns X.
    "rewrite": [
        (MOD_ALT | MOD_SHIFT, VK_X),
        (MOD_ALT | MOD_SHIFT, VK_C),
    ],
}


# -- rebinding, by hand, in the file ----------------------------------------
#
# The table above is seven opinions, and the standing answer to "let me change them" has
# been a settings dialog, which this project does not build. So the answer is the file
# somebody already owns: an optional `hotkeys` object in `~/.flow/profile.json`, read
# once at launch. No new surface, no new dependency, and nothing to discover in a menu.
#
# **Why the meaning is judged here and not in `flow/profile.py`.** That module validates
# every other field it loads, and it stops at "this is a table" for this one — because it
# is imported on every launch including Lite, and `flow.hotkey` binds `user32` at import
# and therefore cannot be imported on a Mac at all. A validator that knew what a combo
# meant would have to live on both sides of that line or drag Win32 across it. So the
# profile checks the shape, this file checks the meaning, and there is exactly one table
# of key names rather than two that could disagree.
#
# It also puts the report where it belongs. An override that was thrown away has to be
# said out loud (P2), and the place a person looks when a shortcut is dead is the block
# of `hotkey  <action>  <combo>` lines — so a refusal is printed there, in the same
# breath as the combos that did register, rather than in a log nobody correlates.

#: What may sit after the modifiers, and deliberately nothing else.
#:
#: Every named key here is one `DEFAULT_BINDINGS` already binds, which is the whole rule:
#: this is a way to *rearrange* what Flow ships, not a general hotkey engine. Letters and
#: digits come along because they cost nothing and are what people reach for; F-keys,
#: media keys and the numpad do not, because each is a `VK_` constant nobody has pressed
#: on this machine and an untested binding is worse than an absent one.
#:
#: `\` is spellable both ways. It is the one shipped key whose name is longer than the
#: key, and a person copying `ctrl+alt+\` out of the guide should not have to know that
#: Flow calls it "backslash" — while a person writing JSON should not have to remember
#: that a lone backslash needs escaping in it.
KEYS: dict[str, int] = {
    "space": VK_SPACE,
    "enter": VK_RETURN,
    "esc": VK_ESCAPE,
    "backslash": VK_BACKSLASH,
    "\\": VK_BACKSLASH,
    **{chr(code).lower(): code for code in range(0x41, 0x5B)},
    **{chr(code): code for code in range(0x30, 0x3A)},
}

#: One refused override, one line, in the shape of the `hotkey` lines beside it.
#:
#: It names the action, the combo as written, and what is wrong with it — and stops
#: there. It does not go on to list the six action names, because the very next lines
#: printed *are* the six action names with their combos: a typo'd action is answered by
#: the block it sits in, and a startup line that teaches a vocabulary is one nobody
#: finishes reading.
IGNORED_LINE = "hotkey  {name} in profile.json ignored: {combo} - {reason}"

#: Said when the `hotkeys` value is not a table at all, so there were no entries to
#: refuse one at a time. `Profile` degrades it to nothing and records the field name;
#: this is what turns that into something a person can act on.
BAD_BLOCK_LINE = ("hotkey  profile.json ignored: hotkeys is not a table of "
                  "action -> combo")

#: How much of a hand-written name or combo a diagnostic line may quote back.
#:
#: The longest combo anybody can legally write is `ctrl+alt+shift+win+backslash` at 28
#: characters, so nothing valid is ever cut. What this is really bounding is the invalid
#: case: both halves come from a file somebody typed into, and a 400-character "action"
#: would push the rest of the startup block off the screen it exists for.
MAX_ECHO = 32


def _echo(text) -> str:
    """A hand-written value, quoted, bounded, and safe to print on any console.

    Not `repr()`, which is the obvious thing and the wrong one twice over. `repr` of a
    string keeps non-ASCII characters verbatim, and these lines go through `say()` to a
    stdout that may be a cp437 console — so `"ctrl+alt+é"` in a profile would raise
    `UnicodeEncodeError` and take the whole startup block down in place of the one line
    saying that combo could not be read. Anything unprintable becomes `?`: the point is
    to show the user which entry Flow is talking about, and a character their console
    cannot draw does not do that anyway.
    """
    flat = " ".join(str(text).split())
    flat = "".join(c if " " <= c <= "~" else "?" for c in flat)
    if len(flat) > MAX_ECHO:
        flat = flat[:MAX_ECHO - 3] + "..."
    return f"'{flat}'"


def parse(text) -> tuple[tuple[int, int] | None, str]:
    """`(mods, vk)` for a combo like "ctrl+alt+space", or `None` and why not.

    Two returns rather than an exception or a bare `None`, the same shape
    `profile.resolve_workspace` uses and for the same reason: the caller has to *say*
    what went wrong, and a reason assembled at the call site is a reason that will one
    day disagree with the check that produced it.

    Case and spacing are the writer's business — `"CTRL + Alt + Space"` is the same combo
    as `"ctrl+alt+space"`, because this is JSON somebody typed by hand and a shortcut that
    depends on where the spaces went is a bug report waiting to be filed.

    A combo with no modifier is refused rather than registered. `RegisterHotKey` would
    take it happily, and the result would be Flow owning the bare space bar system-wide
    from the moment it launched — the one mistake in here that a person could not
    diagnose, because the app that broke their typing gives no sign of being involved.
    """
    if not isinstance(text, str):
        return None, "not text"
    if not text.strip():
        return None, "blank"
    parts = [part.strip().lower() for part in text.split("+")]
    name = parts[-1]
    # A trailing "+" and a combo of modifiers only land here together, and they are the
    # same mistake: everything before the key was written and the key was not.
    if not name or name in _MOD_BITS:
        return None, "needs a key after the modifiers"
    if name not in KEYS:
        return None, f"{_echo(name)} is not a key Flow can bind"
    mods = 0
    for part in parts[:-1]:
        if part in _MOD_BITS:
            mods |= _MOD_BITS[part]
        elif part in KEYS:
            # "ctrl+a+b". Told apart from an unknown modifier because it is a different
            # misunderstanding: this person knows the syntax and asked for two keys.
            return None, f"{_echo(part)} is a key, and a combo takes one"
        else:
            return None, f"{_echo(part)} is not ctrl, alt, shift or win"
    if not mods:
        return None, "needs ctrl, alt, shift or win in front of it"
    return (mods, KEYS[name]), ""


def overridden(
    overrides: dict | None,
    bindings: dict[str, list[tuple[int, int]]] | None = None,
) -> tuple[dict[str, list[tuple[int, int]]], list[str]]:
    """The shipped candidates with each action's own override in front of them.

    Returns `(bindings, ignored)` — what to ask the OS for, and the lines to print about
    what was not asked for. Never raises: this reads a file a person edited with no
    validation between them and it, and a startup that dies over a typo'd shortcut is a
    worse outcome than any shortcut being wrong.

    The rest of each list is left exactly as shipped, duplicates and all. Dropping a
    combo from the fallbacks because the override happens to equal it would make the list
    behind a chosen combo differ from the list in the guide, and buys nothing: the only
    cost of the duplicate is one `RegisterHotKey` call that was going to fail anyway.
    """
    source = DEFAULT_BINDINGS if bindings is None else bindings
    out = {action: list(alternatives) for action, alternatives in source.items()}
    ignored: list[str] = []
    for name, combo in (overrides or {}).items():
        action = name.strip().lower() if isinstance(name, str) else ""
        if action not in out:
            ignored.append(IGNORED_LINE.format(
                name=_echo(name), combo=_echo(combo),
                reason="no action has that name"))
            continue
        binding, reason = parse(combo)
        if binding is None:
            ignored.append(IGNORED_LINE.format(
                name=_echo(name), combo=_echo(combo), reason=reason))
            continue
        out[action].insert(0, binding)
    return out, ignored


def person_bindings(overrides: dict | None) -> dict[str, tuple[int, int]]:
    """action -> the binding this person chose for it: the entries `overridden` puts in
    front, read the same way. What is not usable is not here, and is said by
    `overridden`."""
    out: dict[str, tuple[int, int]] = {}
    for name, combo in (overrides or {}).items():
        action = name.strip().lower() if isinstance(name, str) else ""
        binding, _reason = parse(combo)
        if action and binding is not None:
            out[action] = binding
    return out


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
        return [found[i] for i in range(max(0, got))]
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

#: Modifier names a chord may be written from, in the order `describe_chord` prints them
#: so that "win+ctrl" and "ctrl+win" report as the same thing.
CHORD_NAMES = ("ctrl", "alt", "shift", "win")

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


def parse_chord(text) -> tuple[frozenset, str]:
    """`{"ctrl", "win"}` for "ctrl+win", or `None` and why not.

    Two returns for the reason `parse` has two: the caller has to print what was wrong,
    and a reason assembled at the call site is one that will eventually disagree with the
    check that produced it.

    **One modifier is refused**, and it is the refusal worth explaining. A single-modifier
    "chord" fires every time that key is tapped and released cleanly — and a bare Ctrl tap
    is a thing hands do constantly while thinking. The result would be a dictation app
    that starts recording at random, which is a defect nobody would attribute to a
    setting they typed.

    **Four is refused for the opposite reason**: ctrl+alt+shift+win is not a shape, and a
    chord that cannot be held is a chord that never fires.
    """
    if not isinstance(text, str):
        return None, "not a string"
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if not parts:
        return None, "empty"
    seen = set()
    for part in parts:
        if part not in CHORD_NAMES:
            return None, f"{_echo(part)} is not a modifier"
        seen.add(part)
    if len(seen) < 2:
        return None, "a chord needs two modifiers"
    if len(seen) > 3:
        return None, "a chord of four modifiers cannot be held"
    return frozenset(seen), ""


def describe_chord(mods) -> str:
    return "+".join(name for name in CHORD_NAMES if name in mods)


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
        self._thread.start()
        self._ready.wait(timeout)
        return self.installed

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
        if self._tid is not None:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)

    def describe(self) -> str:
        return describe_chord(self.mods)

    def _on_key(self, code, wparam, lparam):
        # Negative `code` means "pass it on without looking", and it is not advice.
        if code >= 0:
            info = ctypes.cast(lparam, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
            vk = info.vkCode
            self._feed(wparam, vk)
            for rider in self.riders:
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
        finally:
            # Set in `finally` and not after, because `start()` is *waiting* on it. An
            # exception on the line above would otherwise leave the launch blocked for
            # the full timeout and then report "unavailable" for a reason nobody could
            # find — the traceback goes to a daemon thread's stderr, which on a windowed
            # build is nowhere at all.
            self._ready.set()
        if not self._hook:
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        user32.UnhookWindowsHookEx(self._hook)
        self._hook = None
