# Flow

Flow is push-to-talk voice input for the desktop: what you say becomes text in the window you are working in, written as it is or rewritten for where it is going, and questions go to the agent CLI you already use.

## Jobs

**Dictate**:
Speaking into the current app. On Mac, a Writing style controls local cleanup or an optional agent rewrite.
_Avoid_: Type mode (as a name for the job), transcribe

**Notes**:
A workspace for capturing, revisiting and rewriting saved text with version history.

**Refine** (Windows):
A separate mode for speaking words and having them rewritten by the agent CLI.
_Avoid_: Polish (as a name for the job), rewrite mode

**Ask**:
Putting a question to the agent CLI and getting an answer in a conversation in the Flow window, which remembers earlier turns.
_Avoid_: Converse, chat, query

## Speech recognition

**Parakeet build**:
A version of the speech model for a particular language mode and hardware. Flow selects a compatible build for local **Dictate**, **Refine** and **Ask**.

## Keys

**Chord**:
Holding or tapping modifier keys alone, with no other key, to dictate or to ask.
_Avoid_: Hotkey, trigger

**Shortcut**:
A key combination that does one thing at once, such as Paste last or Quit, and that no other program receives while Flow holds it.
_Avoid_: Combo, hotkey

## Where words go

**Target window**:
The window that receives what Flow lands: the window you were typing in, or the pinned window when there is one.
_Avoid_: Destination, focus, client

**Pinned window**:
A window you have fixed as the target window, so everything Flow lands goes there wherever you are working.
_Avoid_: Pinned screen, locked window

**Landing**:
Flow putting text into the target window, as a paste with no Enter.
_Avoid_: Send, insert, deliver

## How Flow writes

**Piece**:
The one text a Refine builds over one or more holds, rewritten as a whole each time and replacing what it landed before, until you edit it yourself, change window or style, or say "done".
_Avoid_: Draft (the words held before they land), session, thread

**Writing style**:
A named way Flow writes, with instructions you can read and change, such as Prompt for a coding agent, Email to send, Chat message, Tidy up, or one you made.
_Avoid_: Kind, refinement prompt, template, mode

**Transform**:
A one-time rewrite of existing text. Applying it leaves the default writing style, per-app assignments and Ask preferences unchanged.

## How Ask answers

**Answer style**:
How Ask presents an answer, including its length, tone and format. Examples include Concise and Bullet points.

**Perspective**:
A named viewpoint Ask answers from, with instructions you can read and change, such as an architecture perspective or a business perspective.
_Avoid_: Persona, role, lens, mode

## Surfaces

**Pill**:
The small dark capsule that floats over every app, shows what Flow is doing, and starts a hold when clicked.
_Avoid_: Bar, overlay, widget, HUD

**Capsule**:
One part of the pill when you point at it. On Mac the three destinations are Dictate, Notes and Ask.
_Avoid_: Segment, tab, button group

**Strip**:
The one short line under the pill that says what is happening now, in words.
_Avoid_: Toast, notice line, status bar

**Card**:
A small panel above the pill that appears when a hold needs your choice, with one fixing action and Dismiss.
_Avoid_: Popup, dialog, answer card (retired)

**Flow window**:
The small window beside your work, opened with Alt/Option+Shift+S, whose tabs are notes and conversations; it never takes the focus until clicked.
_Avoid_: Scratchpad window, panel, drawer

**Note**:
Writing kept in the Flow window before it lands anywhere, with a version for each change and who made it.
_Avoid_: Scratch, memo, kept answer

**Conversation**:
One Ask thread in the Flow window, with its answers' actions: Use as prompt, To a note, Keep, Read aloud, Again as.
_Avoid_: Chat, session, thread

**Health light**:
Flow's state in the Mac menu bar or the Windows notification area: Ready, Listening, Working, Needs you or Stopped, always in words as well as shape.
_Avoid_: Status dot, indicator

**Ladder level**:
How loudly a failure is shown, from a strip line to a card, the health light with a Home banner, and an OS notification; never quieter than what it broke.
_Avoid_: Severity, priority

**What Flow heard**:
A History row opened to show the words as heard, what Flow's own fixes changed, and what landed, with unsure words marked.
_Avoid_: Debug view, transcript details
