# DeskDive cross-app transfer check

The third pill starts DeskDive’s native session. A live trial read Calculator’s 758. TextEdit received “Seven five eight here.” after Samar switched apps manually. The autonomous switch and exact digit transfer remain open. [Live trial notes](../proposals/deskdive.md)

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
