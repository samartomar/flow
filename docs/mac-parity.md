# Flow on a Mac: everything Windows does, and where the Mac stands

Written 2026-12-08 from a read of the code on `mac/parity` against Windows, plus what
`~/.flow/diag.jsonl` shows from real use on the M5 Pro (macOS 27.2.1). The rule
(Samar, 2026-12-08): **the Mac keeps the Windows workflow exactly. It may add, never
remap or drop.** Windows is not changed by any of this.

Status: **Works** means seen working on this Mac. **Unchecked** means the code exists and
nobody has watched it run here. **Off** means it is switched off on a Mac. **Missing**
means there is no Mac code. **Wrong** means it runs and does the wrong thing.

## Why most gaps were there, and what closed them

A Mac ran as **Lite**, which was built for a Flow that cannot paste and was a stand-in
from before anyone could test on a Mac. Since 2026-12-09 the compact pill on a Mac that
pastes runs the full path (`surface_lite` in `flow/__main__.py`), and
`flow/windows_mac.py` answers the window questions (`foreground_hwnd`, `window_alive`,
`window_pid`, `window_title`, `classify`, `bring_forward`) by window-server number and
Accessibility. Still Lite on a Mac: `--lite`, `--no-paste`, the shipped (non-compact)
design, and the Windows hotkey module.

Under Flow.app the pill is off screen by default; its rows below apply once it is shown
(menu bar > Show the pill).

## The pill

Under Flow.app the pill is off screen unless a panel is open or Show the pill was
picked (2026-12-08). The menu-bar icon shows a microphone while Flow listens and a
speaker while it talks. Everything below still applies once it is shown.

| Behaviour | Windows | Mac today | Closed by |
|---|---|---|---|
| Hold the pill to talk | Hold 0.30 s, talk, let go to land | **Works** (2026-12-08, after the shape fix) | done |
| A short hold | Counts as a hold from 0.30 s | **Wrong once**: a 629 ms press at 16:55 started nothing. It is now traced with `moved` | next trace |
| Tap the capsule | Toggles this app between paste at once and wait as a draft | Out of Lite (2026-12-09): the app is known. Unchecked by hand | done |
| Tap the pin end | Pins the paste to the window you were in | **Works** (2026-12-09: pinned paste from another app, then back). Menu bar: Pin to <app> / Unpin | done |
| Right-click menu | Modes, Refine writes, Ask answers through, Paste last, workspace, Open Flow | **Works** (opens). Rows unchecked | desk check |
| Menu: Hold a draft for this app; Live voice in Ask | Checkboxes | On (2026-12-09). Unchecked by hand | done |
| Menu: Quit Flow (Mac only; Windows quits from the tray) | — | **Fixed**: the traceback on quit is gone. Unchecked by hand | done |
| Drag | Moves, across every monitor | Unchecked. Clamped to the main screen only | Native pill |
| The pill never takes focus | `WS_EX_NOACTIVATE` | **Missing**: a click brings Python to the front | Native pill |
| Strip while listening | "let go to paste", "each pause pastes" | Says "paste" since the Mac left Lite (2026-12-09). Unchecked by hand | done |
| Escape closes the card | Global ctrl+alt+Esc | Only while Flow is the front app | Keys |
| Ask's eye (screen context) | Captures the window you were in | **Missing** (`screen.capture` is Windows-only) | Later, its own phase |
| Workspace switcher | Type-ahead box | Unchecked. Shows as a dark rectangle (not cut to shape) | Native pill |

## Keys

| Key | Windows | Mac today | Closed by |
|---|---|---|---|
| Talk chord, hold and tap | ctrl+win | ctrl+cmd. **Works** through Flow.app (18:47: hands-free, pasted twice). Fn only if chosen | done |
| Third key ends the hold | ctrl+win+d | Same state machine. Unchecked | Flow.app |
| Ask chord, hold | ctrl+alt+win | ctrl+opt+cmd. Unchecked | Flow.app |
| Ask chord, tap: live voice | `ask-toggle` | **Missing**: the Mac copy has no tap (`keys_mac.py`) | Keys |
| Paste last | alt+shift+Z | **Missing** | Keys |
| Rewrite ("polish that" without speaking) | alt+shift+X | **Missing** | Keys |
| Hands-free | ctrl+alt+Space | **Missing** (tapping the chord works instead) | Keys |
| Send a held draft | ctrl+alt+Enter | **Missing** | Keys |
| Close the card | ctrl+alt+Esc | **Missing** | Keys |
| Cycle the mode | ctrl+alt+M | **Missing** | Keys |
| Quit | ctrl+alt+Q | **Missing** (⌘Q only while Flow is in front) | Keys |
| Home › Shortcuts rows for these | Rebindable | Hidden on a Mac | Keys |

These need the helper's tap to *take* a key, as `RegisterHotKey` does. Today it only
listens. An active tap needs the same Input Monitoring grant plus Accessibility, both of
which Flow.app asks for.

## Where the words land

| Behaviour | Windows | Mac today | Closed by |
|---|---|---|---|
| Paste into the app you were in | SendInput | **Works** through Flow.app (18:47: `landed pasted`, 20 and 43 words) | done |
| Consecutive holds join with a space | The paste run | **Wrong**: no paste run, so "there.How are you" | Paste run |
| Spoken corrections and undo of a Type paste | Keyboard hook + Backspace take-back | **Off** ("that paste can't be changed") | Paste run |
| Refine piece replaced in place, "done" | Paste run | **Off** | Paste run |
| Per-app landing, per-program styles and notes | From the front app | On (2026-12-09): `flow/windows_mac.py` feeds it. Unchecked by hand | done |
| History "went to" | Front app | The app's executable name (2026-12-09). Unchecked | done |
| Clipboard put back after a paste | 0.6 s, warns on image or files | 8 s; an image or files on the clipboard is lost without a word | Paste run |
| Terminal guard: trailing newline | Terminals and editor terminals | Bare terminals only; a newline into a VS Code terminal runs the line | Paste run |
| Multi-line into a terminal | Refused only where pastes are not bracketed | Refused in every terminal, even iTerm2, Ghostty, kitty and Warp | Paste run |

## Setup and the app

| Behaviour | Windows | Mac today | Closed by |
|---|---|---|---|
| Install, then open from the Start menu | Setup + shortcut | `scripts/build_mac_app.py`, then open Flow from Spotlight or Finder | done |
| Permissions | None needed | **Works**: Flow.app asks, and all three are Flow's | done |
| Permissions survive an update | Nothing to survive | **Works**: two rebuilds kept them (Flow's own certificate). A build that lost one asks again by itself | done |
| First run opens Home's five steps | Yes | Same five steps, **no permissions step** | Flow.app |
| One Flow at a time; a second launch opens Home | Named mutex | Lock file. Unchecked | Flow.app |
| Tray icon: Open Flow, Paste last, Show the pill, Quit | Notification area | Flow.app's menu-bar icon has them. Rows unchecked by hand | Flow.app |
| Tray icon shows listening and speaking | The pill's colour | Flow.app's icon: microphone, speaker, waveform, pin. Microphone seen; speaker unchecked by hand | done |
| Home in its own window | Edge `--app` window | Only with Chrome, Edge or Brave installed; with Safari alone, a new tab every time | Flow.app |
| Microphone capture | Yes | **Works** (holds heard 4 and 16 words) | done |
| Speech to text | CUDA/Vulkan Parakeet | **Works**: Parakeet on Metal, 14.5 errors per 100 words | done |
| Spoken replies | SAPI | `say`, about 0.6 s to first audio. Barge-in unchecked | desk check |
| Key helper build | — | Needs Xcode Command Line Tools on first launch | Flow.app ships it built |
| Start at login | Not on Windows either | Not on the Mac either | later, both |

## Next

Done: Flow.app (Phases 1 and 2), the menu bar as the pill, permissions that survive a
rebuild, and the Mac out of Lite with a working pin (2026-12-09). In order:

1. **Check what leaving Lite switched on**, by hand on this Mac, each a real use in the
   log: the tap's per-app landing (paste at once / wait as a draft), Hold a draft for
   this app, Live voice in Ask, History's "went to", the "paste" wording, a speaker icon
   during a spoken reply. Also time the Mac foreground poll inside Flow.app (it runs
   every frame; measured only from a shell so far).
2. **Keys and the paste run**: the helper takes the Windows combos (an active event
   tap) and reports keystrokes for the paste run. Closes the eight missing shortcuts,
   joined holds ("there.How"), spoken corrections and undo of a Type paste, Refine
   pieces, and the terminal and clipboard differences.
3. **First run**: Home's five steps gain a permissions step, and Home opens in its own
   window with Safari alone.
4. **Native pill** (Phase 3): for the panels mostly, since the pill itself is hidden
   under Flow.app: never takes focus, every display, the workspace box.
5. **Ask's eye** (a screenshot of the window you are in), its own phase.
6. **Handing Flow to other people**: an Apple Developer ID and notarisation, so
   permissions survive updates on their Macs and Gatekeeper opens Flow without a warning.

Each step ends with a real use on this Mac in the log, and every existing test passing.
