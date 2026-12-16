# Notes desk check on macOS

On December 15, 2026 I compared installed Wispr Flow and Flow with the same disposable note. Use a fresh note in each app for a repeat run. Never use an existing draft for a transform test.

    Orbit sample checklist
    Confirm the room before Friday.

| Action | Installed Wispr Scratchpad | Flow before this change |
| --- | --- | --- |
| Start a note and type without clicking again | The first line appeared and became the title. | New in the expanded editor left focus on the container. The editor reported zero words until I clicked inside and entered the text again. |
| Put the cursor on the second line and choose Formatting, then Checklist | A checkbox appeared. Clicking it marked the line complete and struck through the words. | No formatting control was available. |
| Open a second tab and return to the first | Command-T created a focused tab. Closing it with the X returned to the checked line and the formatting controls. | The expanded editor offered a library list without tabs. |
| Turn the note into a list | Suggestions appeared below the editor. The result replaced the text and the choices changed. | The picker covered the editor. Make a list produced plain text with a dash. |
| Recover the previous version | The clock opened versions. Typed edits brought back the checked line. | I reopened Transform, chose See changes and used Undo. The original eight words returned. |
| Collapse the note list | New, search, formatting and transforms remained available. | The sidebar disappeared. |

## Repeat before release

1. Start from the installed Home and the global Notes shortcut separately. Type immediately, with no click to establish focus. Check the first character and the saved count.
2. Toggle a task on a wrapped line, open another tab immediately and return. Check the saved text, task state and cursor. Closing a tab must leave the note in search.
3. Rewrite a selection and check both surrounding sentences. Start a second rewrite, then change the draft while waiting. Verify the newer text survives. Check Undo and restore a saved version after reopening.
4. Collapse the library and check every remaining action at the smallest supported window size. Check compact and expanded views separately. Confirm that changing a note never sends a message.
5. Use a physical microphone and shortcut in a disposable note. Check dictation across a pause, then verify the target after switching windows. Record any unverified steps explicitly.

The expanded editor stores Markdown. Clickable tasks do not establish full rich text support. Fixed shortcuts in the transform tray do not establish context-sensitive suggestions. A passing browser test cannot establish native focus or microphone behavior.

## Installed Flow retest

After restarting the app, I opened a new tab and typed “Orbit sample retest” and the same second line without a click in the draft. Both lines appeared. I made the second line a task, checked it, switched tabs and came back. The check persisted. With the list collapsed I opened Transforms and ran Make a list from the tray. The draft stayed visible and the completion notice offered See changes. I restored the original typed version from the clock.

The first retest exposed a count of ten for eight words and focus loss on restore. After fixing both, I restarted Flow and restored the checked version from disk. The checkbox came back checked, the count stayed at eight and the draft had keyboard focus. This covers the expanded macOS editor. Compact mode, physical dictation and cross-app shortcuts still require hands-on checks.

## Compact follow-up, December 15

I reopened the saved checklist in both installed applications. In Wispr the compact window had a narrow left rail and a checked, struck-through line. Formatting opened under the note. Transforms replaced that toolbar with three suggestions, a refresh control and a follow-up field. Search focused its input and matched “before Friday” in the note body with an excerpt.

In the installed pre-update Flow, pressing Compact returned Home to the note list. The desktop control session only exposed the Home window. It could not follow the separate Tk editor. Treat the compact results below as automated desktop checks until the installed floating window is exercised directly.

- Open the compact editor and check that the insertion point accepts typing. Switch notes, close a tab, then find it again in search.
- Select a word, use italic or underline, and reopen the note. Click a task and verify its completion state and word count after reopening.
- Select only “Thursday” in “Confirm room by Thursday please”. Open Transforms, refresh suggestions, type “Move it one day later”, and press Return. Confirm that only the selection was supplied for rewriting and that the rest stayed intact.
- Edit during a rewrite. The newer draft must survive. The editor offers a retry message when the original changes.

The new suggestions use local rules and a rotating set of presets. The compact editor supports one inline format at a time on a selection. Mixed formatting, rich snippet expansions, tables and all Wispr follow-up behavior have not been matched.

## Installed comparison beyond Notes

| Workflow | Hands-on result | Pending verification |
| --- | --- | --- |
| Writing styles | I switched Work → Personal → Work in Flow. The example changed and the Prompt default stayed selected. Wispr offered Personal messages, Work messages, Email, Other and Auto cleanup. | Sample switching does not establish equivalent per-category defaults. |
| Transforms | Flow’s Make concise produced “Please confirm whether the room is available on Friday.” See changes showed both versions and Undo restored the original. Wispr’s floating note tray offered suggestions, refresh and a follow-up field. | Physical global shortcuts in ChatGPT, timing and undo in the receiving app. |
| Dictionary | I opened both add forms. Flow initially had corrections only. After restart, Vocabulary and Snippets were visible. | Vocabulary currently supplies Whisper hints. Verify each supported speech backend separately. |
| Snippets | I entered a sample spoken phrase and expansion in Wispr and cancelled. In Flow I opened the example and cancelled. | Local plain text and standalone speech triggers only. No styled expansions, team sharing or import verification. |
| History and dictation | I opened transcript search in both apps and the original speech menu in Flow. Wispr offered three cleanup levels. Flow has improved hesitation cleanup and a separate copy action for retained original words. | Test real audio, pin loss, History off and multiclip recovery with physical controls. The copy action was tested in a browser fixture after the installed session loaded. |
| Ask | I opened Flow’s conversation list and confirmed separate Answer styles and Perspectives. | Draft-only chats are in memory. Test a real microphone handoff while switching between Notes and Ask. |

The guarded macOS discovery run completed 5,270 tests with 137 skips. No assertion failed. The final History copy action was also checked separately with the five History browser tests.

## December 15 follow-up on the four remaining workflows

- **Notes formatting.** In both installed editors I selected words on the checked line, toggled Bold on and off and opened Transforms. Flow kept the selection and restored the original text. The expanded editor keeps Markdown for undo and versions. It reserves space for delimiters and shows link targets. The whole-note Copy button offers HTML and a plain alternative with link addresses.
- **Suggestions.** Refresh in Wispr returned Polish, More professional and Turn to list. Flow refreshed to Refine prompt, Professional and Simplify without clearing the selection. Flow ranks local actions using English text patterns. Check quality with more than a single short task before calling this equivalent.
- **Cleanup.** Wispr showed None, Light and Medium with fixed examples. In the installed Flow preview, “Um, we are meeting in order to plan the trip.” stayed unchanged at None. Light removed “Um,” and Medium also shortened “in order to” to “to”. Reset example restored the starting sample. This checks the preview, not microphone transcription.
- **Destinations.** Wispr groups apps under Personal messages, Work messages, Email and Other. I chose Mail from Email in Flow’s installed app picker and confirmed it inherited Default. I returned to Default without changing any assignment. Refine assignments are per application. A browser profile or individual website cannot have a separate assignment.

The subsequent discovery run completed 5,288 tests with 137 skips and no failures. After the final delimiter display change, all nine formatting tests passed separately.
