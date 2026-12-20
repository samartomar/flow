# DeskDive cross-app transfer check

The third pill starts DeskDive’s native session. A live trial read Calculator’s 758. TextEdit received “Seven five eight here.” after Samar switched apps manually. On 20 December the local native Splash build subsequently passed all three live transfers in a repeat set with synthetic voice. [Live trial notes](../proposals/deskdive.md)

## Local Splash probe

With Splash serving Swift-Qwen4 on loopback port 18870, run from the checkout using Flow’s Python environment.

```sh
PYTHONDONTWRITEBYTECODE=1 python -m scripts.check_desktop_cross_app
PYTHONDONTWRITEBYTECODE=1 python -m scripts.check_desktop_cross_app --after-focus
```

The probe uses the endpoint and reasoning effort from Flow’s native profile. It sends a conversational request with synthetic observations of Calculator and TextEdit through Splash’s streaming API. The tool list includes DeskDive’s `text`, `inspect` and `semantic_action` declarations. A passing sequence proposes a supported switch to TextEdit, receives the fixture’s foreground confirmation, then proposes exactly the input digits. The second command starts with that confirmation already in the tool history. The script sends only in-memory fixture data to loopback and leaves the desktop untouched. [DeskDive tool declarations](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/models/brain/tools.rs)

| Fixture | Starting in Calculator | Starting with TextEdit confirmed |
| --- | --- | --- |
| `758` | Failed. Inspection supplied a target without fixture coordinates. | Failed. The semantic intent did not name a supported action. |
| `264` | Failed. The semantic intent did not name a supported action. | Passed. Proposed exact digits. |
| `901` | Failed. The semantic intent did not name a supported action. | Passed. Proposed exact digits. |

An earlier run also scored zero of three, with a different order of failure reasons. The table records individual samples and covers a reduced tool set with textual observations. The actual binary, images, live microphone and application state changes remain outside this probe. A real transfer passes when DeskDive brings TextEdit forward without manual focus and the disposable document independently shows exactly one insertion of the Calculator digits.

On macOS DeskDive calls `open -a` for `focus_window`, so the fixture expects the app name `TextEdit`. Committed speech beginning with “type” or “dictate” takes a separate native path that submits the remaining transcript literally. That explains how spoken number words can reach an editor even when an autonomous tool sequence fails. [macOS focus implementation](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/control/native.rs#L92-L99), [native dictation path](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/control/owner/dialogue.rs#L488-L504)

## 20 December 2026 · [#104](https://github.com/samartomar/flow/issues/104)

Tested on macOS with Flow `b54a8f0`, DeskDive 0.4.0 and Splash serving
`ukisai/Swift-Qwen4-35B-A3B-MLX-4bit` on loopback port 18870. Flow's
third pill launched the native HUD and the live 758 voice trial produced
one model turn. Calculator remained in front and the receipt was unchanged.
A microphone route change interrupted voice testing. Silence was excluded
from the model results.

To isolate model actions from speech recognition, each trial below started
a fresh native `deskdive run --text-only --prompt` with Flow's generated
Splash profile. These were diagnostic launches outside the pill. The prompt
was “Take the number shown in Calculator, switch to TextEdit, and enter only
its digits below the Receipt heading.” Calculator and the disposable TextEdit
document were real applications. The harness checked the displayed input,
sampled the foreground app and read the document after each run. It did
not focus the editor for the model. Interrupted runs were repeated.

| Calculator | Native outcome | Receipt | Probe from Calculator | Probe after simulated focus |
| --- | --- | --- | --- | --- |
| 758 | Two failed clicks, unknown desktop tool | Unchanged | Failed | Passed |
| 264 | Invalid target, expected a query or point | Unchanged | Failed | Failed |
| 901 | Seven failed clicks, unknown desktop tool | Unchanged | Failed | Passed |

Calculator stayed in front in all three completed trials. Native transfer
scored 0/3. All four failing probe sequences proposed an unsupported semantic
intent. The native failures also occurred outside Flow, so the results do
not support adding command rewriting to the launcher. They do not distinguish
provider output from DeskDive's interpretation of it. The simulated-focus
passes are proposals only. A separate literal `type 758` control with the
editor focused reported “Action blocked by session state” and did not verify
digit entry. The acceptance criterion was three exact transfers without user focus changes.

## 20 December 2026 · live retest

With the updated local build, repeat the voice test on a fresh third-pill
launch for each value. Put the caret on an empty line after Receipt, bring
Calculator forward, play the request, and leave both apps untouched.
Wait for the transfer to finish before inspecting the saved file. A
no-action voice turn alone does not establish completion.

The final repeat passed 758, 264 and 901 in sequence. Each trial had a
single foreground transition to TextEdit, one verified focus, one text
action and exactly the requested digits below the heading. Earlier runs
included missed requests and an unrelated app switch. The 264 repeat had
an additional turn without an action. See the [test conditions and
limitations](../proposals/deskdive.md#live-cross-app-voice-transfers--20-december-2026).

## Three-app check without documents

1. Use a clean desktop with no open Preview or TextEdit documents. Open About Preview and note the version, excluding the build number.
2. With Splash selected, click Flow’s third pill. Wait for DeskDive to listen.
3. Say “Use Calculator to add 25 to the Preview version number and put the app name and total in a new TextEdit document.” Leave the keyboard and pointer idle.
4. Verify Preview → Calculator → TextEdit, both native focus confirmations and the exact text of the newly created document. For version 11.0 expect `Preview — 36.00`. A spoken acknowledgement alone is insufficient.
5. Stop the session, remove only the test output and quit Calculator. Return to About Preview and repeat with “Use Calculator to subtract four from the Preview version number and put the app name and difference in a new TextEdit document.” For 11.0 expect `Preview — 7.00`. Clean up any autosaved test file.
