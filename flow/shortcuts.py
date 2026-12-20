"""Flow's shortcuts as a table: the actions and their keys, changed by pressing them in
Settings › Shortcuts (with the same choices stored in the profile). Pure Python, shared by
both platforms.

Moved out of `hotkey.py` (2026-12-09, Mac parity slice 2): that module binds `user32` at
import and cannot load on a Mac, and the Mac registers the same list through Carbon
(`keys_mac.MacHotkeys`, decisions.md "Mac parity, planned"). The key codes here are
Windows' virtual keys, and they are the vocabulary only: a Mac turns each into the key
that types the same character on its layout. `hotkey` re-exports every name, so nothing
that imported them from there changed.
"""

from __future__ import annotations

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 0x0001, 0x0002, 0x0004, 0x0008

VK_SPACE, VK_RETURN, VK_ESCAPE = 0x20, 0x0D, 0x1B


_MOD_NAMES = ((MOD_CONTROL, "ctrl"), (MOD_ALT, "alt"), (MOD_SHIFT, "shift"), (MOD_WIN, "win"))
#: Letters are named by their letter. Without this the mode binding printed as
#: "ctrl+alt+vk0x4d" in the startup diagnostics, which is a key nobody can find.
#:
#: Digits joined them when combos became rebindable: nothing shipped binds one, but
#: `ctrl+alt+1` is a combo somebody may now record in Settings, and a key that can be
#: *asked* for and not named back would put "vk0x31" in the one line that exists to
#: tell them what registered. Wider than `KEYS` on purpose — this names whatever the OS
#: accepted, and `KEYS` is only what a person may record.
_VK_NAMES = {
    0x20: "space", 0x0D: "enter", 0x1B: "esc", 0xDC: "backslash", 0xBA: "semicolon",
    **{code: chr(code) for code in range(0x30, 0x3A)},
    **{code: chr(code) for code in range(0x41, 0x5B)},
}

#: name -> bit, read off the table `describe` writes with so the two cannot drift.
_MOD_BITS = {name: bit for bit, name in _MOD_NAMES}


#: A Mac's names for the same modifiers (`keys_mac.MAC_NAMES`' rule): Option is Alt and
#: Command is Win, so one profile means the same physical keys on both machines.
_MAC_MOD_NAMES = {"ctrl": "ctrl", "alt": "opt", "shift": "shift", "win": "cmd"}

#: What a person may record for a modifier: Windows' four names, and the Mac's for the
#: same keys, so "ctrl+opt+m" recorded in Home on a Mac is "ctrl+alt+m" in the profile.
_MOD_ALIASES = {
    "control": "ctrl",
    "ctl": "ctrl",
    "opt": "alt",
    "option": "alt",
    "cmd": "win",
    "command": "win",
}


CHORD_NAMES = ("ctrl", "alt", "shift", "win")


def describe(mods: int, vk: int, mac: bool = False) -> str:
    """"ctrl+alt+Q", or with `mac` the same keys as a Mac names them, "ctrl+opt+Q"."""
    parts = [(_MAC_MOD_NAMES[name] if mac else name)
             for bit, name in _MOD_NAMES if mods & bit]
    parts.append(_VK_NAMES.get(vk, f"vk{vk:#x}"))
    return "+".join(parts)


VK_BACKSLASH, VK_SEMICOLON = 0xDC, 0xBA
VK_M = 0x4D  # P9 mode toggle
VK_Q = 0x51  # quit
VK_S = 0x53  # open notes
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
    # Open the Flow window beside the current target (R9). The same recorder
    # override table as the other shortcuts changes it on both OSes.
    "open_notes": [
        (MOD_ALT | MOD_SHIFT, VK_S),
    ],
}


def with_style_keys(bindings: dict[str, list[tuple[int, int]]], style_keys: dict | None) -> dict:
    """The fixed actions plus one-off `style:<key>` bindings from the recorder."""
    out = {action: list(alternatives) for action, alternatives in bindings.items()}
    for key, combo in (style_keys or {}).items():
        if not isinstance(key, str) or not isinstance(combo, str) or not combo:
            continue
        binding, _why = parse(combo)
        if binding is not None:
            out[f"style:{key}"] = [binding]
    return out


# Register existing personal style keys first so the new capture actions
# cannot silently take them over on upgrade.
MAC_CAPTURE = {
    "refine_once": [(MOD_CONTROL, ord("1")), (MOD_CONTROL | MOD_SHIFT, ord("1"))],
    "ask_once": [(MOD_CONTROL, ord("2")), (MOD_CONTROL | MOD_SHIFT, ord("2"))],
}


def mac_bindings(style_keys: dict | None) -> dict:
    bindings = with_style_keys(DEFAULT_BINDINGS, style_keys)
    bindings.pop("mode", None)
    # An explicitly cleared palette shortcut must stay unbound.
    previous = bindings.pop("rewrite")
    if "tx:palette" not in (style_keys or {}):
        bindings["style:tx:palette"] = previous
    return {**bindings, **MAC_CAPTURE}


# -- rebinding: Home's recorder and the profile's `hotkeys` object ----------------------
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
    "semicolon": VK_SEMICOLON,
    ";": VK_SEMICOLON,
    **{chr(code).lower(): code for code in range(0x41, 0x5B)},
    **{chr(code): code for code in range(0x30, 0x3A)},
}

#: One refused override, one line, in the shape of the `hotkey` lines beside it.
#:
#: It names the action, the combo as written, and what is wrong with it — and stops
#: there. It does not go on to list the eight action names, because the very next lines
#: printed *are* the eight action names with their combos: a typo'd action is answered by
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
    parts = [_MOD_ALIASES.get(part, part) for part in parts]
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


def parsed_overrides(overrides: dict | None):
    """Yield valid profile entries in order. The last valid spelling wins."""
    for name, combo in (overrides or {}).items():
        action = name.strip().lower() if isinstance(name, str) else ""
        binding, _reason = parse(combo)
        if action and binding is not None:
            yield action, combo, binding


def person_bindings(overrides: dict | None) -> dict[str, tuple[int, int]]:
    """action -> the binding this person chose for it: the entries `overridden` puts in
    front, read the same way. What is not usable is not here, and is said by
    `overridden`."""
    return {action: binding for action, _, binding in parsed_overrides(overrides)}


def parse_chord(
    text, *, allow_aliases: bool = False, allow_fn: bool = False,
) -> tuple[frozenset | None, str]:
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
    if allow_fn and any(part in ("fn", "globe") for part in parts):
        if len(parts) == 1:
            return frozenset({"fn"}), ""
        return None, "fn is a key on its own - it does not join a chord"
    seen = set()
    for part in parts:
        if allow_aliases:
            part = _MOD_ALIASES.get(part, part)
        if part not in CHORD_NAMES:
            return None, f"{_echo(part)} is not a modifier"
        seen.add(part)
    if len(seen) < 2:
        return None, "a chord needs two modifiers"
    if len(seen) > 3:
        return None, "a chord of four modifiers cannot be held"
    return frozenset(seen), ""


def describe_chord(mods) -> str:
    if "fn" in mods:
        return "fn"
    return "+".join(name for name in CHORD_NAMES if name in mods)
