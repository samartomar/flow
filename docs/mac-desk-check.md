# Mac desk check: the Windows workflow on a Mac

Covers what the suite cannot: real keys, real clicks, macOS's own dialogs, and your
voice. Run it once after the six Mac parity slices (`mac-parity.md` › Next) are merged.
Each line is a thing to do, then what should happen. When one goes wrong, note which
line and what you saw; `~/.flow/flow-app.log` has the rest.

## 0. Build and start

1. `git switch main && git pull`, then `uv run python scripts/build_mac_app.py`.
   *The new build replaces `~/Applications/Flow.app`, and macOS treats it as a new app.*
2. Quit any running Flow first: **Quit Flow** in the menu-bar icon, or the pill's menu.
3. Open `~/Applications/Flow.app`. If macOS asks about the microphone, Input Monitoring
   or Accessibility, allow each one, then **Relaunch Flow** when it offers.

## 1. First run and Home (slice 4)

To see the first run again, quit Flow and set the profile aside:
`mv ~/.flow/profile.json ~/.flow/profile.json.bak`. When you are done, quit Flow and
move it back: `mv ~/.flow/profile.json.bak ~/.flow/profile.json`.

1. Home opens in a window called **Flow**, with no browser tab. Cmd-C, Cmd-V, Cmd-A
   and Cmd-W work inside it.
2. If any permission is off, a **Three switches** step comes after Welcome. Each row
   says **On**, or has a button that shows Flow's sentence and then macOS's dialog.
   Turn one on in System Settings, and the row flips to **On** within 2 seconds.
3. With all three on, start the first run again: there is no permissions step.
4. **Open Flow** in the menu-bar menu brings the same window forward, without a
   second window.

## 2. Shortcuts (slice 2)

1. Home › Settings › Shortcuts lists the shortcuts, written `ctrl+opt+…`.
2. Each one works from any app, the same keys as Windows with Alt as Option and
   Win as Cmd. **Paste last** pastes the last text. **Quit** closes Flow.app.
3. Tap the Ask keys without speaking: the live voice starts.
4. Turn VoiceOver on (Cmd-F5): the Ctrl+Option shortcuts show *off while VoiceOver
   runs*, and VoiceOver's own keys work. Turn it off: they come back.

## 3. Paste run (slice 1)

1. Dictate into TextEdit, then say a correction: the text is replaced where it
   stands.
2. Dictate, then click somewhere else in TextEdit, then correct: Flow says the run
   ended because you clicked. Nothing is deleted.
3. Dictate, type a letter, then correct: the run has ended, as on Windows.

## 4. Terminals and the clipboard (slice 3)

1. Copy an **image** (Cmd-Ctrl-Shift-4, drag). Dictate into TextEdit. Half a second
   later, Cmd-V pastes the image again.
2. Dictate, then copy some text within half a second: your copy is kept, and Flow
   says so.
3. In Terminal or Ghostty, dictate two lines: they arrive as one block, and nothing
   runs until you press Return.
4. In VS Code (or Cursor, or a JetBrains IDE), dictate two lines and send them: they
   are pasted, Return is **not** pressed, and Flow says why. One line still sends.

## 5. The pill (slice 5)

1. Show the pill (menu-bar icon › **Show the pill**). Click it while TextEdit is in
   front: TextEdit stays the active app (its menu bar stays).
2. Drag the pill to a second display, if you have one: it goes, and stays there.
3. Switch Space (Ctrl-→): the pill comes along. Make an app full-screen: the pill
   shows beside it.
4. Open the workspace box: it is rounded with no dark corners, and takes typing.
5. If a click on the pill misbehaves, try again with `FLOW_MAC_NO_PANEL=1` set: that
   turns the panel behaviour off. Saying whether it helps is the useful answer.

## 6. Ask's eye (slice 6)

1. Switch to Ask, arm the eye (the pill's eye, or say "look at this"). The **first
   time**, macOS asks about Screen Recording for Flow. Allow it, relaunch Flow when
   macOS says to, and arm again.
2. The window you were in glows violet. Clicks go through the glow to the window.
3. Ask a question about what is on it: the answer shows it was seen.
4. Lock the screen, unlock, and arm again: it either works, or says the picture came
   back blank. It never hangs.
