"""The compact pill: the primary Dictate / Refine / Ask capsules.

With Notes and Ask attached, the idle bar expands into three capsules on
hover and a meter during capture. Each mode has its own icon and hit area.
Strips carry target read-back and transient actions, and cards carry outcomes
and failures that need a choice.

The UI pulls the same `Session` as the full UI: a 30 ms frame calls
`session.tick()` while armed and `session.pump_results()` while not, drains
`session.events()`, and reads state at draw time. DICTATE, REFINE and CONVERSE
back the three capsules. `PANEL_SPEC` maps optional panel flows to their cards;
Dictate has no panel.

Windowing reuses ui.py's shell helpers. Lite keeps injection and target-window
reads behind the same platform guards as the full surface.
"""

from __future__ import annotations

import ctypes
import difflib
import os
import queue
import re
import sys
import threading
import time
import math
import tkinter as tk
import tkinter.font as tkfont
import traceback
import webbrowser
from pathlib import Path
from typing import NamedTuple

from . import landing
from . import tray
from . import paint
from . import glyphs
from . import outline as outline_mod
from . import screen as screen_mod
from .paint import unkey as _unkey
from .profile import DESIGNS
from .lexicon import append_pair
from .session import CONVERSE, DICTATE, REFINE, PasteRun, Session, State

# The hues and the fonts are ui.py's own, imported rather than restated: the
# spec's rule is "the hues flow/ui.py already gives those commands" (README),
# and a colour written down twice is a colour that drifts. `TEXT` is the
# near-white ui.py spends on primary text — the spec's "white" for Type.
# `SEAM` is ui.py's `RING` hairline under the name the docked design gives it:
# the one line between the panel and the primary capsules.
from .ui import (
    _FONT_DIR,
    _FONT_FILES,
    _POINT,
    CARD_ACCENT,
    CHIP,
    CODE,
    DB_CEIL,
    DB_FLOOR,
    DIM,
    ERROR,
    FAST_TICK_MS,
    FLASH_FRAMES,
    FONT_BODY,
    FONT_CHIP,
    FONT_CHIP_PRIMARY,
    FONT_MONO,
    FONT_PARTIAL,
    HEARING,
    LEVEL_FALL_ALPHA,
    LEVEL_RISE_ALPHA,
    MUTED,
    PILL_DRAG_SLOP,
    PILL_HOLD_SEC,
    PLACEHOLDER,
    PASTE_LAST_WAIT_SEC,
    PRIMARY_FILL,
    PRIMARY_TEXT,
    PTT_PASTE_WAIT_SEC,
    RING_OUTER,
    SIDE_SETTLE_SEC,
    RING_TOP,
    SHELL,
    TEXT,
    WAITING,
    _copy_to_clipboard,
    _dark_menu,
    _mix,
    _monitor_at,
    _no_activate,
    _pointer_monitor,
    _round_rect as _tk_round_rect,
    _shell_window,
    _bare_window,
    _user32,
    _virtual_desktop,
    bring_forward,
    mac_activate,
    mac_front_pid,
    scaled_font,
    classify,
    foreground_hwnd,
    modifiers_held,
    owned_by_flow,
    set_icon,
    toplevel_hwnd,
    window_alive,
    window_pid,
    window_title,
)
from .ui import PANEL_BOTTOM_OFFSET, bottom_centre, mac_panel, mac_shape
from .ui import RING as SEAM
from .theme import (
    BG, PANEL_W, PILL_H, PRIMARY_MARK_W, PRIMARY_MARK_X, PRIMARY_PILL_W as PILL_W,
    RECOVER, STRIP, REFINE as REFINE_TINT,
)
from . import kinds
from .snapshot import build_snapshot
from .notifications import Notifications

# The same five files `ui._load_fonts` registers, handed to GDI+ as well.
# `AddFontResourceExW(FR_PRIVATE)` is a GDI registration, and GDI+ keeps its
# own collection: measured on this machine, "IBM Plex Sans" answered
# FontFamilyNotFound to GDI+ *after* `_load_fonts` had run, so every string
# this surface composites came out in `paint`'s stand-ins — Segoe UI where the
# design says Plex Sans, Consolas where it says Plex Mono. Here rather than in
# `__init__` because the painter is built there and this has to be true before
# the first font is asked for; `load_fonts` is idempotent and answers 0 off
# Windows, so an import costs nothing where there is no GDI+ to tell.
paint.load_fonts(str(_FONT_DIR / name) for name in _FONT_FILES)

if sys.platform == "win32":
    # The click-outside poll's two reads, declared for the reason inject.py
    # spells out and ui.py repeats at flow/ui.py:85-94: an undeclared ctypes
    # restype is C `int`, so a 64-bit HWND or style word comes back truncated.
    # GetCursorPos writes through a pointer, which is the half of that rule
    # that applies here.
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    _user32.GetCursorPos.restype = ctypes.c_int

#: What the pin's refusals call the system that would not switch windows.
_OS = "macOS" if sys.platform == "darwin" else "Windows"

#: The left mouse button, for the click-outside poll's edge detector.
_VK_LBUTTON = 0x01

#: Every mouse button a click can move a caret with — left, right, middle, and the
#: two side buttons, which are Back and Forward in a browser. Any of them down off
#: the pill ends what a spoken correction could change (`_watch_paste_run`).
_MOUSE_BUTTONS = (0x01, 0x02, 0x04, 0x05, 0x06)

#: The generated primary anchors: 192 × 34, three capsules with keyed gaps.
PILL_ALPHA = 0.94

SPLIT_OPEN_SEC = 0.150
SPLIT_CLOSE_SEC = 0.300
COMPACT_BOTTOM_OFFSET = 6
SPLIT_W = PILL_W
# Centres relative to the first visible capsule, shared by the icons and tooltip.
MAC_CONTROL_X = {DICTATE: 15, "pin": 35, "draft": 35, CONVERSE: 73,
                 f"{CONVERSE}-menu": 103, "notes": 133, "noca": 174}
MAC_PILL_FILL = "#080808"
MAC_PILL_INK = "#FAFAFA"
IDLE_W, IDLE_H = 40, 8
METER_W, METER_H = 112, 30
HANDSFREE_QUIET_BLOCKS = 5  # 320 ms at 64 ms per audio block.
TOOLTIP_H = 30
TOOLTIP_HINT_H = 44
SPLIT_RECTS = (
    (DICTATE, (0, 0, 44, PILL_H), None),
    (REFINE, (50, 0, 118, PILL_H), (94, 3, 118, 31)),
    (CONVERSE, (124, 0, 192, PILL_H), (168, 3, 192, 31)),
)

# REFINE is the existing Notes capture action in the attached workspace.
MAC_SPLIT_RECTS = (
    (DICTATE, (0, 0, 68, PILL_H), (44, 3, 68, 31)),
    (REFINE, (74, 0, 118, PILL_H), None),
    SPLIT_RECTS[2],
)
NOTES_TINT = "#92C8FF"

REFINE_GOLD = REFINE_TINT

#: Mic glyph tint per mode (README: "white Type … violet Ask") — all three,
#: now that the session has all three.
MODE_TINT = {
    DICTATE: TEXT,  # Type
    REFINE: REFINE_GOLD,  # Refine
    CONVERSE: CARD_ACCENT,  # Ask — the violet ui.py already gives the card
}

#: Ring colour per state (README: "green hearing, blue CLI, red wrong, none at
#: rest"). The same hues ui.py's ACCENT map gives the same states. IDLE and
#: DRAFT have no entry because rest is the absence of a ring, not a colour for
#: it. `session.busy` — a final decode still running — is not a ring colour
#: either: it happens inside the utterance it is decoding, which LISTENING's
#: green already covers, and one state gets one colour.
RING = {
    State.LISTENING: HEARING,
    State.REFINING: WAITING,
    State.ASKING: WAITING,  # the same wait from the user's side, as in ui.py
}

#: The fourth ring colour is the generated needs-you orange. Not a session
#: state — a launch notice — so it is not in `RING`; `_recover` counts it down.
#: Frames the needs-you notice stays up (~9 s at the 30 ms frame), and the one
#: thing that ends it early: a hold — the user is back, and has seen it.
RECOVER_FRAMES = 300

#: Lite's last inch (States.dc.html): the words are on the clipboard, said
#: once in a strip above the pill, never in an error colour. The strip's
#: height in the window, and how long it stays (~3 s).
NOTICE_H = 28
NOTICE_ACTION_H = 30
COPIED_FRAMES = 100
LANDED_FRAMES = 25
REFINED_UNDO_FRAMES = 60
#: The keys the strip tells somebody to press, by the platform's own name for
#: them: on a Mac the paste is Command-V, and "Ctrl+V" there is a keystroke
#: that does nothing in most apps — the one instruction this strip gives,
#: wrong. `⌘` rather than "Cmd" because it is what the Mac's own menus print.
PASTE_KEYS = "⌘V" if sys.platform == "darwin" else "Ctrl+V"
COPIED_TEXT = f"Copied. Press {PASTE_KEYS} to paste."
#: The same line for the enter-variant of the spoken trigger, on ui.py's
#: `COPIED_ENTER` argument (flow/ui.py:1085): "go boom" collapses to a copy
#: here like every other send, and the Enter it asked for is the one step the
#: clipboard cannot take for you. Said rather than dropped — a suffix that
#: sometimes does something with no signal either way is how somebody learns
#: to distrust the one that does.
COPIED_ENTER_TEXT = f"Copied. Press {PASTE_KEYS} to paste, then Return." if sys.platform == "darwin" \
    else "Copied. Press Ctrl+V to paste, then Enter."
#: Air either side of a notice's words. The strip is as wide as it needs
#: to be and never narrower than the pill.
NOTICE_PAD = 14
#: The colour of the strip's words. `MUTED`, where it was `DIM` until 2026-11-22.
#:
#: `DIM` on the strip's fill is **3.16:1**, measured - under the 4.5:1 that 10 px
#: text needs to be read by somebody who was not already looking at it. That was a
#: fair trade while the strip said "copied" to a person who had just pressed the
#: key. It now carries why a paste was refused and which CLI is being passed over,
#: to a person looking at another window, and a sentence that cannot be read is the
#: wordless pill again with extra steps. `MUTED` is 5.97:1 and is still the resting
#: grey: the rule the strip was drawn under - quiet, and never an error colour -
#: is about hue, and holds.
NOTICE_TEXT = MUTED

#: The notes the strip says out loud, matched on their opening words.
#:
#: Most notes are progress the ring is already carrying, and the strip stayed
#: empty for all of them — including the handful that are the only answer to
#: "I pressed it and nothing happened". Send's three refusals are the sharp
#: case: press the `send` hotkey on an empty draft and this surface did
#: *nothing at all*, no colour, no motion, no sentence. A wordless surface
#: takes on the obligation to answer the questions its words used to answer
#: (decisions.md, 2026-09-04), and these are questions no hue can be an answer
#: to: the three "nothing to send/ask/refine", the two "still" refusals of a
#: send while the last one is in flight, the two truncations that say the CLI
#: was handed less than was said, the stale rewrite that was thrown away, and
#: the long hold that was stopped for you.
#:
#: What is deliberately *not* here is everything else. The mode notes are the
#: glyph's own hue, said a second time. "asking claude · in ~/dev/flow" and
#: the rest of the progress lines are true for exactly as long as the ring is
#: blue, which is a better channel for them than a strip that expires. The
#: draft-shaped notes have the panel. A 400 px sentence above the pill on
#: every tap is noise, and noise is how the strip that matters gets ignored.
SAID_NOTES = ("nothing to", "still ", "only the last", "discarded",
              "stopped after", "skipping ", "rewritten",
              # decisions.md 2026-11-24: a piece ended by "done", and a style chosen
              # from the menu, are said where the choice was made.
              "done - ", "Refine writes ", "Ask answers ")

#: A hold this long that heard nothing says so when it ends. Shorter is a tap, or a hand
#: that changed its mind, and silence is the right answer to those. Longer is somebody
#: who spoke - and until 2026-11-23 a microphone that was muted, turned down or simply
#: not the one in use answered them with nothing at all, which from the chair is
#: indistinguishable from an app that is not running.
HEARD_NOTHING_SEC = 0.7

#: What that hold is told. It names the one thing worth checking and where.
RETRY_AGENT = "An agent did not answer. Trying the next one."
HEARD_NOTHING = "Heard nothing · Check microphone →"

#: The same hold on a Mac whose microphone macOS is withholding: the cause is known, and
#: "check microphone" would send somebody to a device that is working.
MIC_BLOCKED = "Mic blocked by macOS · Privacy & Security → Microphone"


#: The Microphone pane of macOS's Privacy & Security settings.
MAC_MIC_SETTINGS = "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"


def _open_mac_mic_settings() -> None:
    """A click on `MIC_BLOCKED` goes where the switch is, as the Windows strip goes to
    Flow's own microphone setting. `open` with a fixed URL: nothing of the user's in it."""
    import subprocess

    try:
        subprocess.Popen(["/usr/bin/open", MAC_MIC_SETTINGS])
    except OSError:
        pass


#: Set to 1 to leave the pill's window uncut on a Mac (docs/mac-app-plan.md, Phase 0).
#: A left press on the pill has not reached Flow since the window was cut to shape on
#: 2026-12-06, while a right-click still does; this switch runs the same pill with and
#: without the cut so a person's hold can say which. Read only on darwin.
MAC_NO_SHAPE_ENV = "FLOW_MAC_NO_SHAPE"


#: Set to 1 to leave the pill an ordinary window on a Mac, one that a click brings
#: forward (Mac parity slice 5): the switch to tell a panel fault from anything else.
MAC_NO_PANEL_ENV = "FLOW_MAC_NO_PANEL"


def _mac_panelling() -> bool:
    """Whether the pill's window is made a non-activating panel: yes unless the switch."""
    return os.environ.get(MAC_NO_PANEL_ENV, "") != "1"


def _mac_shaping() -> bool:
    """Whether the pill's window is cut to shape on this Mac: yes unless the switch is 1."""
    return os.environ.get(MAC_NO_SHAPE_ENV, "") != "1"


def _heard_nothing() -> str:
    """`HEARD_NOTHING`, or `MIC_BLOCKED` on a Mac that has not been given the mic."""
    if sys.platform == "darwin":
        from .audio import mac_mic_permission

        if mac_mic_permission() in ("denied", "restricted", "undetermined"):
            return MIC_BLOCKED
    return HEARD_NOTHING


#: And a hold that heard *something* the decoder made no words of, where the session
#: has not already said why.
NO_WORDS = "did not catch any words - hold and say it again"

#: How much of what is being heard the strip shows while the keys are down: the tail,
#: because the newest words are the ones somebody is checking.
HEARD_TAIL = 64

#: The strip while hands-free is on and nothing is being heard (decisions.md 2026-11-24).
#: It names what a pause does, because the pill shows no other sign that the microphone
#: is open and what will happen to the words.
HANDSFREE_TEXT = "hands-free - each pause pastes"
HANDSFREE_COPY_TEXT = "hands-free - each pause copies"

#: Hands-free turns itself off after this long with nothing heard, and says so.
HANDSFREE_IDLE_SEC = 120.0
HANDSFREE_IDLE_TEXT = "hands-free off - two minutes of silence"

#: A frame this late is written to the trace (`stall`). Frames are 30 ms apart; a
#: second is a loop that was not running - a native menu left open, a call that
#: blocked - and while it is not running the keys do nothing and Flow Home's buttons
#: do nothing, with nothing on screen to say so. The record is what is left behind.
STALL_SEC = 1.0

#: **Two things that paragraph ruled out are said after all, and each on evidence
#: (decisions.md, 2026-11-22).**
#:
#: *A chosen mode says its name, once.* "The glyph's own hue, said a second time" was
#: true while a mode was one thing. Refine now writes a prompt, an email, a chat message
#: or tidied text depending on the window in front (`flow/kinds.py`), and no hue says
#: which - the 2026-09-04 decision's own reopen bar, a sixth meaning that needs "a
#: different channel, not a sixth hue". And the hue was never read in the first place:
#: on the owner's own profile, after 731 dictated words, `converse_seen` was still false
#: and not one Refine had run. So a tap, a menu choice and the mode key each put one
#: line on the strip - the mode's name and what the next hold will do (`_mode_line`).
#: The session's own mode notes stay unsaid; they are longer, and they are about egress,
#: which the panel's strip already carries. A mode the *keys* change for one hold
#: (`_to_side`) says nothing: that is the hand choosing, not the mode being explored.
#:
#: *A failure says why.* An `error` used to be a red flash and nothing else unless a
#: panel happened to be open, so "model failed to load: ..." was a colour, and a paste
#: that was refused was a colour, and the five reports that opened the 2026-09-04
#: decision - "I cannot explain the failure to you" - were this, one level down. The
#: flash stays; the sentence goes under it.
#:
#: How long a failure stays up (~6 s): twice an ordinary line, because it is read by
#: somebody who was looking at another window when it happened.
ERROR_FRAMES = 200

#: The most of a sentence the strip will show. The strip sizes to its sentence, and a
#: CLI's own last line can be a paragraph; past this the window would be wider than the
#: band it sits under, and the end of an error is the part worth least. Sized so that
#: the longest sentence Flow itself wrote for the strip - the 95 characters of "stopped
#: after 5 min ... press Send when you want it" - is never the one that gets cut.
#: How long a key the hook saw go down is doubted before a Type paste stops being
#: changeable over it. The rewrite shortcut's own key is such a key - the hook does not
#: know which key it was - and the shortcut is reported on another thread, a moment
#: later. A fifth of a second is many times that moment and far less than the time it
#: takes to type a letter and then ask for anything.
TOUCH_GRACE_SEC = 0.2

SAY_MAX = 74

#: What a tap says when there is nothing to cycle to. The design's rule for a machine
#: with no agent CLI is "grey, not red: no flash, no error" - and it had become "no
#: anything", which on a pill is indistinguishable from a tap that was not registered.
#: Still grey, still no flash; one line saying what the other two modes need.
NO_CLI_LINE = "Writing tools and Ask need claude or codex - right-click, Open Flow"


def _reason(error: str) -> str:
    """The reason inside "refine failed (reason) - draft unchanged", for a sentence
    that has already said what happened to the words."""
    start, end = error.find("("), error.rfind(")")
    return error[start + 1:end] if 0 <= start < end else error


def _clip(text: str, limit: int = SAY_MAX) -> str:
    """`text` on one line and inside `limit`, for the strip."""
    line = " ".join((text or "").split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "\u2026"

#: The shared 14×18 microphone glyph's frame inside the Dictate capsule.
MIC_X = 15
MIC_Y = (PILL_H - 18) // 2
#: How long a pinned window gets to take the paste's keystrokes before the foreground
#: goes back. `SendInput` returns once they are queued, not once they have arrived, and
#: Windows hands queued keys to whichever window is in front when it gets to them.
PIN_SETTLE_SEC = 0.12

#: The docked panel (Refine.dc.html, Ask.dc.html): 400 px of band above the
#: primary capsules, closed by Send / Esc / click-outside (design/compact/README.md).
#:
#: `PANEL_H` is the panel band's **minimum**, not its height. The artboards grow
#: with their text and this band now does too (`_panel_layout`); 200 is what
#: the resting proportions were drawn at, so a panel whose blocks are short
#: still photographs as the artboard did. Compact cards size to their content.
PANEL_H = 200

#: The strip's tag labels ("heard", the workspace note), gen.py's `.tag`:
#: mono, 10 px, grey. Tk has no letterspacing; the size carries the read.
FONT_TAG = (FONT_MONO, -10)

#: The panel's vertical rhythm, measured off gen.py's Writing tools and Ask
#: artboards. These are *spacings*, not rows: the rows themselves are computed
#: per frame by `_panel_layout`, because the band grows with its text.
#:
#:   STRIP_H       the workspace strip (gen.py `.strip`: 10 px padding on an
#:                 11 px line, plus its divider)
#:   PANEL_PAD     the strip's bottom edge down to the first tag's centre
#:                 (`padding: 14px 16px 12px` on the block, minus the tag's
#:                 own half-height)
#:   TAG_GAP       a tag's centre down to the first line of its block
#:   BLOCK_GAP     the heard block's last line down to the result block —
#:                 the air `.shots/11-compact-refine-panel.png` had none of,
#:                 which put "refined for this repo" on top of the dictation
#:   FOOT_PAD      above and below the footer chips (gen.py's
#:                 `padding: 0 16px 14px`)
STRIP_H = 35
PANEL_PAD = 15
TAG_GAP = 16
BLOCK_GAP = 10
FOOT_PAD = 14
CHIP_H = 26
PAD_X = 16
#: One line of body text where nothing can be asked to measure one — a bare
#: fixture, or a painter that refused. FONT_BODY is 13 px and its line box is
#: about 18; `_line_height` asks the painter first, because the painter is
#: what will lay the glyphs down.
LINE_NOMINAL = 18

#: The close cross, in the strip. The one panel rect that never moves: the
#: strip is the band's top row and the band grows downward from it.
CLOSE_RECT = (PANEL_W - 30, 8, PANEL_W - 6, 30)

#: The eye, in Ask's strip, just left of the close (decisions.md 2026-12-04): click it
#: and the window you were in goes with the question, outlined until it does. Its
#: label's app name is cut to this many characters so the chip never reaches the path.
EYE_NAME_MAX = 10
EYE_H = 22
EYE_GAP = 6
#: The nominal advance of `FONT_TAG`'s mono face, which sizes the chip. Measured on the
#: painter would be exact, but the click has to find the same rect the draw used, and
#: one number both can reach is what keeps them from disagreeing.
EYE_ADVANCE = 6
#: How often, in frames, the outline asks where its window is now - so a window that
#: is moved or resized while its picture waits takes the outline with it.
OUTLINE_EVERY = 6


def _chip_rects(footer_y: int, w: int = PANEL_W) -> tuple:
    """`(copy, send)` for a footer whose chips start at `footer_y`.

    One piece of arithmetic, so the resting constants below and the live
    layout cannot drift: Copy on the left behind the hint, Send hard right
    (Refine.dc.html's footer row).
    """
    return ((PAD_X, footer_y, 72, footer_y + CHIP_H),
            (w - 74, footer_y, w - 16, footer_y + CHIP_H))


#: Ask's footer chip that carries the conversation to Flow Home (the canvas's Pill
#: artboard: "Copy · Continue in Flow · hold to reply"). Hard right, where Refine keeps
#: Send — Ask has no Send, so the slot was empty — and wide enough for its label in
#: `FONT_CHIP`, which measures about 106 px.
CONTINUE_LABEL = "Continue in Flow"
CONTINUE_W = 132

#: The hand editor's chip (one-surface.md step 3), on the Refine panel only.
#:
#: **Refine only, and Type does not get one.** Paste-on-release is the whole point of
#: Type; an editor there would let somebody hold a draft the mode has already sent. Ask
#: does not get one either — its panel holds a conversation rather than one prompt, and
#: `Session.begin_edit` already refuses outside a held draft with a note saying so rather
#: than opening a box over text that is not one prompt to correct.
#:
#: Placed between Copy and Send so the footer reads left to right as the three jobs it
#: offers: read the result, change it, commit it. Send stays alone at the right edge,
#: where the one irreversible chip has always been.
EDIT_LABEL = "Edit"
EDIT_W = 62


def _edit_rect(footer_y: int) -> tuple:
    """Where the Edit chip sits in a footer whose chips start at `footer_y`.

    Off `_chip_rects` rather than beside it, because the footer is one row of three now
    and one piece of arithmetic should own it.

    **`//2` and not `/2`**, matching `_chip_rects` and every other centring on this
    surface. `_round_rect` takes the radius as a float and forwards it to GDI+, which is
    happier with a whole number; the one place that divided gave the pill a 0.5 px seam
    along its own capsule that only showed at 300 %.
    """
    return (PANEL_W - 74 - CHIP_H - 8 - EDIT_W, footer_y,
            PANEL_W - 74 - CHIP_H - 8, footer_y + CHIP_H)


#: The answer card's Insert chip (decisions.md 2026-11-24), right of Copy.
INSERT_LABEL = "Insert"
INSERT_W = 62


def _insert_rect(footer_y: int) -> tuple:
    """Where Insert sits: right of Copy, before the hold hint."""
    return (80, footer_y, 80 + INSERT_W, footer_y + CHIP_H)


def _continue_rect(footer_y: int) -> tuple:
    """Where Continue in Flow sits in a footer whose chips start at `footer_y`."""
    return (PANEL_W - 16 - CONTINUE_W, footer_y, PANEL_W - 16, footer_y + CHIP_H)


#: The footer's two chips at the *resting* band — what an importer means by
#: "where Copy is" when nothing has been said yet. A live frame reads them off
#: `_panel_layout`, which is the authority: the footer travels with the band's
#: bottom edge, and the band's bottom edge travels with its text.
COPY_RECT, SEND_RECT = _chip_rects(PANEL_H - FOOT_PAD - CHIP_H)

#: The panel's text budget. Tk wraps canvas text by pixel width and happily
#: wraps *past the bottom of the block it is given* — `.shots/11` drew a
#: three-line answer through the footer chips before this was measured. So the
#: band wraps itself, in characters: FONT_BODY measures about 7 px a
#: character and the blocks are 356-368 px wide.
#:
#: The caps are what a band may grow *to*, not what it is cut to. Two lines was
#: the fixed band's leftovers, and it meant a ten-line answer showed two and a
#: refined prompt could not be read before Send pasted it. Twelve is the
#: artboards' own scale — 216 px of result at 18 px a line, which with the
#: heard block, the footer and the foot still stands on a 1080 display.
LINE_CHARS = 52
HEARD_LINES_MAX = 4
RESULT_LINES_MAX = 12

#: The mode → panel map: which modes raise the panel on a hold, and what their
#: panel looks like. The mechanism (open on hold, `heard` ← partials and the
#: release's draft, `result` ← the reply, a Send chip when `send` is true) is
#: mode-generic; the entries are the whole of what differs. Type is never here
#: (README: "Type never opens a panel").
#: The panel a held draft is shown on (decisions.md 2026-12-04, "Companions"): the words
#: waiting for their window, with Send. Not a mode - Type and Refine both hold drafts for
#: an app that asks for one - so it has a key of its own in `PANEL_SPEC`.
DRAFTING = "drafting"
FAILURE = "failure"
REFINE_OUTCOME = "refine-outcome"
REFINE_PIECE = "refine-piece"
CANCELLED = "cancelled"
BROKEN_HOLD = "broken-hold"
HOLD_CEILING = "hold-ceiling"
CORRECTION = "correction"
APP_SETTINGS = "app-settings"
NOCA_TASK = "noca-task"
NOCA_QUIET_BLOCKS = 20
NOCA_PARTIAL_STABLE_SEC = 1.8
NOCA_INSTANT_QUIET_BLOCKS = 4
NOCA_INSTANT_STABLE_SEC = 0.26
NOCA_SPECULATIVE_STOP_QUIET_BLOCKS = 3
NOCA_CONTINUOUS_IDLE_SEC = 60.0
NOCA_SPEAK_TAIL_SEC = 0.85
NOCA_APPROVAL_MAX_RETRIES = 2
CARD_W = 300
CARD_GAP = 8
CARD_MODES = {FAILURE, REFINE_OUTCOME, REFINE_PIECE, CANCELLED, BROKEN_HOLD, HOLD_CEILING,
              CORRECTION, APP_SETTINGS, NOCA_TASK, "job"}

PANEL_SPEC = {
    REFINE: {
        # Refine.dc.html: the raw dictation in PLACEHOLDER grey under a "heard"
        # tag; the shaped text under a gold "refined for this repo" tag — no
        # accent bar, the tag carries the hue; the footer's Send pastes what
        # came back.
        "heard_tag": "heard",
        "heard_fill": PLACEHOLDER,
        # What the tag says when nothing else knows better. The words drawn are
        # `_result_tag`'s: the kind the session wrote the result as. It used to
        # read "refined for this repo" over every result, including an email and
        # including one written with no workspace set at all.
        "result_tag": kinds.KINDS[kinds.PROMPT].tag,
        "result_accent": REFINE_GOLD,
        "hint": "hold the mic to say more",
        "send": True,
    },
    CONVERSE: {
        # Ask.dc.html: the question is body text, not a grey transcript, and
        # carries no tag; the answer is a card with a violet left bar; the
        # footer is Copy and the hint — no Send — and, since Flow Home,
        # Continue in Flow where Send would be.
        "heard_tag": None,
        "heard_fill": TEXT,
        "result_tag": None,
        "result_accent": CARD_ACCENT,
        # Shorter than Refine's: Insert sits between Copy and the hint now.
        "hint": "hold to reply",
        "send": False,
        # The conversation's way to the page: every turn, typed follow-ups, notes.
        "continue": True,
        # The answer into the window you were working in, or the pinned one
        # (decisions.md 2026-11-24): Copy, click and Ctrl+V was three steps for the
        # thing most often done with an answer.
        "insert": True,
    },
}

PANEL_SPEC[FAILURE] = {
    "heard_tag": None,
    "heard_fill": TEXT,
    "result_tag": None,
    "result_accent": RECOVER,
    "hint": "",
    "send": True,
}

CARD_SPEC = {
    "heard_tag": None,
    "heard_fill": TEXT,
    "result_tag": None,
    "result_accent": None,
    "hint": "",
    "send": False,
}

PANEL_SPEC[DRAFTING] = {
    # The draft is the heard block, in body text; nothing comes back under it except
    # while the agent is rewriting it, when the tag row says so (`_waiting_line`).
    "heard_tag": "your draft - hold to add or change it, then send",
    "heard_fill": TEXT,
    "result_tag": None,
    "result_accent": None,
    "hint": "or say boom",
    "send": True,
}

#: A hand-off job's card ("go do it", decisions.md 2026-12-04, "Companions";
#: `flow/jobs.py`): which job and where it stands in the heard block, the plan or the
#: request in the result block on an orange bar - orange is "needs you" on this pill -
#: and, while it waits for you, Go ahead where Send sits and Not this beside Copy.
JOB = "job"
GO_LABEL, NOT_LABEL = "Go ahead", "Not this"
#: A hand-off job's secondary action. A busy Ask has only Stop it.

PANEL_SPEC[JOB] = {
    "heard_tag": None,
    "heard_fill": TEXT,
    "result_tag": None,
    "result_accent": RECOVER,
    "hint": "",
    "send": True,
    "decline": True,
}


def _refine_outcome_actions(pill):
    if pill._refine_outcome and pill._refine_outcome.get("failed"):
        return [("Try again", "try_refine", True)]
    if pill._changes_open:
        return [("Undo", "my_words_back", False), ("Done", "done", True)]
    return [("See changes", "see_changes", False),
            ("Undo", "my_words_back", False)]


def _failure_actions(pill):
    card = pill._failure_card
    if card is None:
        return []
    code = card["code"]
    if code == "secure_input":
        return [("How to turn it off", "secure_input_help", False),
                ("Paste again", "paste_last", True)]
    if code == "mic_gone":
        if card.get("level", 2) == 2:
            builtin = "Use MacBook mic" if sys.platform == "darwin" else "Use built-in mic"
            return [(builtin, "use_builtin_mic", False),
                    ("Paste them", "paste_last", True)]
        return [("Choose microphone", "choose_microphone", True)]
    if code == "key_helper_exited":
        return [("Restart", "restart_dictation", True)]
    if code == "permission_off":
        return [("Open Input Monitoring", "open_permissions", True)]
    return [(card["fix"]["label"], card["fix"]["action"], True)]


def _recovery_actions(pill):
    app = getattr(pill.session, "target_app", "")
    name = app.rsplit(".", 1)[0] if isinstance(app, str) and app else "target"
    label = f"Paste in {name}" if pill._panel_mode == BROKEN_HOLD else "Paste them"
    return [("Discard", "discard_recovery", False), (label, "paste_recovery", True)]


CARD_ACTION_SPECS = {
    REFINE_OUTCOME: _refine_outcome_actions,
    REFINE_PIECE: lambda _pill: [("See it", "see_piece", False),
                                 ("Start fresh", "start_fresh", False)],
    JOB: lambda pill: [] if pill._job_shown() is None or pill._job_shown().question is None else [
        ("See the plan", "job_plan", False), ("Go ahead", "job_go", True)],
    FAILURE: _failure_actions,
    CANCELLED: lambda _pill: [("Recover", "recover_cancelled", True)],
    BROKEN_HOLD: _recovery_actions,
    HOLD_CEILING: _recovery_actions,
    CORRECTION: lambda _pill: [("Don’t ask again", "dismiss_correction", False),
                               ("Always", "accept_correction", True)],
    APP_SETTINGS: lambda pill: [
        ("Change", "app_style", False), ("Change", "toggle_landing", False),
        ("Pin" if not pill.pinned else "Unpin", "toggle_pin", False)],
    NOCA_TASK: lambda pill: pill._noca_card_actions(),
}
CARD_PRIMARY = {FAILURE: "_failure_primary", DRAFTING: "_send_draft", JOB: "_job_primary"}
CARD_PRIMARY_LABEL = {JOB: GO_LABEL}
CARD_ON_CLOSE = {FAILURE: "_dismiss_failure"}

#: The modes' names on this surface (README, Workspace.dc.html). The shipped
#: UI's Dictate/Converse named the mechanism; the compact names the job.
MODE_NAME = {DICTATE: "Dictate", REFINE: "Refine", CONVERSE: "Ask"}

#: The standalone box (Workspace.dc.html's `.box`) the palette draws in: 360 px
#: wide, SHELL with a `RING_OUTER` border and the `RING_TOP` inset highlight.
#: Its rows, measured off the artboard. The Workbench setup box that shared it
#: became Flow Home's Settings and Models pages (decisions.md 2026-09-22).
BOX_W = 360
PALETTE_FIELD_H = 40
PALETTE_ROW_H = 30
PALETTE_FOOT_H = 34

#: TODO: spoken punctuation ("press enter", "tab"), resolved locally so Type
#: gets it without a CLI (design/compact/README.md). The session's decode
#: pipeline owns words; this belongs beside it, not in the pill.


def _round_rect(c, x1, y1, x2, y2, r, **kw) -> None:
    """A rounded rectangle on whichever target is drawing.

    `GdiCanvas` has a real one, built from quarter-circles; a `tk.Canvas` has
    only the smoothed polygon `ui.py` has always used. Dispatched rather than
    always sending the polygon, because GDI+ renders that spline wider than Tk
    does and a 26 px chip at radius 13 came out visibly ballooned.
    """
    rr = getattr(c, "round_rect", None)
    if rr is not None:
        rr(x1, y1, x2, y2, r, **kw)
        return
    _tk_round_rect(c, x1, y1, x2, y2, r, **kw)


def _capsule_points(x1, y1, x2, y2, inset=0.0) -> list:
    """The stadium as one open point run, from its top-left to its top-right.

    One path, sampled, rather than the arcs-plus-rectangles this drew before —
    and the reason is in `.shots/02-compact-hearing.png` from the run before
    this: a pieslice's *fill* and an arc's *stroke* do not rasterize onto the
    same pixels, so the ring stood a pixel outside the body and a dark halo
    ran around the inside of both caps, with a visible step where each
    straight run met its arc. Fill and stroke taken from the same points
    cannot disagree about where the edge is.

    `inset` pulls the path in by that many pixels, which is how a stroke that
    centres on its path stays inside a fill that stops at it.

    """
    x1, y1, x2, y2 = x1 + inset, y1 + inset, x2 - inset, y2 - inset
    r = (y2 - y1) / 2
    #: 24 points to the half-circle — a 7.5 degree step, which on a 17 px
    #: radius is a 2.2 px chord: below the eye's read of a curve at this size,
    #: and cheap enough for a 30 ms frame.
    steps = 24
    pts = []
    cy = y1 + r
    for i in range(steps * 2 + 1):  # the left cap, top tangent round to bottom
        a = math.pi / 2 + i * math.pi / (steps * 2)
        pts.append((x1 + r + r * math.cos(a), cy + r * math.sin(a)))
    for i in range(steps * 2 + 1):  # the right cap, bottom tangent round to top
        a = -math.pi / 2 + i * math.pi / (steps * 2)
        pts.append((x2 - r + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _flat(pts) -> list:
    """A point list as the flat `x1, y1, x2, y2, ...` Tk takes."""
    return [v for pt in pts for v in pt]


def _capsule(c: tk.Canvas, x1, y1, x2, y2, **kw) -> None:
    """The stadium, filled. One polygon over `_capsule_points`."""
    c.create_polygon(_flat(_capsule_points(x1, y1, x2, y2)), **kw)


def _capsule_ring(c: tk.Canvas, x1, y1, x2, y2, colour: str, width=1) -> None:
    """The stadium as a stroke, on the same points the fill uses.

    Inset by half the stroke, because a Tk line centres on its path: without
    it half of every stroke falls outside the body it is meant to trace, which
    is the halo this replaced.

    """
    # Aqua rounds half points up, leaving the bottom and right strokes
    # outside the layer mask. Keep the full one-point outline inside it.
    inset = width if sys.platform == "darwin" and isinstance(c, tk.Canvas) else width / 2
    pts = _capsule_points(x1, y1, x2, y2, inset=inset)
    pts = pts + [pts[0]]
    c.create_line(_flat(pts), fill=colour, width=width)


def _hit(rect, x, y) -> bool:
    """Whether (x, y) falls in a (x1, y1, x2, y2) chip rect — the panel's
    whole hit-testing vocabulary."""
    x1, y1, x2, y2 = rect
    return x1 <= x < x2 and y1 <= y < y2


def _wrap(text: str, line_chars: int):
    """Every line `text` needs at about `line_chars`, one at a time.

    Paragraph by paragraph on the explicit newlines, because **the shape is
    part of the text**. This used to be `text.split()`, which collapses the
    lot into one run of words — so Refine.dc.html's own worked example, a lead
    line and three bullets, drew as a single paragraph while Send pasted the
    real thing. A blank line stays a blank line and a line's leading
    indentation is kept and paid for out of its own width, so the artboard's
    indented "- fix the tests" is still indented and still fits.
    """
    for para in text.split("\n"):
        body = para.lstrip()
        indent = para[:len(para) - len(body)]
        words = body.split()
        if not words:
            yield ""  # a paragraph break: a row of its own, as it is in the text
            continue
        room = max(1, line_chars - len(indent))
        cur = ""
        for word in words:
            trial = f"{cur} {word}".strip()
            if cur and len(trial) > room:
                yield indent + cur
                cur = word
            else:
                cur = trial
        yield indent + cur


def _fit(text: str, line_chars: int, max_lines: int) -> str:
    """`text` wrapped to at most `max_lines` lines of about `line_chars`, with
    an ellipsis on the last when there was more.

    The band's answer to Tk's width-only wrapping: wrapped here, on the block's
    own line budget, the text cannot spill into the block below it. The budget
    is a cap rather than a fixed row count now — `_panel_layout` grows the band
    to whatever this returns, up to it.
    """
    lines: list[str] = []
    for line in _wrap(text.strip("\n").rstrip(), line_chars):
        if len(lines) == max_lines:
            lines[-1] = lines[-1].rstrip() + "…"
            break
        lines.append(line)
    return "\n".join(lines)


def _lines(fitted: str) -> int:
    """How many rows a `_fit` result occupies. Empty text is no rows at all,
    which is what lets a block with nothing in it cost the band nothing."""
    return len(fitted.split("\n")) if fitted else 0


class _Layout(NamedTuple):
    """Where every row of the panel goes this frame, and how tall the band is.

    One source of truth for the band: `_draw_panel` draws from it, `_panel_h`
    sizes the window from it, `_panel_click` and `_on_press` hit-test against
    it. Before this they were module constants that each described the same
    200 px band in a slightly different way, and the arithmetic did not close
    — the result's second line at 124 + 18 + 18 = 160 ran under the footer
    chips at 156 (`.shots/11-compact-refine-panel.png`).

    `heard` and `result` are the wrapped text, not the raw: the height was
    computed from these exact strings, so the block cannot draw more rows than
    the band was grown for.
    """

    band_h: int
    line_h: int
    heard: str
    heard_tag_y: int | None
    heard_y: int
    result: str
    result_tag_y: int | None
    result_y: int
    footer_y: int
    copy: tuple
    send: tuple
    #: The Refine panel's hand-editor chip, or None on a mode without one. Optional
    #: because it is genuinely optional — Copy and Send exist on both modes' footers and
    #: Edit exists on Refine's alone — rather than a rect parked off-screen that
    #: `_panel_click` would have to test and be careful about.
    edit: tuple | None = None
    close: tuple = CLOSE_RECT


class _Palette:
    """The Switch-workspace palette's state (Workspace.dc.html): the query,
    and the rows it leaves standing.

    Logic only, so a bare fixture can drive it — the window, the keys and the
    `set_workspace` call are CompactPill's, thin triggers beside it. The list
    is the folders Flow has been pointed at, most recent first: the profile's
    own record (`profile.workspaces`, written by `note_workspace`), so the
    order the profile keeps is already the palette's ranking, and a substring
    filter never re-sorts it.
    """

    #: The pinned last row (Workspace.dc.html). Choosing it clears the
    #: workspace, which is what `session.set_workspace(None)` already means.
    NONE = "No workspace — just talk"

    def __init__(self, workspaces) -> None:
        self.query = ""
        self.workspaces = list(workspaces)

    def type(self, ch: str) -> None:
        self.query += ch

    def backspace(self) -> None:
        self.query = self.query[:-1]

    def rows(self) -> list:
        """(label, is_none) per visible row: the query's substring hits in
        profile order, then the pinned row — always last, never filtered out."""
        q = self.query.lower()
        hits = [(w, False) for w in self.workspaces if q in w.lower()]
        return hits + [(self.NONE, True)]

    def choose(self, index: int = 0):
        """What the highlighted row (or row `index`) hands
        `session.set_workspace` — the path, or None for the pinned row."""
        label, is_none = self.rows()[index]
        return None if is_none else label


def _status_icon(c, name, x, y, colour):
    def line(*points):
        c.create_line(*(v + (x if i % 2 == 0 else y) for i, v in enumerate(points)),
                      fill=colour, width=1.4)

    if name == "send":
        line(1, 7, 13, 7)
        line(8, 2, 13, 7, 8, 12)
    elif name == "swap":
        line(1, 4, 13, 4, 10, 1)
        line(13, 10, 1, 10, 4, 13)
    elif name == "check":
        line(1, 7, 5, 11, 13, 3)
    elif name == "mute":
        glyphs.mic(c, x, y, colour, size=14, slash=True)
    elif name == "ask":
        glyphs.mode(c, x, y, colour, CONVERSE, size=14)
    elif name == "app":
        _round_rect(c, x, y + 1, x + 14, y + 13, 2, fill="", outline=colour)
        line(1, 5, 13, 5)
    elif name in ("info", "error"):
        c.create_oval(x + 1, y + 1, x + 13, y + 13, outline=colour, width=1.4)
        if name == "info":
            line(7, 4, 7, 5)
            line(7, 6, 7, 10)
        else:
            line(7, 4, 7, 8)
            line(7, 9, 7, 10)
    else:
        glyphs.copy(c, x, y, colour, size=14)


class CompactPill(tk.Tk):
    """The wordless capsule. Press and hold to talk, tap to switch mode."""

    #: Declared on the class, not only assigned in `__init__`, and that is
    #: load-bearing — the same reason every one of these carries in ui.py:
    #: `tk.Misc.__getattr__` forwards an unknown attribute to `self.tk`, so on
    #: an instance built with `__new__` — which is how every UI test fixture in
    #: this suite builds one — a missing name recurses until the stack ends
    #: instead of defaulting (item 32 found exactly this as a RecursionError
    #: through the full Pill). A class attribute is a real lookup that never
    #: reaches `__getattr__`; `__init__` overrides it per instance.
    lite = False
    #: Where the chord's trace goes, or None — the same declaration, and the same
    #: `__getattr__`-recursion reason, as `Pill.trace` in ui.py. Set by `__main__` in
    #: `build`, which is the only place that knows both designs.
    trace = None
    armed = False
    #: **Whether hands-free is on, as opposed to whether the ring is green.** Separate
    #: from `armed` because a push-to-talk hold borrows `armed` for the length of the
    #: hold, and `_toggle` used to read that borrow as "hands-free is already running" —
    #: so the double tap stopped hands-free instead of starting it. Class-level for
    #: `lite`'s reason: a fixture built with `__new__` must not recurse into `self.tk`.
    _handsfree = False
    _handsfree_result = ""
    _handsfree_run = None
    _landing_run = None
    _pin_lost_during_capture = False
    _handsfree_tail = False
    _handsfree_revision = None
    #: When hands-free last heard something, for its two-minute way out.
    _handsfree_heard_at = 0.0
    hotkeys = None
    on_send = None
    settings_path = None
    #: `_tick`'s re-schedule and `quit_app`'s idempotence both read this, so a
    #: bare fixture has to find it here. True: a fixture that drives `_frame`
    #: directly is alive by definition.
    _alive = True
    #: The Mac's front-app record (`_mac_give_back`): class defaults, so a fixture
    #: built with `__new__` finds real values instead of recursing through Tk.
    mac_last_front = 0
    mac_last_front_app = ("", "")
    _gave_back = False
    _mac_give_back_pending = False
    #: Which of `profile.DESIGNS` this class *is* — ui.py:2492's field, and the
    #: same two readers: the menu's `(current)` marker and `switch_design`'s
    #: refusal to rebuild the surface already on screen. Uppercase because
    #: `design()` a few methods down is this class's device-to-design-pixel
    #: conversion, and one of the two names had to give.
    DESIGN = "compact"
    #: The design this surface asked to be replaced by, or None for "nobody
    #: asked" — read by `__main__` the moment `mainloop()` returns.
    switch_to: str | None = None
    #: The eased and the drawn level, read by `_frame` and `_draw`. A bare
    #: fixture draws the silent meter these describe.
    _eased_level = 0.0
    _meter_level = 0.0
    _wave_phase = 0
    _wave_tick = 0
    #: Frames of error flash left. Zero — no flash — is what a fixture reads.
    _flash = 0
    #: The press's two clocks and two flags: when the button went down, where
    #: (root coordinates, for the drag slop), whether it has travelled since,
    #: and whether the frame pump has already turned it into an utterance. All
    #: idle here, which is the state a fixture that never touched a mouse
    #: should read as — the same four, for the same reason, as ui.py's press
    #: defaults at flow/ui.py:2394-2398.
    _press_at: float | None = None
    _press_xy = (0, 0)
    _press_moved = False
    _press_talking = False
    #: Where inside the window the press landed, so a drag moves the pill by
    #: the pointer's travel rather than snapping its corner to the cursor.
    _drag = (0, 0)
    #: `tkfont.Font(...).measure` per font spec, built on demand by `_measure`.
    _fonts: dict = {}
    #: One line's height per font spec, asked of the painter once by
    #: `_line_height` — the same cache `_fonts` is and for the same reason: the
    #: panel's layout is recomputed every frame and a measurement that cannot
    #: change between frames should be paid for once. A bare fixture reads the
    #: empty class default and gets `LINE_NOMINAL` back.
    _line_h: dict = {}
    #: Where the frame draws, and where a box's frame draws. `None` on a bare
    #: fixture, which never presents; `_draw` sets `paint` from the canvas in
    #: `__init__`, and the tests hand it their recording fake directly.
    paint = None
    _box_paint = None
    #: Device pixels per design pixel on this window's monitor. 1.0 until
    #: `__init__` asks, and 1.0 for good on a DPI-unaware process, a Mac or a
    #: Linux desktop — so a fixture that never asked reads the identity.
    k = 1.0
    #: Where the window is, and where the capsule's top edge is, both in
    #: device pixels and both *tracked* rather than read back. `winfo_rootx`
    #: and `winfo_rooty` lag a `geometry` call by a frame or two — the same
    #: staleness `_open_box` records for its own anchor — so a `_sync_shell`
    #: that read them re-anchored off the position before last and walked the
    #: window down the screen by the panel's height each time. At 100 % that
    #: was survivable and unnoticed; at 300 % it is 600 px a step, and the
    #: pill left the bottom of the display.
    _shell_xy = (0, 0)
    _capsule_y = 0
    _row_offset = None
    _recording_shape = False
    _tooltip_shape = None
    _last_group_inset = 0
    #: The monitor this window is placed against, as the two rectangles the
    #: shipped design places against — `full` to centre on, `work` to stand on.
    #: Class defaults so a `__new__`-built fixture can read them without a Tk.
    #: Refreshed by `_sync_monitor`, because a pill that can be dragged can be
    #: dragged onto another monitor and these were read once, in `__init__`.
    full = (0, 0, 1920, 1080)
    work = (0, 0, 1920, 1080)
    #: Every monitor's bounding box — what a *drag* may cross, as against the
    #: one monitor a placed window is clamped into. `None` until a
    #: `_sync_monitor` has answered, which is what makes `_move_window` fall
    #: back to `work` on a fixture that has no Win32 to ask.
    desktop = None
    #: `_sync_monitor`'s frame counter, on the class for the reason all of
    #: these are: `_frame` increments it, and a fixture that drives `_frame`
    #: directly has no `__init__` to have set it.
    _frame_no = 0
    #: The right-click menu, built in `__init__`. None on a fixture, and
    #: `_on_menu` checks rather than assuming. `_mode_var` is the radios'
    #: tick, on the instance because a Tk variable dies with the frame that
    #: created it (see `_populate_menu`).
    _menu = None
    _mode_var = None
    #: What the last `draft` event carried — the text the send path hands
    #: over, and what item 3's panel `heard` block will read. "" on a fixture,
    #: which is also the true answer for a pill that has heard nothing.
    _last_draft = ""
    #: Armed by a release that has words to send; fired by `_pump_send` once
    #: the decoder is finished with them. The send path's whole state, and
    #: False on a fixture for the same reason the press flags are idle there.
    _send_pending = False
    #: What the draft held when the hold in flight began. `_talk_end` compares
    #: against it to tell "the decode landed early" from "there were already
    #: words here" — see there. "" on a fixture, and "" is also the true answer
    #: for a pill whose session has never drafted anything.
    _draft_at_hold = ""
    _draft_rev_at_hold = None
    #: When the wait above was armed, for its ceiling (`PTT_PASTE_WAIT_SEC`).
    #: `Pill._ptt_wait` is one attribute doing both jobs; here the two flags
    #: already say *which* wait is armed, so this says only when. None is no
    #: wait, which is what a fixture reads.
    _send_since: float | None = None
    #: Whether `_fast_tick` is scheduled. Its own flag rather than a read of
    #: the wait, because the clock outlives one turn of it: the release arms,
    #: the tick fires, and the same tick decides whether to book the next one.
    #: `_quicken` looks in `__dict__` rather than here — see there.
    _fast_ticking = False
    #: The window Send is aimed at, polled by `_track_target` the way ui.py's
    #: own `paste_target` is (flow/ui.py:2486). None on a fixture, which is
    #: also the Lite answer: no target-window awareness, and `paste()` asks
    #: the foreground instead.
    paste_target = None
    #: The window the pin holds every paste to, 0 while nothing is pinned — see
    #: `_toggle_pin`. Its process id with it, because Windows hands a closed
    #: window's handle out again, and the name the strip gives it. Class-level
    #: for `_draw`, which reads `pinned` on every frame.
    pinned = 0
    pinned_pid = 0
    _pin_editor = None
    pinned_name = ""
    #: While pinned, the last window in front that was neither Flow's nor the
    #: taskbar — the one you are reading in, which `paste_target` stops
    #: following once pinned. A tray Paste last hands the foreground back to
    #: it (`_pump_paste_last`), so `_hand` has somewhere to go back to.
    _last_front = 0
    #: A Paste last waiting to happen, (text, since, restore), or None — see
    #: `_paste_last`. Class-level so the frame's pump finds a real None on a
    #: `__new__`-built fixture instead of recursing into `self.tk`.
    _paste_last_wait = None

    #: When the hook's "a key went down" was first seen and not yet believed
    #: (`_typed_since`, `time.perf_counter`), or None. Class-level for the reason
    #: `_paste_last_wait` is: a fixture that never ran `__init__` finds a real None.
    _touched_at = None
    #: Where the talk keys go back to (decisions.md 2026-09-23, "Ask's own hold"):
    #: the dictation mode the Ask keys took the pill away from — Type or Refine —
    #: and Type when the pill was tapped to Ask by hand. The hand picks the side;
    #: the tint no longer has to be read before a hold.
    _dictate_side = DICTATE
    #: Whether the hold in flight is the Ask keys'. Their release is theirs to
    #: end, and an Ask hold that was refused (no agent CLI) must not end a
    #: hands-free utterance the toggle started.
    _ask_hold = False
    #: The window a held draft is for, or None when no draft is held (`_show_draft`).
    _drafting = None
    #: The hand-off job the card is showing, or None (`_show_job`).
    _job = None
    #: The card's sentence while a question waits for a busy session (`_busy_news`).
    _busy_text = ""
    #: The outline round a pictured window (`flow/outline.py`), made on first use.
    _outline = None
    _outline_tick = 0
    #: Whether Writing tools and Ask raise the panel while you talk, as they did until
    #: 2026-11-22 (`Profile.panel_flows`, and decisions.md of that date, "The pill is an
    #: indicator"). False is the product: a Refine lands where you were typing, an
    #: answer shows on a card that needs nothing, and a tap does not change the mode.
    #: `__init__` reads it from the profile; a fixture built with `__new__` gets this.
    panel_flows = False
    #: A Refine that will land when it comes back: the window it was said into and the
    #: words as said, which are what goes in if the CLI does not answer. None when
    #: nothing is on its way.
    _landing = None
    _landing_gen = 0
    _landing_id = 0
    _refine_clipboard = False
    _hand_copied = False
    _refine_target = None
    _next_style = ""
    _dictation_target = None
    #: Whether the strip is carrying the waiting line, so it can be let go of.
    _waiting_said = False
    #: The newest words heard in the hold that is down, for the strip. "" between holds.
    _hold_words = ""
    #: The listening line as it was last put above the pill, so what a hold ended in
    #: can be said over it: that line is the hold talking, not an answer to it.
    _listening_said = ""
    #: When the last frame ran (`time.perf_counter`), for the `stall` record.
    _frame_at = None
    #: The kinds of frame failure already written to the trace (`fault`), so one that
    #: repeats every 30 ms is one line. Replaced, never mutated: a class default.
    _faults_traced: frozenset = frozenset()
    #: When a talk-keys hold began on Ask, while it waits `SIDE_SETTLE_SEC` to
    #: leave it — or None. See `_settle_side`.
    _side_since = None
    #: A correction to a Type paste waiting for the hand to leave the keys —
    #: when it started waiting, or None. See `_pump_retype`.
    _retype_wait = None
    #: The panel's whole state: open or not; the mode it was opened for, which
    #: is what its spec lookup keys on — the drawing follows the mode that
    #: *raised* it, so an answer landing after a mode switch still draws as
    #: the Ask it is; the heard block's text and whether it is final (a
    #: partial draws italic, the draft does not); the result block's text; and
    #: the release-armed ask waiting on its draft. All closed and empty on a
    #: fixture, which is the resting pill.
    _panel_open = False
    _panel_mode = None
    _panel_heard = ""
    _panel_heard_final = False
    _panel_result = ""
    _ask_pending = False
    #: Whether the hold in flight has yet to say anything. Set by a panel-mode
    #: `_talk_start` and cleared by the first thing that arrives — a `partial`,
    #: or `_ask` when the question fires. It is what moves "the next hold
    #: starts fresh" (Ask.dc.html) from the press to the words: a hold that
    #: hears nothing must leave the answer on screen exactly as it was, and
    #: clearing at the press destroyed it before a syllable had landed. False
    #: on a fixture, which is a pill holding nothing.
    _hold_fresh = False
    #: The window's current size: PILL_W × PILL_H alone, PANEL_W ×
    #: (PANEL_H + PILL_H) with the band. `_sync_shell` no-ops on equality,
    #: which is what a bare fixture's values describe.
    _flow_bounds = None
    _saved_row_anchor = None
    _shell_w = PILL_W
    _shell_h = PILL_H
    #: The outside-click poll's edge detector: the button's last read.
    _outside_was_down = False
    #: The tray's three states (the escape hatch the canvas said no to and
    #: 2026-09-03 kept — design/compact/README.md): the icon, the queue it
    #: puts its clicks on, and whether the window is hidden behind it. All
    #: idle on a fixture, which is a pill that was never hidden.
    _tray = None
    _tray_events = None
    _hidden = False
    #: Where the window was when it was hidden, so `show_from_tray` puts it
    #: back rather than where the window manager feels like.
    _home = None
    #: Settings chooses the launch default. The menu can override it for this run.
    menu_bar = False
    pill_wanted = True
    #: The standalone box (the workspace palette) and its state: None when
    #: closed — which is all a fixture ever sees. `_palette` holds the
    #: palette's logic while its box is open; `_box_kind` says which box.
    _box = None
    _box_canvas = None
    _box_kind = ""
    _palette = None
    #: The box's anchor: left edge and bottom row, recorded at open because
    #: `winfo_*` lags a `geometry` call by a frame and `_sync_box` re-heights
    #: off them. Zero on a fixture, whose box is never open.
    _box_x = 0
    _box_foot = 0
    #: The three fallback states the ring can be in without a session state
    #: behind them (States.dc.html). `_mic_gone` is the persistent one: the
    #: mic is blocked or unplugged, so the glyph wears a slash and the ring
    #: stays red until a capture answers — the one gesture the pill refuses
    #: outright. `_recover` is the orange launch notice's countdown. `_copied`
    #: is Lite's clipboard notice's countdown. All zero/False on a fixture,
    #: which is a healthy pill.
    _mic_gone = False
    _recover = 0
    #: Frames of notice strip left, and what it says. `_copied` was this
    #: with one hardcoded sentence; the strip is the same strip.
    _notice = 0
    _notice_text = COPIED_TEXT
    _notice_action = ""
    _notice_action_label = ""
    _outcome_until = 0.0
    #: How wide the strip has to be for its words. The primary pill is 192 px and a
    #: sentence is not: measured when the notice is set, because a strip that
    #: keeps the capsule's width simply cuts its own message in half — which
    #: is what `.shots/22-compact-mic-silent.png` showed the first time.
    _notice_w = PILL_W
    #: When the hold in flight opened the microphone. Its own clock rather
    #: than `_press_at`, because `_on_release` clears that *before* calling
    #: `_talk_end` — so a release measuring against it measured zero, and the
    #: silence check below could never fire on a real hold.
    _hold_since = None
    #: The loudest level seen during the hold in flight, so a release can tell
    #: a quiet room from a microphone that is delivering nothing at all.
    #: Whether the CLI's failure line is what's in the result block — so Copy
    #: and Send hand over the raw dictation instead, because unrefined text
    #: beats no text.
    _panel_failed = False
    #: The capsule's y-offset inside the window — the panel band's height at
    #: the last `_sync_shell`. The capsule's screen position is the anchor
    #: every resize keeps ("the pill never hides and never moves").
    _capsule_off = 0
    #: Whether the window is out of the activation chain. Set in `__init__`
    #: from `_no_activate`'s read-back; False on a fixture, which is the
    #: Lite/Mac answer `_on_menu`'s foreground borrow keys off.
    no_activate = False
    #: What `_draw_key` answered for the frame currently on screen, or None
    #: for "whatever is up there, do not trust it". A class default because
    #: `_frame` reads it before anything has ever set it — and None on a bare
    #: fixture is the honest answer: nothing has been composited at all.
    _drawn_key = None
    last_silent_blocks: int | None = None
    _snapshot = None
    _snapshot_sig = None
    _snapshot_tick = 0
    _diff_cache = None
    _surface_focus_seq = 0
    _profile_save_lock = None
    _failure_card = None
    _failure_dismissed = ""
    _failure_strip_code = ""
    _notifications = None
    _health_sent = None
    _split = True
    _hover_part = ""
    _hovering = False
    _focus_before_click = None
    _split_open_at = None
    _split_close_at = None
    _split_hint = False
    _split_tooltip_visible = False
    _click_utterance = False
    _click_return_mode = None
    _click_window = None
    _cancelled_words = ""
    _split_press = ""
    _capsule_menu = None
    _refine_outcome = None
    _changes_open = False
    _card_title = ""
    _noca_capture = ""
    _noca_reply_request_id = ""
    _noca_revision = -1
    _noca_notice = ""
    _noca_continuous_active = False
    _noca_continuous_capture = False
    _noca_continuous_handled = ""
    _noca_listen_since = 0.0
    _noca_draft_changed_at = None
    _noca_last_draft_rev = None
    _noca_partial_text = ""
    _noca_partial_since = None
    _noca_speculative_text = ""
    _noca_prelaunched_app = ""
    _smart_turn = None
    _smart_turn_key = 0
    _noca_speak_started_at = 0.0
    _noca_speak_min_end_at = 0.0
    _noca_speak_ended_at = 0.0
    _noca_first_heard_at = 0.0
    _noca_recent_spoken = ()
    _noca_echo_tracker = None
    _noca_was_speaking = False
    _noca_approval_retries = 0
    _noca_rearm_after = 0.0
    _noca_last_spoken = ""
    _noca_overlay = None
    _noca_overlay_bound_mgr = None
    _correction_pair = None
    _hide_until = 0.0
    landing_probe = None

    def __init__(
        self, session: Session, on_send=None, hotkeys=None, arm=False,
        settings_path=None, lite=False,
    ) -> None:
        # Asked before Tk exists, because Tk's start is what takes it: measured on
        # a Mac (Tk 9.0.4, 2026-12-06), the app in front before `Tk()` was the one
        # the person launched Flow from, and after it was "python" — Aqua
        # activates a new Tk app as it starts. `_mac_give_back` returns it.
        self.mac_last_front = mac_front_pid() if sys.platform == "darwin" else 0
        self.mac_last_front_app = (
            self._mac_front_identity(self.mac_last_front)
            if sys.platform == "darwin" else ("", "")
        )
        self._profile_save_lock = threading.Lock()
        super().__init__()
        set_icon(self)
        if sys.platform == "darwin":
            # The `osascript` paste route (no Swift toolchain, so no key helper) reads
            # this to hand the front back after a click on the pill. Only when the module
            # is already loaded: the pill does not decide whether Flow pastes.
            injector = sys.modules.get("flow.inject_mac")
            if injector is not None:
                injector.last_front = self._verified_mac_last_front
        self.session = session
        # The session asks this pill for the front window's title when Refine is
        # about to write (`Session.kind_here`); see `_front_title`.
        session.title_probe = self._front_title
        # Which window the Ask panel's eye pictures (`Session.want_screen`); see
        # `_screen_window`.
        session.window_probe = self._screen_window
        self.panel_flows = (sys.platform != "darwin" and
                            getattr(session.profile, "panel_flows", False) is True)
        # A second hold may say more only where a result stays up to say more about:
        # the panel flow (`Session.refine_says_more`). Landed text is changed the way
        # any paste is, by saying so.
        session.refine_says_more = self.panel_flows
        session.refine_lands = not self.panel_flows
        self.on_send = on_send
        self.hotkeys = hotkeys
        self.lite = lite
        self.settings_path = (
            Path(settings_path) if settings_path is not None else None
        )
        self.armed = False
        self._eased_level = 0.0
        self._meter_level = 0.0
        self._flash = 0
        self._press_at = None
        self._press_xy = (0, 0)
        self._press_moved = False
        self._press_talking = False
        self._drag = (0, 0)
        self._fonts = {}
        self._line_h = {}
        self._last_draft = ""
        self._send_pending = False
        self._send_since = None
        # The instance's own False, and it is what `_quicken` tests for: the
        # class default above is a real lookup for `_fast_tick` to read, and
        # `__dict__.get` — which is how `_quicken` avoids recursing on a bare
        # fixture — never sees a class attribute.
        self._fast_ticking = False
        self.paste_target = None
        #: A Paste last waiting to happen: (text, since, restore). See `_paste_last`.
        self._paste_last_wait = None
        self._dictate_side = DICTATE
        self._ask_hold = False
        self._side_since = None
        self._retype_wait = None
        self._panel_open = False
        self._panel_mode = None
        self._panel_heard = ""
        self._panel_heard_final = False
        self._panel_result = ""
        self._ask_pending = False
        self._hold_fresh = False
        self._shell_w = PILL_W
        self._shell_h = PILL_H
        self._outside_was_down = False
        self._tray = None
        self._tray_events = queue.Queue()
        self._hidden = False
        self._home = None
        self.menu_bar = False
        self.pill_wanted = getattr(session.profile, "pill_shown", True) is not False
        self._box = None
        self._box_canvas = None
        self._box_kind = ""
        self._palette = None
        self._mic_gone = False
        self._recover = 0
        self._notice = 0
        self._notice_text = COPIED_TEXT
        self._notice_action = ""
        self._notice_action_label = ""
        self._outcome_until = 0.0
        self._panel_failed = False
        self._capsule_off = 0

        # The window. `_shell_window` applies the five probed attributes and
        # answers with the background the canvas must agree with — see its
        # docstring for why the background is returned rather than assumed.
        # Where it opens, and this was missing: the window was given a size and
        # no position, so Windows dropped it in the top-left corner — over the
        # menu bar of whatever was behind it, which is the one place a
        # always-on-top pill must not be. `bottom_centre` is the shipped
        # design's own arithmetic (FluidVoice's `positionWindow`): centred on
        # the monitor under the pointer, stood clear of the taskbar. The same
        # place, on every machine, whatever is docked to which edge.
        # Asked once the window exists, because it is a property of the
        # monitor the window is on and there is no window before now.
        self.k = paint.scale_for(self)
        self.full, self.work = _pointer_monitor(
            self.winfo_screenwidth(), self.winfo_screenheight(), self)
        x, y = bottom_centre(self.dev(PILL_W), self.dev(PILL_H),
                             self.full, self.work,
                             round(COMPACT_BOTTOM_OFFSET * self.k))
        place = f"{self.dev(PILL_W)}x{self.dev(PILL_H)}+{x}+{y}"
        self.geometry(place)
        self._shell_xy = (x, y)
        self._capsule_y = y
        bg = _shell_window(self, lite, PILL_ALPHA)
        # Asked again, after the frame came off, because on Aqua the frame
        # coming off forgets it. Measured on a Mac (Tk 9.0.4, 2026-12-06):
        # `geometry` then `-stylemask ""` left the root at Tk's default
        # 200x200 in the top-left cascade slot — the pill was a square in the
        # corner — while the other order kept 192x34 at bottom centre. A
        # Toplevel loses less but still loses: it slides down by the 28 px
        # title bar it no longer has. Every other window here is given its
        # geometry after `_shell_window` already; this one is placed first
        # because the monitor it is placed on has to be asked of a window. On
        # Windows it is the same geometry twice, which changes nothing.
        self.geometry(place)
        self.configure(bg=bg)
        self.canvas = tk.Canvas(
            self, width=self.dev(PILL_W), height=self.dev(PILL_H), bg=bg,
            highlightthickness=0, bd=0,
        )
        self.canvas.pack(fill="both", expand=True)
        # What the frame actually draws on. `painter_for` answers with a
        # `GdiCanvas` where Windows can composite per-pixel alpha and with
        # this canvas everywhere else — same calls either way, which is why
        # every `_draw_*` below takes the target as an argument and none of
        # them knows which it got.
        #
        # The key comes off when it does: `-transparentcolor` and a layered
        # window are two answers to the same question, and Windows honours the
        # key, so leaving it set would punch the pill's own `SHELL` pixels out
        # of the bitmap we just antialiased.
        self.paint = paint.painter_for(self.canvas, PILL_W, PILL_H, lite,
                                       PILL_ALPHA, self.k)
        if getattr(self.paint, "antialiased", False):
            _unkey(self)
        # Once the window is on screen: the NSWindow is found by its frame, and an
        # unmapped window has none yet.
        if sys.platform == "darwin":
            self.after(50, self._mac_reshape)

        # Three gestures on one button (README: "Tap (< PILL_HOLD_SEC) cycles
        # the mode; hold talks; right-click is the only menu"). The hold is
        # not a timer of its own: the 30 ms frame is the only clock this pill
        # has — the same rule ui.py states for its dots and its flash — so a
        # press past the threshold becomes an utterance in `_pump_press`, and
        # a release that never got there is a tap.
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._on_menu)
        for event in ("<Enter>", "<Leave>", "<Motion>"):
            self.canvas.bind(event, self._canvas_hover)
        if sys.platform == "darwin":
            # A Mac's other right-click. Tk 9 on Aqua reports the secondary button
            # as Button-3, as everywhere (its tk.tcl: `<<ContextMenu>> <Button-3>`),
            # but a trackpad with secondary click switched off — or a one-button
            # mouse — has only Control-click, which Tk delivers as a plain
            # Control-Button-1. Bound, it is the menu; unbound, it fell through to
            # `<ButtonPress-1>` and was a tap or a hold. The more specific binding
            # wins the press; the release that follows finds no press and is a
            # no-op (`_on_release`).
            self.canvas.bind("<Control-ButtonPress-1>", self._on_menu)
        # The panel's Esc (README: "Send / Esc / click-outside closes"). The
        # window is out of the activation chain, so this only ever fires where
        # the style cannot take (Lite, a Mac); everywhere else Esc is the
        # `cancel` hotkey, which is global and does not ask who has focus.
        self.bind("<Escape>", lambda _e: self._cancel())

        self._menu = self._pill_menu()
        self._populate_menu(self._menu)

        # Out of the activation chain, like every Flow window (ui.py:2570). Not
        # cosmetic: a window the click *activates* is raised and focused by it,
        # which both disturbs the z-order under the always-on-top band and earns
        # the popup a foreground it must then be refused — see `_on_menu`.
        self.no_activate = _no_activate(self)

        if arm:
            try:
                self.session.start()
            except Exception:
                # No microphone, a device held exclusively elsewhere. Stay
                # disarmed and slash the glyph, rather than showing a green
                # ring over a capture that does not exist — `_toggle`'s rule,
                # kept here.
                self._flash = FLASH_FRAMES
                self._mic_gone = True
            else:
                self.armed = True

        # States.dc.html's orange case, detected once, at launch.
        self._check_workspace_gone()

        # The icon goes up now, because the pill's menu no longer carries a
        # way out — see `_start_tray`. A machine with no notification area
        # says so by returning False, and nothing here depends on it.
        self._start_tray()
        self._mac_app_hooks()
        if sys.platform == "darwin":
            self._mac_give_back_pending = True
            self.after(400, self._mac_give_back)

        self.after(30, self._tick)

    # `mainloop` is tk.Tk's own, and that is deliberate: __main__.py drives
    # this class exactly as it drives Pill — construct, `mainloop()`, and
    # `quit_app()` out of the KeyboardInterrupt clause.

    def dev(self, v) -> int:
        """A design length in device pixels — what Tk geometry now takes.

        Every size in this module is written in the units
        `design/compact/gen.py` uses, and the whole DPI story is that those are
        no longer the units the screen is measured in: on a 300 % display a
        192 px primary pill is a 576 px window holding a bitmap GDI+ drew at 576 px.
        Rounded, not floored, so a 34 px pill at 150 % is 51 and not 50 — half
        a pixel of drift at the bottom edge is a hairline outside the window.

        Not clamped to a minimum, because this converts offsets as well as
        sizes and a zero offset is a real answer: floored at one, a closed
        panel moved the capsule a pixel every time it was drawn. Sizes here
        are constants that are never zero, and the bitmap clamps its own.
        """
        return round(v * self.k)

    def design(self, v) -> float:
        """A device length back in design pixels, for hit-testing.

        Tk reports pointer coordinates in device pixels once the process is
        DPI-aware, and every rectangle this module tests against is written in
        design pixels. Without this the panel's chips move out from under the
        pointer by exactly the scale factor.
        """
        return v / self.k

    def quit_app(self) -> None:
        # Idempotent, for the reason ui.py's is: ctrl+C reaches here down
        # either of two paths (caught in `_tick`, or escaping `mainloop`) and
        # nothing upstream can tell which one ran.
        #
        # `detach` below is this minus the session, the hotkeys and the words —
        # the window half, for a design switch rather than a quit.
        if not self._alive:
            return
        self._alive = False
        try:
            # Before the hotkeys and before the window: an icon outliving its
            # process is a ghost in the notification area that only a hover
            # clears (ui.py:4114-4118, whose order this keeps).
            if self._tray is not None:
                self._tray.stop()
            if self.hotkeys is not None:
                self.hotkeys.stop()
            overlay = getattr(self, "_noca_overlay", None)
            if overlay is not None:
                overlay.close()
                self._noca_overlay = None
            self.session.close()
            for painter in (self.paint, self._box_paint):
                close = getattr(painter, "close", None)
                if close is not None:
                    close()
        finally:
            self.destroy()

    # -- the design switch ---------------------------------------------------

    def switch_design(self, name: str) -> None:
        """Put the other design on screen, in place of this one, now.

        ui.py's `switch_design` in this surface's idiom, and the same contract
        both halves of the switch depend on: store the name, set `switch_to`,
        and hand the window back. `__main__`'s loop reads `switch_to` when
        `mainloop()` returns and builds the other class against the session,
        the hotkeys and the `on_send` this surface was already driving — so the
        draft, the thread, the workspace and the mode all cross the seam, and
        the window does not.

        Refused for the design already running and for a name that is not one
        of `DESIGNS`: the row marked `(current)` would otherwise blank the
        screen to redraw the same pill.

        This surface already printed rather than noted — a wordless pill has
        nowhere to put a sentence — so the two exceptional cases keep their
        lines, and the error flash they used to set goes: this is the one row
        whose window is gone before the next frame, so a flash here is a colour
        nobody sees. The switch itself says nothing: `__main__` prints
        `design: <name>` as it builds the successor, which is the same sentence
        one frame later and on a window that will still be there to have said
        it.
        """
        if name == self.DESIGN or name not in DESIGNS:
            return
        profile = getattr(self.session, "profile", None)
        if profile is None:
            # `--no-profile`. The surface really does change — that is this
            # process, and this process is what the flag is about — so the note
            # is about the next launch rather than about this press.
            print(f"flow: design: {name} - not remembered, launched with "
                  "--no-profile", flush=True)
        else:
            profile.design = name
            # A setting somebody chooses once, so a save that failed has to be
            # visible now rather than at the next launch that ignores it.
            if not profile.save():
                print(f"flow: could not save {profile.path}", flush=True)
        self.switch_to = name
        self.detach()

    def detach(self) -> None:
        """Take this surface off the screen and leave the session running.

        `quit_app` minus three lines, each omitted on purpose: the session is
        **not** closed, the hotkeys are **not** stopped and — the compact
        surface's own — the painters *are*, because a `GdiCanvas` holds a DIB
        and a GDI+ graphics for a window that is about to stop existing.

        The microphone is handed back. A pill that was armed pauses first,
        because the surface built next starts disarmed and a device left open
        under a window that is not pumping it is the failure of 2026-09-04 in
        full: the chord opened the mic into a frame loop that never read a
        sample, and for six reports it looked like a broken microphone.
        `pause()` and not `mic.stop()`, so the health check knows this was
        deliberate and does not helpfully reopen it.

        The pending `after` callbacks go before the window does — see
        `ui.Pill.detach` for the second interpreter that would otherwise
        inherit them. The frame in flight is already covered: `_present`
        catches the TclError a destroyed window raises and clears `_alive`,
        and `_tick`'s re-schedule reads the same flag.
        """
        if not self._alive:
            return
        self._alive = False
        try:
            if self._tray is not None:
                self._tray.stop()
            if self.armed:
                self.session.pause()
            for painter in (self.paint, self._box_paint):
                close = getattr(painter, "close", None)
                if close is not None:
                    close()
        finally:
            self._cancel_pending()
            self.destroy()

    def _cancel_pending(self) -> None:
        """Drop every `after` this window still has outstanding. Never raises."""
        try:
            pending = self.tk.eval("after info").split()
        except Exception:
            return
        for aid in pending:
            try:
                self.after_cancel(aid)
            except Exception:
                pass

    # -- the pump ----------------------------------------------------------

    def _tick(self) -> None:
        """Drive one frame. Must never propagate an exception.

        The re-schedule is in `finally`, for the reason ui.py's `_tick` states
        at length: a raise out of this callback would break the `after()` chain
        and leave a pill on screen but dead, and for an always-on widget that
        is the worst available failure mode. An error becomes a red flash —
        which on this pill is the whole vocabulary for "something is wrong" —
        and the loop carries on.
        """
        try:
            self._frame()
        except KeyboardInterrupt:
            # Tcl's event loop is C, so a pending SIGINT is raised where Python
            # bytecode next runs — here. Taken as the quit it was, as ui.py
            # does, because the alternative is a microphone left open.
            self.quit_app()
        except Exception as exc:
            self._flash = FLASH_FRAMES
            traceback.print_exc()
            # Into the trace too, once per kind, by class name and never the message: a
            # frame that raises before `session.tick()` reads no microphone at all, and
            # the console it printed to is usually closed by the time anyone asks why
            # the first holds heard nothing (2026-11-24).
            kind = type(exc).__name__
            if self.trace is not None and kind not in self._faults_traced:
                self._faults_traced = self._faults_traced | {kind}
                try:
                    self.trace("fault", reason=kind)
                except Exception:
                    pass
            # And repaint anyway, because the line that raised was in front of
            # the one that draws: `_draw()` is the last thing `_frame` does, so
            # anything raising in a pump aborts the frame *before* the repaint.
            # NEEDS_YOU.md records the same failure on the shipped surface —
            # "an exception in the frame pump leaves the row painted at the
            # last width, under a window that has already been resized" — and
            # here it is worse: with the layered path there is no Tk canvas
            # underneath still holding the last frame's items, so the last
            # *presented bitmap* stays on screen — at whatever size
            # `_sync_shell` has since changed to — until a frame succeeds. It
            # never does, if the pump raises every frame. The flash above is
            # the report; this is what makes it visible.
            try:
                self._draw()
            except Exception:
                # A draw that itself raises cannot recurse into this handler or
                # take the clock down with it. One frame that drew nothing is a
                # stale pill; a broken `after` chain is a dead one, and the
                # `finally` below is the only thing standing between them.
                pass
        finally:
            if self._alive:
                self.after(30, self._tick)

    def _frame(self) -> None:
        """One pull of the session: tick or collect, drain, ease, draw."""
        now = time.perf_counter()
        self._pump_split()
        last, self._frame_at = self._frame_at, now
        if last is not None and now - last >= STALL_SEC and self.trace is not None:
            # This loop did not run for that long. Everything Flow does goes through
            # it, so the gap is the reason nothing answered - written down, because
            # there was nothing on screen to say it and nobody can see it afterwards.
            self.trace("stall", ms=round((now - last) * 1000))
        # Hotkeys arrive on their own thread; Tk is only ever touched from
        # this one.
        if not self._drain_hotkeys():
            return
        self._pump_side()
        self._drain_tray()
        self._sync_hour_hide()
        self._sync_menu_bar()
        self._sync_monitor()
        self._track_target()
        self._sync_outline()
        self._watch_paste_run()
        if self.armed:
            if getattr(self, "_noca_capture", "") and getattr(self, "_noca_continuous_capture", False):
                from . import turn_policy
                live_now = getattr(self, "_hold_words", "") or ""
                if turn_policy.is_fast_instant_utterance(live_now):
                    hang = NOCA_INSTANT_QUIET_BLOCKS
                else:
                    hang = turn_policy.recommended_hang_blocks(
                        live_now,
                        base_blocks=NOCA_QUIET_BLOCKS,
                    )
                self.session.tick(hang_blocks=hang)
            elif self._handsfree and not self._press_talking:
                self.session.tick(hang_blocks=HANDSFREE_QUIET_BLOCKS)
            else:
                self.session.tick()
            hearing = getattr(self.session, "hearing", True)
            target = self._norm(self.session.level_db) if hearing else 0.0
            if self._finishing():
                target = 0.08
            self._meter_level = self._eased(target)
        else:
            # Still collect what the CLI owes us. Disarming must not strand an
            # answer already in flight — the defect ui.py's identical branch
            # comments on, and the reason `pump_results` exists separately.
            self.session.pump_results()
            self._meter_level = self._eased(0.0)
        self._pump_events()
        self._pump_click_utterance()
        self._pump_noca()
        self._sync_failures(force=False)
        # Immediately after the drain, and never before it: the words a wait is
        # waiting for arrive as a `draft` event, and `_pump_send` reads the
        # draft the event has just settled.
        self._pump_send()
        self._pump_handsfree()
        self._pump_press()
        self._pump_paste_last()
        self._pump_retype()
        if self.panel_flows:
            if self._panel_open and self._outside_click_now():
                self._close_panel()
            # Only talking freely says anything here (`_listening_text`): the rising
            # panel shows a hold for itself, but an open microphone with no keys down
            # has nothing else to say it is open.
            self._pump_listening()
        else:
            # An answer card is not closed by a click somewhere else: going back to
            # your own work is exactly when you still want to glance at it, and a
            # surface that holds text and vanishes on a click-away is a complaint the
            # field has already had and walked back. It stays until its close mark,
            # the cancel key, or the next time you talk.
            self._pump_listening()
            self._pump_waiting()
            self._pump_outcome()
        if self._flash:
            self._flash -= 1
        if self._recover:
            self._recover -= 1
        if self._notice:
            self._notice -= 1
            if not self._notice and (not self.pinned or self._capture_workspace()):
                # The notice strip's time is up; the window is 192×34 again.
                self._sync_shell()
        if self.pinned and not self._notice and not self._capture_workspace():
            # Pinned, the strip is never empty (asked for 2026-09-24): where the
            # words are going is the one thing the pill cannot show by colour, so
            # its line stays, and comes back whenever another has had its turn.
            self._say(self._pin_line())
        if self._recording():
            self._wave_phase = (self._wave_phase + 1) % 24
        elif self._idle_bar():
            self._wave_tick = (self._wave_tick + 1) % 3
            if self._wave_tick == 0:
                self._wave_phase = (self._wave_phase + 1) % 24
        # Only when the picture has changed. `_draw` rebuilds every item and
        # composites a whole bitmap, and an idle pill asked it to draw the
        # same pill thirty times a second — see `_draw_key` for the numbers
        # and for what makes the key trustworthy. Stored before the draw, the
        # way the shipped surface does it: a `_draw` that raises is a frame
        # `_tick` turns into a flash, and the flash moves the key itself.
        key = self._draw_key()
        if key != self._drawn_key:
            self._drawn_key = key
            self._draw()

    def _snapshot_signature(self) -> tuple:
        s = self.session
        failures = getattr(s, "failures", None)
        fail_sig = tuple(
            (f.get("code", ""), f.get("level", 0), f.get("holding", False))
            if isinstance(f, dict) else id(f)
            for f in failures
        ) if isinstance(failures, (list, tuple)) else (id(failures),)
        jobs = getattr(s, "jobs", None)
        job_count = len(jobs) if isinstance(jobs, (list, tuple, dict, set)) else 0
        return (
            getattr(s, "state", None),
            getattr(s, "mode", None),
            bool(self.armed),
            bool(self._handsfree),
            bool(self._press_talking),
            bool(self._panel_open),
            self._panel_mode,
            bool(self._hidden),
            bool(self.pinned),
            self.paste_target,
            getattr(s, "target_app", ""),
            getattr(s, "error_note", ""),
            getattr(s, "loading", False),
            getattr(s, "speech_ready", None),
            getattr(s, "mic_gone", False),
            fail_sig,
            job_count,
            self._tray is not None,
        )

    def _sync_failures(self, *, force: bool = True) -> None:
        """Render the core snapshot's strip and card, adding no rules of our own."""
        sig = self._snapshot_signature()
        if not force and self._snapshot is not None and sig == self._snapshot_sig \
                and self._snapshot_tick < 10:
            self._snapshot_tick += 1
            return
        self._snapshot_sig = sig
        self._snapshot_tick = 0
        snap = build_snapshot(self.session, self)
        self._snapshot = snap
        failures = snap["failures"]
        if self._tray is not None:
            standing = next((f for f in failures if f["level"] >= 3), None)
            marker = (snap["health"], standing["code"] if standing else "")
            if marker != self._health_sent:
                self._tray.set_health(snap["health"], standing)
                self._health_sent = marker
            if self._notifications is None or self._notifications.backend is not self._tray:
                self._notifications = Notifications(self._tray)
            self._notifications.sync(snap)
        strip = next((f for f in failures if f["level"] == 1), None)
        if strip is not None:
            self._failure_strip_code = strip["code"]
            if strip["code"] == "mic_silent":
                self._recover = max(self._recover, 2)
            self._say(strip["sentence"], frames=2)
        elif self._failure_strip_code:
            self._failure_strip_code = ""
            self._notice = 0
        card = next((f for f in failures if f["level"] == 2), None)
        code = card["code"] if card is not None else ""
        if code != self._failure_dismissed:
            self._failure_dismissed = ""
        if card is not None and code != self._failure_dismissed:
            if not self._panel_open or self._panel_mode == FAILURE:
                self._show_failure_details(card)
        elif card is None and self._panel_mode == FAILURE:
            # Standing failures open only on request. Keep their details
            # readable until the cause clears or the user closes the card.
            if self._failure_card and any(
                    f["level"] >= 3 and f["code"] == self._failure_card["code"]
                    for f in failures):
                return
            self._failure_card = None
            self._close_panel()

    def _sync_monitor(self) -> None:
        """Which monitor the *window* is on, re-asked every fourth frame.

        `self.full` and `self.work` were read once, in `__init__`, off the
        pointer — and then never again for the life of the process. Everything
        that keeps this surface on screen clamps against them: `_move_window`'s
        drag bounds, `_sync_shell`'s four edges, the box's right edge. So a
        pill dragged to a second monitor spent the rest of the session being
        clamped into a rectangle it had left, and the first panel it opened
        was thrown back onto the primary display. That is not a rounding
        error; it is the whole width of a monitor.

        **Keyed on the window, where `Pill._sync_monitor` (flow/ui.py:4233) is
        keyed on the pointer.** The shipped design re-places its stack when the
        pointer changes screen, so the pointer *is* the question there. This
        one is dragged by hand and stays where it was put, so the question is
        where the capsule is standing — and during a drag those two differ for
        as long as the seam takes to cross. The point asked about is the
        capsule's centre in device pixels: the window is 400 px wide with the
        band up and the primary pill is 192, so asking about the window's corner
        near a seam would hand the far monitor's rectangle to a pill standing
        on this one.

        Every fourth frame (~120 ms), for the reason `Pill._frame` states at
        flow/ui.py:4318: the question is three ctypes calls, the answer changes
        a few times an hour, and a tenth of a second is fast enough to follow a
        window across a seam.
        """
        if not self._alive:
            # The tray's Quit is drained one line above the call to this, and
            # it destroys the window inside the frame that is still running —
            # so this is the first line afterwards that asks Tk for anything,
            # and "application has been destroyed" would land as a traceback
            # on the console of somebody who has just pressed quit. `_present`
            # catches the same thing at the other end of the frame.
            return
        self._frame_no += 1
        if self._frame_no % 4 != 1:
            return
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.full, self.work = _monitor_at(
            self._shell_xy[0] + self.dev(self._shell_w) // 2,
            self._capsule_y + self.dev(PILL_H) // 2, sw, sh, self)
        # What a drag is allowed to cross: every monitor there is, the union
        # `park_spot` already places against. Asked here rather than inside
        # `_move_window` so a drag costs no Win32 calls of its own — a motion
        # event arrives far more often than every 120 ms.
        self.desktop = _virtual_desktop(sw, sh)
        # Windows may change DPI after the initial placement or a drag. Wait
        # for release so the pointer keeps the same grab offset throughout.
        if isinstance(self.paint, (paint.GdiCanvas, paint.ScaledCanvas)) and self._press_at is None:
            scale = paint.scale_for(self)
            if scale != self.k:
                centre = self._shell_xy[0] + self.dev(self._row_x() + SPLIT_W / 2)
                middle = self._capsule_y + self.dev(PILL_H / 2)
                self.k = scale
                self._saved_row_anchor = centre - self.dev(SPLIT_W / 2)
                self._capsule_y = middle - self.dev(PILL_H / 2)
                if isinstance(self.paint, paint.GdiCanvas):
                    self.paint.resize(self._shell_w, self._shell_h, scale=scale)
                else:
                    self.paint._k = float(scale)
                self._sync_shell(reposition=True)
                self._drawn_key = None

    def _drain_hotkeys(self) -> bool:
        """Act on every hotkey that arrived since the last drain. False after a quit.

        The names are the ones `Pill._drain_hotkeys` (flow/ui.py:4333) acts on.
        `send` is bound here rather than arriving with the panel, because it was
        never the panel's: a dictation surface with no send is not a dictation
        surface. `cancel` is the panel's Esc ("Send / Esc / click-outside
        closes", design/compact/README.md) — a chord rather than a key binding
        because this window never has focus for one to fire on. A name this loop
        does not know falls through, which is what an unbound chord does in the
        full UI too.
        """
        if self.hotkeys is None:
            return True
        previous = None
        for name in self.hotkeys.drain():
            after_release = previous == "talk-end"
            previous = name
            # A one-shot owns its microphone until the final decode settles.
            # A tap chord is a sequence of talk, talk-end and toggle events.
            if self._ask_hold and name in ("ask-end", "ask-break"):
                self._ask_hold = False
                self._talk_end(send=name == "ask-end")
                continue
            if self._click_utterance and name in (
                    "talk", "talk-end", "talk-break", "ask", "ask-end", "ask-break",
                    "toggle", "ask-toggle", "mode"):
                if name in ("talk", "ask", "mode"):
                    self._say("Finish the current recording first")
                continue
            if name == "toggle":
                if after_release and self._mac_workspace() and not self._handsfree:
                    # A tap emits talk, talk-end and toggle for one capture.
                    self._next_style = self.session.dictate_style
                self._toggle()
            elif name in ("refine_once", "ask_once"):
                self._activate_capsule(REFINE if name == "refine_once" else CONVERSE)
            elif name == "warm":
                # The chord's press-down, one put ahead of `talk`, so the
                # models load during the hold instead of inside the sentence.
                self.session.warm()
            elif name == "talk":
                # The talk keys dictate, whatever the tint (decisions.md
                # 2026-09-23, "Ask's own hold"). From Ask the pill leaves Ask
                # once the hold has settled (`SIDE_SETTLE_SEC`): the Ask keys
                # are often pressed *through* these ones.
                if self.session.mode == CONVERSE:
                    self._side_since = time.perf_counter()
                    self._talk_start(panel=False)
                else:
                    self._talk_start()
            elif name == "talk-end":
                if not self._press_talking and self._mic_owner():
                    self._side_since = None
                    continue
                # A hold released inside the settle still dictated: the side
                # changes before its words are routed, never after.
                self._settle_side()
                self._talk_end(send=True)
            elif name == "talk-break":
                # Windows meant `ctrl+win+d`. What was said is committed either
                # way (session.talk_end's own contract, P2); it simply does not
                # paste itself into whatever window a desktop switch moved to.
                # And a hold from Ask that broke never leaves Ask: the third key
                # was usually Alt, on its way to the Ask keys.
                self._side_since = None
                self._talk_end(send=False)
                self._show_hold_recovery(BROKEN_HOLD)
            elif name == "ask":
                # Ask's own hold (ctrl+alt+win): always a question, whatever
                # the tint. `warm` arrived one put ahead of it, as for talk.
                if self._capture_workspace():
                    self._toggle_capture(CONVERSE, compact=True, hold=True)
                    self._ask_hold = self._press_talking and self._click_window is not None
                elif self._to_side(ask=True):
                    self._talk_start()
                    self._ask_hold = self._press_talking
            elif name == "send":
                self._send()
            elif name == "cancel_transform":
                if vars(self).get("transform_job"):
                    self._cancel()
            elif name == "cancel":
                self._cancel()
            elif name == "mode":
                self._cycle_mode()
            elif name == "paste_last":
                self._paste_last()
            elif name == "rewrite":
                self._rewrite_last()
            elif name.startswith("style:tx:"):
                self._open_transforms(name[6:])
            elif name.startswith("style:"):
                self.session.rewrite_last(name.split(":", 1)[1])
            elif name == "open_notes":
                self._open_notes()
            elif name == "quit":
                self.quit_app()
                return False
        return True

    def _fast_tick(self) -> None:
        """The gesture's own clock: `FAST_TICK_MS`, between the 30 ms frames.

        `Pill._fast_tick` (flow/ui.py:4415), for the reason the 2026-09-01
        felt-latency pass gives: the chord's release and the moment the final
        decode lands are two things that had been waiting for a repaint that
        has nothing to do with them, and they are in series. This surface
        drains hotkeys only on the frame, so a release-to-paste carried up to
        two extra frames — ~60 ms on Windows' 15.6 ms timer, which
        `Pill.__init__` lowers to 1 ms for the whole process.

        This loop does exactly those two things and nothing else. Drawing stays
        on the frame, where the meter needs it, and so does the wait's ceiling:
        this only ever looks at a decoder that has *finished*.

        Only while something is in flight. A queue check every 5 ms is cheap
        but it is not free, and an idle pill has nothing to be quick about.
        """
        try:
            if not self._alive:
                return
            if not self._drain_hotkeys():
                return
            self._pump_side()
            if ((self._send_pending or self._ask_pending
                 or self._retype_wait is not None)
                    and not self.session.busy):
                # The same three calls `_frame` makes, in the same order and
                # for its reason: the decode's words have to be on
                # `session.draft` before `_pump_send` looks for them.
                self.session.pump_results()
                self._pump_events()
                self._pump_send()
                self._pump_retype()
        except Exception:
            # `_tick`'s rule, and this clock needs it more: an exception here
            # must not stop the clock and must not be silent. The red flash is
            # this surface's whole vocabulary for "something is wrong", and the
            # frame that draws it is 30 ms away at most.
            self._flash = FLASH_FRAMES
            traceback.print_exc()
        finally:
            if self._alive and (self._press_talking or self._send_pending
                                or self._ask_pending
                                or self._retype_wait is not None):
                self.after(FAST_TICK_MS, self._fast_tick)
            else:
                # Nothing in flight: the clock stops rather than idling, and
                # the next `_quicken` starts it again. A press that has not
                # yet become a hold is deliberately not on this list —
                # `_pump_press` is the frame's, and the frame is the only
                # clock it has ever had.
                self._fast_ticking = False

    def _quicken(self) -> None:
        """Start `_fast_tick` if it is not already running."""
        # `__dict__`, not `getattr`: a bare fixture built with `__new__` has no
        # clock and no `after`, and `tk.Misc.__getattr__` would recurse looking
        # for either — the RecursionError this module's class defaults exist to
        # prevent. `__init__` is what puts the False there, so this is a no-op
        # on a fixture and a real start on a real window.
        if self.__dict__.get("_fast_ticking") is False:
            self._fast_ticking = True
            self.after(FAST_TICK_MS, self._fast_tick)

    def _check_workspace_gone(self) -> None:
        """States.dc.html's orange case: the workspace the profile remembers is
        gone. `resolve_workspace` has already dropped it and said so on the
        console (flow/profile.py:289-291) — the fallback to no workspace is
        done; the pill's half is to say it the one way this surface can,
        once, in orange. A hold or the countdown ends the notice."""
        stored = getattr(getattr(self.session, "profile", None),
                         "workspace", None)
        if stored and not Path(stored).is_dir():
            self._recover = RECOVER_FRAMES

    def _cli_offered(self) -> bool:
        """Whether Writing tools and Ask exist on this machine right now
        (States.dc.html: with no agent CLI on PATH they are simply not
        offered). The same answer Flow Home's Models page gives —
        `Session.provider`'s own cache pays the PATH lookup, and it is the
        public seam for it: this is a surface asking the session a question,
        not a surface reading the session's implementation."""
        return bool(self.session.provider)

    def _cycle_mode(self) -> None:
        """The tap's and the `mode` chord's cycle, filtered by what the
        machine offers.

        The session stays three-mode — the shipped UI cycles through all
        three and a CLI can arrive mid-session. The exclusion is this
        surface's, and it is grey, not red: no flash, no error, Type simply
        does not cycle. Already off Type (the CLI vanished mid-session), the
        one cycle that still runs is the way back to it.

        Both endings go through `_choose_mode`, which is where the pending
        send is dropped — this method used to carry that rule alone, and the
        menu's radios, which change the mode just as completely, did not.
        """
        if self._mac_workspace():
            self._open_capsule_menu(DICTATE)
        elif self._cli_offered():
            self._pick_mode(None)
        elif self.session.mode != DICTATE:
            self._pick_mode(DICTATE)
        else:
            self._say(NO_CLI_LINE)

    def _pick_mode(self, to: str | None) -> None:
        """A mode somebody chose - a tap, the mode key, a menu radio - and one
        line saying what they got. See `ERROR_FRAMES`' neighbour above for why
        this is said and `_to_side`'s switches are not."""
        self._choose_mode(to)
        self._say(self._mode_line())

    def _mode_line(self) -> str:
        """The mode's name and what the next hold will do, for the strip.

        Refine's half is the session's own answer to "what would you write
        here" (`Session.kind_here`), so this sentence and the rewrite cannot
        disagree. Asked defensively: a fixture's session may not have it.
        """
        session = self.session
        mode = getattr(session, "mode", DICTATE)
        if mode == REFINE:
            here = getattr(session, "kind_here", None)
            kind = here() if callable(here) else kinds.PROMPT
            app = getattr(session, "target_app", "")
            does = kinds.describe(kind, app if isinstance(app, str) else "")
            if self.panel_flows:
                return f"Refine - {does}, then you press Send"
            # "Copies" where the words stop at the clipboard: Lite *with no injector*.
            # A Mac is Lite and pastes (`inject_mac`, wired as `on_send`), and said
            # "copies" for a paste it was about to make.
            return (f"Refine - {does} and copies it" if self.lite and not self.on_send
                    else f"Refine - {does} and pastes it")
        if mode == CONVERSE:
            who = getattr(session, "provider", "")
            ws = getattr(session, "workspace", "") or ""
            leaf = Path(ws).name if isinstance(ws, str) and ws else ""
            who = who if isinstance(who, str) and who else "your agent CLI"
            return (f"Ask - {who} answers, about {leaf}" if leaf
                    else f"Ask - {who} answers")
        return ("Type - copies what you say" if self.lite and not self.on_send
                else "Type - pastes what you say")

    def _choose_mode(self, to: str | None) -> None:
        """Change mode, from whichever gesture asked. `None` is the cycle.

        **The one seam, because the rule under it was in one of two places.**
        A pending paste belongs to the mode it was spoken in (ui.py:4363-4369)
        — so the arm is dropped here, and the words themselves stay in the
        draft, which is `toggle_mode`'s own promise. `_cycle_mode` had that;
        `_populate_menu`'s radios called `session.toggle_mode(to=)` straight
        and did not. Choose Ask from the menu with a Type paste waiting and the
        arm survived the switch: the next `draft` fired `session.send()` in
        CONVERSE, which asks — so the words went to the CLI as a question
        instead of into the window they were dictated for, and the only sign
        was an answer to something nobody had asked.

        `_ask_pending` goes with it, for the mirror of the same reason: a
        release in Ask that is still waiting on its decode must not fire an
        ask into a session that is now in Type.

        The cycle keeps its own call rather than passing `to=None`. They are
        the same thing to the session and not the same thing to read: one is
        "next mode", the other is "this mode", and the session's API says so
        with two forms.
        """
        self._send_pending = False
        self._ask_pending = False
        if to is None:
            self.session.toggle_mode()
        else:
            self.session.toggle_mode(to=to)

    def _to_side(self, *, ask: bool) -> bool:
        """Put the pill on the side the hand chose, before its hold begins
        (decisions.md 2026-09-23, "Ask's own hold"). False when that side is
        not on offer here — Ask with no agent CLI — and the strip says why.

        The Ask keys remember the dictation mode they left, Type or Refine,
        and the talk keys go back to it; from an Ask somebody tapped to by
        hand, the talk keys go to Type. Drained at once, so the switch's own
        `mode` event — which closes the band it does not belong to — lands
        before the hold opens Ask's band, not a frame after it.
        """
        mode = self.session.mode
        if ask:
            if not self._cli_offered():
                self._say("Ask needs an agent CLI - install claude or codex")
                return False
            if mode != CONVERSE:
                self._dictate_side = mode
                self._choose_mode(CONVERSE)
                self._pump_events()
            return True
        if mode == CONVERSE:
            side = self._dictate_side
            if side == CONVERSE or (side == REFINE and not self._cli_offered()):
                side = DICTATE
            self._dictate_side = DICTATE
            self._choose_mode(side)
            self._pump_events()
        return True

    def _settle_side(self) -> None:
        """A talk-keys hold that began on Ask has settled: leave Ask now.

        Reached by `_pump_side` once `SIDE_SETTLE_SEC` has passed, and by the
        release itself when it comes first. A break inside the wait clears it
        instead — that hold was on its way to the Ask keys.
        """
        if self._side_since is None:
            return
        self._side_since = None
        self._to_side(ask=False)

    def _pump_side(self) -> None:
        """One tick of the wait `_settle_side` ends."""
        if (self._side_since is not None
                and time.perf_counter() - self._side_since >= SIDE_SETTLE_SEC):
            self._settle_side()

    def _pump_events(self) -> None:
        """Drain what the session said since the last frame.

        The pill itself owns two persistent kinds — an error turns the ring
        red (and a CLI's failure line joins the panel's result block; a
        `disarm` that is not a release means the device is gone, and the
        slash stays until a capture answers). `draft` is a *record*, not a
        trigger: it says the decode landed, and `_pump_send` decides on the
        frame whether that finished the utterance a release is waiting for —
        see there for why the event cannot decide it. The panel owns the rest:
        a `partial` is the heard block's live text, a `reply` is the answer
        landing in the result block, and a `mode` closes the band — it belongs
        to the mode that raised it.

        And the four kinds after `disarm` are the ones that used to fall
        through, which on a wordless surface is not the same as "nothing to
        draw": a spoken `send` trigger did nothing at all, and a `drop`, an
        `edit` and Send's refusal notes were the surface's whole answer to
        "why did that not work". They go on the notice strip, which is the
        channel that now exists for exactly this — see `SAID_NOTES` for which
        notes, and for the ones deliberately left silent. `conversation` still
        needs nothing: there is nothing of it on this screen to clear.
        """
        for ev in self.session.events():
            if self._handsfree and self._capture_workspace() and (
                    ev.kind in ("drop", "error") or (ev.kind == "draft" and not ev.text)):
                self._hold_words = ""
                if self._click_window is not None:
                    self._click_window.preview_dictation("")
            if ev.kind == "draft":
                # Kept, not acted on. Firing here was two defects: a draft that
                # lands *mid-hold* (the gate closes on any trailing pause, so a
                # decode can arrive before the release) had to be skipped, and
                # the skip is what made a release after a pause paste nothing;
                # and a hold long enough to queue two finals fired on the first
                # of them, pasting half an utterance and stranding the rest.
                self._last_draft = ev.text
                if self._drafting is not None and self._panel_mode == DRAFTING:
                    # The draft changed under a hold - words added, "change X to Y" -
                    # and the card shows it as it is now.
                    self._panel_heard = ev.text
            elif ev.kind == "partial":
                if (not self.panel_flows or self._click_window is not None or getattr(self, "_noca_capture", "")) and self._capture_wanted():
                    # What is being heard, for the strip above the pill: the only
                    # proof on screen that the words are arriving.
                    self._hold_words = ev.text or ""
                    if (self._handsfree or getattr(self, "_press_talking", False)) and self._click_window is not None:
                        self._click_window.preview_dictation(self._hold_words)
                    self._handsfree_heard_at = time.monotonic()
                # Not while a talk-keys hold waits to leave Ask: those words
                # are dictation, and Ask's heard block is not theirs.
                if self._panel_open and self._side_since is None:
                    if self._hold_fresh:
                        # The words of this hold have arrived, so *now* the
                        # exchange before it goes. `_talk_start` marks the
                        # hold and clears nothing — see there for the answer
                        # this used to wipe off the screen at the press.
                        self._hold_fresh = False
                        #: Captured *before* the flag is cleared below. `_say_more` reads
                        #: it to tell a real result from a CLI failure standing in the
                        #: same slot, and asking after the clear answers the wrong
                        #: question — which is why this is a local, not an argument.
                        was_failed = self._panel_failed
                        self._panel_failed = False
                        if self._say_more(was_failed):
                            # Refine's second hold says more rather than starting
                            # over (one-surface.md step 5). The first result stays
                            # on screen as what is being extended — wiping it would
                            # leave the user holding the mic to add a sentence to
                            # something they can no longer see.
                            #
                            # The heard block appends, so "what you said" is both
                            # holds. Only the first partial appends; the ones after
                            # it replace, because a growing live preview is what this
                            # block has always drawn and a string that grew on every
                            # partial would repeat itself once per frame.
                            self._panel_heard = (
                                f"{self._panel_heard}. {ev.text}" if self._panel_heard
                                else ev.text)
                            return
                        self._panel_result = ""
                    # The heard block's live text — italic until the release's
                    # draft makes it final.
                    self._panel_heard = ev.text
                    self._panel_heard_final = False
            elif ev.kind == "reply_partial":
                if self._mac_workspace():
                    continue
                if self.session.mode == CONVERSE \
                        and vars(self.session).get("flow_window") is not None:
                    continue
                # The answer so far, over ACP (decisions.md 2026-12-04): the card opens
                # on the first words instead of the last, and grows as they come. A
                # Refine lands where it was said and has no card to grow.
                if ev.text and (self.panel_flows or self._landing is None):
                    self._hold_fresh = False
                    self._panel_failed = False
                    self._panel_result = ev.text
                    if not self._panel_open:
                        self._open_panel()
            elif ev.kind == "reply":
                if self._mac_workspace():
                    if self._landing is not None:
                        if ev.text:
                            self._land(ev.text)
                        else:
                            self._clear_landing()
                    continue
                window = vars(self.session).get("flow_window")
                if (self.session.mode == CONVERSE and window is not None) \
                        or (window is not None and vars(window).get("_refining_note")):
                    continue
                if ev.text:
                    # Whatever hold is in flight has been overtaken: this
                    # answer is newer than the exchange that hold was going to
                    # clear, so the arming goes and the next partial leaves it
                    # standing. Hold again before the CLI has answered — 4-20 s
                    # is long enough that people do — and without this the
                    # answer appeared and was wiped by the first word of the
                    # follow-up, which is a fact arriving and being taken away.
                    self._hold_fresh = False
                    self._panel_failed = False
                    if not self.panel_flows and self._landing is not None:
                        # A Refine: it goes where the words were said, not onto
                        # a panel.
                        self._land(ev.text)
                        continue
                    if self._notice_text == RETRY_AGENT:
                        self._notice = 0
                    self._panel_result = ev.text
                    # Never silent (P2): if the panel was closed while the CLI
                    # was working, the answer reopens it rather than landing
                    # nowhere. Esc is "not looking right now", not "never tell
                    # me" — the question was asked from this surface.
                    self._open_panel()
                elif not self.panel_flows and self._landing is not None:
                    self._clear_landing()
            elif ev.kind == "mode":
                self._close_panel()
            elif ev.kind == "error":
                self._flash = FLASH_FRAMES
                if ((self._mac_workspace() or not self.panel_flows) and self._landing is not None
                        and ev.text.startswith("refine failed")):
                    # The CLI did not answer. What was said goes in as it was said:
                    # words are never the price of a rewrite that did not happen.
                    self._land("", failed=ev.text)
                elif (self._panel_open
                        and ev.text.startswith(("refine failed", "ask failed"))):
                    # The panel opens holding the raw dictation; the CLI's own
                    # last line is the message, not a generic failure
                    # (States.dc.html). Send still works — `_panel_text`
                    # answers with the raw text, because unrefined text beats
                    # no text. Notes that are not this stay unread: the
                    # failure arrives as an `error`, and the rest have no
                    # surface the artboards draw.
                    self._clear_landing()
                    self._panel_failed = True
                    self._panel_result = ev.text
                else:
                    self._clear_landing()
                    # Every other failure, and the same two with no panel to
                    # hold them. A flash with no sentence is a colour nobody can
                    # report (`ERROR_FRAMES`).
                    self._say("Flow could not finish that. Open Flow for details.",
                              ERROR_FRAMES)
            elif ev.kind == "disarm":
                # **Only a *release* can be stale, and only a release is guarded.**
                #
                # A chord tap is a hold, so its release queues a `disarm` while the
                # double tap that followed it has already started hands-free
                # listening. Hotkeys drain on the frame; events drain on the *next*
                # one — so the release lands after the tap armed this pill and took
                # it straight back down. The microphone never closed the whole time,
                # which is why it read as a dead one: ring off, mic light on, nothing
                # captured. A release says *this hold* ended, and a capture running
                # now is by definition not that one.
                #
                # **A device that went away is not that, and is never guarded.** The
                # session is still LISTENING when the device dies — the state follows
                # the event, not the other way round — so gating on it alone let a
                # dead microphone keep a green ring, which is the one failure this
                # whole branch exists to prevent. `test_a_disarm_that_is_not_a_
                # release_means_the_device_died` is what caught that.
                #
                # **And a hold that is down now is not that release either**
                # (2026-11-23). Speech is not the only proof a capture is running:
                # for the first half second of a hold nobody has spoken yet, so the
                # state is still IDLE and the test above let a stale release through.
                # It arrived every time the Ask keys were pressed in the order they
                # sit - Ctrl, Win, Alt - on a pill already on Ask: Ctrl+Win forms for
                # a moment, Alt breaks it, and the break's release and the new hold
                # are read off the queue together. The hold started, this event took
                # its `armed` away a frame later, and the microphone was never read
                # again: a question asked into a pill that showed nothing, heard
                # nothing and said nothing. From Type it happened to work, because
                # changing sides drains the events first (`_to_side`).
                #
                # **And the test is whether a capture is *wanted*, not whether speech
                # is being heard.** The guard used to be "the session is LISTENING",
                # which is true of any room louder than the gate. There the release's
                # own event was taken for a stale one, `armed` stayed up, and the
                # frame went on reading a microphone nobody was holding open - for as
                # long as the stream lingered, with whatever the room said going into
                # the draft and out with the next release. A hold that is down, or
                # hands-free that is on, is what a later capture looks like.
                if ev.text in ("push-to-talk", "free talk"):
                    if not self._capture_wanted():
                        self.armed = False
                elif ev.text == "lent":
                    if self.session.state is not State.LISTENING:
                        self.armed = False
                else:
                    # Not a release — the device itself went away and did not
                    # come back (ui.py:4526-4532's case, the same words). The
                    # slash and the red ring persist until a capture answers.
                    self.armed = False
                    self._mic_gone = True
                    self._dictation_target = None
                    # Hands-free is over with it: the flag claims a capture is
                    # running, and a device that left cannot answer the next
                    # double tap correctly if the flag still says it is up.
                    self._handsfree = False
                    if self._click_utterance:
                        self._press_talking = False
                        self._hold_since = None
                        self._restore_click_mode()
            elif ev.kind == "send":
                # The spoken trigger — "boom", or "go boom" for a paste
                # that presses Enter after itself (`edits.enter_word`). It
                # presses the same button the `send` hotkey does, arrived at
                # by a different route, which is ui.py:4558-4562's rule and
                # the reason the paste is decided here rather than in the
                # session: it belongs to this thread and to `paste_target`.
                # Without this branch the trigger word was simply inert on
                # this surface, and "go boom" had nowhere to put its Enter.
                self._send(submit=ev.text == "enter")
            elif ev.kind == "drop":
                # An utterance Flow rejected. Said, never swallowed: P2 is
                # that a rejection is never silent, and on a pill with no
                # words the alternative was speech vanishing with no event
                # anybody could see.
                self._say(ev.text)
            elif ev.kind == "edit":
                # A correction Flow applied — "changed 'thursday' to
                # 'Tuesday'". The whole feedback a spoken correction gets, and
                # invisible here until now: the draft is not on screen in Type
                # mode, so the strip is the only place the change can be seen
                # at all. The shipped surface offers a way back with it
                # (`undoable=True`); this one has no chip to offer, and saying
                # what happened is the half it can do.
                self._say(ev.text)
            elif ev.kind == "retype":
                # A correction to the last Type paste, decided: `_pump_retype`
                # makes it once the hand is off the keys. Said when it lands (as
                # an `edit`), not now — until then it has not happened.
                self._retype_wait = time.perf_counter()
                self._quicken()
                # A Refine that grew its piece (decisions.md 2026-11-24) answers with
                # this, not a `reply`: the landing the release decided is spent, and
                # left set it would put the next answer into the window.
                self._clear_landing()
            elif ev.kind == "note" and ev.text.startswith(SAID_NOTES):
                if ev.text.startswith("skipping "):
                    self._say(RETRY_AGENT)
                elif ev.text.startswith("stopped after"):
                    self._show_hold_recovery(HOLD_CEILING)
                else:
                    self._say(_clip(ev.text))
            elif ev.kind == "job":
                self._job_news(ev.text)
            elif ev.kind == "busy":
                self._busy_news(ev.text)
            elif ev.kind == "kept":
                # The notes loop (one-surface.md step 4). A word, or the file's name
                # when the notes were written to one — the user asked for a file and
                # this is the only place that says a file exists. The session sends the
                # leaf rather than the whole path because this strip is 400 px and a
                # path is a sentence; `Session.notes`'s own `note` event carries the
                # full thing for anybody who reads it.
                self._say(f"kept {ev.text}".strip() if ev.text else "kept")
                self._quicken()

        # A growing piece can finish with only a notice (unchanged or
        # no longer editable). Retire its reservation after all events drain.
        if self._mac_workspace() and self._landing is not None and not self.session.agent_busy:
            self._clear_landing()

    def _pump_send(self) -> None:
        """Fire the release's armed send, once there is something to send it.

        `Pill._pump_talk`'s second half (flow/ui.py:2858-2877), and it is here
        for the two defects that come of letting the `draft` event fire
        instead:

        - **A release after a trailing pause never pasted.** The gate's 800 ms
          hangover closes mid-hold whenever the speaker pauses, so `_finalise`
          runs and the `draft` event arrives while the button is still down.
          `_pump_events` had to skip it — a stale flag must not fire inside the
          *next* utterance — and by the release `talk_end` had nothing left to
          report, so nothing ever armed. The words sat in the draft. That is
          "push to talk does nothing", reported six times against this class of
          surface.
        - **A split utterance pasted only its first half.** A hold that crosses
          `MAX_UTTERANCE_SEC` queues two finals; firing on the first pasted
          half a sentence and stranded the rest in a draft nothing would come
          back for.

        Both are the same missing condition, and it is `busy`: the decoder has
        to be *finished*, not merely to have said something. An empty draft
        when it finishes simply ends the wait — silence is a normal thing to do
        with a push-to-talk button, and `_talk_end` has already taken the panel
        back down.
        """
        if not (self._send_pending or self._ask_pending):
            return
        if not self.session.busy:
            # A final can land between this frame's drain and the busy check.
            if self.session.worker.results_waiting is True:
                return
            paste = self._send_pending
            self._send_pending = self._ask_pending = False
            self._send_since = None
            if self._click_window is not None:
                self._handsfree_tail = False
                self._land_in_editor()
                if self._click_window.capture_mode == "notes":
                    self._click_window.finish_note_dictation()
                self._restore_click_mode()
                return
            if self._noca_capture:
                kind = self._noca_capture
                req_id = self._noca_reply_request_id
                was_continuous = bool(getattr(self, "_noca_continuous_capture", False))
                self._noca_capture = ""
                self._noca_reply_request_id = ""
                self._noca_continuous_capture = False
                self._noca_draft_changed_at = None
                text = self._take_noca_utterance()
                self._restore_click_mode()
                if not text:
                    if was_continuous:
                        self._stop_noca_continuous()
                    elif not self.panel_flows and self._strip_is_free():
                        self._say(NO_WORDS)
                    return
                from . import noca as noca_mod
                log_noca = getattr(self, "_log_noca", None)
                speak_ended_at = getattr(self, "_noca_speak_ended_at", 0.0)
                speak_started_at = getattr(self, "_noca_speak_started_at", 0.0)
                first_heard_at = getattr(self, "_noca_first_heard_at", 0.0)
                still_tts = bool(getattr(getattr(self, "session", None), "speaking", False))
                now_mono = time.monotonic()
                speak_min_end = float(vars(self).get("_noca_speak_min_end_at", 0.0) or 0.0)
                speech_ref_time = first_heard_at if first_heard_at > 0.0 else now_mono
                if still_tts or (speak_min_end > 0.0 and speech_ref_time < speak_min_end) or (
                    speak_ended_at <= 0.0
                    and speak_started_at > 0.0
                    and (now_mono - speak_started_at) <= 20.0
                ):
                    elapsed_since_tts = 0.0
                elif speak_ended_at > 0.0:
                    elapsed_since_tts = max(0.0, speech_ref_time - speak_ended_at)
                else:
                    elapsed_since_tts = 999.0
                is_echo = False
                norm_phrase = noca_mod._normalize_voice_phrase(text)
                norm_tokens = norm_phrase.split()
                _failsafe_single = ("stop", "cancel", "halt", "abort", "pause", "deny", "no")
                _failsafe_phrases = (
                    "exit voice", "end voice", "quit voice", "stop voice", "stop listening", "stop task", "pause task",
                )
                is_failsafe_control = bool(
                    norm_phrase in _failsafe_phrases
                    or any(w in ("stop", "cancel", "halt", "abort") for w in norm_tokens)
                    or (norm_tokens and norm_tokens[0] in _failsafe_single and len(norm_tokens) <= 3)
                )
                if was_continuous and not is_failsafe_control:
                    tracker = getattr(self, "_noca_echo_tracker", None)
                    tracker_active = False
                    if tracker is not None:
                        try:
                            is_echo = bool(tracker.is_echo(text, now_mono))
                            tracker_active = bool(getattr(tracker, "_recent", None))
                        except Exception:
                            is_echo = False
                            tracker_active = False
                    if not is_echo and not tracker_active:
                        is_echo = noca_mod.is_tts_echo(
                            text,
                            getattr(self, "_noca_last_spoken", ""),
                            elapsed_since_tts,
                        )
                    if not is_echo and not tracker_active:
                        for prev_txt, prev_start, prev_end in getattr(self, "_noca_recent_spoken", ()) or ():
                            if prev_end > 0.0:
                                prev_elapsed = max(0.0, speech_ref_time - prev_end)
                            elif prev_start > 0.0 and (now_mono - prev_start) <= 20.0:
                                prev_elapsed = 0.0
                            else:
                                continue
                            if noca_mod.is_tts_echo(text, prev_txt, prev_elapsed):
                                is_echo = True
                                break
                if is_echo:
                    if callable(log_noca):
                        log_noca("voice_echo_dropped", capture_kind=kind, text=text)
                    if not still_tts and speak_ended_at <= 0.0:
                        self._noca_speak_ended_at = now_mono
                    self._noca_continuous_handled = ""
                    self._noca_rearm_after = now_mono + 0.35
                    return
                if callable(log_noca):
                    log_noca("voice_commit", capture_kind=kind, text=text, continuous=was_continuous)
                from . import aec as aec_mod
                session_obj = getattr(self, "session", None)
                was_barge = bool(getattr(session_obj, "last_utterance_was_barge_in", False))
                in_tts_tail = bool(
                    still_tts
                    or (speak_min_end > 0.0 and speech_ref_time < speak_min_end)
                    or elapsed_since_tts <= 1.2
                )
                if in_tts_tail and not was_barge:
                    was_barge = True
                    if session_obj is not None and hasattr(session_obj, "last_utterance_was_barge_in"):
                        session_obj.last_utterance_was_barge_in = True
                if not aec_mod.is_safe_barge_in_confirmation(
                    text,
                    was_barge_in=was_barge,
                    capture_kind=kind,
                    in_tts_tail=in_tts_tail,
                ):
                    if callable(log_noca):
                        log_noca("voice_barge_in_approval_blocked", capture_kind=kind, text=text)
                    self._say("Say approve again after the prompt finishes")
                    self._noca_continuous_handled = ""
                    self._noca_rearm_after = time.monotonic() + 0.5
                    return
                from . import noca_snap
                app_names = noca_mod.list_installed_macos_apps() if sys.platform == "darwin" else ()
                snapped_text, snap_reps = noca_snap.snap_noca_utterance(
                    text,
                    kind=kind,
                    app_names=app_names,
                )
                if snap_reps:
                    if callable(log_noca):
                        log_noca("voice_snapped", capture_kind=kind, original=text, snapped=snapped_text, replacements=snap_reps)
                    text = snapped_text
                mgr = self._noca_manager()
                if mgr is None:
                    return
                snap_cur = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
                task_cur = (snap_cur.get("task") or {}) if isinstance(snap_cur, dict) else {}
                is_paused = task_cur.get("status") == "paused"
                if (
                    was_continuous
                    and kind == "task"
                    and not is_paused
                    and noca_mod.is_conversational_filler(text)
                ):
                    if callable(log_noca):
                        log_noca("voice_filler_dropped", capture_kind=kind, text=text)
                    self._noca_continuous_handled = ""
                    self._noca_rearm_after = time.monotonic() + 0.35
                    return
                from . import turn_policy as tp_mod
                norm_words = noca_mod._normalize_voice_phrase(text).split()
                if (
                    was_continuous
                    and kind == "task"
                    and not is_paused
                    and len(norm_words) == 1
                    and tp_mod.is_unfinished_sentence(text)
                ):
                    if callable(log_noca):
                        log_noca("voice_incomplete_dropped", capture_kind=kind, text=text)
                    self._noca_continuous_handled = ""
                    self._noca_rearm_after = time.monotonic() + 0.35
                    return
                try:
                    if is_paused and kind == "task":
                        if noca_mod.is_resume_phrase(text):
                            mgr.resume_paused_task()
                        elif noca_mod.parse_voice_decision(text) == "stop":
                            self._stop_noca_continuous("NOCA stopped")
                            mgr.stop_task()
                            self._hide_noca_overlay()
                            return
                        else:
                            mgr.start_task(text, include_context=True)
                    elif kind == "steer":
                        if noca_mod.parse_voice_decision(text) == "stop":
                            self._stop_noca_continuous()
                            mgr.stop_task()
                            self._hide_noca_overlay()
                        else:
                            mgr.replan_task(text)
                            speaker = getattr(getattr(self, "session", None), "speaker", None)
                            if getattr(mgr, "talkback", False) and speaker is not None:
                                self._noca_last_spoken = "Redirecting task."
                                self._noca_was_speaking = True
                                self._noca_speak_started_at = time.monotonic()
                                self._noca_speak_ended_at = 0.0
                                speaker.say("Redirecting task.")
                    elif kind == "approval" and req_id:
                        decision = noca_mod.parse_voice_decision(text)
                        if decision == "approve":
                            self._noca_approval_retries = 0
                            mgr.approve(req_id, approve_all=False, from_voice=True)
                        elif decision == "approve_all":
                            self._noca_approval_retries = 0
                            mgr.approve(req_id, approve_all=True, from_voice=True)
                        elif decision == "deny":
                            self._noca_approval_retries = 0
                            mgr.deny(req_id)
                        elif decision == "stop":
                            self._stop_noca_continuous()
                            mgr.stop_task()
                            self._hide_noca_overlay()
                        else:
                            self._say("Say approve, approve all, deny, or stop")
                            if (getattr(self, "_noca_continuous_active", False)
                                    and getattr(self, "_noca_approval_retries", 0)
                                    < NOCA_APPROVAL_MAX_RETRIES):
                                self._noca_approval_retries = (
                                    getattr(self, "_noca_approval_retries", 0) + 1
                                )
                                self._noca_continuous_handled = ""
                                self._noca_rearm_after = time.monotonic() + 1.0
                    elif kind == "reply" and req_id:
                        if was_continuous and noca_mod.parse_voice_decision(text) == "stop":
                            self._stop_noca_continuous()
                            mgr.stop_task()
                            self._hide_noca_overlay()
                        else:
                            mgr.answer(req_id, text)
                    elif was_continuous and noca_mod.is_voice_exit_phrase(text):
                        if noca_mod.parse_voice_decision(text) == "stop":
                            snap = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
                            if isinstance(snap, dict) and snap.get("busy") is True:
                                self._stop_noca_continuous("NOCA stopped")
                                mgr.stop_task()
                                self._hide_noca_overlay()
                                return
                        self._stop_noca_continuous("NOCA voice ended")
                        return
                    elif noca_mod.parse_voice_decision(text) == "stop":
                        snap = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
                        if isinstance(snap, dict) and snap.get("busy") is True:
                            self._stop_noca_continuous("NOCA stopped")
                            mgr.stop_task()
                            self._hide_noca_overlay()
                            return
                        self._stop_noca_continuous("NOCA voice ended")
                        return
                    else:
                        if isinstance(snap_cur, dict) and snap_cur.get("busy") is True:
                            mgr.replan_task(text)
                            speaker = getattr(getattr(self, "session", None), "speaker", None)
                            if getattr(mgr, "talkback", False) and speaker is not None:
                                self._noca_last_spoken = "Redirecting task."
                                self._noca_was_speaking = True
                                self._noca_speak_started_at = time.monotonic()
                                self._noca_speak_ended_at = 0.0
                                speaker.say("Redirecting task.")
                        else:
                            include_ctx = bool(getattr(self, "_noca_continuous_active", False))
                            if include_ctx:
                                mgr.start_task(text, include_context=True)
                            else:
                                mgr.start_task(text)
                    self._noca_notice = ""
                    if callable(getattr(self, "_sync_noca_overlay", None)):
                        snap_now = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
                        if isinstance(snap_now, dict):
                            self._sync_noca_overlay(mgr, snap_now.get("task"))
                except Exception as exc:
                    err_text = str(exc)
                    self._noca_notice = err_text
                    if callable(log_noca):
                        log_noca("voice_dispatch_error", capture_kind=kind, error=err_text)
                    if callable(getattr(self, "_show_noca_error_hud", None)):
                        self._show_noca_error_hud(err_text)
                self._sync_noca_card(force=True)
                return
            if self._handsfree_tail:
                self._handsfree_tail = False
                if self.session.draft.revision != self._handsfree_revision:
                    self._land_handsfree()
                return
            if not self._draft_changed_since_hold():
                self._restore_click_mode()
                if not self.panel_flows and self._strip_is_free():
                    # Sound came in and no words came out, and the session has not
                    # said why (a rejected utterance says its own reason). Never
                    # nothing: the hand is waiting to see what that hold did.
                    self._say(NO_WORDS)
                return
            if self.session.mode == REFINE and self._mac_workspace() and not paste:
                self._ask()
                return
            if self._holds_here() and (paste or (self.session.mode == REFINE
                                                 and not self.panel_flows)):
                # (With the panel flow on, Refine's panel already waits for its Send.)
                # This app holds a draft: nothing lands until you send it.
                if paste:
                    self._show_draft()
                else:
                    self._refine_into_draft()
                    self._restore_click_mode()
                return
            if paste:
                self._send()
            else:
                self._ask()
            return
        # An attached Notes or Ask editor owns the draft until its final
        # decode arrives. Only a delayed external paste can change targets.
        if (self._click_window is None and self._send_since is not None
                and time.perf_counter() - self._send_since
                >= PTT_PASTE_WAIT_SEC):
            # The ceiling, and it is not a discard: the words are in the draft
            # and the next release sends them all. A paste this far from the
            # gesture would land in whatever window the user has since moved
            # to, which is worse than not pasting — and giving up silently is
            # worse than both (P2), so the wordless pill says this one out
            # loud, in the strip it keeps for facts no colour can carry.
            self._send_pending = self._ask_pending = False
            self._send_since = None
            self._restore_click_mode()
            self._say(f"still decoding after {PTT_PASTE_WAIT_SEC:.0f}s — "
                      "press send when it lands")

    def _capture_workspace(self):
        """The attached editor receives Notes and Ask speech directly."""
        return sys.platform in ("darwin", "win32") and vars(self.session).get("flow_window") is not None

    def _mac_workspace(self):
        """A Mac with the shared Notes and Ask window attached."""
        return sys.platform == "darwin" and self._capture_workspace()

    def _capture_blocked(self):
        if vars(self).get("transform_job"):
            return True
        # A worker may already have finished while its reply is still queued.
        # Only the event drain can spend the previous capture's destination.
        if self._capture_workspace() and (self._landing is not None or self.session.agent_busy is True):
            self._say("Wait for the current answer or rewrite to finish")
            return True
        return False

    def _refine_destination(self) -> str:
        """Use the same routing rules at microphone start and final decode."""
        profile = self.session.profile
        table = getattr(profile, "kinds", {})
        app = self._landing_app()
        assigned = isinstance(table, dict) and any(
            isinstance(name, str) and name.strip().lower() == app and kinds.valid(style)
            for name, style in table.items())
        route = "direct" if assigned else getattr(profile, "refine_fallback", "notes")
        if self._holds_here() or route not in ("direct", "clipboard") or not self._cli_offered():
            return "notes"
        return route

    def _route_refine(self, window):
        """Choose the destination before dispatching any agent work."""
        if self._capture_blocked():
            self._restore_click_mode()
            return
        original, self._refine_target = self._refine_target, None
        moved = original is not None and original[0] != self.paste_target
        # Showing Notes can itself change the front app. Never turn a visible
        # Notes capture into an automatic paste after the speaker has started.
        route = "notes" if moved or self._click_window is not None else self._refine_destination()
        if route == "notes":
            self._landing = None
            try:
                text = self.session.take_note_draft()
                if text and moved:
                    window.open_refine_note(text, target=original[0] or 0,
                                            target_app=original[1])
                elif text:
                    window.open_refine_note(text)
            finally:
                self._restore_click_mode()
            return
        self._arm_landing(self.paste_target, self.session.draft.text,
                          clipboard=(route == "clipboard"))
        self.session.refine_says_more = False
        self.session.refine_lands = not self._refine_clipboard
        self.session.send()
        if not self.session.agent_busy:
            self._clear_landing()
        self._restore_click_mode()

    def _ask(self) -> None:
        """The panel-mode release: the heard block's final text goes to the CLI.

        `session.send()` in converse starts the ask and returns "" — the words
        are never pasted, which is the Type-only paste rule `_talk_end`'s gate
        states. The conversation window owns Ask when it is attached.
        Otherwise the pill displays the answer.

        The other end of `_talk_start`'s deferred clear: the question is
        leaving, so the exchange before it goes now if no partial already took
        it — a short hold whose only words land in the release's draft still
        starts fresh.
        """
        self._ask_pending = False
        self._send_since = None
        self._hold_fresh = False
        self._panel_failed = False
        window = vars(self.session).get("flow_window")
        if self.session.mode == REFINE and self._mac_workspace():
            self._route_refine(window)
            return
        if self._capture_blocked():
            self._restore_click_mode()
            return
        if self.session.mode == CONVERSE and window is not None:
            # A mode selected from the menu can still reach the old hold
            # path. Release prepares an editable question, just like the mic.
            self._clear_landing()
            self._draft_question(window)
            self._restore_click_mode()
            return
        if not self.panel_flows:
            # Decided now, at the release: which window a Refine was said into, and
            # the words as said. Both are needed when it comes back - the first to know
            # whether the user is still there, the second to put in if nothing came.
            held = self.session.draft.text
            if self.session.mode == REFINE and isinstance(held, str) and not held.strip():
                # The hold was a change to what just landed - "make it shorter",
                # "scratch that" - and the session has already taken it
                # (`Session._route_paste`), or it was nothing at all. Either way there
                # is no dictation here to rewrite, and asking would refuse out loud on
                # top of the change's own line.
                self._clear_landing()
                self._restore_click_mode()
                return
            said = self.session.draft.text or self._last_draft
            self._panel_mode = self.session.mode
            if self.session.mode == REFINE:
                self._arm_landing(self.paste_target, said)
            else:
                self._clear_landing()
            self._panel_heard = said
            self._panel_heard_final = True
            self._panel_result = ""
            self.session.send()
            self._restore_click_mode()
            return
        # The draft at *fire* time, not the last `draft` event's text: a hold
        # that queued two finals has two of those events, and the second
        # carries only its own half. `session.send()` is about to hand the CLI
        # the whole draft, and the heard block has to show what was asked.
        # `_last_draft` behind it, for an ask that fires against a draft
        # already cleared: the same words, one event older.
        self._panel_heard = self.session.draft.text or self._last_draft
        self._panel_heard_final = True
        self._panel_result = ""
        self.session.send()
        self._show_heard()
        self._restore_click_mode()

    def _show_heard(self) -> None:
        """After a Refine has been sent, put what the CLI was handed under "heard".

        On a second hold that is everything heard so far, and on a spoken "make it an
        email" it is the first hold's words - not the eight words of this release.
        The heard block is the user's only evidence of what a rewrite was made from.
        Shared by the release (`_ask`) and by a Send that is not one (`_send`): the
        `send` key and the spoken trigger reach the same rewrite by another door.
        """
        if self._panel_mode != REFINE or getattr(self.session, "mode", None) != REFINE:
            return
        heard = getattr(self.session, "refine_heard", "")
        if isinstance(heard, str) and heard.strip():
            self._panel_heard = heard

    def _draft_question(self, window) -> None:
        if not self.session.draft.text.strip():
            return
        window.begin_capture("ask")
        window.append_dictation(self.session.take_note_draft())
        window.end_capture()

    def _send(self, submit: bool = False) -> None:
        """Hand the draft over: the words paste, or the ring says they could not.

        The shape is ui.py's `_send` (flow/ui.py:3756-3770) — the text from
        `session.send()`, the paste target this surface polls, the problem the
        handler hands back — down to the first lines, which are what stops a
        release and the `send` hotkey pasting the same words twice. Both waits
        go, not just the paste's: in a panel mode the hotkey has already put
        the draft to the CLI, and an ask still armed behind it would ask the
        emptied draft and be refused with "nothing to ask". A hold owns one
        send, and whoever gets there first has it. The way out itself is
        `_deliver`'s, shared with the panel's Send.

        `submit` presses Enter after the paste and arrives from one place
        only: the spoken "go boom", routed here as a `send` event. No chip
        and no hotkey can set it, which is the same rule the shipped surface
        runs under.

        Type is dictate and `session.send()` in dictate never asks — but this
        is not a Type-only path any more, because the trigger word can be
        spoken in any mode. In a panel mode `send()` returns "" and starts the
        ask instead, exactly as it does for the shipped `_send`, and nothing
        here needs to know which happened: an empty return delivers nothing,
        and the refusal notes say why when the answer is neither.
        """
        if self._click_window is not None:
            win = self._click_window
            ask_attr = getattr(win, "ask_recording", False)
            is_ask = bool(ask_attr() if callable(ask_attr) else ask_attr) or getattr(win, "capture_mode", "") == "ask"
            is_notes = getattr(win, "capture_mode", "") == "notes"
            self._land_in_editor()
            if is_ask and callable(getattr(win, "submit_ask", None)):
                if self._handsfree or getattr(self, "_press_talking", False):
                    self._handsfree = False
                    self._press_talking = False
                    self.armed = False
                    self.session.pause(finish=False)
                self._restore_click_mode()
                win.submit_ask()
            elif is_notes and callable(getattr(win, "finish_note_dictation", None)):
                if self._handsfree or getattr(self, "_press_talking", False):
                    self._handsfree = False
                    self._press_talking = False
                    self.armed = False
                    self.session.pause(finish=False)
                win.finish_note_dictation()
                self._restore_click_mode()
            return
        if self._drafting is not None:
            # A held draft goes as it stands: it has been read, changed and kept.
            self._send_draft(submit)
            return
        if ((not self.panel_flows or self._mac_workspace()) and getattr(self.session, "mode", None) == REFINE
                and (self.session.draft.text or "").strip()):
            # Refine by the send key or "boom" takes the release's door, which is the
            # one that decides where the result lands. Through `session.send()` alone
            # there was no landing, and the result fell through to a card with Copy
            # and nothing else - Refine "tells me but does not paste" (2026-11-24).
            self._send_pending = False
            self._ask()
            return
        self._send_pending = self._ask_pending = False
        self._send_since = None
        window = vars(self.session).get("flow_window")
        if window is not None and self.session.mode == CONVERSE:
            self._draft_question(window)
            if callable(getattr(window, "submit_ask", None)):
                window.submit_ask()
            return
        if self._send_styled():
            return
        text = self.session.send()
        if text:
            self._deliver(text, submit=submit, typed=True)
        else:
            self._show_heard()

    def _arm_landing(self, target, said: str, *, clipboard: bool = False) -> int:
        self._landing_gen += 1
        self._landing_id = self._landing_gen
        self._landing = (target, said)
        self._refine_clipboard = clipboard
        return self._landing_gen

    def _clear_landing(self) -> None:
        self._landing_gen += 1
        self._landing = None
        self._refine_clipboard = False

    def _draft_changed_since_hold(self) -> bool:
        draft = self.session.draft
        text = getattr(draft, "text", "")
        if not isinstance(text, str) or not text.strip():
            return False
        if text != self._draft_at_hold:
            return True
        rev = getattr(draft, "revision", None)
        if (self._draft_rev_at_hold is not None
                and isinstance(rev, int) and not isinstance(rev, bool)
                and isinstance(self._draft_rev_at_hold, int)
                and not isinstance(self._draft_rev_at_hold, bool)):
            return rev != self._draft_rev_at_hold
        return False

    def _target_landing_probe(self):
        if self.landing_probe is not None:
            return self.landing_probe
        name = "flow.inject_mac" if sys.platform == "darwin" else "flow.inject"
        injector = sys.modules.get(name)
        return getattr(injector, "target_problem", None) if injector is not None else None

    def _remember_landing_failure(self, code: str) -> None:
        current = getattr(self.session, "failures", [])
        entries = list(current) if isinstance(current, (list, tuple)) else []
        entries = [entry for entry in entries
                   if not isinstance(entry, dict) or entry.get("code") != code]
        entries.append({"code": code, "holding": self._capture_wanted()})
        self.session.failures = entries

    def _clear_landing_failures(self) -> None:
        current = getattr(self.session, "failures", [])
        if not isinstance(current, (list, tuple)):
            return
        self.session.failures = [
            entry for entry in current
            if not isinstance(entry, dict)
            or entry.get("code") not in {landing.NOT_PASTED, landing.SECURE_INPUT}
        ]

    def _mac_local_dictation(self, text: str) -> bool:
        """Home navigation never authorizes bringing a stale external editor forward."""
        from .windows_mac import front_surface, restore_panel_target

        surface = front_surface()
        if not surface:
            return False
        inserted = False
        window = vars(self.session).get("flow_window")
        if surface == "home" and window is not None:
            if window.library_mode == "notes":
                inserted = window.insert_home_note(text) is True
            else:
                inserted = window.insert_home_ask(text) is True
        elif surface == "core":
            if window is None or not window.visible:
                # A pill click can briefly activate Tk. Restore the captured
                # target before asking Accessibility about its focused field.
                restore_panel_target(self.paste_target)
                return False
            try:
                inserted = bool(window.view and window.view.insert_dictation(text))
            except tk.TclError:
                pass  # The editor closed between the focus and insert checks.
        self._finish_local_dictation(text, inserted)
        return True

    def _finish_local_dictation(self, text: str, inserted: bool) -> None:
        self._clear_landing_failures()
        extra = {"handsfree_run": self._landing_run} if self._landing_run is not None else {}
        self.session.delivered(text, local="inserted" if inserted else "kept", **extra)
        if inserted:
            notice = "Inserted in Flow"
        elif self.session.history.keeping:
            notice = "Kept in History · Paste last"
        else:
            notice = "Ready for Paste last"
        if self._handsfree:
            # Keep Stop under the pointer. The full sentence fits after Stop.
            self._handsfree_result = notice
            short = "Inserted" if inserted else (
                "In History" if self.session.history.keeping else "Paste last")
            self._say(short, action="stop_handsfree", action_label="Stop")
        else:
            self._say(notice)

    def _deliver(self, text: str, submit: bool = False, typed: bool = False) -> None:
        """The words' way out, shared by both sends: paste where the user
        was, or Lite's clipboard — which is not an error state, and says so
        above the pill rather than flashing (States.dc.html's last case).
        Where the full pill spends a problem on a bubble card, this one has
        no words to say it with: a problem is the red flash, the whole
        vocabulary for "something is wrong" that is not a fallback with its
        own artboard.

        With no handler the copy is what is left, and a `submit` there is
        still just a copy: the clipboard cannot press Enter for anybody, so
        the strip names the step that is theirs. Refusing the enter-variant
        was the alternative and it is wrong on `edits.enter_word`'s own
        argument — a decode that drops a word from "go boom" yields
        "boom", so refusing would make the degraded decode the working case.
        """
        if self.on_send:
            mac = sys.platform == "darwin" and not self.lite
            if typed and self._pin_lost_during_capture and not self.pinned:
                # Closing a pinned target isn't permission to write in the
                # next foreground app, even if it has an editable field.
                self._finish_local_dictation(text, inserted=False)
                return
            if mac and not self.pinned and typed and self._mac_local_dictation(text):
                return
            # A pin probes its own editor after it comes forward, never
            # the History button or the page the user is reading.
            refusal = ("" if self.pinned and self.paste_target == self.pinned else
                       landing.check(self._target_landing_probe(), self.paste_target))
            if refusal:
                problem = ("not pasted: Secure Keyboard Entry is on"
                           if refusal == landing.SECURE_INPUT
                           else "not pasted: no focused editable element")
                _copy_to_clipboard(self, text)
                self._recover = RECOVER_FRAMES
                self._remember_landing_failure(refusal)
                self._handed_over(text, problem, copied=True)
                return
            # Passed only when it is true, the idiom ui.py:3803-3806 keeps for
            # the same reason: a handler written before the flag existed —
            # `send_check.py`'s two-argument fixture is one — still works.
            extra = {"submit": True} if submit else {}
            # A Type paste stays changeable by voice while nobody types or
            # clicks (decisions.md 2026-09-23, "Correcting a Type paste"), and
            # "since" starts *before* the Ctrl-V: a key pressed during the paste
            # counts against it, which is the safe side to be wrong on.
            hook = self._key_hook() if typed else None
            if hook is not None:
                # And a paste that continues the last one gets the space between
                # them — decided now, not on the last frame: a key or a click in
                # the 30 ms since means the caret may be somewhere else.
                self._watch_paste_run(now=True)
                join = getattr(self.session, "join_paste", None)
                joined = join(text, self.paste_target) if callable(join) else text
                if isinstance(joined, str):
                    text = joined
                hook.touched = False
            self._hand_copied = False
            problem = self._hand(text, self.paste_target, **extra)
            hand_copied, self._hand_copied = self._hand_copied, False
            if problem and typed and self._pin_lost_during_capture and not self.pinned:
                # The pin closed between target polling and the handover.
                # Keep this phrase with the rest of the undelivered run.
                self._finish_local_dictation(text, inserted=False)
                return
            if problem:
                if "secure keyboard entry" in problem.lower():
                    self._recover = RECOVER_FRAMES
                    self._remember_landing_failure(landing.SECURE_INPUT)
                elif "not pasted" in problem.lower():
                    self._recover = RECOVER_FRAMES
                    self._remember_landing_failure(landing.NOT_PASTED)
                else:
                    self._flash = FLASH_FRAMES
            else:
                self._clear_landing_failures()
            self._handed_over(text, problem, copied=hand_copied,
                              window=self.paste_target if hook is not None else None,
                              submitted=submit)
            if not problem and getattr(self.session, "mode", DICTATE) == DICTATE:
                app = self.pinned_name if self.pinned else getattr(self.session, "target_app", "")
                if isinstance(app, str) and app and not (self.pinned and self._capture_workspace()):
                    name = app[:-4] if app.lower().endswith(".exe") else app
                    self._say(f"Pasted in {name}", LANDED_FRAMES)
            return
        problem = _copy_to_clipboard(self, text)
        if problem:
            self._flash = FLASH_FRAMES
        else:
            self._say(COPIED_ENTER_TEXT if submit else COPIED_TEXT)
            self._sync_shell()
        self._handed_over(text, problem or "", copied=True)

    def deliver_to(self, text: str, target) -> str:
        """Land explicit writing at a captured target through the hold's own checks.

        The Flow window and the pill's cards share this boundary with a hold:
        ``_hand`` owns target, secure-input and not-pasted checks, and
        ``_handed_over`` owns History. No Enter is pressed.
        """
        if self.on_send:
            if self._mac_workspace() and not self.lite and target and not self.pinned:
                # Clicking Insert activates the note editor. Check the original
                # app's focused field only after returning focus to that app.
                from .windows_mac import restore_panel_target
                restore_panel_target(target)
            refusal = ("" if self.pinned and target == self.pinned
                       else landing.check(self._target_landing_probe(), target))
            if refusal:
                problem = ("not pasted: Secure Keyboard Entry is on"
                           if refusal == landing.SECURE_INPUT
                           else "not pasted: no focused editable element")
                _copy_to_clipboard(self, text)
                self._recover = RECOVER_FRAMES
                self._remember_landing_failure(refusal)
                self._handed_over(text, problem, copied=True, window=None)
                return problem
            self._hand_copied = False
            problem = self._hand(text, target)
            hand_copied, self._hand_copied = self._hand_copied, False
            if "secure keyboard entry" in problem.lower():
                self._recover = RECOVER_FRAMES
                self._remember_landing_failure(landing.SECURE_INPUT)
            elif "not pasted" in problem.lower():
                self._recover = RECOVER_FRAMES
                self._remember_landing_failure(landing.NOT_PASTED)
            else:
                self._clear_landing_failures()
            if hand_copied:
                self._handed_over(text, problem, copied=True, window=None)
            else:
                self._handed_over(text, problem, window=None)
            return problem
        problem = _copy_to_clipboard(self, text)
        self._handed_over(text, problem or "", copied=True)
        return problem

    def _handed_over(self, text: str, problem: str = "",
                     copied: bool = False, window=None,
                     submitted: bool = False) -> None:
        """Tell the session the words left, so History keeps them (when it is
        kept) and Paste last has them. After the paste, never before it: the
        keystroke is what somebody is waiting on. `getattr` because a fixture's
        session may predate the method.

        `window` is a Type paste this surface can watch, so a spoken correction
        can still change it (`Session._track_paste`); `submitted` is one Enter
        went in behind. Both are passed only when they say something, so a
        fixture's older three-argument `delivered` still works."""
        delivered = getattr(self.session, "delivered", None)
        if callable(delivered):
            extra = {}
            if window:
                extra["window"] = window
            if submitted:
                extra["submitted"] = True
            if self.pinned:
                extra["pinned"] = True
            if self._landing_run is not None:
                extra["handsfree_run"] = self._landing_run
            delivered(text, problem, copied, **extra)

    def _key_hook(self):
        """The chord whose keyboard hook is running (`Hotkeys.hook`), or None —
        the one that knows whether a key was typed since Flow last pasted."""
        hotkeys = self.hotkeys
        return getattr(hotkeys, "hook", None) if hotkeys is not None else None

    def _clicked_off_pill(self) -> bool:
        """Whether a mouse button is down anywhere but on this window — a click
        that may have moved the caret in the window a paste went to. Polled a
        frame at a time: a click is longer than a frame. The same geometry as
        `_outside_click_now`, for its reasons."""
        if self.lite:
            return False
        if sys.platform == "darwin":
            # The helper's tap told of the press once, with the window under it
            # (`keys_mac.MacHook.clicked`); a press on Flow's own window is the
            # pill's, as the geometry below says on Windows.
            hook = self._key_hook()
            clicked = getattr(hook, "clicked", None)
            if clicked is None:
                return False
            if clicked and owned_by_flow(clicked):
                hook.clicked = None
                return False
            return True
        if not any(_user32.GetAsyncKeyState(vk) & 0x8000 for vk in _MOUSE_BUTTONS):
            return False
        pt = _POINT()
        _user32.GetCursorPos(ctypes.byref(pt))
        x, y = self._shell_xy
        return not (x <= pt.x < x + self.dev(self._shell_w)
                    and y <= pt.y < y + self.dev(self._shell_h))

    def _rewrite_last(self) -> None:
        """The rewrite shortcut (decisions.md 2026-11-22, "The pill is an
        indicator"): what was just dictated, written properly for the window it
        is in - "polish that" without saying it.

        **Its own key is not typing.** The key that completes the shortcut went
        down a moment ago, and the hook that watches for typing counted it: the
        hook never learns which key was pressed, which is the promise the guide
        makes about it, so it cannot tell this one from a letter. It is claimed
        here instead. `RegisterHotKey` is what reported the press, and a key it
        reports is a key the OS kept - no window received it. `_watch_paste_run`
        waits `TOUCH_GRACE_SEC` before it believes a key, for exactly this.

        And held, the key repeats. While the shortcut is still down the hook is
        told so (`Chord.own_key`), and it stops counting until something comes
        up. Set first and checked after, so a release between the two cannot
        leave it set with no hand on the keyboard.
        """
        rewrite = getattr(self.session, "rewrite_last", None)
        if not callable(rewrite):
            return
        hook = self._key_hook()
        if hook is not None and getattr(self.session, "paste_run", None) is not None:
            hook.touched = False
            self._touched_at = None
            hook.own_key = True
            if not modifiers_held(self.hotkeys):
                hook.own_key = False
        rewrite()

    def _typed_since(self, hook, now: bool) -> bool:
        """Whether a key Flow did not send has gone down since the last paste, and
        long enough ago to be believed (`TOUCH_GRACE_SEC`). `now` skips the wait:
        a paste about to go in has to know this frame, not the next."""
        if getattr(hook, "own_key", False) is True and not modifiers_held(self.hotkeys):
            # Belt for `_rewrite_last`'s set-then-check: no modifier is down, so no
            # shortcut is. A frame at most, and never while anything is held.
            hook.own_key = False
        if getattr(hook, "touched", True) is False:
            self._touched_at = None
            return False
        if now:
            return True
        t = time.perf_counter()
        if self._touched_at is None:
            self._touched_at = t
        return t - self._touched_at >= TOUCH_GRACE_SEC

    def _watch_paste_run(self, now: bool = False) -> None:
        """End what a spoken correction could change, the moment Flow cannot know
        the words are still where it put them: a key typed that Flow did not
        send, a click anywhere but the pill, another window in front
        (decisions.md 2026-09-23, "Correcting a Type paste"). One boolean from
        the hook and a few reads of the mouse, and only while there is
        something to watch.

        A key is believed `TOUCH_GRACE_SEC` after it is seen, not at once, so the
        rewrite shortcut can say the key was its own (`_rewrite_last`). Nothing is
        made on the strength of the wait: a change still reads the hook itself on
        its way out (`_pump_retype`), and a paste asks with `now`."""
        run = getattr(self.session, "paste_run", None)
        if run is None:
            self._touched_at = None
            return
        if self._pinned_away(run.window):
            # Pinned, the words went to a window you are not in, and nothing typed
            # or clicked anywhere else reaches its caret: keys go to the window in
            # front, and a click on it brings it there. So only that window coming
            # to the front can move it, and then the rules below apply as they do
            # to any paste. Flow's own switch to paste is not seen here: `_hand`
            # gives the foreground back before the frame runs again.
            return
        hook = self._key_hook()
        if hook is None:
            why = "that paste can't be changed"
        elif self._typed_since(hook, now):
            why = "you typed after it was pasted"
        elif self._clicked_off_pill():
            why = "you clicked after it was pasted"
        else:
            fg = foreground_hwnd()
            why = ("another window came to the front"
                   if fg and fg != run.window and not owned_by_flow(fg) else "")
        if why:
            self.session.end_paste_run(why)

    def _pump_retype(self) -> None:
        """Make the change a `retype` announced, once the hand is off the keys.

        A Backspace sent under a held Ctrl arrives as Ctrl+Backspace, which takes
        a whole word per key — so this waits out the hold that said the change,
        then the modifiers, up to `PASTE_LAST_WAIT_SEC` as Paste last does. The
        change is taken from the session only now: a paste that landed in the
        meantime makes it stale, and the session hands back nothing.

        Checked once more on the way out, because the frame's watch runs every
        30 ms and the keys go in now: nothing typed, the same window in front.
        """
        since = self._retype_wait
        if since is None:
            return
        if self._press_talking:
            # The clock starts at the release: a change said mid-hold waits for it.
            self._retype_wait = time.perf_counter()
            return
        held = modifiers_held(self.hotkeys)
        if held and time.perf_counter() - since < PASTE_LAST_WAIT_SEC:
            return
        self._retype_wait = None
        fix = self.session.take_paste_fix()
        if fix is None:
            return
        hook = self._key_hook()
        # A pinned paste you are away from is not asked the next two questions:
        # nothing typed elsewhere reached it, and it is not meant to be in front
        # (`_watch_paste_run`). `_hand` brings it there to make the change.
        away = self._pinned_away(fix.run.window)
        if held:
            problem = "not changed: the keys stayed down - say it again"
        elif not away and (hook is None or getattr(hook, "touched", True) is not False):
            problem = "not changed: you typed after Flow pasted"
        elif not away and foreground_hwnd() != fix.run.window:
            problem = "not changed: that window is not in front any more"
        elif not self.on_send:
            problem = "not changed: nothing here can type into another window"
        else:
            problem = self._hand(fix.insert, fix.run.window, remove=fix.remove)
        # `inject` says "not changed: ..." for a change that did not go in, and a
        # warning for one that did — "your clipboard held an image" — which is said
        # and is not a failure.
        failed = "not changed" in problem
        self.session.paste_fixed(fix, problem if failed else "")
        if problem:
            if failed:
                self._flash = FLASH_FRAMES
            self._say(problem)

    def _paste_last(self, restore: bool = False, text: str = "") -> None:
        """Paste last (decisions.md 2026-09-23, "History"): the newest thing a
        Send handed over, pasted again into the window in front — from the menu
        row, the `paste_last` shortcut and the tray.

        Armed here and done by `_pump_paste_last`, never on the spot: the
        shortcut fires with its keys still down, the menu is still handing the
        foreground back, and the tray's menu has just taken it. `restore` is
        the tray's case — its menu leaves one of Flow's own windows in front,
        which `inject.paste` rightly refuses to paste over, so the window the
        paste is aimed at is handed the foreground back first. Home may supply the
        exact row to recover; it still takes this same landing path and is not re-kept.
        """
        text = text or getattr(self.session, "last_handed", "")
        if not isinstance(text, str) or not text:
            self._say("nothing to paste yet - Flow has not sent anything")
            return
        self._paste_last_wait = (text, time.perf_counter(), restore)

    def _pump_paste_last(self) -> None:
        """One frame of a pending Paste last: give the foreground back, wait for
        the hand to leave the keys, then paste through `on_send` — the one way
        words go into another window — or copy where there is none. Never kept
        again: it is already kept (`_handed_over` is for new words)."""
        wait = self._paste_last_wait
        if wait is None:
            return
        text, since, restore = wait
        if restore:
            self._paste_last_wait = (text, time.perf_counter(), False)
            # Pinned, `paste_target` is the pinned window: handing it the
            # foreground here would leave `_hand` nothing to hand back to.
            back = (self._last_front or self.paste_target) if self.pinned \
                else self.paste_target
            if back and (not self.pinned or window_alive(back)):
                _user32.SetForegroundWindow(back)
            return
        held = modifiers_held(self.hotkeys)
        if held and time.perf_counter() - since < PASTE_LAST_WAIT_SEC:
            return
        self._paste_last_wait = None
        if held:
            self._say("Paste last waited for the keys to come up - press it again")
            return
        if self.on_send:
            problem = self._hand(text, self.paste_target)
        else:
            problem = _copy_to_clipboard(self, text)
            if not problem:
                self._say(COPIED_TEXT)
        # Words Flow did not count went in after the last Type paste: nothing a
        # spoken correction could change is where it was.
        end = getattr(self.session, "end_paste_run", None)
        if callable(end):
            end("Paste last pasted after it")
        recovered = getattr(self.session, "recovered_handoff", None)
        if not problem and callable(recovered):
            recovered(text)
        if problem:
            self._flash = FLASH_FRAMES
            self._say(problem)

    def _track_target(self) -> None:
        """Remember the last window that had the foreground and was not Flow's own.

        ui.py's `Pill._track_target`, the executable's name included now:
        History says where the words went, and it can only say what this poll
        found out. By the time `paste()` runs, the gesture that started it has
        had its chance to move the foreground, so the target is asked a frame
        at a time rather than at send time. Lite has no target-window
        awareness and does not ask — which is what makes `--lite` here the
        same code a Mac runs instead of a rehearsal of it.
        """
        if self.lite:
            return
        if self.pinned:
            if window_alive(self.pinned, self.pinned_pid):
                # Pinned: the paste goes there wherever the foreground is, so the
                # foreground does not get to move it, nor History's name for it.
                self.paste_target = self.pinned
                self._note_front()
                return
            self._unpin(f"unpinned - {self.pinned_name} closed", closed=True)
        hwnd = foreground_hwnd()
        if hwnd and not owned_by_flow(hwnd):
            if hwnd != self.paste_target:
                # On the edge only, ui.py's rule: `classify` opens a process
                # handle, and the answer moves a few times an hour. The name is
                # what History says the words went to, and what a per-app
                # Refine note is keyed on — this surface used to leave it empty.
                target = classify(hwnd)
                if getattr(target, "is_shell", False) is True:
                    # The taskbar, while a tray click holds it: never a place to
                    # paste, and the tray's Paste last needs the window before it.
                    return
                self.session.target_app = target.process
            self.paste_target = hwnd

    def _front_title(self) -> str:
        """The title of the window a paste would go to, read now.

        The session's `title_probe`. `paste_target` and not the live foreground, for
        the pin's reason: while a window is pinned the words go *there*, so that is the
        window whose kind of writing matters, whatever is in front. Lite has no target
        and `window_title` answers "" for it.
        """
        return window_title(self.paste_target)

    def _screen_window(self):
        """The window a screenshot pictures: the one you are in.

        Not always `paste_target`. While a window is pinned the words go there, but
        what you are looking at is `_last_front`, and a question about "this" means the
        window in front of you. Unpinned, the two are the same window."""
        if getattr(self, "pinned", None):
            return getattr(self, "_last_front", None) or self.pinned
        return getattr(self, "paste_target", None)

    def _note_front(self) -> None:
        """While pinned, keep `_last_front`: the window you are in, which the
        target no longer follows. `_track_target`'s rules for it — never Flow's
        own, never the taskbar a tray click leaves in front, and `classify`
        asked on the edge only."""
        hwnd = foreground_hwnd()
        if not hwnd or hwnd == self._last_front or owned_by_flow(hwnd):
            return
        if hwnd != self.pinned and getattr(classify(hwnd), "is_shell", False) is True:
            return
        self._last_front = hwnd

    def _pump_press(self) -> None:
        """Turn a press that has outlived `PILL_HOLD_SEC` into an utterance.

        Polled here rather than scheduled with `after`: the frame is the only
        clock, and a timer would be a second thing a bare test fixture has no
        Tk to run. A press that moved past the drag slop is a drag, not a
        hold, and never reaches `talk_start`.
        """
        if self._press_at is None or self._press_talking or self._press_moved:
            return
        if time.perf_counter() - self._press_at < PILL_HOLD_SEC:
            return
        if self._split_press:
            hit = self._split_press
            if hit == DICTATE:
                self._split_press = ""
                if self.session.mode != DICTATE:
                    self._click_return_mode = self.session.mode
                    self.session.toggle_mode(to=DICTATE)
                    self._talk_start()
                    self._click_utterance = True
                    if not self._press_talking:
                        self._restore_click_mode()
                        self._press_at = None
                else:
                    self._talk_start()
                    if not self._press_talking:
                        self._press_at = None
                return
            if hit in (REFINE, CONVERSE):
                # Release ends the hold without also starting hands-free.
                self._split_press = ""
                self._toggle_capture(hit, compact=True, hold=True)
                if not self._press_talking:
                    self._press_at = None
                return
            return
        self._talk_start()
        if not self._press_talking:
            # The refusal `_toggle` also makes: a green ring over a dead
            # capture is the one lie this surface must not tell — and this
            # press is over, so it cannot become a tap either.
            self._press_at = None
            return

    # -- the gestures --------------------------------------------------------

    def _set_split(self, opened: bool) -> None:
        self._split = True
        self._split_tooltip_visible = bool(opened)
        if not opened:
            self._hover_part = ""
        self._sync_shell()

    def _idle_bar(self) -> bool:
        return (self._capture_workspace() and not self._hovering and self._split_close_at is None
                and self._press_at is None and not self._panel_open and not self._notice_visible()
                and not self._capture_wanted() and not self.armed and not self._click_utterance
                and not self._send_pending and not self._ask_pending and not self._flash
                and not self._mic_gone and not self._recover
                and self._drafting is None and vars(self).get("_active_pill_menu") is None)

    def _canvas_hover(self, event) -> None:
        # Tk can queue Motion and Leave with pre-resize coordinates. The
        # workspace _pump_split already samples screen coordinates every frame.
        if self._capture_workspace():
            return
        if event.type == tk.EventType.Enter:
            self._on_enter(event)
        elif event.type == tk.EventType.Leave:
            self._on_leave(event)
        else:
            self._on_hover(event)

    def _save_profile(self, profile) -> None:
        if profile is None:
            return
        if "tk" in vars(self):
            lock = self._profile_save_lock
            def write() -> None:
                try:
                    if lock is not None:
                        with lock:
                            profile.save()
                    else:
                        profile.save()
                except Exception:
                    pass
            try:
                threading.Thread(target=write, daemon=True).start()
            except Exception:
                pass
            return
        try:
            profile.save()
        except Exception:
            pass

    def _on_enter(self, e=None) -> None:
        first = not self._hovering
        self._hovering = True
        self._split_close_at = None
        if first:
            self._split_tooltip_visible = False
            profile = getattr(self.session, "profile", None)
            self._split_hint = not bool(getattr(profile, "split_hint_seen", False))
            if self._split_hint and profile is not None:
                profile.split_hint_seen = True
                self._save_profile(profile)
        if self._hover_part and not self._split_tooltip_visible \
                and self._split_open_at is None:
            self._split_open_at = time.perf_counter() + SPLIT_OPEN_SEC
        if e is not None:
            self._on_hover(e)

    def _on_leave(self, e=None) -> None:
        self._focus_before_click = None
        self._hovering = False
        previous = self._hover_part
        self._hover_part = ""
        self._split_open_at = None
        if self._split:
            self._split_close_at = time.perf_counter() + SPLIT_CLOSE_SEC
        if previous:
            self._sync_shell()

    def _row_x(self) -> float:
        return ((self._shell_w - SPLIT_W) / 2 if self._row_offset is None
                else self._row_offset)

    def _compact_meter_visible(self):
        return self._capture_workspace() and (self._recording() or self._finishing())

    def _meter_origin(self):
        return (self._row_x() + (SPLIT_W - METER_W) / 2,
                self._capsule_off + (PILL_H - METER_H) / 2)

    def _primary_mark_rect(self) -> tuple:
        if self._capture_workspace() and self._recording():
            x, y = self._meter_origin()
            return (x, y, x + 28, y + METER_H)
        ox = self._row_x() + self._group_inset()
        return (ox + PRIMARY_MARK_X, self._capsule_off,
                ox + PRIMARY_MARK_X + PRIMARY_MARK_W, self._capsule_off + PILL_H)

    def _noca_manager(self):
        home = getattr(vars(self).get("session"), "home", None) or vars(self).get("home")
        return getattr(home, "noca", None)

    def _noca_pill_shown(self) -> bool:
        mgr = self._noca_manager()
        return bool(self._mac_workspace() and mgr is not None and getattr(mgr, "enabled", False) is True)

    def _sync_noca_pill(self) -> None:
        mgr = self._noca_manager()
        if mgr is not None and not mgr.enabled and self._panel_mode == NOCA_TASK:
            self._close_panel()
        self._sync_shell()
        self._draw()

    def _group_inset(self):
        # Centre the two Mac capsule groups inside the split pill shell unless the
        # opt-in NOCA third capsule occupies the right-hand slot.
        if self._noca_pill_shown():
            return 0
        return (SPLIT_W - 150) // 2 if self._mac_workspace() else 0

    def _split_rects(self):
        if self._mac_workspace():
            dx = self._group_inset()
            groups = ((DICTATE, (dx, 0, dx + 50, PILL_H), None),
                      (CONVERSE, (dx + 56, 0, dx + 150, PILL_H), (dx + 89, 0, dx + 117, PILL_H)))
            if dx:
                return groups
            return groups + (("noca", (156, 0, 192, PILL_H), None),)
        return SPLIT_RECTS

    def _on_hover(self, e=None) -> None:
        if e is None:
            return
        x = self.design(e.x) - self._row_x()
        y = self.design(e.y) - self._capsule_off
        previous = self._hover_part
        self._hover_part = ""
        if not self.lite and _hit(self._primary_mark_rect(), self.design(e.x), self.design(e.y)):
            if self._drafting is not None:
                self._hover_part = "draft"
            elif self.pinned or self._hovering or self._recording():
                self._hover_part = "pin"
        if not self._hover_part and not self._recording():
            self._hover_part = self._group_hit(x, y)
            # Keep the last label across the narrow gaps. Clicks continue
            # to use the individual capsule rectangles in _split_hit.
            if (not self._hover_part and self._capture_workspace() and self._split_tooltip_visible
                    and 0 <= x < SPLIT_W and 0 <= y < PILL_H):
                self._hover_part = previous
        if self._hover_part and not self._split_tooltip_visible \
                and self._split_open_at is None:
            self._split_open_at = time.perf_counter() + SPLIT_OPEN_SEC
        if previous != self._hover_part:
            self._sync_shell()

    def _split_tooltip(self) -> tuple[str, ...]:
        part = self._hover_part
        if (self._panel_open or not part or not self._split_tooltip_visible
                or (self._capture_workspace() and self._finishing())
                or vars(self).get("_active_pill_menu") is not None
                or (self._recording() and part not in ("pin", "draft"))):
            return ()
        app = self.pinned_name if self.pinned else getattr(self.session, "target_app", "")
        name = app.rsplit(".", 1)[0] if isinstance(app, str) and app else "This app"
        if part == "notes":
            return ("Open Notes",)
        if part == "noca":
            mgr = self._noca_manager()
            snap = mgr.snapshot() if mgr is not None else {}
            task = snap.get("task") or {}
            if task.get("status") == "awaiting_input":
                return ("Approval needed · Click to review",)
            if snap.get("busy"):
                return (task.get("step_label") or "Computer task running…",)
            if getattr(self, "_noca_continuous_active", False):
                return ("NOCA continuous voice · Click to stop",)
            return ("Computer task (NOCA)",)
        if part == f"{CONVERSE}-menu" and self._mac_workspace():
            return ("Menu",)
        if part == "draft":
            return (f"{name} holds a draft until you send it",)
        if part == "pin":
            return ((f"Pinned: everything lands in {name}",) if self.pinned
                    else (f"Pin to {name}",))
        if part.endswith("-menu"):
            if self._mac_workspace() and part == f"{DICTATE}-menu":
                return ("Style for next dictation",)
            return ("How Refine writes" if part == f"{REFINE}-menu"
                    else "How Ask answers",)
        mode = part
        names = {DICTATE: "Dictate", REFINE: "Refine", CONVERSE: "Ask"}
        chord_names = {DICTATE: "chord", REFINE: "rewrite_chord",
                       CONVERSE: "ask_chord"}
        chord = getattr(self.hotkeys, chord_names[mode], None) \
            if self.hotkeys is not None else None
        keys = chord.describe() if chord is not None else ""
        keys = keys if isinstance(keys, str) else ""
        if mode == REFINE and self._capture_workspace():
            names[REFINE] = "Notes" if self._mac_workspace() else "Dictate into Notes"
        if mode in (REFINE, CONVERSE):
            action = "refine_once" if mode == REFINE else "ask_once"
            keys = self._shortcut_hint(action) or keys
        text = names.get(mode, "") + (f" {keys}" if keys else "")
        return (text, "Drag to move") if self._split_hint else (text,)

    def _tooltip_left(self, tip_w):
        # The drawing and the native window mask must agree on every hover.
        rects = self._split_rects()
        part = self._hover_part
        centre = (rects[0][1][0] + rects[0][1][2]) / 2
        if part == "pin" and (self._compact_meter_visible() or (
                not self._mac_workspace() and not self.lite)):
            mark = self._primary_mark_rect()
            centre = (mark[0] + mark[2]) / 2 - self._row_x()
        elif self._mac_workspace():
            centre = rects[0][1][0] + MAC_CONTROL_X.get(part, 25)
        else:
            for mode, rect, _ in rects:
                if part in (mode, f"{mode}-menu"):
                    centre = (rect[0] + rect[2]) / 2
                    break
        return max(0, min(self._row_x() + centre - tip_w / 2, self._shell_w - tip_w))

    def _split_tooltip_size(self) -> tuple[int, int]:
        lines = self._split_tooltip()
        if not lines:
            return 0, 0
        h = TOOLTIP_HINT_H if len(lines) > 1 else TOOLTIP_H
        w = max(self._text_width(line, FONT_BODY) for line in lines) + 28
        return w, h

    def _split_hit(self, e) -> str:
        if not self._split or e is None:
            return ""
        if self._capture_workspace() and self._finishing():
            return "recording"
        if not self.lite and _hit(self._primary_mark_rect(),
                                  self.design(e.x), self.design(e.y)):
            if self._drafting is not None:
                return "draft"
            if self._mac_workspace() or self._recording() or self.pinned or self._hover_part in (DICTATE, "pin"):
                return "pin"
        x = self.design(e.x) - self._row_x()
        y = self.design(e.y) - self._capsule_off
        if self._recording():
            if self._capture_workspace():
                mx, my = self._meter_origin()
                return "recording" if _hit((mx, my, mx + METER_W, my + METER_H),
                                            self.design(e.x), self.design(e.y)) else ""
            return "recording" if _hit((0, 0, SPLIT_W, PILL_H), x, y) else ""
        return self._group_hit(x, y)

    def _group_hit(self, x, y) -> str:
        """Match the same row-relative target for hover and activation."""
        for mode, rect, chevron in self._split_rects():
            if chevron is not None and _hit(chevron, x, y):
                return f"{mode}-menu"
            if _hit(rect, x, y):
                if mode == CONVERSE and self._mac_workspace() and x >= chevron[2]:
                    return "notes"
                return mode
        return ""

    def _capsule_menu_origin(self, mode: str, menu_w: int, menu_h: int) -> tuple[int, int]:
        # The grouped Mac pill opens the style chooser from the central menu.
        anchor = CONVERSE if mode == DICTATE and self._mac_workspace() else mode
        _, rect, chevron = next(row for row in self._split_rects() if row[0] == anchor)
        left_edge, _, right_edge, _ = chevron or rect
        centre = self._row_x() + (left_edge + right_edge) / 2
        left, top, right, bottom = self.work
        dw, dh = self.dev(menu_w), self.dev(menu_h)
        x = round(self._shell_xy[0] + self.dev(centre))
        if self._mac_workspace():
            x -= dw // 2
        y = round(self._capsule_y - dh - self.dev(12))
        if self._mac_workspace() and y < top:
            y = self._capsule_y + self.dev(PILL_H + 12)
        return (max(left, min(x, right - dw)), max(top, min(y, bottom - dh)))

    def _dismiss_pill_menu(self) -> None:
        menu = vars(self).get("_active_pill_menu")
        if menu is not None:
            menu.dismiss()

    def _pill_menu(self):
        if sys.platform == "darwin" and "tk" in vars(self):
            from .pill_menu import PillMenu
            return PillMenu(self)
        return _dark_menu(self)

    def _shortcut_hint(self, action):
        chosen = getattr(self.hotkeys, "chosen", None)
        return chosen.get(action, "") if isinstance(chosen, dict) else ""

    def _borrow_foreground(self) -> tuple[int, int]:
        previous = foreground_hwnd() if self.no_activate else 0
        seq = self._surface_focus_seq
        if self.no_activate:
            _user32.SetForegroundWindow(toplevel_hwnd(self))
        return previous, seq

    def _release_borrowed_foreground(self, previous: int, seq: int) -> None:
        if (self.no_activate and previous and self._surface_focus_seq == seq
                and foreground_hwnd() == toplevel_hwnd(self)):
            _user32.SetForegroundWindow(previous)

    @staticmethod
    def _destroy_transient_menu(menu) -> None:
        if getattr(menu, "_transient", False) and getattr(menu, "popup", None) is None:
            destroy = getattr(menu, "destroy", None)
            if callable(destroy):
                try:
                    destroy()
                except tk.TclError:
                    pass

    def _open_capsule_menu(self, mode: str, *, section: str = "") -> None:
        # The menu takes the place of the chevron tooltip.
        self._split_open_at = None
        self._set_split(False)
        root = mode == CONVERSE and self._mac_workspace() and not section
        menu = vars(self).get("_menu") if root else None
        if menu is None:
            menu = self._pill_menu()
            menu._transient = True
        else:
            menu.delete(0, "end")
        self._capsule_menu = menu
        if root:
            self._populate_menu(menu)
        elif section == "pill":
            menu.add_command(label="Open notes", accelerator=self._shortcut_hint("open_notes"),
                             command=self._open_notes)
            menu.add_separator()
            self._add_pill_options(menu)
            menu.add_command(label="Hide the pill", command=self.hide_to_tray)
        elif mode in (DICTATE, REFINE):
            if self._mac_workspace():
                menu.add_command(label="Next dictation only", state="disabled")
                for key in (*kinds.LOCAL_STYLES, *kinds.keys()):
                    menu.add_command(label=kinds.dictate_label(key),
                                     command=lambda k=key: self._override_style(k))
                menu.add_separator()
                menu.add_command(label="Use saved style", command=lambda: self._override_style(""))
                menu.add_command(label="Writing styles…", command=lambda: self._open_home("refine"))
            else:
                self._add_style_rows(menu, landing=True)
        else:
            menu.add_command(label="Open Ask", command=lambda: self._open_library("conversation"))
            self._add_answer_style_rows(menu, edit=False)
            self._add_perspective_rows(menu, edit=False)
            workspace = getattr(self.session, "workspace", "")
            project = Path(workspace).name if isinstance(workspace, str) and workspace else "none"
            menu.add_command(label=f"Project: {project}", command=self._open_palette)
            new = getattr(self.session, "new_conversation", None)
            if callable(new):
                menu.add_command(label="New conversation", command=new)
            menu.add_command(label="Edit answer styles…", command=lambda: self._open_home("answer-styles"))
            menu.add_command(label="Edit perspectives…", command=lambda: self._open_home("perspectives"))
        try:
            menu.update_idletasks()
            w = max(1, round(menu.winfo_reqwidth() / self.k))
            h = max(1, round(menu.winfo_reqheight() / self.k))
        except (tk.TclError, AttributeError, TypeError, ValueError):
            w, h = 252, 200
        x, y = self._capsule_menu_origin(mode, w, h)
        previous, seq = self._borrow_foreground()
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
            self._release_borrowed_foreground(previous, seq)
            self._destroy_transient_menu(menu)

    def _override_style(self, key):
        self._next_style = key
        self._say("Next dictation · " + (kinds.dictate_label(key) if key else "Saved style"))

    def _fast_style_available(self) -> bool:
        profile = getattr(self.session, "profile", None)
        if profile is None:
            return False
        from . import noca

        return noca._has_fast_model_opt_in(profile) and noca.pick_smart_cleanup_model(profile) is not None

    def _begin_dictation_style(self):
        if not self._mac_workspace():
            return
        self._dictation_target = None
        self.session.dictate_style = "clean"
        if self._click_return_mode is not None or self.session.mode != DICTATE:
            return
        app = self._landing_app()
        title = self.session.target_title if isinstance(getattr(self.session, "target_title", None), str) else ""
        key = self._next_style or kinds.dictate_style(self.session.profile, app, title=title)
        self._next_style = ""
        self.session.dictate_style = key
        if kinds.valid(key):
            self._dictation_target = (self.paste_target, app)

    def _send_styled(self):
        """Only a fresh external capture may dispatch to the configured agent."""
        if self._dictation_target is None or self.session.mode != DICTATE:
            return False
        target, app = self._dictation_target
        self._dictation_target = None
        key = self.session.dictate_style
        if target and (target, app) != (self.paste_target, self._landing_app()):
            words = self.session.send()
            if words:
                self._handed_over(words, "not pasted: you moved to another window")
                self._say("Window changed · Use Paste last")
            return True
        if (not target or not (self._cli_offered() or self._fast_style_available()) or not kinds.valid(key)
                or self._holds_here() or self._draft_at_hold):
            self._say("Writing style skipped · Keeping your words")
            return False
        from .windows_mac import front_surface
        if not self.pinned and front_surface():
            return False
        if self._capture_blocked():
            return True
        said = self.session.draft.text
        if not said.strip():
            return False
        self.session.send(writing_style=key)
        if self.session.agent_busy:
            self._arm_landing(target, said)
        return True

    def _activate_capsule(self, mode: str) -> None:
        if mode == DICTATE:
            self._toggle()
        else:
            self._toggle_capture(mode, compact=True)

    def _toggle_capture(self, mode: str, *, compact: bool = False, hold: bool = False) -> None:
        """One start/stop path for a shortcut, the pill and the conversation mic."""
        if self._send_pending or self._ask_pending:
            return
        local = self._capture_workspace()
        destination = "notes" if mode == REFINE else "ask"
        if self._click_window is not None and self._click_window.capture_mode == destination:
            if self._handsfree:
                self._handsfree_off()
            elif self._press_talking:
                self._talk_end(send=True)
            return
        if self._click_utterance and self.session.mode == mode:
            if self._press_talking:
                self._talk_end(send=True)
            return
        if self._handsfree or self._press_talking or self._click_utterance:
            self._say("Finish the current recording first")
            return
        if self._capture_blocked():
            return
        if not (local and mode == REFINE) and not self._cli_offered():
            self._say(NO_CLI_LINE)
            return
        self._click_return_mode = self.session.mode
        capture_mode = DICTATE if local else mode
        if capture_mode != self.session.mode:
            self.session.toggle_mode(to=capture_mode)
        if local:
            self._draft_at_hold = self.session.draft.text
            self._draft_rev_at_hold = getattr(self.session.draft, "revision", None)
            self._editor_revision = self.session.draft.revision
        if local and not hold:
            self._toggle()
        else:
            self._talk_start()
        self._click_utterance = True
        if not (self._press_talking or self._handsfree):
            self._restore_click_mode()
        elif local:
            self._click_window = self.session.flow_window
            # Open external captures beside the user’s work. The mic inside
            # an existing conversation keeps the layout the user selected.
            if compact:
                self._click_window.in_home = False
                self._click_window.compact = True
            self._click_window.begin_capture(destination)

    def _land_in_editor(self, *, keep_listening: bool = False):
        # Consume only the settled phrase. The editor owns the accumulated
        # text, including anything typed between pauses.
        draft = self.session.draft
        if draft.revision != self._editor_revision and draft.text.strip():
            taken = (
                self.session.take_note_draft(keep_listening=True)
                if keep_listening
                else self.session.take_note_draft()
            )
            self._click_window.append_dictation(taken)
            self._editor_revision = draft.revision

    def _restore_click_mode(self) -> None:
        if not self._click_utterance:
            return
        self._click_utterance = False
        self._ask_hold = False
        self._refine_target = None
        window, self._click_window = self._click_window, None
        self._send_pending = self._ask_pending = False
        self._send_since = None
        mode, self._click_return_mode = self._click_return_mode, None
        if mode is not None and self.session.mode != mode:
            self.session.toggle_mode(to=mode)
        # Keep the destination until the final decode is dispatched. Allowing
        # a conversation change at mic stop could send words to another chat.
        if window is not None:
            window.end_capture()

    def _pump_click_utterance(self) -> None:
        # The speech gate can settle any number of phrases into DRAFT.
        # Only an explicit stop ends the capture. If the panel dismissed a
        # pending send after that stop, release the borrowed mode here.
        if (self._click_utterance and not self._press_talking and not self._handsfree
                and not (self._ask_pending or self._send_pending)):
            self._restore_click_mode()

    def _cancel(self) -> None:
        if vars(self).get("transform_job"):
            from .transform_panel import cancel
            cancel(self)
            return
        self._dictation_target = None
        self._clear_landing()
        if not self._press_talking and not self._click_utterance:
            mgr = self._noca_manager()
            snap = mgr.snapshot() if mgr is not None and callable(getattr(mgr, "snapshot", None)) else {}
            if (isinstance(snap, dict) and snap.get("busy") is True) or (
                getattr(self, "_noca_continuous_active", False) is True
            ):
                self._stop_noca_continuous("NOCA stopped")
                if mgr is not None and isinstance(snap, dict) and snap.get("busy") is True:
                    mgr.stop_task()
                self._hide_noca_overlay()
                self._sync_noca_card(force=False)
                return
            self._close_panel()
            return
        draft = getattr(self.session.draft, "text", "")
        gained = (draft if isinstance(draft, str)
                  and (draft != self._draft_at_hold or self._draft_changed_since_hold())
                  else "")
        self._handsfree = False
        self._cancelled_words = self._hold_words or gained
        was_noca = bool(getattr(self, "_noca_capture", "") or getattr(self, "_noca_continuous_active", False))
        self._noca_capture = ""
        self._noca_reply_request_id = ""
        self._noca_continuous_active = False
        self._noca_continuous_capture = False
        self._noca_continuous_handled = ""
        self._noca_draft_changed_at = None
        self._noca_partial_text = ""
        self._noca_partial_since = None
        self._noca_first_heard_at = 0.0
        self._noca_speculative_text = ""
        self._noca_prelaunched_app = ""
        if was_noca:
            mgr = self._noca_manager()
            snap = mgr.snapshot() if mgr is not None and callable(getattr(mgr, "snapshot", None)) else {}
            if mgr is not None and isinstance(snap, dict) and snap.get("busy") is True:
                mgr.stop_task()
            self._hide_noca_overlay()
        if self._cancelled_words:
            self.session.delivered(self._cancelled_words, "cancelled", False)
        self.session.pause()
        self.armed = False
        self._press_talking = False
        self._press_at = None
        self._hold_since = None
        self._hold_words = ""
        self._restore_click_mode()
        self._show_cancelled()

    _pill_down = None
    _pill_origin = None

    def _track_pill_tap(self, down, pos, hit):
        """Recover a complete Mac tap lost by Tk during a hover resize.

        Require a prior button-up, a single target and two verified edges.
        A real Tk press always wins, even when queued behind this frame.
        """
        was, self._pill_down = self._pill_down, down
        if down is None or not hit or self._press_at is not None:
            self._pill_origin = None
            return
        if was is False and down:
            self._pill_origin = (hit, pos, time.perf_counter())
        origin = self._pill_origin
        if origin is None:
            return
        target, start, pressed = origin
        if (hit != target or time.perf_counter() - pressed >= PILL_HOLD_SEC
                or max(abs(x - y) for x, y in zip(start, pos)) > PILL_DRAG_SLOP * self.k):
            self._pill_origin = None
        elif was and not down:
            def recover():
                if self._pill_origin is not origin:
                    return
                self._pill_origin = None
                if self._press_at is None and not vars(self).get("_active_pill_menu"):
                    self._mac_trace_press("recovered")
                    self._dispatch_split_tap(target)
            self.after_idle(recover)

    def _pump_split(self) -> None:
        # Tk can miss both Enter and Leave when a nonactivating panel
        # resizes. Check the actual bar before expanding, never its hidden row.
        if ("tk" in vars(self) and not self._hidden
                and (self._capture_workspace() or (sys.platform == "darwin" and self._hovering))):
            px, py = self.winfo_pointerxy()
            x, y = px - self.winfo_rootx(), py - self.winfo_rooty()
            inside = (0 <= x < self.dev(self._shell_w) and 0 <= y < self.dev(self._shell_h)
                      and 0 <= x - self.dev(self._row_x()) < self.dev(SPLIT_W)
                      and 0 <= y - self.dev(self._capsule_off) < self.dev(PILL_H))
            if inside and self._capture_workspace():
                # WS_EX_NOACTIVATE protects other applications, but Tk still
                # moves focus from its own editor to the pill on mouse-down.
                if self.no_activate:
                    try:
                        focused = self.focus_get()
                        if focused is not self:
                            self._focus_before_click = focused
                    except (KeyError, tk.TclError):
                        self._focus_before_click = None
                event = tk.Event()
                event.x, event.y = x, y
                if self._hovering:
                    self._on_hover(event)
                else:
                    self._on_enter(event)
            elif self._hovering and not inside:
                self._on_leave()
            if self._mac_workspace():
                # Hover may have resized the window. Use the current geometry
                # and the same hit test as a normal press, including Stop.
                down, hit = None, ""
                if inside and not self._idle_bar() and not vars(self).get("_active_pill_menu"):
                    event.x, event.y = px - self.winfo_rootx(), py - self.winfo_rooty()
                    hit = self._split_hit(event)
                    if hit:
                        from .ui import mac_pill_button
                        down = mac_pill_button(self)
                        if down != self._pill_down and down is not None:
                            down = mac_pill_button(self, verify_window=True)
                self._track_pill_tap(down, (px, py), hit)
        now = time.perf_counter()
        if self._split_open_at is not None and now >= self._split_open_at:
            self._split_open_at = None
            self._split_tooltip_visible = True
            self._sync_shell()
        if (self._split_close_at is not None and now >= self._split_close_at
                and not self._hovering):
            self._split_close_at = None
            self._split_tooltip_visible = False
            self._sync_shell()

    def _mic_owner(self) -> str:
        owner = getattr(self.session, "mic_on_loan", "")
        return owner if isinstance(owner, str) else ""

    def _mic_reserved(self) -> bool:
        owner = self._mic_owner()
        if not owner:
            return False
        self._mic_gone = False
        self._say(owner)
        return True

    def _talk_start(self, panel: bool = True) -> None:
        """The hold beginning, shared by the mouse pump and the `talk` hotkey.

        `panel=False` is a talk-keys hold that began on Ask and has not left
        it yet (`SIDE_SETTLE_SEC`): it captures from the press like any hold,
        and leaves Ask's band exactly as it was — the answer on screen is not
        this hold's to clear.

        A hold in a panel mode raises the panel at once — the heard block is
        where the partials land — and arms a fresh start: "the next hold
        starts fresh" (Ask.dc.html), which is also what makes the capsule's "hold
        to reply" a reply rather than an append. Type is not in `PANEL_SPEC`,
        so its holds change nothing on screen (README: "Type never opens a
        panel").

        **Armed, not done.** The blocks used to be emptied right here, and
        that read the artboard's sentence as being about the press when it is
        about the thread: hold to reply, hear nothing or change your mind, let
        go, and `_talk_end` found nothing pending over an empty band and took
        the panel down — so the answer somebody was reading vanished because
        they touched the button, before a single word had arrived. The clear
        waits for words now (`_hold_fresh`), and a hold that hears nothing
        leaves the last exchange exactly as it was — which the release's own
        rule then keeps on screen, the band having something to show.

        A hold into a dead microphone is the one gesture the pill refuses
        outright (States.dc.html): the refusal is the persistent slashed
        glyph and red ring, not a flash that forgets by morning. A capture
        that answers clears the slash — it was about then, not now.

        A hold that begins while a release is still waiting for its decode
        supersedes it — `Pill._talk_start`'s rule (flow/ui.py:2783-2786), and
        the words are not dropped by it: the wait is only the *send*, and what
        was said stays in the draft for this hold's own release to take. Which
        is also what makes the old skip unnecessary: nothing armed can fire
        inside the utterance that follows it, because nothing stays armed.
        """
        if self._capture_blocked():
            return
        if not self._handsfree and not self._send_pending:
            self._pin_lost_during_capture = False
        self._send_pending = False
        self._ask_pending = False
        self._send_since = None
        self._handsfree_tail = False
        self._press_talking = True
        try:
            if self.session.talk_start() is False:
                self._press_talking = self.armed = False
                self._side_since = None
                self._mic_reserved()
                return
        except Exception as exc:
            self._press_talking = False
            self.armed = False
            message = str(exc)
            if message.startswith("Flow ignores "):
                app = getattr(self.session, "target_app", "this app")
                self._say(f"Flow doesn’t listen in {app}")
                return
            if not self._mic_reserved():
                self._flash = FLASH_FRAMES
                self._mic_gone = True
            return
        self._mic_gone = False
        from . import sounds

        if not self._handsfree:
            self._begin_dictation_style()
        sounds.capture("start", self.session.profile)
        # **Armed here, and this is the whole of "push to talk does nothing".**
        # `_frame` pumps the session only while armed — `session.tick()` is
        # what reads the microphone — and this used to be set in
        # `_pump_press`, which is the *mouse* path. A chord hold went through
        # here instead, opened the device, and then sat in a frame loop that
        # never once read from it: `capturing` true, the ring green, and not a
        # sample pumped for the whole hold. The chord is the documented
        # push-to-talk gesture, so that was every hold that mattered.
        self.armed = True
        # The 5 ms clock, for the release that ends this hold: the chord's
        # keyup lands on the hotkey queue, and the 30 ms frame is otherwise the
        # only thing that would look at it.
        self._quicken()
        # The hold's own clock: `_on_release` clears `_press_at` before
        # `_talk_end` runs, so anything measuring the hold needs its own.
        self._hold_since = time.perf_counter()
        # And the hold's own baseline, for the release to measure the draft
        # against: what is in there *now* was not said into this hold.
        if not self._handsfree or self._dictation_target is None:
            self._draft_at_hold = self.session.draft.text
            self._draft_rev_at_hold = getattr(self.session.draft, "revision", None)
        self._recover = 0  # a hold ends the launch notice: seen, and moved on
        self._hold_words = ""
        window_ask = self.session.mode == CONVERSE and vars(self.session).get("flow_window") is not None
        if self._mac_workspace() and self.session.mode == REFINE:
            self._refine_target = (self.paste_target, self.session.target_app)
        if self._mac_workspace() or window_ask or not self.panel_flows:
            # Click capture uses its workspace instead of a result card.
            self._close_panel()
        elif panel and self.session.mode in PANEL_SPEC:
            self._panel_mode = self.session.mode
            if not self._panel_open:
                # Nothing is on screen to keep. The deferred clear above
                # exists for an exchange somebody is *looking at*; over a band
                # they dismissed it did the opposite — a hold that heard
                # nothing raised the old answer and left it standing, because
                # `_talk_end` saw a band with something to show. States.dc.html's
                # third case is straight back to grey, and
                # `16-compact-silence.png` was a picture of the old exchange.
                self._panel_heard = ""
                self._panel_heard_final = False
                self._panel_result = ""
                self._panel_failed = False
                # And the session is told, because it cannot see a panel. A Refine
                # result it still held would make this hold "say more" about words
                # that are no longer on screen (`Session.end_refine`).
                ended = getattr(self.session, "end_refine", None)
                if callable(ended):
                    ended()
            self._hold_fresh = True
            self._open_panel()

    def _talk_end(self, *, send: bool) -> None:
        """The release, shared by the mouse and both hotkey endings.

        `send=False` is the `ctrl+win+d` path: the words are still committed
        and still land in the draft — nothing spoken is ever dropped (P2) —
        they simply do not paste themselves into whatever window a desktop
        switch just moved to. ui.py states the same at flow/ui.py:2760-2768.

        The send is *armed*, not fired: the decode is usually still in flight,
        and `_pump_send` fires it on the frame that finds the decoder finished.
        What it arms is the mode's own path — Type's paste, a panel mode's ask
        — and the paste rule stays Type-only: an Ask hold while the panel is
        up is a reply, and its result lands in the panel, never in the window
        you were in (README: "Type never opens a panel").

        **`talk_end` is not the only witness that there are words**, and
        believing it alone was the whole of "a release after a pause pastes
        nothing". It reports what is still in flight (`_utter`), and the gate's
        800 ms hangover closes on any trailing pause — so a speaker who pauses
        before letting go has already had their final decoded, `_utter` is
        empty, and the words are sitting in `session.draft`. The draft is the
        second witness, and either one arms the wait.

        The draft is asked *what changed*, not whether it is empty, and that
        distinction is `ctrl+win+d`'s: a break leaves words in the draft
        deliberately unpasted, and a later hold with nothing said into it must
        not be what finally pastes them into whatever window the desktop switch
        moved to. `_talk_start` took the baseline; this compares against it, so
        the second witness only ever testifies about *this* hold.

        A hold with nothing said into it ends in nothing: straight back to
        grey, no panel, no toast (States.dc.html). The band the hold raised
        has nothing to show, so it goes back down — silence is a normal thing
        to do with a push-to-talk button.
        """
        held = (time.perf_counter() - self._hold_since
                if self._hold_since is not None else 0.0)
        self._hold_since = None
        was_talking = self._press_talking
        self._press_talking = False
        if was_talking:
            from . import sounds

            sounds.capture("stop", self.session.profile)
        # Words the strip showed during the hold. A hold the session took as a command -
        # "done", "scratch that", "make it shorter" - leaves the draft as it was, and
        # without this it was told "heard nothing - check the microphone" (found driving
        # the real app, 2026-11-24). Heard is heard, whatever became of the words.
        heard = bool((self._hold_words or "").strip())
        self._hold_words = ""
        pending = self.session.talk_end()
        draft = self.session.draft.text
        # The gate can already have queued a final before the stop press.
        # Keep the original baseline until that final is in, so silence cannot
        # send an older draft or leave the borrowed mode stuck.
        words = bool(pending or self.session.busy or self.session.worker.results_waiting is True
                     or self._draft_changed_since_hold())
        read_audio = getattr(self.session, "hold_audio", None)
        audio = read_audio() if callable(read_audio) else None
        if self.trace is not None:
            # One line per hold: how long, in which mode, and whether anything was
            # heard. Durations and a category, never a word. A session where the
            # keys "do nothing" used to leave the chord's own lines and nothing else.
            mode = getattr(self.session, "mode", "")
            # And what the microphone gave it, in numbers (`Session.hold_audio`): a
            # "silence" with blocks=0 and one with a peak under the gate are different
            # faults, and the trace could not tell them apart (2026-11-24).

            self.trace("hold", ms=round(held * 1000),
                       mode=mode if isinstance(mode, str) else "",
                       ok=words,
                       reason="words" if words else "break" if not send else "silence",
                       **(audio if isinstance(audio, dict) else {}))
        if (send and not words and not heard and not self.panel_flows
                and held >= HEARD_NOTHING_SEC and self._strip_is_free()):
            self.last_silent_blocks = (audio["blocks"] + audio["deaf"]
                                       if isinstance(audio, dict) else None)
            self._say(_heard_nothing(), ERROR_FRAMES)
        if send and words:
            self._send_since = time.perf_counter()
            if self.session.mode == DICTATE:
                self._send_pending = True
            elif self.session.mode in PANEL_SPEC:
                self._ask_pending = True
            if self._click_window is not None and (
                    pending or self.session.busy or self.session.worker.results_waiting):
                self._click_window.finishing_capture()
            # The 5 ms clock again, for the other half of the gesture: the
            # decode landing. On the frame alone the release-to-paste path
            # carries up to two more repaints of latency, which the
            # 2026-09-01 felt-latency pass measured and refused.
            self._quicken()
        else:
            if not words and self._panel_open and not (self._panel_heard or self._panel_result):
                self._close_panel()
            self._restore_click_mode()

    def _toggle(self) -> None:
        """The arm/disarm click's logic, shared by the hotkey of the same name.

        **Gated on `_handsfree`, not on `armed`** — and that is the whole of why the
        double tap never started hands-free.

        The words one tap puts on the queue are `warm`, `talk`, `talk-end`, `toggle`,
        and they are drained together. By the time `toggle` is read, `talk` has already
        set `armed = True` for this very tap and `talk-end` has not cleared it (it never
        does — the queued `disarm` does, on a *later* frame). So a gate on `armed` saw a
        pill that was mid-tap and read the gesture backwards: hands-free **stopped** on
        the way up and never once started. The machine had the double tap right — the
        trace recorded `stop.double_tap` and put `toggle` on the queue — and this line
        undid it four milliseconds later.

        `armed` is a *surface* state: it is what the ring draws, and a hold borrows it
        for the length of the hold. Hands-free is a *session* state, and a tap that is
        on its way to becoming one must not be mistaken for one that already is.
        """
        if self._click_utterance or vars(self).get("transform_job"):
            return
        if self._handsfree:
            self._handsfree_off()
        else:
            if self._mic_reserved() or (self._mac_workspace() and self._capture_blocked()):
                return
            try:
                self.session.start()
            except Exception:
                self._flash = FLASH_FRAMES
                self._mic_gone = True
                return
            self._mic_gone = False
            self._handsfree = True
            if self._mac_workspace():
                self._draft_at_hold = self.session.draft.text
                self._draft_rev_at_hold = getattr(self.session.draft, "revision", None)
                self._begin_dictation_style()
            self._pin_lost_during_capture = False
            self._handsfree_run = object()
            self._handsfree_result = ""
            self._handsfree_revision = self.session.draft.revision
            self.armed = True
            self._hold_words = ""
            self._handsfree_heard_at = time.monotonic()

    def _capture_wanted(self) -> bool:
        """A hold is down or hands-free is on: what a capture that should keep running
        looks like."""
        return bool(self._press_talking or self._handsfree)

    def _handsfree_off(self, why: str = "") -> None:
        """Hands-free ends: the microphone closes, and the strip says so when it was not
        the user's own tap that ended it."""
        self._handsfree = False
        self.armed = False
        self._hold_words = ""
        if self._notice_action == "stop_handsfree":
            self._notice = 0
            self._notice_action = self._notice_action_label = ""
        if why:
            self._dictation_target = None
            self.session.pause()
            self._say(why)
            return
        if self._handsfree_result:
            self._say(self._handsfree_result)
        # A stop tap queues talk-end *before* toggle. Preserve that final,
        # plus any tail still in the microphone when Stop was clicked.
        self.session.pause(finish=True)
        if self._click_window is not None:
            self._click_window.finishing_capture()
        self._ask_pending = False
        self._send_pending = self._handsfree_tail = True
        self._send_since = time.perf_counter()
        self._quicken()

    def _land_handsfree(self, *, keep_listening: bool = False) -> None:
        self._handsfree_result = ""
        if self._click_window is not None:
            if keep_listening:
                self._land_in_editor(keep_listening=True)
            else:
                self._land_in_editor()
            self._hold_words = ""
            return
        if self._send_styled():
            self._hold_words = ""
            return
        text = (
            self.session.send(dictate=True, keep_listening=True)
            if keep_listening
            else self.session.send(dictate=True)
        )
        self._hold_words = ""
        if text:
            # The final decode can arrive after Stop has lowered _handsfree.
            # Only this handover belongs to the run, never a later hold.
            self._landing_run = self._handsfree_run
            try:
                self._deliver(text, typed=True)
            finally:
                self._landing_run = None

    def _pump_handsfree(self) -> None:
        """Hands-free only dictates (decisions.md 2026-11-24): each pause lands what was
        said, whatever mode the pill is in, and two minutes of silence turns it off.

        Before, a pause added the words to a draft that landed only on "boom", the send
        key or a hold. The pill showed nothing of it, and the owner's report was the
        honest reading: "looks engaged but does nothing". A hold that is down owns its
        own words, and so does a release still waiting to send them.
        """
        if not self._handsfree:
            return
        now = time.monotonic()
        if self._press_talking or self._send_pending or self._ask_pending:
            self._handsfree_heard_at = now
            return
        session = self.session
        held = getattr(getattr(session, "draft", None), "text", "")
        state = getattr(session, "state", None)
        if (isinstance(held, str) and held.strip() and not getattr(session, "busy", False)
                and state in (State.DRAFT, State.LISTENING)):
            # An agent style needs the entire thought, including pauses.
            if self._dictation_target is not None:
                if now - self._handsfree_heard_at >= HANDSFREE_IDLE_SEC:
                    self._handsfree_off()
                return
            self._land_handsfree(keep_listening=(state is State.LISTENING))
            self._handsfree_heard_at = now
            return
        if self._click_window is None and now - self._handsfree_heard_at >= HANDSFREE_IDLE_SEC:
            self._handsfree_off(HANDSFREE_IDLE_TEXT)

    def _on_press(self, e=None) -> None:
        """The button going down: remember when and where, decide nothing yet.

        Except where: with the panel open, a press in the band is a chip
        click, never a hold — the primary capsules stay holdable
        (README), and the band is the part with buttons on it. The split is
        the band's *real* height, not `PANEL_H`: with a tall answer up, the
        old constant fell inside the band, so a press on the footer chips was
        read as a press on a capsule and started a hold instead of copying.
        """
        self._pill_origin = None
        previous, self._focus_before_click = self._focus_before_click, None
        self._split_press = ""
        self._press_at = None
        if previous is not None:
            try:
                if self.focus_get() is self:
                    previous.focus_set()
            except (KeyError, tk.TclError):
                pass  # The editor closed while the pointer was over the pill.
        self._dismiss_pill_menu()
        if e is not None and self._notice_action and _hit(
                self._notice_button_rect(), self.design(e.x), self.design(e.y)):
            self._run_notice_action()
            return
        hit = self._split_hit(e)
        if hit:
            self._split_press = hit
            self._press_at = time.perf_counter()
            self._press_xy = (getattr(e, "x_root", 0), getattr(e, "y_root", 0))
            self._drag = (getattr(e, "x", 0), getattr(e, "y", 0))
            self._press_moved = False
            # A pointer press on Pin must not disarm a keyboard hold.
            self._mac_trace_press("press")
            return
        if (e is not None and self._notice and self._notice_text == HEARD_NOTHING
                and self._notice_top() <= self.design(e.y)
                < self._notice_top() + self._notice_height()):
            self._open_home("settings")
            return
        if (e is not None and self._notice and self._notice_text == MIC_BLOCKED
                and self._notice_top() <= self.design(e.y)
                < self._notice_top() + self._notice_height()):
            _open_mac_mic_settings()
            return
        if (e is not None and self._notice_visible()
                and self._notice_top() <= self.design(e.y)
                < self._notice_top() + self._notice_height()):
            self._notice = 0
            self._sync_shell()
            return
        if (self._panel_open and e is not None
                and self.design(getattr(e, "y", self.dev(PILL_H)))
                < self._panel_h()):
            self._panel_click(e)
            return
        self._press_at = time.perf_counter()
        self._press_xy = (getattr(e, "x_root", 0), getattr(e, "y_root", 0))
        # The grab point, from the event's own window-relative coordinates
        # rather than from `winfo_rootx()`. Two reasons, and either alone
        # would decide it: `winfo_*` lags a `geometry` call by a frame (the
        # staleness `_open_box` records), and touching Tk here recurses
        # through `tk.Misc.__getattr__` on a `__new__`-built fixture — the
        # RecursionError this module's class defaults exist to prevent.
        self._drag = (getattr(e, "x", 0), getattr(e, "y", 0))
        self._press_moved = False
        self._press_talking = False
        self._mac_trace_press("press")

    def _on_motion(self, e=None) -> None:
        """A press that travels past the slop drags the window.

        This used to only *record* that the press had moved, which made the
        drag slop work and left the pill nailed to wherever Tk first put it —
        "Drag it anywhere" (Main.dc.html) was the one gesture on the canvas
        with no code behind it.

        The order is `Pill._on_motion`'s (flow/ui.py:2712) and for its reason:
        once capture is open the pointer is irrelevant, because somebody
        talking into a held pill may well move the mouse and moving the window
        out from under them is the gesture betraying them. Before that, motion
        is both the thing that tells a drag from a hold and the drag itself.

        The offset is the grab point inside the window, taken on the press —
        without it the window snaps its own corner to the cursor on the first
        motion event, which is the defect flow/ui.py:2588-2592 records.
        """
        if self._press_at is None or self._press_talking:
            return
        x, y = getattr(e, "x_root", 0), getattr(e, "y_root", 0)
        # The slop is a design length and the travel is a device one, so the
        # threshold is converted rather than compared across units: at 300 % an
        # unconverted 4 px slop is a pixel and a third of real movement, and
        # every hold by a hand that is not perfectly still becomes a drag.
        slop = PILL_DRAG_SLOP * self.k
        if not (abs(x - self._press_xy[0]) > slop
                or abs(y - self._press_xy[1]) > slop):
            return
        self._press_moved = True
        self._saved_row_anchor = None
        self._move_window(x - self._drag[0], y - self._drag[1])

    def _move_window(self, x: int, y: int) -> None:
        """Put the window's top-left at `(x, y)`, clamped to the desktop.

        Its own method because it is the only part of a drag that touches Tk,
        and `_on_motion`'s other job — telling a drag from a hold — has to
        stay callable on a `__new__`-built fixture. Clamped so the pill cannot
        be thrown somewhere only the tray could get it back from; the window
        is the capsule plus whatever the panel and the notice have added, so
        the bound is the drawn size and not `PILL_W`/`PILL_H`.

        **Clamped to every monitor, not to the one it is on.** "Drag it
        anywhere" (Main.dc.html), and `self.work` is one screen: with that as
        the bound the pill stopped dead at the seam, because the pointer had
        crossed to the next monitor and the window was being pinned to the
        edge of this one — which reads as a pill that has snagged on nothing.
        `desktop` is the union `park_spot` already places against, refreshed by
        `_sync_monitor`, and the same sync brings `work` up to date a frame or
        four after the capsule lands on the other side. `None` on a fixture
        with no Win32 to ask, which then clamps to the single screen it has.
        """
        left, top, right, bottom = self.desktop or self.work
        dw, dh = self.dev(self._shell_w), self.dev(self._shell_h)
        nx = max(left, min(x, right - dw))
        ny = max(top, min(y, bottom - dh))
        self._shell_xy = (nx, ny)
        # The capsule moved with the window, so the anchor the band grows from
        # moves too — it sits below whatever panel height is currently drawn.
        self._capsule_y = ny + self.dev(self._capsule_off)
        self.geometry(f"{dw}x{dh}+{nx}+{ny}")
        # No box to re-anchor: the palette holds the keyboard and closes on
        # `FocusOut`, so the press that starts this drag has already
        # dismissed it.

    def _dispatch_split_tap(self, hit):
        if hit == "recording":
            if self._handsfree:
                self._handsfree_off()
            elif self._click_utterance:
                self._talk_end(send=True)
        elif hit.endswith("-menu"):
            self._open_capsule_menu(hit[:-5])
        elif hit == CONVERSE and self._mac_workspace():
            self._open_library("conversation")
        elif hit == "notes":
            self._open_notes()
        elif hit == "pin":
            self._toggle_pin()
        elif hit == "draft":
            self._show_draft()
        elif hit == "noca":
            self._activate_noca_capsule()
        else:
            self._activate_capsule(hit)

    def _take_noca_utterance(self) -> str:
        speculative = (getattr(self, "_noca_speculative_text", "") or "").strip()
        self._noca_speculative_text = ""
        text = getattr(self.session.draft, "text", "") or ""
        before = getattr(self, "_draft_at_hold", "") or ""
        if before and text.startswith(before):
            piece = text[len(before):].strip()
        else:
            piece = text.strip()
        clear = getattr(self.session.draft, "clear", None)
        if callable(clear):
            clear()
        elif hasattr(self.session.draft, "set"):
            self.session.draft.set(before)
        return piece or speculative

    def _finish_noca_continuous_capture(self, *, send: bool, speculative_text: str = "") -> None:
        was_talking = getattr(self, "_press_talking", False)
        self._press_talking = False
        self.armed = False
        self._hold_words = ""
        self._noca_partial_text = ""
        self._noca_partial_since = None
        self._noca_first_heard_at = 0.0
        self._noca_speculative_text = ""
        self._noca_prelaunched_app = ""
        if was_talking:
            from . import sounds

            sounds.capture("stop", self.session.profile)
        if send and getattr(self.session.profile, "voice_id_enabled", False):
            utter = getattr(self.session, "_utter", None)
            if isinstance(utter, list) and utter:
                try:
                    import numpy as np
                    from . import voice_id

                    verifier = getattr(self, "_voice_id", None)
                    if verifier is None:
                        verifier = voice_id.VoiceIdVerifier(
                            enabled=True,
                            threshold=float(getattr(self.session.profile, "voice_id_threshold", voice_id.DEFAULT_THRESHOLD)),
                        )
                        self._voice_id = verifier
                    else:
                        verifier.enabled = True
                        verifier.threshold = max(0.45, min(0.85, float(getattr(self.session.profile, "voice_id_threshold", voice_id.DEFAULT_THRESHOLD))))
                    accepted, score = verifier.should_accept(np.concatenate(utter), manual_hold=False)
                    if not accepted:
                        self._log_noca("voice_id_rejected", score=round(score, 3) if score is not None else None)
                        self.session.pause(finish=False)
                        self._send_pending = False
                        self._ask_pending = False
                        self._send_since = None
                        return
                except Exception:
                    pass
        spec = speculative_text.strip() if send else ""
        if spec:
            self._noca_speculative_text = spec
            self.session.pause(finish=False)
            self._ask_pending = False
            self._send_pending = True
            self._send_since = time.perf_counter()
            self._quicken()
            return
        self.session.pause(finish=send)
        if send:
            self._ask_pending = False
            self._send_pending = True
            self._send_since = time.perf_counter()
            self._quicken()
        else:
            self._send_pending = False
            self._ask_pending = False
            self._send_since = None

    def _uses_native_noca_hud(self) -> bool:
        mac_ws = getattr(self, "_mac_workspace", None)
        return bool(sys.platform == "darwin" and callable(mac_ws) and mac_ws() is True)

    def _log_noca(self, event: str, /, **fields) -> None:
        mgr = self._noca_manager()
        log_fn = getattr(mgr, "log_event", None) if mgr is not None else None
        if callable(log_fn):
            try:
                log_fn(event, **fields)
            except Exception:
                pass

    def _show_noca_error_hud(self, message: str) -> None:
        if not self._uses_native_noca_hud():
            return
        err_text = " ".join(str(message or "Task failed.").split())
        low = err_text.lower()
        if any(k in low for k in ("local model", "permission", "settings", "not installed")):
            self._noca_continuous_active = False
        overlay = self._ensure_noca_overlay()
        if overlay is not None:
            overlay.update_state(
                active=True,
                status="failed",
                summary=err_text[:140],
                summary_is_error=True,
                glow=False,
                pill_frame=self._noca_pill_frame(),
                takeover_enabled=False,
            )

    def _noca_pill_frame(self) -> list[float] | None:
        try:
            x = float(self.winfo_rootx())
            y = float(self.winfo_rooty())
            w = float(self.winfo_width())
            h = float(self.winfo_height())
            if w > 0 and h > 0:
                return [x, y, w, h]
        except Exception:
            pass
        return None

    def _ensure_noca_overlay(self):
        if not self._uses_native_noca_hud():
            return None
        overlay = getattr(self, "_noca_overlay", None)
        if overlay is None:
            from .noca_overlay import NocaOverlayController

            def on_stop() -> None:
                self._schedule_ui(self._handle_noca_overlay_stop)

            def on_steer() -> None:
                self._schedule_ui(self._handle_noca_overlay_steer)

            def on_end_voice() -> None:
                self._schedule_ui(self._handle_noca_overlay_end_voice)

            def on_pause(reason: str) -> None:
                self._schedule_ui(lambda: self._handle_noca_overlay_pause(reason))

            def on_resume() -> None:
                self._schedule_ui(self._handle_noca_overlay_resume)

            def on_takeover(reason: str) -> None:
                self._schedule_ui(lambda: self._handle_noca_overlay_takeover(reason))

            def on_submit(text: str) -> None:
                self._schedule_ui(lambda: self._handle_noca_overlay_submit(text))

            def on_mic_toggle() -> None:
                self._schedule_ui(self._handle_noca_overlay_mic_toggle)

            def on_approve() -> None:
                self._schedule_ui(lambda: self._handle_noca_overlay_approve(approve_all=False))

            def on_approve_all() -> None:
                self._schedule_ui(lambda: self._handle_noca_overlay_approve(approve_all=True))

            def on_deny() -> None:
                self._schedule_ui(self._handle_noca_overlay_deny)

            def on_annotation_clicked(ann_id: str) -> None:
                self._schedule_ui(lambda: self._handle_noca_overlay_annotation_clicked(ann_id))

            def on_event(ev: dict) -> None:
                ev_kind = ev.get("event")
                if ev_kind in ("takeover", "paused"):
                    self._log_noca(
                        "hud_paused" if ev_kind == "paused" else "hud_takeover",
                        reason=ev.get("reason", ""),
                        detail=ev.get("detail", ""),
                        elapsed_ms=ev.get("elapsed_ms", 0),
                    )

            overlay = NocaOverlayController(
                on_stop=on_stop,
                on_steer=on_steer,
                on_end_voice=on_end_voice,
                on_pause=on_pause,
                on_resume=on_resume,
                on_takeover=on_takeover,
                on_submit=on_submit,
                on_mic_toggle=on_mic_toggle,
                on_approve=on_approve,
                on_approve_all=on_approve_all,
                on_deny=on_deny,
                on_annotation_clicked=on_annotation_clicked,
                on_event=on_event,
            )
            self._noca_overlay = overlay
        mgr = self._noca_manager()
        if mgr is not None and getattr(self, "_noca_overlay_bound_mgr", None) is not mgr:
            if callable(getattr(mgr, "set_overlay_callback", None)):
                mgr.set_overlay_callback(overlay.emit_action)
            if callable(getattr(mgr, "set_hud_duck_callback", None)):
                mgr.set_hud_duck_callback(overlay.duck)
            if callable(getattr(mgr, "set_hud_pid_callback", None)):
                mgr.set_hud_pid_callback(lambda: overlay.pid)
            self._noca_overlay_bound_mgr = mgr
        return overlay

    def _schedule_ui(self, fn) -> None:
        after = getattr(self, "after", None)
        if callable(after):
            try:
                after(0, fn)
                return
            except Exception:
                pass
        fn()

    def _hide_noca_overlay(self) -> None:
        overlay = getattr(self, "_noca_overlay", None)
        if overlay is not None:
            overlay.hide()

    def _sync_noca_overlay(self, mgr, task: dict | None) -> None:
        status = (task or {}).get("status") if task else ""
        cont = getattr(self, "_noca_continuous_active", False) is True
        mic_active = bool(getattr(self, "_noca_capture", "") or cont)
        pill_frame = self._noca_pill_frame()
        if task and status in ("planning", "running", "awaiting_input"):
            overlay = self._ensure_noca_overlay()
            if overlay is None:
                return
            overlay.update_state(
                active=True,
                status=str(status),
                query=str(task.get("query") or ""),
                model=str(task.get("model_label") or ""),
                started_epoch_ms=float(task.get("started_epoch_ms") or 0.0),
                used_requests=int(task.get("used_requests") or 0),
                action_label=str(task.get("action_label") or task.get("step_label") or ""),
                steps=task.get("steps") or [],
                glow=True,
                pill_frame=pill_frame,
                takeover_enabled=True,
                takeover_mode="background_ax" if task.get("background_ax") else "full",
                target_window_rect=task.get("target_window_rect"),
                pending_request=task.get("pending_request"),
                mic_active=mic_active,
            )
            return
        if task and status == "paused":
            overlay = self._ensure_noca_overlay()
            if overlay is not None:
                live_words = (getattr(self, "_hold_words", "") or "").strip()
                overlay.update_state(
                    active=True,
                    status="paused",
                    query=str(task.get("query") or ""),
                    model=str(task.get("model_label") or ""),
                    summary=(
                        live_words
                        if live_words
                        else str(task.get("action_label") or 'Paused — click Carry on or say "continue"')
                    ),
                    glow=False,
                    pill_frame=pill_frame,
                    takeover_enabled=False,
                    mic_active=mic_active,
                )
            return
        if cont:
            if task and status == "failed":
                raw_sum = str(task.get("error") or task.get("conclusion") or "Task failed.").strip()
                err_low = raw_sum.lower()
                is_fatal = any(k in err_low for k in ("local model", "permission", "settings", "not installed"))
                if is_fatal:
                    self._noca_continuous_active = False
                    overlay = self._ensure_noca_overlay()
                    if overlay is not None:
                        overlay.update_state(
                            active=True,
                            status="failed",
                            summary=" ".join(raw_sum.split())[:220],
                            summary_is_error=True,
                            glow=False,
                            pill_frame=pill_frame,
                            takeover_enabled=False,
                            mic_active=False,
                        )
                    return
                overlay = self._ensure_noca_overlay()
                if overlay is None:
                    return
                live_words = (getattr(self, "_hold_words", "") or "").strip()
                overlay.update_state(
                    active=True,
                    status="listening",
                    query=live_words,
                    summary=" ".join(raw_sum.split())[:180],
                    summary_is_error=True,
                    glow=False,
                    pill_frame=pill_frame,
                    takeover_enabled=False,
                    mic_active=mic_active,
                )
                return
            overlay = self._ensure_noca_overlay()
            if overlay is None:
                return
            last_summary = ""
            if task and status == "succeeded":
                raw_sum = str(task.get("conclusion") or "").strip()
                last_summary = " ".join(raw_sum.split())[:320] if raw_sum else ""
            live_words = (getattr(self, "_hold_words", "") or "").strip()
            overlay.update_state(
                active=True,
                status="listening",
                query=live_words,
                summary=last_summary,
                summary_is_error=False,
                glow=False,
                pill_frame=pill_frame,
                takeover_enabled=False,
                mic_active=mic_active,
            )
            return
        if task and status == "failed":
            overlay = self._ensure_noca_overlay()
            if overlay is not None:
                raw_sum = str(task.get("error") or task.get("conclusion") or "Task failed.").strip()
                overlay.update_state(
                    active=True,
                    status="failed",
                    summary=" ".join(raw_sum.split())[:220],
                    summary_is_error=True,
                    glow=False,
                    pill_frame=pill_frame,
                    takeover_enabled=False,
                    mic_active=False,
                )
            return
        if task and status == "succeeded":
            overlay = self._ensure_noca_overlay()
            if overlay is not None:
                raw_sum = str(task.get("conclusion") or "Completed.").strip()
                overlay.update_state(
                    active=True,
                    status="done",
                    summary=" ".join(raw_sum.split())[:320],
                    glow=False,
                    pill_frame=pill_frame,
                    takeover_enabled=False,
                    mic_active=False,
                )
            return
        self._hide_noca_overlay()

    def _handle_noca_overlay_stop(self) -> None:
        self._log_noca("hud_stop")
        self._stop_noca_continuous("NOCA stopped")
        mgr = self._noca_manager()
        if mgr is not None:
            mgr.stop_task()
        self._hide_noca_overlay()
        self._sync_noca_card(force=False)

    def _handle_noca_overlay_steer(self) -> None:
        self._log_noca("hud_steer")
        mgr = self._noca_manager()
        if mgr is None:
            return
        self._start_noca_capture(kind="steer", continuous=bool(getattr(mgr, "continuous", False)))
        if getattr(self, "_noca_capture", "") and self._strip_is_free():
            self._say("Speak how to redirect the task…")

    def _handle_noca_overlay_end_voice(self) -> None:
        self._log_noca("hud_end_voice")
        self._stop_noca_continuous("NOCA voice ended")
        self._hide_noca_overlay()
        self._sync_noca_card(force=False)

    def _handle_noca_overlay_pause(self, reason: str) -> None:
        self._log_noca("hud_pause_action", reason=reason)
        mgr = self._noca_manager()
        if mgr is not None and callable(getattr(mgr, "pause_task", None)):
            mgr.pause_task(reason=reason)
        self._noca_continuous_handled = ""
        if callable(getattr(self, "_sync_noca_overlay", None)) and mgr is not None:
            snap = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
            self._sync_noca_overlay(mgr, snap.get("task") if isinstance(snap, dict) else None)
        if callable(getattr(self, "_say", None)):
            self._say('Paused — click Resume or say "continue"')
        if callable(getattr(self, "_sync_noca_card", None)):
            self._sync_noca_card(force=False)

    def _handle_noca_overlay_resume(self) -> None:
        self._log_noca("hud_resume_action")
        mgr = self._noca_manager()
        if mgr is None or not callable(getattr(mgr, "resume_paused_task", None)):
            return
        try:
            mgr.resume_paused_task()
            if callable(getattr(self, "_say", None)):
                self._say("Resuming NOCA task…")
            if callable(getattr(self, "_sync_noca_overlay", None)):
                snap = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
                self._sync_noca_overlay(mgr, snap.get("task") if isinstance(snap, dict) else None)
        except Exception as exc:
            if callable(getattr(self, "_show_noca_error_hud", None)):
                self._show_noca_error_hud(str(exc))
        if callable(getattr(self, "_sync_noca_card", None)):
            self._sync_noca_card(force=False)

    def _handle_noca_overlay_takeover(self, reason: str) -> None:
        self._stop_noca_continuous()
        mgr = self._noca_manager()
        if mgr is not None:
            if callable(getattr(mgr, "on_takeover", None)):
                try:
                    mgr.on_takeover(in_target_app=(reason != "escape"))
                except Exception:
                    pass
            mgr.stop_task()
        self._hide_noca_overlay()
        label = "Took over (Esc) — NOCA stopped" if reason == "escape" else "Took over — NOCA stopped"
        self._say(label)
        self._sync_noca_card(force=False)

    def _handle_noca_overlay_annotation_clicked(self, ann_id: str) -> None:
        self._log_noca("hud_annotation_clicked", annotation_id=ann_id)
        mgr = self._noca_manager()
        if mgr is not None and callable(getattr(mgr, "handle_annotation_clicked", None)):
            try:
                mgr.handle_annotation_clicked(ann_id)
            except Exception:
                pass

    def _handle_noca_overlay_submit(self, text: str) -> None:
        clean = str(text or "").strip()
        if not clean:
            return
        self._log_noca("hud_submit", text=clean)
        mgr = self._noca_manager()
        if mgr is None:
            return
        snap = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
        task = (snap.get("task") or {}) if isinstance(snap, dict) else {}
        status = str(task.get("status") or "")
        req = task.get("pending_request") or {}
        req_id = str(req.get("id") or "")
        try:
            if status in ("planning", "running") and callable(getattr(mgr, "replan_task", None)):
                mgr.replan_task(clean)
            elif status == "awaiting_input" and req_id:
                if req.get("kind") == "question":
                    mgr.answer(req_id, clean)
                else:
                    from . import noca as noca_mod
                    dec = noca_mod.parse_voice_decision(clean)
                    if dec == "approve_all":
                        mgr.approve(req_id, approve_all=True)
                    elif dec == "approve":
                        mgr.approve(req_id, approve_all=False)
                    elif dec == "deny":
                        mgr.deny(req_id)
                    elif dec == "stop":
                        mgr.stop_task()
                    else:
                        mgr.replan_task(clean)
            elif status == "paused" and callable(getattr(mgr, "resume_paused_task", None)):
                mgr.resume_paused_task(clean)
            else:
                mgr.start_task(clean, include_context=True)
        except Exception as exc:
            if callable(getattr(self, "_show_noca_error_hud", None)):
                self._show_noca_error_hud(str(exc))
            return
        if callable(getattr(self, "_sync_noca_overlay", None)):
            snap_after = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
            self._sync_noca_overlay(mgr, snap_after.get("task") if isinstance(snap_after, dict) else None)
        if callable(getattr(self, "_sync_noca_card", None)):
            self._sync_noca_card(force=False)

    def _handle_noca_overlay_mic_toggle(self) -> None:
        self._log_noca("hud_mic_toggle")
        if getattr(self, "_noca_continuous_active", False) or getattr(self, "_noca_capture", ""):
            self._stop_noca_continuous("NOCA voice paused")
            return
        if callable(getattr(self, "_activate_noca_capsule", None)):
            self._activate_noca_capsule()

    def _handle_noca_overlay_approve(self, *, approve_all: bool = False) -> None:
        self._log_noca("hud_approve", approve_all=approve_all)
        mgr = self._noca_manager()
        if mgr is None:
            return
        snap = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
        req = ((snap.get("task") or {}).get("pending_request") or {}) if isinstance(snap, dict) else {}
        req_id = str(req.get("id") or "")
        if req_id:
            mgr.approve(req_id, approve_all=approve_all)
        if callable(getattr(self, "_sync_noca_overlay", None)):
            snap_after = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
            self._sync_noca_overlay(mgr, snap_after.get("task") if isinstance(snap_after, dict) else None)
        if callable(getattr(self, "_sync_noca_card", None)):
            self._sync_noca_card(force=False)

    def _handle_noca_overlay_deny(self) -> None:
        self._log_noca("hud_deny")
        mgr = self._noca_manager()
        if mgr is None:
            return
        snap = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
        req = ((snap.get("task") or {}).get("pending_request") or {}) if isinstance(snap, dict) else {}
        req_id = str(req.get("id") or "")
        if req_id:
            mgr.deny(req_id)
        if callable(getattr(self, "_sync_noca_overlay", None)):
            snap_after = mgr.snapshot() if callable(getattr(mgr, "snapshot", None)) else {}
            self._sync_noca_overlay(mgr, snap_after.get("task") if isinstance(snap_after, dict) else None)
        if callable(getattr(self, "_sync_noca_card", None)):
            self._sync_noca_card(force=False)

    def _stop_noca_continuous(self, message: str = "") -> None:
        self._noca_continuous_active = False
        self._noca_continuous_handled = ""
        self._noca_draft_changed_at = None
        self._noca_partial_text = ""
        self._noca_partial_since = None
        self._noca_first_heard_at = 0.0
        self._noca_speculative_text = ""
        self._noca_prelaunched_app = ""
        self._noca_approval_retries = 0
        self._noca_rearm_after = 0.0
        was_noca_capture = bool(getattr(self, "_noca_capture", ""))
        was_cont = bool(getattr(self, "_noca_continuous_capture", False))
        self._noca_continuous_capture = False
        session = getattr(self, "session", None)
        if session is not None and hasattr(session, "barge_in"):
            session.barge_in = False
        speaker = getattr(session, "speaker", None)
        disable_ref = getattr(speaker, "disable_playback_ref", None)
        if callable(disable_ref):
            try:
                disable_ref()
            except Exception:
                pass
        if speaker is not None and callable(getattr(speaker, "stop", None)):
            try:
                speaker.stop()
            except Exception:
                pass
        mic_active = (
            was_noca_capture
            or bool(getattr(self, "armed", False))
            or bool(getattr(self, "_press_talking", False))
            or bool(getattr(self, "_click_utterance", False))
            or bool(getattr(session, "capturing", False))
            or bool(getattr(session, "_mic_lingering", False))
        )
        if mic_active:
            self._noca_capture = ""
            self._noca_reply_request_id = ""
            self._hold_words = ""
            if callable(getattr(self, "_take_noca_utterance", None)):
                self._take_noca_utterance()
            if was_cont or not was_noca_capture:
                if callable(getattr(self, "_finish_noca_continuous_capture", None)):
                    self._finish_noca_continuous_capture(send=False)
                else:
                    self._press_talking = False
                    self.armed = False
                    if session is not None and callable(getattr(session, "pause", None)):
                        session.pause(finish=False)
                self._click_utterance = False
            elif getattr(self, "_press_talking", False):
                self._talk_end(send=False)
            if callable(getattr(self, "_restore_click_mode", None)):
                self._restore_click_mode()
        mgr = self._noca_manager()
        if mgr is not None and callable(getattr(mgr, "clear_recent_turns", None)):
            mgr.clear_recent_turns()
        snap = mgr.snapshot() if mgr is not None and callable(getattr(mgr, "snapshot", None)) else {}
        if not (isinstance(snap, dict) and snap.get("busy") is True):
            hide_hud = getattr(self, "_hide_noca_overlay", None)
            if callable(hide_hud):
                hide_hud()
        if message:
            log_noca = getattr(self, "_log_noca", None)
            if callable(log_noca):
                log_noca("voice_stop", reason=message)
            self._say(message)
        if callable(getattr(self, "_draw", None)):
            self._draw()

    def _speak_noca_event(self, mgr, task: dict | None) -> None:
        if not task or not getattr(mgr, "talkback", False):
            return
        speaker = getattr(getattr(self, "session", None), "speaker", None)
        if speaker is None or not callable(getattr(mgr, "mark_spoken", None)):
            return
        from . import noca as noca_mod
        task_id = str(task.get("task_id") or "")
        status = task.get("status")
        req = task.get("pending_request") or {}
        key = ""
        spoken_text = ""
        if status == "running":
            step_id = str(task.get("current_step_id") or "").strip()
            step_speech = str(task.get("step_speech") or "").strip()
            if task_id and step_id and step_speech:
                key = f"{task_id}:step:{step_id}"
                spoken_text = noca_mod.format_spoken_feedback("step", step_speech)
            else:
                return
        elif status == "awaiting_input" and req:
            req_id = str(req.get("id") or "")
            key = f"{task_id}:req:{req_id}" if task_id and req_id else ""
            if req.get("kind") == "question":
                spoken_text = noca_mod.format_spoken_feedback(
                    "question", str(req.get("question") or req.get("detail") or "")
                )
            else:
                title = str(req.get("title") or "Approval needed").strip().rstrip(".")
                if getattr(self, "_noca_continuous_active", False):
                    spoken_text = f"{title}. Say approve, approve all, deny, or stop."
                else:
                    spoken_text = f"{title}."
        elif status == "succeeded":
            key = f"{task_id}:succeeded" if task_id else ""
            spoken_text = noca_mod.format_spoken_feedback("result", str(task.get("conclusion") or ""))
        elif status == "failed":
            key = f"{task_id}:failed" if task_id else ""
            spoken_text = noca_mod.format_spoken_feedback(
                "failure", str(task.get("error") or task.get("conclusion") or "Task failed.")
            )
        else:
            return
        if key and spoken_text and mgr.mark_spoken(key):
            if getattr(self, "_noca_capture", "") and getattr(self, "_noca_continuous_capture", False):
                self._noca_capture = ""
                self._noca_reply_request_id = ""
                self._noca_continuous_capture = False
                self._finish_noca_continuous_capture(send=False)
                self._click_utterance = False
            if getattr(self, "_noca_continuous_active", False):
                enable_ref = getattr(speaker, "enable_playback_ref", None)
                if callable(enable_ref):
                    try:
                        enable_ref()
                    except Exception:
                        pass
            self._noca_last_spoken = spoken_text
            self._noca_was_speaking = True
            started_now = time.monotonic()
            self._noca_speak_started_at = started_now
            self._noca_speak_ended_at = 0.0
            big_nums = len(re.findall(r"\d[\d,]{3,}", spoken_text))
            self._noca_speak_min_end_at = started_now + max(
                2.5, len(spoken_text) / 9.0 + 1.4 * big_nums
            )
            tracker = getattr(self, "_noca_echo_tracker", None)
            if tracker is None:
                tracker = noca_mod.TranscriptEchoTracker()
                self._noca_echo_tracker = tracker
            tracker.note(spoken_text, started_now)
            recent = list(getattr(self, "_noca_recent_spoken", ()) or ())
            recent.append((spoken_text, started_now, 0.0))
            self._noca_recent_spoken = tuple(recent[-3:])
            speaker.say(spoken_text)

    def _start_noca_capture(
        self,
        *,
        kind: str = "task",
        request_id: str = "",
        continuous: bool = False,
    ) -> None:
        if self._handsfree or self._press_talking or self._click_utterance:
            self._say("Finish the current recording first")
            return
        if self._capture_blocked():
            return
        self._click_return_mode = self.session.mode
        if self.session.mode != DICTATE:
            self.session.toggle_mode(to=DICTATE)
        self._draft_at_hold = getattr(self.session.draft, "text", "") or ""
        self._draft_rev_at_hold = getattr(self.session.draft, "revision", None)
        self._noca_capture = kind
        self._noca_reply_request_id = request_id
        self._noca_continuous_capture = bool(continuous)
        self._noca_listen_since = time.monotonic()
        self._noca_draft_changed_at = None
        self._noca_last_draft_rev = self._draft_rev_at_hold
        self._noca_partial_text = ""
        self._noca_partial_since = None
        self._noca_first_heard_at = 0.0
        self._noca_speculative_text = ""
        self._noca_prelaunched_app = ""
        if continuous:
            session = getattr(self, "session", None)
            if session is not None:
                if hasattr(session, "barge_in"):
                    session.barge_in = True
                speaker = getattr(session, "speaker", None)
                enable_ref = getattr(speaker, "enable_playback_ref", None)
                if callable(enable_ref):
                    try:
                        enable_ref()
                    except Exception:
                        pass
            self._smart_turn_key = int(getattr(self, "_smart_turn_key", 0)) + 1
            if getattr(self, "_smart_turn", None) is None:
                try:
                    from .smart_turn import SmartTurnMonitor
                    self._smart_turn = SmartTurnMonitor()
                except Exception:
                    self._smart_turn = None
            gate = getattr(self.session, "gate", None)
            if gate is not None and callable(getattr(gate, "reset", None)):
                gate.reset()
            mic = getattr(self.session, "mic", None)
            if mic is not None and callable(getattr(mic, "drain", None)):
                mic.drain()
            try:
                started = self.session.start()
            except Exception:
                self._flash = FLASH_FRAMES
                self._mic_gone = True
                self._noca_capture = ""
                self._noca_reply_request_id = ""
                self._noca_continuous_capture = False
                self._restore_click_mode()
                return
            if started is False:
                self._noca_capture = ""
                self._noca_reply_request_id = ""
                self._noca_continuous_capture = False
                self._restore_click_mode()
                return
            self._mic_gone = False
            self.armed = True
            self._press_talking = True
            self._click_utterance = True
            self._hold_words = ""
            self._send_pending = False
            self._ask_pending = False
            self._send_since = None
            from . import sounds

            sounds.capture("start", self.session.profile)
            if self._panel_mode != NOCA_TASK:
                self._close_panel()
            return
        self._talk_start()
        self._click_utterance = True
        if not (self._press_talking or self._handsfree):
            self._noca_capture = ""
            self._noca_reply_request_id = ""
            self._noca_continuous_capture = False
            self._restore_click_mode()

    def _activate_noca_capsule(self) -> None:
        if self._noca_capture:
            if getattr(self, "_noca_continuous_capture", False):
                if (not self._draft_changed_since_hold()
                        and not (getattr(self, "_hold_words", "") or "").strip()
                        and not getattr(self.session, "busy", False)):
                    self._stop_noca_continuous("NOCA voice ended")
                    return
                self._finish_noca_continuous_capture(send=True)
                return
            if self._press_talking:
                self._talk_end(send=True)
            return
        mgr = self._noca_manager()
        if mgr is None or not mgr.enabled:
            return
        snap = mgr.snapshot()
        task = snap.get("task")
        if task and task.get("status") in ("planning", "running"):
            self._noca_notice = ""
            if self._uses_native_noca_hud():
                self._handle_noca_overlay_steer()
            else:
                self._sync_noca_card(force=True)
            return
        if task and task.get("status") == "awaiting_input":
            self._noca_notice = ""
            self._sync_noca_card(force=True)
            return
        if not snap.get("installed"):
            self._noca_notice = f"Install NOCA {snap.get('version', 'v0.0.2')} in Settings → Agents & Models."
            self._sync_noca_card(force=True)
            return
        if snap.get("model") is None:
            mgr.refresh_async()
        self._noca_notice = ""
        if getattr(mgr, "continuous", False):
            self._noca_continuous_active = True
            self._noca_continuous_handled = ""
            self._noca_approval_retries = 0
            if callable(getattr(mgr, "clear_recent_turns", None)):
                mgr.clear_recent_turns()
            self._start_noca_capture(kind="task", continuous=True)
            self._log_noca("voice_start", mode="continuous")
            if self._noca_capture:
                self._sync_noca_overlay(mgr, snap.get("task"))
                if not self._uses_native_noca_hud() and self._strip_is_free():
                    self._say("NOCA voice on - speak a task, pause to send")
        else:
            self._start_noca_capture(kind="task", continuous=False)
            self._log_noca("voice_start", mode="single")

    def _noca_card_actions(self) -> list[tuple[str, str, bool]]:
        mgr = self._noca_manager()
        if self._noca_notice or mgr is None:
            return [("Dismiss", "noca_done", False), ("Open Settings", "noca_settings", True)]
        snap = mgr.snapshot()
        task = snap.get("task") or {}
        status = task.get("status")
        cont = bool(getattr(self, "_noca_continuous_active", False))
        if status in ("planning", "running"):
            if cont:
                return [
                    ("End voice", "noca_end_voice", False),
                    ("Stop", "noca_stop", False),
                    ("Steer", "noca_steer", True),
                ]
            return [("Stop", "noca_stop", False), ("Steer", "noca_steer", True)]
        if status == "awaiting_input":
            req = task.get("pending_request") or {}
            if req.get("kind") == "question":
                if cont:
                    return [
                        ("End voice", "noca_end_voice", False),
                        ("Stop", "noca_stop", False),
                        ("Speak reply", "noca_reply", True),
                    ]
                return [("Stop", "noca_stop", False), ("Speak reply", "noca_reply", True)]
            return [
                ("Stop", "noca_stop", False),
                ("Deny", "noca_deny", False),
                ("Approve all", "noca_approve_all", False),
                ("Approve", "noca_approve", True),
            ]
        if status == "failed":
            err = str(task.get("error") or task.get("conclusion") or "").lower()
            if "local model" in err or "permission" in err or "settings" in err:
                return [("Dismiss", "noca_done", False), ("Open Settings", "noca_settings", True)]
        if cont:
            return [("End voice", "noca_end_voice", False), ("Done", "noca_done", True)]
        return [("Done", "noca_done", True)]

    def _sync_noca_card(self, *, force: bool = False) -> None:
        mgr = self._noca_manager()
        if mgr is None:
            return
        snap = mgr.snapshot()
        self._noca_revision = snap.get("revision", -1)
        if self._noca_notice:
            self._panel_mode = NOCA_TASK
            self._card_title = "Computer use (NOCA)"
            self._panel_heard = ""
            self._panel_result = self._noca_notice
            self._panel_open = True
            self._sync_shell()
            self._draw()
            return
        task = snap.get("task")
        if not task:
            if force and self._panel_mode == NOCA_TASK:
                self._close_panel()
            return
        status = task.get("status")
        req = task.get("pending_request") or {}
        if status == "awaiting_input" and req:
            self._card_title = req.get("title") or "Approval needed"
            self._panel_heard = task.get("query") or ""
            self._panel_result = req.get("detail") or req.get("question") or ""
            self._speak_noca_event(mgr, task)
        elif status == "succeeded":
            self._card_title = "Task done"
            self._panel_heard = task.get("query") or ""
            self._panel_result = task.get("conclusion") or "Completed."
            self._speak_noca_event(mgr, task)
        elif status == "failed":
            self._card_title = "Task failed"
            self._panel_heard = task.get("query") or ""
            self._panel_result = task.get("error") or task.get("conclusion") or "Task failed."
            self._speak_noca_event(mgr, task)
        elif status == "stopped":
            self._card_title = "Task stopped"
            self._panel_heard = task.get("query") or ""
            self._panel_result = "Stopped before finishing."
        else:
            model_label = str(task.get("model_label") or "").strip()
            self._card_title = f"Computer · {model_label}" if model_label else "Computer task"
            self._panel_heard = task.get("query") or ""
            auto = " · Auto-approve on" if task.get("auto_approve_run") else ""
            step_label = task.get("step_label") or "Working…"
            started_at = task.get("started_at")
            elapsed_str = ""
            if isinstance(started_at, (int, float)):
                elapsed = max(0, int(time.monotonic() - started_at))
                if elapsed >= 2 and f"{elapsed}s" not in step_label:
                    elapsed_str = f" · {elapsed}s"
            self._panel_result = f"{step_label}{elapsed_str}{auto}"
        uses_hud = callable(getattr(self, "_uses_native_noca_hud", None)) and self._uses_native_noca_hud()
        if uses_hud:
            err_low = str(task.get("error") or task.get("conclusion") or "").lower()
            needs_setup_card = status == "failed" and any(
                k in err_low for k in ("local model", "permission", "settings")
            )
            if not needs_setup_card:
                if self._panel_mode == NOCA_TASK:
                    self._close_panel()
                self._draw()
                return
        if force or self._panel_mode == NOCA_TASK or status == "awaiting_input":
            self._panel_mode = NOCA_TASK
            self._panel_open = True
            self._sync_shell()
            self._draw()

    def _pump_noca_continuous(self) -> None:
        now = time.monotonic()
        speaking = bool(getattr(getattr(self, "session", None), "speaking", False))
        speak_min_end = float(vars(self).get("_noca_speak_min_end_at", 0.0) or 0.0)
        if speaking or (speak_min_end > 0.0 and now < speak_min_end):
            self._noca_was_speaking = True
        elif getattr(self, "_noca_was_speaking", False):
            self._noca_was_speaking = False
            self._noca_speak_ended_at = now
            recent = list(getattr(self, "_noca_recent_spoken", ()) or ())
            if recent and recent[-1][2] == 0.0:
                recent[-1] = (recent[-1][0], recent[-1][1], now)
                self._noca_recent_spoken = tuple(recent)

        if getattr(self, "_noca_capture", "") and getattr(self, "_noca_continuous_capture", False):
            if not getattr(self, "_press_talking", False) or getattr(self, "_send_pending", False):
                return
            session = getattr(self, "session", None)
            draft = getattr(session, "draft", None)
            rev = getattr(draft, "revision", None)
            text = getattr(draft, "text", "") or ""
            before = getattr(self, "_draft_at_hold", "") or ""
            piece = text[len(before):].strip() if (before and text.startswith(before)) else text.strip()
            live = (getattr(self, "_hold_words", "") or "").strip()
            if (live or piece) and getattr(self, "_noca_first_heard_at", 0.0) <= 0.0:
                self._noca_first_heard_at = now
            if rev != getattr(self, "_noca_last_draft_rev", None):
                self._noca_last_draft_rev = rev
                self._noca_listen_since = now
                if piece:
                    self._noca_draft_changed_at = now
            still_speaking = (
                bool(getattr(session, "busy", False))
                or bool(getattr(getattr(session, "gate", None), "speaking", False))
                or bool(getattr(getattr(session, "worker", None), "results_waiting", False))
            )
            from . import turn_policy
            draft_changed_at = getattr(self, "_noca_draft_changed_at", None)
            qb = getattr(getattr(session, "gate", None), "quiet_blocks", 0)
            quiet_ok = isinstance(qb, int) and qb >= NOCA_SPECULATIVE_STOP_QUIET_BLOCKS
            turn_prob = None
            st_mon = getattr(self, "_smart_turn", None)
            st_key = int(getattr(self, "_smart_turn_key", 0))
            if st_mon is not None and getattr(st_mon, "available", False):
                if quiet_ok:
                    utter = getattr(session, "_utter", None)
                    if isinstance(utter, list) and utter:
                        try:
                            import numpy as np
                            st_mon.submit(st_key, np.concatenate(utter))
                        except Exception:
                            pass
                try:
                    turn_prob = st_mon.latest(st_key)
                except Exception:
                    turn_prob = None
            # Path 1: fast SpeechGate end-of-speech — hold for unfinished/carrier/low-turn-prob utterances.
            if piece and not still_speaking:
                need_hold = (
                    turn_policy.is_unfinished_sentence(piece)
                    or turn_policy.is_carrier_command(piece)
                    or (turn_prob is not None and turn_prob <= 0.25)
                )
                if (
                    need_hold
                    and draft_changed_at is not None
                    and (now - draft_changed_at) < turn_policy.fused_settle_sec(
                        piece, turn_prob=turn_prob, base_sec=NOCA_PARTIAL_STABLE_SEC
                    )
                ):
                    return
                self._finish_noca_continuous_capture(send=True)
                return
            # Path 2: partial-stability fallback — auto-commit even if room/fan noise keeps gate open.
            from . import noca as noca_mod
            norm_live = noca_mod._normalize_voice_phrase(live)
            if norm_live != getattr(self, "_noca_partial_text", ""):
                self._noca_partial_text = norm_live
                self._noca_partial_since = now if norm_live else None
                self._noca_listen_since = now
                mgr_live = self._noca_manager()
                snap_live = (
                    mgr_live.snapshot()
                    if (mgr_live is not None and callable(getattr(mgr_live, "snapshot", None)))
                    else {}
                )
                if not isinstance(snap_live, dict):
                    snap_live = {}
                still_tts_now = speaking or (speak_min_end > 0.0 and now < speak_min_end)
                if (
                    getattr(self, "_noca_capture", "") == "task"
                    and sys.platform == "darwin"
                    and live
                    and not still_tts_now
                    and mgr_live is not None
                    and bool(getattr(mgr_live, "auto_approve", False))
                    and str(getattr(mgr_live, "execution_mode", "act") or "act") == "act"
                    and not bool(snap_live.get("locked_window"))
                ):
                    pre_app = turn_policy.match_prelaunch_app(live)
                    if pre_app and not str(pre_app).startswith("-") and pre_app != getattr(self, "_noca_prelaunched_app", ""):
                        from . import privacy_shield
                        shield_blocked = privacy_shield.check_target(
                            app=pre_app,
                            enabled=bool(getattr(mgr_live, "privacy_shield", True)),
                            extra_apps=getattr(mgr_live, "privacy_shield_apps", ()) or (),
                        ).blocked
                        if not shield_blocked:
                            self._noca_prelaunched_app = pre_app
                            log_noca = getattr(self, "_log_noca", None)
                            if callable(log_noca):
                                log_noca("voice_prelaunch", app=pre_app, partial=live)
                            def _prelaunch(app_name: str = pre_app) -> None:
                                try:
                                    import subprocess
                                    subprocess.run(["/usr/bin/open", "-a", app_name], capture_output=True, timeout=10, check=False)
                                except Exception:
                                    pass
                            threading.Thread(target=_prelaunch, daemon=True, name=f"noca-prelaunch-{pre_app}").start()
                if getattr(self, "_noca_continuous_active", False) is True and callable(
                    getattr(self, "_sync_noca_overlay", None)
                ):
                    if mgr_live is not None:
                        self._sync_noca_overlay(mgr_live, snap_live.get("task"))
            partial_since = getattr(self, "_noca_partial_since", None)
            if norm_live and noca_mod.parse_voice_decision(norm_live) == "stop" and quiet_ok:
                self._finish_noca_continuous_capture(send=True, speculative_text=live)
                return
            # Dual-speed speculative commit: complete zero-LLM instant commands fire in ~260ms.
            if (
                getattr(self, "_noca_capture", "") == "task"
                and norm_live
                and partial_since is not None
                and isinstance(qb, int)
                and qb >= NOCA_INSTANT_QUIET_BLOCKS
                and (now - partial_since) >= NOCA_INSTANT_STABLE_SEC
                and turn_policy.is_fast_instant_utterance(live)
            ):
                if piece:
                    self._finish_noca_continuous_capture(send=True)
                else:
                    self._finish_noca_continuous_capture(send=True, speculative_text=live)
                return
            live_settle = turn_policy.fused_settle_sec(live, turn_prob=turn_prob, base_sec=NOCA_PARTIAL_STABLE_SEC)
            if (norm_live and partial_since is not None
                    and (now - partial_since) >= live_settle):
                if piece:
                    self._finish_noca_continuous_capture(send=True)
                else:
                    self._finish_noca_continuous_capture(send=True, speculative_text=live)
                return
            # Path 3: draft-stability fallback — commit if a final draft settled while room noise keeps the gate open.
            draft_settle = turn_policy.fused_settle_sec(piece, turn_prob=turn_prob, base_sec=NOCA_PARTIAL_STABLE_SEC)
            if (piece and draft_changed_at is not None
                    and (now - draft_changed_at) >= draft_settle):
                self._finish_noca_continuous_capture(send=True)
                return
            if (not piece and not live
                    and (now - getattr(self, "_noca_listen_since", 0.0)) >= NOCA_CONTINUOUS_IDLE_SEC):
                self._stop_noca_continuous("NOCA voice off - one minute of silence")
                return
            return

        if not getattr(self, "_noca_continuous_active", False):
            return
        if (getattr(self, "_noca_capture", "")
                or getattr(self, "_press_talking", False)
                or getattr(self, "_handsfree", False)
                or getattr(self, "_click_utterance", False)
                or getattr(self, "_send_pending", False)):
            return
        speak_ended_at = getattr(self, "_noca_speak_ended_at", 0.0)
        rearm_after = getattr(self, "_noca_rearm_after", 0.0)
        speaker = getattr(getattr(self, "session", None), "speaker", None)
        barge_ready = bool(getattr(speaker, "playback_ref", None) is not None)
        last_spoken_words = len((getattr(self, "_noca_last_spoken", "") or "").split())
        short_tts_speaking = speaking and 0 < last_spoken_words <= 7
        in_speak_tail = (not speaking) and speak_ended_at > 0.0 and (now - speak_ended_at) < NOCA_SPEAK_TAIL_SEC
        if rearm_after > 0.0 and now < rearm_after:
            return
        if short_tts_speaking or in_speak_tail or (not barge_ready and speaking):
            return
        mgr = self._noca_manager()
        if mgr is None or not mgr.enabled or not getattr(mgr, "installed", False):
            self._stop_noca_continuous()
            return
        snap = mgr.snapshot()
        task = snap.get("task") or {}
        task_id = str(task.get("task_id") or "")
        status = task.get("status")
        if status in ("planning", "running"):
            return
        if status == "stopped":
            self._stop_noca_continuous()
            return
        if status == "awaiting_input":
            req = task.get("pending_request") or {}
            req_id = str(req.get("id") or "")
            if not req_id:
                return
            kind = "reply" if req.get("kind") == "question" else "approval"
            if kind == "approval":
                tts_playing_or_tail = (
                    speaking
                    or (speak_min_end > 0.0 and now < speak_min_end)
                    or in_speak_tail
                    or bool(getattr(self, "_noca_was_speaking", False))
                )
                if tts_playing_or_tail:
                    return
            key = f"{task_id}:req:{req_id}"
            if getattr(self, "_noca_continuous_handled", "") == key:
                return
            self._noca_continuous_handled = key
            self._start_noca_capture(kind=kind, request_id=req_id, continuous=True)
            return
        if status in ("succeeded", "failed", "paused") and task_id:
            key = f"{task_id}:{status}"
            if getattr(self, "_noca_continuous_handled", "") == key:
                return
            self._noca_continuous_handled = key
            self._noca_approval_retries = 0
            self._start_noca_capture(kind="task", continuous=True)

    def _pump_noca(self) -> None:
        mgr = self._noca_manager()
        if mgr is None or not mgr.enabled:
            if getattr(self, "_noca_continuous_active", False):
                self._stop_noca_continuous()
            self._hide_noca_overlay()
            return
        snap = mgr.snapshot()
        rev = snap.get("revision", -1)
        if rev != self._noca_revision:
            task = snap.get("task")
            self._sync_noca_overlay(mgr, task)
            self._speak_noca_event(mgr, task)
            should_open = bool(task and task.get("status") == "awaiting_input")
            if self._panel_mode == NOCA_TASK or should_open:
                self._sync_noca_card(force=should_open)
            else:
                self._noca_revision = rev
                self._draw()
        self._pump_noca_continuous()

    def _on_release(self, e=None) -> None:
        """The button coming up: a hold ends the talk, anything else is a tap.

        The tap does not re-check the clock. In real time the 30 ms frame has
        fired ten times inside `PILL_HOLD_SEC`, so a genuine hold is already
        `_press_talking` before any release can arrive — the pump is the
        decision, this is the dispatch. A drag is neither, and does nothing.
        """
        if self._split_press:
            hit, self._split_press = self._split_press, ""
            moved = self._press_moved
            held = time.perf_counter() - self._press_at if self._press_at is not None else 0.0
            self._mac_trace_press("release", held)
            self._press_at = None
            self._press_moved = False
            if moved:
                return
            self._dispatch_split_tap(hit)
            return
        if self._press_at is None:
            return
        self._mac_trace_press("release", time.perf_counter() - self._press_at)
        talking = self._press_talking
        moved = self._press_moved
        self._press_at = None
        self._press_moved = False
        if talking and getattr(self, "_noca_capture", "") and getattr(self, "_noca_continuous_capture", False):
            self._activate_noca_capsule()
            return
        if talking:
            self._talk_end(send=True)
        elif not moved:
            self._tap()

    def _tap(self) -> None:
        """A tap on the pill, which is not the mode key (decisions.md 2026-11-22).

        It cycled Type, Refine, Ask - so a click that missed the pin, or was meant to
        start a drag, left the next dictation going to a cloud CLI instead of onto the
        page, with a change of hue as the only sign. With keys to hold there is nothing
        a tap needs to do in the Mac workspace. Without them - Lite, or
        `--no-hotkeys` - the pill is the only way to choose, and a tap still cycles.
        The mode key and the menu choose a mode on purpose and are unchanged.
        """
        if getattr(self, "_noca_capture", "") and getattr(self, "_noca_continuous_capture", False):
            self._activate_noca_capsule()
            return
        if self._click_utterance:
            self._talk_end(send=True)
            return
        waiting = self._jobs_waiting()
        if waiting:
            # A job that needs you comes first: the orange mark on the pill is the
            # question, and a tap is the answer to "what does it want".
            self._show_job(waiting[0])
        elif self.panel_flows or not self._keys_line():
            self._cycle_mode()
        elif not self._mac_workspace():
            # A miss between the Mac capsules also reaches _tap. Only the
            # explicit menu choice may change how future dictations land.
            self._toggle_landing()

    def _keys_line(self) -> str:
        """The keys there are to hold, as one line - "" when there are none."""
        hotkeys = self.hotkeys

        def keys(name: str) -> str:
            chord = getattr(hotkeys, name, None) if hotkeys is not None else None
            said = chord.describe() if chord is not None else ""
            return said if isinstance(said, str) else ""

        talk, ask = keys("chord"), keys("ask_chord")
        fn = keys("fn_chord")  # a Mac's Fn, held alone beside the chord
        if fn:
            talk = f"{fn} or {talk}" if talk else fn
        if not talk:
            return ""
        line = f"hold {talk} to talk"
        if ask and self._cli_offered():
            line += f" - {ask} to ask"
        return line + " - right-click for more"

    # -- the pin ---------------------------------------------------------------

    def _toggle_pin(self) -> None:
        """Pin the paste to the window you were in, or let it go.

        The window is `paste_target`, the last one in front that was not
        Flow's: the pill never takes the foreground, so the window you were in
        when you tapped is still the one the tap means. While pinned, every
        paste goes there whatever is in front (`_hand`), and the strip says
        once where that is, because the pill has no words to say it later.
        """
        if self.pinned:
            self._unpin("unpinned - words go where you are again")
            return
        hwnd = self.paste_target
        if not window_alive(hwnd):
            self._say("click the window to pin first, then the pin")
            return
        app = getattr(self.session, "target_app", "") or ""
        if sys.platform == "darwin":
            from .windows_mac import pin_editor
            hwnd = self._pin_document(hwnd)
            self._pin_editor = pin_editor(hwnd)
            self.paste_target = hwnd
        self.pinned, self.pinned_pid = hwnd, window_pid(hwnd)
        self._pin_lost_during_capture = False
        self._last_front = hwnd  # the window you were in, not one from an older pin
        self.pinned_name = (app.rsplit(".", 1)[0] if isinstance(app, str) and app
                            else "that window")
        self._say(self._pin_line())

    def _pin_line(self) -> str:
        """What the strip says for as long as the pin holds a window."""
        return f"pinned to {self.pinned_name} - words go there wherever you are"

    def _unpin(self, why: str = "", *, closed: bool = False) -> None:
        """Let the pin go, and say why when there is something to say."""
        self._pin_lost_during_capture = closed and (
            self._handsfree or self._press_talking or self._send_pending)
        self._pin_editor = None
        self.pinned, self.pinned_pid, self.pinned_name = 0, 0, ""
        if why:
            self._say(why)

    @staticmethod
    def _pin_document(hwnd):
        if sys.platform == "darwin" and hwnd:
            from .windows_mac import document_id
            return document_id(hwnd)
        return hwnd

    def _pinned_away(self, window) -> bool:
        """Whether `window` is the pinned one and you are somewhere else, so
        that what you type and click cannot have reached it."""
        return (bool(self.pinned) and window == self.pinned
                and self._pin_document(foreground_hwnd()) != self.pinned)

    def _hand(self, text: str, window, **extra) -> str:
        """`on_send`, by way of the pinned window when the paste is aimed at it.

        `inject.paste` refuses when the window in front is not the one it was
        told about, which is the rule that keeps a paste from landing where
        nobody meant it. A pinned paste keeps the rule rather than getting
        round it: the pinned window is brought to the front first, so the
        paste goes into a window that is in front. Then, after the keystrokes
        have had `PIN_SETTLE_SEC` to arrive, the foreground goes back to where
        you were, so you can keep reading while the words land somewhere else.

        When Windows will not switch, or the pinned window has closed since
        the last frame, nothing is pasted, and the words are still what Paste
        last pastes.
        """
        pinned = self.pinned
        if not pinned or window != pinned:
            return self.on_send(text, window, **extra) or ""
        verb = "not changed" if extra.get("remove") else "not pasted"
        if not window_alive(pinned, self.pinned_pid):
            # Closed since the last frame looked, and its handle perhaps
            # another window's already: the words were never meant for that one.
            name = self.pinned_name
            self._unpin(closed=True)
            return f"{verb}: {name} closed - the pin let it go"
        if self._pin_editor and not extra:
            from .windows_mac import on_current_space

            if not on_current_space(pinned) and self._pin_editor.insert(landing.strip_unsafe_controls(text)):
                return ""
        back = self._pin_document(foreground_hwnd())
        home = False
        if sys.platform == "darwin" and not self.lite:
            from .windows_mac import front_surface

            home = front_surface() == "home"
        brought = back != pinned
        if brought and (not bring_forward(pinned)
                        or (sys.platform != "darwin" and foreground_hwnd() != pinned)):
            if extra.get("remove"):
                return f"{verb}: {_OS} would not switch to {self.pinned_name}"
            return (f"{verb}: {_OS} would not switch to {self.pinned_name}"
                    " - click it, then Paste last")
        if sys.platform == "darwin":
            # AXFrontmost can report success before the Space has changed.
            deadline = time.monotonic() + 1.2
            window = foreground_hwnd()
            while self._pin_document(window) != pinned:
                if time.monotonic() >= deadline:
                    return f"{verb}: macOS would not switch to {self.pinned_name}"
                time.sleep(0.025)
                window = foreground_hwnd()
        keys_sent = False
        try:
            if not self.lite and not extra.get("remove"):
                refusal = landing.check(self._target_landing_probe(), window)
                if refusal:
                    _copy_to_clipboard(self, text)
                    self._hand_copied = True
                    return ("not pasted: Secure Keyboard Entry is on"
                            if refusal == landing.SECURE_INPUT else
                            "not pasted: no focused editable element")
            problem = self.on_send(text, window, **extra) or ""
            keys_sent = not problem
            return problem
        finally:
            if back and back != pinned:
                if keys_sent and (home or not owned_by_flow(back)):
                    self._schedule_pin_restore(back, pinned)
                elif home:
                    self._finish_pin_restore(back, pinned)

    def _schedule_pin_restore(self, back, pinned) -> None:
        if "tk" in vars(self) or callable(vars(self).get("after")):
            self.after(round(PIN_SETTLE_SEC * 1000),
                       lambda: self._finish_pin_restore(back, pinned))
            return
        self._finish_pin_restore(back, pinned)

    def _finish_pin_restore(self, back, pinned) -> None:
        # Only while the pinned window still has it: one you picked
        # while the keys were landing is newer than where you were.
        if self._pin_document(foreground_hwnd()) == pinned:
            bring_forward(back)

    @staticmethod
    def _failure_title(card, name="", mic_name="Microphone"):
        code = card["code"]
        titles = {
            "permission_off": "Your shortcut can’t reach Flow",
            "not_pasted": "Not pasted",
            "secure_input": f"{name} is blocking typing" if name else "Secure Keyboard Entry",
            "mic_gone": (f"{mic_name} disconnected" if card.get("level", 2) == 2
                         else "No microphone"),
            "key_helper_exited": "Your shortcut stopped working",
            "cli_missing": "Writing tools and Ask are off",
        }
        return titles.get(code, "Flow needs you")

    def _populate_menu(self, m) -> None:
        # Standing problems never interrupt a hold. Offer their recovery
        # cards on request, including on systems without a tray.
        standing = [f for f in (self._snapshot or {}).get("failures", []) if f["level"] >= 3]
        for card in standing:
            m.add_command(label=self._failure_title(card) + "…",
                          command=lambda item=card: self._show_failure_details(item))
        if standing:
            m.add_separator()
        last = getattr(self.session, "last_handed", "")
        m.add_command(label="Paste last", accelerator=self._shortcut_hint("paste_last"),
                      command=lambda: self.after(60, self._paste_last),
                      state="normal" if isinstance(last, str) and last else "disabled")
        if self._mac_workspace():
            from . import pill_menu
            m.add_command(label=pill_menu.NEXT_STYLE, command=lambda: self._open_capsule_menu(DICTATE))
            m.add_command(label="Transforms…", command=self._open_transforms)
            m.add_separator()
            m.add_command(label=pill_menu.ASK_OPTIONS, command=lambda: self._open_capsule_menu(CONVERSE, section="ask"))
            m.add_command(label=pill_menu.PILL_OPTIONS, command=lambda: self._open_capsule_menu(CONVERSE, section="pill"))
            m.add_separator()
            m.add_command(label="Open Flow", command=self._open_home)
            m.add_command(label="Settings…", command=lambda: self._open_home("settings"))
            m.add_command(label="Quit Flow", accelerator=self._shortcut_hint("quit"),
                          command=lambda: self.after_idle(self.quit_app))
            return
        self._add_pill_options(m)
        m.add_separator()
        if self._mac_workspace():
            m.add_command(label="Style for next dictation…", command=lambda: self._open_capsule_menu(DICTATE))
        m.add_command(label="Transforms…", command=self._open_transforms)
        m.add_command(label="Open Flow", command=self._open_home)
        m.add_command(label="Open notes", accelerator=self._shortcut_hint("open_notes"), command=self._open_notes)
        m.add_separator()
        m.add_command(label="Hide the pill", command=self.hide_to_tray)
        m.add_command(label="Quit Flow", accelerator=self._shortcut_hint("quit"),
                      command=lambda: self.after_idle(self.quit_app))

    def _add_pill_options(self, m) -> None:
        app = getattr(self.session, "target_app", "")
        name = app.rsplit(".", 1)[0] if isinstance(app, str) and app else "this app"
        pin_label = (f"Unpin {self.pinned_name or name}" if self.pinned
                     else f"Pin to {name}")
        m.add_command(label=pin_label, command=self._toggle_pin)
        prefs = getattr(getattr(self.session, "profile", None), "landing", None)
        if isinstance(prefs, dict):
            self._landing_var = tk.BooleanVar(
                master=self, value=prefs.get(self._landing_app()) == "draft")
            m.add_checkbutton(label=f"Hold drafts in {name}", variable=self._landing_var,
                              command=self._toggle_landing)
        else:
            m.add_command(label=f"Hold drafts in {name}", state="disabled")
        m.add_command(label="Flow in this app…", command=self._show_app_settings)
        m.add_separator()
        m.add_command(label="Microphone", command=lambda: self._open_home("settings/microphone"))
        m.add_command(label="Hide the pill for an hour", command=self._hide_for_hour)

    def _open_library(self, tab) -> None:
        self._surface_focus_seq += 1
        window = self.session.flow_window
        window.open(tab)
        if vars(window).get("in_home"):
            window.dock_in_home()

    def _open_notes(self) -> None:
        self._surface_focus_seq += 1
        window = vars(self.session).get("flow_window")
        if window is not None:
            if sys.platform == "darwin" and callable(getattr(type(window), "open_notes_shortcut", None)):
                window.open_notes_shortcut()
                return
            self._open_library("notes")
            return
        opener = getattr(self.session, "open_notes", None)
        if callable(opener):
            opener()
        else:
            self._open_home("notes")

    def _add_landing_row(self, m) -> None:
        """Whether this app holds a draft, ticked: the switch the tap makes, reachable
        wherever the tap is busy cycling modes (the panel flow, Lite)."""
        app = self._landing_app()
        prefs = getattr(getattr(self.session, "profile", None), "landing", None)
        if self.lite or not app or not isinstance(prefs, dict):
            return
        self._landing_var = tk.BooleanVar(master=self, value=prefs.get(app) == "draft")
        shown = getattr(self.session, "target_app", app)
        m.add_checkbutton(label=f"Hold drafts in {shown.rsplit('.', 1)[0]}",
                          variable=self._landing_var, command=self._toggle_landing)
        if self._drafting is not None and vars(self.session).get("flow_window") is not None:
            m.add_command(label="Expand held draft", command=self._expand_draft)

    def _expand_draft(self) -> None:
        window = vars(self.session).get("flow_window")
        if window is None:
            return
        target = self._drafting if self._drafting is not None else self.paste_target
        window.expand_draft(target=target,
                            target_app=getattr(self.session, "target_app", "") or "")
        self._drafting = None
        self._close_panel()

    def _add_style_rows(self, m, *, landing=False) -> None:
        """The style Refine writes in, ticked (decisions.md 2026-11-24): the same setting
        as Flow Home's Styles page, a click away while moving from code to email. Absent
        when there is no profile to keep a choice in."""
        profile = getattr(self.session, "profile", None)
        if profile is None or not hasattr(self.session, "select_style"):
            return
        chosen = getattr(profile, "refine_kind", kinds.PROMPT)
        # On the instance for the reason `_mode_var` is: a Tk variable dies with the
        # frame that made it, and a radio row with no variable draws no tick.
        self._style_var = tk.StringVar(value=chosen if kinds.valid(chosen) else kinds.PROMPT)
        m.add_command(label="Writing styles", state="disabled")
        table = getattr(profile, "style_shortcuts", {})
        shortcuts = table if isinstance(table, dict) else {}
        for key in kinds.keys():
            shortcut = shortcuts.get(key, "")
            if not isinstance(shortcut, str):
                shortcut = ""
            m.add_radiobutton(label=kinds.get(key).label, value=key, variable=self._style_var,
                              accelerator=shortcut,
                              command=lambda k=key: self.session.select_style(k))
        m.add_separator()
        if landing:
            self._add_landing_row(m)
        m.add_command(label="Edit writing styles…", command=lambda: self._open_home("styles"))

    def _add_answer_style_rows(self, m, *, edit=True) -> None:
        """The format of Ask replies, ticked - the Styles rows' twin for Ask."""
        profile = getattr(self.session, "profile", None)
        keys = getattr(profile, "answer_style_keys", None) if profile is not None else None
        if not callable(keys) or not hasattr(self.session, "select_answer_style"):
            return
        offered = keys()
        if not isinstance(offered, (tuple, list)):
            return
        chosen = getattr(profile, "answer_style", "default")
        self._answer_style_var = tk.StringVar(value=chosen)
        m.add_command(label="Answer styles", state="disabled")
        for key in offered:
            m.add_radiobutton(label=profile.answer_style_label(key), value=key, variable=self._answer_style_var,
                              command=lambda k=key: self.session.select_answer_style(k))
        m.add_separator()
        if edit:
            m.add_command(label="Edit answer styles…", command=lambda: self._open_home("answer-styles"))

    def _add_perspective_rows(self, m, *, edit=True) -> None:
        """The perspective Ask answers through, ticked - the Styles rows' twin for Ask."""
        profile = getattr(self.session, "profile", None)
        keys = getattr(profile, "perspective_keys", None) if profile is not None else None
        if not callable(keys) or not hasattr(self.session, "select_perspective"):
            return
        offered = keys()
        if not isinstance(offered, (tuple, list)):
            return
        chosen = getattr(profile, "perspective", "none")
        self._perspective_var = tk.StringVar(value=chosen)
        m.add_command(label="Perspectives", state="disabled")
        for key in offered:
            m.add_radiobutton(label=profile.perspective_label(key), value=key, variable=self._perspective_var,
                              command=lambda k=key: self.session.select_perspective(k))
        m.add_separator()
        if edit:
            m.add_command(label="Edit perspectives…", command=lambda: self._open_home("perspectives"))

    def _open_transforms(self, key="tx:palette"):
        self._surface_focus_seq += 1
        from .transforms import request
        if getattr(self.session, "capturing", False) is True:
            self._say("Finish recording before opening Transforms.")
            return
        home = getattr(self.session, "home", None)
        if home:
            if sys.platform == "darwin" and key != "tx:palette":
                from .transform_panel import run_shortcut
                run_shortcut(self, home, key)
                return
            why = request(home, key)
            if why:
                self._say(why)

    def _open_home(self, page: str = "home") -> None:
        """Open Flow Home, or say on the strip why it could not open.

        Silent when it works — the window is the answer — and never silent when
        it does not: a menu row that does nothing is the failure this whole
        window exists to end.
        """
        self._surface_focus_seq += 1
        home = getattr(self.session, "home", None)
        if home is None:
            self._say("Flow Home is not available in this session")
            return
        why = home.open(page)
        if why:
            self._say(why)

    def _on_menu(self, e=None) -> None:
        """Right-click — the only menu the design allows (Workspace.dc.html).

        Borrows the foreground for the popup's lifetime, the trick `Pill._menu`
        documents at flow/ui.py:2909-2923: a Tk popup is a native
        `TrackPopupMenu` whose modal loop only receives input while its owner is
        the foreground window, and `WS_EX_NOACTIVATE` means the click never made
        us that. Guarded on `no_activate` — where the style cannot take (Lite,
        Mac) the window is in the activation chain already, and a borrow would
        be a Win32 call with nothing behind it. `_user32` is ui.py's `_NoHands`
        there, so the guard is about clarity, not safety.
        """
        if self._menu is None or e is None:
            return
        if self._mac_workspace():
            self._open_capsule_menu(CONVERSE)
            return
        # Rebuilt rather than refreshed: the mode check and the workspace
        # line are the values of now, not of when the menu was first made.
        self._menu.delete(0, "end")
        self._populate_menu(self._menu)
        previous, seq = self._borrow_foreground()
        x, y = e.x_root, e.y_root
        if sys.platform == "darwin":
            x, y = self._mac_menu_origin(x)
        try:
            self._menu.tk_popup(x, y)
        finally:
            self._menu.grab_release()  # the documented idiom; cheap insurance
            self._release_borrowed_foreground(previous, seq)

    # -- the tray ------------------------------------------------------------

    def _start_tray(self) -> bool:
        """Put the icon in the notification area. True once it is there.

        Raised at launch rather than on demand, and that is what pays for
        trimming the pill's menu back to the canvas (`_populate_menu`): the
        menu ends at Open Flow, so Show and Quit have to live somewhere that
        does not depend on a menu row — the icon's own `Show the pill` /
        `Quit Flow`, beside its `Open Flow` (`tray.Tray._popup`). It is also the escape
        hatch the 2026-09-03 decision kept the tray for: a pill dragged
        somewhere unreachable is now genuinely reachable, which it was not
        while the way back was a row on the window you had lost.

        Idempotent, and false on a machine with no notification area (a Mac,
        a Linux desktop) — where `quit` is the hotkey, as it has always been.
        """
        if not tray.available():
            return False
        if self._tray is None:
            self._tray = tray.Tray("Flow - press the chord to talk",
                                   self._tray_events)
        return self._tray.start()

    def _mac_app_hooks(self) -> None:
        """What a Mac has instead of a tray icon: the Dock icon and the app menu.

        A Tk process on Aqua is an ordinary app — a Dock icon, a menu bar with
        Quit in it, Command-Q — and Tk hands two of those to Tcl procedures by
        name (`tk::mac::ReopenApplication`, `tk::mac::Quit`; Tk's own aqua
        docs). Left undefined, Command-Q and the Dock's Quit ended the process
        without `quit_app`: no `session.close()`, so a capture or a Home server
        was torn down by exit rather than closed. Defined, they are the
        tray's Quit, and a click on the Dock icon is its Show — a pill hidden
        or dragged somewhere unreachable comes back where the person can see
        it, which is the escape hatch the tray was kept for (2026-09-03).

        A native `NSStatusItem` would be the true equivalent and is not built:
        only a native process can own one, and a menu-bar item driven over
        ctypes from Tk's thread is the fragile shape docs/mac-plan.md's Phase 2
        refuses. If the keys helper lands, it can host one and send picks back
        over its pipe. Until then the pill's menu (Open Flow, Quit Flow) and
        Flow Home cover everything the tray did.
        """
        if sys.platform != "darwin":
            return
        try:
            self.createcommand("::tk::mac::Quit", self.quit_app)
            self.createcommand("::tk::mac::ReopenApplication", self._reopen)
        except (tk.TclError, AttributeError):
            pass

    @staticmethod
    def _mac_front_identity(pid: int) -> tuple[str, str]:
        if not pid:
            return ("", "")
        try:
            from .windows_mac import app_names
            names = app_names(int(pid))
            if isinstance(names, (tuple, list)) and len(names) >= 2:
                return (names[0] or "", names[1] or "")
        except Exception:
            pass
        return ("", "")

    def _verified_mac_last_front(self) -> int:
        pid = int(self.mac_last_front or 0)
        if not pid:
            return 0
        recorded = self.mac_last_front_app
        if any(recorded):
            current = self._mac_front_identity(pid)
            if current != recorded:
                self.mac_last_front = 0
                self.mac_last_front_app = ("", "")
                return 0
        return pid

    def _mac_give_back(self) -> None:
        """Hand the front back to the app Flow's start took it from, then keep
        track of the last app in front that was not Flow.

        The pill is a window to talk *at* while working in something else, and
        a launch that leaves Python in front means the first thing anybody does
        is click back where they were. Measured: front was the launching app
        before `Tk()`, "python" after; with this, the launching app again.

        The record kept afterwards (`mac_last_front`, a pid) is what a paste on
        a Mac needs and has not had: Tk on Aqua cannot build a non-activating
        window (`-class nspanel` is accepted and ignored, measured), so a click
        on the pill may bring Flow forward, and the app the words were for is
        then this pid — `mac_activate(pill.mac_last_front)` before the Cmd-V.
        Polled at 4 Hz on Tk's own clock: an app switch is a human act.
        """
        if not self._alive or (self._hidden and self._gave_back):
            self._mac_give_back_pending = False
            return
        mine = os.getpid()
        front = mac_front_pid()
        target_pid = self._verified_mac_last_front()
        if front == mine and target_pid and target_pid != mine \
                and not self._gave_back:
            mac_activate(target_pid)
        self._gave_back = True
        if front and front != mine:
            self.mac_last_front = front
            self.mac_last_front_app = self._mac_front_identity(front)
        self._mac_give_back_pending = True
        self.after(250, self._mac_give_back)

    def _reopen(self) -> None:
        """The Dock icon was clicked: bring the pill back, wherever it was.

        Under Flow.app it is the menu's Show the pill, and it stays until Hide the pill.
        """
        if self.menu_bar:
            self.pill_wanted = True
        if self._hidden:
            self.show_from_tray()
            return
        try:
            self.deiconify()
            self.lift()
        except tk.TclError:
            pass

    def hide_to_tray(self) -> bool:
        """Park the window behind a notification-area icon. True when it hid.

        ui.py:4038-4051's one act, compact-sized, and kept against the
        canvas's "no tray menu" (decided 2026-09-03 — the tray is the escape
        hatch if the pill is ever dragged somewhere unreachable;
        design/compact/README.md). The icon comes first and hiding is
        conditional on it: a withdrawn window with nothing in the
        notification area is a Flow only Task Manager can reach — invariant
        4, hidden must not mean gone. `withdraw` rather than `park`: the
        shipped shell re-asserts its geometry every frame and would drag a
        parked window straight back, and this one re-asserts only on a
        panel transition, so unmapping is safe here.
        """
        if not self._start_tray():
            self._flash = FLASH_FRAMES
            return False
        self._withdraw_home()
        return True

    def _hide_for_hour(self) -> None:
        self._hide_until = time.monotonic() + 3600.0
        self._withdraw_home()
        self._snapshot = build_snapshot(self.session, self)

    def _hour_hidden(self) -> bool:
        return bool(self._hide_until and time.monotonic() < self._hide_until)

    def _sync_hour_hide(self) -> None:
        if not self._hide_until or time.monotonic() < self._hide_until:
            return
        self._hide_until = 0.0
        if not self.menu_bar:
            self.show_from_tray()

    def hide_pill(self) -> None:
        """Flow.app's Hide the pill: back to the menu-bar icon alone. A panel still open
        stays until it closes (`_sync_menu_bar`)."""
        self.pill_wanted = False
        self._sync_menu_bar()

    def _sync_menu_bar(self) -> None:
        """Under Flow.app, show the window only while it has a panel up or was asked for.

        The menu-bar icon is the way back here, as the tray is on Windows, so a hidden
        pill is never a Flow nobody can reach (`hide_to_tray`'s invariant). Talking
        does not need the pill: the chord and Fn are keys. What does need it is a panel -
        a Refine draft, an Ask answer, a held draft - so the window comes up for those
        and goes again when they close.
        """
        if not self.menu_bar:
            return
        want = (self.pill_wanted or self._panel_open) and not self._hour_hidden()
        if want and self._hidden:
            self.show_from_tray()
        elif not want and not self._hidden:
            self._withdraw_home()

    def _withdraw_home(self) -> None:
        """Take the window off screen, remembering where it was."""
        # The tracked anchor, not `winfo_*`: this is the position the window
        # was last *given*, and `winfo_rootx` lags a `geometry` call by a
        # frame or two — so a hide within a frame of a panel closing recorded
        # the position before last and put the pill back there.
        self._home = self._shell_xy
        self._dismiss_pill_menu()
        self._hidden = True
        self.withdraw()

    def show_from_tray(self) -> None:
        """Bring the window back where the user left it. The icon stays:
        somebody who hid Flow once will hide it again.

        The anchor goes back with it. `_shell_xy` is what `_sync_shell` grows
        the band from and what `_outside_click_now` hit-tests against, and a
        pill returned to `_home` while those still described somewhere else is
        a pill whose next panel opens off its own capsule.
        """
        if not self._hidden:
            return
        self._hide_until = 0.0
        self._hidden = False
        if self._home is not None:
            x, y = self._home
            self.geometry(f"+{x}+{y}")
            self._shell_xy = (x, y)
            self._capsule_y = y + self.dev(self._capsule_off)
        self.deiconify()
        self.lift()
        # A layered window that has just been mapped again has nothing on it:
        # the bitmap presented before the withdraw is not the window's to keep,
        # and the key is unchanged by hiding — so the next frame would skip the
        # draw and the pill would come back invisible. `_open_box` learned the
        # same thing on `<Map>`; this is the one place the key cannot see.
        self._drawn_key = None
        if (sys.platform == "darwin" and self._alive and not self._mac_give_back_pending
                and ("tk" in vars(self) or callable(vars(self).get("after")))):
            self._mac_give_back_pending = True
            self.after(250, self._mac_give_back)

    def _drain_tray(self) -> None:
        """What the icon decided, acted on from Tk's own thread — the only
        place Tk is touched, which is the rule tray.py's whole threading
        argument exists for."""
        if self._tray is None:
            return
        while True:
            try:
                event = self._tray_events.get_nowait()
            except queue.Empty:
                return
            if event == tray.SHOW:
                self.show_from_tray()
            elif event == tray.QUIT:
                self.quit_app()
                return
            elif event == tray.HOME:
                self._open_home()
            elif event == tray.PASTE_LAST:
                self._paste_last(restore=True)
            elif event == tray.RESTART:
                self._restart_dictation()
            elif event == tray.REPORT:
                webbrowser.open("https://github.com/samartomar/flow/issues/new")
            elif event.startswith("fix:"):
                action = event[4:]
                if action == "paste_last":
                    self._paste_last(restore=True)
                elif action in {"choose_microphone", "check_microphone", "secure_input_help"}:
                    self._open_home("settings")
                elif action in {"open_agent_settings", "download_model", "continue_download"}:
                    self._open_home("models")
                elif action == "open_permissions":
                    self._open_home("start")
                elif action == "restart_dictation":
                    self._restart_dictation()

    def _restart_dictation(self) -> None:
        profile = getattr(self.session, "profile", None)
        path = getattr(profile, "path", None)
        if path is None:
            return
        request = Path(path).parent / "restart.request"
        tmp = Path(path).parent / f".restart.request.{os.getpid()}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        try:
            if not request.is_symlink():
                fd = os.open(tmp, flags, 0o600)
                try:
                    os.write(fd, b"restart\n")
                finally:
                    os.close(fd)
                os.replace(tmp, request)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        self.quit_app()

    # -- the standalone box --------------------------------------------------

    def _workspace_recents(self) -> list:
        """The folders Flow has been pointed at, most recent first — the
        profile's own record, which `session.set_workspace` already writes."""
        profile = getattr(self.session, "profile", None)
        return list(getattr(profile, "workspaces", ()) or ())

    def _open_palette(self) -> None:
        """Switch workspace, from the menu: the search palette in
        Workspace.dc.html over the folders the profile has recorded."""
        self._palette = _Palette(self._workspace_recents())
        self._open_box("palette")

    def _box_height(self) -> int:
        rows = len(self._palette.rows()) if self._palette is not None else 0
        return PALETTE_FIELD_H + PALETTE_ROW_H * rows + PALETTE_FOOT_H

    def _open_box(self, kind: str) -> None:
        """Raise the standalone 360 px box (Workspace.dc.html's `.box`) above
        the pill, which itself never hides and never moves.

        One at a time. The box *takes* the
        keyboard, the one window this surface activates on purpose: the
        palette is a type-ahead, and a type-ahead nobody can type into is a
        picture of one. It gives the focus back the way it came — Esc,
        Enter, or a click anywhere else (`FocusOut`, which a no-activate
        window could never offer, is exactly what taking focus buys).
        """
        self._surface_focus_seq += 1
        # Replace, not close: the caller has already set the new box's state
        # (`_palette`), which `_close_box` would wipe along with the old
        # window. One at a time still holds.
        if self._box is not None:
            self._box.destroy()
            self._box = None
            self._box_canvas = None
            if self._box_paint is not None:
                close = getattr(self._box_paint, "close", None)
                if close is not None:
                    close()
                self._box_paint = None
        self._box_kind = kind
        box = tk.Toplevel(self)
        bg = _shell_window(box, self.lite, PILL_ALPHA)
        box.configure(bg=bg)
        self._box = box
        self._box_canvas = tk.Canvas(box, bg=bg, highlightthickness=0, bd=0)
        self._box_canvas.pack(fill="both", expand=True)
        h = self._box_height()
        self._box_paint = paint.painter_for(self._box_canvas, BOX_W, h,
                                            self.lite, PILL_ALPHA, self.k)
        if getattr(self._box_paint, "antialiased", False):
            _unkey(box)
        # Tracked, not read back — and this line said so while reading
        # `winfo_rootx()` two lines above it. `winfo_*` lags the window
        # manager by a frame or two after a `geometry` call, and `_sync_box`
        # re-anchoring off a stale read parked the box above the screen's top
        # edge; `.shots/12-compact-palette.png` was a picture of the backdrop.
        # `_shell_xy` is the anchor the window was actually placed at.
        x, y = self._shell_xy
        # A 360 px box at a 192 px pill's x runs off the right of the display
        # whenever the pill is parked near that edge — the same clamp the band
        # gets in `_sync_shell`, for the same reason: the box is the only
        # thing on screen with the answer on it. The top is the work area's,
        # not zero, because a monitor above the primary has a negative one.
        left, top, right, _bottom = self.work
        x = max(left, min(x, right - self.dev(BOX_W)))
        self._box_x = x
        self._box_foot = max(top, y - self.dev(h + 8)) + self.dev(h)
        box.geometry(f"{self.dev(BOX_W)}x{self.dev(h)}"
                     f"+{x}+{self._box_foot - self.dev(h)}")
        box.bind("<Key>", self._on_box_key)
        box.bind("<ButtonPress-1>", self._on_box_click)
        box.bind("<FocusOut>", lambda _e: self._close_box())
        # Redrawn when Windows puts it on screen, and not only now. A layered
        # window's content does not survive its own mapping: the frame
        # presented before the map is discarded, and a box that is only ever
        # drawn at open and on a keystroke then has nothing on it at all —
        # which is what an empty `.shots/12-compact-palette.png` was a picture
        # of, with `present` returning True the whole time.
        box.bind("<Map>", lambda _e: self._draw_box())
        box.focus_force()
        box.update_idletasks()
        self._draw_box()
        self._mac_shape_box()

    def _mac_shape_box(self) -> None:
        """On a Mac, cut the box to its drawn rounded rectangle, as the pill is: Tk on
        Aqua paints the corners in `SHELL` otherwise, the dark rectangle the parity
        table recorded (Mac parity slice 5). It still takes the keyboard on purpose."""
        if sys.platform != "darwin" or self._box is None or not _mac_shaping():
            return
        h = self._box_height()
        mac_shape(self._box, [(0, 0, BOX_W, h, 18, "all")], size=(BOX_W, h))

    def _close_box(self) -> None:
        """Idempotent, like every close on this surface: Esc, Enter, a click
        away and a second menu choice can all mean the same close."""
        self._palette = None
        if self._box is not None:
            self._box.destroy()
            self._box = None
            self._box_canvas = None
            self._box_kind = ""
        if self._box_paint is not None:
            close = getattr(self._box_paint, "close", None)
            if close is not None:
                close()
            self._box_paint = None

    def _sync_box(self) -> None:
        """Re-height and redraw the box after a keystroke changed its rows.
        Bottom-anchored, like the panel: the box grows upward, off the anchor
        `_open_box` recorded — see there for why not `winfo_*`.

        It inherits that anchor's clamps rather than repeating them, and can,
        because a palette is at its tallest the moment it opens: the query is
        empty, so every workspace is a row, and typing only ever narrows. A
        foot placed to keep *that* height inside the work area keeps every
        shorter one inside it too.
        """
        if self._box is None:
            return
        h = self._box_height()
        self._box.geometry(
            f"{self.dev(BOX_W)}x{self.dev(h)}"
            f"+{self._box_x}+{self._box_foot - self.dev(h)}")
        resize = getattr(self._box_paint, "resize", None)
        if resize is not None:
            resize(BOX_W, h)
        self._draw_box()
        self._mac_shape_box()

    def _on_box_key(self, e) -> None:
        """The palette's keyboard: letters build the query, Backspace edits,
        Enter sets the top hit, Esc leaves it — the footer's own legend."""
        if e.keysym == "Escape":
            self._close_box()
            return
        if self._box_kind != "palette" or self._palette is None:
            return
        if e.keysym == "BackSpace":
            self._palette.backspace()
        elif e.keysym == "Return":
            self.session.set_workspace(self._palette.choose())
            self._close_box()
            return
        elif e.char and e.char.isprintable():
            self._palette.type(e.char)
        else:
            return
        self._sync_box()

    def _on_box_click(self, e) -> None:
        """A row tap is the same choice as Enter on it.

        The event's y is a device length and the row heights are design ones,
        so it is converted first — `_on_press` and `_panel_click` already do
        the same, and this was the one hit test left comparing across units.
        At 300 % that divided the click's y by nothing and the rows by three:
        every tap below the first row chose a workspace three rows above the
        one under the pointer, which for a "switch workspace" palette is the
        gesture picking somebody else's answer.
        """
        if self._box_kind != "palette" or self._palette is None:
            return
        i = int((self.design(e.y) - PALETTE_FIELD_H) // PALETTE_ROW_H)
        if 0 <= i < len(self._palette.rows()):
            self.session.set_workspace(self._palette.choose(i))
            self._close_box()

    def _draw_box(self) -> None:
        if self._box_paint is None:
            return
        c = self._box_paint
        c.delete("all")
        if self._box_kind == "palette":
            self._draw_palette(c)
        present = getattr(c, "present", None)
        if self._box is not None and present is not None:
            # Told where, not asked: the box has just been given its geometry
            # and `winfo_*` has not caught up, which composited the first
            # frame off screen and photographed as an empty backdrop.
            present(self._box,
                    at=(self._box_x,
                        self._box_foot - self.dev(self._box_height())))

    # -- the panel -----------------------------------------------------------

    def _spec(self) -> dict:
        """The panel spec for the mode the panel was raised for (`PANEL_SPEC`).

        Keyed on `_panel_mode` rather than `session.mode`: a mode switch
        closes the band, but a reply that reopens it lands after the switch,
        and the answer still draws as the Ask it is.
        """
        if self._panel_mode == JOB:
            # Go ahead and Not this only while the job is waiting for an answer.
            job = self._job_shown()
            waiting = job is not None and job.question is not None
            return {**PANEL_SPEC[JOB], "send": waiting, "decline": waiting}
        if self._busy_shown():
            return {**PANEL_SPEC[CONVERSE], "send": True, "decline": False,
                    "insert": False, "continue": False}
        if self._panel_mode in CARD_MODES:
            return CARD_SPEC
        return PANEL_SPEC.get(self._panel_mode, PANEL_SPEC[CONVERSE])

    def _result_tag(self) -> str:
        """What the gold tag over a Refine result says: the kind it was written
        as (`flow/kinds.py`), which the session decided when the words left.

        "written as an email", not "refined for this repo". The old tag was one
        sentence for every result, and it was wrong twice over - an email is
        not for a repo, and with no workspace set nothing was.
        """
        return kinds.get(getattr(self.session, "refine_kind", kinds.PROMPT)).tag

    def _waiting_line(self) -> str:
        """What the panel says while the agent CLI is out, or "" when it is not.

        "Rewriting your words · 6 s", or "Answering · 9 s". The outcome comes
        before implementation details; elapsed seconds make a long wait legible.
        They appear from the second one, so a fast call shows no counter.

        Every read is checked for its type, for `_draw_key`'s reason: a fixture
        that can be drawn has to be able to answer this.
        """
        if not self._panel_open or self._panel_failed or self._panel_mode == FAILURE:
            # A failure standing in the result block is the answer to the call
            # that just ended. Nothing is out, whatever a state that has not
            # caught up yet says, and "writing that" over the CLI's last line
            # would claim work that is not happening.
            return ""
        return self._waiting_text()

    def _waiting_text(self) -> str:
        """The outcome being waited for and its elapsed seconds, or "".

        Shown in the panel's tag row while a panel is up and on the strip otherwise.
        """
        session = self.session
        state = getattr(session, "state", None)
        if state not in (State.REFINING, State.ASKING):
            return ""
        head = "Rewriting your words" if state is State.REFINING else "Answering"
        waited = getattr(session, "waited", 0.0)
        secs = int(waited) if isinstance(waited, (int, float)) else 0
        return f"{head} · {secs} s" if secs >= 2 else head

    def _finishing(self) -> bool:
        return (not self._press_talking and bool(getattr(self.session, "busy", False))
                and (self._send_pending or self._ask_pending))

    def _listening_text(self) -> str:
        """What the strip says while the keys are down: what letting go will do, and
        then the words as they are heard. "" when no hold is down.

        **A hold has to answer the moment it starts** (2026-11-23). Until the panel
        went, holding the Ask keys raised 400 px of window; after it, a hold changed
        a ring 1.5 px wide and nothing else, and the owner's report was the honest
        reading of that: "does not respond". The pill stays the pill - nothing rises
        - but the line above it says it is listening and what the release will do,
        which is also the one place a mode is named at the moment it matters.
        """
        if getattr(self.session, "opening_mic", False) is True:
            return "Opening the microphone…"
        if self._capture_wanted() and bool(getattr(self.session.asr, "loading", False)):
            return "Starting up. Listening in a moment."
        failures = getattr(self.session, "failures", ())
        codes = {entry.get("code") for entry in failures if isinstance(entry, dict)} \
            if isinstance(failures, (list, tuple)) else set()
        if self._capture_wanted() and "mic_silent" in codes:
            mic = getattr(self.session, "mic", None)
            name = getattr(mic, "device_name", "")
            name = name if isinstance(name, str) and name else "microphone"
            return f"Hearing nothing from {name}"
        if self._compact_meter_visible():
            if self._handsfree and self._click_window is None and self._hold_words:
                heard = " ".join(self._hold_words.split())
                return heard if len(heard) <= HEARD_TAIL else "…" + heard[-HEARD_TAIL:]
            return ""
        if self._finishing():
            return "Finishing what you said"
        if self._handsfree and not self._press_talking:
            if self._dictation_target is not None:
                return f"{kinds.dictate_label(self.session.dictate_style)} · Rewrite on stop"
            return "Hands-free"
        if not self._capture_wanted() or self.panel_flows:
            return ""
        if getattr(self.session, "state", None) in (State.REFINING, State.ASKING):
            # A pause before letting go ends the utterance, and what was said can be
            # on its way to the CLI while the keys are still down. The wait is what
            # is true then, and two lines taking turns a frame each is neither.
            return ""
        session = self.session
        mode = getattr(session, "mode", DICTATE)
        if mode == CONVERSE:
            workspace = getattr(session, "workspace", "")
            project = Path(workspace).name if isinstance(workspace, str) and workspace else ""
            if project:
                return f"A question about {project}"
        if mode in (DICTATE, REFINE) and not self.lite and self.on_send:
            app = self.pinned_name if self.pinned else getattr(session, "target_app", "")
            if isinstance(app, str) and app:
                name = app[:-4] if app.lower().endswith(".exe") else app
                suffix = ""
                if mode == REFINE:
                    here = getattr(session, "kind_here", None)
                    key = here() if callable(here) else kinds.PROMPT
                    suffix = f", {kinds.written(key)}"
                return _clip(f"Into {name}{suffix}")
        heard = " ".join((self._hold_words or "").split())
        if heard:
            return heard if len(heard) <= HEARD_TAIL else "\u2026" + heard[-HEARD_TAIL:]
        if self._handsfree and not self._press_talking:
            # Hands-free only dictates (decisions.md 2026-11-24), so this line does
            # not name a mode: it says the microphone is open and what a pause does.
            return (HANDSFREE_COPY_TEXT if self.lite or not self.on_send
                    else HANDSFREE_TEXT)
        if mode == CONVERSE:
            who = getattr(session, "provider", "")
            who = who if isinstance(who, str) and who else "the agent CLI"
            return f"listening - let go to ask {who}"
        if mode == REFINE:
            # The style it will be written in, named at the moment it matters
            # (decisions.md 2026-11-24: the line names the style a Refine uses).
            here = getattr(session, "kind_here", None)
            key = here() if callable(here) else kinds.PROMPT
            return f"listening - let go and it is written {kinds.written(key)}"
        return ("listening - let go to copy" if self.lite or not self.on_send
                else "listening - let go to paste")

    def _pump_listening(self) -> None:
        """Keep the listening line above the pill while a hold is down. Three frames
        at a time, as the waiting line is, so it cannot outlive the hold."""
        text = self._listening_text()
        if text and (text != self._notice_text or self._notice < 2):
            handsfree = text == "Hands-free" and self._handsfree
            if handsfree and self._notice_action == "stop_handsfree" and self._notice > 3:
                return
            self._say(text, 3, action="stop_handsfree" if handsfree else "",
                      action_label="Stop" if handsfree else "")
            self._listening_said = text

    def _strip_is_free(self) -> bool:
        """Whether the strip has nothing on it that answers the hold just ended: empty,
        or still carrying that hold's own listening line."""
        return not self._notice or self._notice_text == self._listening_said

    def _pump_outcome(self) -> None:
        if (self._panel_open and self._panel_mode == REFINE_OUTCOME
                and self._outcome_until and time.monotonic() >= self._outcome_until):
            self._close_panel()

    def _pump_waiting(self) -> None:
        """Keep the waiting line above the pill for as long as a call is out and no
        panel is carrying it, and let it go the frame the call ends.

        Re-said each frame it is still true, three frames at a time, so it needs no
        timer of its own and cannot outlive the wait. Whatever was said in its place
        when the call ended - what landed, or why it did not - is left alone.
        """
        text = "" if self._panel_open else self._waiting_text()
        if text:
            if text != self._notice_text or self._notice < 2:
                self._say(text, 3)
            self._waiting_said = True
        elif self._waiting_said:
            self._waiting_said = False

    # -- the held draft (decisions.md 2026-12-04, "Companions") --------------------

    def _landing_app(self) -> str:
        """The app the words are for, as `Profile.landing` keys it: its executable."""
        app = getattr(self.session, "target_app", "")
        return app.lower() if isinstance(app, str) else ""

    def _holds_here(self) -> bool:
        """Whether the window the words are for holds them as a draft."""
        if self.lite:
            return False
        prefs = getattr(getattr(self.session, "profile", None), "landing", None)
        app = self._landing_app()
        if not (isinstance(prefs, dict) and app and prefs.get(app) == "draft"):
            return False
        if sys.platform == "darwin" and not self.pinned and self._drafting is None:
            from .windows_mac import front_surface

            # The external app's draft preference does not apply in Flow.
            front = front_surface()
            window = vars(self.session).get("flow_window")
            if front == "home" or (front == "core" and window is not None and window.visible):
                return False
        return True

    def _toggle_landing(self) -> None:
        """A tap on the pill: this app's words land at once, or wait as a draft.

        Remembered per app, so a terminal where Enter runs things can hold drafts while
        mail pastes at once. It took the tap from saying which keys to hold (2026-11-22):
        that line is still the first-run notice and the menu's, and the tap had become
        the one gesture that did nothing but talk.
        """
        app = self._landing_app()
        profile = getattr(self.session, "profile", None)
        if not app:
            self._say("click into the window you are writing to, then tap")
            return
        prefs = getattr(profile, "landing", None)
        if not isinstance(prefs, dict):
            self._say("Flow is running without a profile - nothing to remember it in")
            return
        holds = prefs.get(app) != "draft"
        prefs[app] = "draft" if holds else "paste"
        self._save_profile(profile)
        name = app.rsplit(".", 1)[0]
        self._say(f"{name}: your words wait as a draft - send with the send key or say boom"
                  if holds else f"{name}: your words go in at once")

    def _reset_refine_card_state(self) -> None:
        self._changes_open = False
        self._refine_outcome = None

    def _show_draft(self) -> None:
        """Put the held draft on the card, for the window it is meant for."""
        if self._drafting is None:
            self._drafting = self.paste_target
        if self._mac_workspace():
            self._expand_draft()
            return
        self._reset_refine_card_state()
        self._panel_mode = DRAFTING
        self._panel_heard = self.session.draft.text
        self._panel_heard_final = True
        self._panel_result = ""
        self._panel_failed = False
        if not self._panel_open:
            self._open_panel()

    def _refine_into_draft(self) -> None:
        """A Refine release in an app that holds drafts: the agent rewrites the draft.

        An instruction the session has already taken ("make it shorter" is a rewrite of
        the draft in flight) is left to finish; anything else is the whole draft,
        rewritten, coming back into the draft (`_land`)."""
        state = getattr(self.session, "state", None)
        said = self.session.draft.text
        if state == State.REFINING or not (said or "").strip():
            self._show_draft()
            return
        self._reset_refine_card_state()
        self._drafting = self._drafting if self._drafting is not None else self.paste_target
        self._arm_landing(self.paste_target, said)
        self._panel_mode = DRAFTING
        self._panel_heard = said
        self._panel_heard_final = True
        self._panel_result = ""
        self.session.send()
        if not self._panel_open:
            self._open_panel()

    def _send_draft(self, submit: bool = False) -> None:
        """Send the held draft as it stands, into the window it was meant for."""
        target, self._drafting = self._drafting, None
        text = self.session.send(dictate=True)
        self._close_panel()
        if not text:
            return
        if self.on_send and target and self.paste_target != target:
            # The rule `_land` keeps: words meant for one window never land in another.
            self._handed_over(text, "not pasted: you moved to another window")
            self._say("your draft is ready - Paste last puts it where you are", ERROR_FRAMES)
            return
        self._deliver(text, submit=submit)

    def _show_piece(self) -> None:
        self._outcome_until = 0.0
        self._changes_open = False
        kind = kinds.get(getattr(self.session, "refine_kind", kinds.PROMPT))
        self._card_title = f"Still writing this {kind.label.lower()}"
        self._panel_mode = REFINE_PIECE
        self._panel_heard = "Your next hold adds to it."
        self._panel_heard_final = True
        self._panel_result = ""
        self._open_panel()

    def _show_refine_outcome(self, heard: str, landed: str, failed: str = "") -> None:
        self._refine_outcome = {"heard": heard, "landed": landed, "failed": failed}
        self._changes_open = False
        self._panel_mode = REFINE_OUTCOME
        self._panel_heard_final = True
        self._panel_result = ""
        self._panel_failed = False
        self._outcome_until = 0.0 if failed else time.monotonic() + 8.0
        if failed:
            self._card_title = "Pasted as you said it"
            self._panel_heard = "Refine didn’t finish in time."
            self._recover = RECOVER_FRAMES
        else:
            kind = kinds.get(getattr(self.session, "refine_kind", kinds.PROMPT))
            self._card_title = kind.tag.replace("written", "Rewritten", 1)
            profile = getattr(self.session, "profile", None)
            table = getattr(profile, "style_shortcuts", {})
            shortcut = table.get(kind.key, "") if isinstance(table, dict) else ""
            if not isinstance(shortcut, str):
                shortcut = ""
            if shortcut:
                self._card_title += f" · {shortcut}"
            changes = sum(1 for op, *_rest in difflib.SequenceMatcher(
                None, heard, landed).get_opcodes() if op != "equal")
            self._panel_heard = (f"{changes} changes." if changes != 1 else "One change.")
        self._open_panel()

    def _land(self, text: str, failed: str = "", *, request_id: int | None = None) -> None:
        """Put a Refine where it was said, or say why it is somewhere else.

        **This replaces the panel, the Send button and the second action**
        (decisions.md 2026-11-22). Every comparable tool lands a rewrite where the
        cursor is - Wispr Flow's own help says its rewrite "replaces your selection,
        or inserts the result at your cursor" - and the panel that held it here was
        the part of Flow its owner called flaky: it rose over the work, closed when
        that work was clicked, and took a press of its own to do what Type does on
        the release. Nothing is *sent* by landing. The words go into a text box and
        no Enter is pressed, which is the rule Type has always had.

        Three outcomes, and words are lost in none of them:

        - **It came back, and you are where you were:** it is pasted, and the strip
          says what it was written as.
        - **It did not come back** (`failed` is the CLI's reason): what you said is
          pasted as you said it. Wispr Flow does the same, "pastes the original
          dictation instead".
        - **You have moved to another window:** nothing is pasted anywhere. A rewrite
          dropped into a window that was not the one it was written for is the paste
          `inject.paste` exists to refuse. It is kept as what Paste last pastes.
        """
        if self._landing is None:
            return
        expected = self._landing_id if request_id is None else request_id
        if expected != self._landing_gen:
            self._clear_landing()
            return
        target, said = self._landing
        clipboard = self._refine_clipboard
        self._clear_landing()
        if self._drafting is not None:
            # A Refine of a held draft comes back into the draft, not onto the page.
            self.session.draft.set(said if failed else text)
            self._show_draft()
            if failed:
                self._say(_clip("no rewrite - your draft is as it was: " + _reason(failed)),
                          ERROR_FRAMES)
            return
        words = said if failed else text
        kind = kinds.get(getattr(self.session, "refine_kind", kinds.PROMPT))
        if not words.strip():
            self._say(_clip(failed or "nothing came back"), ERROR_FRAMES)
            return
        if self._mac_workspace() and clipboard:
            problem = _copy_to_clipboard(self, words)
            self._handed_over(words, problem or "", copied=True)
            self._say(problem or ("Rewrite failed · Original copied" if failed else COPIED_TEXT))
            return
        if not self._mac_workspace() and not failed and words.strip() == said.strip():
            self._say("Already reads well", LANDED_FRAMES)
            return
        if self.on_send and target and self.paste_target != target:
            # Kept, not pasted: `delivered` with a problem is how the session learns
            # the words left without landing, and what Paste last will paste.
            self._handed_over(words, "not pasted: you moved to another window")
            self._say("your words are ready - Paste last puts them where you are"
                      if failed else
                      f"{kind.tag} - you moved, so Paste last puts it where you are",
                      ERROR_FRAMES)
            return
        continuing = self._refine_outcome is not None and not failed
        self._flash = 0
        self._deliver(words, typed=True)
        if self._mac_workspace():
            run = self.session.paste_run
            if failed:
                self._say("Rewrite failed · Kept your original words", ERROR_FRAMES)
            elif isinstance(run, PasteRun) and run.pastes and run.top.heard:
                self._say(kind.tag, REFINED_UNDO_FRAMES, action="my_words_back", action_label="Undo")
            return
        open_piece = getattr(self.session, "open_piece", None)
        piece = open_piece() if continuing and callable(open_piece) else None
        if isinstance(piece, PasteRun):
            self._refine_outcome = {"heard": said, "landed": words, "failed": ""}
            self._show_piece()
        else:
            self._show_refine_outcome(said, words, failed)

    def _line_height(self, spec) -> int:
        """One line of `spec`, through whatever is drawing.

        Through the painter for `_text_width`'s reason: GDI+ and Tk do not
        agree on metrics, and the one that will lay the glyphs down is the one
        whose line box the band has to be built out of. A bare fixture — and a
        painter that refused — gets `LINE_NOMINAL`, which is what FONT_BODY
        measures here anyway. "Ag" rather than the text itself: a line box is
        the font's, not the string's, and asking per string would make the
        band's height depend on whether the answer happened to contain a
        descender.
        """
        line_hs = vars(self).setdefault("_line_h", {})
        cached = line_hs.get(spec)
        if cached is not None:
            return cached
        h = LINE_NOMINAL
        measure = getattr(self.paint, "measure", None)
        if measure is not None:
            try:
                h = max(1, int(round(measure("Ag", spec)[1])))
            except Exception:
                h = LINE_NOMINAL
        line_hs[spec] = h
        return h

    def _panel_layout(self) -> _Layout:
        """Where the band's rows go this frame, and how tall it therefore is.

        **The band grows with its text**, which is what the artboards do and
        what the fixed 200 px did not: `RESULT_Y` put the result's first line
        at 124, a second line of an 18 px font ended at 160, and the footer
        chips began at 156 — so a two-line refined prompt was drawn *through*
        Copy and Send (`.shots/11-compact-refine-panel.png`). Cutting both
        blocks to two lines was the other half of the same mistake: an Ask
        answer of ten lines showed two, and the Refine result — the text Send
        is about to paste — could not be read before it was sent.

        Top to bottom: the strip, the heard tag where the spec has one, the
        heard block, air, the result tag and block where there is a result,
        and the footer pinned to the band's bottom edge. `PANEL_H` is the
        panel floor, so short blocks keep the artboards' resting proportions;
        compact cards instead hug their summaries and actions.

        The one thing that shrinks it back is the screen: the band grows
        *upward* from the capsule, so the result's line budget is cut to
        whatever fits between the capsule's top and the work area's, rather
        than growing off the top of the display. On a fixture — and on a pill
        parked against the top edge, where nothing would fit anyway — that
        room is the minimum band.
        """
        spec = self._spec()
        w = self._panel_w()
        line_h = self._line_height(FONT_BODY)
        room = max(PANEL_H, int(self.design(self._capsule_y - self.work[1])))
        line_chars = 40 if self._redesign_card() else LINE_CHARS
        heard = _fit(self._panel_heard, line_chars, HEARD_LINES_MAX)
        card = self._redesign_card()
        waiting = not card and bool(self._waiting_line())

        def lay(result_cap: int) -> _Layout:
            result = _fit(self._panel_result, line_chars, result_cap)
            y = 36 if card else STRIP_H + PANEL_PAD
            heard_tag_y = y if not card and spec["heard_tag"] is not None else None
            if heard_tag_y is not None:
                y += TAG_GAP
            heard_y = y
            y += _lines(heard) * line_h
            result_tag_y = None
            if result or waiting:
                y += BLOCK_GAP
                if waiting or (not card and spec["result_tag"] is not None
                               and not self._panel_failed):
                    # The tag's row, which the waiting line borrows while the
                    # CLI is out. Suppressed on a failure for `_draw_panel`'s
                    # reason: "refined as a prompt" over the CLI's last line
                    # would claim a refinement that did not happen.
                    result_tag_y = y
                    y += TAG_GAP
            result_y = y
            if (card and result and self._panel_mode == REFINE_OUTCOME
                    and self._changes_open and self._refine_outcome):
                rows = self._diff_rows(max(1, result_cap))
                result = "\n".join(" ".join(item[1] for item in row) for row in rows)
                y += 16
            y += _lines(result) * line_h
            action_rows = self._card_action_rows() if self._redesign_card() else 1
            # App settings has three fixed-position rows. Other compact
            # cards need only their text and the measured action rows.
            minimum = 0 if card else PANEL_H
            if self._panel_mode == APP_SETTINGS:
                minimum = STRIP_H + PANEL_PAD + 2 * 34 + CHIP_H + FOOT_PAD
            band = max(minimum, y + FOOT_PAD + CHIP_H
                       + (action_rows - 1) * (CHIP_H + 8) + FOOT_PAD)
            footer_y = band - FOOT_PAD - CHIP_H
            copy, send = _chip_rects(footer_y, w)
            return _Layout(band, line_h, heard, heard_tag_y, heard_y,
                           result, result_tag_y, result_y, footer_y,
                           copy, send, edit=_edit_rect(footer_y),
                           close=(w - 30, 8, w - 6, 30))

        out = lay(RESULT_LINES_MAX)
        if out.band_h > room and _lines(out.result) > 1:
            # It does not fit above the capsule. Drop whole lines off the
            # result — the block that grows — rather than let the band leave
            # the screen; `_fit` puts the ellipsis on whatever is left, so the
            # cut says it happened. Floored at one line, because a result
            # block with no rows is a panel that answered nothing.
            over = out.band_h - room
            keep = max(1, _lines(out.result) - -(-over // line_h))
            out = lay(keep)
        return out

    def _redesign_card(self) -> bool:
        return self._panel_mode in CARD_MODES or self._busy_shown()

    def _panel_w(self) -> int:
        return CARD_W if self._redesign_card() else PANEL_W

    def _panel_h(self) -> int:
        """The band's height in the window: 0 with no panel, else the layout's.

        The one number `_sync_shell` needs, and the reason it is a method: the
        band is no longer a constant anybody can read.
        """
        return self._panel_layout().band_h if self._panel_open else 0

    def _open_panel(self) -> None:
        """Raise the band above the primary capsules. Idempotent — a reply that reopens a
        closed panel and a fresh hold that reuses an open one both land here.

        Only the flag and the geometry: the text blocks are their own state,
        cleared by the hold that starts fresh (`_talk_start`) and filled by
        the events that have something to say (`_pump_events`).

        Which is why the idempotence earns its keep now that the band grows
        with its text: a reply landing in an already-open panel comes back
        through here, and the `_sync_shell` at the end sizes the window to the
        answer rather than leaving a ten-line result drawn past the bottom of
        a 234 px window.
        """
        self._surface_focus_seq += 1
        self._dismiss_pill_menu()
        self._panel_open = True
        self._sync_shell()

    def _close_panel(self) -> None:
        """Back to the 192-wide primary pill. Idempotent, for the same reason `quit_app` is:
        Esc, a click outside, a mode switch and Send can all mean the same
        close, and nothing upstream can tell which one ran.
        """
        self._dismiss_pill_menu()
        if not self._panel_open:
            return
        close = CARD_ON_CLOSE.get(self._panel_mode)
        if close is not None:
            getattr(self, close)()
        self._panel_open = False
        self._ask_pending = False
        self._outcome_until = 0.0
        self._changes_open = False
        # The one door, so the one place the session is told a Refine result has gone
        # from the screen (`Session.end_refine`). Without it a Send that does not
        # begin with a hold - the `send` key, the spoken trigger after hands-free
        # dictation - was read as more of a result closed minutes ago, and the CLI was
        # handed the old dictation in front of the new one. After `_panel_send` it is
        # a no-op: delivering the text has already ended it.
        ended = getattr(self.session, "end_refine", None)
        if callable(ended):
            ended()
        self._sync_shell()

    def _dismiss_failure(self) -> None:
        if self._failure_card is not None:
            self._failure_dismissed = self._failure_card["code"]
            self._failure_card = None

    def _notice_visible(self) -> bool:
        # Pin hover already names the destination. Keep unrelated messages
        # and recovery actions visible, and leave the notice timer intact.
        return bool(self._notice) and not (
            self.pinned and ((self._capture_workspace() and not self._hovering)
                             or (self._hover_part == "pin" and self._split_tooltip_visible))
            and self._notice_text == self._pin_line() and not self._notice_action
        )

    def _reserve_flow_window(self, bounds):
        """Keep the pill and its expanding card clear of the Mac side window."""
        if bounds != self._flow_bounds:
            self._flow_bounds = bounds
            self._sync_shell(reposition=True)

    def _sync_shell(self, *, reposition=False) -> None:
        """Resize the one window around the primary capsules: 192×34 alone, 400 wide by
        the band's own height plus 34 with the panel up, one strip and gap taller while
        Lite's copied notice is showing. The band's height is `_panel_h()`,
        not a constant: it is as tall as its text needs (`_panel_layout`).

        The capsule's screen position is the anchor — "the pill never hides
        and never moves" (README) — tracked in `_capsule_off` rather than read
        back off `winfo_*`, which lags the window manager. The band grows
        upward from it, the notice strip above it too, and the result is clamped
        into the monitor's work area on all four edges: the band goes left
        rather than off the right (the mic moves before the panel clips), and
        it stops at the work area's top and bottom rather than at the
        taskbar's face.
        """
        panel_h = self._panel_h()
        if panel_h and self._redesign_card():
            panel_h += CARD_GAP
        notice_h = self._notice_height() + CARD_GAP if self._notice_visible() else 0
        tip_w, tip_h = self._split_tooltip_size()
        if tip_h:
            tip_h += CARD_GAP  # Space between the tooltip and its capsule.
        recording = self._recording()
        meter = self._compact_meter_visible()
        row_w, row_h = (METER_W, METER_H) if meter else (PILL_W, PILL_H)
        w = self._panel_w() if self._panel_open else row_w
        w = max(w, tip_w)
        if self._notice_visible():
            # The window grows around the primary capsules so the strip has
            # room for its sentence.
            w = max(w, self._notice_w)
        h = row_h + panel_h + tip_h + notice_h
        idle = self._idle_bar()
        if idle:
            w, h = IDLE_W, IDLE_H
        # A tooltip can move between controls without resizing the shell.
        # Its Mac mask must move with the text.
        tip = (self._hover_part, tip_w) if tip_h else None
        inset = self._group_inset()
        changed = (recording != self._recording_shape or tip != self._tooltip_shape
                   or inset != self._last_group_inset)
        self._last_group_inset = inset
        self._recording_shape = recording
        self._tooltip_shape = tip
        if not reposition and (w, h) == (self._shell_w, self._shell_h):
            if changed:
                self._mac_reshape()
            return
        # Screen arithmetic is in device pixels — `geometry`, `GetCursorPos`
        # and the monitor rectangles all speak them — so design lengths are
        # converted before they meet it, never after.
        # Off the tracked anchor, never off `winfo_*`: the capsule's top edge
        # is the fixed point of this whole surface — "the pill never hides and
        # never moves" (README) — and the band grows upward from it while the
        # notice grows downward.
        #
        # **Against `self.work`, and this used to be `winfo_screenwidth()`.**
        # On Windows that call reports the *primary* monitor's width, while
        # the pill is placed on the monitor under the pointer, whose rectangle
        # is in virtual-screen coordinates — so on any right-hand monitor
        # `x + w` was trivially greater than it, and opening the panel threw
        # the whole window back onto the primary display. The same read gave
        # the top edge a floor of 0, which is somebody else's monitor when the
        # one in use is above the primary and its `top` is negative.
        left, top, right, bottom = self.work
        dw, dh = self.dev(w), self.dev(h)
        # Keep the row under the pointer as a tooltip, notice or panel
        # changes width. At a desktop edge offset the row inside the shell.
        # The notice strip grows *downward* from a capsule already standing
        # PANEL_BOTTOM_OFFSET above the taskbar, so it is the one thing here
        # that can leave the bottom of the work area — and it did, running
        # under the taskbar with its sentence half-covered. Shifted up by the
        # overflow instead: a capsule that moved a few pixels is a smaller lie
        # than a message nobody can read at all.
        # Keep the full row's origin even when the actual hit area shrinks.
        capsule_off = h - (PILL_H + (IDLE_H if idle else row_h)) / 2
        y = max(top, min(self._capsule_y - self.dev(capsule_off), bottom - dh))
        anchor = self._saved_row_anchor
        if anchor is None:
            anchor = self._shell_xy[0] + self.dev(self._row_x())
        self._saved_row_anchor = None
        x = max(left, min(anchor - self.dev((w - SPLIT_W) / 2), right - dw))
        if self._flow_bounds:
            wx, wy, wr, wb = self._flow_bounds
            limit = wx - self.dev(12) - dw
            if y < wb and y + dh > wy and left <= limit < x < wr:
                self._saved_row_anchor = anchor
                x = limit
        inset = (SPLIT_W - row_w) / 2
        self._row_offset = None if idle else max(-inset, min(self.design(anchor - x), w - SPLIT_W + inset))
        self._shell_w, self._shell_h = w, h
        self._capsule_off = capsule_off
        self._shell_xy = (x, y)
        if self._hidden and self._capture_workspace():
            # A withdrawn row may have shrunk since the tray saved its corner.
            self._home = self._shell_xy
        # Where the capsule actually ended up, which is only where it was when
        # no clamp bit. The anchor has to be re-derived rather than kept, or
        # the next sync grows its band from a capsule that is no longer there
        # and walks the window off the edge the clamp just pulled it back from.
        self._capsule_y = y + self.dev(capsule_off)
        self.geometry(f"{dw}x{dh}+{x}+{y}")
        resize = getattr(self.paint, "resize", None)
        if resize is not None:
            resize(w, h)
        self._mac_reshape()

    def _mac_pieces(self) -> list[tuple]:
        """What of the window is the pill: primary capsules, any panel above them,
        and any notice strip. The same arithmetic
        `_draw`, `_draw_panel` and `_draw_notice` lay those down with."""
        w, h = self._shell_w, self._shell_h
        if (w, h) == (IDLE_W, IDLE_H):
            return [(0, 0, w, h, h / 2, "all")]
        band_h = self._capsule_off
        pieces = []
        ox = self._row_x()
        if self._panel_open:
            pieces.append((0, 0, self._panel_w(), self._panel_h(), 18,
                           "all" if self._redesign_card() else "top"))
        if self._compact_meter_visible():
            pieces.append((*self._meter_origin(), METER_W, METER_H, METER_H / 2, "all"))
        elif self._recording():
            pieces.append((ox, band_h, SPLIT_W, PILL_H, PILL_H / 2, "all"))
        else:
            pieces.extend((ox + x1, band_h + y1, x2 - x1, y2 - y1, PILL_H / 2, "all")
                          for _mode, (x1, y1, x2, y2), _chevron in self._split_rects())
        tip_w, tip_h = self._split_tooltip_size()
        if tip_h:
            tx = self._tooltip_left(tip_w)
            pieces.append((tx, 0, tip_w, tip_h, tip_h / 2, "all"))
        if self._notice_visible():
            notice_h = self._notice_height()
            pieces.append((0, self._notice_top(), w, notice_h, notice_h / 2, "all"))
        return pieces

    def _mac_menu_origin(self, x: int) -> tuple[int, int]:
        """Where the menu's top-left goes on a Mac: its bottom just above the capsule.

        At the pointer, the menu hangs *down* from a pill that stands just above the
        Dock, and AppKit answers a menu that does not fit by scrolling it rather than
        moving it - reported from a Mac (2026-12-06): five rows showing, the rest
        behind a scroll arrow over the Dock. Tk's estimate of the native menu's height
        is close (307 pt asked, 317 drawn for the same rows, measured), and AppKit
        pulls a menu that starts above the screen back onto it, so being a little
        short costs a few points of overlap with the pill and never a scroll arrow."""
        try:
            self._menu.update_idletasks()
            h = int(self._menu.winfo_reqheight())
        except (tk.TclError, AttributeError, TypeError, ValueError):
            return x, getattr(self, "_capsule_y", 0)
        top = self.work[1] if getattr(self, "work", None) else 0
        return x, max(top, int(self._capsule_y) - h - 12)

    def _mac_reshape(self) -> None:
        """On a Mac, cut the window to what is drawn on it (`ui.mac_shape`).

        Without this the pill was a dark rectangle with the capsule painted inside it,
        and a notice made it a wide dark box (reported from a Mac, 2026-12-06): Tk on
        Aqua cannot leave a pixel transparent, so the corners Windows keys out were
        painted in `SHELL`. Re-cut on every resize, since the shape is what changed."""
        # `self.__dict__`, not `getattr`: a pill built without Tk (the suite's
        # `__new__` fixtures) has no interpreter, and Tk's `__getattr__` recurses.
        if sys.platform != "darwin" or "tk" not in self.__dict__:
            return
        if _mac_panelling():
            # Said again on each re-cut: Tk rewrites a window's attributes on its own
            # changes (`-topmost`, a design switch), and the call is cheap.
            self.mac_panel = mac_panel(self, size=(self._shell_w, self._shell_h))
        if not _mac_shaping():
            return
        mac_shape(self, self._mac_pieces(), size=(self._shell_w, self._shell_h))

    def _mac_trace_press(self, effect: str, held: float | None = None) -> None:
        """One `pill` row per left press and release on a Mac (docs/mac-app-plan.md,
        Phase 0). A hold that starts no recording reads the same in the trace whether
        the press never arrived or arrived and was taken for a tap; these rows tell the
        two apart, and `shaped` says which kind of window the press landed on."""
        if sys.platform != "darwin" or self.trace is None:
            return
        fields = {"effect": effect, "shaped": _mac_shaping()}
        if held is not None:
            fields["ms"] = round(held * 1000)
            fields["talking"] = bool(self._press_talking)
            # A press past the drag slop is a drag, neither a hold nor a tap: a 629 ms
            # press logged `talking: false` on a Mac (2026-12-08) and only this says
            # whether that was the reason.
            fields["moved"] = bool(self._press_moved)
        try:
            self.trace("pill", **fields)
        except Exception:  # noqa: BLE001 - a trace row is never worth the gesture
            pass

    def _say_more(self, was_failed: bool = False) -> bool:
        """Is this hold continuing a Refine rather than starting one (step 5)?

        Four conditions, all necessary. **Refine**, because Ask's second hold is a
        reply and Type never opens a panel. **A result already on screen**, because
        without one there is nothing to say more *about* — the first hold of a session
        must behave exactly as it always has. **Not a failed refine**, taken as an
        argument because a failure leaves the CLI's last line standing in the same slot
        and there is nothing there worth extending. And **`session.following_up`**, which
        the session arms when it delivers a refine as a result rather than as a rewrite.

        That last one is why this asks the session instead of tracking its own flag: the
        answer the session gives here (`can_say_more`) is the one it acts on when the
        words are sent, so the heard block appends on exactly the holds whose words go
        to the CLI together. A surface that kept its own copy would be able to say
        "extending" while the CLI was asked cold, which is the exact mismatch step 5
        exists to close. (It read `session.following_up` until 2026-11-22; that flag
        also means "follow up" and "bring back my last prompt".)

        `was_failed` is passed in rather than read because the caller clears the flag on
        the line before asking — read it here and the answer would always be "no".
        """
        if self._panel_mode != REFINE or not self._panel_result:
            return False
        if was_failed:
            return False
        # The session's own answer to "is the next hold more of this result", and the
        # one it will act on when the words are sent (`Session.can_say_more`). `is
        # True`, because a fixture's Mock answers every attribute with something truthy.
        return getattr(self.session, "can_say_more", False) is True

    def _panel_click(self, e) -> None:
        """A press in the band: the only live things there are the strip's
        close, the footer's Copy, Send when the mode has one, and Ask's
        Continue in Flow.

        Off the layout, not off the module constants: the footer travels with
        the band's bottom edge, so the rects a tall panel drew its chips at
        are the only rects a press on them can be tested against.
        """
        x, y = self.design(e.x), self.design(e.y)
        layout = self._panel_layout()
        if self._redesign_card():
            if _hit(layout.close, x, y):
                self._close_panel()
                return
            for action, rect in self._card_action_rects(layout.footer_y).items():
                if _hit(rect, x, y):
                    self._run_card_action(action)
                    return
            return
        eye = self._eye()
        if _hit(layout.close, x, y):
            self._close_panel()
        elif eye is not None and _hit(self._eye_rect(layout, eye[1]), x, y):
            self._click_eye()
        elif _hit(layout.copy, x, y):
            self._copy_result()
        elif self._can_edit() and layout.edit and _hit(layout.edit, x, y):
            self._open_editor()
        elif self._spec()["send"] and _hit(layout.send, x, y):
            self._panel_send()
        elif (self._spec().get("decline")
              and _hit(self._decline_bounds(layout.footer_y), x, y)):
            if self._busy_shown():
                self.session.choose_busy("copy")
            else:
                self._answer_job(-1)
        elif (self._spec().get("insert")
              and _hit(self._insert_bounds(layout.footer_y), x, y)):
            self._insert_answer()
        elif (self._spec().get("continue")
              and _hit(_continue_rect(layout.footer_y), x, y)):
            self._continue_in_flow()

    def _can_edit(self) -> bool:
        """Whether this panel's footer draws an Edit chip at all.

        Refine only, and it asks the panel's spec rather than `session.mode` — for the
        reason `_spec` gives: a mode switch closes the band, and an answer arriving after
        one still draws as the mode the panel was raised for. Testing the live mode
        instead would put an Edit chip on a panel that is really an Ask's, drawn over
        somebody else's conversation.

        Keyed off `send` so "the modes holding one prompt worth correcting" stays a
        single fact rather than a mode list that can drift from `PANEL_SPEC`.
        """
        return (bool(self._spec()["send"])
                and self._panel_mode not in (DRAFTING, JOB, FAILURE)
                and not self._busy_shown())

    def _draw_edit_chip(self, layout: _Layout) -> None:
        """The Edit chip, in the same chip paint Send and Copy get.

        Drawn from `_can_edit` rather than from the layout's own `edit` field so the draw
        and the click cannot disagree: the rect exists on every layout — the footer
        travels with the band, so its geometry is known before the mode is consulted —
        and what varies is whether a chip is drawn there at all.
        """
        if not self._can_edit() or layout.edit is None:
            return
        x1, y1, x2, y2 = layout.edit
        c = self.canvas
        _round_rect(c, x1, y1, x2, y2, (y2 - y1) / 2, fill=CHIP, outline=SEAM)
        c.create_text(
            (x1 + x2) // 2, (y1 + y2) // 2, text=EDIT_LABEL, fill=TEXT,
            font=FONT_CHIP)

    def _open_editor(self) -> None:
        """The hand editor as its own window over the panel (one-surface.md step 3).

        `Session.begin_edit` / `commit_edit` / `cancel_edit` are the seam and already do
        the P4 learning — a typed correction is learned exactly as a spoken one is. All
        this adds is the box, which is why the port is small: the shipped editor's logic
        is not being moved, only its window.

        **A Toplevel and not a widget in this one, and that is forced.** This window is a
        layered, GDI+-composited surface: it shows the bitmap Windows was handed and
        nothing else, so a `tk.Text` inside it would simply not be on screen. A window of
        its own is drawn by Tk, in front. The shipped surface hit the same wall and the
        same answer — decisions.md, "the shipped surface cannot be composited: it contains
        a text editor".

        Deliberately **not** `_no_activate`, unlike every other window this surface
        opens. This is the one that has to take the keyboard; that is its entire reason
        for existing.

        Nothing is drawn on a canvas here and no chip is composited. The box is opaque
        Tk, styled with the same palette, and it is up for a handful of seconds a year —
        which is exactly the trade the shipped surface made, and the reason that surface
        kept a seam it could have done without.
        """
        # A completed Refine can outlive the session draft. Keep the edit
        # with the displayed result so the next dictation starts clean.
        initial = self._panel_text() if self._panel_open and self._panel_mode == REFINE else ""
        text = self.session.begin_edit(initial=initial) if initial else self.session.begin_edit()
        if text is None:
            return  # refused, and the session said why in a note

        shell = self._editor_win = tk.Toplevel(self)
        _bare_window(shell)
        shell.attributes("-topmost", True)
        shell.configure(bg=SHELL)
        #: The font the panel's own text uses. A `tk.Text` left at the system default
        #: would be a second type size inside a surface that has exactly one.
        #: The ring and the padding are pixels and go through `self.dev`; `width` and
        #: `height` are characters and lines of that font, which carries the scale
        #: itself, so they are left as counts — scaled as well, they would square it.
        box = self._editor = tk.Text(
            shell, bg=SHELL, fg=TEXT, insertbackground=TEXT, relief="flat",
            highlightthickness=self.dev(1), highlightbackground=RING_OUTER,
            highlightcolor=RING_OUTER, wrap="word",
            font=scaled_font(FONT_BODY), undo=True,
            padx=self.dev(8), pady=self.dev(8), width=44, height=9,
        )
        box.pack(fill="both", expand=True)
        box.insert("1.0", text)
        # Escape cancels, Ctrl+Enter commits. A bare Enter stays a newline: a prompt is
        # not one line, and the buttons below are the discoverable way out.
        box.bind("<Escape>", lambda _e: (self._close_editor(commit=False), "break")[1])
        box.bind("<Control-Return>", lambda _e: (self._close_editor(commit=True), "break")[1])
        if sys.platform == "darwin":
            # Command-Return is the Mac's "commit" (Mail, Messages, every sheet); Tk
            # Aqua names the key Command. Control-Return still works, unadvertised.
            box.bind("<Command-Return>",
                     lambda _e: (self._close_editor(commit=True), "break")[1])
        #: Focus goes in at the end, not the start: the correction a person is making is
        #: almost always at the end of the text, and dropping a caret at offset 0 means
        #: they press End first on every single correction.
        box.mark_set("insert", "end-1c")
        self._editor_note("Esc leaves it as it was  ·  "
                          + ("⌘Return" if sys.platform == "darwin" else "Ctrl+Enter")
                          + " keeps your edits")
        shell.update_idletasks()
        if sys.platform == "darwin":
            # A frameless Aqua Toplevel may stay at its 1×1 creation size
            # unless given explicit geometry. Include the action row before
            # measuring and keep the editor above the anchored capsules.
            left, top, right, bottom = self.work
            w = min(right - left, max(self.dev(480), int(shell.winfo_reqwidth())))
            h = min(bottom - top, max(self.dev(232), int(shell.winfo_reqheight())))
            x = self._shell_xy[0] + (self.dev(self._shell_w) - w) // 2
            x = max(left, min(x, right - w))
            # The expanded panel floats above ordinary Tk windows. Stay
            # outside its whole frame, even when it touches the screen top.
            sx, sy = self._shell_xy
            gap = self.dev(8)
            y = sy - gap - h
            if y < top:
                y = min(bottom - h, max(top, sy))
                if sx + self.dev(self._shell_w) + gap + w <= right:
                    x = sx + self.dev(self._shell_w) + gap
                elif sx - gap - w >= left:
                    x = sx - gap - w
                else:
                    y = min(bottom - h, sy + self.dev(self._shell_h) + gap)
            shell.geometry(f"{w}x{h}+{x}+{y}")
            shell.deiconify()
            shell.lift()
            shell.update_idletasks()
            box.focus_force()
            box.see("insert")
        else:
            box.focus_set()
        bring_forward(toplevel_hwnd(shell))

    def _editor_note(self, message: str) -> None:
        """The row under the box: Cancel, the message, and Done.

        Three things on one row and no more. The message is why Escape and Ctrl+Enter are
        worth knowing at all — but the buttons are the way out, because a shortcut a
        person has to already know is not a way out.
        """
        row = tk.Frame(self._editor_win, bg=SHELL)
        row.pack(fill="x", padx=self.dev(8), pady=(0, self.dev(8)))
        tk.Label(row, text=message, bg=SHELL, fg=MUTED, anchor="w",
                 font=scaled_font(FONT_TAG)).pack(side="left")
        # Aqua paints the native button face regardless of bg. Let it
        # choose the matching label color in light and dark appearances.
        native = sys.platform == "darwin"
        tk.Button(
            row, text="Cancel",
            **({} if native else dict(bg=CHIP, fg=CODE, relief="flat", bd=0)),
            font=scaled_font(FONT_CHIP), cursor="hand2", takefocus=0,
            command=lambda: self._close_editor(commit=False),
        ).pack(side="right", ipadx=self.dev(10), ipady=self.dev(3))
        tk.Button(
            row, text="Done",
            **({} if native else dict(bg=PRIMARY_FILL, fg=PRIMARY_TEXT, relief="flat", bd=0)),
            font=scaled_font(FONT_CHIP_PRIMARY), cursor="hand2", takefocus=0,
            command=lambda: self._close_editor(commit=True),
        ).pack(side="right", padx=(0, self.dev(6)), ipadx=self.dev(10), ipady=self.dev(3))

    def _close_editor(self, commit: bool) -> None:
        """Close the box, committing or discarding, and take the edit seam back.

        The window is destroyed before the session is told, not after: `commit_edit`
        emits a note and a trace line, and a caller that ran them while a Toplevel was
        still up would have the panel redraw under a window that is about to vanish.
        Either order works visually; this one cannot leave an orphaned Toplevel if the
        session raises.
        """
        box, win = getattr(self, "_editor", None), getattr(self, "_editor_win", None)
        text = box.get("1.0", "end-1c") if box is not None else ""
        self._editor = self._editor_win = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass
        if commit:
            self.session.commit_edit(text)
            if self._panel_open and self._panel_mode == REFINE:
                # Copy and Send both read the displayed result. Never send
                # the pre-edit text or fall back to it after deleting all.
                self._panel_result = text
                self._panel_failed = False
                if not text:
                    self._panel_heard = ""
            self._offer_latest_correction()
        else:
            self.session.cancel_edit()
        self._sync_shell()

    def _panel_text(self) -> str:
        """What Copy copies and Refine's Send pastes: the result, unless the
        CLI failed — then the raw dictation, because unrefined text beats no
        text (States.dc.html)."""
        if self._panel_failed:
            return self._panel_heard
        return self._panel_result or self._panel_heard

    def _copy_result(self) -> None:
        """The Copy chip: the answer, or the question if that is all there is.

        "Copy leaves the panel up" (Refine.dc.html) — it changes nothing but
        the clipboard. The borrow is ui.py's one clipboard transaction, shared
        rather than copied.
        """
        text = self._panel_text()
        if not text:
            return
        if _copy_to_clipboard(self, text):
            self._flash = FLASH_FRAMES

    def _insert_label(self) -> str:
        if not self.paste_target or self.lite:
            return INSERT_LABEL
        app = self.pinned_name if self.pinned else getattr(self.session, "target_app", "")
        if not isinstance(app, str) or not app:
            return INSERT_LABEL
        name = app[:-4] if app.lower().endswith(".exe") else app
        suffix = " (pinned)" if self.pinned else ""
        limit = _continue_rect(0)[0] - _insert_rect(0)[0] - 20
        while len(name) > 1 and self._text_width(f"Insert → {name}{suffix}", FONT_CHIP) > limit:
            name = name[:-2] + "…"
        return f"Insert → {name}{suffix}"

    def _insert_bounds(self, y: int) -> tuple:
        left, top, right, bottom = _insert_rect(y)
        width = self._text_width(self._insert_label(), FONT_CHIP) + 14
        return left, top, max(right, left + width), bottom

    def _insert_answer(self) -> None:
        """The Insert chip (decisions.md 2026-11-24): the answer goes where a Refine
        lands - the window you were working in, or the pinned one - by the same door
        every paste takes. The card stays: it is closed by its own mark, as before."""
        text = (self._panel_result or "").strip()
        if not text:
            self._say("nothing to insert yet - the answer has not come back")
            return
        self._deliver(text)
        if not self._flash:
            self._say("answer inserted", LANDED_FRAMES)

    # -- hand-off jobs ---------------------------------------------------------

    def _jobs(self):
        """The session's jobs, or None for a session that has none (a fixture)."""
        from .jobs import Jobs
        # `__dict__`, not `getattr`: a drawing fixture built without a session has
        # none, and Tk's own `__getattr__` recurses forever looking for one.
        session = self.__dict__.get("session")
        jobs = getattr(session, "jobs", None) if session is not None else None
        return jobs if isinstance(jobs, Jobs) else None

    def _jobs_waiting(self) -> list:
        jobs = self._jobs()
        return jobs.waiting() if jobs is not None else []

    def _job_shown(self):
        jobs = self._jobs()
        return jobs.get(self._job) if jobs is not None and self._job is not None else None

    def _job_news(self, num: str) -> None:
        """A job moved (`Session._job_changed`): bring its card up when it needs you or
        has finished, unless you are talking - the mark on the pill waits for a tap."""
        from .jobs import DONE, NEEDS_YOU
        jobs = self._jobs()
        try:
            job = jobs.get(int(num)) if jobs is not None else None
        except ValueError:
            job = None
        if job is None:
            return
        showing = self._panel_open and self._panel_mode == JOB
        if showing and self._job == job.num:
            self._show_job(job)
            return
        if job.state not in (NEEDS_YOU, DONE):
            return
        self._say(f"{job.agent} needs you" if job.state == NEEDS_YOU
                  else f"{job.agent} finished a job")
        talking = getattr(self.session, "state", None) == State.LISTENING
        if not talking and (not self._panel_open or showing):
            self._show_job(job)

    def _show_job(self, job) -> None:
        """Put `job` on the card: where it stands, and what it wants or what it did."""
        from .jobs import DONE, NEEDS_YOU, WORKING
        self._reset_refine_card_state()
        self._job = job.num
        self._panel_mode = JOB
        where = {NEEDS_YOU: "needs you", WORKING: "working", DONE: "done"}.get(
            job.state, job.state)
        self._panel_heard = f"{job.agent} - {job.title} - {where}"
        self._panel_heard_final = True
        q = job.question
        self._card_title = q.title if q is not None else f"{job.agent} {where}"
        if q is not None:
            agent = "Claude Code" if job.agent == "claude" else job.agent
            self._panel_heard = f"{q.detail} {agent} waits for you." \
                if q.detail else f"{agent} waits for you."
            body = ""
        elif job.state == WORKING:
            body = job.doing or "working on it"
        else:
            body = job.text.strip() or job.reason or where
        self._panel_result = body
        self._panel_failed = False
        if not self._panel_open:
            self._open_panel()

    # -- an Ask waiting for a busy session -------------------------------------

    def _busy_shown(self) -> bool:
        """Whether the card is an Ask waiting for a busy session (`Session.waiting_on`)."""
        from .sessions import Open
        session = self.__dict__.get("session")
        return (self._panel_mode == CONVERSE
                and isinstance(getattr(session, "waiting_on", None), Open))

    def _busy_news(self, text: str) -> None:
        """The question started or stopped waiting for a busy session."""
        if not text:
            # Asked now, one way or another: the waiting sentence goes, and the card's
            # own "asking via ..." line stands until the answer replaces it.
            if self._panel_result == self._busy_text:
                self._panel_result = ""
            return
        self._reset_refine_card_state()
        self._panel_mode = CONVERSE
        self._card_title = "Still answering your last question"
        self._panel_heard = "Ask again when it’s done, or stop it now."
        self._panel_heard_final = True
        self._panel_failed = False
        self._panel_result = self._busy_text = ""
        if not self._panel_open:
            self._open_panel()

    def _send_label(self) -> str:
        if self._panel_mode == FAILURE and self._failure_card is not None:
            return self._failure_card["fix"]["label"]
        return CARD_PRIMARY_LABEL.get(self._panel_mode, "Stop it" if self._busy_shown() else "Send")

    def _decline_label(self) -> str:
        return NOT_LABEL

    def _decline_bounds(self, y: int) -> tuple:
        """The second answer's chip, beside Copy and as wide as its label."""
        left, top, right, bottom = _insert_rect(y)
        width = self._text_width(self._decline_label(), FONT_CHIP) + 14
        return left, top, max(right, left + width), bottom

    def _answer_job(self, index: int) -> None:
        """Go ahead (the first option) or Not this (the last), for the job shown."""
        job = self._job_shown()
        q = job.question if job is not None else None
        if q is None or not q.options:
            return
        self.session.answer_job(job.num, q.options[index].id)
        self._show_job(job)

    def _continue_in_flow(self) -> None:
        """Ask's footer chip: the conversation, carried on in Flow Home's
        Conversations page — every turn of it, a box to type the next question
        in, and the notes. The panel goes down behind it: the page is where the
        exchange is now, and two copies of one answer is one too many."""
        self._close_panel()
        self._open_home("ask")

    def _failure_primary(self) -> None:
        card = self._failure_card
        if card is not None:
            self._run_card_action(card["fix"]["action"])

    def _job_primary(self) -> None:
        self._answer_job(0)

    def _panel_send(self) -> None:
        """The footer Send: paste the result into `paste_target`, and close.

        The mechanism is Refine's flow — paste the refined text where the user
        was, through the same `on_send` contract item 1 pasted drafts through,
        target included, and the Lite clipboard when there is no handler.
        `_panel_text` is what "Send still works" means on a failed refine:
        the raw dictation goes, because unrefined text beats no text. Ask's
        footer has no Send (Ask.dc.html), and Type never opens the panel.
        """
        primary = CARD_PRIMARY.get(self._panel_mode)
        if primary is not None:
            getattr(self, primary)()
            return
        if self._busy_shown():
            self._run_card_action("busy_stop")
            return
        text = self._panel_text()
        if text:
            if sys.platform == "darwin" and self.on_send and not self.lite:
                from .windows_mac import restore_panel_target

                restore_panel_target(self.paste_target)
            self._deliver(text)
        self._close_panel()

    def _outside_click_now(self) -> bool:
        """One frame's answer to "did the user just click somewhere that is
        not this window". Polled only while the panel is open.

        A NOACTIVATE window is never told it lost focus — it never had it —
        so click-outside is a poll, not an event: the left button's up→down
        edge with the cursor outside our rect. Two read-only Win32 calls a
        frame, and Lite does not ask — no target awareness there, and
        `_user32` is `_NoHands`.

        **Every length here is a device length.** `GetCursorPos` answers in
        device pixels and so does the tracked anchor, but `_shell_w` and
        `_shell_h` are the *design* sizes this module writes everything in —
        so the rect being tested was the window scaled down by `k`. At 300 %
        that is a third of the real window, and a click in the right or lower
        two-thirds of an open panel read as a click outside it and closed the
        panel under the pointer. `_shell_xy` rather than `winfo_rootx`, for
        the reason `_shell_xy` exists: `winfo_*` lags a `geometry` call, and
        this runs every frame.
        """
        if self.lite:
            return False
        down = bool(_user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000)
        was, self._outside_was_down = self._outside_was_down, down
        if not down or was:
            return False
        pt = _POINT()
        _user32.GetCursorPos(ctypes.byref(pt))
        x, y = self._shell_xy
        return not (x <= pt.x < x + self.dev(self._shell_w)
                    and y <= pt.y < y + self.dev(self._shell_h))

    # -- the drawing ---------------------------------------------------------

    def _ring_colour(self) -> str:
        """This frame's ring, or "" for none at rest.

        The flash outranks the state, because an error is true regardless of
        which state raised it — the same layering ui.py's `accent` gives. The
        two fallbacks that are not session states come next (States.dc.html):
        the mic's persistent red, then the launch notice's one orange. A
        disarmed pill is at rest whatever the session thinks: capture is off,
        and a ring would claim otherwise.
        """
        if self._flash:
            return ERROR
        if self._recover:
            return RECOVER
        if self._mic_gone:
            return ERROR
        if getattr(self.session, "opening_mic", False) is True:
            return ""
        loading = bool(getattr(self.session.asr, "loading", False))
        if loading and self._capture_wanted():
            return ""
        if self.armed:
            state = RING.get(self.session.state, "")
            if state:
                return state
            if self.session.capturing:
                # Open and hearing a silent room. `LISTENING` means speech was
                # *detected*, so without this the pill looked identical
                # whether it was holding the microphone open or doing nothing
                # at all — which is what made a muted mic impossible to tell
                # from a dead application.
                #
                # **Above `loading`, and that ordering is the whole point.**
                # The models take about eighteen seconds to come off disk
                # here, which is exactly the window somebody spends finding
                # out whether the thing works — and with loading on top, every
                # hold in that window answered "loading" to the question "is
                # my microphone on". Both facts are true; this is the one
                # being asked.
                return HEARING
        if loading:
            # The models, coming off disk. `session.activity` already calls
            # this "loading the model" for the shipped surface; this is the
            # same fact in the only vocabulary this one has, and it is the
            # answer to "why did my first hold do nothing".
            return WAITING
        if self._jobs_waiting():
            # A hand-off job is waiting for you (`flow/jobs.py`): the launch notice's
            # orange, which on this pill has always meant "look at me", and a tap opens
            # what it wants. Below everything live, so a hold still shows as a hold.
            return RECOVER
        # A disarmed pill is at rest whatever the session thinks: capture is
        # off, and a ring would claim otherwise.
        return ""

    def _glyph_tint(self) -> str:
        """This frame's mic tint: the mode's hue — or red, while the mic is
        the thing that is wrong (gen.py's `mic(mode if not slash else state)`)."""
        if self._mic_gone:
            return RECOVER if self._recover else ERROR
        return MODE_TINT.get(self.session.mode, TEXT)

    def _recording(self) -> bool:
        return bool(self.armed and self.session.capturing
                    and (self._press_talking or self._handsfree))

    def _idle_wave_heights(self) -> tuple[float, float, float, float]:
        phase = (self._wave_phase / 24.0) * 2.0 * math.pi
        return tuple(
            round(2.0 + 2.0 * (1.0 + math.sin(phase - i * 0.95)), 1)
            for i in range(4)
        )

    def _live_meter(self) -> tuple[int, ...]:
        """Quantize to drawn pixels with a continuous traveling wave."""
        if not self._recording():
            return ()
        level = self._meter_level if getattr(self.session, "hearing", True) else 0.0
        phase = (self._wave_phase / 24.0) * 2.0 * math.pi
        envelope = (0.35, 0.55, 0.78, 0.92, 1.0, 0.96, 1.0, 1.0, 1.0, 0.96, 1.0, 0.92, 0.78, 0.55, 0.35)
        out = []
        for i, env in enumerate(envelope):
            wave = 0.55 + 0.45 * math.sin(phase - i * 0.55)
            if level > 0.0:
                out.append(1 + round(level * 11.0 * env * wave))
            else:
                out.append(1 + (1 if wave > 0.88 else 0))
        return tuple(out)

    def _draw_key(self) -> tuple:
        """Everything `_draw` and its helpers read, as one comparable value.

        The frame repainted whether or not anything had moved: `delete("all")`,
        every item back, and a whole bitmap through `UpdateLayeredWindow`,
        thirty times a second for as long as Flow is open. Measured here at
        300 % — 0.78 ms a frame with the pill alone and **4.53 ms with the
        panel open**, 15 % of the 30 ms budget, all of it spent drawing the
        same picture as last time. `Pill._draw_key` (flow/ui.py:4973) is the
        shipped surface's answer to exactly this, and decisions.md's
        "composited, not painted" says the choice reopens if compositing's
        frame cost ever shows up. It showed up.

        Built from the same reads the drawing makes, under the same guards, so
        a fixture that can be drawn can be keyed:

          `_ring_colour` folds the flash, the mic, the recover countdown, the
          session state, `capturing` and `asr.loading` into one colour — which
          is all the ring is; `_glyph_tint` folds `_mic_gone` and the mode into
          the other. `_flash` and `_recover` ride along as booleans anyway,
          because they are countdowns and the frame they reach zero on is a
          frame that changes.

          `_draw_panel` reads `_panel_mode` (through `_spec`), the session's
          `workspace`, both heard fields, the result and `_panel_failed`;
          `_draw_notice` reads `_notice_text` and the two shell dimensions.

        The shell size is in here for a second reason: it is also how a
        resize invalidates itself. `_sync_shell` only ever reaches the painter
        after `(w, h)` has changed, and it recreates the bitmap when it does —
        so the frame after a resize is a frame whose key has already moved,
        and no second mechanism is needed to force the redraw. A remapped
        window is the case the key *cannot* see, and `show_from_tray` clears
        it by hand for the reason `_open_box` binds `<Map>`.
        """
        session = self.session
        return (
            self._ring_colour(), self._glyph_tint(), self._live_meter(),
            self._click_utterance, self._handsfree, self._compact_meter_visible(), self._meter_mode(),
            self._mic_gone, bool(self.pinned),
            bool(self._flash), bool(self._recover),
            self._panel_open, self._panel_mode,
            self._panel_heard, self._panel_heard_final,
            self._panel_result, self._panel_failed, self._card_title, self._changes_open,
            bool(self._notice), self._notice_text, self._notice_w,
            self._notice_action, self._notice_action_label,
            self._shell_w, self._shell_h, self._split, self._hover_part, self._idle_bar(),
            self._idle_wave_heights() if self._idle_bar() else (),
            self._drafting is not None,
            # The two the drawing reads off the session directly: the strip
            # prints the workspace, and the mode is what `_glyph_tint` has
            # already folded in — kept separate because a mode with no tint of
            # its own would otherwise be a mode change nothing could see.
            getattr(session, "workspace", "") or "",
            getattr(session, "mode", DICTATE),
            # The tag over a Refine result, and the line that stands in for it
            # while the CLI is out - whose seconds are the one thing here that
            # moves on its own, once a second, for as long as a call is waiting.
            self._result_tag(), self._waiting_line(), self._eye(),
            self._row_offset, self._group_inset(),
            self._split_tooltip(), self._busy_shown(),
            self._app_settings_rows() if self._panel_mode == APP_SETTINGS else None,
            (self.paste_target, self.pinned_name, getattr(session, "target_app", ""))
            if self._panel_open else None,
        )

    def _draw(self) -> None:
        """Draw the whole window onto `self.canvas`. Pure: state in, shapes out.

        Tested headless against a recording fake, exactly as `Pill._draw` is —
        which is why every attribute this reads that a fixture does not set is
        a class-level default above.
        """
        c = self.paint
        c.delete("all")
        if not self._panel_open:
            self._draw_split(c)
            if self._notice_visible():
                self._draw_notice(c)
            self._present()
            return
        if self._panel_open:
            # Sized before it is drawn, and this is the whole of "the window
            # fits what is on it": the band's height is its text's, and the
            # text changes on a partial, on the release's draft, on a reply
            # and on a CLI failure. Syncing here rather than at each of those
            # four is one place that cannot be forgotten — and `_sync_shell`
            # no-ops unless the size actually moved, so a resting frame pays
            # nothing.
            self._sync_shell()
            layout = self._panel_layout()
            self._draw_panel(c, layout)
            self._draw_split(c, sync_shell=False)
            if self._notice_visible():
                self._draw_notice(c)
            self._present()
            return

    def _meter_mode(self):
        if self._click_window is not None:
            return REFINE if self._click_window.capture_mode == "notes" else CONVERSE
        return DICTATE if self._handsfree else self.session.mode

    def _draw_compact_meter(self, c):
        x, y = self._meter_origin()
        mid = y + METER_H / 2
        _round_rect(c, x, y, x + METER_W, y + METER_H, METER_H / 2, fill="#101012", outline="")
        if self._finishing():
            c.create_text(x + METER_W / 2, mid, text="Finishing…", font=FONT_CHIP, fill=TEXT)
            return
        mode = self._meter_mode()
        notes = mode == REFINE and self._mac_workspace()
        tint = NOTES_TINT if notes else HEARING if mode == DICTATE else MODE_TINT[mode]
        if self._drafting is not None:
            glyphs.draft(c, x + 8, mid - 7, TEXT, size=14)
        elif self.pinned or self._hover_part == "pin":
            glyphs.pin(c, x + 8, mid - 7, TEXT, size=14)
        elif notes:
            glyphs.notebook(c, x + 8, mid - 7, tint, size=14)
        elif mode == REFINE:
            glyphs.edit(c, x + 8, mid - 7, tint, size=14)
        elif mode == CONVERSE:
            glyphs.mode(c, x + 8, mid - 7, tint, CONVERSE, size=14)
        else:
            glyphs.mic(c, x + 9, mid - 8, tint, size=12)

        stop = self._handsfree or self._click_utterance
        levels = self._live_meter()
        for i, level in enumerate(levels[1:-1] if stop else levels):
            bar = x + 30 + i * (4 if stop else 5)
            half = min(9, level) - .5
            c.create_line(bar, mid - half, bar, mid + half, width=1.25,
                          capstyle=tk.ROUND, fill=tint)
        if stop:
            cx = x + METER_W - 15
            c.create_oval(cx - 10, mid - 10, cx + 10, mid + 10, fill=TEXT, outline="")
            _round_rect(c, cx - 4, mid - 4, cx + 4, mid + 4, 2, fill=SHELL, outline="")

    def _draw_recording(self, c, x, y) -> None:
        """One active mode with a fixed pin and room for the level meter."""
        mode = DICTATE if self._handsfree else self.session.mode
        tint = MODE_TINT[mode]
        _capsule(c, x, y, x + SPLIT_W, y + PILL_H, fill=SHELL, outline="")
        _capsule_ring(c, x, y, x + SPLIT_W, y + PILL_H, self._ring_colour() or RING_OUTER)
        if mode == DICTATE:
            glyphs.mic(c, x + 7, y + 8, tint)
        elif mode == REFINE:
            glyphs.edit(c, x + 5, y + 8, tint, size=18)
        else:
            glyphs.mode(c, x + 5, y + 8, tint, CONVERSE, size=18)
        if self._drafting is not None:
            glyphs.draft(c, x + 27, y + 10, MUTED, size=14)
        elif not self.lite:
            self._draw_pin(c, x, y, tint)
        for i, height in enumerate(self._live_meter()):
            bar = x + 50 + i * (4 if self._click_utterance else 5)
            c.create_rectangle(bar, y + 17 - height, bar + 3, y + 17 + height,
                               fill=HEARING, outline="")
        if self._click_utterance:
            _capsule(c, x + 113, y + 4, x + 188, y + 30, fill=CHIP, outline="")
            _round_rect(c, x + 121, y + 12, x + 131, y + 22, 2, fill=tint, outline="")
        name = {DICTATE: "Dictate", REFINE: "Refine", CONVERSE: "Ask"}[mode]
        if self._click_window is not None:
            name = "Notes" if self._click_window.capture_mode == "notes" else "Ask"
        c.create_text(x + 157, y + 17, text=name, font=FONT_CHIP, fill=tint)

    def _draw_pin(self, c, x, y, tint) -> None:
        hovered = self._hover_part == "pin"
        if hovered:
            _capsule(c, x + 23, y + 7, x + 43, y + 27, fill=CHIP, outline="")
        colour = tint if self.pinned else TEXT if hovered else MUTED
        glyphs.pin(c, x + 26, y + 9, colour, slash=not self.pinned, size=16)

    def _draw_mac_groups(self, c, x, y):
        part = self._hover_part
        groups = self._split_rects()
        origin = x + groups[0][1][0]
        noca_shown = self._noca_pill_shown()
        noca_mgr = self._noca_manager() if noca_shown else None
        noca_snap = noca_mgr.snapshot() if noca_mgr is not None else {}
        noca_status = (noca_snap.get("task") or {}).get("status", "")
        noca_active = bool(noca_snap.get("busy") or getattr(self, "_noca_continuous_active", False))
        for mode, (left, _, right, bottom), _ in groups:
            if mode == "noca":
                ring = WAITING if noca_status == "awaiting_input" else (
                    self._ring_colour() if noca_active else "")
            else:
                ring = self._ring_colour() if self.session.mode == mode else ""
            _capsule(c, x + left, y, x + right, y + bottom, fill=MAC_PILL_FILL, outline="")
            _capsule_ring(c, x + left, y, x + right, y + bottom, ring or "#444444")

        if part in MAC_CONTROL_X and (part != "noca" or noca_shown):
            centre = origin + MAC_CONTROL_X[part]
            radius = 11 if part in ("pin", "draft") else 14
            _capsule(c, centre - radius, y + 17 - radius, centre + radius, y + 17 + radius,
                     fill="#292929", outline="")

        ink = MAC_PILL_INK
        glyphs.mic(c, origin + MAC_CONTROL_X[DICTATE] - 7, y + 8,
                   ERROR if self._mic_gone else ink, slash=self._mic_gone)
        if self._drafting is not None:
            glyphs.draft(c, origin + MAC_CONTROL_X["draft"] - 8, y + 9, ink, size=16)
        elif not self.lite:
            tint = self._glyph_tint() if self.pinned else ink if part == "pin" else "#B5B5B8"
            glyphs.pin(c, origin + MAC_CONTROL_X["pin"] - 7, y + 10, tint, size=14)
        glyphs.mode(c, origin + MAC_CONTROL_X[CONVERSE] - 9, y + 8, ink, CONVERSE, size=18)
        mid = origin + MAC_CONTROL_X[f"{CONVERSE}-menu"]
        c.create_line(mid - 4, y + 19, mid, y + 15, mid + 4, y + 19, width=1.5, fill=ink)
        glyphs.draft(c, origin + MAC_CONTROL_X["notes"] - 9, y + 8, ink, size=18)
        if noca_shown:
            noca_ink = WAITING if noca_status == "awaiting_input" else (
                self._glyph_tint() if noca_active else ink)
            glyphs.agent(c, origin + MAC_CONTROL_X["noca"] - 9, y + 8, noca_ink, size=18)

    def _draw_split(self, c, *, sync_shell: bool = True) -> None:
        if sync_shell:
            self._sync_shell()
        if self._idle_bar():
            grouped = bool(self._mac_workspace())
            _round_rect(c, 0, 0, IDLE_W, IDLE_H, IDLE_H / 2,
                        fill=MAC_PILL_FILL if grouped else "#292932", outline="#555560")
            # Four strokes echo the app icon as a continuous Flow wave with purple crest.
            heights = self._idle_wave_heights()
            crest = max(range(len(heights)), key=lambda i: heights[i])
            for i, (x, height) in enumerate(zip((14, 18, 22, 26), heights)):
                c.create_line(x, (IDLE_H - height) / 2, x, (IDLE_H + height) / 2,
                              width=1.5, capstyle=tk.ROUND,
                              fill="#bb94ff" if i == crest else "#efeff4")
            return
        ox = self._row_x()
        oy = self._capsule_off
        lines = self._split_tooltip()
        if lines:
            tip_w, tip_h = self._split_tooltip_size()
            tx = self._tooltip_left(tip_w)
            if self._mac_workspace():
                _capsule(c, tx, 0, tx + tip_w, tip_h, fill=MAC_PILL_FILL, outline="")
            else:
                _round_rect(c, tx, 0, tx + tip_w, tip_h, tip_h / 2,
                            fill=SHELL, outline=RING_OUTER)
            for i, line in enumerate(lines):
                c.create_text(tx + tip_w / 2, 15 + i * 14, text=line,
                              font=FONT_BODY, fill=TEXT if i == 0 else MUTED)
        if self._compact_meter_visible():
            self._draw_compact_meter(c)
            return
        if self._recording():
            self._draw_recording(c, ox, oy)
            return
        if self._mac_workspace():
            self._draw_mac_groups(c, ox, oy)
            return
        for mode, rect, chevron in self._split_rects():
            x1, y1, x2, y2 = rect
            x1, x2, y1, y2 = ox + x1, ox + x2, oy + y1, oy + y2
            _capsule(c, x1, y1, x2, y2, fill=SHELL, outline="")
            if mode in (DICTATE, REFINE) and chevron is not None:
                sx1, sy1, sx2, sy2 = chevron
                _round_rect(c, ox + sx1, oy + sy1, ox + sx2, oy + sy2, 13,
                            fill=BG, outline="")
                c.create_line(ox + sx1, y1 + 5, ox + sx1, y2 - 5, fill=SEAM)
            busy = self._panel_open and self._busy_shown()
            active = CONVERSE if busy or (self._panel_open and self._panel_mode == JOB) else self.session.mode
            ring = self._ring_colour() if mode == active else ""
            if mode == CONVERSE and busy and not ring:
                ring = WAITING
            inset = 1 if ring else 0
            _capsule_ring(c, x1 + inset, y1 + inset, x2 - inset, y2 - inset,
                          RING_OUTER)
            if ring:
                _capsule_ring(c, x1, y1, x2, y2, ring)
            hi = inset + 1
            c.create_line(x1 + PILL_H // 2 + hi, y1 + hi,
                          x2 - PILL_H // 2 - hi, y1 + hi, fill=RING_TOP)
            if self._hover_part in (mode, f"{mode}-menu"):
                if self._hover_part == mode:
                    segment = (x1 + 3, y1 + 3, x1 + 41, y1 + 31)
                elif chevron is not None:
                    segment = (ox + chevron[0], oy + chevron[1],
                               ox + chevron[2], oy + chevron[3])
                else:
                    segment = None
                if segment is not None:
                    sx1, sy1, sx2, sy2 = segment
                    if chevron and self._hover_part != mode:
                        # A 24-point chevron needs a circular inset inside the outer cap.
                        sx1, sy1, sx2, sy2 = sx1 - 2, sy1 + 3, sx2 - 4, sy2 - 3
                    _capsule(c, sx1, sy1, sx2, sy2, fill=CHIP, outline="")
                    _capsule_ring(c, sx1, sy1, sx2, sy2, RING_TOP)
            tint = self._glyph_tint() if mode == self.session.mode else MODE_TINT[mode]
            if mode == DICTATE:
                mark = ("draft" if self._drafting is not None else
                        "pin" if not self.lite and (self.pinned or self._hover_part in
                                                   (DICTATE, "pin")) else "")
                glyphs.mic(c, x1 + (5 if mark else 15), y1 + 8, tint,
                           slash=self._mic_gone and mode == self.session.mode)
                if mark == "draft":
                    glyphs.draft(c, x1 + 27, y1 + 9,
                                 MODE_TINT.get(self.session.mode, MUTED)
                                 if self.pinned else MUTED, size=14)
                elif mark == "pin":
                    self._draw_pin(c, x1, y1, self._glyph_tint())
            elif mode == REFINE:
                if self._mac_workspace():
                    glyphs.notebook(c, x1 + 13, y1 + 8, NOTES_TINT, size=18)
                else:
                    glyphs.edit(c, x1 + 13, y1 + 8, tint, size=18)
            else:
                glyphs.mode(c, x1 + 13, y1 + 8, tint, CONVERSE, size=18)
            if chevron is not None:
                cx = x1 + (chevron[0] + chevron[2]) / 2 - rect[0]
                c.create_line(cx - 3, y1 + 19, cx, y1 + 15, cx + 3, y1 + 19,
                              fill=MUTED, width=glyphs.STROKE)

    def _present(self) -> None:
        """Hand the finished frame to the desktop, where there is one to hand.

        A no-op on the real canvas — Tk has already painted it — and the whole
        of the layered path everywhere else: nothing `_draw` drew is visible
        until this runs, which is also why this surface cannot flicker. The
        frame is composited whole rather than assembled in front of the user.
        """
        present = getattr(self.paint, "present", None)
        if present is None:
            return
        try:
            present(self)
        except tk.TclError:
            # "application has been destroyed". `quit_app` destroys the window
            # while a frame that began before it is still running, and this is
            # the first line of that frame to ask Tk for anything — so the
            # whole traceback lands on the console of somebody who has just
            # pressed quit and thinks they broke something. Nothing is wrong:
            # there is no window left to composite onto.
            self._alive = False

    def _say(self, text: str, frames: int = COPIED_FRAMES,
             action: str = "", action_label: str = "") -> None:
        """Put one sentence above the pill for `frames` frames.

        The wordless pill's only words, and it has them for the same reason
        Lite's "copied" line has them: there are a handful of facts that no
        colour can carry, and a surface that cannot say them leaves somebody
        holding a button that does nothing with no way to find out why.
        """
        text = _clip(text)
        self._notice_text = text
        self._notice = frames
        self._notice_action = action
        self._notice_action_label = action_label
        self._notice_w = self._text_width(text, FONT_CHIP) + 2 * NOTICE_PAD
        if self._notice_icon():
            self._notice_w += 20
        if action_label:
            self._notice_w += self._text_width(action_label, FONT_CHIP) + 32
        self._sync_shell()

    def _text_width(self, text: str, spec) -> int:
        """How wide `text` is in `spec`, through whatever is drawing.

        Through the painter, because GDI+ and Tk do not agree on metrics and
        the one that will lay the glyphs down is the one worth asking. Falls
        back to a nominal advance where neither can answer — a bare fixture,
        which has no window to size anyway.
        """
        measure = getattr(self.paint, "measure", None)
        if measure is not None:
            try:
                return int(measure(text, spec)[0])
            except Exception:
                pass
        # The painter is the plain Tk canvas — a Mac, Lite — and a canvas has no
        # `measure`, so this used to fall straight to the nominal advance below.
        # 0.55 em is narrow for Plex Mono, and the strip was sized short of its
        # own sentence: on a Mac the failure line lost "sk" off its left edge and
        # the end of its right (2026-12-06, `26-compact-failure-line.png`). Tk
        # draws these glyphs, so Tk is asked; a fixture with no interpreter
        # still gets the nominal number.
        # A Mac only: Windows Lite keeps the nominal width it has always had.
        if sys.platform == "darwin" and getattr(self, "paint", None) is not None:
            fn = self._tk_measure(spec)
            if fn is not None:
                try:
                    return int(fn(text))
                except (tk.TclError, RuntimeError):
                    fonts = vars(self).get("_fonts")
                    if isinstance(fonts, dict):
                        fonts.pop(spec, None)
                    fn = self._tk_measure(spec)
                    if fn is not None:
                        try:
                            return int(fn(text))
                        except (tk.TclError, RuntimeError):
                            pass
        return int(len(text) * abs(spec[1]) * 0.55)

    def _notice_height(self) -> int:
        return NOTICE_ACTION_H if self._notice_action else NOTICE_H

    def _notice_top(self) -> int:
        return max(0, self._capsule_off - self._notice_height() - CARD_GAP)

    def _notice_button_rect(self) -> tuple:
        if not self._notice_action:
            return (0, 0, 0, 0)
        width = max(58, self._text_width(self._notice_action_label, FONT_CHIP) + 20)
        y = self._notice_top() + 3
        return (self._shell_w - width - 6, y, self._shell_w - 6, y + 24)

    def _run_notice_action(self) -> None:
        action = self._notice_action
        if action == "transform_changes":
            from .transform_panel import show_changes
            self._notice = 0
            show_changes(self)
        elif action == "cancel_transform":
            self._cancel()
        elif action == "stop_handsfree":
            self._notice = 0
            self._handsfree_off()
        elif action == "my_words_back":
            self._notice = 0
            if not self.session.restore_refine():
                self._say("The text has changed. Use Undo in the app.")
        elif action == "recover_cancelled":
            self._notice = 0
            self._run_card_action(action)

    def _notice_icon(self):
        text = self._notice_text
        if text.startswith("Into "):
            return "send"
        if text.startswith("A question"):
            return "ask"
        if text.startswith("Hearing nothing"):
            return "mute"
        if text.startswith("Flow doesn’t listen"):
            return "info"
        if text.startswith("Pasted in ") or text == "Already reads well":
            return "check"
        if text in (COPIED_TEXT, COPIED_ENTER_TEXT):
            return "copy"
        return ""

    def _draw_notice(self, c) -> None:
        """The strip's quiet sentence and, where the drawing has one, its action."""
        h = self._notice_height()
        y = self._notice_top()
        w = self._shell_w
        _capsule(c, 0, y, w, y + h, fill=SHELL, outline="")
        _capsule_ring(c, 0, y, w, y + h, RING_OUTER)
        icon = self._notice_icon()
        x = NOTICE_PAD if self._notice_action else (w - self._notice_w) / 2 + NOTICE_PAD
        if icon:
            _status_icon(c, icon, x, y + h / 2 - 7, MUTED)
            x += 20
        c.create_text(x, y + h // 2, anchor="w",
                      text=self._notice_text, font=FONT_CHIP, fill=NOTICE_TEXT)
        if self._notice_action:
            x1, y1, x2, y2 = self._notice_button_rect()
            _round_rect(c, x1, y1, x2, y2, 12, fill=CHIP, outline="")
            c.create_text((x1 + x2) / 2, (y1 + y2) / 2,
                          text=self._notice_action_label, font=FONT_CHIP, fill=TEXT)

    def _show_failure_details(self, card: dict) -> None:
        code = card["code"]
        app = getattr(self.session, "target_app", "")
        name = app.rsplit(".", 1)[0] if isinstance(app, str) and app else "This app"
        mic = getattr(self.session, "mic", None)
        mic_name = getattr(mic, "device_name", "")
        mic_name = mic_name if isinstance(mic_name, str) and mic_name else "Microphone"
        words = getattr(self.session.draft, "text", "")
        count = len(words.split()) if isinstance(words, str) else 0
        sentences = {
            "permission_off": "Input Monitoring is off. Clicking the pill still works.",
            "not_pasted": f"{name} blocked typing. Your words are on the clipboard.",
            "secure_input": "Secure Keyboard Entry is on there.",
            "mic_gone": (f"Your {count} words are kept." if card.get("level", 2) == 2
                         else "Plug one in, or pick another."),
            "key_helper_exited": "Restart to use it again.",
        }
        if self._mac_workspace() and code in {"not_pasted", "secure_input"}:
            self._failure_dismissed = code
            self._say(sentences[code], ERROR_FRAMES)
            return
        # A standing failure refreshes every frame. Re-opening that same
        # card would dismiss a menu the user just opened over it.
        refreshing = (self._panel_open and self._panel_mode == FAILURE
                      and (self._failure_card or {}).get("code") == code)
        self._reset_refine_card_state()
        self._failure_card = card
        self._card_title = self._failure_title(card, name, mic_name)
        self._panel_mode = FAILURE
        self._panel_heard = sentences.get(code, card["sentence"])
        self._panel_heard_final = True
        self._panel_result = ""
        self._panel_failed = False
        if code == "mic_gone":
            self._mic_gone = True
        if code in {"permission_off", "not_pasted", "secure_input"} \
                or (code == "mic_gone" and card.get("level", 2) == 2):
            self._recover = RECOVER_FRAMES
        elif code in {"mic_gone", "key_helper_exited"}:
            self._mic_gone = code == "mic_gone"
            self._flash = FLASH_FRAMES
        if not refreshing:
            self._open_panel()

    def _show_hold_recovery(self, kind: str) -> None:
        self._reset_refine_card_state()
        draft = getattr(self.session.draft, "text", "")
        self._cancelled_words = (draft if isinstance(draft, str) and draft.strip()
                                 else self._hold_words or self._last_draft)
        ceiling = kind == HOLD_CEILING
        count = len(self._cancelled_words.split())
        self._card_title = ("Stopped after 2 minutes" if ceiling
                            else f"Your {count} words are kept")
        self._panel_mode = kind
        self._panel_heard = ("The keys seemed stuck. Your words are kept." if ceiling
                             else "Another key was pressed before you let go.")
        self._panel_heard_final = True
        self._panel_result = ""
        self._recover = RECOVER_FRAMES
        self._open_panel()

    def _show_cancelled(self) -> None:
        self._reset_refine_card_state()
        self._card_title = "Cancelled"
        self._panel_mode = CANCELLED
        self._panel_heard = ""
        self._panel_heard_final = True
        self._panel_result = ""
        self._say("Cancelled", ERROR_FRAMES,
                  action="recover_cancelled", action_label="Recover")

    def _offer_correction(self, wrong: str, right: str) -> None:
        self._reset_refine_card_state()
        self._correction_pair = (wrong, right)
        self._card_title = f"Always write “{right}”?"
        self._panel_mode = CORRECTION
        self._panel_heard = "You fixed it twice today."
        self._panel_heard_final = True
        self._panel_result = ""
        self._open_panel()

    def _offer_latest_correction(self) -> None:
        profile = getattr(self.session, "profile", None)
        offered = getattr(profile, "offered_pairs", None)
        if not callable(offered):
            return
        try:
            choices = offered(declared=())
        except Exception:
            return
        if (isinstance(choices, (list, tuple)) and choices
                and isinstance(choices[0], (list, tuple)) and len(choices[0]) == 2):
            self._offer_correction(*choices[0])

    def _show_app_settings(self) -> None:
        self._reset_refine_card_state()
        shown = getattr(self.session, "target_app", "")
        name = shown.rsplit(".", 1)[0] if isinstance(shown, str) and shown else "this app"
        self._card_title = f"How Flow works in {name}"
        self._panel_mode = APP_SETTINGS
        self._panel_heard = ""
        self._panel_heard_final = True
        self._panel_result = ""
        self._open_panel()

    def _select_app_style(self, key: str) -> None:
        app = self._landing_app()
        profile = getattr(self.session, "profile", None)
        table = getattr(profile, "dictate_apps" if self._mac_workspace() else "kinds", None)
        if not app or not isinstance(table, dict):
            self._say("Flow is running without a profile - nothing to remember it in")
            return
        table[app] = key
        profile.save()
        if self._mac_workspace():
            self._say(f"{app} · {kinds.dictate_label(key)}")
            return
        self._say(f"{app.rsplit('.', 1)[0]}: Refine writes {kinds.written(key)}")

    def _open_app_style_menu(self) -> None:
        profile = getattr(self.session, "profile", None)
        if profile is None:
            self._say("Flow is running without a profile - nothing to remember it in")
            return
        menu = self._pill_menu()
        menu._transient = True
        here = getattr(self.session, "kind_here", None)
        chosen = here() if callable(here) else kinds.PROMPT
        keys = kinds.keys()
        if self._mac_workspace():
            landing = self._landing_app()
            title = self.session.target_title if isinstance(getattr(self.session, "target_title", None), str) else ""
            chosen = kinds.dictate_style(profile, landing, title=title)
            keys = (*kinds.LOCAL_STYLES, *keys)
            if kinds.is_browser(landing):
                keys = (*keys, kinds.SITE)
        self._app_style_var = tk.StringVar(value=chosen)
        for key in keys:
            menu.add_radiobutton(label=kinds.dictate_label(key), value=key,
                                 variable=self._app_style_var,
                                 command=lambda k=key: self._select_app_style(k))
        x = self._shell_xy[0]
        y = max(self.work[1], self._capsule_y - self.dev(200))
        previous, seq = self._borrow_foreground()
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
            self._release_borrowed_foreground(previous, seq)
            self._destroy_transient_menu(menu)

    def _card_actions(self) -> list[tuple[str, str, bool]]:
        if self._busy_shown():
            return [("Stop it", "busy_stop", False)]
        spec = CARD_ACTION_SPECS.get(self._panel_mode)
        return spec(self) if spec is not None else []

    def _card_action_rows(self) -> int:
        width = sum(max(58, self._text_width(label, FONT_CHIP) + 20)
                    for label, _action, _primary in self._card_actions())
        width += max(0, len(self._card_actions()) - 1) * 8
        return 2 if width > self._panel_w() - 32 else 1

    def _card_action_rects(self, footer_y: int) -> dict[str, tuple]:
        rects = {}
        actions = self._card_actions()
        if self._panel_mode == APP_SETTINGS:
            for index, (_label, action, _primary) in enumerate(actions):
                y = STRIP_H + PANEL_PAD + index * 34
                rects[action] = (self._panel_w() - 74, y, self._panel_w() - 16, y + CHIP_H)
            return rects
        rows = [actions] if self._card_action_rows() == 1 else [actions[:-1], actions[-1:]]
        for row, items in enumerate(rows):
            y = footer_y - (len(rows) - row - 1) * (CHIP_H + 8)
            right = self._panel_w() - 16
            for label, action, _primary in reversed(items):
                width = max(58, self._text_width(label, FONT_CHIP) + 20)
                rects[action] = (right - width, y, right, y + CHIP_H)
                right -= width + 8
        return rects

    def _run_card_action(self, action: str) -> None:
        if action == "dismiss":
            self._close_panel()
            return
        if action == "see_changes":
            self._changes_open = not self._changes_open
            self._outcome_until = 0.0
            outcome = self._refine_outcome or {}
            self._panel_heard = ("Removed words are struck through."
                                 if self._changes_open else self._panel_heard)
            self._panel_result = (outcome.get("heard", "") + "\n"
                                  + outcome.get("landed", "")
                                  if self._changes_open else "")
            self._sync_shell()
            return
        if action == "done":
            self._close_panel()
            return
        if action == "my_words_back":
            restore = getattr(self.session, "restore_refine", None)
            if callable(restore):
                restore()
            self._close_panel()
            return
        if action == "again_as":
            self._close_panel()
            if "tk" in self.__dict__:
                self.after(60, lambda: self._open_capsule_menu(DICTATE if self._mac_workspace() else REFINE))
            return
        if action == "try_refine":
            outcome = self._refine_outcome or {}
            self.session.draft.set(outcome.get("heard", ""))
            self._close_panel()
            self._ask()
            return
        if action == "see_piece":
            outcome = self._refine_outcome or {}
            self._show_refine_outcome(outcome.get("heard", ""),
                                      outcome.get("landed", ""))
            return
        if action == "start_fresh":
            end = getattr(self.session, "end_piece", None)
            if callable(end):
                end()
            self._refine_outcome = None
            self._close_panel()
            return
        if action == "job_go":
            self._answer_job(0)
            return
        if action == "job_decline":
            self._answer_job(-1)
            return
        if action == "job_plan":
            self._changes_open = True
            job = self._job_shown()
            if job is not None and job.question is not None:
                self._panel_result = job.question.detail
            self._sync_shell()
            return
        if action == "busy_stop":
            stop = getattr(self.session, "stop_ask", None)
            if callable(stop):
                stop()
            self._close_panel()
            return
        if action == "use_builtin_mic":
            choose = getattr(self.session, "set_microphone", None)
            if callable(choose):
                choose(None)
            self._close_panel()
            return
        if action == "discard_recovery":
            self.session.draft.set("")
            self._cancelled_words = ""
            self._close_panel()
            return
        if action == "paste_recovery":
            words = self._cancelled_words
            self._close_panel()
            if words:
                self._deliver(words, typed=True)
            return
        if action == "recover_cancelled":
            words = self._cancelled_words
            self._close_panel()
            if words:
                self.session.draft.set(words)
                self._show_draft()
            return
        if action == "dismiss_correction":
            if self._correction_pair is not None:
                self.session.profile.dismiss_pair(*self._correction_pair)
                self.session.profile.save()
            self._close_panel()
            return
        if action == "accept_correction":
            if self._correction_pair is not None:
                why = append_pair(self.settings_path, *self._correction_pair)
                self._say(why or "Correction added")
            self._close_panel()
            return
        if action == "app_style":
            self._close_panel()
            self._open_app_style_menu()
            return
        if action == "toggle_landing":
            self._toggle_landing()
            self._close_panel()
            return
        if action == "toggle_pin":
            self._toggle_pin()
            self._close_panel()
            return
        if action == "hold_draft":
            if not self._holds_here():
                self._toggle_landing()
            self._close_panel()
            self._show_draft()
            return
        if action == "paste_last":
            self._paste_last()
            self._close_panel()
            return
        if action in {"choose_microphone", "check_microphone"}:
            self._open_home("settings/microphone")
            self._close_panel()
            return
        if action == "secure_input_help":
            webbrowser.open("https://support.apple.com/guide/mac-help/secure-keyboard-entry-mchlp1031/mac")
            self._close_panel()
            return
        if action in {"open_agent_settings", "download_model", "continue_download"}:
            self._open_home("settings/agent" if action == "open_agent_settings" else "models")
            self._close_panel()
            return
        if action == "open_permissions":
            from . import mac_app

            link = mac_app.current
            if link is not None:
                for name, state in (link.access or {}).items():
                    if state == "off":
                        link.emit("ask", name)
            else:
                self._open_home("start")
            self._close_panel()
            return
        if action == "restart_dictation":
            self._restart_dictation()
            return
        if action.startswith("noca_"):
            mgr = self._noca_manager()
            if action == "noca_settings":
                self._noca_notice = ""
                self._close_panel()
                self._open_home("settings/agent")
                return
            if action == "noca_end_voice":
                self._stop_noca_continuous("NOCA voice ended")
                self._sync_noca_card(force=False)
                return
            if action == "noca_done":
                self._noca_notice = ""
                self._stop_noca_continuous()
                if mgr is not None:
                    mgr.clear_task()
                self._close_panel()
                return
            if mgr is None:
                self._close_panel()
                return
            req = ((mgr.snapshot().get("task") or {}).get("pending_request") or {})
            req_id = str(req.get("id") or "")
            if action == "noca_stop":
                self._stop_noca_continuous()
                mgr.stop_task()
                self._hide_noca_overlay()
                self._sync_noca_card(force=True)
            elif action == "noca_steer":
                self._handle_noca_overlay_steer()
            elif action == "noca_approve" and req_id:
                mgr.approve(req_id, approve_all=False)
                self._sync_noca_card(force=True)
            elif action == "noca_approve_all" and req_id:
                mgr.approve(req_id, approve_all=True)
                self._sync_noca_card(force=True)
            elif action == "noca_deny" and req_id:
                mgr.deny(req_id)
                self._sync_noca_card(force=True)
            elif action == "noca_reply" and req_id:
                self._start_noca_capture(kind="reply", request_id=req_id)

    def _middle_truncate(self, text: str, spec, max_w: int) -> str:
        if max_w <= 0:
            return "…" if text else ""
        if not text or self._text_width(text, spec) <= max_w:
            return text
        if self._text_width("…", spec) > max_w:
            return "…"
        lo, hi, best = 0, len(text) - 1, "…"
        while lo <= hi:
            mid = (lo + hi) // 2
            left = (mid + 1) // 2
            right = mid - left
            candidate = f"{text[:left]}…{text[len(text) - right:]}" if right else f"{text[:left]}…"
            if self._text_width(candidate, spec) <= max_w:
                best = candidate
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def _app_settings_rows(self) -> tuple[tuple[str, str], ...]:
        here = getattr(self.session, "kind_here", None)
        selected = here() if callable(here) else getattr(self.session, "refine_kind", kinds.PROMPT)
        title = self.session.target_title if isinstance(getattr(self.session, "target_title", None), str) else ""
        label = (kinds.dictate_label(kinds.dictate_style(self.session.profile, self._landing_app(), title=title))
                 if self._mac_workspace() else kinds.get(selected).noun.capitalize())
        return (
            ("Writing style", label),
            ("Hold a draft", "Yes" if self._holds_here() else "No, paste at once"),
            ("Pinned", "Yes" if self.pinned else "No"),
        )

    def _draw_app_settings(self, c) -> None:
        max_w = max(20, self._panel_w() - 116 - 16)
        for index, (key, value) in enumerate(self._app_settings_rows()):
            y = STRIP_H + PANEL_PAD + index * 34
            if index:
                c.create_line(16, y - 4, self._panel_w() - 16, y - 4, fill=SEAM)
            c.create_text(16, y + CHIP_H / 2, anchor="w", text=key,
                          font=FONT_BODY, fill=MUTED)
            c.create_text(116, y + CHIP_H / 2, anchor="w",
                          text=self._middle_truncate(value, FONT_BODY, max_w),
                          font=FONT_BODY, fill=TEXT)

    def _diff_rows(self, cap: int):
        """Measure each word in its actual face. Reserve the last line for truncation."""
        cap = max(1, int(cap))
        outcome = self._refine_outcome or {}
        heard_text, landed_text = outcome.get("heard", ""), outcome.get("landed", "")
        panel_w = self._panel_w()
        cache_key = (heard_text, landed_text, cap, panel_w)
        if self._diff_cache is not None and self._diff_cache[0] == cache_key:
            return self._diff_cache[1]
        heard, landed = heard_text.split(), landed_text.split()
        right = panel_w - 26
        space = max(2, self._text_width(" ", FONT_BODY))
        rows = [[]]
        x = 26
        for op, a1, a2, b1, b2 in difflib.SequenceMatcher(None, heard, landed).get_opcodes():
            groups = []
            if op != "insert":
                groups.append(("delete" if op != "equal" else "equal", heard[a1:a2]))
            if op in ("insert", "replace"):
                groups.append(("insert", landed[b1:b2]))
            for kind, group in groups:
                font = FONT_BODY
                if kind != "equal":
                    font = (*FONT_BODY[:2], "overstrike" if kind == "delete" else "bold")
                for word in group:
                    width = self._text_width(word, font)
                    max_w = max(0, right - 26)
                    while width > max_w:
                        if len(word) <= 2:
                            word = "…"
                            width = self._text_width(word, font)
                            break
                        cut = max(1, min(len(word) - 2, int((len(word) - 1) * max_w / max(1, width))))
                        candidate = word[:cut] + "…"
                        if len(candidate) >= len(word):
                            candidate = word[:-2] + "…" if len(word) > 2 else "…"
                        word = candidate
                        width = self._text_width(word, font)
                    if x + width > right:
                        if len(rows) == cap:
                            if rows[-1]:
                                rows[-1][-1] = (rows[-1][-1][0], "…", FONT_BODY, "equal", 0)
                            else:
                                rows[-1].append((26, "…", FONT_BODY, "equal", 0))
                            self._diff_cache = (cache_key, rows)
                            return rows
                        rows.append([])
                        x = 26
                    rows[-1].append((x, word, font, kind, width))
                    x += width + space
        self._diff_cache = (cache_key, rows)
        return rows

    def _draw_diff(self, c, layout):
        lines = _lines(layout.result)
        y = layout.result_y
        _round_rect(c, 16, y, self._panel_w() - 16, y + lines * layout.line_h + 16,
                    8, fill=BG, outline="")
        for row in self._diff_rows(lines):
            for x, word, font, kind, width in row:
                c.create_text(x, y + 8, anchor="nw", text=word, font=font,
                              fill=MUTED if kind == "delete" else TEXT)
                if kind == "delete":
                    mid = y + 8 + layout.line_h // 2
                    c.create_line(x, mid, x + width, mid, fill=MUTED)
            y += layout.line_h

    def _draw_card(self, c, layout: _Layout) -> None:
        w = self._panel_w()
        _round_rect(c, 0, 0, w - 1, layout.band_h - 1, 18,
                    fill=SHELL, outline=RING_OUTER)
        title_x = 16
        if self._text_width(self._card_title, FONT_CHIP_PRIMARY) <= layout.close[0] - 40:
            code = (self._failure_card or {}).get("code") if self._panel_mode == FAILURE else ""
            timeout = self._panel_mode == REFINE_OUTCOME and (self._refine_outcome or {}).get("failed")
            if code == "mic_gone":
                _status_icon(c, "mute", 16, 13, TEXT)
            elif code == "key_helper_exited":
                _status_icon(c, "error", 16, 13, TEXT)
            elif self._panel_mode in (JOB, CONVERSE):
                _status_icon(c, "ask", 16, 13, TEXT)
            elif self._panel_mode == APP_SETTINGS:
                _status_icon(c, "app", 16, 13, TEXT)
            elif self._panel_mode == NOCA_TASK:
                glyphs.agent(c, 16, 12, TEXT, size=16)
            elif self._panel_mode in (FAILURE, BROKEN_HOLD, HOLD_CEILING) or self._panel_failed or timeout:
                c.create_line(16, 26, 23, 13, 30, 26, 16, 26, width=1.5, fill=TEXT)
                c.create_line(23, 18, 23, 21, width=1.5, fill=TEXT)
                c.create_line(23, 23, 23, 24, width=1.5, fill=TEXT)
            elif self._panel_mode == CORRECTION:
                _status_icon(c, "swap", 16, 13, TEXT)
            else:
                glyphs.edit(c, 16, 12, TEXT, size=16)
            title_x = 38
        c.create_text(title_x, 20, anchor="w", text=self._card_title,
                      font=FONT_CHIP_PRIMARY, fill=TEXT)
        glyphs.close(c, layout.close[0] + 4, 8, MUTED, size=16)
        if self._panel_mode == APP_SETTINGS:
            self._draw_app_settings(c)
        if layout.heard:
            c.create_text(16, layout.heard_y, anchor="nw", text=layout.heard,
                          font=FONT_BODY, fill=MUTED)
        if (layout.result and self._panel_mode == REFINE_OUTCOME
                and self._changes_open and self._refine_outcome):
            self._draw_diff(c, layout)
        elif layout.result:
            c.create_text(16, layout.result_y, anchor="nw", text=layout.result,
                          font=FONT_BODY, fill=MUTED)
        rects = self._card_action_rects(layout.footer_y)
        for label, action, primary in self._card_actions():
            x1, y1, x2, y2 = rects[action]
            _capsule(c, x1, y1, x2, y2,
                     fill=PRIMARY_FILL if primary else CHIP, outline="")
            c.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=label,
                          font=FONT_CHIP_PRIMARY if primary else FONT_CHIP,
                          fill=PRIMARY_TEXT if primary else CODE)

    def _draw_panel(self, c, layout: _Layout) -> None:
        """The band above the primary capsules: strip, heard, result, footer.

        gen.py's `.shell`: SHELL fill, a 1 px `RING_OUTER` border on the
        rounded top corners (18 px) and the sides, and a `SEAM`-coloured
        bottom border that is the one line between panel and capsules — the join
        reads as an internal divider, not two windows touching
        (flow/ui.py:4985-5000's `seam="top"`, adapted to the capsule).

        Every row comes from `layout`, which is also what sized the window:
        the band grows with its text the way the artboards do, and one piece
        of arithmetic deciding both the height and the rows is what stops a
        block being drawn somewhere the band does not reach.
        """
        if self._redesign_card():
            self._draw_card(c, layout)
            return
        spec = self._spec()
        band_h = layout.band_h
        # The band, then the seam, then the strip — the panel's fill, drawn
        # after this, covers the border's bottom stroke, which is why the
        # seam is a line of its own rather than the border's fourth side.
        _round_rect(c, 0, 0, PANEL_W - 1, band_h, (18, 18, 0, 0),
                    fill=SHELL, outline=RING_OUTER)
        c.create_line(0, band_h - 1, PANEL_W, band_h - 1, fill=SEAM)
        _round_rect(c, 1, 1, PANEL_W - 2, STRIP_H, (16, 16, 0, 0),
                    fill=STRIP, outline="")
        c.create_line(0, STRIP_H, PANEL_W, STRIP_H, fill=SEAM)
        # The workspace strip: folder, path, note, close (gen.py `strip()`).
        # The workspace is the CLI's system role (README) — this line is where
        # the panel says which repo it is about to be about.
        ws = getattr(self.session, "workspace", "") or ""
        eye = self._eye()
        right_label = "grounded" if ws else "plain talk"
        right_w = self._text_width(right_label, FONT_TAG) + 12 if eye is None else 44
        ws_max_w = max(40, layout.close[0] - 10 - right_w - (PAD_X + 20) - 8)
        ws_shown = self._middle_truncate(ws, FONT_TAG, ws_max_w) if ws else "no workspace"
        self._draw_folder(c, PAD_X, STRIP_H // 2, HEARING if ws else DIM)
        c.create_text(PAD_X + 20, STRIP_H // 2, anchor="w",
                      text=ws_shown, font=FONT_TAG,
                      fill=CODE if ws else PLACEHOLDER)
        if eye is None:
            c.create_text(layout.close[0] - 10, STRIP_H // 2, anchor="e",
                          text=right_label,
                          font=FONT_TAG, fill=DIM)
        else:
            # Ask's eye stands where the grounding note stood: the folder's colour
            # already says grounded, and the strip has room for one of the two.
            self._draw_eye(c, layout, *eye)
        cx, cy = (layout.close[0] + layout.close[2]) // 2, STRIP_H // 2
        # gen.py's close cross, in the same box it was drawn at by hand: the
        # 16-unit glyph puts its two lines 8 px apart, which is where they were.
        glyphs.close(c, cx - 8, cy - 8, DIM)
        # The heard block: the question, live. Partials draw italic until the
        # release's draft makes them final — the same honesty FONT_PARTIAL
        # gives the shipped bubble.
        if layout.heard_tag_y is not None:
            c.create_text(PAD_X, layout.heard_tag_y, anchor="w",
                          text=spec["heard_tag"], font=FONT_TAG, fill=DIM)
        if layout.heard:
            c.create_text(PAD_X, layout.heard_y, anchor="nw", text=layout.heard,
                          font=FONT_BODY if self._panel_heard_final
                          else FONT_PARTIAL,
                          fill=spec["heard_fill"])
        # The result block: the answer, on its accent bar (Ask.dc.html's
        # card) or under its tag (Refine.dc.html). While the CLI is still
        # working the tag's row says what it is doing and for how long
        # (`_waiting_line`): the active capsule's blue ring says *that* something is out,
        # and for a wait measured in tens of seconds that was not enough.
        result = layout.result
        waiting = self._waiting_line()
        if waiting and layout.result_tag_y is not None:
            c.create_text(PAD_X, layout.result_tag_y, anchor="w", text=waiting,
                          font=FONT_TAG, fill=WAITING)
        if result:
            accent = spec["result_accent"]
            if layout.result_tag_y is not None and not waiting:
                # Refine.dc.html: the tag carries the hue, the text is plain.
                # `result_tag_y` is None on a failure — "refined as a prompt"
                # over the CLI's last line would claim a refinement that did
                # not happen — and the block simply starts where the tag would.
                c.create_text(PAD_X, layout.result_tag_y, anchor="w",
                              text=self._result_tag(), font=FONT_TAG,
                              fill=accent)
                c.create_text(PAD_X, layout.result_y, anchor="nw", text=result,
                              font=FONT_BODY, fill=TEXT)
            elif spec["result_tag"] is not None:
                c.create_text(PAD_X, layout.result_y, anchor="nw", text=result,
                              font=FONT_BODY, fill=TEXT)
            else:
                # Ask.dc.html's card: a violet left bar, no tag. The bar spans
                # the block it belongs to — it was a fixed 44 px, which under
                # a one-line answer hung past it and under a long one stopped
                # a third of the way down.
                if accent:
                    c.create_rectangle(
                        PAD_X, layout.result_y, PAD_X + 2,
                        layout.result_y + _lines(result) * layout.line_h,
                        fill=accent, outline="")
                c.create_text(PAD_X + 12, layout.result_y, anchor="nw",
                              text=result, font=FONT_BODY, fill=TEXT)
        # The footer: Copy, the hold hint, and Send in the modes that have one
        # (Refine.dc.html). Ask has no Send; its right-hand slot carries the
        # conversation to Flow Home instead (the canvas's Pill artboard).
        x1, y1, x2, y2 = layout.copy
        _round_rect(c, x1, y1, x2, y2, CHIP_H // 2, fill=CHIP, outline="")
        # gen.py's chip is `{COPY_ICON}Copy` — two offset rounded rectangles,
        # the back one open where the front overlaps it. The label sits after
        # the glyph rather than centred in the chip, which is what the flex
        # row with its 6 px gap does. `glyphs.copy` is the same drawing the
        # shipped panel's Copy mark makes, at gen.py's own 13 px.
        gx, gy = x1 + 11, (y1 + y2) // 2
        if self._panel_mode != FAILURE:
            glyphs.copy(c, x1 + 6, gy - 6.5, MUTED, size=13)
        c.create_text(gx + 13 if self._panel_mode != FAILURE else (x1 + x2) // 2,
                      gy, anchor="w" if self._panel_mode != FAILURE else "center",
                      text="Dismiss" if self._panel_mode == FAILURE else "Copy",
                      font=FONT_CHIP, fill=CODE)
        if spec.get("insert"):
            x1, y1, x2, y2 = self._insert_bounds(layout.footer_y)
            _round_rect(c, x1, y1, x2, y2, CHIP_H // 2, fill=CHIP, outline="")
            c.create_text((x1 + x2) // 2, (y1 + y2) // 2, text=self._insert_label(),
                          font=FONT_CHIP, fill=CODE)
        if spec.get("decline"):
            x1, y1, x2, y2 = self._decline_bounds(layout.footer_y)
            _round_rect(c, x1, y1, x2, y2, CHIP_H // 2, fill=CHIP, outline="")
            c.create_text((x1 + x2) // 2, (y1 + y2) // 2, text=self._decline_label(),
                          font=FONT_CHIP, fill=CODE)
        elif not spec.get("insert") or self._insert_label() == INSERT_LABEL:
            c.create_text(x2 + 10, (y1 + y2) // 2, anchor="w",
                          text=spec["hint"], font=FONT_TAG, fill=DIM)
        if spec["send"]:
            x1, y1, x2, y2 = layout.send
            _round_rect(c, x1, y1, x2, y2, CHIP_H // 2,
                        fill=PRIMARY_FILL, outline="")
            c.create_text((x1 + x2) // 2, (y1 + y2) // 2,
                          text=self._send_label(),
                          font=FONT_CHIP_PRIMARY, fill=PRIMARY_TEXT)
        if spec.get("continue"):
            x1, y1, x2, y2 = _continue_rect(layout.footer_y)
            _round_rect(c, x1, y1, x2, y2, CHIP_H // 2, fill=CHIP, outline="")
            c.create_text((x1 + x2) // 2, (y1 + y2) // 2, text=CONTINUE_LABEL,
                          font=FONT_CHIP, fill=CODE)
        # Edit last, so it draws over the hint's tail if the two ever collide rather than
        # being clipped by it — the footer is one row of three and Copy's hint label is
        # the only loose text on it.
        self._draw_edit_chip(layout)

    # -- the eye and the outline (decisions.md 2026-12-04) -------------------

    def _eye(self) -> tuple[str, str] | None:
        """What Ask's eye says now, as `(state, label)`, or None when it is not drawn.

        `off`: nothing goes - "show Code", naming the window a click would picture.
        `taking`: the click's picture is being taken. `on`: it goes with the next
        question - "sending Code", with the outline on that window. `seen`: the answer
        on screen was given looking at it - "saw Code", until the next question.

        Drawn only in Ask's band, only where there is a window to picture (not Lite),
        and not at all when the setting says never."""
        if not self._panel_open or self._panel_mode != CONVERSE or self.lite:
            return None
        session = self.session
        # Read as the session's own types and nothing else: a stand-in session that
        # answers every name with something is not a session offering an eye.
        mode = getattr(session, "screen_mode", "never")
        if mode not in ("click", "always") or not callable(
                getattr(session, "want_screen", None)):
            return None
        shot = getattr(session, "screen_shot", None)
        if getattr(session, "screen_taking", False) is True:
            return "taking", "picturing..."
        if isinstance(shot, screen_mod.Shot):
            return "on", f"sending {self._eye_name(getattr(shot, 'app', ''))}"
        seen = getattr(session, "screen_seen", "")
        if seen and self._panel_result and isinstance(seen, str):
            return "seen", f"saw {seen[:EYE_NAME_MAX]}"
        return "off", f"show {self._eye_name(getattr(session, 'target_app', ''))}"

    @staticmethod
    def _eye_name(app) -> str:
        """An app as the eye names it: no `.exe`, bounded, "window" when unknown."""
        import os

        name = os.path.splitext(app if isinstance(app, str) else "")[0]
        return name[:EYE_NAME_MAX] or "window"

    @staticmethod
    def _eye_rect(layout: _Layout, label: str) -> tuple:
        """The eye chip's rect for `label`, ending just left of the close."""
        right = layout.close[0] - EYE_GAP
        left = right - (26 + EYE_ADVANCE * len(label))
        top = (STRIP_H - EYE_H) // 2
        return left, top, right, top + EYE_H

    def _draw_eye(self, c, layout: _Layout, state: str, label: str) -> None:
        x1, y1, x2, y2 = self._eye_rect(layout, label)
        lit = state in ("on", "taking")
        colour = CARD_ACCENT if lit else (MUTED if state == "seen" else DIM)
        fill = _mix(STRIP, CARD_ACCENT, 0.22) if lit else CHIP
        _round_rect(c, x1, y1, x2, y2, EYE_H // 2, fill=fill,
                    outline=CARD_ACCENT if state == "on" else "")
        cy = (y1 + y2) / 2
        glyphs.eye(c, x1 + 6, cy - 6.5, colour, size=13, slash=state == "off")
        c.create_text(x1 + 22, cy, anchor="w", text=label, font=FONT_TAG,
                      fill=CARD_ACCENT if lit else (CODE if state == "off" else MUTED))

    def _click_eye(self) -> None:
        """The eye's click: picture the window you were in for the next question, or
        leave it out. "saw" is a past fact, and clicking it asks for a new picture."""
        session = self.session
        on = (isinstance(getattr(session, "screen_shot", None), screen_mod.Shot)
              or getattr(session, "screen_taking", False) is True)
        want = getattr(session, "want_screen", None)
        if callable(want):
            want(not on)

    def _sync_outline(self) -> None:
        """Keep the violet outline on the window whose picture is waiting, and only then.

        The rect is asked for every `OUTLINE_EVERY` frames rather than every frame:
        a window being dragged takes the outline with it a fifth of a second late,
        which reads as following it, and a resting pill asks Windows nothing extra."""
        shot = getattr(self.session, "screen_shot", None)
        hwnd = shot.hwnd if isinstance(shot, screen_mod.Shot) else 0
        if not isinstance(hwnd, int) or not hwnd:
            if self._outline is not None:
                self._outline.hide()
            return
        self._outline_tick = (self._outline_tick + 1) % OUTLINE_EVERY
        if self._outline is not None and self._outline.shown and self._outline_tick:
            return
        try:
            if self._outline is None:
                self._outline = outline_mod.Outline(self, CARD_ACCENT)
            self._outline.show(screen_mod.frame(hwnd))
        except (tk.TclError, RuntimeError, AttributeError):
            # A fixture with no interpreter behind it, or a window gone mid-frame: no
            # outline this frame is the whole of the cost.
            pass

    def _draw_folder(self, c, x: int, cy: int, colour: str = DIM) -> None:
        """The strip's folder glyph, stroked like the mic: gen.py's `FOLDER`,
        13 px square, drawn by `glyphs.folder`.

        It was a square-cornered rectangle with a tab line over it — a folder
        reduced to two readable lines while this module drew its own marks. The
        shared glyph has the canvas's rounded body, which is the same folder the
        artboard shows.

        `colour` because gen.py's `strip()` and `wsrow()` both take one, and
        it carries meaning rather than decoration: green says this workspace
        is real and grounded, grey says there is none. Drawn `DIM` whatever
        the state, the strip claimed "no workspace" over a live path."""
        glyphs.folder(c, x, cy - 6.5, colour, size=13)

    def _draw_box_chrome(self, c, h: int) -> None:
        """The `.box` shell both standalone windows share: SHELL, the 1 px
        `RING_OUTER` border at 18 px, and the `RING_TOP` inset highlight —
        the pill's own three hairlines at the box's radius."""
        _round_rect(c, 0, 0, BOX_W - 1, h, 18, fill=SHELL, outline=RING_OUTER)
        c.create_line(19, 1, BOX_W - 19, 1, fill=RING_TOP)

    def _draw_palette(self, c) -> None:
        """The search palette from Workspace.dc.html: field with caret, the
        filtered folders with the top hit lit, the matched letters tinted, the
        pinned last row, the footer legend.

        The `.hit` tint is measured, not skipped. It was left out as needing
        "font metrics a 30 ms frame will not pay for" — but this box does not
        redraw at 30 ms. It redraws on a keystroke, which is the only thing
        that can change what matched, and `tkfont.Font.measure` on one cached
        font is nothing at that rate."""
        h = self._box_height()
        self._draw_box_chrome(c, h)
        # The field: search glyph, the query so far, the caret. gen.py's
        # `search_icon` at its own 14 px, centred in the field's height.
        glyphs.search(c, 15, PALETTE_FIELD_H / 2 - 7, DIM, size=14)
        query = self._palette.query
        c.create_text(38, PALETTE_FIELD_H // 2, anchor="w", text=query,
                      font=(FONT_MONO, -13), fill=TEXT)
        caret = 38 + len(query) * 8
        c.create_line(caret, 11, caret, PALETTE_FIELD_H - 11,
                      fill=HEARING, width=1)
        c.create_line(0, PALETTE_FIELD_H, BOX_W, PALETTE_FIELD_H, fill=SEAM)
        for i, (label, is_none) in enumerate(self._palette.rows()):
            y = PALETTE_FIELD_H + i * PALETTE_ROW_H
            if i == 0:
                # "Top hit highlighted" — the row, not the matched letters.
                c.create_rectangle(1, y, BOX_W - 1, y + PALETTE_ROW_H,
                                   fill=CHIP, outline="")
            cy = y + PALETTE_ROW_H // 2
            # gen.py's `wsrow`: the current row's folder is green, the rest
            # grey, and the "just talk" row's is grey because there is no
            # folder behind it.
            self._draw_folder(c, 16, cy,
                              HEARING if i == 0 and not is_none else DIM)
            font = (FONT_MONO, -12)
            hit = -1 if is_none or not query else label.lower().find(query.lower())
            if hit >= 0:
                # gen.py's `.hit`: the matched letters carry a green wash and
                # step up to `TEXT`. The wash is a blend rather than an alpha
                # — this window is colour-keyed and cannot composite, which is
                # the rule `_mix` exists for (flow/ui.py:1850).
                m = self._measure(c, font)
                x0 = 38 + m(label[:hit])
                x1 = x0 + m(label[hit:hit + len(query)])
                c.create_rectangle(x0 - 1, cy - 8, x1 + 1, cy + 8,
                                   fill=_mix(CHIP if i == 0 else SHELL,
                                             HEARING, 0.16), outline="")
            c.create_text(38, cy, anchor="w", text=label, font=font,
                          fill=PLACEHOLDER if is_none else CODE)
            if hit >= 0:
                c.create_text(x0, cy, anchor="w",
                              text=label[hit:hit + len(query)],
                              font=font, fill=TEXT)
        foot = h - PALETTE_FOOT_H
        c.create_line(0, foot, BOX_W, foot, fill=SEAM)
        c.create_text(16, foot + PALETTE_FOOT_H // 2, anchor="w",
                      text="↵ set    esc leave it", font=FONT_TAG, fill=DIM)

    def _tk_measure(self, spec, *, allow_nominal: bool = False):
        fonts = vars(self).setdefault("_fonts", {})
        fn = fonts.get(spec)
        if fn is None:
            try:
                fn = tkfont.Font(font=spec).measure
                fonts[spec] = fn
            except (tk.TclError, RuntimeError):
                if not allow_nominal:
                    return None
                # No interpreter behind this instance, or none yet — every
                # headless draw test. The palette's font is mono, so the nominal advance is
                # the real answer there rather than a stand-in, and it is the
                # same number the field's caret already steps by.
                advance = abs(spec[1]) * 2 // 3
                fn = lambda s, _w=advance: len(s) * _w  # noqa: E731
                fn._nominal = True
                fonts[spec] = fn
        elif not allow_nominal and getattr(fn, "_nominal", False):
            return None
        return fn

    def _measure(self, c, spec):
        """A text-width function for `spec` on the target that is drawing.

        Through `c` and not always through Tk, because the two do not agree:
        the palette measures a prefix to place the `.hit` tint over the
        letters that matched, and measuring in Tk's metrics while GDI+ draws
        the glyphs put the tint further off with every character
        (`.shots/12-compact-palette.png`, where the highlight and the text it
        was highlighting had come apart).

        The Tk answer is cached per spec, because building a `tkfont.Font`
        asks the interpreter for metrics and the palette would otherwise do it
        per row per keystroke. `GdiCanvas` does its own caching.
        """
        measure = getattr(c, "measure", None)
        if measure is not None:
            return lambda text: measure(text, spec)[0]
        return self._tk_measure(spec, allow_nominal=True)

    def _eased(self, target: float) -> float:
        """This frame's drawn level, one step closer to `target` than the last.

        ui.py's one-pole, at the same 30 ms tick and the same two time
        constants (rise 60 ms → 0.3935, fall 160 ms → 0.1639 — hardcoded in
        ui.py rather than recomputed, for the reason flow/ui.py:995-1000
        states): peaks fall slower than they rise, so a loud spike does not
        vanish in the frame it arrived in.
        """
        alpha = LEVEL_RISE_ALPHA if target > self._eased_level else LEVEL_FALL_ALPHA
        self._eased_level += (target - self._eased_level) * alpha
        return self._eased_level

    @staticmethod
    def _norm(db: float) -> float:
        return max(0.0, min(1.0, (db - DB_FLOOR) / (DB_CEIL - DB_FLOOR)))
