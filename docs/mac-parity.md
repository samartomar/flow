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
| Drag | Moves, across every monitor | The same: displays from NSScreen, placed under the pointer, a drag crosses them (2026-12-09) | done (5) |
| The pill never takes focus | `WS_EX_NOACTIVATE` | Its window prevents activation as an NSPanel does, on every Space; `FLOW_MAC_NO_PANEL=1` turns it off. Click not yet watched by hand (2026-12-09) | done (5) |
| Strip while listening | "let go to paste", "each pause pastes" | Says "paste" since the Mac left Lite (2026-12-09). Unchecked by hand | done |
| Escape closes the card | Global ctrl+alt+Esc | ctrl+opt+Esc from any app (Carbon hot key, 2026-12-09). Unchecked by hand | done (2) |
| Ask's eye (screen context) | Captures the window you were in | The same, on ScreenCaptureKit through the key helper, with the violet glow round it; Screen Recording asked the first time the eye is armed (2026-12-09). Not yet seen with a real picture: the screen was locked here | done (6) |
| Workspace switcher | Type-ahead box | Cut to its rounded shape, and it takes the keyboard on purpose, as on Windows (2026-12-09) | done (5) |

## Keys

| Key | Windows | Mac today | Closed by |
|---|---|---|---|
| Talk chord, hold and tap | ctrl+win | ctrl+cmd. **Works** through Flow.app (18:47: hands-free, pasted twice). Fn only if chosen | done |
| Third key ends the hold | ctrl+win+d | Same state machine. Unchecked | desk check |
| Ask chord, hold | ctrl+alt+win | ctrl+opt+cmd. Unchecked | desk check |
| Ask chord, tap: live voice | `ask-toggle` | Same tap, same timing (2026-12-09). Unchecked by hand | done (2) |
| Paste last | alt+shift+Z | opt+shift+Z (2026-12-09). Unchecked by hand | done (2) |
| Rewrite ("polish that" without speaking) | alt+shift+X | opt+shift+X (2026-12-09). Unchecked by hand | done (2) |
| Hands-free | ctrl+alt+Space | ctrl+opt+Space (2026-12-09); Home says when macOS's input-source shortcut also uses it | done (2) |
| Send a held draft | ctrl+alt+Enter | ctrl+opt+Return (2026-12-09). Unchecked by hand | done (2) |
| Close the card | ctrl+alt+Esc | ctrl+opt+Esc (2026-12-09). Unchecked by hand | done (2) |
| Cycle the mode | ctrl+alt+M | ctrl+opt+M (2026-12-09). Unchecked by hand | done (2) |
| Quit | ctrl+alt+Q | ctrl+opt+Q quits Flow.app too (2026-12-09). Unchecked by hand | done (2) |
| Home › Shortcuts rows for these | Rebindable | Rebindable, in Windows' or the Mac's names; VoiceOver and clash notes | done (2) |

The shortcuts are Carbon hot keys held by the helper (decisions.md 2026-12-09): they take
the key as `RegisterHotKey` does and need no permission. While VoiceOver runs, the
ctrl+opt ones are given back to it; Paste last and Rewrite stay.

## Where the words land

| Behaviour | Windows | Mac today | Closed by |
|---|---|---|---|
| Paste into the app you were in | SendInput | **Works** through Flow.app (18:47: `landed pasted`, 20 and 43 words) | done |
| Consecutive holds join with a space | The paste run | The paste run (2026-12-09). Unchecked by voice | done (1) |
| Spoken corrections and undo of a Type paste | Keyboard hook + Backspace take-back | The helper's `k`/`c` and guarded Backspaces (2026-12-09). Unchecked by voice | done (1) |
| Refine piece replaced in place, "done" | Paste run | Paste run (2026-12-09). Unchecked by voice | done (1) |
| Per-app landing, per-program styles and notes | From the front app | On (2026-12-09): `flow/windows_mac.py` feeds it. Unchecked by hand | done |
| History "went to" | Front app | The app's executable name (2026-12-09). Unchecked | done |
| Clipboard put back after a paste | 0.6 s, warns on image or files | 0.5 s after the paste, every type kept (images, files, rich text) through NSPasteboard; a copy made meanwhile is kept (2026-12-09) | done (3) |
| Terminal guard: trailing newline | Terminals and editor terminals | Terminals, and editors that host one (VS Code and forks, JetBrains, Zed) by bundle id (2026-12-09) | done (3) |
| Multi-line into a terminal | Refused only where pastes are not bracketed | The same: Terminal, iTerm2, Ghostty, kitty, WezTerm, Alacritty, Hyper, Tabby and Warp take it; others refuse. Not watched by hand | done (3) |

## Setup and the app

| Behaviour | Windows | Mac today | Closed by |
|---|---|---|---|
| Install, then open from the Start menu | Setup + shortcut | `scripts/build_mac_app.py`, then open Flow from Spotlight or Finder | done |
| Permissions | None needed | **Works**: Flow.app asks, and all three are Flow's | done |
| Permissions survive an update | Nothing to survive | **Works**: two rebuilds kept them (Flow's own certificate). A build that lost one asks again by itself | done |
| First run opens Home's eight steps | Yes | The same ordered proofs, with live Microphone, Input Monitoring and Accessibility ticks after Welcome, OS-specific keys and relaunch help through Flow.app | done (4) |
| One Flow at a time; a second launch opens Home | Named mutex | Lock file. Unchecked | desk check |
| Tray icon: Open Flow, Paste last, Show the pill, Quit | Notification area | Flow.app's menu-bar icon has them. Rows unchecked by hand | desk check |
| Tray icon shows listening and speaking | The pill's colour | Flow.app's icon: microphone, speaker, waveform, pin. Microphone seen; speaker unchecked by hand | done |
| Home in its own window | Edge `--app` window | Flow.app's own window (WKWebView), with no browser needed; a terminal run still uses a browser (2026-12-09) | done (4) |
| Microphone capture | Yes | **Works** (holds heard 4 and 16 words) | done |
| Speech to text | CUDA/Vulkan Parakeet | **Works**: Parakeet on Metal, 14.5 errors per 100 words | done |
| Spoken replies | SAPI | `say`, about 0.6 s to first audio. Barge-in unchecked | desk check |
| Key helper build | — | Built into Flow.app, used while it matches the source; otherwise compiled once (2026-12-09) | done (3) |
| Start at login | Not on Windows either | Not on the Mac either | later, both |

## Next

**Status, 2026-12-09:** all six slices are built and merged, PRs #32 to #37. What only a
person at the Mac can confirm (voice, macOS's dialogs, real clicks) is
[mac-desk-check.md](mac-desk-check.md); a row above that says "not yet watched by hand"
waits on it.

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
