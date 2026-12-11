# The Flow window: notes and review log
14 states at real size (460 wide) beside a terminal: conversation, streaming, unfocused, "/" lens list, note, note + Ask drawer, Send preview, versions, expanded held draft, job go-ahead, empty, no agent, minimised to tabs, Windows.

## Reviewer pass 1 (fresh subagent): 13 of 14 failed. What I did
**Fixed:**
- **Content that contradicted itself between states.**
  - The preview now matches the note exactly, with "Back to editing".
  - The drawer suggests something new: who reads the log, and for how long.
  - The version shown is the current one (Ask, 14:06).
  - The job asks before anything is done: "Ready to change 3 files" lists the files, with See the changes and Go ahead. The step log is gone.
- **Code** keeps its indentation (`pre` scrolls sideways, and the sample is formatted across lines).
- **One primary per view.**
  - The mic and send in the composer are quiet icon buttons.
  - The answer actions are one row: Use as prompt (primary), To a note, Keep, and ⋯ for Read aloud and Again as. All are real secondary buttons.
- **Unfocused.** Text keeps its contrast. Icons lose their colour, and the primary button turns secondary.
- **No rationale.**
  - Gone: "kept on this Mac", "Nothing is pressed after it", "Your question is kept", and the expand-draft banner.
  - The draft's subtitle says where it came from.
- **Versions.** A single control ("Ask added a line, 14:06 ▾") on a second toolbar row opens a popover. It uses one vocabulary (You said, You typed, Refine as a prompt, Ask added a line), marks Current, and has one Restore.
- **No agent.** The primary is "Choose an agent", and the composer is disabled until one is chosen.
- **Streaming** no longer shifts the layout: the meta row has a fixed height, and Stop is a real button. The cursor uses ink, not violet.
- **The lens list** keeps the question visible and marks the current lens with a check.
- **The composer** is the same everywhere: a field, a mic and send.
- **Tabs** are wider (200 px). The minimised strip shows a restore chevron.
- **On Windows**, the caption buttons sit in the tab row; there is no extra title row.

**Rejected:**
- **"The pill's idle meter reads as a dotted line."** That is gen.py's rest, which is fixed.
- **"The suggested questions look generated."** Suggested questions are decided (12-11). They stay, one row, quiet.
