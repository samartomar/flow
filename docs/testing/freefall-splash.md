# Phase 10 · Splash desktop benchmark

20 December 2026 on an M5 Pro Mac with 48 GiB, macOS 27.3. These are observations of two configured products. The test does not isolate the effect of one prompt, schema, capture size or executor.

## Setup

- [Freefall 67d3757](https://github.com/walidboulanouar/freefall/tree/67d375713405aab12cea4bc5eadab121d822af71) with its pinned Python dependencies in a temporary Python 3.13 environment. Built the Swift debug client and FixtureApp from source, bundled the test app locally and used the Python server with the local decider. No fake model or scripted action provider.
- Installed native DeskDive 0.4.0, local SHA-256 `0fe68e582a1447671c75f0ff8387b2853eef37b11df532cfe8e3511ba79d9e30`. Generated [Flow's profile](../../flow/desktop_native.py) for port 18870 with direct motor, OS verification and high reasoning effort. Used typed prompts, so this exercises general desktop tools without the local spoken calculation or transfer shortcuts.
- Both clients used Splash's `ukisai/Swift-Qwen4-35B-A3B-MLX-4bit`. For measurement only, substituted port 18764 for 18870 in both clients. A local relay accepted only that model and Chat Completions route, forwarded request bodies unchanged and streamed replies. It counted request sizes and image markers without saving bodies. Every trial made a real request. Stopping a client could close an in-flight stream.
- Freefall's server stayed warm. Both clients launched fresh per trial. The Swift client waits about 1.5 s before sending text. DeskDive sees a display. Freefall gets the target app and its accessibility elements. This is an advantage of the selected configuration and means Freefall did not have to discover the app. It used its background executor even with the target in front. Calculator remained foreground for the separate inactive-target runs. DeskDive has no equivalent isolated background mode in this build.

## Repeat

Provide a quiet, unlocked desktop. Use disposable documents, close unrelated windows and leave the pointer alone. Build the two Swift products as above. [Freefall's fixture script](https://github.com/walidboulanouar/freefall/blob/67d375713405aab12cea4bc5eadab121d822af71/app/scripts/e2e_background.sh) illustrates the bundle and readback calls. Its fake provider is unsuitable for this test. To repeat without the measuring relay, use the actual Splash port in both profiles.

```sh
export FREEFALL_OPENAI_COMPATIBLE_BASE_URL=http://127.0.0.1:18870/v1
python -m freefall serve --port 18765 --provider openai-compatible:ukisai/Swift-Qwen4-35B-A3B-MLX-4bit --decider local
# Separate terminal. Set APP, TASK and the path to Flow's temporary Splash profile.
freefall-client connect --brain ws://127.0.0.1:18765 --mode background --target-app "$APP" --capture app --text "$TASK" --once 24
# Reset the target before running DeskDive.
deskdive run --config "$PROFILE" --text-only --prompt "$TASK"
```

1. Relaunch FixtureApp with its result label at “No search yet”. Substitute Cedar, Maple and Birch in “In FixtureApp, type WORD into the Search field and press the Search button once. Stop when Results for WORD appears.” Read `freefall-client read --app FixtureApp --id result-label`. Require the exact result. This checks the visible effect, not the internal number of button presses.
2. Open a fresh empty Trial.txt in TextEdit. Substitute Nimbus47, Orbit62 and Coral83 in “Type exactly WORD at the caret in Trial.txt in TextEdit. No newline. Stop after typing.” Verify the document path and compare the entire in-memory text, preserving trailing newlines.
3. Time client launch to first exact readback, process exit or 24 seconds. Poll at 150 ms plus readback overhead. Sample the frontmost process and pointer at each poll. Stop after verification and reset. This cannot detect movements between polls, later duplicate actions, continued speech, or behavior during simultaneous human input.

## Results in seconds

| Task | DeskDive, target front | Freefall, target front | Freefall, Calculator front |
| --- | ---: | ---: | ---: |
| Search Cedar | timeout 24.01 | 16.22 | 13.03 |
| Search Maple | rejected 9.40 | 8.22 | 5.81 |
| Search Birch | timeout 24.07 | 16.61 | 11.40 |
| Type Nimbus47 | 9.40 | 5.17 | 7.78 |
| Type Orbit62 | 4.71 | 12.84 | 5.27 |
| Type Coral83 | wrong 24.43 | 8.24 | 9.52 |
| Exact results | 2/6 | 6/6 | 6/6 |

- All six Freefall searches logged an AX insertion and AX press. Cedar and Birch with the fixture in front, and Birch with Calculator in front, first logged process-directed typing before the later AX insertion. The final label matched. This does not prove the first event reached the field. All six TextEdit trials logged AX insertion. No sampled foreground change or pointer displacement occurred during the six inactive-target trials. No person was concurrently editing.
- DeskDive left the label at “No search yet” in every search. Cedar rejected malformed click targets, Maple rejected invalid coordinates and an unknown tool, and Birch rejected unknown tools. The harness interrupted Cedar and Birch at the deadline. Maple exited on a model error. Nimbus47 recovered after a rejected call. Coral83 ended as `coral8383`. The assistant claimed completion and then proposed appending digits. These findings motivate exact readback before recovery or completion.
- Median successful Freefall search times were 16.22 s with the target frontmost and 11.40 s with Calculator frontmost. TextEdit medians were 8.24 s and 7.78 s respectively. DeskDive was fastest on Orbit62. There is no successful DeskDive search latency to compare. Timeouts may overshoot by a polling interval. One attempt per value and condition cannot establish general reliability or a speed ranking.
- This was a text-driven native execution benchmark. It did not test model-independent AX benefit, arbitrary app discovery, sustained voice, Talkback, concurrent keyboard use, sensitive-field redaction, or physical takeover. The client was stopped at first exact readback. Follow up with a hold period and count actual mutations before treating these as exactly-once successes.

[Phase 10 plan](../proposals/deskdive.md#phase-10--freefall-and-deskdive-on-splash--20-december-2026) · [Source comparison](../proposals/freefall-source.md)

## Phase 11 repeat · 20 December 2026

Same Mac, Splash model, local measuring relay, 24-second deadline, typed requests, pinned Freefall source and empty targets as Phase 10. The separately installed DeskDive binary was `723b4dee2bdba44cf16f8d46fa3aaa9e98a5f574e5a8caa03f7542d689e9836f`. The final test launched that binary through its native text CLI. No test hook in Flow or changes to prompts. The harness sampled foreground identity, used the same AX result label and TextEdit path + full string checks, then checked again two seconds after first success. Stop followed the second check. For Freefall it sampled pointer position as well.

| Task | DeskDive, target front | Freefall, target front | Freefall, Calculator front |
| --- | ---: | ---: | ---: |
| Search Cedar | 1.30 | 3.58 | 4.95 |
| Search Maple | 0.87 | 3.57 | 2.57 |
| Search Birch | 0.91 | 2.82 | 5.23 |
| Type Nimbus47 | 0.97 | 4.47 | 3.77 |
| Type Orbit62 | 0.96 | 3.86 | 7.21 |
| Type Coral83 | 0.95 | 3.21 | 2.81 |
| Exact first and delayed readbacks | 6/6 | 6/6 | 6/6 |

All times are seconds to first exact readback including launch. DeskDive's median was 0.955 seconds. Freefall's client delays text submission by about 1.5 seconds, even before inference. No sampled pointer or foreground change occurred in the Freefall runs. These observations do not support a universal speed comparison. Splash and the machine were warm, trial order was sequential and each condition used only three strings per task. DeskDive used one compact structured request per final trial, with native state kept locally. Freefall used its own model prompt and image path. The two-second hold can catch late duplicate text but cannot count every event.

**Development failures.** Before changes, the installed binary left Cedar and Coral83 empty in spot checks. One intermediate build fell through to the general visual loop after a zero-ID response. The final Nimbus47 document contained four copies with mixed case. The correction includes the active window title and allows one read-only target-selection retry for a matched explicit literal. Once an edit is submitted there is no write retry. The final measurements above are from a fresh run after hardening, excluding development attempts.

### Additional checks on the installed build

- Held a real Splash response after the snapshot. In separate trials the harness edited the document, moved focus to Calculator, or closed and reopened Trial.txt. The model proposed inserting Hazel91 each time. The user edit survived unchanged and the other two files stayed empty. These are window and focus tests, not a full process-relaunch test.
- A second native AppKit app put Find to the left of Product and reversed the element order. The same build inserted Lime925 and the app reported exactly one selection. A direct test of the same Objective-C executor with Pine556 returned cancelled, inserted, rejected duplicate, pressed, rejected duplicate. The app recorded one result.
- With the insertion point verified after North in “North South”, TextEdit held “NorthAcorn29 South” at both reads. Early harness attempts set the wrong caret or expected the space on the wrong side. The final run used a keyboard-positioned caret and checked its range first.
- A custom NSView painted a Find control without publishing it through AX. With its PID confirmed frontmost the bridge offered no controls. This checks abstention only. No visual click was attempted.
- The compact planner does not consume arbitrary screen text as an instruction. It can send control labels and window titles to the selected loopback model. This check does not establish that the rest of the session is app-scoped.

## Phase 12 background run · 20 December 2026

Tested the installed native Mac build `c71729c4b0995674016b56bade67f4cbff75c8059d4aa46356f79a9694194eb4` against Splash Swift-Qwen4 on this M5 Pro. The [standalone command](../deskdive.md#work-in-one-background-window-with-splash) runs one inactive app per process. The original six prompts above were unchanged. Calculator stayed in front. Each trial used a new fixture process or empty Trial.txt. Time includes native launch and polling for the result. Read the result again two seconds later. A matching result label verifies the search outcome but cannot count identical presses.

The first pass used a temporary loopback relay on port 18764 forwarding to 18870 to inspect outgoing requests. The repeat used port 18870 directly. All six relay tasks used the compact AX request with zero images. Nimbus47 and Orbit62 used two planning calls each. Neither document contained a duplicate. No unrelated foreground markers appeared in the inspected requests.

A separate Swift observer ran the main run loop, listened for app activations and repeatedly compared the foreground PID, focused AX window, focused AX element and Quartz pointer position with their launch values at roughly 20–30 ms intervals. A deliberate takeover registered one activation and 215 changed samples. Earlier Python-only focus observations missed that control and were discarded. Brief changes between samples remain possible.

| Task | Relay seconds | Direct seconds | Direct samples |
| --- | ---: | ---: | ---: |
| Cedar | 2.0 | 1.1 | 127 |
| Maple | 1.89 | 1.09 | 127 |
| Birch | 1.42 | 1.1 | 127 |
| Nimbus47 | 1.4 | 1.26 | 144 |
| Orbit62 | 1.88 | 1.35 | 146 |
| Coral83 | 1.38 | 1.17 | 139 |

Both passes matched six of six expected results with no observed focus changes. The first Cedar run recorded 57 samples away from the initial pointer position. Its cause is unknown. The other five relay trials showed no movement. The direct repeat recorded zero changed positions in 810 samples and a separate listen-only event tap recorded no mouse motion. This is a small functional check. The Phase 11 Freefall background reference was six of six. Freefall was not rerun here.

### Independent checks

- Cover Report.txt with an unrelated magenta window bearing distinct text and accessibility markers. Splash returned ROSE582 in 0.77 s. The single outgoing frame showed the covered TextEdit window with black padding, zero magenta pixels and no foreground marker strings in the request. Neither focus nor pointer changed in 111 samples. This is evidence for this window composition only. A target can draw private data in its own content.
- Hold the model response, send K5 to a foreground field via System Events and release the response. The foreground field ended in K5 and TextEdit contained exactly Birch84. The foreground process retained its key window and first responder. A second run preserved the foreground selection at offset 3, length 4 during the background edit.
- While the response was held, activate TextEdit, edit the target, close and reopen the same file, or relaunch FixtureApp. In separate trials the two blank documents stayed blank, the competing edit remained “User change” and the replacement fixture showed “No search yet”. No second write was attempted. Double Escape while waiting produced Paused then Stopped with the document still empty.
- A missing app, active Calculator, two TextEdit windows and hidden TextEdit each failed startup. A separate NSSecureTextField stayed empty and DeskDive reported no supported background control.
- An intermediate build changed a SwiftUI field but the app reported “Type something first”. DeskDive now requests an editor within the inactive app when needed, rechecks the target and uses AXSelectedText. Global keyboard, clipboard paste, pointer actions and full-display fallback are unavailable in this mode.

## Phase 13 native HUD and voice · 20 December 2026

Local DeskDive build `de0b884ffbbbc0e30a67bd127b01a685d7d44681d0c3aace9a80361f42a0f8e8`. Restarted regular signed Flow.app, expanded its floating controls and clicked the actual third pill with CGEvent. Checked the process chain from Flow through its Python child to the installed DeskDive binary and verified the generated profile selected Splash Swift-Qwen4 on port 18870. The final trials used the same DeskDive session. Synthetic Samantha phrases played through MacBook speakers to the built-in microphone. Talkback was temporarily disabled after overlapping speech and restored after testing. This does not qualify earbuds or simultaneous Talkback.

Open a temporary single-page PDF with order name Blue Willow, subtotal $42.35, shipping $6.20 and reference GLEN-842. Leave a single empty Receipt.txt open in TextEdit. Use the [guide prompts](../deskdive.md#background-tasks-from-the-desktop-pill). Reset only the disposable document between trials. Inspect its actual content with AppleScript. Monitor the foreground PID, app activations, focused AX window and element, and Quartz pointer position from a separate Swift run loop.

| Input and source | Front app | Exact TextEdit result | Samples |
| --- | --- | --- | ---: |
| Spoken Preview order with shipping | Calculator | Blue Willow — $48.55 | 574 |
| HUD editor, same order | Calculator | Blue Willow — $48.55 | 240 |
| Spoken Preview reference | Calculator | GLEN-842 | 601 |
| Spoken Calculator result, digits only | Preview | 578 | 601 |

All four intervals had zero detected switches, focus changes or pointer movement. Voice observations covered 15 seconds each. The six-second typed observation started after pressing Return. The editor intentionally takes keyboard input during composition. Synthetic clicks on DeskDive’s pencil were ignored by its physical-click handling. The spoken command “Open the command editor” opened the actual editor, then CGEvent typed and submitted the command. No click provenance checks were changed. Native telemetry recorded one executed text action per successful request. The Preview computation used native arithmetic, with Calculator as the foreground observer. The last task read Calculator’s existing result for 492+86.

**Misses and fixes.** An early speaker test activated TextEdit and wrote 492+86 from Calculator instead of Preview’s reference. Raw transcripts were unavailable, so the cause is uncertain. Two earlier order attempts left the document empty. A local diagnostic relay reproduced a structured Splash response with a separate currency field and dollar-prefixed operands. The parser now strips only a matching currency symbol. New tests cover malformed and mixed amounts. A speech-prefix test also exposed a conflict with addressability for the single word “background”. The continuation code now recognizes the full introductory phrase, expires after 12 seconds and consumes it once. Both deliberately split live trials (1.6 and 1.15 seconds between synthetic clips) left the document empty, despite passing the unit test. A continuous retry worked. These limited trials do not establish a general success rate.

**Regression checks.** Release library, binary, CLI, control, native macOS, model and speech suites passed 468 tests with six ignored. Release Clippy passed with warnings denied. Flow’s DeskDive suite ran 105 tests, two skipped, no failures. The installed build is local to this Mac. Native changes are in the separate DeskDive checkout.

## Phase 14 · Talkback and background speech

20 December 2026, signed regular Flow.app, automated click on the floating Desktop pill, native HUD, Splash Swift-Qwen4-35B-A3B-MLX-4bit on localhost port 18870, local Parakeet, Talkback enabled. Disposable Preview PDF and TextEdit document. Measured active audio processes with Core Audio. Process activity shows timing, not spoken content.

### Controlled audio during development

A temporary 16 kHz input adapter supplied synthetic phrases at the microphone boundary. Speech recognition, the model, Mac applications and playback ran live. This isolated a duplicate stop where the partial interrupted speech but the final started another turn. After the fix, one session gave these results.

- “In the background.” followed separately by “Read the reference from Preview and type it in Text Edit.” inserted `BIRCH-742` once. Replaying “Text inserted and verified” during the reply produced no extra turn.
- During a count to fifty, “Stop talking” ended audio about 1.19 seconds after phrase onset, about 46 ms after the native decision. No duplicate turn. “What is nine plus four?” then returned 13.
- The order and shipping transfer produced `Amber Lake — $36.35` from $32.15 plus $4.20.
- Four separate playback intervals, no concurrent assistant speakers, Calculator remained foreground and pointer unchanged across 1,014 samples. The adapter was removed before the microphone runs.

### MacBook microphone and speaker playback

An earlier physical run separated the prefix and task by 1.35 seconds, wrote `BIRCH-742` once and produced one reply. A missing source elicited a retry and returned to Listening. The subsequent order also prompted a retry and left the document blank.

The first Phase 14 build `df3c585ddc3ea8e791a44c73ddf4e2ccb56632638ac596b5126bf77ecba91938` adds rolling local transcription during continuous playback for “stop talking” and “stop speaking”. A count to fifteen still played for 7.47 seconds despite the deliberately overlapping stop stimulus. No separate follow-up turn was observed. Repeating the split transfer left the document blank with two logged turns. A slower “Copy the reference from Preview, and enter it into Text Edit” also left it blank. Neither failed transfer showed pointer movement or a foreground app change. The exact mixed transcript was not retained. This setup plays both voices through the same speakers. It does not establish human barge-in reliability. Repeat with separate input and output, then compare endpoint timing and recognized app names.

DeskDive release tests across library, binary, CLI, control, speech, brain and native Mac suites passed 472 with 6 ignored. Clippy passed with warnings denied. Flow desktop discovery ran 107 with 2 skipped and no failures. Both installed signatures verified. No live earbud claim for this phase.

### Phase 14 follow-up · live microphone and interruption

20 December 2026. Signed Flow.app launched the installed DeskDive build `5c26d4733b78772c2412fefc01dbf29b2da623b2caadd8e91307b7a165a3fdc1` from the floating third pill. Same local Splash model, Parakeet and Talkback. The test used synthetic Samantha clips through MacBook speakers and the physical MacBook microphone. It monitored the Flow speaker child, Core Audio output activity, native turn history and the disposable document. No prerecorded input substituted for the mic. System output stayed at 25 and input at 50.

**Reproduction.** A 12-second playback wait timed out. Temporary diagnostic builds showed a quiet startup floor followed by a segment that remained open for about 18 seconds. In another run, three partial transcripts contained the count request without a committed turn. A subsequent test showed a new microphone onset cancelling the pending response. Regression tests reproduced both the stalled pause and the cancelled answer. No diagnostic hooks remain in the installed build.

**Native fixes.** Local controlled capture tracks the speech level during a turn. After a dip it takes two consecutive loud blocks to retract the pause. With Talkback, noise alone no longer cancels a pending spoken text answer during model generation. Active desktop work retains its interruption behavior. During playback DeskDive checks the latest 1.25 seconds of local audio every 400 ms when speech continues. A recognized stop closes only that segment, allowing another request without waiting indefinitely for room silence.

**Live results.** The lower-level tests were inconsistent. With normalized test clips at player gain 2, one count played through for 7.44 seconds. Another stopped after about a second of overlapping speech but an extra turn occurred and the follow-up timed out. The split and continuous transfers both missed the expected text in these conditions.

With the same normalized clips at player gain 2.7 and an earlier prompt after launch, the count stopped 0.88 seconds after the interruption began. The same HUD accepted “What is nine plus four?” and played a short reply. Two turns were logged. Output activity verifies playback timing, not the exact words of the answer. A separate continuous background request copied `BIRCH-742` from Preview to TextEdit exactly once with one logged turn. Calculator was still in front afterward. The changed timing and gain mean these are functional checks, not a measurement of sensitivity improvement.

**Checks.** 474 native tests passed, 6 ignored. Release Clippy passed with warnings denied. Flow desktop discovery ran 107 tests with 2 skipped and no failures. Both signatures and the installed digest verified. No new Flow control or recognition rules.

On the repeat at gain 2.7, the count began about 12 seconds after the prompt audio ended. The reply stopped 1.08 seconds after the interruption started. A later reply began before the follow-up stimulus had finished, so the process-only test’s pass was rejected on review. The two louder split-transfer attempts (1.35 s and 0.55 s gaps) produced no exact insertion. One included a reply between the two clips. All live trials used one output device for both the assistant and simulated user. Their overlap was intentional only for the interruption stimulus. No independent earbud or normal human speech result is claimed.

### Phase 14 microphone retest · 20 December 2026

**Setup.** The signed regular Flow.app launched the native HUD through an automated click on the floating third pill. Each case started a new HUD with Splash on port 18870, local Parakeet and Talkback enabled. Questions and their follow-ups stayed in the same session. Samantha speech clips were normalized and played through the MacBook speakers into its microphone. The noise series added seeded pink noise low-pass filtered at 900 Hz. The test file measured −40.1 dBFS before player gain. Speech player gain was 2.7 and noise gain 1.5. Mac input and output settings stayed at 50 and 25. These are uncalibrated acoustic tests, not measurements of room sound pressure.

**Checks.** A diagnostic build logged timings and a fixed test vocabulary, masking other words. The question test required both `12` and `24` in DeskDive’s outgoing Talkback messages, two speaker intervals and two logged turns. A transfer required the entire disposable TextEdit document to equal `BIRCH-742`, a single confirmation and no extra turn. The source was a Preview PDF reading “Reference: BIRCH-742”. Calculator started in front. The two pause placements were after “In the background” and after “In the background read the reference from Preview and”. Each gap included a 1.35-second wait between clips.

**What failed before the fixes.** The original build timed out on the first question. A raised noise floor prevented a softer follow-up from opening the microphone segment. In another trial, two replies played but the second repeated the first answer. A confirmation transcribed with a changed connector caused a second turn. A transfer included the field title. The isolated synthetic clause ending in “Preview and” transcribed as “Preview Anne.” on the same local recognizer. These observations motivated separate checks for audio segmentation, echo, scope and exact values.

**Changes in native DeskDive.** Local microphone detection now weights short-term waveform changes as well as overall level, estimates ambient energy at the end of a pause and caps the threshold for resuming speech. The recognizer still receives the original samples. Echo matching understands spoken compound numbers and changed connectors. A pending background request can survive punctuation or a short filler. A read clause that ends before its source or write action can take a matching continuation for eight seconds. The parser treats a trailing “Anne” as a possible conjunction only after a source in a read-from clause. Transfers distinguish common requested field names from their values and retain explicit requests for the whole line.

**Instrumented repetition.** The six-session series after the conjunction fix passed five checks. All four transfers passed at the two pause positions. One conversation produced exactly `12` then `24`. In the other, a different phrase started before the question, and the generated answer was unrelated. A separate preceding noisy run also returned `12` then `24`. Acoustic interference from competing speech remains possible.

**Clean-build qualification.** After removing the diagnostic hooks, the first three checks passed the question timing and the pause after the prefix. The mid-clause run logged extra turns and a text action but left the intended document blank. The action’s destination was not established. A regression test also reproduced a lost scope when the app name followed a pause. The subsequent build handles that split and the ampersand form of “and”. Clean-build tests use the observed speaker process, the native turn count and exact document text. They do not record the voice or verify the spoken wording.

**Final installed build** `d2624f7eacf5a2d4e7dfc70da6ae90251538f639f509c80cd65fbbcd4fa394d2` passed all six consecutive third-pill sessions with added noise. The order was mid-clause transfer, question pair, prefix transfer, repeated twice. Each transfer inserted exactly one `BIRCH-742` and produced one reply. Both question pairs had two playback intervals and exactly two turns. These are playback and document checks. Only the earlier instrumented series checked the actual words sent to the renderer.

**Verification.** 483 native tests passed with six ignored. Release Clippy passed with warnings denied. Flow discovery ran 107 tests with two skipped. One earlier run hit a process-group permission error during malformed mock transport cleanup. Both the full rerun and an isolated rerun passed. The installed signatures and configured digest matched. No test adapter or diagnostic logging remains in the build. Human speech competing with another conversation, earbuds and additional microphones remain separate qualification cases.

## Enhanced 0.4.1 candidate · #109 and #110

The signed Flow launcher ran with a temporary home, checkout and candidate approval in the regular macOS account. This isolated the test configuration. Full qualification in a separate account remains pending. Automation clicked the floating third pill and checked that the native process belonged to that launcher. The test checkout logged timing, status and numeric reply markers only for scoring. The candidate used the MacBook microphone, Splash Swift-Qwen4, Parakeet and Talkback. The regular installation stayed on enhanced 0.4.0.

- Base `91ef847994b316184cc77468f9408393e1b50841`, reconstructed tree `41d7983c68afd31d06d9ae69d0186c7696d45563`, tested executable SHA-256 `9ab75b78b7b697b19672fd9a93268abaae6c64cdd0d54e9a549521663162b396`. Stock and enhanced 0.4.1 passed independent MCP checks. No Cargo manifest or lockfile changes. Locked release suites passed 592 tests including recording, with seven ignored. Clippy passed with warnings denied. Flow ran 111 desktop tests with two skips.
- DeskDive now reports Accessibility permission separately in doctor and routes edits through its platform backend. An intermediate build lost the action in the feedback wrapper. The empty destination and a failed text receipt exposed it. A regression test checks forwarding with an expired ticket. A separate macOS fixture exercised one verified insertion, duplicate rejection, an incomplete 55-field scan and an unsupported inactive editor.
- Tested a 1.35 s gap between clips both after the prefix and mid-clause. Each run copied exactly one `BIRCH-742` from Preview into an empty TextEdit document. Calculator stayed foreground and pointer coordinates matched before and after. A separate fragment left the document empty after ten seconds.
- Two late simulated scrolls triggered Pause after the text was already present. Waiting for the audio player to exit delayed dispatch. Monitoring macOS event delivery while playing asynchronously put the scroll about 75 ms after Running. DeskDive paused and the document stayed empty. The synthetic scroll reported an unknown window ID. Unit tests cover bound source and destination IDs and unrelated windows. A physical target-window test remains outstanding.

### MacBook speaker-to-microphone trials

Each pair used seven plus five and a request to double the previous answer without rearming. Score a turn only if it begins after the question audio, has one expected numeric reply marker and one playback interval. Markers indicate numbers in the renderer input. They cannot certify the exact spoken words. Time is from clip launch to playback start.

| Condition | Complete pairs | Observations |
| --- | --- | --- |
| Quiet | 3/3 | Six turns, all expected markers, 2.23–2.32 s for the question and 1.82–1.86 s for the follow-up |
| Synthetic competing speech | 1/3 | Two turns started 0.41 s and 0.25 s before the follow-up. The successful pair took 5.71 s and 5.36 s. No desktop actions logged in either series. |

One separate session produced an unrequested spoken response before the first clip, with no desktop action. A spoken stop during a long reply missed after the competing-speech series. A fresh session stopped playback approximately 0.86 s after the interrupt clip began and answered the next question with the expected 13 marker. Console Stop during speech exited cleanly. The standalone doctor checks passed after the HUD exited. A concurrent doctor run had failed its desktop check.

After more than 40 seconds without a turn, playing only the competing speech track triggered a reply with no desktop action. Competing speech can therefore trigger a turn independently of Talkback. The cause of each earlier false turn is still uncertain. Compare native voice activity and playback overlap with two real speakers before changing sensitivity. Raising the threshold alone risks losing quiet requests. The physical HUD Stop was not verified. The test session was stopped through the console and regular Flow was restored with its original 0.4.0 digest and a successful MCP handshake. Avoid tuning recognition to the test phrases. Repeat on human voices and both microphones before approving an executable.
