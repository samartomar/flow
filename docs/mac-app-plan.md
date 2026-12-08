# Flow on a Mac as a real app — the lasting fix

Written 2026-12-08, after two days of trying to make Flow, run from a terminal, work on a
real Mac (Apple M5 Pro, macOS 27.2.1, Tk 9.0.4). **Windows is out of scope and must not
change.** Every step below is Mac-only code, behind `sys.platform == "darwin"` or in new
files, and the Windows legs of CI stay green.

**Everything Windows does, item by item, and which step closes each Mac gap:**
[mac-parity.md](mac-parity.md). That list sets the order of the work.

**Waiting for the next launcher rebuild** (each rebuild asks for the three permissions
again, so changes to `native/flow_app.swift` are batched; Samar, 2026-12-08):
- the menu's Fn tip shows only when Fn is a chosen talk key (in the source, not yet built)

## Where it stands

What works on the Mac, checked on the machine:

- Speech to text on the GPU (Parakeet through Metal). A self-drive run with `say` audio
  passed dictation, corrections, undo, send, calibrate and learning.
- The microphone, once macOS allows it. Flow Home > Settings > Check microphone says
  "Audio detected".
- The pill draws in the right place without the dark square, and the right-click menu
  opens above it.
- The key helper (`native/flow_keys.swift`) builds. On the `mac/parity` branch (not yet
  committed) Fn is a talk key: hold to talk, tap for hands-free, beside Control+Command.

What does not work, so nobody can dictate:

1. **No way to start listening.**
   - The keys (Fn, Control+Command) need Input Monitoring.
   - A left press on the pill has not reached Flow since 2026-12-06, when the window was
     cut to the pill's shape (`flow.ui.mac_shape`: non-opaque `NSWindow`, clear
     background, `CALayer` mask). Before that change, holds were logged
     (`~/.flow/diag.jsonl`, two `hold` rows on 2026-12-06).
   - Since then, a live trace has never seen a left press at the pill's position, even
     from a thread that reads `NSEvent.pressedMouseButtons`. A right-click on the pill
     does arrive.
   - Tap to click is off on that Mac, so tap-to-click is not the explanation. The cause
     is still unknown. Making the window unmovable by AppKit (`setMovable:NO`) did not
     help, and was reverted.
2. **Permissions go to the wrong app, and nothing asks for them.**
   - macOS charges every permission to the *responsible* app: Terminal, or, inside the
     Claude desktop app, a hidden `claude` helper under
     `~/Library/Application Support/Claude/claude-code/<version>/`, whose path changes
     with every update.
   - The key helper only preflights (`CGPreflightListenEventAccess`) and by design never
     calls a request API. So Flow never appears in System Settings by itself, and the
     person has to add the right app with "+" and restart it.
   - Measured 2026-12-08: Microphone was on for Terminal and for `claude`; Input
     Monitoring and Accessibility were off for both.
3. **The Tk pill fights macOS.**
   - Tk cannot draw a transparent pixel (hence the `CALayer` mask hack).
   - Tk cannot make a non-activating panel (`-class nspanel` is ignored), so a click
     brings Python to the front.
   - Its click delivery is the open question in (1).

How the Mac apps that work do it (read from their sources 2026-12-08):

- **FreeFlow** (`zachlatta/freeflow`):
  - A signed `.app`, with "hold Fn to talk, Command-Fn to toggle" read by a
    `CGEventTap`.
  - Setup tells people to set Keyboard > "Press fn key to" > Do Nothing.
  - The overlay is an `NSPanel` (`.borderless, .nonactivatingPanel`, clear and
    non-opaque, `.screenSaver` level, `.canJoinAllSpaces`) with
    `ignoresMouseEvents = true` except while a single-click Stop button shows.
  - Recording never starts from the overlay.
- **FluidVoice** (`altic-dev/FluidVoice`):
  - The same panel shape, and Right Option by default.
  - Its overlay is visible only while recording.

## Two principles before any code

1. **Show Samar what changes for him before changing anything.** The first deliverable is
   a short walkthrough, not code. For each step it covers:
   - what he does and sees on the Mac
   - what each macOS dialog will say
   - what is different from today
   - what he gives up, if anything

   Use pictures or a mock where it helps. Each phase starts the same way: what this
   phase means for you, then a yes, then the work.
2. **Nothing new from outside.** The fix uses only what macOS and this repo already have:
   - Swift compiled locally, as `flow_keys.swift` already is
   - signing with a certificate made on this Mac (`scripts/build_mac_app.py`), free and
     with no account; unlike ad-hoc signing it keeps the permissions across a rebuild
     (`docs/decisions.md`, 2026-12-08)
   - no new Python dependencies (R16), no frameworks, and no paid Apple Developer ID

   A Developer ID and notarisation stay an optional later step, for handing Flow to
   other people. They are never a requirement for Flow to work on Samar's own Mac.

## The fix: Flow.app, a native shell around the Python core

The Python stays the brain: session, decoders, Refine and Ask, Home, the profile.

A small native app, written in Swift, becomes what macOS sees. It owns everything macOS
gates or draws badly from Tk:

- the permissions
- the keys
- the paste
- the pill window

### Phase 0 — settle the pill click (half a day, do first)

Find out whether `mac_shape` broke the left press, so the shell does not repeat it.

1. Add `FLOW_MAC_NO_SHAPE=1`, read only on darwin, to skip `_mac_reshape`.
2. Have a person hold the pill with shaping on and off. Read `~/.flow/diag.jsonl` for a
   `state` → `listening` row each time.
3. Record the answer in `docs/decisions.md`.
4. If shaping is the cause and a fix is cheap, ship it.

Either way, Phase 3 replaces this window.

### Phase 1 — Flow.app that macOS attributes to Flow

- **The bundle.** `scripts/build_mac_app.py` builds `dist/Flow.app`:
  - a Swift launcher `Contents/MacOS/Flow`
  - an `Info.plist` with `CFBundleIdentifier` (pick one, for example
    `dev.samartomar.flow`)
  - `LSUIElement` (menu-bar app, no Dock tile), or not; decide and record it
  - `NSMicrophoneUsageDescription`
  - `NSSpeechRecognitionUsageDescription`, if the Apple recogniser stays
- **The launcher.** It starts the Python core as its child (the repo's `.venv` Python,
  or `uv run`). A child of an app started by LaunchServices is attributed to that app,
  so every grant names **Flow**. Check that on the machine before building on it.
- **Signing.**
  - Ad-hoc signing (`codesign -s -`), built on the Mac itself: free, and enough for
    Flow to work on that Mac.
  - TCC ties a grant to the code signature, so rebuilding the launcher can drop the
    grants. Keep the launcher small and rarely rebuilt, and say so when it happens.
  - A Developer ID is only for handing Flow to other people. It is optional and later,
    and never needed here.
- **Install.** One command copies `Flow.app` to `~/Applications` (or `/Applications`).
  Opening it from Finder, Spotlight or the Dock is the way to run Flow on a Mac. The
  README says `uv run flow` is for development.

### Phase 2 — Flow asks for its own permissions

- **The calls.** On first launch, Flow.app calls the request APIs that put Flow in the
  list and open macOS's own dialog:
  - `CGRequestListenEventAccess()` (Input Monitoring)
  - `AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt: true])` (Accessibility)
  - `AVCaptureDevice.requestAccess(for: .audio)` (Microphone)

  They run once, in order, at a moment the person is watching, never mid-dictation.
- **Reverse the old rule.** This reverses the key helper's "never request" rule, and only
  inside Flow.app. The terminal path keeps preflight-only, so a test run never raises a
  dialog. `tests/test_keys_mac.TheHelperSource` pins that rule for the helper; Flow.app
  gets its own source test.
- **A setup card in Flow Home.** It shows each permission as on or off, with a button
  that opens that exact page:
  - `x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent`
  - `?Privacy_Accessibility`
  - `?Privacy_Microphone`

  It also covers the Fn tip ("Press fn key to: Do Nothing", in the Keyboard pane).
- **Relaunch.** When a grant changes, Home offers "Relaunch Flow". An Input Monitoring
  grant only takes effect in a new process.

### Phase 3 — a native pill

Since 2026-12-08 the pill is off screen under Flow.app unless a panel is open or Show the
pill was picked; the menu-bar icon shows listening and speaking (`docs/decisions.md`).
So the native pill matters most for its panels, and its idle capsule only for those who
show it.

- **The window.** An `NSPanel` owned by Flow.app:
  - `.borderless, .nonactivatingPanel`
  - `isOpaque = false`, `backgroundColor = .clear`
  - `.floating` or `.statusBar` level
  - `canJoinAllSpaces` and `fullScreenAuxiliary`
  - `hidesOnDeactivate = false`
  - a content view that returns `acceptsFirstMouse = true`

  It draws the capsule and its states: idle, listening with a level, working, notice,
  panel. Take the look from `flow/ui_compact.py` and `paint`.
- **Gestures: the Windows workflow, unchanged** (Samar, 2026-12-08: "workflow can not
  change"). The native pill does exactly what the Tk pill does today, read from
  `flow/ui_compact.py`, and nothing else:
  - press-and-hold talks (`PILL_HOLD_SEC`, 0.30 s)
  - a tap on the capsule toggles this app's landing, paste at once or wait as a draft
    (`_toggle_landing`; a job waiting comes first, and without keys a tap cycles the
    mode, as on Windows)
  - a tap on the pin end (`PIN_HIT`) pins the paste to the window you were in, or lets
    it go (`_toggle_pin`)
  - right-click (and Control-click, two-finger click) opens the same menu
  - dragging moves the pill
  - the keys keep their Windows meaning: hold to talk, tap for hands-free, the Ask chord
  A Mac may add (Fn as a talk key, the permissions card), never take away or remap.
- **The protocol.** The pill and the Python core talk over the same kind of line
  protocol as `flow-keys`: state in, gestures out. The Python side gets a thin adapter
  with the surface `__main__` drives `CompactPill` through, so the session code does not
  change.
- **Keep the Tk pill:**
  - on Windows: unchanged, and the shipped pill
  - on Linux
  - on a Mac without Flow.app (`uv run flow`)

  Delete nothing that Windows uses.

### Phase 4 — the keys and the paste move into Flow.app

- Fold `flow_keys.swift` (tap, paste, front-app tracking) into the Flow.app process, so
  one bundle holds Input Monitoring and Accessibility. Keep the same line protocol so
  `flow/keys_mac.py` barely changes.
- Control+Command is the Mac talk key, as Control+Win is on Windows. Fn talks only for a
  profile that chooses it (decisions.md 2026-12-08, "Fn is not a talk key by default").

### Phase 5 — ship

- A DMG, notarisation once there is a Developer ID, and the README's Mac section
  rewritten around "open Flow".
- The checklist in NEEDS_YOU "Mac desk checks", redone with Flow.app.

## What "done" means

1. **First run.** On a Mac where Flow has never run, someone downloads or builds
   Flow.app and opens it. Three macOS dialogs name **Flow**, each with a button to the
   right page.
2. **Dictation.** After switching Flow on, they hold Fn in TextEdit, speak and let go,
   and the words are pasted there. They also click the pill and speak (hands-free), then
   click again to stop.
3. **No terminal.** No terminal, no "+" in System Settings, and no knowledge of which app
   is "responsible".
4. **Windows is untouched.** Every Windows test passes unchanged, and `git diff main`
   shows no change to a Windows code path's behaviour.

## Rules for the work

- Follow AGENTS.md:
  - Check `main`'s rulesets and branch protection before pushing.
  - Use a pull request for every change to `main`.
  - Name any rule bypass and wait for Samar's yes.
- No claim of "fixed" until a real press on the real Mac has been seen in
  `~/.flow/diag.jsonl` or a live trace. Tests pinning a guess are not evidence.
- R16 (no new Python runtime dependencies) holds: the native parts are Swift, compiled
  locally as `flow_keys.swift` already is.
- Comments say why, with evidence, in the repo's style.
