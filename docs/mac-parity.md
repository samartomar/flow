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
| Drag | Moves, across every monitor | Unchecked. Clamped to the main screen only | 5 Native pill |
| The pill never takes focus | `WS_EX_NOACTIVATE` | **Missing**: a click brings Python to the front | 5 Native pill |
| Strip while listening | "let go to paste", "each pause pastes" | Says "paste" since the Mac left Lite (2026-12-09). Unchecked by hand | done |
| Escape closes the card | Global ctrl+alt+Esc | Only while Flow is the front app | 2 Shortcuts |
| Ask's eye (screen context) | Captures the window you were in | **Missing** (`screen.capture` is Windows-only) | 6 Ask's eye |
| Workspace switcher | Type-ahead box | Unchecked. Shows as a dark rectangle (not cut to shape) | 5 Native pill |

## Keys

| Key | Windows | Mac today | Closed by |
|---|---|---|---|
| Talk chord, hold and tap | ctrl+win | ctrl+cmd. **Works** through Flow.app (18:47: hands-free, pasted twice). Fn only if chosen | done |
| Third key ends the hold | ctrl+win+d | Same state machine. Unchecked | desk check |
| Ask chord, hold | ctrl+alt+win | ctrl+opt+cmd. Unchecked | desk check |
| Ask chord, tap: live voice | `ask-toggle` | **Missing**: the Mac copy has no tap (`keys_mac.py`) | 2 Shortcuts |
| Paste last | alt+shift+Z | **Missing** | 2 Shortcuts |
| Rewrite ("polish that" without speaking) | alt+shift+X | **Missing** | 2 Shortcuts |
| Hands-free | ctrl+alt+Space | **Missing** (tapping the chord works instead) | 2 Shortcuts |
| Send a held draft | ctrl+alt+Enter | **Missing** | 2 Shortcuts |
| Close the card | ctrl+alt+Esc | **Missing** | 2 Shortcuts |
| Cycle the mode | ctrl+alt+M | **Missing** | 2 Shortcuts |
| Quit | ctrl+alt+Q | **Missing** (⌘Q only while Flow is in front) | 2 Shortcuts |
| Home › Shortcuts rows for these | Rebindable | Hidden on a Mac | 2 Shortcuts |

These need the helper's tap to *take* a key, as `RegisterHotKey` does. Today it only
listens. An active tap needs the same Input Monitoring grant plus Accessibility, both of
which Flow.app asks for.

## Where the words land

| Behaviour | Windows | Mac today | Closed by |
|---|---|---|---|
| Paste into the app you were in | SendInput | **Works** through Flow.app (18:47: `landed pasted`, 20 and 43 words) | done |
| Consecutive holds join with a space | The paste run | **Wrong**: no paste run, so "there.How are you" | 1 Paste run |
| Spoken corrections and undo of a Type paste | Keyboard hook + Backspace take-back | **Off** ("that paste can't be changed") | 1 Paste run |
| Refine piece replaced in place, "done" | Paste run | **Off** | 1 Paste run |
| Per-app landing, per-program styles and notes | From the front app | On (2026-12-09): `flow/windows_mac.py` feeds it. Unchecked by hand | done |
| History "went to" | Front app | The app's executable name (2026-12-09). Unchecked | done |
| Clipboard put back after a paste | 0.6 s, warns on image or files | 8 s; an image or files on the clipboard is lost without a word | 3 Terminal, clipboard |
| Terminal guard: trailing newline | Terminals and editor terminals | Bare terminals only; a newline into a VS Code terminal runs the line | 3 Terminal, clipboard |
| Multi-line into a terminal | Refused only where pastes are not bracketed | Refused in every terminal, even iTerm2, Ghostty, kitty and Warp | 3 Terminal, clipboard |

## Setup and the app

| Behaviour | Windows | Mac today | Closed by |
|---|---|---|---|
| Install, then open from the Start menu | Setup + shortcut | `scripts/build_mac_app.py`, then open Flow from Spotlight or Finder | done |
| Permissions | None needed | **Works**: Flow.app asks, and all three are Flow's | done |
| Permissions survive an update | Nothing to survive | **Works**: two rebuilds kept them (Flow's own certificate). A build that lost one asks again by itself | done |
| First run opens Home's five steps | Yes | Same five steps, **no permissions step** | 4 First run |
| One Flow at a time; a second launch opens Home | Named mutex | Lock file. Unchecked | desk check |
| Tray icon: Open Flow, Paste last, Show the pill, Quit | Notification area | Flow.app's menu-bar icon has them. Rows unchecked by hand | desk check |
| Tray icon shows listening and speaking | The pill's colour | Flow.app's icon: microphone, speaker, waveform, pin. Microphone seen; speaker unchecked by hand | done |
| Home in its own window | Edge `--app` window | Only with Chrome, Edge or Brave installed; with Safari alone, a new tab every time | 4 First run |
| Microphone capture | Yes | **Works** (holds heard 4 and 16 words) | done |
| Speech to text | CUDA/Vulkan Parakeet | **Works**: Parakeet on Metal, 14.5 errors per 100 words | done |
| Spoken replies | SAPI | `say`, about 0.6 s to first audio. Barge-in unchecked | desk check |
| Key helper build | — | Needs Xcode Command Line Tools on first launch | 3 Terminal, clipboard |
| Start at login | Not on Windows either | Not on the Mac either | later, both |

## Next

Planned 2026-12-09 (`docs/decisions.md`, "Mac parity, planned"): the same keys and
behaviour as Windows, built from macOS's own pieces. One branch and one pull request a
slice, each merged before the next is cut. Each ends with a real use on this Mac in the
log, new tests for the Mac behaviour, and both CI legs green.

1. **`mac/paste-run`.** The helper's listen-only tap already says *a key was typed*
   (`k`); it also says *a mouse button went down* (`c`, no position). Those end a run as
   on Windows. Take-back is Backspaces the helper posts only after checking the same
   window is still in front, counted by Windows' `inject.backspaces` (refuses when
   unsure, 800 at most). Closes: joined holds, spoken corrections and undo of a Type
   paste, Refine pieces in place.
2. **`mac/shortcuts`.** The eight shortcuts through Carbon `RegisterEventHotKey`, the
   Windows letters with Alt→Option and Win→Cmd; the Ask chord's tap for live voice; Home
   › Shortcuts on a Mac, with clashes (⌃⌥Space and the input-source shortcut) and
   failures shown; ctrl+opt shortcuts given up while VoiceOver runs; Quit closes Flow.app.
3. **`mac/terminal-clipboard`.** Windows' terminal rules by bundle ID (editors that host a
   terminal lose the trailing newline; terminals that bracket pastes, each checked here,
   take multi-line). The clipboard moves into the helper on NSPasteboard: every type kept
   and put back just after the paste's `ok`, a copy made meanwhile left alone. Flow.app
   carries the helper built; the `osascript` paste stays only for a terminal run without
   it.
4. **`mac/first-run`.** A Mac-only permissions step after Welcome, skipped when all three
   are on; under Flow.app, Home in a WKWebView window of its own.
5. **Native pill** (NSPanel, never takes focus, every display, the workspace box). Its own
   design round first.
6. **Ask's eye** on ScreenCaptureKit. Screen Recording is asked the first time the eye
   is armed, never at launch.

Spoken replies stay on `say`; if barge-in fails its desk check, AVSpeechSynthesizer is a
fix of its own. A Developer ID and notarisation stay the step for handing Flow to others.
