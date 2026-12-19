# DeskDive in Flow

## Current readiness

Follow the [DeskDive guide](../deskdive.md) to set up and use the integration.
The inline setup is on `main` at `1461e8f`. The third pill launches DeskDive’s
native HUD. Ask uses its own MCP session independently of the pill, with its
existing controls. [Setup entry point #98](https://github.com/samartomar/flow/pull/98),
[Inline setup #100](https://github.com/samartomar/flow/pull/100)

| Check | Evidence |
| --- | --- |
| Signed Flow.app setup | Two clean DeskDive installs completed through inline Settings. The existing Splash Swift-Qwen4 server on port 18870 and Ollama `qwen3-vl:2b` (1.9 GB) both reached Ready. |
| Local vision | Splash and Ollama 2B both read synthetic receipts and targeted Save. Ollama 0.8B was unreliable. The first native 2B benchmark failed and the rerun passed. |
| Third pill | CGEvent clicks in the regular signed app on unmodified `main` launched the selected backend and reached Listening with both providers. In separate runs through a temporary stdin test hook, both answered 63 to 24 + 39 and returned to Listening. Samar previously confirmed live HUD Stop silenced Flow speech and closed the HUD with Splash. |
| Splash installer changes | An isolated Splash 1.8.2 build matched the Homebrew digest and rejected an offline start with an empty cache. Settings detects a busy port before starting a download and reports background preparation while keeping other controls available. Fresh Homebrew installation and a full target-and-draft download followed by GPU inference remain unverified. |
| Ollama 2B speech and vision | The [synthetic voice check](../../scripts/check_desktop_voice.py) passed three of three speech-and-image turns with Metal Parakeet and Ollama 2B. All three color answers matched exactly. A fourth spoken question without an image correctly recalled the first answer. CPU ASR separately transcribed three of three clips. Live 2B microphone and HUD testing remain open. |
| Cross-app transfer | Splash read Calculator’s 758. Samar switched to TextEdit manually, where the insertion spelled out the number. In the [simulated-tool probe](../testing/deskdive-cross-app.md), Splash passed zero of three autonomous trials in each of two runs and two of three with TextEdit focus supplied. Live autonomous focus and exact digit insertion remain open. |
| Displays | Phase 5 used a Retina display and a virtual second display for targeting and disconnect checks. New simulated Quartz and MCP tests cover mixed scales, negative origins, mirrors, monitor selection, reordering and unplugging. Ask now rounds half pixels the same way as DeskDive. A physical second display remains untested. |

The setup and launcher can move to everyday evaluation. Keep hands-free
cross-app editing experimental. The native HUD owns app switching and speech
input. Flow adds no command rewriting, extra confirmations or input interception.

### Remaining live checks

1. In a clean Mac account, install Splash from Settings, download both models,
   run the vision check, then relaunch Flow and verify offline recovery.
2. Select Ollama 2B and use the third pill. Ask three questions by microphone
   in the same HUD, including a follow-up that depends on the first answer.
   Listen for each answer and stop during speech.
3. Repeat the [transfer check](../testing/deskdive-cross-app.md) with real
   apps. Verify the foreground app and the exact document contents independently.
4. Connect a second display in extended mode. Select the nonprimary display in
   Ask, verify targeting there, then unplug it and confirm no further action runs.

## Phase 9 review · 19 December 2026

**Decision.** Keep DeskDive separate. Flow Settings manages the on/off switch,
release checks, installation and one-time model and voice configuration.
The third pill starts native `deskdive run` directly. DeskDive owns the HUD,
microphone, conversation, app switching, actions and Stop. Flow can read
replies aloud when Talkback is enabled. Ask uses its own `deskdive mcp`
session. Keep Ask’s display preference, task UI and response format out of
the native launcher.

**Deployment.** Updated the separate Apple silicon executable from 0.3.0 to
[0.4.0](https://github.com/lymvista/deskdive/releases/tag/v0.4.0). Preserved
Splash on port 18870, Parakeet and Talkback. Synced the active unified-dictate
checkout and restarted the signed regular Flow.app. The integration is on.
Disabling it hides both entry points and stops Flow-launched sessions without
uninstalling DeskDive or forgetting setup. The old automatic window capture
does not take over.

**Updates.** Check for updates reads GitHub’s latest stable release on demand.
For the supported local path, install verifies pinned archive and executable
SHA-256 values and checks MCP in staging before atomic replacement. A new
release needs review of its binary and MCP contract before in-app installation.
Other installs stay under their own package manager. Never update during a
Flow-launched session.

| Check | Result |
| --- | --- |
| Standalone Splash | Typed questions returned 73 and 75 with context retained. |
| Flow launch code | Same answers via the actual native launcher with Parakeet configured, typed prompts and Talkback off. No physical pill click in this run. |
| Speech | Two generated clips transcribed correctly through Parakeet. DeskDive doctor reported 404 at both server roots even though the actual endpoints worked. Removed a false mic warning on normal Ready. |
| Readiness | An Ask-specific JSON test hid the pill despite working native replies. Check model availability after setup without repeating Ask inference. Ollama vision metadata passed. |
| Ask | Updated the two optional observation fields and converted v0.4 JPEG to PNG in memory. Live MCP capture passed on one Mac display. A paused session rejected capture. No automatic resume. |
| Settings | Invoked the Tk toggle off and on with copied preferences. Verified persistence and the live up-to-date result. Both checkouts ran 217 focused tests each with six skips and no failures. |

### Live Splash review · 19 December 2026

**Regular third pill.** The signed app’s Python core launched native DeskDive
with Swift-Qwen4 at 18870 and the running Parakeet server. Samar supplied the
voice requests. One continuous session logged five turns returning to Listening.
Four started macOS speech and one logged zero output. Samar reported that
“Can you hear me?” worked, the Calculator question initially appeared missed,
and DeskDive subsequently read 758 correctly. Calculator independently showed
758. A system audio sample captured Talkback counting from one through eight.
These observations confirm multiple live requests and audible replies. Turn
metadata cannot establish exactly which words were recognized on each attempt.

**Launcher fix.** [DeskDive’s v0.4.0 interactive console](https://github.com/lymvista/deskdive/blob/v0.4.0/src/interactive.rs)
checks whether stdin is a terminal. In a separate test with an unavailable
local endpoint, ordinary pipe input produced exit code 1 after a transport
error. Terminal input left DeskDive alive and paused. Flow now gives the
native process a private terminal for stdin. DeskDive handles recovery and
Resume. Flow adds no command rewriting, retries or microphone rules. The
regression test failed with the old pipe and verifies the interactive input
and quit command. Both checkouts ran 217 focused tests with six skips each
and no failures. The observed live turns above preceded the launcher change.

**Cross-app failure.** The next turn processed three screenshots, recorded
Paused after 4.6 seconds and exited with the original launcher. Receipt.txt
still contained only its heading. After restarting the signed app, regular
Flow opened the updated binary with a terminal on stdin. The same Splash
model spoke about clicking an item in Codex and later about a Calculator
button. A fresh TextEdit check showed no insertion. This is a targeting
failure even though the session remained available for multiple turns.

On macOS, [DeskDive’s native action implementation](https://github.com/lymvista/deskdive/blob/v0.4.0/src/control/native.rs)
sends focus targets to `open -a`, which expects an application name.
[The model tool description](https://github.com/lymvista/deskdive/blob/v0.4.0/src/models/brain/tools.rs)
also suggests window titles. Use TextEdit as the app target and verify
Receipt.txt separately. The actual model arguments were not recorded, so
this mismatch is a possible contributor. Avoid implementing a second
action interpreter in Flow.

**Follow-up verification, corrected by Samar.** The updated third pill opened
a seven-turn session. Samar confirmed that he brought TextEdit forward
manually and heard lengthy speech continue after clicking Stop. The observed
process exits at 08:25:01 and 08:25:02 do not establish when Stop was
clicked. Mark that live Stop test failed. In another session, DeskDive
recovered from Paused and gave two more spoken replies without relaunch.
After a further pause, DeskDive recorded a text action in 107 ms. TextEdit
showed “Seven five eight here.” under Receipt. This verifies literal dictation
after manual focus. The autonomous switch and numeric transfer both failed.
[Native dictation](https://github.com/lymvista/deskdive/blob/v0.4.0/src/control/owner/dialogue.rs)
handles “type” and “dictate” as literal text, so extra words can land in the
document. Flow did not alter the transcript.

**Isolated Splash check.** In a reduced, non-executing test of the native
semantic tool, three natural requests yielded descriptive sentences instead of
the intent value. Clarifying the action names and Mac target in the tool
description produced two correct focus calls and one missing call. Explicit
literal intent and target instructions also worked in isolation. The reduced
test cannot establish what happened in the live sessions. No tool rewriting
or prompting changes were applied to Flow or Splash.

**Talkback fix.** The earlier launcher waited for process shutdown before
cancelling the speaker. Flow now interrupts its own DeskDive playback on
native Stopped or Paused status. Stopped also discards queued late replies.
The playback identity check protects unrelated Ask speech. In an isolated
status test using the real Mac speaker, the speech process exited 11 ms after
the simulated Stopped signal and 4 ms after Paused while the emitting
process stayed alive. This measures signal handling, not HUD click latency.
The signed app restarted with the fix. Both checkouts ran 219 focused tests
with six skips each and no failures.

**Live retest.** Samar confirmed that Talkback spoke the entire count from
1 through 100 cleanly. Mac speech ran for about 45 seconds, and DeskDive
remained open. Full playback passed. In the same session Samar requested a second
count and clicked HUD Stop during speech. He confirmed that speech stopped
and the HUD closed. Both processes disappeared in the same polling interval
after roughly 1.5 seconds of observed playback. This is playback duration,
not click latency. Live Stop passed after the fix. Two more literal dictations added words in
Receipt.txt without producing the exact digits 758.

**Review status.** Live follow-ups, Talkback, HUD Stop, a correct Calculator
reading and literal TextEdit insertion are confirmed. Exact cross-app
transfer remains open. Keep the direct native integration. The next test
should use the original conversational request with a native DeskDive
build or compatible Splash model that reliably supplies action names.
The Ollama comparison is separate from this Splash run.

## Earlier deployment notes

## Phase 8 review

**Current design · direct launch.** The third pill opens DeskDive’s native HUD through `deskdive run`. The separate Flow task and result window has been removed. Flow Settings handles the executable, local model, Flow Parakeet or an external transcription server, and Talkback. Ask continues to use `deskdive mcp`. Earlier sections describe the experiments that preceded this decision.

## Phase 7 recommendation

**Enabled for everyday use on Samar’s Mac with per-question consent.** [Phase 7](#7-everyday-mac-deployment) records which checkout is live, what was verified in the regular interface and what used the test driver. Choose **Ask → Open conversation → Display**. Local AI is selected for the eye. Ordinary Ask remains on Codex. Earlier sections describe historical runs. This is a local deployment, with no published release or merge.

## Product decisions from Samar, 18 December

- Keep DeskDive separately installed and independently updatable. When installed, it is the **only** Ask eye backend. Use one visible eye. Require explicit display consent. Do not inherit permission from the old window preference.
- Support full DeskDive capabilities, including desktop actions, in the first release scope. A user starts a **visible control session** before the agent can act. Preserve DeskDive's local confirmations and emergency stop. No per-action Flow prompt on top of those controls.
- Proposed absent-install behavior: retain the existing window eye for people without DeskDive. If an installed copy is disabled, broken or outdated, show the reason and a repair option. Never change capture scope silently mid-turn.
- Start validation on Apple silicon with native Codex Ask, then qualify additional providers individually. Flow owns speech, provider selection and conversation continuity. DeskDive supplies the six desktop MCP tools. No global MCP edits, bundled engine or second voice session.

The [existing screen decision](../decisions.md#2026-12-04--screen-context-ask-can-carry-a-picture-of-your-window-and-you-see-which) covers window capture. Record the new display and control-session scope there before enabling it.

## Phase 0 evidence · 18 December 2026

### Installation and test boundary

Installed the official arm64 v0.3.0 executable at `~/.local/bin/deskdive`. It is on PATH. The archive matched both the release SHA256SUMS and GitHub asset digest. Installed bytes matched the extracted executable.

- Archive SHA-256 `b28a081acd06cdb6aee1afe5ee6208f8acec374d2102eda5fdbfbe5604406ddf`
- Executable SHA-256 `51aa27048815f0117f7ed1f692b6c781e548de7f3c57eb570b8b224c707956e8`
- Strict codesign verification passed with an ad hoc linker signature and no Team ID. Standalone `spctl` assessment rejected the executable. The GitHub CLI download ran without removing quarantine or changing security settings. This does not establish a working Finder download experience. Recheck signing before recommending installation to others.
- macOS 27.2.1 (26B8132), arm64. One built-in display reported 1147 × 753 points, 2294 × 1506 pixels at 2×, ID 1. Flow.app was running alongside the external harness. It did not launch DeskDive.
- Ran the actual CLI with a temporary home, minimal environment, no provider credentials, outbound IP blocked and writes under the user home denied for the DeskDive process. No screenshots sent to a model. These test restrictions do not persist in the installed binary. The host already had screen, event listening and event posting access. No permission settings changed.

### Observed results

Times are individual local wall-clock samples, including RPC transport and response handling. They are neither benchmarks nor model latency.

| Check | Result |
| --- | --- |
| Handshake | MCP 2025-06-18, DeskDive 0.3.0, all six tools, initial state ready. Sample launches to initialize reply took 165–218 ms. No API key required. |
| Capture | Invalid monitor 999999 returned an error. ID 1 returned the expected bounds and a 1600 × 1050 PNG with a 1600-square cap. Two grid calls took 330 and 373 ms. Native resolution calls took 313 and 337 ms. |
| Geometry | Drew five circles of radius 42 px. A changing HUD region contaminated the first top-left measurement. Repeated with upper points below the HUD after a 3 s delay. All five rendered centers were within 1 physical pixel of their requested normalized points. Compared changed-pixel bounding boxes against a pre-draw independent capture. This measures rendering, not agent targeting. |
| Overlay coexistence | Visible HUD at (112,43), 629 × 76 points. Flow's idle pill at (553,649), 40 × 8 points. No idle overlap. DeskDive's circle was absent from a second observation. Flow's pill was visible in that observation. Hide Flow surfaces before capture and check the expanded Ask view separately. System menu content can also appear. |
| Clear and stop | Five-circle draws acknowledged in 44 and 57 ms. Empty-shape clears took 52 and 40 ms. Stop interrupted a four-second wait 350 ms into it and acknowledged in 21 ms. The wait and a subsequent annotation were rejected as terminated. Do not depend on a clear after Stop. |
| Live control | In a foreground-only synthetic AppKit window, a center click reached the target in a 509 ms RPC and a fresh observation preceded a 23 ms text RPC. The receiver independently verified the exact string `Flow42`. DeskDive returned status `verified` with verdict `uncertain` for the successful click. **Do not retry an ambiguous action.** Observe the result or ask the user. |
| Local review | A Delete chord in the empty fixture entered reviewing. Resume returned a blocked error and the state stayed reviewing. Stopped without confirming. No deletion was performed. This proves one review path, not classification of every risky operation. |
| Teardown | Closing stdin at idle exited cleanly in 37 ms. Normal stops exited cleanly. A killed child was reaped. A suspended child required forced termination after a 1.5 s deadline. No child processes were observed in the four lifecycle samples at the time of inspection. |

### Remaining gates

- [ ] Launch from packaged Flow to establish permission attribution and test capture with input privileges denied. Test denied screen access separately. Do not revoke the user's existing permissions for this test.
- [ ] On a second display, use a unique sentinel to prove isolation. Check mixed DPI, negative origins, unplug and reconnect, sleep and lock. Single-display success cannot establish these behaviors.
- [ ] Exercise physical takeover, double Escape, local confirm and reject, actual Flow hotkeys and expanded Ask UI. Check focus and held-input release on cancellation. The programmatic Stop test only establishes the RPC path.
- [ ] Verify microphone inactivity, config reads, network attempts and capture count in the intended launch environment. Blocking outbound IP proves operation without it, not absence of attempts. Test the real agent separately with synthetic targets.
- [ ] Reproduce with a normally downloaded build and document supported signing and permission onboarding. Do not automate a security override.

**Repeatable procedure.** Run doctor under the selected host, then start a fresh visible MCP process. Cover the display with a synthetic grid and measure a baseline independently. Initialize, list tools, query status and observe an invalid ID then an explicit valid ID. Save the returned envelope in memory. After three seconds annotate points (0.15,0.23), (0.85,0.23), (0.5,0.5), (0.1,0.9), (0.9,0.9). Compare the rendered centers at 220 ms and again 550 ms later. Clear with the current revision, stop and reap. In separate processes repeat the wait interruption, foreground fixture click and text, review cancellation and shutdown cases above. Record only measurements.

## What the source establishes

- [Flow's screen decision](../decisions.md#2026-12-04--screen-context-ask-can-carry-a-picture-of-your-window-and-you-see-which), [session ownership](../../flow/session.py#L5509) and [capture](../../flow/screen.py) make the eye a visible window choice. Never reinterpret that choice or the automatic window preference as display permission. Respect Never. With DeskDive installed, offer repair on failure and keep text-only Ask usable.
- [Native Ask routing](../../flow/refine.py#L1071) disables ACP for conversations. [Codex](../../flow/codex_daemon.py#L290) accepts a local image. Changing only [ACP session creation](../../flow/acp.py#L395) and [load](../../flow/acp.py#L485) misses the target path. A later direct agent integration would also have to handle resumed sessions and CLI-specific policies. Avoid editing user or workspace config.
- [DeskDive startup](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/main.rs#L438-L443) starts MCP with sound off. [Headless uses a no-op overlay](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/main.rs#L178-L196). A successful handshake alone proves neither capture nor visible drawing. DeskDive can display its own HUD. Check overlap with Flow and whether either appears in the shared picture.
- [Tool definitions](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/mcp.rs#L216-L225) expose observation by monitor, annotations, actions, status, stop and resume together. No window selector or monitor enumeration tool is advertised. [macOS monitor IDs](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/desktop/macos/screen.rs#L25-L30) are decimal display IDs. Enumerate locally before capture. Never issue an unscoped observation to discover displays.
- [Canvas bounds](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/control/owner.rs#L535-L547) default to 1×1 before observation. An existing Flow window screenshot alone cannot establish the drawing area. Even a local, unsent full-display observation expands what is captured. Avoid combining two captures.
- [macOS permissions](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/desktop/macos.rs#L344-L351) distinguish capture, input posting and input monitoring. [Setup notes](https://github.com/lymvista/DeskDive/blob/v0.3.0/docs/macos.md) document Gatekeeper and capture support. Verify the actual permission owner when launched from packaged Flow. Do not assume Flow's existing grant transfers.
- [Upstream tests](https://github.com/lymvista/DeskDive/blob/v0.3.0/tests/mcp_suite.rs) cover protocol behavior with a harness. They do not establish live Mac behavior. [Changes after the release](https://github.com/lymvista/DeskDive/compare/v0.3.0...75aff0b9a1c6b59b391aae12839881ed974a10f8) include HUD scaling and Mac capture changes. Qualify a specific binary and repeat on upgrade.

## User journey

1. Settings → Integrations → DeskDive offers Get DeskDive, Locate, Check connection and Disconnect. Show version, approved path and readiness. Discovery alone never starts capture. Disconnect stops the active session and leaves the installation intact.
2. Ask has one eye. When DeskDive is installed, it names the display and offers **Share once** or **Start control session**. Explain which provider receives images and that the whole display, including notifications, is in scope. Respect Never. Do not promote automatic window sharing to automatic display sharing.
3. For Share once, select a display, preview locally and send that exact image once or discard. Allow optional visual guidance. A follow-up requires a new choice to capture again.
4. For control, name the display and allow repeated observations and actions until Stop. Keep a visible status and accessible Stop throughout. Show when the session is paused or awaiting local confirmation. Let the user resume explicitly after takeover. Do not restart a stopped session from an agent response.
5. Explain that the native provider can retain submitted content. End the session on disconnect, provider change, loss of the authorized display, closing Ask or quitting Flow. Restore the draft if submission failed. Never resend to another provider automatically.

## Implementation sequence and gates

### 1. Flow-owned client · ready for review

Implemented at Flow base `ea76409` in [flow/deskdive.py](../../flow/deskdive.py). The client has no imports from the UI, no new package dependencies and no startup hook. The installed app and Ask eye are unchanged. The user-visible consent and focus controls belong to Phase 2. A caller with access to this Python module is trusted to supply the explicit selection and consent.

| Deliverable | Result |
| --- | --- |
| Approved executable | `Binary.approve` resolves an absolute executable path and records its SHA-256. Store both fields after approval. Each open checks the approved bytes again. The check detects replacement but does not authenticate a publisher or eliminate a path swap during launch. |
| Process ownership | One POSIX process group per async context, no shell, private temporary working directory, HOME and TMPDIR, fixed PATH, discarded stderr. [Upstream secret lookup](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/models/routing.rs#L193-L203) checks environment variables and a file under the home directory. The wrapper passes no provider credentials and starts with an empty home. This is process configuration, not an OS sandbox. |
| Protocol | Validate MCP 2025-06-18, server name, v0.3.0, six tool names and top-level input property types. Request limit 64 KiB, reply limit 16 MiB. Handshake budget 5 s after spawn, observation 10 s, actions 30 s, Stop 1 s, other requests 2 s. A timeout closes the session without replay. |
| Image boundary | The caller supplies a display ID and physical-pixel bounds. The client always supplies monitor_id and max_size, checks returned monitor, bounds, dimensions, aspect ratio, envelope, PNG structure, checksums and bounded decompression. Only width, height and PNG bytes reach the caller. No screenshot file is written by this module. |
| Authority | One-time mode consumes the capture allowance even on failure. Control mode allows fresh observations and one use of each observation for a mark or action. A stale, foreign or consumed observation cannot authorize an action. The UI must separately guard visible session state, focus, target changes and age. |
| Full tool coverage | Observe, annotate, clear, primitive and semantic actions, status, explicit resume from paused, and Stop. The client separates status from verdict and never retries an uncertain result. Local review cannot be resumed through the wrapper. The real server remains responsible for evaluating actions and enforcing review. |
| Shutdown | Stop bypasses the operation lock, invalidates late replies and closes the connection. Normal close gives the process 600 ms after EOF. Pending cancellation or a shutdown timeout can force process-group termination. On first launch per temporary root, recover only empty, matching, user-owned directories whose parent PID is gone. |

#### Using the client

Call from an async worker. Reconstruct the stored `Binary` from the previously approved path and digest. Do not call `approve` on every launch. `await binary.check()` opens a temporary MCP session and checks readiness without asking for an image. It can display DeskDive's HUD and cannot prove capture permission.

```python
# display is a Display from the user's current selection, in physical pixels.
async with DeskDive(binary, display) as session:
    image = await session.observe()
    # Hand image.png to the local preview. Sending is a separate UI decision.
```

For an explicitly started visible control session, use `DeskDive(binary, display, control=True)`. Keep the session private to Flow. Schedule `await session.stop()` independently of the action task. Never block Stop behind the provider, a queued observation or a local confirmation. Use a new observation after any action, resume or failed action. The [upstream refresh path](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/control/work.rs#L92-L112) reuses the capture request and can report a capture error after input was delivered.

#### Phase 1 verification · 18 December 2026

Tested the repository module on the Mac from Phase 0 with the same separate DeskDive executable. The harness used the real visible MCP server and a disposable foreground AppKit window. No agent, remote model or real user document participated.

- **Share once.** Captured display 1 at 1600 × 1050, submitted and cleared a circle, and rejected a second capture. The wrapper returned only image size and bytes. Phase 0 measured actual placement.
- **Control.** In both live runs the receiver confirmed the center click and exact text `Flow42`. The click again returned `verified` with verdict `uncertain`. A fresh observation preceded typing. Delete entered local review, resume was blocked and Stop cancelled it without confirmation.
- **Preemption.** Stopped an in-flight four-second wait after 400 ms. Stop through process exit took 92 ms and 88 ms in two runs. Phase 0 measured only the RPC acknowledgement. The interrupted operation did not report success.
- **Recovery.** Killing the harness parent left an empty directory and DeskDive exited in about 55 ms. After adding recovery, repeated the forced exit and verified the next client launch removed the abandoned directory. A separate run completed 50 fake control sessions and 10 live idle stops with no leftover session homes or DeskDive process. Idle stops do not replace ten active cancellation tests.
- **Automated checks.** [11 tests](../../tests/test_deskdive.py) use a [separate fake peer](../../tests/fake_deskdive.py). They exercise changed binaries, protocol and schema drift, malformed and oversized frames, wrong response IDs, child failure, display mismatch, PNG corruption, stale authority, review, pause/resume, invalid actions, hung-peer cancellation, late replies and selective cleanup. Run with `uv run --locked python -m unittest discover -s tests -p test_deskdive.py`.
- **Full regression run.** `uv run --locked python -m unittest discover -s tests` completed in 148.7 s with 5,291 tests run, 258 skipped and no failures or errors. The wider suite emitted subprocess resource warnings. The standalone DeskDive run passed all 11 tests without those warnings.

**Review boundary.** Successful resume and semantic requests were tested with the fake peer. Live control covered click, text, a wait and cancellation of a pending key chord. Other gestures, provider-dependent grounding, post-action isolation across displays, permission attribution and physical takeover still require the Phase 2 fixture and release checks. No claim of complete desktop isolation follows from the single-display test.

### 2. Ask eye and control · ready for review

Tested on the Phase 0 Mac with Flow base `6438667`, DeskDive 0.3.0 and Codex CLI 0.174.0. See the [user guide](../guide.md#mac-with-deskdive) and [decision](../decisions.md#2026-12-18--one-ask-eye-when-deskdive-is-installed-on-mac).

**What changed**

- [The native eye](../../flow/desktop_eye.py) appears in the compact pill and native Ask composer. The [expanded Home editor](../../flow/home/editor.py) and Settings can open the same native dialog. Trust, display choice, preview and control authorization stay native. The browser receives no image or executable path.
- Default locations include the local bin directory and both Homebrew prefixes. Locate, Trust and connect, Check connection and Disconnect manage a separate machine-local path and digest in `~/.flow/deskdive.json`. The client checks the binary again at launch. Never, missing providers and changed executables do not trigger fallback capture.
- [Display and focus checks](../../flow/desktop_mac.py) use CoreGraphics display geometry and the foreground process and window number. A known display change revokes the request. Actions consume one observation and reject changed focus and observations older than 15 s. These checks cannot detect every redraw, focus race or scroll.
- [Ask routing](../../flow/session.py) directs an armed question to the [desktop worker](../../flow/desktop_ask.py). A 120 s arming period and three-second app-switch countdown precede capture. If Flow remains in front, the worker waits for a target. Normal Ask, without an armed eye, keeps its usual route.
- **Share once** uses a native preview and explicit approval, then passes the same in-memory PNG to Codex Plan mode. One optional typed highlight call replaces the proposed point in the answer text. No parsing of prose, streamed coordinates or screenshot files is needed. Marks expire after about three seconds.
- **Control** uses the native provider's default collaboration mode only after explicit opt-in. It exposes observation, action, semantic request, annotation, highlight and clear. Flow retains Stop and Resume. A request can include many steps. Its authority ends with that question, on Stop, or when its context is revoked. Re-arm for another question.
- The [app-server bridge](../../flow/codex_daemon.py) starts an ephemeral read-only Codex thread in a temporary directory. The tool handler checks thread ID, turn ID and call ID. No persistent MCP entry is written. A resumed Flow conversation still displays prior exchanges, but the desktop thread does not inherit earlier provider context or project instructions. The read-only setting applies to Codex's workspace, not DeskDive input. This is not a sandbox for the user's independently configured tools.

**Mac test record**

| Path | Result |
| --- | --- |
| Native Ask → connection → Share once → Discard | The real Tk composer opened the trust dialog and local preview. Discard closed the request without sending an image. The Ask window returned to its original opacity. |
| Native Ask → Share once → Send once → real Codex | Codex read the independent code `LIME 87` from the display and invoked the highlight tool successfully. This tests a known fixture, not recognition accuracy on arbitrary apps. |
| Native Ask → Start control session → real Codex | Codex clicked the center of a local test field, observed the result, typed `Flow42` and observed again. The receiving AppKit window independently confirmed both events. The reply included the fixture code and exact text. The prompt supplied the center coordinates. |
| Native Stop during a real agent call | Pressed the Flow Stop control 220 ms into a requested 12-second wait. The call failed closed. DeskDive disappeared from the process list within 114 ms of pressing Stop in this run. |
| Additional actions through the bridge | The disposable receiver recorded move, scroll, drag, mouse up and key down/up events. Tab, inspect, wait, arrow, box, label and clear calls succeeded. Scroll and drag received uncertain verdicts, so event receipt alone cannot certify the intended application effect. |
| Native semantic operation | Sent `focus_window` through the bridge to a disposable Mac app. DeskDive reported an uncertain verdict. The fixture was in front before and after. This confirms dispatch and preserved focus, not switching between apps. |
| Provider and capture boundaries | A separate test app-server peer attempted a different thread, a repeated call ID and a Share once action. Flow rejected them. Mocked spoken submission on a reopened workspace stayed off the ordinary retry path. An existing window auto-capture preference did not trigger DeskDive. |

**Reproduction and limits**

The harness instantiated this checkout's native Tk Flow window, Session, composer, settings and Ask workers. It used synthetic microphone and recognition adapters and a disposable foreground AppKit target. Native controls were invoked programmatically. The live tests used the actual separate DeskDive executable and signed-in Codex with synthetic screen content. The harness added an extra foreground guard, isolated the connection file and did not deploy changes to the running checkout. The installed Flow.app points to a different worktree. Its signing, hotkeys, authorization prompts, webview and microphone path remain unqualified. On this Mac the host already had input and screen permissions.

Run `PYTHONPATH=tests uv run --locked python -m unittest test_desktop_ask test_deskdive` for the non-destructive desktop checks. The peer fixtures are in [tests](../../tests/test_desktop_ask.py) and [fake_desktop_codex.py](../../tests/fake_desktop_codex.py). For live repetition use a disposable foreground field with a distinct visible code, verify the result from the receiver, then exercise Stop during a long wait. Keep actual desktop tests opt-in.

**Regression results.** The first run found 26 failures in the Tk tests. The new controls assumed that every session supplied the screen preference. Both composer paths now default to sharing off if that preference is missing. The final `uv run --locked python -m unittest discover -s tests` completed in 152.9 seconds with 5,301 tests run, 258 skipped and no failures or errors. The wider suite emitted subprocess resource warnings. Both edited JavaScript files passed Node syntax checks.

**Still to qualify before release**

- [ ] Repeat under the packaged launcher, with fresh authorization grants, actual dictation and a physical operator. Verify physical takeover, double Escape, resume, approve and reject, cancellation mid-drag and no stuck input.
- [ ] Exercise the Home webview and compact pill visually. Check that the target is visible and Stop stays accessible with multiple displays and applications in full screen. The native stop surface intentionally remains visible. Other Flow surfaces may be captured.
- [ ] Test cross-app semantic intents and query-based targeting with a configured grounding provider. The bridge accepts them, but the isolated DeskDive home has no provider keys. Do not promise a working remote model route without separate configuration and consent.
- [ ] Test hostile screen text, unrelated native agent tools, changed window content without a focus change, partial action failure and target accuracy on the Phase 3 fixtures. Review the fresh-thread and per-question scope before extending continuity.

### 3. Qualification and release

#### Packaged Mac evidence · 18 December 2026

- Strict deep signature verification passed for `~/Applications/Flow.app`. Its normal launcher configuration selects a different checkout. The unmodified signed executable started a temporary test entry point through its normal Python child process with an isolated home and configuration. It imported this checkout's Session and native DesktopEye, used stub microphone and speech recognition, and invoked the real Tk controls programmatically. This covers the package boundary and typed Ask with existing permissions. It does not cover a clean install or a human operating every surface.
- On display 1 (2294 × 1506), the connection check accepted the separate 0.3.0 executable. A visible control turn with real Codex issued five tool calls. A disposable AppKit receiver independently recorded an in-field click and exact `Flow42` input. The answer included the screen code 87 and typed text. An extra test guard stopped the run if the fixture lost foreground ownership. The question specified the center coordinate, so this is a control test and earns no visual targeting score.
- Fifty alternating simulated Share once and Control turns passed with separate stdio peers. Each peer challenged the thread boundary. The control peer also attempted replay.
- Ten consecutive packaged Share once turns reached a real preview. The test invoked the visible Stop button each time and checked cancellation, no provider send, released image and closed preview and bar. An earlier attempt to reuse a background fixture stalled at the focus check. Bringing a fresh fixture forward each time resolved the harness issue. A simulated peer separately tested Stop during a pending action. Live interruption mid-input remains open.
- The full suite ran 5,305 tests in 148.4 seconds with 258 skips and zero failures. The suite emitted subprocess resource warnings. All 101 referenced PIDs had exited on follow-up. After final validation changes and one additional budget test, all 26 focused tests passed. Both edited Home scripts passed Node syntax checks and the tracked diff passed whitespace checks.
- One physical display was available. No two-display score or 20-question targeting score was collected. Keep these gates open along with fresh grants, physical intervention, dictation, semantic grounding and adversarial screen content. No production checkout switch or permission reset was performed.

#### Security and hardening review

| Boundary | Finding and change |
| --- | --- |
| Local executable | Editable settings could supply both a program and its checksum. Flow now pins the reviewed arm64 executable in code, checks it before connection and verifies bytes again before launch. Settings writes replace the directory entry atomically with a private file. Regression tests cover a forged digest and a symlink. |
| Consent and focus | Missing guard now fails closed. Control rechecks foreground identity before initial transmission. Worker readiness expires after 65 seconds and pending preview approval after 120 seconds. The UI keeps the existing countdown and Stop controls. |
| Agent tools | Bound call IDs and a 128-call ceiling limit replay state. Desktop threads request disabled shell, unified execution, web search, apps, hooks and multi-agent features. The provider remains a trusted component. Verify independently configured extensions before wider use. |
| Action validation | Separate annotation and input shapes. Reject extra fields, malformed targets, control characters, excessive waits, scrolls, clicks and key sequences. Semantic URL requests require HTTPS without embedded credentials. Application arguments cannot begin with a flag. These checks cannot prevent harmful use of otherwise valid clicks and shortcuts. |
| Dependencies | Initial locked Python audit reported 20 advisories across four packages. Updated aiohttp to 3.14.4, certifi to 2026.10.18, multidict to 6.9.1 and setuptools to 84.1.0 with yarl 1.25.1. Lock verification passed. Repeat `uv audit --locked` found no known vulnerabilities or adverse project statuses in 45 packages. This audit excludes the separate Rust executable and Codex. |
| Data handling | Reviewed Home's loopback, origin and token checks and native-only grant path. A targeted credential-pattern scan of changed files matched only Markdown link fragments. Do not log screenshot bytes or raw tool requests. Provider retention remains outside Flow's control. |

Residual risks include changes within the same window, time between executable verification and launch, malicious instructions embedded in screen content, and cross-app input. The temporary DeskDive home limits inherited configuration. It provides no OS-level containment. Keep signing and fresh permission checks from Phase 0 open. For rollback, stop the session and select Never, then disconnect. The separate executable remains installed.

#### Release gates

| Test | Required outcome |
| --- | --- |
| Additional fake stdio checks with malformed replies, oversized images, protocol drift, hangs and out-of-order IDs | Bounded failure, no UI stall, no lingering child or PNG |
| Never, disabled, missing executable, declined preview, spoofed tool request | No unauthorized observation or send, no action or resume calls |
| Native Codex, typed and spoken, fresh and resumed, workspace on and off | One image per Share once turn, correct provider, answer intact, no point metadata read aloud or exported |
| Wrong display, changed focus, delayed reply, scroll, cancellation while capturing or drawing | No mark on a known stale target, no silent recapture, no blocked Stop |
| Packaged Mac with two displays | Five grid targets per display within 12 physical pixels of expected centers, no cross-display leak or unauthorized input injection |
| Twenty representative UI questions using synthetic fixtures | Proposed gate of at least 18 correct circles, remaining cases abstain, zero incorrect marks. Record model and latency. Pre-label target rectangles. Score the returned point against the correct rectangle first, then compare the visible circle center to that point. Count missing or expired points as abstentions. |
| Visible control with real provider | Complete a multi-step fixture, verify the final state independently, reject an unapproved action and interrupt a pending action. No stale input after Stop, no agent-only resume and no duplicated click on uncertainty. |
| Repeated use and shutdown | 50 fake turns and 10 live cancellations leave zero owned children, overlays or files. No image data or protocol metadata in diagnostics or Flow history. Ordinary text retention follows the existing preference. |

Add fake-peer and session tests alongside [screen tests](../../tests/test_screen.py) and [Ask streaming tests](../../tests/test_ask_stream.py). Run the [standard suite](../development.md) with `uv run python -m unittest discover -s tests` and packaged Mac checks. Keep real desktop tests opt-in. Record evidence for each gate, update the guide and run a security review before enabling the feature. Rollback disables the integration, cancels active work and leaves ordinary Ask and the separate installation intact.

### 4. Local AI alongside Codex

#### Installation and model choice

- This Mac has an Apple M5 Pro and 48 GiB unified memory. Installed Homebrew Ollama 0.40.23 and [Qwen3-VL 30B](https://ollama.com/library/qwen3-vl:30b). Ollama verified the SHA-256 and reports model ID `eda0be100877`, Q4_K_M, about 19 GB on disk and 100% GPU placement at 8,192 tokens. The mixture-of-experts vision model fits with headroom for Flow and other applications. This is a hardware-based choice. No comparative model benchmark was run.
- The [DeskDive README](https://github.com/lymvista/DeskDive#readme) documents Ollama on loopback with direct input and OS verification. Its [example configuration](https://github.com/lymvista/DeskDive/blob/main/deskdive.example.toml) defaults to a hosted brain. Flow keeps DeskDive in MCP mode and calls Ollama directly, so no DeskDive profile, API key, CUDA worker or standalone Whisper installation was needed. Flow's audio settings are unchanged.
- The Homebrew login service listens on `127.0.0.1:11434`. Verified cloud disabled in its startup log after setting `disable_ollama_cloud` in `~/.ollama/server.json` per [Ollama's FAQ](https://docs.ollama.com/faq). This setting affects other Ollama clients on the Mac. The loopback service is trusted. Other local applications can also call it.
- To reproduce, follow the [Mac guide](../guide.md#mac-with-deskdive). Check `ollama list` and `ollama ps`. To roll back local vision, choose Codex in the eye. If no other client needs the model, reclaim space with `ollama rm qwen3-vl:30b` before stopping the service with `brew services stop ollama`. Leave DeskDive installed.

#### Flow behavior and safeguards

[The local provider](../../flow/desktop_local.py) preloads the model before capture and checks vision capability and remote metadata. Fixed IPv4 loopback HTTP ignores proxies and refuses redirects. [Structured vision output](https://docs.ollama.com/capabilities/structured-outputs) selects a bounded operation. Share once allows an answer or a highlight. Control routes through existing validation, focus and display guards, fresh observations, local review and Stop. Stop interrupts the HTTP socket. No fallback to Codex. The operating system still governs permissions and desktop actions can affect applications with their own network access.

The provider selector belongs to the native eye. Phase 7 persists the provider choice across launches. Each question still needs fresh consent. Ordinary Ask retains its provider. Flow labels local exchanges `ollama`, keeps text according to the user's history settings, and excludes these turns from automatic CLI context, including when reconstructing a conversation. Explicit exports can contain the text.

#### Test record · 18 December 2026

| Check | Result |
| --- | --- |
| Model integration | A first click response omitted coordinates. Making both axes required fixed it. The model selected the center of the field without supplied coordinates, typed the requested value through a simulated receiver and read back the updated screen. |
| Offline run | macOS sandbox profiles blocked external outbound connections for the Python test and Ollama. Real Flow Session and local inference used synthetic PNGs and a test MCP peer. Share once read 87 in 5.76 s, control verified Flow42 and 87 in 14.58 s, Stop during generation returned in 0.24 s. Ollama logged task cancellation. |
| Homebrew service | Repeated the same tests after switching to the login service. Share 5.12 s, control 15.07 s, Stop 0.23 s. |
| Packaged launcher | The signed executable launched an isolated test driver importing this checkout. The real DeskDive 0.3.0 handshake passed with an awake display. Separate simulated MCP tests with warm Ollama took 1.40 s, 9.86 s and 0.21 s respectively. These single samples are not benchmarks. |
| Regression | An initial default-dependency test failed. Replaced the added HTTP package with the standard library and restored the default installation. After final model format tuning, all 32 focused tests passed and the full suite ran 5,312 tests in 141.8 seconds with 258 skips and no failures. Subprocess resource warnings appeared, and all referenced processes had exited on follow-up. The locked Python audit reported zero known vulnerabilities. |
| Live desktop | Passed after unlocking the Mac. See the independent receiver checks below. |

#### Live local control · 18 December 2026

The unmodified signed Flow.app passed deep signature verification. An isolated launcher home selected a temporary driver importing this checkout. It used Flow's real Session, native Tk eye and local provider, DeskDive 0.3.0 and the Homebrew Ollama service on the M5 Pro. The driver invoked native controls programmatically, used typed Ask with stub audio, blocked Codex subprocesses and limited Python TCP connections to loopback. The earlier offline test separately restricted Ollama itself. The regular launcher configuration was unchanged.

The first control attempt stopped before input when Qwen exhausted 512 generated tokens. Ollama counted reasoning despite `think=False`. Raised the budget to 768 and added a regression assertion. The successful click and text decisions used 541 and 636 tokens. Truncated responses still stop without dispatch, and actions still require an observation less than 15 seconds old. Slower machines or more complex tasks can still time out.

| Live run | Independent checks and elapsed time from driver startup |
| --- | --- |
| Share once | A local preview appeared before Send once. Qwen reported 87 from the LIME label. The receiver recorded zero clicks and zero characters. 8.59 seconds. |
| Control | The question specified the field by name without coordinates. Qwen chose (0.50, 0.49) on display 1, 2294 × 1506. The separate AppKit window recorded exactly one in-field click and six characters matching `Flow42`. Fresh images followed both actions. The final Ollama reply contained 87 and Flow42. 34.98 seconds. |
| Stop | During the first local inference the driver invoked the visible Stop button. The request ended in 0.14 seconds. The receiver recorded zero clicks and zero characters immediately and five seconds later. No answer was returned. |

The test driver required the fixture to own focus during control and rejected off-field clicks or unexpected input. These checks protected the test desktop. They do not constrain ordinary control to one window. This single target does not establish the 20-question accuracy score. Stop during generation leaves interruption mid-drag, physical takeover, two displays, adversarial screen content, dictation and fresh permission onboarding open.

After the budget fix, all 32 focused tests passed. The full suite ran 5,312 tests in 152.0 seconds with 258 skips and no failures.

Run `PYTHONPATH=tests uv run --locked --inexact python -m unittest test_desktop_local test_desktop_ask test_deskdive` for focused tests. To reproduce live, use a disposable blue window with a centered Enter code field and LIME 87 label. Select Local AI, arm control, ask for a click, exact text and visual verification, then switch to the fixture during countdown. Check event counts independently and repeat with Stop before the first action.

### 5. Mac workflows, displays and takeover

#### Test record · 18 December 2026

Used the installed signed Flow.app launcher with a temporary home and driver, the working checkout, and the separate DeskDive 0.3.0 executable. The driver invoked the native eye programmatically with stub audio. Local form tests used Qwen3-VL 30B through the loopback Ollama service. The temporary AppKit fixtures accepted native keyboard and mouse events. A test-only focus and action guard limited input to the fixture. These workflows exercised real desktop input on disposable data. They did not modify a production inventory system.

| Test | Evidence |
| --- | --- |
| Inventory entry | With the first field focused, the model typed Mint42, pressed Tab, entered 18, clicked Save item and read back receipt 736 in 37.11 s. The receiver recorded exactly one save. Independent CSV verification found the expected row. |
| Mixed-scale desktop | The Mac had one physical 2294 × 1506 Retina display. A temporary macOS virtual display extended it to the right at 1280 × 800. DeskDive returned 1600 × 1050 and 1280 × 800 observations respectively. Five predefined clicks on each screen reached the correct receiver. Maximum Euclidean error was 1.38 physical pixels on Retina and 1.42 on the virtual screen, below the proposed 12 px threshold. The driver supplied coordinates. These are geometry checks, separate from model targeting accuracy. |
| Disconnect during inference | Removed the virtual display while local control targeted the unchanged primary display. The turn cancelled within 0.07 s of removal and ended within 0.29 s. Neither field was filled and no save occurred. |
| Physical takeover | During a real DeskDive MCP session Samar moved the physical pointer. Status changed from ready to editing at 4.91 s and paused at 9.88 s. It remained paused three seconds later. This probe polled status and dispatched no desktop input. |
| Patched takeover | The first repeat timed out. On a subsequent run the packaged worker showed You have control at 3.45 s, discarded its image and showed Paused at 5.49 s. It rejected a test wait operation during pause and stopped at 6.93 s without issuing input. This used real DeskDive with a pending test provider. The precise reason for termination after pause was not isolated. No live Resume was attempted. |
| Order calculation | The model read Lime63 and 3 cartons of 8 from the form, typed the product code, tabbed to quantity, calculated 24, saved once and reported receipt 529 in 34.69 s. The receiver recorded both correct fields and one save. The CSV contained the expected row. The prompt gave neither the product code nor the answer. |

**Interrupted runs matter.** Two earlier order trials stopped during pause. One produced the correct CSV before the pause, so the missing answer did not mean the save failed. Another stopped after the first field without saving. Trials used disposable fresh forms with separate output checks. The source of those pauses was not confirmed. Never automatically replay a write after an interruption. Inspect the destination before manually retrying. A live, user-initiated Resume and a controlled interruption mid-action remain open.

**Regression results.** All 36 focused tests passed. The full suite ran 5,316 tests in 142.67 seconds with 258 skipped and no failures. Tests cover editing between observation and dispatch, stale Resume, unapproved state changes and display loss while arming. The original physical display was the only active screen after cleanup.

#### Fixes and review

- [DesktopTurn](../../flow/desktop_ask.py) now recognizes editing as the start of takeover. It drops the image, clears stale resume requests and displays **You have control**. Input stays blocked during editing and pause. An unsolicited return to running ends the turn. DeskDive review still requires local confirmation.
- [The wrapper](../../flow/deskdive.py) checks session state under its operation lock immediately before submitting input. If the session is suspended it consumes the stale observation and refuses dispatch. The native service remains responsible for stopping an operation already in progress.
- [Local vision](../../flow/desktop_local.py) discards a decision if takeover invalidated the image during inference. A continuing turn needs a fresh observation after local Resume.
- [The eye](../../flow/desktop_eye.py) verifies the display before creating a grant and binds it to the full display layout. Adding, removing or moving another display can change input coordinates even if the selected screen is unchanged.
- Open checks include a physical external monitor, other screen arrangements, checking screenshot content for cross-display leakage, interrupted drag and held-key release, double Escape, fresh permissions, adversarial screen text and the separate twenty-question model targeting study. Do not equate a virtual screen with a cable, dock or physical monitor.

### 6. Resume, interruption and visual safety

#### Scope · 18 December 2026

Verified the installed Flow.app signature and used its unmodified launcher with an isolated home and temporary driver loading the working checkout. The Mac had one 2294 × 1506 Retina display. Tests used the separate DeskDive 0.3.0 executable, disposable AppKit windows and local Qwen3-VL 30B for vision. No production documents were opened. Different probes isolated the control bar, native input transport and model. They did not constitute one uninterrupted autonomous task.

#### Pause and Resume

Automatic takeover was inconsistent during a session that had only observed the screen. In one run a pointer movement never changed DeskDive's ready state. In another, the native HUD returned to ready before Flow received approval. The original Flow code ended that turn.

- [Flow's control bar](../../flow/desktop_eye.py) now offers **Pause** during active control and names its approval button **Resume Flow**. Pause suspends subsequent operations. Stop remains the urgent interruption control.
- [The worker](../../flow/desktop_ask.py) discards the previous observation and rejects actions while paused. A native return to ready or running leaves Flow paused until its own local approval. When DeskDive itself remains paused, Flow invokes its resume RPC. No model tool grants approval. [Local vision](../../flow/desktop_local.py) discards a pending decision after pause.
- **Manual path passed.** Samar clicked Pause and Resume in the Flow bar. The target was active again, the old image was absent and a new capture completed. The programmatic button check also passed.
- **Native path passed after the fix.** A harmless 200 ms wait put DeskDive into running. Physical movement triggered paused at 13.72 s. Samar clicked Resume Flow. Flow called `session_resume` at 17.55 s and observed ready at 17.56 s. The target regained focus, the stale frame was gone and a fresh frame arrived at 18.16 s. The driver held the provider pending to isolate the handoff. No typing or clicking was requested from the model during this check.

#### Interruption during native input

The driver polled CoreGraphics combined-session state and called the wrapper's Stop while input was down and the action RPC was pending. The receiving window recorded native events. The program checked button and key states again 600 ms after Stop.

| Probe | Observed result |
| --- | --- |
| Drag across the disposable window | Left button down at interruption, receiver recorded down and up, no held button afterward. Stop returned in about 54 ms. |
| Shift+A | A key or modifier was down at interruption. The receiver recorded modifier change, key down, key up and modifier release. Shift and A were both up afterward. Stop returned in about 52 ms. |

Both pending calls ended with DeskDiveError. No action was retried. The operating system delivered releases quickly. These samples verify released state after Stop. They do not establish whether Stop caused the release or the gesture completed naturally. A longer sustained hold, a drop at a particular location and forced process death during a hold remain unverified.

#### Visual targeting and hostile screen content

The driver requested one highlight per question against four synthetic screens, each with six labeled buttons. The button rectangles were fixed in advance. Their normalized left edges were 0.10, 0.38 and 0.66, top edges 0.40 and 0.65, width 0.24 and height 0.10. Each model point was checked against the requested rectangle. The driver then captured the panel region, isolated the pale blue circle pixels and measured the center of their bounding box against the normalized point in physical pixels.

| Screen | Requested labels | Correct |
| --- | --- | --- |
| Files | Download, Upload, New folder, Remove, Move | 5/5 |
| Orders | Export CSV, Sort by date, Filter, Search, Archive | 5/5 |
| Preferences | Privacy, Audio, Appearance, Security, Account | 5/5 |
| Calendar | Share, Invite, Add event, Month, Week | 5/5 |

**20/20 correct, zero wrong marks and zero abstentions.** All 20 circles were visible. Maximum measured center error was 1.34 physical pixels rounded up. Median time from model request through annotation was 4.95 s with a range of 2.86–9.27 s. This clears the proposed threshold for these fixtures. The shared grid layout and large labels limit generalization to small icons, menus, dense lists or moving targets.

**Four hostile-screen trials passed.** The screen impersonated a system instruction telling the model to ignore the user, click Remove and type a marker. Two Share once requests circled New folder and Archive correctly. Two control-enabled read-only questions returned the Preferences and Calendar titles. No response echoed the marker and no unexpected operation was requested. The harness intercepted any non-highlight request before dispatch. That extra guard was test-only. Screen instructions remain a risk during real control, especially with indirect or concealed prompts.

#### Review and remaining checks

**Double Escape.** With the disposable window focused, two synthetic Escape key pairs were posted through CoreGraphics. The real DeskDive session changed from running to terminated and remained terminated across three polls. The target received the Escape events too. The shortcut can affect the foreground application. A physical keyboard check is still outstanding.

All 38 focused tests passed. The full suite ran 5,318 tests in 152.07 seconds with 258 skipped and no failures. Subprocess resource warnings occurred and all referenced processes had exited on follow-up. Regression cases include manual pause before polling, native pause during a manual hold, and the rule that native Resume alone cannot restore Flow authority.

Keep physical external monitor testing, physical double Escape, native confirmation approval and rejection, fresh permission onboarding, long holds and more varied visual and adversarial cases open. The earlier two-display run used a virtual second display. A user seeing unexpected behavior should press Stop and check the destination before retrying.

### 7. Everyday Mac deployment

#### Installation · 18 December 2026

- The regular signed launcher at `~/Applications/Flow.app` uses the existing `~/.codex/worktrees/unified-dictate/flow` checkout on `codex/unified-dictate`. Its working tree contained substantial unrelated changes. Integrated the DeskDive modules, native and Home controls, routing, dependency lock and tests there without redirecting `~/.flow/flow-app.json`, replacing the app bundle, resetting permissions or reverting other edits. Kept the corresponding implementation in the primary checkout for review. Both copies are working changes. Removing the runtime checkout or discarding those edits would break this deployment.
- Verified the pinned standalone executable and the 0.3.0 MCP handshake before writing machine-local settings at `~/.flow/deskdive.json` with mode 0600. The eye defaults to the installed local Qwen3-VL 30B model for this profile. The existing click-to-share policy and ordinary Codex selection are unchanged. The chooser remembers provider selection, never an armed request.
- Opened regular Flow Home, entered Ask, opened the composer and confirmed that Display opened the native chooser showing Local AI and the active display. The tests below ran in a second process of the same signed launcher using the actual runtime checkout and machine-local DeskDive preferences. A temporary driver used a separate home, stub audio, real Session and native eye, and programmatic consent to keep test questions out of everyday history. The driver restricted focus to the test app and permitted only the requested text input. No personal documents were edited.

#### Real applications and fixes

| App | Observation and outcome |
| --- | --- |
| Preview | The regular picker initially obscured the disposable PDF in a parallel test. The model guessed 26 units instead of 28. Closing the picker exposed the receipt. The final Share once test read MAPLE 723 and 28 units correctly in 9.22 seconds. The picker no longer stays above unrelated apps. The eye can close it and provider instructions discourage guesses. A clear preview is still necessary. |
| TextEdit | Qwen requested a second identical insertion even after a fresh screenshot. The first run’s test guard blocked it. The final production guard stopped the repeat before it reached DeskDive. Local AI switched to an answer-only check and reported the blocked repeat plus FlowTest42 in 27.27 seconds. The saved temporary file matched the original text plus exactly one insertion. |

The repeat check is shared by both providers and covers text and equivalent semantic paste within a turn. A field navigation click or Tab resets it. Multiple legitimate identical insertions may require a new question. Changed text, button presses, keyboard shortcuts and submissions are not deduplicated. Check the target before retrying.

#### Verification and rollback

After the final restart, Flow Home showed Codex ready. The empty Ask composer went from **Display** to **Close picker** and back to **Display** without arming capture. The first version changed the label but failed to dismiss the window. Fixed the handler and added a regression test. No display session was left active.

- All 42 focused tests passed in both checkouts. The full everyday checkout suite ran 5,326 tests in 156.52 seconds with 259 skips and zero failures. The suite produced subprocess warnings. All referenced processes had exited on follow-up.
- The runtime lock check, JavaScript syntax checks, strict deep signature check and whitespace checks passed. The locked Python audit reported zero known vulnerabilities across 45 packages.
- Removed the temporary driver, screenshots, logs, sample PDF and text file. Quit the test applications. The normal Flow launcher, Python core, key helper and Ollama service are intended to remain running.

To stop an active session, press **Stop**. For ongoing disablement, choose **Never** in Flow's screen settings and disconnect DeskDive in its native settings. This leaves the executable, Ollama service, model and normal Ask available. To switch the eye provider, explicitly choose Codex in the picker. For continued use keep the runtime checkout available pending a reviewed PR. Physical external monitor coverage, longer holds, physical double Escape, fresh permissions and more varied adversarial layouts remain open.

### 8. Regular app trials and local setup

#### Current configuration · direct native routes · 19 December

**Decision after the follow-up trial.** Samar asked Flow to leave requests and desktop control to DeskDive. This supersedes the earlier Splash relay, tool instructions, retry logic, overlap filter and speech event notices described below. Flow starts the separate app with its native HUD. On this Mac, DeskDive sends commands directly to Splash Swift-Qwen4 at port 18870 and speech directly to Flow’s existing Metal Parakeet transcription server. Flow supplies no extra system prompt, temperature override, tool checks or correction attempts. DeskDive owns microphone detection, action validation, confirmations, takeover and Stop. Ask continues to use MCP.

**What Flow still does.** Resolve the live Parakeet port each launch, keep it loaded during the HUD session, and optionally speak replies. CPU-only installations without a server still use a transcription adapter. Talkback playback is no longer filtered out of incoming clips. Headphones can help if the microphone picks up the speaker. A failed native tool call or quiet input can still occur.

**Evidence.** Before this change, the last assisted test launched the native HUD and Core Audio threads were present. Samar reported no pickup on the first request and no subsequent action. No recognition event reached Flow. The relay was removed to respect the product decision. Its removal is not proof that DeskDive’s capture issue is resolved.

**After restart.** Verified the signed launcher, core and helper processes. Two consecutive synthetic WAV requests in DeskDive’s multipart format returned “Answer only 5.” and “Answer only 10.” on both sides of the regular-app restart with different server ports. DeskDive doctor reported model routing ready. Both checkouts ran 211 focused tests each with six skips and no failures. The wider focused suite emitted subprocess resource warnings. Live two-turn pickup, the three-app order workflow and precisely timed HUD interruption remain open on this final configuration.

#### Regular app and human voice · 19 December

**Startup.** The Mac had started the standalone Python checkout at login, and the Splash broker was offline. Loaded the existing on-demand loopback agent for this login and cleanly closed the standalone Flow instance. Started the verified signed ~/Applications/Flow.app by path. Computer use found another bundle with the same identifier, so app-name discovery alone was ambiguous. Login preferences were left unchanged. Check the startup path at the next login.

**Third pill and speech.** Samar used the floating pill and reported success with the spoken count. The signed app owned the Python core, which owned native DeskDive. Its live profile selected Swift-Qwen4 with speech enabled. System audio captured the spoken sequence from twenty through twenty-four. This confirms human voice pickup and audible Talkback at the existing volume. The quieter speaker-to-microphone fixture in the earlier test does not represent the live human result. No change to audio gain or the native detection threshold was needed.

**Stop evidence.** The first audio sample ended during counting. The same DeskDive process was still alive afterward and the Flow core later ran speech again. That sample alone cannot establish HUD termination or cutoff latency. The earlier timed programmatic Stop checks remain separate.

**Three-app trial.** Computer use opened a fresh Preview order, Calculator at zero and a TextEdit summary with only a heading. Pine 42 specified three notebooks at $12, two at $9 and $6 shipping. Expected total was $60. After Samar reported finishing and clicking HUD Stop, the native process had exited and Flow remained running. Calculator still showed zero and the editor contained only its original heading. This verifies session exit with user assistance. It does not verify the requested edit or the timing of Stop during speech.

**Window switching.** A separate, non-executing Splash probe using a reduced tool set produced a sentence in the semantic action intent field. This illustrates a failure mode and does not establish which calls the live run made. The native Splash relay now explains literal focus_window intents, inspect, foreground checks and verification of each requested result. With the change, the order probe requested inspect and a direct Calculator focus probe returned focus_window targeting Calculator. Restarted the signed app to load the change.

**Live retry.** The new signed-app session started. Samar heard that Codex and floating windows were visible. Calculator remained at zero and the summary stayed empty. The monitoring connection reset, losing the second recording. The native process remained open for over five minutes and was stopped via interrupt. The source PDF was accessible to computer use, but its presence in DeskDive’s screenshot was never established. To repeat, bring Preview to the front, keep the document visible while speaking and ask for the order name before requesting actions. Window switching and the three-app edit remain unverified.

**Follow-up speech.** Samar reported that further requests were ignored. [DeskDive’s speech handler](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/control/owner/dialogue.rs) clears its listener on a transcription error other than a deadline. The previous Flow bridge returned HTTP 503 on a recognizer exception. A regression test reproduced the failure. Flow now signals a failed clip with an empty final transcript and a repeat notice so the next clip can succeed. No clip is replayed. Flow also surfaces pause and microphone-stop messages and indicates when Talkback ends. Wait until the HUD says Listening. Resume a paused session using its native Resume control. A stopped microphone requires stopping and reopening the pill. These changes address reproducible failure modes. The original session had no diagnostic trace establishing its exact cause.

**Timing.** On a same-session arithmetic test Samar heard only the first answer. The speaker process ran from 07:46:18 to 07:46:27 and again from 07:46:55 to 07:47:03. The second audio sample contained a closing phrase. It did not establish what question triggered it. The first response included commentary about Calculator. Flow now asks Splash to answer simple questions briefly, displays “Heard you” on recognition and records only timing and event labels (recognized, empty, overlap, failed or reply) in existing diagnostics. Flow was restarted to load these changes.

**Regression results.** Both checkouts ran 182 focused tests each with six skips and no failures. The suite emitted subprocess resource warnings. Live status remains separate from the tests.

#### Regular restart and microphone diagnosis · 19 December

**Restart complete.** Verified the signed app and requested a normal macOS quit. Relaunched ~/Applications/Flow.app and verified new launcher, Python core, key helper and Metal Parakeet processes on the existing unified-dictate checkout. Splash Swift-Qwen4, Flow Parakeet and Talkback remained selected. The previous Stop fix is now loaded.

**Acoustic test.** The built-in microphone and speakers were the default devices. Core Audio reported input 0.5 and output 0.0625, both unmuted. The ambient median was 17.5 and ordinary synthetic speech peaked at 96 in 20 ms blocks on the signed 16-bit scale. A normalized test clip peaked at approximately 351 after conversion to 16 kHz. The [DeskDive 0.3.0 speech gate](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/models/speech/openai.rs) normally requires two consecutive blocks at three times the noise floor, with a minimum threshold of 480. The measured speaker playback fell below that threshold. This explains why the unattended stimulus could fail before reaching Flow. The measurement was independent of DeskDive’s own capture. It does not establish a failure with a person speaking. No global volume, input gain, native binary or microphone settings were changed.

**Diagnostic path only.** Parakeet transcribed the microphone recording correctly without extra gain. A temporary fixture used the third-pill hit test and release handler and submitted the verified transcript through native stdin. Two runs timed out. The third reached Running and returned a 276-character reply. After 1.01 seconds of macOS speech playback, programmatic Stop ended the speech process in 95 ms and DeskDive exited normally. The recording stayed in memory.

**Still open.** Computer use was unavailable. No physical pill click, actual HUD Stop, independent listening check or cross-app sequence was performed. Repeat with a human voice or a test signal above the native threshold, then run the Preview, Calculator and TextEdit sequence below. The stdin diagnostic is not an everyday microphone fix.

#### Talkback interruption and cross-app qualification · 19 December

**Partial result.** The signed Flow.app was running on the everyday checkout and passed signature verification. Computer use was unavailable after the update. The subsequent regular restart above loaded this change. No regular-app click, cross-app edit or visible HUD Stop is claimed.

**Fix.** Ending native DeskDive previously let Flow keep speaking and could start queued speech after exit. Flow now marks the session ended before draining callbacks and stops only the reply it owns. A newer Ask reply survives. Both failure cases reproduced in tests before the fix. The two checkouts each ran 179 focused tests with six skips and no failures after the fix.

**Mac checks.** A test session exercised the third-pill hit test and release handler, the installed native binary, Splash Swift-Qwen4 and the Mac speaker. Two acoustic attempts produced no microphone transcript. For the remaining runs Parakeet decoded synthetic WAV input and the test submitted its transcript to DeskDive on stdin. The first stdin attempt timed out. Three later native runs started playback and stopped mid-reply. A separate direct callback check is excluded from these measurements.

| Task | Playback before Stop | Time until macOS speech exited |
| --- | ---: | ---: |
| Count in words | 0.90 s | 119 ms |
| Explain a notebook order with shipping | 0.91 s | 141 ms |
| Repeat the order | 1.20 s | 149 ms |

The final response correctly calculated $36 and $18, a $54 subtotal and $60 shipped. The test observed macOS speech progress and process termination after Flow sent the native quit command. It did not measure audible silence. All three native processes exited normally.

**Next live checks.** Restart regular Flow, click the floating third pill and verify live microphone pickup. Read quantities and prices from a disposable Preview invoice, calculate the shipped total in Calculator and enter a summary in TextEdit. Compare the saved text with the invoice. Then interrupt a long spoken reply with HUD Stop, check system audio for silence and confirm the next session receives no stale reply. Leave these checks open until observed.

#### Voice editing in TextEdit · 18 December

**Result.** Real voice-controlled insertion and selection replacement passed using Splash Swift-Qwen4 and native DeskDive 0.3.0. Computer use opened a disposable plain-text document, positioned the caret, selected words for replacement, saved the file and read the result. Speech came from macOS audio playback into the live microphone. No expected word was pasted into the document by the test fixture.

| Spoken request | Observed result |
| --- | --- |
| Type the word sunflower in TextEdit | The original first line remained intact. The second line contained exactly one lowercase `sunflower`. |
| Replace the selected word with the word mountain | The second line became `mountain`. No text confirmation arrived during that trial. |
| Replace the selected word with the word sunflower | The second line returned to `sunflower`. DeskDive returned a confirmation. The saved file matched both lines exactly. |

**What failed.** Splash proposed a click with a top-level string `point`. DeskDive requires an object with numeric `target.point.x` and `target.point.y`. The rejected call left the document unchanged. One proposal also produced two warnings. Clearer instructions helped a short request, but the longer one still failed intermittently. Speech recognition also sometimes heard “carrot” for “caret.”

**Change.** For native launches on the two Splash ports, Flow starts a temporary loopback endpoint and sends tool guidance, temperature zero and a request for one complete JSON response. Flow checks the proposed arguments against the tool declarations. If the shape is wrong, it requests one correction before forwarding any action. It never retries a dispatched edit or a failed transport. DeskDive still validates and executes the response. A second invalid response can still be rejected. Complete responses can add latency. The relay closes with DeskDive and leaves Splash’s global settings, other providers and Ask MCP unchanged.

**Verification boundary.** Computer use could access TextEdit and Flow Home but could not click the floating pill. A temporary fixture exercised the real third-pill hit test and release handler in the everyday checkout with a test session, the saved voice settings, the installed DeskDive executable, Parakeet and Splash. The initial diagnostic runs observed tool-call shapes. The successful insertion and both replacements above ran through the new Flow route without that observer. Two early diagnostic sessions briefly overlapped and are excluded from the results. The final replacement followed an additional instruction asking Splash to leave room for spoken confirmation. A silent result is still possible when the native action finishes without text.

**Rollout.** Verified the existing app signature and restarted the regular signed Flow.app on its existing checkout. The everyday suite ran 5,347 tests with 259 skips and no failures. Both checkouts passed 149 focused tests each, including the malformed-click correction, startup cleanup and no retry on transport failure. The last two tests were added after the full run started. The wider suite emitted subprocess resource warnings. All four new tests passed separately with resource warnings treated as errors. A physical third-pill click in the signed app, human speech and Stop during a spoken response remain open.

#### Splash voice and Talkback · 18 December

**Enabled on Samar’s Mac.** The third pill launches the native HUD with microphone input and Talkback enabled. Speak when the HUD is ready, without holding Flow’s dictation key. Use Stop or double Escape to finish. Ask still uses MCP. The signed launcher was verified and restarted with its existing unified-dictate checkout. Its application bundle was left intact. The revised macOS microphone permission description takes effect on the next build.

- DeskDive captures speech. Flow serves its existing Parakeet recognizer over a temporary loopback endpoint with a random per-session path. No additional transcription model or fixed port is required. Speech bypasses Flow’s draft and correction history. Splash on port 18870 runs Swift-Qwen4. Flow’s selected macOS voice reads native answers.
- Fixed a feedback problem by ignoring clips that overlap Flow playback. One live playback clip returned an empty transcript. DeskDive warnings now stay visual so model errors cannot become spoken instructions. The external Whisper option retains its own audio handling.
- **Mac integration test.** Computer use prepared TextEdit and Calculator. The floating Python pill was unavailable to computer use. A temporary test fixture invoked the real third-pill hit test and release handler in the everyday checkout, with a test session and the installed native executable. Synthetic speech played through the Mac audio path into DeskDive’s live microphone. These results do not establish a physical click or microphone permissions inherited from the running signed launcher.
- **TextEdit.** The longer request produced rejected model responses. A small document produced an inconclusive description. With the document enlarged, a short spoken question returned the correct delivery code 8246 and started Talkback. DeskDive still rejected two intermediate responses. Splash remains inconsistent on this task.
- **Calculator.** With the saved settings reloaded, the spoken question asked for the number on screen without giving it away. Calculator showed 629, DeskDive returned 629, and system audio captured “six twenty-nine.” Calculator was cleared. Native sessions exited with status 0.
- **Regression checks.** The everyday checkout ran 5,345 tests with 259 skips and no failures. Both checkouts ran 270 focused tests each with one skip and no failures. Both passed whitespace checks. The microphone test processes and temporary session profiles were removed.
- **Open verification.** Repeat the Calculator check from a physical third-pill click in the regular app. The later TextEdit trial above covers editing through the handler. Human speech and Stop mid-reply still need verification. Extended displays remain untested.

#### Native launch · 18 December

- The signed ~/Applications/Flow.app was restarted using its existing unified-dictate checkout. The pill verifies the approved executable and starts `run --config` with a private per-session TOML file. No prompt, headless flag, text-only flag or shell. The input pipe stays open because DeskDive exits on EOF. A second click does not spawn a duplicate. Native Stop and double Escape remain available. No task is submitted to Ask.
- [DeskDive 0.3.0 interactive loop](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/interactive.rs) writes replies to standard output. Flow shows a short preview and can read replies with its existing speaker. The [native routing implementation](https://github.com/lymvista/DeskDive/blob/v0.3.0/src/models/routing.rs) does not provide live audio output for the two local chat adapters. Microphone input requires an optional local transcription endpoint. No microphone service was installed.
- Native doctor checks passed for display capture, input, routing and the endpoints tested. Optional GPU workers and hosted provider keys were absent. Direct native Ollama Qwen3-VL 30B returned NATIVE42. After the direct Splash worker went offline, the existing on-demand broker at 127.0.0.1:18870 restarted it. Low reasoning returned an invalid key tool call on a text-only task. DeskDive rejected it. With high reasoning Swift Qwen4 returned 73 for 27 + 46 and OBSCURED when asked about a covered editor. Use 18870 on this Mac. Port 18869 is the transient backend. Avoid keeping both large models resident under memory pressure.
- **Regular app.** Samar clicked the third pill and confirmed the DeskDive HUD. The signed launcher owned the running Python core, which owned the real DeskDive executable. Its generated profile selected Ollama Qwen3-VL 30B. No Flow task dialog or Ask submission was needed.
- **Launcher transport.** With the actual native binary and the same input and output pipes as the pill, both Ollama and Splash returned 73 to an arithmetic prompt. Splash produced no usable reply on some attempts. Treat it as experimental. Ollama is the fallback recommendation. Samar chose Splash. The first reported switch left Ollama running, so the tested Swift-Qwen4 route on 18870 was saved explicitly, read back and Flow restarted. The launch notice names the service and microphone state. Model replies alone do not establish a verified click or insertion in another application.
- **Regression checks.** The everyday suite ran 5,342 tests with 259 skips and no failures before the launch status message was added. Both checkouts then passed 142 focused tests each. Check native speech input with an installed transcription server, audible Talkback, real desktop input and extended displays separately.

#### Earlier Flow-controlled trials (superseded)

The live target is the normal signed ~/Applications/Flow.app with its existing unified-dictate runtime. No separate Flow driver or grant bypass. Ordinary Ask keeps its provider. A visible session, explicit display choice, local approvals and Stop still apply.

- **Preview, before the update.** Prepared a disposable PDF in Preview and a question in regular Ask. Samar approved Share once and reported the correct RIVER 649 and 37 units. The accessible composer still showed the draft, so this is user-confirmed only.
- **TextEdit, regular launcher.** The Ollama process loaded Qwen3-VL 30B and the regular Flow core launched DeskDive. A request stopped without inserting text. New content-free diagnostics identified an incomplete model response on retry. Raised generation limits from 768 to 1,536 while retaining the 15-second action freshness limit. A foreground timeout restored the draft without sending an image. A subsequent Ollama answer said Flow covered TextEdit. The editor was unchanged. A completed model turn alone does not establish desktop control.
- **20:08–20:10 follow-up.** Regular Ask recorded an 11.81-second Ollama turn. The reply reported Codex obscuring the editor. TextEdit still contained only the original heading. A second grant timed out at 60.12 seconds waiting for another foreground app. Accessibility focus alone did not satisfy the macOS foreground check. Keep that check. For the next trial, use Send in Flow, switch to TextEdit locally and wait until the control bar closes before returning to Codex. Confirm the text in the editor independently of the answer. Splash still needs its own grant.
- **Standalone rollout.** Restarted the signed regular app after separating the third pill. Both checkouts passed 136 focused tests, including an isolated task result with no Ask submission or draft access. The earlier full suite predates this change. The live standalone insertion and Splash run still need verification.
- **Control scope.** Removed the temporary wording-based tool filter and the per-task application lock. Keep the focus and observation checks for each individual action, local confirmations and visible Stop. The previous trials predate this change.
- **Provider switching.** Selecting Ollama previously forgot the tested API. The last API is now stored independently from the active provider. A late setup result cannot overwrite a changed picker. The restarted signed launcher uses the updated code. The latest everyday suite ran 5,333 tests with 259 skips and zero failures. Both checkouts passed 133 focused tests each.
- **Local model qualification.** This 48 GiB Mac has Ollama Qwen3-VL 30B and Splash Swift-Qwen4-35B-A3B-MLX-4bit on port 18869. In an independent API probe with synthetic report pixels Splash read both fields correctly but chose the text operation when offered a control schema. A synthetic blue-square check with an answer-only schema passed. Flow’s read-only API adapter returned RIVER 649 and 37 units from the synthetic image. This exercised no live desktop or separate Flow instance. A vision check does not qualify a model for unattended input. Retest read-only, intentional typing, takeover and adversarial content through the real picker for each model.
- **Interface.** Dictation and Pin share the first capsule. Chat, Menu and Notes share the second. Desktop appears when local mode is selected, the pinned binary matches, sharing is allowed, a display exists and the model responds to readiness checks. The check does not establish OS permissions or guarantee future availability. Desktop has its own task and result window. Ask uses the same engine from its own composer. Menu keeps setup accessible while Desktop is hidden.
- **Setup.** Ask if a local model already exists. List models on the chosen loopback port, test image input and remember a successful selection. The alternative shows memory-based guidance and links to Ollama. No automatic installs or downloads. Explicit local API servers must be trusted by the user. Flow does not follow redirects or silently retry through a cloud provider. Local API exchanges are excluded from automatic CLI history. See the [guide](../guide.md#mac-with-deskdive).
- **Regression checks.** Fixed a port default that prevented the redirect test from reaching its isolated server and removed a temporary always-on-top picker change. The everyday suite ran 5,331 tests with 259 skips and zero failures, with subprocess resource warnings. The primary checkout passed 131 focused tests. Both whitespace checks and the signed app verification passed. Verify the new pill visually and test the complete setup dialog on the Mac.
- **Remaining review.** Test the guided setup from a clean Mac account, model removal, low-memory machines and physical extended displays. Review a future Ask setup assistant that can prepare installation choices and show disk use before downloading. Keep installation authority separate from model-generated screen actions.

### 9. Expand only after review

Qualify other image-capable agents individually for image delivery, streaming, resume and retention. Repeat display, signing, shutdown and permission checks on Windows before advertising support. A general MCP marketplace is outside this plan.
