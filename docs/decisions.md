# Decisions — the standing record, with each decision's why and its reopen bar

Moved here 2026-08-01 from NEEDS_YOU.md when the decision session closed. Each entry
records what was decided, the measurement it stood on, and — where one exists — the
numbered condition that reopens it. The items these decisions spec'd are archived with
their evidence in [history/loop-rounds-1-3.md](history/loop-rounds-1-3.md). New
decisions append here when NEEDS_YOU.md closes them.

### 2026-12-17 — English first for local recognition (#79, #81)

Samar reported inserted words and mid-sentence language changes in English.
The former checklist recorded preferences while v3 continued to detect every
supported language. A new Mac or Windows profile now downloads English-only
Parakeet TDT v2 automatically. [Qualification](english-qualification.md)
records the hardware paths and replay results. CPU recovery stays in the
same language mode.

Settings offers multilingual TDT v3 on demand. A successful load between
utterances commits the choice for local Dictate, Refine and Ask. Cached builds
work offline. A failed first setup offers retry. Live stays independent.

This greenfield decision supersedes the v3 default and migration provisions
of #42 and #43. It also supersedes C6’s mandatory language question and
build selector, R13’s measurement prerequisite and interim picker, and the
December 12 record-only picker decision. First run asks no language question.
Settings offers one choice per language mode regardless of the number of
qualified hardware builds. Multilingual detects all 25 supported languages.

There is no migration from the old checklist or fallback to
a legacy recognizer. Reopen the model choice when another English recognizer
passes device qualification and improves the dictation replays.

### 2026-12-16 — Explicit transforms, saved snippets and workspace boundaries

The request for in-place transforms and Wispr workflow parity reopens two R16
exclusions. The user can explicitly transform selected text or a supported
editable field on Mac. The normal Refine path keeps its existing scope.
Dictionary snippets expand only when the user has saved a matching phrase and
the whole dictation matches it. Expansion happens after command routing and
never feeds Ask or Refine.

Switching the Ask workspace starts a new conversation. Reopening a saved chat
cannot move its questions into another workspace. Choose the original workspace
before resuming it. This tightens the earlier carry-on behavior.

### 2026-12-15 — Writing styles for Refine, Answer styles and Perspectives for Ask

Refine rewrites the user's words with a **Writing style**. Ask answers a question.
The user can request the same format across different viewpoints and vice versa.
Ask therefore remembers an **Answer style** and a **Perspective** independently.
Default adds no format preference. No perspective adds no viewpoint.

This supersedes the single Lens control from 2026-11-24. Existing selections,
custom instructions, edits and usage move to Perspectives. The old names are
read only for migration. Writing styles and app assignments stay separate.

### 2026-12-14 — Windows follows the compact hover pill shipped in #59

Samar requested Windows acceptance against the latest Mac implementation,
including hover behavior. The merged #59 interaction supersedes the always-mounted
presentation below for the desktop workspace. A compact bar expands on hover to
Dictate, Notes and Ask. During capture the meter provides Stop. Notes and Ask
receive editable text directly, and only an explicit Send submits a question.
Live remains an experimental Mac feature.

### 2026-12-13 — The three capsules are the primary pill

Samar reviewed the current resting bar beside the split control, said the old bar did not
make sense with the three selection pills, and then said of the split, “this will become
main.” The polished Dictate / Refine / Ask capsules are therefore the primary resting and
control surface. This supersedes the earlier instruction that the 120×34 resting pill must
not change, the old-target regression hash, and R6's mount-on-hover presentation.

The capsules stay mounted during opening, listening, waiting and outcomes, including below
cards. The active capsule carries the state ring. Strips remain for target read-back and
transient actions; cards remain for outcomes and failures that require a choice. One-
utterance activation, chevron menus, pointer dragging, landing/recovery, draft/pin and the
keyboard lifecycle keep their existing behavior. The 150 ms enter and 300 ms leave delays
now govern tooltips rather than the existence of the control.

*Reopen only on Samar's word.* Visual acceptance uses the supplied split reference and
real native captures; worker inspection is not independent acceptance.

### 2026-12-12 — Parakeet v3 language narrowing: record-only picker for now

The R13 prerequisite was checked before the languages picker. The 55 recordings under
`.bench/` are English speech (including accented-English corpora); there is no recording
in another supported language with which to measure a short phrase held to the chosen
languages. The required narrowing measurement therefore remains owed and no numerical
result is claimed here.

The installed `onnx-asr` 0.12.0 API documents `language` only for Whisper and Canary,
not Parakeet TDT. Flow's CPU decode calls `recognize(audio, sample_rate=16000)` and its
GPU request supplies response format and word timestamps only; neither runtime exposes
a chosen-language set. The picker consequently records all 25 languages by default and
says "Your answer is saved, but it doesn't narrow detection yet." It must not imply
that language detection is constrained. Revisit this when non-English recordings are
available for the measurement, without weakening R13.

### 2026-12-12 — The redesign's open questions, decided by Claude on Samar's behalf

Samar handed these over ("take the decision for me and record them so if anything need
re-work we can work on it"). Each is numbered so it can be reopened alone. Not yet
built. The drawings are in [design/redesign/](../design/redesign/README.md).

**Rework rule.** Any of R1–R16 is reopened by Samar's word alone, without new
evidence. The change then follows through to the screens that item names, and to its
ticket if one exists.

**R1 · One snapshot.** `GET /api/state` grows into the single snapshot that the pill,
Home and Flow.app read. It holds:
- `health`: ready, listening, working, needs_you or stopped;
- `mode`;
- `mic`: name and level;
- `model`: build, state and progress;
- `agent`: name and state;
- `pill`: shown, pinned and target;
- `draft`;
- `failures`: a list of `{code, sentence, level, fix: {label, action}}`.

It is still polled, as Home polls it today (1 s, or 250 ms while busy). There is no
SSE: polling already works in the threaded server, and nothing measured needs a
push. Codes: `permission_off`, `mic_silent`, `mic_gone`, `secure_input`,
`key_helper_exited`, `core_crashed`, `cli_missing`, `model_missing`,
`not_pasted`, `download_stalled`.

Slice 1 is the tokens and theme alone. Slice 2 is this snapshot with its codes.
*Reopen if* a desk check shows the health light more than a second behind the pill.

**R2 · The Flow.app link** stays the stdin/stdout `@flow-app` line protocol
(`flow/mac_app.py`). Changes:
- A command may end in `#<id>`, and the core answers `ok <id>` or `fail <id> <code>`.
- New lines `health <state>` and `failure <code>` feed the menu-bar light from R1's
  codes.

There is no new channel: Flow.app owns the process and its pipes already work.
*Reopen if* a second client needs to reach the core.

**R3 · The failure ladder (P2).** Four levels:
1. A strip line, for what clears itself: silence during a hold, still starting,
   retrying.
2. A card, for a hold that failed and needs a choice: `not_pasted`, `secure_input`,
   `mic_gone` during a hold, and `cli_missing` when Refine or Ask is used.
3. The health light or tray, plus a Home banner, for a standing state that breaks the
   next hold: `permission_off`, `key_helper_exited`, `mic_gone` at rest,
   `model_missing`, and `core_crashed` after R4's restart has failed.
4. An OS notification, only for a level-3 cause while the pill is hidden or off
   screen. It is sent once per cause, has one fix action, never includes dictated
   text, and is withdrawn when the check passes.

`cli_missing` never turns the health light red. Dictation still works, so Home marks
Refine and Ask as off instead (screen `home/no-agent`). *Reopen if* a failure of any
kind is seen going unnoticed in desk checks.

**R4 · A crash.** The supervisor restarts the core once, silently, if it exits non-zero
after running for at least 30 s. Flow.app is the supervisor on a Mac, and the Windows
launcher gains the same role.
- A second crash within 10 minutes stops it: the health is Stopped, one notification
  is sent, and Home's banner offers "Restart dictation" and "Report the crash…".
- A crash in the first 30 s is never restarted, so a broken start can't loop.

*Reopen if* real crashes cluster just outside either window.

**R5 · Sounds** are off by default on both OSes, with one Settings row to turn them on.
Windows has none today, and the Mac keeps the Windows workflow. The sound files are
made for Flow, not taken from elsewhere. *Reopen if* people with the pill hidden miss
that a hold started.

**R6 · The split, built.**
- Hover opens it after 150 ms, and leaving closes it after 300 ms, so moving between
  capsules never collapses it.
- It is drawn as one window cut to shape. The gaps between capsules are keyed-out
  pixels: `-transparentcolor` on Windows, and the existing cut on a Mac. Hovering
  never crosses windows.
- A click on Refine or Ask takes one utterance. It ends at the same pause that ends a
  hands-free utterance, at a second click, or at Esc, which cancels.
- The drag hint is a second tooltip line, "Drag to move", shown on the first hover
  only.

*Reopen if* 150 ms reads as lag in desk checks.

**R7 · Menu labels and key refusals.**
- The right-click, menu-bar and tray menus say "Hide the pill for an hour". The keys
  keep working, because a paused Flow would look idle, which breaks "a failure is
  never quieter".
- The shortcut recorder refuses:
  - Flow's own keys;
  - the OS's reserved keys;
  - Ctrl+Alt on Windows (AltGr);
  - Ctrl+Option on a Mac (VoiceOver);
  - any key without a modifier.

  It keeps no list of other apps' shortcuts. A recorded key shows Undo, and a clash is
  fixed by recording again.

*Reopen if* clashes with other apps are reported.

**R8 · The Flow window** is built in Tk on both OSes, in the core process like the
pill.
- It adds no dependency (R16), and it floats without taking the focus the way the
  pill already does.
- Answers are drawn with Tk text tags: headings, lists, code and links.
- Each note is a Markdown file in `~/.flow/notes/`, with a sidecar list of its
  versions. Writing a note is an explicit act, so notes are kept whether or not
  History is on.
- Conversations outlive the session only while History is on (2026-09-23).

*Reopen if* Tk can't render answers legibly at 200% zoom.

**R9 · Its key stays Alt/Option+Shift+S**, in the Paste last family. The recorder can
change it. Send and Use as prompt run the same landing checks as a hold: target
app, secure input, and not pasted.

**R10 · There is no separate "Kept" view.** Kept answers are notes, and their version
labels say where each came from (screen `flowwin/8-versions`).

**R11 · Day one.**
- The "not tried yet" tips and the checklist read a local `~/.flow/firstrun.json` of
  steps and counts. It holds no text.
- The model download is called slow after 15 s with no bytes, or when the projected
  time passes 10 minutes. It then offers Keep going, Pause, and a smaller validated
  build if one exists. It resumes where it stopped.

**R12 · Corrections.**
- Applied in #46 and #77. Dictionary saves correction pairs without the
  former 64-entry prompt limit. Plain lines remain intact and inactive.
  [`test_correction_65_survives_restart_and_applies_in_dictate`](../tests/test_home_dictate.py#L81)
  saves pair 65 through Home, reloads the file and checks that Dictate
  applies both an earlier pair and the new pair.
- [Retired decoder measurements](history/recognition.md) preserve the send-word
  experiment, lexicon cost and translation task.
- A fix made by hand is offered back on the pill as "Always write X as Y?" (ask
  first, 2026-08-01).
- Teaching Refine by voice (area 16) is not in this redesign.

**R13 · Languages.** #79 supersedes the proposed checklist. English only
downloads automatically. Multilingual detects all 25 supported languages
including English. See [build qualification](english-qualification.md).

**R14 · Records.** `firstrun.json` (R11) holds:
- step outcomes and times;
- the OS and Flow versions;
- the mic's name;
- the model build.

"Copy a setup report" adds the permission states, the key helper's state, the model's
load time and the last 20 failure codes with their times. It never holds dictated text
or History, and home paths are shown as `~`. A preview dialog shows the full text
before Copy.

**R15 · "Flow isn't in the list"** gets the help panel as drawn, not a native drag-in
window. Signed distribution stays out of scope. The first run says "open Flow", which
holds either way. *Reopen if* the first-run records show people leaving at the
permissions step.

**R16 · Scope.**
- In:
  - keeping dictation out of clipboard history. It is small, private by default, and
    gets one Privacy line.
  - the not-pasted card, for the cases the OS can tell (no focused editable field).
- Out:
  - Snippets;
  - an Insights page (the numbers stay on Today);
  - keeping audio for a retry (the cards use only the last utterance, still in memory);
  - Refine on text Flow didn't paste (2026-09-23 stands);
  - "Write like me";
  - a quiet-speech line before a measurement backs it.

### 2026-12-12 — The redesign: light Home, one token source, and the split as capsules

Decided by Samar at the design gates of 11–12 December, as answers to the questions
put to Samar. Not yet built. The drawings, the design system and the builders that
generate them are in [design/redesign/](../design/redesign/README.md).

**What.**
- **Home goes light** (C1). This supersedes, for Flow Home only, 2026-11-22's line that
  Home is to be left alone. The resting pill stays bound by `design/compact/README.md`.
- **The pill stays dark in every theme** (C2). Rest is `gen.py` exactly, and its cards,
  strip and menus are dark as parts of it. Home and the Flow window are light by
  default, with dark as a remap of the same roles. The menu-bar icon and the tray
  follow the OS.
- **Per-style keys** (C3). Each style can carry a key, unbound by default and recorded
  by pressing (suggested family: Alt/Option+Shift+letter). It is a one-off Refine as
  that style, which changes nothing that lasts. It is shown on the style, in Settings ›
  Shortcuts, in the Refine menu, and on the strip after it lands.
- **The white mode is called Dictate** (C5) everywhere, never Type.
- **Both language rules hold** (C6). "Which languages do you speak?" is always asked.
  The Parakeet build selector shows only when two or more builds are validated
  (2026-12-10).
- **1.4 px stroke everywhere** (C7). This supersedes 2026-09-04's 1.5:
  `flow/glyphs.py` `STROKE` becomes 1.4, and the pill is re-photographed at 100% and
  300%.
- **The needs-you ring is orange** `#F68C36` (C8), with dimmed meter `#4D3324`. It was
  amber `#E8A33D`, which sat too close to Refine's gold. `gen.py`'s `RECOVER` follows.
  Rest doesn't change.
- **Eight additions go in:**
  - What Flow heard: the heard, fixed and landed layers, with unsure words underlined
    from Parakeet's word scores (`flow/clean.py`).
  - The failure ladder.
  - Refine shows its changes, with My words back.
  - Test the whole chain.
  - A privacy receipt: what left this Mac today.
  - Your accent in numbers.
  - The pill names its target during a hold, which settles `docs/one-surface.md`'s
    open question.
  - Flow in this app.
- **One design system** (`design/redesign/system/`). `tokens.py` is the single palette
  source for Home's CSS, the Tk pill's constants and `gen.py`.
  - Ramps are derived in OKLCH from the pill's anchors.
  - Type is IBM Plex (bundled): six sizes (12, 14, 16, 20, 28, 40) and a 34em measure.
    Mono is for code and keys only.
  - Flow's own 55 icons, at 1.4 px.
  - The meaning colours are kept, and the ring keeps at most five meanings
    (2026-09-04).
- **Home's rail** is Today, History, Notes, Dictate, Refine, Ask, the status card, then
  Settings.
  - Corrections and Voice live in Dictate, Styles in Refine, and Conversations and
    Lenses in Ask.
  - Speech model moves into Settings.
  - This narrows 2026-12-11's "Corrections lives in the Dictate group" to inside the
    Dictate page.
- **The split is separate capsules** (refines 2026-12-11). On hover the pill becomes
  one icon-only capsule per mode, each in the pill's own shell.
  - Refine's and Ask's chevrons sit inside their capsule as a second hit area.
  - The name shows in a rounded tooltip above.
  - In the capsules, Dictate is a mic, Refine a pen and Ask a speech bubble (Flow's
    glyphs). Rest and the talking states keep the mic in the mode's tint.
- **The first run gets a style step** after Languages: one sentence, shown as each
  style would write it. That makes 8 steps.
- **A mouse side or middle button, or a headset's call button, can be the Dictate or Ask
  hold.** The left and right buttons are refused, as is any button already in use.
- **No Mac "dash".** The small window seen under the pill on a Mac is not a rest form.
  Find it and remove it.

**Why.** Samar reviewed each screen as a photograph against the bar "would this be
chosen on looks and on use". The design reasons and the review rounds are in each
area's `notes.md`.

**Reopen if** Samar says so for any item, or a photograph of the built UI can't match its
drawing on Tk/GDI+ or on a Mac (the limits are listed in
`design/redesign/system/README.md`).

### 2026-12-11 — Corrections only, languages you speak, and Hindi said plainly

Decided by Samar in the same design review as the two entries below.
This records the proposal at the time. See R12 and R13 above for the
implemented scope and [retired behavior](history/recognition.md) for context.

**Corrections only.** Parakeet ignores hotwords (`flow/parakeet.py`: "`hotwords` is
accepted and ignored"), so on Parakeet a word added on its own changes nothing Flow
hears. Only "when Flow writes X, write Y" pairs work. So:
- Flow Home's dictionary becomes **Corrections**, with pairs only, on a page of its own in
  the Dictate group. "Words to listen for" (`flow/home/static/app.js`) goes.
- A plain word already in `lexicon.txt` stays in the file, and a Whisper model still uses
  it as a bias until Whisper retires (2026-12-10). On Parakeet it is offered back as a
  pair the first time Flow is seen writing it wrong and the person fixing it, with the
  same ask-first rule as learned pairs (2026-08-01, "Inferred pairs: never silent").
- Names from the workspace are offered the same way, only once Flow has seen them
  misheard, never as a list up front.

P4 in `docs/product.md` now says the vocabulary is reached through corrections on
Parakeet, until a way to steer Parakeet is measured.

**Languages you speak.** Since 2026-12-09 the first run selects Parakeet v3, which hears
25 European languages and lands the one spoken. The first run and Settings will ask
"Which languages do you speak?", with all 25 chosen by default. The answer is meant to
narrow detection, so a short English phrase stays English. Neither runtime is given a
language today (`flow/parakeet.py`), so whether Parakeet v3 can be held to chosen
languages is measured before the picker is built; if it cannot, the picker only records
the answer and says so. `README.md`, `pyproject.toml`'s description and
`docs/product.md`'s non-goal are rewritten to say what Flow hears and writes.

**Hindi said plainly.** Hindi is not one of the 25. Today Whisper's GPU models (`large-v3`
and `small`) write Hindi and Hinglish as English (`flow/asr.py`, `TASK = "translate"`).
That path retires with the one-recognizer plan (2026-12-10), and Flow does not keep
Whisper for it. From then on the languages picker and the Models page say: Hindi and
Hinglish speech is not supported; English with an Indian accent is, and is measured on
the accent benchmark.

**Why.** Samar, choosing among options: say what the engine does now, rather than offer
a list Parakeet ignores; let the speaker say which languages they use; and tell Hindi
speakers the truth rather than leave them to find out.

**Reopen if** a way to steer Parakeet with plain words measures better than corrections
alone, a short phrase is still landed in the wrong language with the languages narrowed,
or a Parakeet build that hears Hindi qualifies on the accent benchmark.

### 2026-12-11 — The Flow window: Scratchpad notes and Ask conversations beside the work

Decided by Samar in the same design review as the entry below. Not yet built.

**What.**
- **One small window** floats beside the app it was opened from, on Windows and on a Mac.
  It never takes the focus until it is clicked, and it minimises to its tab strip. Each
  tab is either a **Scratchpad note** or an **Ask conversation**.
- **A note** is writing before it lands. You dictate and type into it freely, rewrite it
  in a style, and **Send** it back to the app it came from. Send is a landing like any
  other: the same checks before the paste, safe into a terminal, and no Enter. Each
  version says who made it (dictated, typed, or rewritten by a style), and any version
  can be restored. A note has an **Ask drawer** for questions about it, and an answer can
  be added straight into the note. A note is not a **Piece**: a Piece is still the text
  one Refine builds over several holds.
- **A conversation** is Ask kept going. **Every Ask lands in a conversation**: after the
  Ask hold ends, the window comes up beside the work with the question and the answer
  arriving, and the next Ask hold replies in the same conversation. New conversation
  starts fresh. The composer takes voice (a mic button) and typing, offers suggested
  questions, and lists lenses on `/`. Each answer shows the workspace files it drew on,
  and offers Use as prompt (paste into the app you came from), To a note, Keep, Read
  aloud, and Again as another lens.
- **Ways in:** the Ask keys and the pill's Ask button for a conversation; a shortcut for
  Scratchpad (Alt+Shift+S on Windows, Option+Shift+S on a Mac, proposed beside Paste last
  and Rewrite; not yet checked against other apps); Scratchpad and Conversations in Flow
  Home, which open their items back in this window; and **Expand** on the held-draft
  card, which moves that draft into a note still aimed at the same app.
- **Kept:** notes as plain files on the machine until deleted. Conversations with
  History, if History is kept.
- **The held draft stays** for quick drafts in one app.

**What it reverses or departs from.**
- Ask's answer no longer lands on the pill's answer card (2026-11-22, "an answer is a
  card that stays"; streamed there since 2026-12-04). It lands in a conversation in this
  window. Conversations in Flow Home becomes a list that opens them here, rather than
  the place the conversation happens.
- 2026-11-22 also removed a window that "rose over the work while you were still
  talking". This window comes up only after the hold ends, and beside the work rather
  than over where people type.
- The design review first proposed growing the held-draft card (2026-12-04, Companions)
  instead of adding a window, so that words keep landing where the person was. Samar
  chose the window. Send and Use as prompt, which go back to the app the window was
  opened from, are what keep words landing there.
- History is kept only when chosen (2026-09-23). Scratchpad notes are deliberate writing
  and are kept whatever History says, until deleted from the Scratchpad page.
- `GLOSSARY.md` defines Ask's answer as appearing on "Flow's answer card" and lists
  "chat" as a word to avoid. The definition is to follow this entry once it is built;
  "conversation" is used here for that reason.

**Why.** Samar: a prompt spoken over several breaths needs a place to be written, one
key away and beside the work. Ask should be a conversation you can keep going there, as
a chat sits beside a note, rather than one answer on a card or a page inside Flow Home.

**Reopen if** notes pile up unsent, which would say the held draft covers the real use;
Send or Use as prompt lands somewhere other than the app the window was opened from; or
the window coming up for every Ask is felt as taking over the screen.

### 2026-12-11 — The pill splits by mode, a tap starts and never switches, and a Mac shows it

Decided by Samar while reviewing a design vision for Flow's surfaces. Not yet built.

**What.**
- **Pointing at the pill splits it into one button per mode**: Type, Refine and Ask, each
  in its own hue. At rest the pill stays wordless.
- **A click on a mode button starts that mode once.** On Type it starts hands-free
  dictation, as a tap of the chord does. On Refine or Ask it listens for one utterance,
  as a hold would, ended by a pause or the stop mark; hands-free stays dictation only
  (2026-11-24, item 7). A stop mark keeps what was heard and × drops it. The mode the
  chord uses does not change. A job waiting for an answer still takes a click first.
- **A tap or click on the pill never changes anything that lasts.** Lasting choices are
  made only in menus, named as choices: a small menu beside Refine (its style, and "Hold
  a draft for *app*") and one beside Ask (its lens, workspace and open agent session).
  These are the choices the right-click menu already holds, moved beside the mode they
  belong to, so the pill grows no new setting (2026-09-22). The per-app draft switch
  (`Profile.landing`) leaves the tap. The pill shows a draft mark in an app that holds
  drafts.
- **On a Mac the resting pill is on screen by default**, at the bottom of the screen and
  draggable across displays, as on Windows. The menu-bar icon keeps its job as status.
  A choice in Flow Home's Settings, "Show the pill at all times", sets the default; the
  menu-bar menu's Show/Hide the pill still works on top of it.

**What it reverses.** Two accepted entries, in part:
- 2026-12-08, "Under Flow.app the menu-bar icon is the pill": its default (pill off
  screen) is reversed, and the icon stays as status. This is Samar's call on a new
  reason, not that entry's reopen bar (missing the pill's hold-to-talk) being met.
- 2026-12-04, Companions: "one tap apart" for drafts. Drafts stay per app; the tap no
  longer switches them.

It extends 2026-11-22, which took mode cycling off the tap because a stray click
silently changed where the next words went. The same reasoning now covers the draft
switch, which a stray tap also changed and saved.

**Why.** Samar: the pill should separate each function clearly, the way a bar with one
button per job does, rather than show none of its gestures. A pill that is off screen
cannot show them, so a Mac needs it on screen to have them at all.

**Reopen if** the resting pill on a Mac is seen to take focus or cover the app's own
controls in a desk check, or a click on a mode button starts listening when it was meant
as a drag.

### 2026-12-11 — A Mac hold closes the microphone it opened

On the signed M5 Pro build, a sentence played between holds landed in the editor
during a subsequent digital-silence hold. The 3.86-second hold received 315 audio
blocks, including 256 retained while the microphone lingered. This meets the
2026-11-23 condition for giving up linger. A Mac release now closes the stream and
the next press pays the device-open cost. A hold over an already armed microphone
leaves capture active. Windows retains its existing stream-reuse policy.

### 2026-12-10 — One speech recognizer for Dictate, Refine, and Ask

We chose Parakeet for local Dictate, Refine and Ask so people could choose
language coverage without configuring a recognition engine or hardware.
Live remained independent.

The [original migration](https://github.com/samartomar/flow/issues/42)
defaulted to multilingual TDT v3. Flow offered a build selector when at
least two builds qualified on the device. It kept the working recognizer
available during downloads and switched builds between utterances.
Retiring the previous recognition paths depended on
[platform checks](https://github.com/samartomar/flow/issues/43).

At the time, adopting English v2 required paired runs on the same hardware
against the pre-migration baseline. We wanted a repeatable improvement in
word errors per 100 words or time from key release to text insertion, with
the other measure holding steady. Decoder timing alone could not establish
how long a user waited for text.

The [December 17 decision](#2026-12-17--english-first-for-local-recognition-79-81)
superseded the default, migration plan and qualification criteria. New
profiles use English TDT v2. People can select multilingual TDT v3 in
Settings. Flow selects a compatible build for the chosen language mode.

### 2026-12-09 — First-run speech recognition selects Parakeet v3

The [migration spec](https://github.com/samartomar/flow/issues/42) supersedes the
2026-10-05 first-run policy where a Parakeet runtime is available. Flow provisions one
multilingual build for the selected backend. It keeps an existing recognizer available
through download and loads the selected build before committing the preference.

Only choices qualified on that hardware path appear in Models. The
[cutover checklist](https://github.com/samartomar/flow/issues/43) tracks when the old
paths can be retired. [Windows](https://github.com/samartomar/flow/issues/41) and
[Metal](https://github.com/samartomar/flow/issues/39) comparisons govern official
GGUF adoption independently.

### 2026-12-09 — The Mac pill is Tk's window made a panel, not a rewrite

Slice 5 of Mac parity asked for an NSPanel that never takes focus, on every display, with
the workspace box cut to shape. A Swift pill would have meant a second copy of the pill's
drawing and its states, which share one implementation with Windows today. So the Tk
window is changed instead. Tk 9.0.4 always builds a `TKWindow`: its `MacWindowStyle`
accepts `nonActivating` and changes nothing (measured on the M5 Pro). The window is told
directly with `_setPreventsActivation:`, which is the switch an NSPanel's
non-activating style sets. It also joins every Space and sits beside full-screen apps.
That selector is private AppKit. It is used only when the window answers to it, and it is
re-asserted on every re-cut. `FLOW_MAC_NO_PANEL=1` turns it off.

Without the panel the pill still works: the helper remembers the app in front and
pastes there. Displays come from `NSScreen` (`frame` and `visibleFrame`), the same two
rectangles as Windows' `GetMonitorInfoW`, so a drag crosses displays.

**Reopen if** a macOS release stops answering to the selector, or a click on the pill is
seen to bring Python forward in a desk check.

### 2026-12-09 — Mac parity, planned: the Windows workflow on native macOS pieces

Settled with Samar in one design session (27 questions). The plan is the "Next" section
of [mac-parity.md](mac-parity.md): six slices, one branch and one pull request each.

**The rule, sharpened.** "The Mac keeps the Windows workflow exactly; it may add, never
remap or drop" (2026-12-08) now also says *how*: the same keys and behaviour, built from
macOS's own pieces (NSPasteboard, Carbon hot keys, WKWebView, NSPanel, ScreenCaptureKit),
not from Windows habits copied through shell tools. A Mac habit that would *replace* a
Windows key (⌘-based shortcuts) is a remap and is out; one that adds (⌘Q also quits) is in.

**Shared code may change.** `mac-app-plan.md` kept every Mac step in Mac-only files.
The paste run, the Shortcuts rows and the first-run steps live in code both platforms
run (`session.py`, `ui_compact.py`, `home/static/app.js`), and a Mac copy of them would
drift. So shared code may change when Windows behaves exactly as before and its tests
stay green. *Reopen if* a Mac change ever alters a Windows behaviour.

**Shortcuts are Carbon hot keys, not an active event tap.** Windows' `RegisterHotKey`
takes its key so no other app sees it. On a Mac the same thing is Carbon's
`RegisterEventHotKey`: it takes the key, needs no permission, and leaves the helper's
event tap listen-only, as its privacy line promises. The alternative, an active tap
swallowing exact combos, makes the helper a keyboard filter for every key on the
machine, which is a larger claim for the same result. Carbon is old, and that is the
surprise this entry exists for: it is still the API macOS apps use for this, and nothing
newer takes a key system-wide. The letters are Windows', with Alt→Option and Win→Cmd
(`keys_mac`'s one vocabulary), so Option+Shift+Z and Option+Shift+X stop typing ¸ and ˛
while Flow holds them. *Reopen if* a macOS release stops delivering Carbon hot keys.

**The one drop: VoiceOver.** Control+Option is VoiceOver's modifier, and ⌃⌥Space its
main command. While VoiceOver runs, Flow gives up its ctrl+opt shortcuts and Home says
why; it takes them back when VoiceOver stops. Paste last and Rewrite (opt+shift) stay.
This is the only place the Mac drops a Windows behaviour, and it drops it so as not to
take a screen-reader user's keys.

### 2026-12-09 — What the review of `mac/parity` changed before merging

Both review axes (standards, spec) read the branch against `main`. Fixed:

- **Pin to <app> names what it pins.** The menu named the front app as Flow.app saw it
  and the core pinned its own `paste_target`; the core now reports `target <app>` and the
  menu shows that.
- **A rebuild never re-asks for a permission the person switched off.** Flow.app keeps
  which were on (`granted`) and, on a new build, clears only those it lost.
- **The menu-bar link cannot stop for good:** `Link.poll` re-schedules in a `finally`.
- **`windows_mac`:** bring-forward gives up after 0.3 s as on Windows (it waited at least
  0.5 s whatever was asked); `classify` cannot raise into the frame loop; Accessibility
  questions have a 0.25 s ceiling, so a hung app cannot stall the frame for AX's six
  seconds; the app-name cache is bounded; one leak on an error path is closed.
- The setup no longer says Fn talks; CI compiles `native/flow_app.swift`; architecture,
  development, the Mac plan, the parity list, README and the guide match the code.

**Left as they are:** the signing keychain's password sits in `~/.flow/signing` (0600):
it guards a local signing key that only this Mac uses, and a login-keychain item would
prompt. Small types for window rows and app names, and the private `CompactPill` methods
`mac_app.Link` calls, are judgement calls left for a later tidy.

### 2026-12-09 — The Mac leaves Lite

**What.** On a Mac that pastes, the compact pill runs the full path (`surface_lite` in
`flow/__main__.py`): the pin, the tap's per-app landing, the draft and live-voice menu
rows, History's "went to", Refine's sense of the destination. `flow/windows_mac.py`
answers what `inject.py` answers on Windows, with the window server's window numbers for
HWNDs: the front window, whether one is alive, its owner, its title and bringing it
forward (titles and raising through Accessibility, which Flow.app holds). A paste aimed
at a window goes to that window's app (`inject_mac._aimed_at`), which a pin needs.
Flow.app's menu gains Pin to <app you are in> / Unpin <app>, and the icon wears a pin
while one holds and Flow is quiet.

**Why.** Samar: "Mac lite mode was created earlier when we did not have Mac to test it".
Lite meant "no paste, no windows"; a Mac has had both since `flow_keys` and Flow.app.

**Kept Lite:** `--lite`, `--no-paste`, the shipped (non-compact) design on a Mac, the
session's note, and Home's key rows. The Windows hotkey module is still Windows-only.

**First real use (2026-12-09):** the pinned window came forward and nothing was pasted (`landed` `not_pasted`, `no_switch`). The wait for the switch asked `NSWorkspace`, whose answer only moves when Tk's run loop runs, and the wait was on that loop. `windows_mac._front_pid` now asks Accessibility's focused application, live.
After the fix, a pinned dictation from another app logged `landed` `pasted`, 15 words, `pinned: true`, and Samar confirmed it pasted and went back.

**Reopen if** the pin pastes into the wrong window of a pinned app (the AX frame match
missed), or bring-forward is refused on a newer macOS.

### 2026-12-08 — Flow.app keeps its permissions across a rebuild

**What.** `scripts/build_mac_app.py` signs Flow.app with a certificate it makes once on
this Mac (`~/.flow/signing/`, a keychain of its own, nothing added to the login keychain,
no password prompt), not ad-hoc. And Flow.app, on a new build that lacks a permission,
clears Flow's own entry for it with `tccutil reset` and runs its setup again.

**Why.** Samar: "we are going down the path where a non tech person will not know". An
ad-hoc signature is known to macOS by its code hash, so the rebuild for the menu-bar
icon left the old Input Monitoring switch on, doing nothing, and the fix was removing
Flow with − and adding it back with +. Measured the same day: `codesign` signs with an
untrusted self-made certificate and its requirement is `certificate leaf = H"…"`, the
same for every build; `tccutil reset <service> dev.samartomar.flow` needs no password.

**Still the person's:** switching Flow on for Input Monitoring and Accessibility, once,
as for any Mac app. Shipping to other Macs wants an Apple Developer ID and notarisation
for the same reason, and so Gatekeeper opens it without a warning.

**Reopen if** a rebuild signed with Flow's certificate ever comes up without its grants.

### 2026-12-08 — Under Flow.app the menu-bar icon is the pill

**What.** Flow.app's menu-bar icon shows what the pill's colour says on Windows: a
microphone while the mic is open (`Session.capturing`), a speaker while a reply plays
(`Session.talking`, which wins), a waveform otherwise. The core reports it as
`@flow-app state idle|listening|speaking`. The pill stays off screen under Flow.app
(`CompactPill.menu_bar`) and comes up only while a panel is open (a Refine draft, an
Ask answer, a held draft) or after the menu's Show the pill, which stays until Hide the
pill (`@flow-app pill 0|1`, `hide-pill`). Opening Flow again opens Home, not the pill.

**Why.** Samar, after seeing macOS's own microphone light in the menu bar: on a Mac
the mic and the speaker belong in the menu bar, the Flow menu is already there, so the
Mac does not need the pill on screen. Talking is the chord (Control+Command), or Fn
for a profile that chooses it. The pill's gestures are unchanged and one click away
(Show the pill); a terminal `uv run flow` and Windows are untouched.

**Reopen if** a panel opening from the hidden pill takes the front from the app the
words were for, or someone misses the pill's hold-to-talk often enough to want it shown
by default.

### 2026-12-08 — Fn is not a talk key by default after all

**What.** Fn no longer talks beside Control+Command. It is still a talk key for a profile
that chooses it (`chord: fn`), and Flow.app's menu offers the "Press fn key to: Do
Nothing" tip only then.

**Why.** Samar, once Flow.app worked: "why do we need the function key here?" The Mac
keeps the Windows workflow, and Control+Command is Control+Win; that is what the first
real hands-free dictations through Flow.app used (18:47, pasted 20 and 43 words). A
default Fn costs a macOS keyboard setting to keep the emoji picker away. This reverses
the same day's "Fn talks on a Mac" entry below in its default, not its code.

### 2026-12-08 — Cutting the Mac pill to shape is what stopped a held pill

**What.** Phase 0 of `docs/mac-app-plan.md`. `FLOW_MAC_NO_SHAPE=1` (read only on darwin)
skips `ui.mac_shape`, and every left press and release on the Mac pill now writes a
`pill` row to `~/.flow/diag.jsonl` (`effect`, `shaped`, and `ms`/`talking` on release).

**Measured** on the M5 Pro, macOS 27.2.1, Tk 9.0.4, with a trackpad click (tap to click
off), both runs from Terminal:

| Run | Started | `pill` rows | `listening` rows |
|---|---|---|---|
| Shaping off | 15:23:54 | press 15:24:01.66, release after 6,726 ms, `talking: true` | 3 |
| Shaping on (today's pill) | 15:24:41 | none | none |

The right-click menu opened in both runs. So the cut window (non-opaque, clear
background, `CALayer` mask) is what keeps a left press from Tk, and the press itself and
the code under it are sound. Why AppKit routes a right press and not a left one to the
cut window is still unexplained.

**Also seen, not yet looked into:** listening began 1.24 s after the press, where
`PILL_HOLD_SEC` is 0.30 s; the hold split into three listening stretches; and its `hold`
row says `silence` (peak −46.8 dB against a −53.9 dB gate) although three finals were
decoded. Quitting from the right-click menu prints a `TclError` traceback from `_on_menu`.

**Fixed the same day** by telling the cut window outright that it takes mouse events
(`setIgnoresMouseEvents:NO` in `ui.mac_shape`). Two real holds on the shaped pill at
16:49 logged a `pill` press each, went to `listening` 0.79 s and 0.36 s after the press,
and heard 4 and 16 words (`hold` `ok: true`, `reason: words`). Both then logged
`landed` `not_pasted` / `clipboard`: the paste needs Accessibility, which is Flow.app's
job (Phase 1 and 2).

**Reopen if** a pill cut to shape stops logging `pill` presses on a Mac.

### 2026-12-08 — Fn talks on a Mac, beside Control+Command

**What.** On a Mac, holding Fn (Globe) on its own talks and a tap starts hands-free, the
same gestures as the chord, which stays. The key helper reports Fn by name (`d fn` /
`u fn`) instead of as an anonymous key; `fn` is a chord of one in profile.json and never
joins a chord. The startup line names the one setting that keeps the key Flow's alone:
Keyboard > "Press fn key to" > Do Nothing.

**Why.** Holding the pill could not start a recording on the first Mac it met: with
tap-to-click, a finger resting on the trackpad holds no button, and a trace of a real
session (2026-12-08) logged every short tap elsewhere and not one press on the pill. The
Mac dictation apps read for this do not ask for an on-screen hold at all: FreeFlow ships
"hold Fn to talk, Command-Fn to toggle" and tells people to set Fn to Do Nothing rather
than fighting the emoji picker in code; FluidVoice starts from a key (Right Option) and
its overlay never starts a recording. Fn is one key, so it is the easiest hold on a
laptop, and it needs only Input Monitoring because Flow's tap is listen-only.

**What it reverses.** The 2026-12-06 entry refused Fn as "macOS's own dictation key".
That conflict is real and is now handed to the person, as FreeFlow does, instead of
avoided by leaving the easiest key unused.

**Reopen if** a Mac with "Press fn key to" left on its default shows the emoji picker or
starts Apple dictation on a Flow hold often enough that people stop using it.

### 2026-12-06 — The Mac gets the full set: Parakeet on Metal, a Control+Command chord, `say`

The first day on a real Mac (Apple M5 Pro, 20-core GPU, 48 GB, macOS 27.2.1), and the
`docs/mac-plan.md` phases it could close without a person at the keyboard. Measured on
the same 300 EdAcc clips as the 2026-10-05 entry:

| Engine on the Mac | Errors per 100 words | Real-time factor |
|---|---|---|
| Parakeet GPU, parakeet.cpp v0.6.1 Metal, q8_0 | **14.5** | **0.010** (p50 53 ms a clip) |
| Whisper `small.en`, CPU int8 | 19.3 | 0.187 (p50 1.04 s) |
| Whisper `large-v3`, CPU int8 | — | 4.8–6.5 s an utterance: unusable |

Silence and noise: 0 of 8 invented. Word confidence p1/p5/p50 0.53/0.68/0.89, CUDA's
0.52/0.68/0.89, so the 0.45 gate holds unchanged.

- **Mac `auto` is Parakeet's GPU build via Metal** (`parakeet.gpu_backend` answers
  `metal` on Apple silicon). This is the plan's decision rule applied, not a new one: the
  most accurate engine that holds the latency budget. First run is the PC's policy:
  Whisper at once, the Metal build fetched in the background. An Intel Mac has no
  backend and keeps Whisper. Apple's recogniser is skipped by `auto` until Speech
  Recognition has been answered, so `auto` never raises that dialog.
- **The chord is Control+Command, Ask adds Option.** Profile names are shared (`win` is
  Command, `alt` is Option), so a profile moves between machines. Control+Command alone
  does nothing in macOS, and a third key ends the hold as ctrl+win+d does on Windows.
  Control+Option is VoiceOver's; Fn/Globe is macOS's own dictation key and is refused.
  The source is a listen-only `CGEventTap` in `native/flow_keys.swift`, which also posts
  the Cmd-V into the app that was in front before Flow, so a click on the pill no longer
  costs the paste.
- **Replies speak through `/usr/bin/say`**, the Mac's default where SAPI is Windows'.
  About 0.6 s to first audio; one process a reply, since keeping one warm saved 0.15 s.
- **No menu-bar icon yet**: only a native process can own an `NSStatusItem`. The pill's
  menu gains Open Flow and Quit Flow, and the Dock icon brings the pill back.

**Reopen:** a Speech Recognition grant and an EdAcc run of Apple's recogniser (never
measured), and the desk checks in NEEDS_YOU (permissions, focus after a pill click,
release-to-paste latency).
### 2026-12-04 — Companions: Refine and Ask rebuilt around the agents you already run

The owner explored the redesign over a day and decided it piece by piece. **Modes stay**
(Type, Refine, Ask). **Type is the courier** and never changes your words; **Refine and Ask
are companions**. Words land at once or wait as a draft you talk to, remembered per
window, one tap apart. Ask talks to your **real agent session** when one is open for the
project, and starts a side chat otherwise. **Every agent CLI is reached over the Agent
Client Protocol (ACP)**. Voice is **local by default**; a **live voice** is an opt-in, with
codex's realtime voice as the voice only and the chosen agent doing the work. The
behaviour was clicked through as a throwaway prototype and accepted (local branch
`prototype/companions`).

Why ACP and not one entry per CLI: `refine.py`'s `CANDIDATES` was a hand-kept adapter
table, and a model name meant for claude reaching codex is what that table produces. ACP
is the same pattern kept by the vendors. Measured on 2026-12-04 on this machine's six
agents (claude via `@agentclientprotocol/claude-agent-acp` 0.114.0, codex via
`@agentclientprotocol/codex-acp` 2.13.0, kiro-cli 3.1.0, Copilot 1.0.105, opencode 2.4.2,
Kimi Code 2.7.3): all six answered, took pictures, listed and reopened sessions, and
stopped within 0.03 s of a cancel. Each describes its settings as `configOptions` by
category - `model`, `thought_level`, `mode` - so Flow sets them by category, never by a
vendor's name.

The first slice, `flow/acp.py`, is a standard-library ACP client (R16: the official SDK
needs pydantic; JSON-RPC over stdio needs nothing). Rules it keeps:
1. **Read-only.** Each session is put in the agent's read-only or plan mode before it is
   asked anything, and a permission request is declined. claude's session started in
   `auto`, which acts without asking; an agent that refuses read-only is not asked.
2. **A clean profile.** claude is started without the user's settings and hooks: 0.7 s to
   open a session instead of 4.0 s, and no hook notice in the answer.
3. **A fallback that costs one attempt.** No adapter, an adapter that will not start, or
   one that dies hands the call to the one-shot CLI; a timeout or a cancel does not.
4. **Effort as asked.** Kimi started at `max` thinking; codex lists effort inside model ids.

**Off by default for now.** Whole answers were no faster than one process per call:
claude 2.9-5.1 s against 3.3 s, codex 6.2-7.7 s against 4.9 s (codex spends 5.3 s before
its first word in agent mode, and dropping its MCP servers saved only 0.5 s). What ACP
does buy - claude's first words in 1.5-2.6 s, an instant stop, sessions - only shows once
Ask displays an answer as it arrives, which is the next slice; `Profile.acp` turns it on.
Reopen bar for the default: a release where Ask streams, and a measurement that ACP's
whole-answer time is within a second of the one-shot for the CLI asked first.

**Ask now streams (same day), and the default stays off.** Over ACP the session turns
each piece of the answer into a `reply_partial` event tied to the question that asked
for it, and the compact pill's answer card opens on the first words and grows; the
finished, cleaned answer still arrives as `reply`. A question that is dropped - a new
conversation, or quitting - raises its own stop, and the agent stops within a frame.
Measured through Flow's own `ask` on three ordinary questions each:

| | One process per call, whole answer | ACP, first words | ACP, turn ended |
|---|---|---|---|
| claude | 4.2-5.1 s | 3.2-3.9 s | 5.9-9.1 s |
| codex | 5.2-6.4 s | 6.2-6.7 s | 8.3-12.8 s |

For claude the whole text was on screen at the same moment as the one-shot's (4.66 s
against 4.7 s on the same question, 379 characters against 369); the later "turn ended"
is the adapter closing the turn 1.5 s after its last word, so on the card claude starts
1.2 s sooner and finishes no later. codex is slower on both counts, and codex is the CLI
asked first unless it has been failing. The bar above is not met for it, so `Profile.acp`
stays off; what ACP is kept for regardless is what the next slices need - reaching a
session that is already open, and handing work off.

**Ask reaches the session already open for the project (same day), with ACP on.**
`flow/sessions.py` asks `claude agents --json --all` (0.3 s) which sessions are open -
terminals as `idle`/`busy`, background agents as `working`/`blocked` - and picks the one
started in the workspace folder: an idle one over a busy one, a terminal over a
background job, the latest after that. The question is asked of a copy of it over ACP
(`session/load`, with its history), and the note says so as it leaves: "asking your
claude session "flow-8c" from the terminal - a copy of it, so the terminal will not show
this". **A busy session is waited for**, said aloud, and a side chat answers if it is
still working when Ask's wait runs out: a copy asked mid-turn could split the
conversation, and the prototype's "wait, side chat or copy anyway" buttons are their own
slice. A session that cannot be reached hands over to a side chat out loud, never
silently - a one-shot that knows none of the session's history is not the same answer.
Measured live: a claude session opened in a terminal and told a codeword was found idle,
and Flow's Ask answered "TANGERINE" from it, first words at 6.4 s and whole at 8.9 s
(reopening a real session's history costs a few seconds over a fresh one). Only claude
reports whether its sessions are open; codex (reached live with `codex queue`) and
opencode follow when Flow can tell an open session from a saved one.

**A held draft, per app (same day).** `Profile.landing` names apps that hold a draft; an
app not named pastes at once, as before, so nothing changes until somebody chooses. In
one that holds: a release pastes nothing and shows the draft on the card; later holds
add to it or change it through the draft router that was already there (append, local,
semantic); Refine without the panel flow rewrites the whole draft back into the draft;
and Send - the card, the `send` key, "boom" - pastes it as it stands into the window it
was meant for, or keeps it for Paste last if you have moved. Enter stays with "enter
boom", the rule that no button presses it. The switch is a menu row, "Hold a draft for
*app*", and on the compact pill without the panel flow the tap, which said what the
keys were (2026-11-22) and now switches the app: the first-run notice and the menu still
say what the keys are. **Driven in the real app**, which found what the tests did not:
the owner's profile has the panel flow on, and the first cut held drafts only without
it. With that fixed: two holds into an app that holds drafts pasted nothing and grew the
draft, "scratch that" took the second back, and the send key pasted the draft once.

**Hand-off jobs: "go do it", plan then ask (same day).** The owner chose what a handed-off
agent may do: work read-only, stop with a plan, and change files only after it is
approved. Measured first, on four agents handed "add a line to README.md" in their
read-only mode: claude and Kimi show the plan as a permission request to leave plan mode
(refusing it ends claude's turn with no text; Kimi re-plans in a loop and also asks its
own questions as permission requests), while codex and opencode answer with the plan and
stop. So Flow holds a permission request open until the person answers it, and treats a
plan that ends a turn the same way. Going ahead moves the agent to the mode that edits
but still asks (`acp._EDITS`: claude `acceptEdits`, codex `workspace-write`, opencode
`build`, Kimi `default`); every agent made the edit and nothing else, and no file
changed before approval on any of them. Options that would stop the agent asking
(bypass, auto, yolo, full access) are never offered. A job has its own agent process,
apart from the warm one Ask shares, and always runs over ACP, whatever `Profile.acp`
says: a one-shot call cannot wait for an answer and carry on. "go do it", "go ahead and
do it", "go fix it" and "hand it off" are whole-utterance only; 0 of the 580 EdAcc
utterances fire it, but none contain the phrases, so the adversarial set carries the
sentences that would. The pill: an amber ring while a job needs you, the card with Go
ahead and Not this (it does not come up while you are talking; a tap brings it), and a
blue dot while one works. Not yet: answering by voice, a list of past jobs, and showing
a result that arrives after a job's turn has ended.

**A busy session: wait, side chat, or copy anyway (same day).** A question for a busy
session still waits on its own (the safe default: a copy asked mid-turn misses what the
terminal is doing), and now the card says which session and offers Side chat where Send
sits and Copy anyway beside Copy; a choice wakes the waiting question at once rather than
at the next 2 s look. Driven in the real app against a busy claude session: the card was
up 0.4 s after the question, and Side chat answered 4.9 s after the press. Found doing
it: Ask looks only for sessions of the agent it asks, so with codex as Ask's agent an
open claude session is never seen; and a second, idle session in the same folder is
preferred to the busy one, by design.

**codex and opencode sessions, asked as copies (same day).** Both now run their terminal
sessions on a shared local service, and that is where Flow finds them. codex: the
daemon's `thread/loaded/list` and `thread/list` give the open threads, folder and
idle/active (0.02 s; WebSocket over `codex app-server proxy`, stdlib only). opencode:
`opencode api` to its service; it says which sessions are running right now and nothing
about which is open in a terminal, so the one used in the folder within the hour stands
for it. Every one is asked as a copy that leaves the person's session as it was
(`sessions.ask_copy`): codex an ephemeral, read-only `thread/fork` through the daemon
(asking the thread itself would show in the terminal, but its read-only override
"applies to this turn and subsequent turns"); opencode a service fork (0.6 s), asked over
ACP and then deleted. **Corrected on the way:** opencode's ACP `session/load` is not a
copy, as noted above - it asked the real session and left it in plan mode; claude's still
is. Found in the real app: opencode's service lists Flow's own sessions (the spare an ACP
connection opens, side chats) beside the person's, so Flow leaves out sessions that
never answered and the ids it opened itself, kept between runs in `own-sessions.txt`
beside the profile (ids only). Driven in the real app with Ask set to each: codex answered
13.8 s after the press and opencode 5.7 s, and both probe sessions' histories were
unchanged afterwards. Still: Ask looks only at the agent it asks; opencode's spares stay
in its list as empty sessions; a side chat from before this file existed can still pass
for the person's within the hour.

**The live voice, opt-in (same day).** A switch in the pill's menu, off by default, and
an extra (`[live]`, aiortc) by R16's reading, offered only where it can run. With it on,
Ask is a conversation with codex's realtime voice (`flow/live.py`): Flow's own app-server,
an ephemeral read-only thread in `~/.flow` with approvals refused, `thread/realtime/start`
v3 over WebRTC (the only transport a ChatGPT sign-in gets), `clientManagedHandoffs`, no
startup context, and a prompt that hands every question about the project to Flow and
never states a result it was not given. A hand-off (`delegation.created`) is asked of the
agent Ask would have asked, the open session's copy or a side chat, and its answer goes
back as a developer message for the voice to say; the card keeps the agent's own words.
codex's own turn on the hand-off is interrupted. Flow keeps the speaker and the
microphone: **half-duplex** (the voice hears you while you hold the keys, or while it is
not talking), and **a press silences it** at once. It stays silent until you start a new
turn and any answer it was cutting off has ended; measured, an answer's sound comes
before its turn is announced, so unmuting on the answer's turn lost "Four." whole. Flow
still hears its own commands ("go do it", "note that", "wrap up") and keeps the voice
quiet about them; everything else said is the voice's. **Connecting takes 6.4-6.9 s**, of
which `thread/realtime/start` is ~5.3 s whether or not the thread was started early or
codex's MCP servers were off, so what is said into the connect is kept (up to 20 s) and
sent when it is ready, and the voice stays connected for two minutes after leaving Ask.
Driven in the real app, the voice's sound measured and not played: the first question
said into the connect was answered aloud 3.2-3.8 s after release; "count the files" was
handed over 0.1-0.9 s after release, the voice said "on it" and nothing else, then said
the agent's answer 3.3-6.9 s after it arrived (claude 18 s to answer, opencode 3.3 s); a
press silenced it in 0.01-0.02 s; Type and back kept the same conversation. Still: the
voice is codex's only (no other agent CLI has one), what you say goes to OpenAI as audio,
and a long answer is retold, not read.

**Talking freely, added the same day.** The owner asked why Ask was press-and-ask when the
live voice was meant to listen and be interrupted like a conversation. It was still
hold-to-talk because it had inherited two older rules: the microphone is never open
between holds (an open microphone in a loud room was found on 2026-11-23), and no spoken
word interrupts a playing reply (no echo cancellation). The owner chose an open
conversation. **A tap of the Ask keys** (`ask-toggle`) now opens the microphone in Ask
for the live voice and leaves it open. The voice hears you whenever it is not talking,
and the strip says how to stop. The tap had done nothing since 2026-11-24, when a brushed
key that opened the microphone with nothing said was the reason to remove it. So it does
something only with the live voice on, and is refused silently otherwise. It ends on a
second tap, on leaving Ask, when the voice is turned off or hangs up, and after two
minutes with nothing said either way, as hands-free does. It is still half-duplex:
holding the keys is how you cut in. Talking over the voice waits for echo cancellation,
the next slice.

A rule tried and taken out the same day. The voice answered the pause in "what is two
plus two? answer in one short sentence", then, half-duplex, stopped hearing the rest, so
the next question lost its middle. "If you are mid-sentence when it starts, your words
win" hushed it whenever Flow's gate was open as it began, and the owner then heard
nothing at all. The gate stays open for its hangover after you stop, and in a room it
hears it is open nearly all the time. Driven with a room louder than the gate, the voice
was cut off after 4 frames of sound and said nothing. Flow's gate cannot tell you from the
room, so the pause case waits for echo cancellation, which lets the voice hear you while
it talks. Driven with claude behind: a tap, then "count the files" said with no keys down, reached
claude 1.0 s after the words ended; it counted five and the voice said so. A second tap
closed the microphone, and with the live voice off a tap opened nothing. The line under
the pill was missing with the rising panel on (the owner's setting) and now shows there
too.

**A hold is one turn, found the next day.** The owner held the keys for "tell me about
this project, keep it brief … and also, what do you see on the screen", and heard only
the screen answered. Two causes, both reproduced with the real voice. The voice ends a
turn on a pause it hears, and holding the keys did not change what it heard: replayed
with a 1.2 s breath between the parts, it handed the first part to the agent on its own,
3 times out of 3. While the keys are down, a pause the gate hears as quiet now reaches
the voice cut to 0.3 s (`HOLD_PAUSE_SEC`); the words are all sent, and the voice still
hears a pause, just not one long enough to end the turn. Replayed again, the whole
question went over as one task 3 times out of 3. A room loud enough to keep the gate
open is not cut, and there the voice still decides. Second, in the owner's try the agent
answered both parts, and the voice folded "Flow is a voice companion" into "on your
screen is …". It was told only "Result from codex: …". It now hears what was asked with
the answer, and is asked to answer every part. Replayed with the owner's real answer,
two of three tellings said both parts and one still blended them. That is the voice's
own wording, and the full answer is on the card.

**The picture no longer decides what "this project" means.** Talking freely, the owner
asked about "this project" and the screen, and codex described the window, Flow,
while Ask worked in another repository: "you directly jump into the screen". The
picture's line told the agent the question "is about what it shows". With the screen
setting on "always" every question carries a picture, so every question was taken to
be about the window. It now says to look at the picture for what the question says
about the screen. The project, files and code are the working folder's, and if the
window shows a different project, the agent says which one it answered about. Asked of
codex with a stand-in window showing another project, the old line described that
project 3 times out of 3. The new one described the working folder, then the screen,
and said they differ, 3 times out of 3.

The same check on the other agents, 3 tries per wording. claude, asked the way Ask asks
it, and Kimi over ACP kept the folder and the window apart under both lines, so the old
line had only misled codex. kiro-cli over ACP behaves differently: with the picture
attached to Ask's prompt it described the project in none of 18 tries, under the old
line, the new one, no screen line at all, and a line telling it to look with its tools.
In the 14 where its tool calls were logged it opened no file, and it mostly said the
folder was empty; the old line once got the window's project instead. It does look
without the picture, and with the picture on a plain "what files are here". So Ask
never sending kiro-cli a picture (`Cli.neutral_cwd`, `can_see`) is the right state to
keep: a picture would cost its answer the project.

What changed is the refusal. With kiro-cli picked and the screen on "always", every Ask
used to be refused because kiro-cli could not take the picture. The owner chose to send
the question without it: the picture is dropped before the note and the history name
it, and the note says `kiro-cli takes no picture - asking without it`.

### 2026-12-04 — Screen context: Ask can carry a picture of your window, and you see which

The idea came from bol (github.com/mehulmpt/bol, MIT), a macOS voice assistant whose agent
has a `look_at_screen` tool it calls whenever it decides a request is about the screen.
Flow takes the outcome and not the trigger. **The user arms it, per question, and sees
it**: an eye in the Ask panel's strip names the window they were in ("show Code"); a click
pictures it at that moment, a soft violet glow sits round that window while the picture waits,
and the next Ask — spoken or typed — carries it. "saw Code" on the answer says what it
looked at. The agent never decides to look. That is the 2026-08-02 workspace decision's
rule applied again: inferring what somebody meant from the window in front was rejected
there because a wrong guess is worse than a visible act, and a screenshot is a bigger thing
to guess wrong about than a folder. A setting (`profile.screen`) offers "every question"
for people who want it always, with the same glow in front of it, and "never".

**First built as a key, `alt+shift+S`, and replaced before it shipped (2026-12-04).** The
owner tried it and could not use it at all: a key pressed *before* asking needs the
question planned before it is asked, nothing on screen says the key exists, and nothing
showed what had been pictured. Copilot Vision (an outline round what it can see) and
ChatGPT's Appshots (the front window, no picker) pointed the same way: the window you are
in is already the right one, and what is missing is seeing it. Asked whether the picture
should go by default, the owner chose the click.

How each CLI takes the picture was measured before anything was built, on 2026-12-02,
with a generated red|blue PNG and the question "which two colours, left then right":
- **codex** (0.163.0): `-i <file>` alongside the prompt on stdin (`-`) under `-s
  read-only` — "Red, then blue." in 5.7 s; without the flag, "Please attach the image."
- **claude** (2.1.332): the path named in the prompt plus `--add-dir <its folder>` —
  correct in 4.1–6.4 s; without `--add-dir`, "I couldn't read it: permission denied".
  `--safe-mode` does not stop Read; the folder grant is what it needs.
- claude also took the picture inline through `--input-format stream-json` (3.4–3.8 s).
  **Not chosen**: it would change how claude's answer is read, from plain stdout to JSON,
  for about half a second. `--add-dir` keeps both CLIs on the same file-based shape.
Run again through `refine.ask` itself once built: codex 5.2 s, claude 4.8 s, both correct.

Rules that follow from what the picture is:
1. **Its own folder, holding only it.** claude is granted the folder, and a grant covers
   everything in it — so never the temp directory itself (`flow/screen.py`).
2. **One vendor.** A question with a picture goes to the first CLI that can take one and
   does not fall back (AGENT-08 already counts a fallback as a second vendor seeing the
   prompt). A CLI with no measured route is skipped, and with none left the question is
   not sent, rather than answered fluently about a picture the CLI never got.
3. **Named at egress, kept nowhere.** The asking note says `screen: <app>`. The file is
   deleted when the answer is back, whatever happened, and on quit. History records the
   app (`screen`), the trace records `screen: true`, and neither ever holds the picture or
   the window's title — the title rule `Session.target_title` already kept.
4. **A click, not a phrase.** A new trigger word would need the EdAcc sweep every shipped
   one passed, and the picture should be of the moment you chose, not of the moment a
   decode finished. A question released while its picture is still being taken waits for
   it, for at most `SCREEN_WAIT_SEC` (3 s), and then goes without it.

**Say it, added the same day on the companions branch.** The owner's verdict on the eye,
once it reached Ask: *"I don't know how to use screen."* The click was still a control to
find, and asking about the screen is something people simply say. So in Ask, words that
*ask to be shown* - the screen or this window named, "what do you see", "look at this",
"screenshot" (`screen.ASKS_TO_SEE`) - picture the window you were in, as the words end.
That is not the guess rule 4 refused: it is the user's request, said back the same way a
click is (`screen: Code` at egress, "saw Code" on the answer), and words that merely
mention seeing are left alone, because a picture sent unasked is the one outcome this must
not produce. With the live voice on, Flow's own transcript of the hold arms the picture
and the task the voice hands over carries it; the task's own words count too, in case it
arrives first, and the voice is told never to say it cannot see the screen. Typed
questions in Flow Home are not pictured: the window in front of them is Flow Home.

How the picture travels now that Ask speaks ACP: as an image block in `session/prompt`
when the agent said `promptCapabilities.image` at `initialize` (refused, not asked blind,
when it did not), as codex's own `localImage` input for a copy of an open codex session,
and on the one-shot argv as before. Measured with a red|blue picture and "which two
colours, left then right": claude 6.0 s one-shot and 5.5 s over ACP, opencode 4.4 s over
ACP, codex 9.3 s one-shot - all correct. Driven in the real app against a window showing
"ERROR 42: DISK FULL": the spoken question left 0.1 s after release and claude named the
error; with the live voice on, the task left 0.4 s after release and was answered the
same way; the eye's outline sat exactly on the window's frame; a plain question pictured
nothing.

**The outline became a glow the same day.** The owner, trying it, asked whether clicking
the eye should show a shadow round the window; the 4 px line inside its edge was easy to
miss on a dark or busy window border. It is now six rings, 3 px each at 100 % scale,
fading outward from the window's edge, and fading inward instead on any side that meets
the screen's edge, so a maximised or snapped window still glows.

Two capture faults found on the way. A window from a DPI-unaware app on a 200 % display
filled a quarter of the picture ("the rest of the capture is black"): the capture now
takes on the window's own DPI awareness, not per-monitor always. And picturing a window
that belongs to Flow's own UI thread froze the pill for 11-50 s: harness-only, since a
real target is always another program's window, but worth knowing before anyone points
the eye at a Flow window.

Not taken from bol, deliberately: its agent clicking and typing on the user's machine with
permission checks off, and its background tasks. Both may come later, each as its own
decision. Still to build: pointing at a different window while holding Ask, and dragging
to send part of one. Reopen bar for the default: evidence that people forget the eye often
enough that "every question" should be where Flow starts.

### 2026-10-05 — Parakeet on the GPU is the primary engine, and the Whisper catalog is cut to four

The owner read the benchmark and decided. The measurement was 300 clips of accented English
(EdAcc, `scripts/accent_bench.py`'s scorer) on a GTX 1070: **Parakeet on the GPU
(parakeet.cpp, q8_0) 14.5 errors per 100 words** at a real-time factor of 0.020 (p50 107 ms,
p95 229 ms a clip), the CPU builds 14.7 (fp32) and 16.9 (int8), against Whisper `large-v3`
16.8 at 0.190, `large-v2` 17.0, `distil-large-v3.5` 16.0 (blind), `large-v3-turbo` 17.8
(blind), `distil-large-v3` 18.1 (blind), `medium.en` 18.3 and `small.en` 19.4. On silence
and noise Parakeet invented text on 0 of 8 clips and `small.en` on 8 of 8, caught only by
`no_speech_prob` at 0.78–0.95. On the owner's own `~/.flow/diag.jsonl`, Whisper-era finals
had a median of 790 ms (p95 1,516, n=44) and Parakeet GPU finals about 70 ms. More accurate,
about ten times faster, and nothing to guard against.

**This reverses "`auto` never selects Parakeet"**, which `_engine`'s docstring held on every
platform since Parakeet arrived: it was the most accurate engine a *CPU* could run, behind a
7 MB add-on and a 640 MB–2.4 GB download, and a person chose it by name. The GPU build has no
add-on and no invention problem, and it is faster than the engine it is behind. The new
precedence: **`--engine` wins; then the engine the Models page saved; then `auto`**, which is
Parakeet's GPU build when `parakeet.gpu_backend()` finds CUDA or Vulkan and the build and
its helper are installed, and otherwise exactly what it was — Whisper, or the native engine
on a Mac with no Whisper models. A Mac has no GPU backend for Parakeet yet, so nothing
changes there.

**The first run is the same policy as Whisper's, not a new one.** On a PC with a GPU backend,
no saved engine and no Whisper model named by a flag, but no Parakeet GPU build yet, Flow
starts on Whisper — dictation works at once — and begins the 930 MB download in the
background through the Models page's own download-then-switch path (`start(...,
then_use="engine")`), so the strip shows it and it takes over when it lands, queued while
you are talking. The startup line says so. It lives on `Home`, which owns the
`ModelManager` and is built with the session, not with the window, so a Flow whose Home was
never opened still downloads and switches. Whisper already fetches 2.9 GB on first use
without asking; asking about 930 MB more would be a stricter standard than the one already
accepted. A failed download leaves Whisper running with the reason in the strip. **Not** done
when the user has a saved choice (they chose), names an engine or a Whisper model on the
command line, saved an ONNX build of Parakeet, or has no GPU backend.

**`profile.engine` stopped defaulting to "whisper".** The rule needs "nobody has chosen"
to be a different value from "chose Whisper", and they were the same string. It is "" now,
and a "whisper" on disk — including one an older Flow wrote on every save — reads as a
choice, because the safe way to be wrong is to leave a machine on the engine it has.
Anyone whose profile already says "whisper" and wants Parakeet chooses it once on the Models
page.

**The first run's model step follows the engine, and a cancel is a "no".** On that path the
Home first run's "Getting the speech model" step shows the Parakeet GPU build — one line, its
size, the *same* download job the background fetch started (reused, never a second) — instead
of Whisper's `large-v3` pair, so a fresh GPU PC is not offered 2.9 GB it will not use; "Short
on space or time?" still offers the CPU Whisper pair. `main` hands `Home` the same `_gpu_auto`
answer that chose the engine (`Home.gpu_auto`), so the page does not re-derive the
precedence; a saved "whisper" gives Whisper's step back. Cancelling the background download —
from the strip, the Models row or the first-run step — saves `profile.engine = "whisper"`
(unless an engine is already saved), the value the Models page's Whisper button writes, because
cancelling is choosing: it makes them a chooser, so `auto` stops fetching, and the Models page
still offers Download & use. A *failed* download saves nothing: it shows its reason in the
strip and retries at the next launch, once per launch, because a network that was down is not
a decision.

**What Whisper still owns**, so it stays one click away and `auto` leaves it alone there:

- **Hindi and Hinglish.** `asr.TASK` is "translate" with `language` pinned to "en": on the
  multilingual models (`large-v3`, `small`) Hindi speech comes out as English text; the `.en`
  models are English-only. Parakeet hears 25 European languages and not Hindi.
- **Rescue of mis-heard commands.** Whisper retries with the command words as hotwords;
  Parakeet takes none.
- **The default install**, with no GPU backend and no add-on: `small.en` is what a CPU can
  run in time.
- **Languages beyond Parakeet's 25.**

**The catalog is cut to four rows, and only the catalog.** `large-v3` and `small` stay (the
GPU pair — `CUDA_PARTIAL_MODEL` is `small`, `large-v3`'s live preview — and the multilingual
ones), as do `small.en` and `base.en` (the CPU pair). Cut, each for its reason:

| Model | Left because |
|---|---|
| `large-v2` | 17.0, within a point of `large-v3` at 0.211 against 0.190: nothing it does that `large-v3` does not |
| `medium.en` | 18.3 at 0.131: behind `large-v3` on accuracy and `small.en` is what a CPU runs |
| `distil-large-v3.5` | 16.0 — the best Whisper number, and blind: no `no_speech_prob`, so the hallucination guard is off |
| `large-v3-turbo` | 17.8, blind |
| `distil-large-v3` | 18.1, blind |

They are `models.RETIRED`: never offered or downloaded, but `--final-model`, `--partial-model`
and `--model` still take any faster-whisper name (unchanged), `asr.reports_no_speech` and
`_NO_SPEECH_BLIND` stay for exactly that, and a profile that names one still runs it — the
Models page shows it as a row ("no longer listed - still works", with its measurements and,
for a blind one, what that costs) and the tier dropdown shows it as chosen instead of
claiming Automatic. The `blind` badge left the catalog with the three models that carried it
and the page's code for it went with it. **Nothing is ever deleted automatically**: where
retired models are still in the Hugging Face cache, the Whisper tab offers "Remove N models
Flow no longer lists (X GB)", naming them, through the same delete as a row's trash can.

**Reopens if** the Voice page's accuracy check on the owner's own voice favours Whisper over
Parakeet by more than its run-to-run noise; or Parakeet invents words in real use (text
pasted that nobody said); or the helper
proves unreliable on a driver Flow supports; or a Whisper release beats Parakeet on the
EdAcc slice *and* reports `no_speech_prob`. Any of them puts a catalog row back
(`models.RETIRED` keeps the measurements and repos) and `_engine`'s `auto` back to Whisper.

### 2026-09-23 — Better voices from Flow Home

The owner looked at the voice list and asked whether nine 2013 voices were all there was.
They were, for a default install: the Windows 11 voices Narrator uses are unreachable by
any public API (`speak.installed_voices`), and the two engines that sound like people —
Piper on this PC, the Microsoft natural voices over Microsoft's service — were extras
installed from a terminal. The owner's two had quietly gone: a `uv sync` removes extras it
is not told about, so Cori and Alan sat in `~/.flow/voices/` with no engine to speak them.

**Models ▸ Better voices adds either engine with a press**, chosen by the owner over
making them dependencies. The install goes into the environment Flow runs from, with the
extras' own specs (a test holds them equal): `uv pip install` when uv is here — `uv run`
names itself in `UV` — then `python -m pip`, and in the Windows download neither: a frozen
bundle cannot add to itself, so **the release builds with both extras** and ships both. An
install is judged by whether the engine imports afterwards, not by the installer's exit
code alone, and the engine's voices join the list without a restart
(`speak.voices_changed` re-reads that one engine). The default install still declares
three dependencies (R16): Piper costs 34 MB — onnxruntime came with faster-whisper — and
the Microsoft voices about 2 MB, when somebody asks for them.

**Piper's voices download there too**: eight single-speaker English voices from Piper's
own catalogue, pinned to its `v1.0.0` tag, fetched into `~/.flow/voices/` with progress
and checked against the catalogue's MD5 before they are renamed into place; a download
that does not finish leaves nothing behind. No genders on the list — Piper's catalogue
states none, and `piper._gender` says why Flow reads none off a name; the page links
Piper's samples instead.

**Adding is not choosing.** Adding the Microsoft voices lists them; picking one in the list
is still what sends an answer's text to Microsoft, and the card says so before the button.
The voice in use stays in the list even after the 2013 voices leave it.

**Reopens if** an install from the page leaves somebody's environment broken — then the
button becomes the command to run — or the release's download grows past what the second
engine is worth. Measured on v0.6.0, the first release to carry both engines: the zip went
from v0.5.1's 132,563,945 B to 169,013,698 B. Piper accounts for 32.6 MB of that, and 18.9
MB of it was one Hebrew model that no English voice uses. The build leaves that model out
from v0.6.1 on, and v0.6.1's zip measured 149,217,257 B, which is 142 MB (architecture.md,
"Where a release comes from").

### 2026-09-23 — Flow gets an icon

The tray wore Windows' stock application icon — `tray.py` said so, "a line to change when
Flow has artwork" — the .exe had PyInstaller's, the pill's windows Tk's feather, and Flow
Home a hand-drawn microphone. The owner asked for something better and chose, from four
sketches, **the pill's level bars ending in a violet text cursor**: what Flow does — the
meter the pill shows while it hears you, becoming a caret where the words land — in the
pill's own colours (the shell, the text white, Ask's violet). The alternatives were the
pill itself (truest to the screen, muddy at 16 px), a wave flattening into a line, and an
F in the three mode colours.

`scripts/make_icon.py` draws it with numpy and the stdlib — no image library joins the
dependencies — into `flow/assets/flow.ico` and `flow.svg`, and `--check` fails the suite
if the committed files drift from the drawing. It compares what they show, not their
bytes: CPython 3.14 on Windows ships zlib-ng, which deflates the 256 px PNG into other
bytes for the same pixels, and the first CI run failed on exactly that. **The sizes
Windows actually shows are drawn again on whole pixels**: 16, 20, 24 and 32 px are the
tray and taskbar at 100, 125, 150 and 200% scaling, and scaled from the 64-unit drawing
their bars land between pixels and smear. BMP inside the icon below 256 px and PNG at 256, which every Windows reader
takes, Tk's included. The tray loads it at `SM_CXSMICON` and keeps the stock icon as the
fallback; both pills set it as their windows' default; Flow Home serves it as the page's
icon, which the Edge app window takes for its taskbar button, and as the rail's mark; the
.exe is built with it.

**Reopens if** it is mistaken for another app's in the tray — the mark would then need
more of Flow in it than the colours.

### 2026-09-23 — Type pastes in a row get their space

Found while building the entry below: two Type holds pasted as "Hello there.How are you?"
— each paste is a draft of its own, and a draft never starts with a space. Spacing well in
general means knowing what is in front of the caret, which means reading another program's
text; Flow reads none, and that stays true. What it has now is the one case where it knows
anyway: **a paste that continues its own last paste**, in the same window, with nothing
typed or clicked since — the changeable run below. There the next paste gets a space in
front (`Session.join_paste`), unless the two already meet at a space or a line break, the
new one starts with punctuation that belongs to the word before (", and", ".5", "?"), or
the last one ends in a bracket, a hyphen or a slash ("well-" then "known", "src/" then
"flow"). Terminals too: "git commit" then "-m fix" wants its space as much as prose does.
The space is kept in the run, because the window holds it and a "scratch that" has to take
it back; History and Paste last keep the words without it. The compact pill decides on the
spot, not on the last frame's watch: a key or a click in those 30 ms means the caret may
have moved.

**What stays glued:** a first paste into text Flow did not write — it cannot see what is
in front of the caret, and adds nothing rather than guess.

**Reopens if** a program people paste into keeps a trailing space of its own after a paste
(then Flow's space doubles it), or if reading the caret's context through UI Automation is
ever argued past R16.

### 2026-09-23 — Correcting a Type paste

The second half of step 5. Type pastes on the release and clears the draft, so a
correction said in the next hold found nothing to act on and was pasted as words —
"scratch that" typed into somebody's message. The Classic pill kept its draft on screen
until Send, where a correction had something to act on; compact Type never did.

**A Type paste stays changeable for as long as Flow can know its words are where it put
them**: the same window in front, **nothing typed** — the chord's hook keeps one more
boolean, `Chord.touched`, "a key Flow did not send went down", and Flow signs its own
keystrokes (`inject.INPUT_MARK` in `dwExtraInfo`) so an on-screen keyboard's count as much
as a hand's — **nothing clicked** off the pill, polled a frame at a time, and **a
minute** at most. Inside that, the next hold's correction is routed against the newest
paste with the draft's own grammar, and made the one way a program can change another
program's text without its help: Flow's own characters taken back with Backspace and the
corrected ones pasted after them, in **one `SendInput`**, so no keystroke can land between
them — and only the tail after what the two versions share, so the fewest keys go in. It
waits for the hand to leave the keys first: a Backspace sent under a held Ctrl deletes a
word. Without a chord there is no hook, and nothing is changeable.

**Stricter than the draft in two places, because the change lands in another program.**
Undo only as the whole utterance: "never mind the weather" is dictation here, where in a
draft it costs one undo of words still on screen. And a change only where its words are in
the newest paste: "change the oil to synthetic" with no oil in it is pasted as the
sentence it probably is, and "scratch that" takes it back. "Scratch that" walks back
through the changes, then the paste, then up to three pastes before it in that window.
"That was a command" takes the pasted command back out; reading it again against the paste
before would route it exactly as the first time, so saying it differently is what is left.
"New paragraph" goes in with the next words — it used to be pasted as the two words. With
nothing changeable, the bare verbs are refused out loud with the reason ("nothing to take
back - you typed after it was pasted") rather than pasted.

**The count has to stay honest.** A Backspace takes a character, and a line break however
the window stored it. An emoji, a combining mark, a joiner or a tab has no count every
program agrees on, so a change over one is refused. Claude Code folds a paste of more than
800 characters or more than two lines into a "[Pasted text]" placeholder (wmedia.es,
"Expand pasted text in Claude Code"), and no count sees into that — so no paste past either
bound is changeable, and no change may push one past them. Known and not guarded: a
program that rewrites pasted text as it lands — Word's smart spacing, an editor that turns
pasted Markdown into formatting — throws the count off by what it rewrote.

**The records follow the window.** The History entry is revised to the words as they now
stand ("pasted, then changed"); a paste taken back is kept, marked "taken back", and is
still what Paste last pastes — the way back from a "scratch that" said by mistake. A change
teaches its confusion pair, as a spoken correction in a draft does. The compact pill only:
the Classic pill's draft is on screen, and its corrections happen there.

**Reopens if** a take-back ever removes a character Flow did not paste — the guards are then
missing a way the caret moves — or if people correct a paste older than the newest often
enough that a change has to reach it.

### 2026-09-23 — Ask's own hold

Step 5 of the Flow Home plan, building decision 4 of 2026-09-22: **ctrl+alt+win holds a
question, whatever the pill is on** — Wispr Flow's keys for its Command Mode on Windows
("Ctrl + Win + Alt", pressed and held, released to run; Wispr Flow's help centre). The talk
keys dictate whatever the tint: from Ask they take the pill back to the side the Ask keys
took it from, Type or Refine, and to Type when it was tapped to Ask by hand. The pill's tap
and its own hold are unchanged, and still follow the tint.

**One hook, not two.** A chord of modifiers alone needs `WH_KEYBOARD_LL`, the narrowing of
R16 that `flow/hotkey.py` records. The Ask chord rides the talk chord's hook
(`Chord.riders`): one callback compares each virtual key against both shapes, so the input
path of every keystroke carries what it carried before. It installs a hook of its own only
when the talk chord is off. Always a hold, whatever the talk keys' gesture: a question is a
sentence.

**The overlap is the design problem.** ctrl+win is inside ctrl+alt+win, and the bottom row
reads Ctrl, Win, Alt — pressed in that order, the talk chord forms first. Its hold breaks on
the Alt, a third key, so nothing is pasted (the `ctrl+win+d` rule), and the Ask hold starts
on the same keystroke. From Ask, the talk keys wait 150 ms before leaving it
(`SIDE_SETTLE_SEC`), so a hold on its way to the Ask keys neither flickers the pill to Type
nor clears the answer on screen; capture starts at the press either way.

**Off stays off.** `"chord": ""` was read back as the shipped chord at the next launch — the
loader took the empty string for absent — so Flow Home's "empty turns it off" lasted one
launch. Both chords keep "" now. The Ask keys are refused when they are the talk keys, at
launch and in Flow Home: one press would start both holds.

**Reopens if** a program people use every day binds ctrl+alt+win, or people go on tapping
to Ask rather than hold three keys.

### 2026-09-23 — A ctrl+alt shortcut must not take an AltGr character

Found while moving Paste last (below): **Windows sends AltGr as left Ctrl plus right
Alt**, so every `RegisterHotKey` on ctrl+alt+<key> is also AltGr+<key>. Five of Flow's six
shipped primaries are ctrl+alt. On a German keyboard AltGr+Q is **@** and AltGr+M is
**µ** (kbdlayout.info, KBDGR) — so for as long as Flow ran, typing an email address
quit it, and µ switched its mode. US-International, which Spanish- and Portuguese-
speaking developers use on US keyboards, has AltGr+Q = ä and AltGr+M = µ (KBDUSX);
Hungarian has Q = \, M = < and Space = a non-breaking space (KBDHU).

Not a table of dangerous keys: which keys are dangerous depends on the layouts a person
installed. At registration Flow asks Windows (`ToUnicodeEx` with Ctrl and Alt held, once
per layout from `GetKeyboardLayoutList`, without disturbing dead-key state) what AltGr
types, and a **shipped** ctrl+alt alternative that types a character — or is a dead key —
on any installed layout is passed over for the next alternative. Every action has a
ctrl+shift fallback AltGr cannot reach. A plain space does not count; a non-breaking one
does. The startup block says which combo was passed over and what it would have taken,
before the combos that registered. A combo the person **chose** in `profile.json` is
registered anyway and the same line names the character it takes: their choice, now
with the facts. On a machine with no AltGr layout — this one, en-US only — nothing
changes, which the suite pins alongside a German fake.

**Reopens if** a layout Flow's users actually use turns out to leave an action with every
alternative passed over, or a layout added after launch matters — the check runs at
registration, once per launch.

### 2026-09-23 — The first run: five steps in Flow Home, and compact is the default

Step 4 of the Flow Home plan, and step 4 of docs/one-surface.md's.

**A new profile opens Flow Home at five steps**, drawn from the canvas's FirstRun
artboard: the two sides and their keys; which microphone, with a test that shows it
hearing you; the speech model this PC will use, with its download and progress; tuning,
the Voice page's own; and the history question, beside a box to try a first dictation
in. Every step can be skipped, and "Skip setup" ends it from any of them. Finishing or
skipping writes `profile.welcomed`, the flag the Classic pill's welcome card kept — so a
profile that saw the card is never shown this, and one that never did (every compact
user's, since that surface never had a card) is shown it once. `--no-profile` has nowhere
to remember it and never shows it. **The welcome card is deleted**, with its rows and
tests; the colour legend it carried stays in the Help sheet.

**A first launch does not start a silent download.** Warming at launch used to mean
fetching three gigabytes behind "loading the model". With the first run on screen to
show that download with its progress, the launch warms only when the models are already
on this PC, and otherwise says so on the console and waits. The step fetches the models
the session will use **without pinning them** in the profile, so a PC that gains a GPU
later still gets what suits it, and warms the session when the last one lands
(`Home.warm_when_ready`); "use the smaller models" is a choice and is saved as one.

**The microphone test says "hearing you" only for a voice.** `calibrate.heard` always
splits what it hears into a quieter and a louder half, so a silent room has "speech" in
it; the test instead counts blocks at least 15 dB over the quietest tenth, for 0.6 s
(`voice.voice_seconds`). It stops before a microphone switch, because the switch
refreshes PortAudio, which frees every open stream in the process.

**Compact is the default.** `DESIGN_DEFAULT` is `"compact"`. A profile that names a
design keeps it — every save writes the field, so nobody who has launched Flow before is
moved — and the Classic pill stays one switch away on Flow Home's Settings page for this
release, as one-surface.md's step 4 asked. `Pill.DESIGN` is the literal `"current"` now:
it named the class by the default, which would have made the Classic pill call itself
compact the moment the default moved.

**Reopens if** people skip the first run more often than they finish it — the answer
then is fewer steps, not a second welcome — or if a Classic user who never chose a design
turns out to have been moved by the flip, which would mean some save path did not write
the field.

### 2026-09-23 — Paste last moves to Alt+Shift+Z

The owner asked for the right combination after the History entry below shipped Paste
last on `ctrl+alt+V` and named its cost. Measured the same day:

- **`ctrl+alt+V` is taken where people work.** Paste Special in Excel, Word and classic
  Outlook (Microsoft's own shortcut pages), and Extract Variable in every JetBrains IDE —
  a refactoring developers press all day (JetBrains' Windows reference card).
- **`ctrl+alt` is AltGr.** On a Hungarian keyboard AltGr+V types **@** (kbdlayout.info,
  KBDHU), so a global `ctrl+alt+V` takes the @ key away for as long as Flow runs; the same
  holds on Czech and Slovak layouts. No combination with Ctrl and Alt together can be
  safe on every layout.
- **`alt+shift+Z` is Wispr Flow's own default for this action on Windows** ("Paste last
  transcript: Shift+Alt+Z", Wispr Flow's help centre), so the people most likely to reach
  for it already have it in their hands. VS Code's and JetBrains' Windows cards bind
  neither `alt+shift+Z` nor `alt+shift+V`, Word's shortcut list has neither, and a combo
  with no Ctrl in it cannot meet AltGr.

So: `alt+shift+Z`, then `alt+shift+V` for the machine where Wispr Flow itself is running
and owns Z. `tests/test_history.py` pins that no alternative holds Ctrl and Alt together.
The wider finding — the other five shortcuts are all `ctrl+alt`, and German AltGr+Q is
@ — is its own piece of work.

**Reopens if** a program people use every day turns out to bind `alt+shift+Z`, or
Windows starts using it.

### 2026-09-23 — History: kept only when chosen, one file, and Paste last waits for the hand

Step 3 of the Flow Home plan: History, Paste last and Conversations. What it decided.

**Nothing is kept until somebody chooses, and one choice covers everything.** The
2026-08-03 bar ("an opt-in on-disk history, never a default one") and decision 3 above,
kept exactly: `Profile.history` is None until a person presses one of two equal buttons —
on the History page now, at first run from step 4 — and None keeps nothing, as "off" does.
None rather than False because "never asked" and "said no" are different facts, and only
the first is asked. One file, `~/.flow/history.jsonl`, holds five kinds: what a Send
handed over (dictated, or refined by the CLI, with the program it went to), what the
speech filter set aside, and both halves of an Ask. One file because one choice governs
it, and "everything Flow keeps is in history.jsonl" is a sentence a person can check in
Notepad. Kept 7, 30 or 90 days, bounded at 20 000 entries; **choosing "off" deletes the
file**, because "don't keep it" is a promise about the disk and not only about tomorrow.
Pause stops keeping for the rest of a launch without changing the choice. The file is
written on a thread of its own — a Send ends in a paste on the UI thread — and Flow Home's
reads go through the same queue, so a page told "deleted" cannot show the entry again.
What stays as it was: Recent is memory only, the trace holds no words, and item 65's test
still finds the settings folder untouched, because unchosen is where every profile starts.

**The words are recorded where they leave.** `send()` hands text back and cannot tell a
paste from a refusal, and in Refine the words that go are the panel's, sent by a button
`send()` never sees. So both surfaces call `Session.delivered(text, problem, copied)` after
every handover, and the session adds what only it knows: text that is the last refine's
result is kept as refined, beside the words it was made from. The compact pill now names
the program in front on the window's edge, as the Classic one always did — which also
gives the per-app Refine notes a surface they were missing. The taskbar is never tracked
as a paste target (`inject.SHELL_CLASSES`): a tray click holds it for a moment.

**Set aside can be had back.** A final's rejection is kept with its reason, and the same
words again within two minutes fold into the one kept — Whisper's "Thank you." at the end
of a hold is the commonest catch, and a page of it would be a page nobody reads.

**A word fixed in History can stay fixed.** Select the words in an entry and say what
they should have been: *Fix it here* changes the entry; *Always fix it* first appends the
correction to the dictionary through `lexicon.append_pair` — the Voice page's own door,
with its rules — so a correction the file refuses leaves the entry as it was.

**Paste last.** The newest handover — this launch's from memory, after a restart the
newest kept entry, so it survives a quit exactly when history is kept — pasted again into
the window in front, from the compact menu (quoting the words it will paste), the tray,
and `ctrl+alt+V`, with `ctrl+alt+shift+V` behind it and never `ctrl+shift+V`, which is
paste-as-plain-text in most programs. A shortcut fires with its keys down, and a Ctrl-V
sent then arrives as Ctrl-Alt-V — Paste Special in Word and Excel, AltGr-V on many
layouts — so the paste waits up to 3 s for the hand to leave the keys and says so rather
than paste through them. The tray's menu leaves one of Flow's windows in front, which
`inject.paste` rightly refuses, so that path hands the foreground back first. A Paste last
is never kept again: it is already kept. *(The combination moved the same day — see
"Paste last moves to Alt+Shift+Z" above.)*

**Conversations move between the pill and the page.** The conversation on screen lives in
the session whatever the choice (`Session.exchanges`, under an id that changes wherever
the thread is cleared as a topic switch). Flow Home draws it and takes typed questions
(`Session.ask`): the same thread, framing and workspace as a spoken one, but the answer
arrives as an `answer` event rather than a `reply`, is not read aloud, and neither raises
the pill's panel nor changes its mode. A kept conversation opens read-only and can be
carried on (`Session.resume` rebuilds the thread the CLI is told; the workspace is left
alone and the page says which one the next answer will stand on). Keep note, Read aloud,
Copy and Wrap up work from the page. The compact Ask panel's footer gains **Continue in
Flow**, in the slot where Refine has Send.

**Not built from the canvas:** *Use as draft* on the page, and "Flow heard cube control —
what did you say?". The first needs a draft the page can see, the second per-word
confidence; the session has neither yet.

**Reopens if** somebody who keeps history finds set-aside entries noise rather than
recovery — then only the "unconfident" rejections, the ones a person may have meant, are
kept — or if `ctrl+alt+V`'s cost to Office users is reported, in which case the default
moves to its alternative.

### 2026-09-23 — Flow Home's Voice page: Remove joins Add, and the microphone is lent, not shared

Step 2 of the Flow Home plan: tuning, the accuracy check, and the dictionary, on one page.
Three things it decided that are worth the record.

**The dictionary file gains a Remove.** "Flow appends one line and never edits, reorders,
removes or reformats one" was the promise, and it was right for a file only a menu offer
could write to. A page that lists every entry with an Add beside it and no way to take
one back would be a page that teaches people to open the file anyway. So Flow may now
remove an entry — only on a Remove the person pressed, about an entry they can see, only
the lines that read as that entry, and every other byte back exactly as it was (read and
written with `newline=""`, so even the line endings survive; a file that is not valid
UTF-8 is refused rather than rewritten). The promise that survives is the one that
mattered: Flow never changes the file on its own. `lexicon.append_term` is the Add's
twin of `append_pair`, and both now refuse text that would change what the line means
(`#` starts a comment, `->` starts a correction) instead of writing it and letting
`entries` drop it silently.

**What Flow learned is shown, with its evidence and three verbs.** Every pair counted at
least `PROMOTE_AFTER` times is listed with the count: *Always fix* declares it (the
menu's offer), *Never* stops asking and keeps the bias (the old "Never offer"), and
*Forget* is new — it unlearns the pair, so the bias goes too. A bias nobody could see was
a bias nobody could take back.

**The microphone is lent, never shared.** Tuning and the check are a person reading
aloud, and those words are not dictation. `Session.lend_mic` stops capture (a `pause`,
which also refuses anything decoded from before it), closes a lingering stream, emits a
`disarm` whose text is `lent` so neither surface draws a microphone that went away, and
makes `start` refuse with the reason — which the compact pill puts on its strip instead
of the slash it uses for a dead device. The task opens a stream of its own on the same
device, and gives the microphone back on every exit path. Refused while a reply plays,
for `set_microphone`'s reason. The alternative — both reading one stream — would have
made the calibration passage a draft.

**The accuracy check scores the pipeline, not the model.** Five sentences, decoded by the
session's own transcriber with the dictionary applied, aligned word by word (fewest
errors, then most matches, so the page shows the misses a person would name). Only
missed names are offered for the dictionary: biasing common words is the measured harm
in `flow/lexicon.py`.

**Reopens if** a person's corrections outgrow the 64-line cap in practice — the page
refuses past it and says so, which is the honest answer until the constrained re-decode
changes what a line costs.

### 2026-09-22 — Flow Home: the pill never grows a setting, and one window holds every one

The owner's verdict on the build: the engine is good — accented dictation, Ask like
ChatGPT — and it is not a product. The audit behind that sentence, done the same day
against the code: **about fifteen capabilities could be reached only through a flag or a
hand-edited file** (the speech models and where they run, the microphone, calibration,
the lexicon and its corrections, the CLI's wait, a custom send word, the hotkeys and the
chord, per-app instructions, placement, stats, the update check). Nothing the user would
look for was kept past a quit. A first-run download of three gigabytes said "loading the
model" and nothing else, because faster-whisper turns its progress bar off. And the
compact surface — the one the owner uses — had no settings, no help and no way to reach
the lexicon at all. The owner had asked for exactly this on 2026-08-01 ("unless it is
exposed to UI right click or dedicated settings page i will not be able to use it"), and
the "no settings dialog" stance, having survived four challenges, answered with a menu.

Four decisions, all the owner's, taken together:

1. **Flow Home exists.** One window for everything that is not talking; the pill never
   grows a setting. This reverses the no-settings-page stance *for the product* and keeps
   it for the pill, which is where the stance was right: its argument was that a surface
   people talk through must not accumulate options, and it never needed to mean that the
   options had nowhere to live. What survives from it: every setting still writes the two
   files that were always the settings, a flag given at launch still wins over what Home
   remembers, and the send word is still chosen from the tested presets — a box that
   accepts any word would be the free text the 2026-08-01 entry refused for a measured
   reason.
2. **HTML in an Edge app window, served by Flow on 127.0.0.1.** No new Python
   dependency: `http.server` is the stdlib and Edge ships with Windows 11. The page is the
   design canvas's own medium, so design and build are the same artefact. The server
   starts the first time the window is opened, answers only its own host, its own origin
   and a token made per launch, and serves a fixed list of files (`flow/home/server.py`
   says why each check is there). Off Windows, and on a Windows without Edge, the page
   opens in the default browser — so Lite gets Home without a line of platform code. Tk
   was the alternative and the reason against it is cost, not taste: every list, text box
   and scroll view would be hand-drawn, and the pill and its panel alone took weeks.
3. **History is opt-in, chosen at first run with nothing preselected** — the 2026-08-03
   bar ("an opt-in on-disk history, never a default one") kept exactly. Step 3 built it
   (2026-09-23, "History").
4. **Ask gets its own hold, Ctrl+Alt+Win** — the keys Wispr Flow users already know from
   its command mode. The hand picks the side; the tint no longer has to be read before a
   hold. Step 5 builds it.

**What step 1 landed.** Home, Models and Settings, and the pages still to come shown as
such rather than hidden. Every change is made on the session's own thread
(`Session.post`, drained by the `pump_results` both surfaces call every frame), and
applied now wherever the session can apply it now: **a model swap is live**
(`WhisperTranscriber.swap` drops only the tier that changed; `_model` reloads a tier a
swap dropped between a load and a decode, so a decode can never be handed `None`), and so
is **the microphone, chosen by name** (`Mic.use` refreshes PortAudio between the close and
the open, which is why it is refused while a reply is playing). Keys and the chord apply
at the next start, and say so — the hook and the registrations are built once, and
re-registering from a settings page is the one change the OS may refuse halfway. Model
downloads report bytes through `snapshot_download`'s own progress class. Six settings that
were flags are profile fields now (`partial_model`, `final_model`, `decode_device`,
`mic_device`, `cli_timeout`, `warm`), all additive, all absent-means-before.

**The menus.** The compact pill's Workbench setup and Design rows became one row, **Open
Flow**; the setup box is deleted rather than left unreachable. This supersedes the
2026-09-04 entry "The compact menu gets one row the artboard does not draw": its reason —
two designs must be reachable from each other — is kept by Home, which both surfaces open
and which switches the pill in place. The Classic pill's menu gains Open Flow as a
seventh row and keeps its Settings cascade until the design retires. The tray gains Open
Flow above Show the pill.

**Reopens if** Edge's app window proves unreliable on a supported Windows — it does not
open, or cannot be brought forward — in which case the answer is a native window over
WebView2 (pywebview), at the price of a dependency R16 would have to be argued for.

### 2026-09-03 — The compact design: a second surface, switched, not a reskin

`design/compact/` specs a wordless pill — glyph colour for mode, ring colour for state,
tap to cycle, hold to talk — and the question was whether it replaces the shipped UI or
stands beside it. **Beside it, as a module of its own** (`flow/ui_compact.py`), chosen
from the profile's `design` field or `--design`, default `current`.

**A sibling module rather than a branch inside `Pill`**, the way `lite` is a branch.
Lite is the same windows with their hands tied; the compact design is a different
window with different gestures, and a flag that deep inside a 7 400-line class is two
designs sharing one file's blame. The seam was already clean: `main()` speaks to the
surface through one constructor, `mainloop()` and `quit_app()`, and the surface pulls
from the session — so a second class honouring that contract costs the shipped one
nothing, and every test that pins `Pill` keeps meaning what it meant.

**The switch is launch-time, said out loud.** A design's window tree is built once, in
its constructor, so a live swap is a rebuild-the-world pattern nothing here has. The
menu entry writes `profile.design` and the note names the cost: "launches next time" —
the same rule `--lite` has always run under, and better than a switch that applied
silently later and read as one that did nothing now.

**The spec's three modes land on the session's two.** The canvas draws Type / Refine /
Ask on the pill; the session knows DICTATE and CONVERSE. The scaffold maps Type to
dictate and Ask to converse — white glyph, violet glyph, the hues the shipped UI
already gives them — and Refine-as-a-pill-mode stays a TODO citing the artboards,
because giving the session a third mode is core work, not surface work, and smuggling
it into a UI scaffold is how two half-features ship as one. Tap-to-cycle is real (it is
`toggle_mode` with a threshold); the docked 400 px panel and the workspace palette are
stubbed, likewise cited.

**The name.** "Compact" was already spoken for by the compact pass of 2026-09-01 — the
shrink of the shipped pill — so its test is `tests/test_compact_pass.py` now and the
bare word belongs to the design. Comments that narrate the pass keep saying "the
compact pass", which is what they always meant.

**Reopens if** the compact design reaches spec parity and one of the two stops being
used — a second surface is a standing cost, justified only while both are real.
Parity is what the 2026-09-03 build brief (`design/compact/BUILD_BRIEF.md`) was, and
it has landed: all seven items are on the branch, from Type working end to end to
spoken punctuation, so the bar is now live rather than hypothetical.

### 2026-09-03 — REFINE as a third session mode, in the session and not the surface

The compact canvas draws three modes on the pill; the session had two, and a scaffold
that faked the third in the UI was the cheap way to ship two half-features. **Refine
is a mode of the session** (`flow/session.py`'s `REFINE`, cycling DICTATE → REFINE →
CONVERSE), built on the machinery that already existed: the polish pass over a held
draft, with the workspace as the CLI's system role — `GROUNDING_WHERE` and
`_refine_cwd` were the seam, and no second pipeline was built.

**Refine-as-an-action and refine-as-a-mode share one pipeline and differ in
delivery.** A spoken "make this shorter" still rewrites the draft in place; a mode
Send delivers the shaped text as a `reply` — a result to be shown and sent on
purpose, because the draft it would have been checked against was already committed
by `send()`. The shipped surface consumes that reply the way it consumes an answer
(the card holds it, Take pastes it); the compact panel's result block shows it and
its Send pastes it. Both are one call path, which is the whole point of doing this
in the session.

**The cycle of three is the defect that does not announce itself.** Every two-way
`!= DICTATE` read in the shipped UI had to be audited — the mode menu, the settings
glyph, the auto-ask entry, `--converse` at launch — because a third value read as
CONVERSE pastes nothing and reads as DICTATE asks nothing, and neither failure has
a sound. `toggle_mode(to=)` is the chooser API the audit produced: a cycle cannot
serve "choose Converse" in a three-mode world.

**Reopens if** a fourth mode is ever proposed — the audit was sized for three, and
the answer then is a mode registry, not a fourth constant beside three.

### 2026-09-03 — The compact surface is composited, not painted

Beside the artboard, the built pill was visibly stair-stepped where the design
is smooth, and the owner's review would not pass it. The cause is not the
drawing code: **Tk 8.6's canvas has no antialiasing**, so every curve it draws
is a hard-edged stair, and these windows are colour-keyed
(`-transparentcolor`), which makes transparency *binary* — a pixel is either
wholly the pill or wholly see-through, so the silhouette has no partial
coverage available to be smooth with. No amount of redrawing reaches the
artboard from there.

**So the compact surface renders itself and hands Windows the result.**
`flow/paint.py`'s `GdiCanvas` draws with GDI+ into a premultiplied BGRA bitmap
and presents it with `UpdateLayeredWindow`, which is the per-pixel-alpha path.
Antialiased shapes, antialiased text, a feathered edge. **No new dependency** —
`ctypes` and `gdiplus.dll` are both already on the machine, so R16's
three-package install is untouched.

**It wears `tk.Canvas`'s own vocabulary rather than one of its own.** The
drawing code in `ui_compact.py` was already a display list written in
`create_line` / `create_polygon` / `create_arc` / `create_text`; making the
painter speak those means one body of code draws the surface whichever backend
renders it, and the real canvas is the fallback rather than a second
implementation to keep in step. `painter_for` hands back the canvas itself on a
Mac, on Linux, and in Lite — where every line of drawing code is unchanged and
Tk's stairs are what a Flow looks like, which is a Flow.

**The shipped design is untouched.** This is the compact surface's module, and
`flow/ui.py` still paints its canvas the way it always has. Whether the shipped
pill wants the same treatment is a separate question with a separate cost.

**Three things this cost, all recorded because they will be met again.** A
layered window keeps whichever of Windows' two alpha modes it is put in first,
and Tk's `-alpha` is the other one — so `-alpha` comes off, its opacity moves
to the blend's `SourceConstantAlpha`, and a refused present re-takes the style
and retries rather than trusting a flag. A layered window's content does not
survive its own mapping, so a box drawn once at open had nothing on it until
`<Map>` redrew it. And GDI+ measures text with padding Tk does not, which put
the palette's `.hit` tint further off with every character until both calls
shared one typographic string format.

**Reopens if** a machine turns up where `UpdateLayeredWindow` is refused for a
reason the retry does not fix, or if the frame cost of compositing the panel at
30 ms shows up in the numbers `docs/speed.md` keeps.

### 2026-09-04 — The shipped surface cannot be composited: it contains a text editor

Asked to give `flow/ui.py` the GDI+ compositing the compact surface has, and
it was built far enough to find the wall rather than argue about it. Recorded
because the wall is structural, and somebody will otherwise try again.

**What worked.** `TeeCanvas` — every drawing call to the real `tk.Canvas`
*and* into a retained display list — solves the problem that stopped the port
being attempted at all: the canvas keeps every item, so the eighteen
`tag_bind` sites and the hover tooltips go on working untouched, and the list
is what a `GdiCanvas` replays. It composited. The pill row came out antialiased
with its rounded corners and its status label intact.

**What it cost to get there, and all of it is kept**, because these were bugs
in the painter rather than in the port: GDI+'s closed cardinal spline is not
Tk's `smooth=True` — the same twelve points render as two different shapes,
which took the radius off every corner — so `_tk_smooth` computes Tk's own
quadratic B-spline instead. A string may never wrap (`StringFormatFlagsNoWrap`)
or `LISTENING` breaks into `LI STENI NG`. And a missing *monospaced* family
must be replaced by a monospaced one: none of the IBM Plex faces are installed
here, and `Pill._bar_label` places every glyph itself on a fixed 7 px pitch,
which a proportional stand-in tears apart.

**The wall.** The shipped design is a one-window overlay: the draft panel and
the conversation card are `tk.Frame`s inside the pill's own window, so a
bitmap covering that window must merge their display lists too — which was
built, at their placement offsets, with per-canvas dirty tracking. And inside
`Bubble` is `self._editor`, a real `tk.Text`: focusable, editable, with a
caret and a selection, drawn by Tk into that same window. **A layered window
shows the bitmap and nothing else**, so the editor would simply not be there.
Compositing this surface means writing a text editor, and that is not a
rendering change.

**So the shipped surface stays as it is** — Tk-drawn, aliased, and working —
and the decision is not "later", it is "not while it edits text in place". The
compact surface has no such widget, which is not a coincidence: it was drawn
without one.

**Reopens if** the hand editor moves out of the composited window — a separate
Toplevel of its own would be enough, and would cost that window its seam with
the panel.

### 2026-09-04 — The chord opened the microphone into a loop that never read it

Six reports of "push to talk does not do anything", and the sixth carried the
fact that settled it: **the shipped design worked on the same microphone,
minute for minute.** Every diagnosis that blamed the device died there.

`_frame` pumps the session only while `armed` — `session.tick()` is what reads
the audio — and `self.armed = True` lived in `_pump_press`, the *mouse* path.
A chord hold goes through `_talk_start` instead. So the chord opened the
device, lit the ring green, reported `capturing` true, and sat in a frame loop
that never once read a sample from it. The chord is the documented push-to-talk
gesture, so that was every hold that mattered. Arming now happens in
`_talk_start`, the one seam both gestures pass through, and six tests pin that
each of them arms.

**The mic accusation is withdrawn.** The notice added hours earlier — a hold
that heard nothing saying "is it muted?" — was built on top of this bug and
told the owner their working microphone was muted. Measured afterwards, an
*idle but healthy* device ranges -97 to -90 dB, which is where a muted one
sits too: absolute level cannot separate "muted" from "quiet", and the check
was guessing. `States.dc.html` was right the first time — silence goes back to
grey and says nothing.

**What survives is the part that was not a guess.** The waiting ring while the
models load, and the green ring while the microphone is open, are both facts
the session already knows and neither infers anything. That is the line: a
surface that removed its words may report what it *knows*, and may not diagnose
what it does not.

**The rule this cost.** A diagnostic built on an untested assumption does not
merely fail to help — it actively misdirects, and it spends the owner's trust
to do it. The accusation should have been the last thing added, after the
mechanism was proven, not the first.

**Reopens if** a device ever reports something that genuinely distinguishes a
muted input from a quiet one — a mute flag from the OS, not a level.

### 2026-09-04 — A wordless pill still has to say three things

Five reports in a row of "push to talk does not do anything", ending in "I am
not sure why, I cannot explain the failure to you". That last sentence is the
finding. It is not a vague bug report — it is the accurate description of a
surface with no feedback: **a colour that is missing is not a colour anybody
can report.** The pill was working the whole time. It simply could not say so,
and neither could it say what was wrong.

Three facts got a colour, and each was invisible before:

- **The models loading.** ~17.5 s off disk here for `large-v3` on CUDA,
  measured — which is exactly the window somebody spends finding out whether
  the thing works, and during all of it the pill looked identical to rest. It
  is the waiting ring now. `session.activity` has called this "loading the
  model" for the shipped surface all along; this is the same fact in the only
  vocabulary this one has.
- **The microphone being open.** `State.LISTENING` means speech was *detected*,
  so a mic held open over a silent room reports `IDLE` — correctly, and
  catastrophically for a surface whose only vocabulary is the ring: holding and
  doing nothing looked the same. `Session.capturing` is the new public seam,
  and the ring is green whenever it is true. **Above loading**, and that
  ordering is the decision: both are true during those first seconds, and "is
  my microphone on" is the question actually being asked.
- **A microphone that hears nothing at all.** `States.dc.html` sends "held, but
  nothing was said" straight back to grey, which is right for a quiet moment in
  a working room and wrong for a muted device — the pill then looks the same
  every single time and the only available report is "nothing happens". A hold
  over `SILENT_AFTER_SEC` whose peak never rose `SILENT_MARGIN_DB` above the
  meter's floor now says so, in the strip Lite's "copied" line already used,
  and in `DIM` rather than red: a muted mic is a thing to go and fix, not a
  failure of Flow's.

**The strip sizes to its sentence.** It kept the capsule's 120 px at first and
cut its own message in half, which is a special kind of useless.

**The general rule.** A surface that removes words takes on the obligation to
answer, in whatever vocabulary it has left, the questions the words were
answering. "Is it on", "is it busy", and "did it hear me" are not decoration.

**Reopens if** the ring runs out of room — five meanings on one ring is already
the most it can carry, and a sixth needs a different channel, not a sixth hue.

### 2026-09-04 — The compact review: the release waits for the decoder, and the band grows

The build brief's seven items had landed and the owner had said the compact surface is
the one they use, so it was read the way the shipped surface was read on 2026-08-02: for
where it fails, with every suspicion tested rather than argued. Twelve findings, in
[audit-2026-09-04/compact-surface.md](audit-2026-09-04/compact-surface.md), fixed in
ten commits — nine by five agents in parallel worktrees, one where two of their fixes
met. Two of the fixes changed a contract this record had stated, and those are the
decisions.

**The release arms a wait; the decoder's idleness fires it.** The 2026-09-03 send path
fired the paste on the `draft` event that brought the words. That was wrong in both
directions and both were reproduced headlessly: a hold ending in a pause longer than
the gate's 800 ms hangover had its final decoded *during* the hold, so the release
found nothing in flight and armed nothing — the words sat in the draft and nothing
pasted, said, or showed; and a hold long enough to queue two finals fired on the first,
pasting half. The shipped `Pill._pump_talk` had the rule all along: the decode has to be
*finished*, not merely to have said something. The compact surface now arms on the
release whenever there are words — in flight or already in the draft, measured against
what the draft held when the hold began, so a break's deliberately unpasted words are
not sent by a later silent hold — and a per-frame pump fires on `not session.busy`,
with the shipped surface's ceiling and a strip line when it is hit. A 5 ms clock runs
while a hold or a wait is in flight, as it does on the shipped surface.

**The band grows with its text, to a cap.** The panel was a fixed 200 px of fixed
rows, and `11-compact-refine-panel.png` showed the refined prompt drawn through the
Copy and Send chips: `RESULT_Y + 16 + 2 × 18 = 160`, past a footer at 156. Both blocks
were also cut to two lines, so an answer could not be read and the text Send was about
to paste could not be checked. The artboards grow with their text; the band does now
(`_panel_layout`, one source of truth for the drawing, the window and the hit tests),
up to four heard lines and twelve result lines, shrinking its result rather than leaving
the screen when the capsule stands too close to the top. `PANEL_H` is the floor, so a
short exchange still photographs as drawn. Paragraph breaks and indentation survive
`_fit`, so a refined prompt's bullets display as bullets.

**Three more that were measured rather than guessed.** GDI+ never saw the bundled IBM
Plex faces — `FR_PRIVATE` is a GDI registration and GDI+ keeps its own collection — so
the whole surface had been composited in Segoe UI and Consolas; a private collection
fixes it, and a Plex string now measures 158 px where Consolas measured 145. Every
frame repainted and re-presented: 0.78 ms idle and 4.5 ms with the panel open at 300 %,
now 0.01 ms for an unchanged frame under a draw key. And the panel's clamp used
`winfo_screenwidth()`, the primary monitor's width, so opening it on a right-hand
monitor threw the window onto the primary; the monitor is re-asked every fourth frame
about the capsule's own centre now, and drags may cross the seam.

**What the review raised rather than took** is in `NEEDS_YOU.md`: whether the two
surfaces become one ([one-surface.md](one-surface.md)), and whether spoken
punctuation's five bare words should need a lead-in.

**Reopens if** the wait's ceiling is ever hit in ordinary use — that is a decoder
problem wearing a send problem's clothes — or if twelve result lines turn out to be
too few for the answers people actually ask for, at which point the panel scrolls
rather than grows further.

### 2026-09-04 — The compact menu gets one row the artboard does not draw

`Workspace.dc.html` says "this is everything it offers", and on 2026-09-03 the
compact menu was trimmed to exactly that. It cost more than it looked like.

`profile.design` decides which surface launches, and the control that writes it
is **Settings → Design in the shipped design's menu** — which is real, rendered
and photographed (`.shots/16-menu-settings.png`), and completely unreachable
once `compact` is the stored value. The only switch lived inside the surface you
had just switched away from. The owner asked where v1 had gone, and the honest
answer was "behind a door that only opens from the other side".

**So Design is a cascade on the compact menu too**, mirroring the shipped one
row for row: the same names, the same `(current)` marker, the same promise that
it lands next launch. Nothing else came back — Hide to tray and Quit are still
the tray icon's, and the artboard is still the authority on everything the menu
draws above this row.

**The general rule this is an instance of.** A surface may leave out anything
the drawing leaves out *except the way out of itself*. An escape hatch that
lives only in the state you are trying to leave is not an escape hatch.

**Two things the episode also taught.** `--design current` is not an answer for
somebody who launched from a shortcut, and a menu row with no test is a row
nobody knows is missing: `_design_menu` had shipped on 2026-09-03 with no test
asserting it appears anywhere, so the claim that the shipped design could switch
rested on reading the source. It has tests now, on both surfaces.

**Reopens if** the two designs ever stop being a user-visible choice — one
surface needs no switch, and the row goes with the choice.

**Superseded 2026-09-22** ("Flow Home"): the row moved rather than went. Flow Home's
Settings page switches the design, both surfaces open Home, so the two designs are still
reachable from each other — through the one row, Open Flow, that the compact menu keeps.

### 2026-09-04 — The shipped surface is composited after all: the editor moved out

The entry below this run of four — "The shipped surface cannot be composited: it
contains a text editor" — ended with its own reopen bar: *"if the hand editor moves out
of the composited window — a separate Toplevel of its own would be enough, and would
cost that window its seam with the panel."* The owner asked for the two designs to be
one product, and the shipped surface's soft, aliased, colour-keyed row was the most
visible way they were not. So the bar was taken up.

**The editor is a window of its own.** `Bubble._edit` builds the `tk.Text` inside a
bare `-topmost` Toplevel and places it over a *well* the panel now draws in the slot
(`SHELL` in a `RING` outline, recorded and composited like everything else), off the
pill's tracked `x`/`y` — never `winfo_rootx`, which lags — and re-places it from
`_render` on every key and from `reposition` on every drag. `SetForegroundWindow`
targets the editor's own toplevel; the `owned_by_flow` verification is unchanged
because it asks about the process. The cost the bar named is paid: the box no longer
shares the window's seam, and it is a Tk-drawn text box over a composited panel. It is
also the right price, because a text box is the one thing on this surface that has to
*take keystrokes*, and a layered window shows a bitmap and nothing else.

**Then the port that stopped in the morning finished in the evening.** `TeeCanvas`
over the row's `ScaledCanvas` and a `GdiCanvas` the size of the window;
`paint.recorder` on both panel frames; one present per frame, bands at the origin and
the row last under `at_self=(0, h - PILL_H)`, only when a tee is dirty; `_sync_shell`
resizes the bitmap; the idle dim writes `constant_alpha` because `-alpha` is the other
layered mode and a window put into it refuses every present after; the Help sheet is
composited the same way. The interaction layer is untouched — the real canvas keeps
every item at device coordinates, which is the whole reason the tee exists, and
`18-draft-context.png` is a right-click landing on the composited panel.

**Three painter bugs the photographs found, all measured.** A GDI+ pen in `UnitPixel`
is not touched by the world transform — at scale 3, widths of 1, 1.5 and 2 all rendered
the same two device rows, so every stroked mark came out a third of its weight; an
explicit width is a design length and scales now, an absent one stays a one-device-pixel
hairline, which is what `_panel_chrome` relies on. A Tk *point* size taken for a pixel
size is three-quarters of the face; GDI+'s own `UnitPoint` was three times too large, so
points are converted at 96/72 design pixels, the arithmetic `tk scaling` does (3.996
measured against 96·3/72). And a `create_text` `width` is a wrap column: under the
label format the draft, the note and the answer ran off the panel in one line, so there
are two string formats and the width selects the wrapping one. The first of these
changes the compact surface too — its ring and mic go from a hairline to the one design
pixel its canvas draws — and it was re-photographed.

**Frame cost on the 300 % display:** an idle frame is 0.03 ms with the panel up (the
`_draw_key` skip plus the dirty check), a present of the 400×149 shell is 5.7 ms and is
paid only while something moves — the same order as the compact surface's own 4.5 ms.

**Reopens if** the editor's separate window is reported as jarring — a box that lifts
above a panel instead of sitting in it — in which case the answer is a composited text
box drawn by hand, which is the "writing a text editor" the morning entry refused, and
would want its own decision.

### 2026-09-04 — Two designs, one product: the switch is live

The 2026-09-03 entry above says *"the switch is launch-time, said out loud"*, and
gives the reason: a design's whole window tree is built in its constructor, so a live
swap is "a rebuild-the-world pattern nothing here has". The owner's verdict on the
built surfaces was that two designs you can only reach by relaunching are two products,
not one — and the review that morning had already found the premise under the other
reason (below: the shipped surface was never DPI-aware, so the two could not share a
process). Both reasons gone, the pattern is built, at the one seam that already
existed.

**`main()` runs a loop.** It builds the class for the chosen design, runs `mainloop()`,
and reads `switch_to` when that returns: `None` is a quit, a name is a switch, and the
loop builds the other class **around the same session, the same hotkeys, the same
`on_send`**. Each surface grew `switch_design(name)` — store the preference, name the
successor, hand the window back — and `detach()`, which is `quit_app` minus three lines:
the session is not closed, the hotkeys are not stopped, the fonts are not unloaded,
because the next surface needs all three. What survives the press is everything that was
never the window's: the draft, the thread, the workspace, the mode, the chord. What does
not is the window, an open panel, and the arm — `detach` pauses an armed session on the
way out, because a microphone left open under a surface that is not pumping it is the
"chord never pumped the session" failure of the same day, and the new surface starts
disarmed.

**Measured on the real desktop through the real menu rows**, both directions: one
`Session` object across three surfaces, the draft intact on the far side, `main`
returning 0. Two facts the episode settled: a second `tk.Tk` in one process is fine
once `_load_fonts` is idempotent and the old window's `after` callbacks are cancelled
before the new interpreter pumps the same thread; and a menu row may destroy its own
window, because Tk on Windows dispatches a popup's command after `tk_popup` returns —
which is why the shipped Quit row was always safe.

**Reopens if** a third surface ever arrives — the loop is written for two names, and a
registry is the answer then, the way a fourth mode wants a mode registry.

### 2026-09-04 — One glyph language, and the colours stay where their decisions put them

Side by side, the two surfaces read as two products before they read as two layouts:
the shipped row's gear was a filled body with a hub punched out in the background
colour, its speaker a filled wedge, its marks 2 px strokes in 16 px boxes; the compact
pill's mic, folder and copy were 1.4 px round-capped strokes in the canvas's language
(`design/compact/gen.py`). The owner asked for one product, and the icons were the most
visible seam.

**`flow/glyphs.py` is the one hand.** Every glyph both surfaces draw — mic, folder,
copy, close, search, gear, speaker, the three mode marks, and the command marks — is a
pure drawing function in the compact canvas's language: strokes only at one weight
(`STROKE = 1.5`: 1 px on an aliased Tk canvas, antialiased under GDI+, 4-5 px at 300 %),
round caps, no fills except a dot the stroke's own size, a rounded rect built from arcs
and lines so it renders the same through `GdiCanvas` and Tk. `ui.py`'s `_gear`,
`_speaker`, `_mode_glyph` and `_glyph_*` keep their names and delegate, so the eighteen
`tag_bind` sites and the tests that name them are untouched; the shipped mic and the
compact mic are now literally one drawing.

**What did not change is colour.** The shipped marks carry the four canvas hues and the
row's gold/cyan/pink because the owner insisted on them ("this is what you build, this is
what you promise", the 2026-09-01 coloured-marks commit), and the compact pill is
monochrome because its canvas is.
The language unifies shape and weight; the hues stay with the decisions that chose them,
and `glyphs.py` takes colour from its caller for exactly that reason.

**Reopens if** the compact surface becomes the only one (one-surface.md) — then the
shipped hues have no row to live on, and the question of whether the compact panel's
chips want a hue is a fresh one.

### 2026-09-04 — The shipped surface renders at native resolution too, without the port

Two questions had been travelling as one, and separating them is the decision.
*Composite this surface with GDI+* is blocked by the text editor inside it (see
above) and by its item-based hit testing. *Render it at the display's real
resolution* is neither of those things, and it had been left undone because
`flow/ui.py` was **already claiming to do it** and silently failing.

`_dpi_aware` called `SetProcessDpiAwarenessContext(-4)` with no `argtypes`. On
64-bit Windows ctypes then passes a 32-bit -4 where a pointer-sized
`DPI_AWARENESS_CONTEXT` is wanted, the handle arrives truncated, and the call
answers **0** — and a *return* of zero is not an exception, so the two fallbacks
underneath it never ran either. Probed on the 300 % machine: return 0,
`GetDpiForSystem()` 96, reported scale 1.0. The process was DPI-*unaware* for the
whole of the surface's life: Windows told it the screen was 1280×720, it drew a
third-size pill, and the compositor stretched the result by three with a bilinear
filter. **That stretch was the softness**, and it was also the magenta fringe —
`-transparentcolor` keys an exact colour, and a bilinear filter blends that colour
with its neighbour along every edge the key has. `paint.make_dpi_aware` is the
same call with its argument declared, which is where the bug was found first.

**The conversion is `ui_compact.py`'s rule, moved to the canvas.** Every size in
`flow/ui.py` stays in design pixels; `SCALE`, `dev()` and `design()` convert where
a number meets Tk geometry or a Win32 rectangle, and `paint.ScaledCanvas` — a
proxy that multiplies coordinates, widths and pixel-sized fonts on the way in and
divides `bbox`/`coords` on the way back — stands at the one seam every drawing
call already passes through. That is what makes this a change nobody has to
remember: the next `create_line` written in this file is correct by default.
Point-sized fonts are left alone because Tk's own `tk scaling` already carries
them — 3.996 aware against 1.333 unaware, measured. At 100 % nothing is wrapped
at all, so a Mac and a 1:1 display run the code they ran before.

**Hit-testing is why this works where compositing does not.** The items are real
Tk items at real device coordinates, which is where the mouse is — so the eighteen
`tag_bind` sites and the item-based hover are untouched, and the interaction-layer
rewrite the port needs is not needed here.

Photographed, 32 shots, the same walk: the fringe is gone, the type is sharp, and
the chips and marks are where they were. Three converse-mode panels came out one
body line taller, because a line of the note font measures 14.33 design pixels at
288 dpi against 14 at 96 and `_settled_h` snaps to whole lines — the honest
measurement, and more room rather than less.

**Reopens if** a window is dragged between monitors of different scales. The
factor is read once at construction, as the compact surface reads its own;
per-monitor-v2 sends a `WM_DPICHANGED` that neither surface listens for yet, so
until then a dragged window keeps the scale it was born with.

### 2026-09-04 — GDISCALED does nothing for a Tk surface, measured

The compact surface renders at native resolution (see above); the shipped one
cannot **be composited**, because `flow/ui.py` hit-tests through canvas items —
eighteen `tag_bind` sites plus item-based hover — and a `GdiCanvas` has no items
to bind to. Porting it means rewriting its interaction layer across 7 400 lines
with ~1 400 tests pinned to it, which is its own piece of work. (Native
*resolution* turned out to be a separate question with a separate answer — see
the entry above, taken the same day this one was.)

`DPI_AWARENESS_CONTEXT_UNAWARE_GDISCALED` looked like the cheap middle: a
context that leaves a process's coordinates virtualised — so no constant moves
and no hit test shifts — while Windows renders its GDI drawing at the display's
real resolution. One line, no risk.

**It changes nothing here, and that is measured rather than guessed.** The same
pill was photographed under both contexts on a 300 % display and the two PNGs
differ in **zero of 293 040 pixels**. `SetProcessDpiAwarenessContext` returns
success; Tk simply does not render through the GDI paths the context uplifts —
it draws into its own offscreen pixmap and its text with its own rasteriser, so
there is nothing for Windows to re-render at native DPI.

The function is not kept. A tested helper nobody calls, documenting a benefit
that does not exist, is worse than this paragraph — and the paragraph is the
thing that stops it being tried a second time.

**Reopens if** Tk is ever built against a backend that does draw through GDI,
or if the shipped surface's canvases move onto `GdiCanvas` — at which point the
question is answered by the port and not by a context flag.

### 2026-09-03 — The compact design keeps the tray, against its own canvas

`Workspace.dc.html` says "There is no preferences window and no tray menu", and the
decision is to keep the tray anyway. The canvas's argument is aesthetic; the tray's
is that **it is the escape hatch if the pill is ever dragged somewhere unreachable**
— a wordless 120 px capsule with no menu bar and no taskbar presence, parked
somewhere the user cannot find, is a Flow that cannot be reached, configured or
quit except through Task Manager. That is invariant 4 in a new place: hidden must
not mean gone. **The icon goes up at launch, and the pill's menu is untouched** —
`_start_tray` in `flow/ui_compact.py` raises it in the constructor, and `Show Flow`
/ `Quit Flow` live there. That is the second half of this decision, taken the same
day it was first written the other way round: the menu had grown Hide to tray and
Quit rows, and the owner's review of the built surface was that the right-click is
the artboard's menu and nothing else. Both halves survive, because the reason for
keeping the tray was never that it needed a row on the pill — it was that there has
to be a way back that does not depend on the window you have lost. A row on that
window was the one place the hatch could not be. The canvas's "no tray menu" line
is superseded; its menu drawing is not, and is now matched exactly.

**Reopens if** the tray ever becomes the *only* way the compact surface is used —
an escape hatch used daily is a design that failed somewhere else, and the answer
then is to fix the somewhere else, not to remove the hatch.

### 2026-09-03 — A failing CLI's reason comes from whichever stream it used

`_invoke` read **stderr alone** on a non-zero exit, on the stream discipline this module
documents and measures at the top: the answer on stdout, the banner and prompt echo and
token accounting on stderr. That discipline is real and it holds while a CLI is
*working*. It does not hold when one refuses.

Measured here, 2026-09-03, claude 2.1.248:

    claude --safe-mode -p   ->  exit 1
                                stdout: "Not logged in · Please run /login"
                                stderr: ""

So an ask with a logged-out claude reached the card as `ask failed (claude exited 1: ;
then kiro-cli exited 1: Not logged in. Set the KIRO_API_KEY environment variable or run
kiro-cli login first.)` — the only CLI that explained itself was the *fallback*, and the
line the user could act on for the CLI they actually run was thrown away between the
colon and the semicolon. **A refusal that prints an empty reason is worse than a silent
one: it looks like it said something.** That is P2 failing in the one place it is hardest
to notice, because the note is there and merely says nothing.

`_why(err, out)` takes the first non-blank line of stderr, and stdout only when stderr
had none. **stderr keeps first place** for two reasons and not one: it is where a CLI
that separates its streams puts the error, and a CLI can exit non-zero having already
written a partial answer to stdout — repeating the head of that answer as the diagnosis
would be a fabrication, which is worse than the blank it replaces. Bounded to one line
and `_WHY_CHARS`, because some CLIs print a stack trace and a panel is not a terminal.

**Reopens if** a CLI is found that writes its real error to stdout *and* a partial answer
alongside it, which is the one shape this ordering cannot get right. The fix then is
per-CLI knowledge on `Cli`, not a cleverer heuristic here.

### 2026-09-03 — The mic view: a controls-free pill, and why it is a view and not a mode

Push-to-talk is a gesture with no decisions in it — hold, speak, release, and the words
are pasted — and every control on the pill row is a decision it never asks for. So the
row drops to what the gesture actually needs, in **two frames inside one 90 px box**
(`MIC_W`, against 400 for the narrowest panel): at rest the focused app's name and the
mic glyph, and while the chord is held the level bars and nothing else. Off by default,
one checkbutton under Settings, and offered only while the chord is the hold gesture.

**Two frames rather than one row that dims parts of itself**, because the question
changes with the gesture. Before the hold it is *where will these words go* — which is
the one mistake a hold can make that it cannot otherwise see — and during it there is
exactly one question, *is it hearing me*, to which a mic glyph and an app initial are
answers nobody is asking for mid-sentence. A resting meter is the same waste in the
other direction: a control's worth of pixels reporting a level nobody is producing.

**One width across both**, and the arithmetic made that free: the meter plus `PAD`
either side, and the name slot plus the glyph plus `PAD` either side, both come to 90.
This was drafted with two widths and an argument for why they were not the 205 -> 420
jump of 2026-08-09; the numbers made the argument unnecessary, which is the better
outcome. The press swaps what is drawn inside a box that does not move.

**The name, not an initial.** The first cut showed one character on the reasoning that
the slot only has to catch the wrong-window mistake. It does not catch it: `C` is Code,
Chrome, Claude and cmd. The row is small enough to say the word, so `MIC_NAME_W` is 50 —
six pixels wider than the full row's `APP_SLOT_W`, because here nothing competes for the
line — and `app_label` and `APP_NAME_CHARS` are the same rules the full row uses.

The frame is `Pill.mic_talking`: the chord hold (`_ptt_since`) or the pill's own
press-and-hold (`_press_talking`), and deliberately **not** `_ptt_wait`. That is the
decode still running after the key came up, and nothing is being captured during it — a
meter left up there is the same false "hearing you" `_flatten` exists to kill. The
release falls straight back to the resting frame and the words arrive by paste when they
arrive. For the same reason the waiting dots are drawn in neither frame: there is no
resting meter for them to stand in for, and the mic glyph already carries `accent`.

**It is a view, not a mode, and that is the load-bearing decision.** `flow/session.py` is
untouched: it emits exactly the events it emits without this, and `Pill._pump_events`
draws fewer of them — `draft` and `partial`, and nothing else. That is what makes "no
impact on the existing behaviour" structural rather than a promise, because there is no
branch in a session route to get wrong. If one is ever needed, the design is wrong and
not the file; `tests/test_mic.py` asserts both halves, against the source and against a
scripted drain whose session-side calls are identical either way.

**The paste is the existing paste-on-release.** Nothing here makes words arrive sooner.
Optimistic paste — paste the partial, reconcile with the final — stays rejected for the
reason already on this record: a paste cannot be taken back in a terminal.

**The hard part was the note.** With no panels there is nowhere for a refine's commentary,
an unreachable CLI or an unverified-CLI line to land, and swallowing one would make this
the only place in Flow where a refusal is silent (P2). Because this is a view, it can grow
back to the full pill for that moment and shrink again **with no state change**:
`Pill.mic_view` is a property that reads whether a surface is up, so the grow-back is
`Bubble.note` calling `surface` on a hidden bubble — one gate, only under the view — and
the shrink is that surface going away. Nothing is entered and nothing has to be unwound,
which is the difference a mode would have made and the argument for not building one.

**Placement is free here, and only here.** `PLACES` has two entries because the pill
anchors a stack that must fit a 400/480/580 px panel on whichever monitor the pointer is
on; this row anchors nothing, so it persists an (x, y) instead (`profile.mic_at`, set by
dragging the thing itself, saved on the release rather than per motion event). Re-clamped
against `_work_area` on the way out, because the answer is per monitor and the profile is
not: a position saved on a display that is no longer plugged in must land somewhere
visible.

**The sent card is the route that had to be found by using it.** A release ends in
`_pump_talk` calling `Pill._send`, and `_send` put a sent card on screen for words that
had *already* been pasted — so the panel opened on every single utterance, and it opened
through the one door that is not an event and that `_pump_events`' gate therefore never
saw. On the full row that card is the record of what was sent; under this view the record
is the words now sitting in the app whose name the row was showing a moment ago. Gated.
The failure branch is not: a paste that failed or could not be guaranteed still opens the
panel and still flashes, because it is the one thing here that cannot be read off the
other window.

**The grow-back needed a way back, and two doors needed closing.** Found by running the
app rather than the suite, which had asserted the shrink by calling `hide()` by hand:

- *A note that grew the panel back never left.* Nothing hides a surfaced note — on the
  full row it lands on a panel that was already up and the next draft clears it, and here
  there is no next draft. One line from a settings row left the pill 400 px wide for as
  long as Flow ran; measured at twelve seconds and still up. `Bubble.tick_note` gives the
  row back after `MIC_NOTE_SEC` (7 s, longer than the sent card's 4 because that is a
  receipt for something the user just did and this is a line they did not ask for),
  stamped only where this view surfaced it, and dropped the moment the panel has a second
  reason to be there.
- *Progress opened a panel.* `tick_activity` surfaces the bubble for a wait with nothing
  else on screen, which is right on the full row and wrong here: the model load opened a
  400 px panel on every launch and held it for the eight seconds the load takes — 90x34 at
  0.76 s, 400x98 at 1.07 s, back at 9.52 s from a cold start. The grow-back is for a
  *refusal*, and an activity is the opposite: the mic glyph already carries that state in
  its colour and there is nothing to act on. It declines to *open* one; a wait already up
  is left alone, and a note arriving during a load still surfaces.

**Reopens if** the view needs a fourth thing on the row — the honest answer then is that
the gesture has grown a decision and the full row is the surface for it — or if the
grow-back is reported as jarring rather than as the panel doing its job, in which case
what changes is the animation, not the state model.

### 2026-09-03 — A Windows-only module must still be *importable* everywhere

The macOS CI leg had never been green, and one line was the whole reason. `flow/tray.py`
built its window-procedure callback type at module scope — `ctypes.WINFUNCTYPE`, which
exists only on Windows — and `flow/ui.py` imports `tray` unconditionally. So the failure
was never "no tray icon on a Mac": it was **208 errors, every test that touches
`flow.ui`**, all raised before a line of either module could run.

Everything else in that file was already right. `available()` says "Windows-only by
construction" and returns False off Windows, and every other Win32 call sits inside a
function, reached only after that check. The rule the file was missing is the one this
entry records: **a platform-specific module may refuse to work anywhere else, but it may
not refuse to import.** Import is what other modules depend on; capability is what
`available()` is for, and conflating them turns one unavailable feature into a dead test
suite.

Fixed by defining `_WNDPROC` and `_WNDCLASSEXW` under `sys.platform == "win32"` and
nothing else. A `getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)` fallback was refused
though it also imports: it manufactures a callback type with the wrong calling
convention and stores it under the right name, moving the crash somewhere harder to
find. Off Windows the names are absent, because off Windows nothing may use them.

`tests/test_tray.py` re-imports the module under a patched `sys.platform` and asserts
both halves — that it imports, and that the Windows-only names are absent rather than
present-and-wrong. Asserted by running the file top to bottom rather than by reading its
source, because "this imports on a Mac" is not a claim source-scanning can settle. It
fails against the old module, which is the only reason to trust it.

**Reopens if** a second platform-specific module appears: the guard is per-file today,
and a third would argue for a shared idiom rather than three spellings of it.

### 2026-09-01 — The compact pass: the marks move to the pill row, and everything else pulls in

Decided from a measured survey and the surface screenshots (`scripts/shots.py`), after
the felt-latency pass the same day. Two numbers made the case: the idle pill row was
420 px wide with ~150 px of nothing between the meter and the icons, and a three-line
draft sat inside ~178 px of panel of which 108 px was furniture — 34 of it a band that
existed only to hold four 26 px marks.

**The marks live on the pill row** (`Pill._draw_marks`): right-anchored against the
three icons, laid out right-to-left so the rightmost keeps a fixed address whatever
the set is — the argument the corner cluster already made, kept. The bubble and the
card publish their secondaries (`_marks`) and draw only the primary at the foot; the
pill binds each tag once and dispatches through the surface's live list at the click,
so a repaint never rebinds and a Copy that means a different answer is one binding
reading a different list. The hover word goes in the label slot on the right (`REFINE`,
`COMMAND`, `NEW CHAT`): a tip drawn above a 34 px row would be clipped by its own
canvas, and the state word is the one thing on the row that is already text.

**What moved, in pixels.** `PILL_H` 40 → 34; `ICON_SIZE` 16 → 14 and `ICON_GAP` 12 → 8;
`APP_SLOT_W` 72 → 44; `METER_X` 40 → 30; label gap and pad 12 → 8; the label's +.1em
tracking retired (7 px, spent on the marks); `PAD` 14 → 10; `CHIP_H` 26 → 22; marks
20 px in the row, glyphs still on their 16 px grid (`MARK_GLYPH`); `PANEL_MIN_H` 96 → 64
and `CARD_MIN_H` 120 → 80; `PANEL_MAX_H` 183, on the snap grid (`PANEL_MIN_H` + 7 lines)
so the ceiling is a height `_settled_h` can land on; `FONT_BODY` 14 → 13 px, which
measures the same 17 px line, so `BODY_CHARS_PER_LINE` is 64 at the 380 px column;
`PANEL_R` 18 → 12 and chips at `CHIP_R` = 11; `PANEL_WIDTHS` 420/520/640 → 400/480/580;
the help sheet at 520 px, 17 px lines and 6 px gaps, ceiling 1 090 from a measured 1 075.
The sent card no longer reserves the empty band, the activity row shares the note's
line when there is no note, and the elided count is back on a line of its own above
the draft (the band it shared is gone; the body gives that line back at the ceiling).

**Send and Ask are glyphs, and the CLI's name took the app slot** (same day, from a
screenshot of the converse card). `>>` for Send in the hearing green, an agent for Ask
in the card's violet, the word as a tooltip above the chip and the countdown as digits
beside the glyph; `Done`, `Cancel` and `Bring it back` keep their words. The converse
marker had been a 6 px name under the mic, and a 34 px row has no room under the mic —
so the app slot says where the words go in both modes: the window in dictate, the CLI in
converse. A mark on the row says its word twice on hover: in the label slot, and as a
tip at the foot of the panel above it, since the row's own canvas would clip one.

**Why 400 and not 360.** The first proposal was 360/440/540. With the marks on the row
the floor is the row's: app slot, mic, meter, four marks, three icons and the label sum
to ~393 px at these sizes, and `tests/test_compact_pass.py` adds them up against the
narrowest width so the floor cannot drift below the marks again. Reopen if the row
ever has to carry a fifth mark, or if the app-name slot at 44 px proves too short for
what people actually dictate into — the slot, the meter's bar count and the label's
pitch are the three places the row can still give.

### 2026-09-01 — The felt-latency pass: what the trace said, what moved, and what did not

Every number here is from this machine's own `~/.flow/diag.jsonl` (6 442 decode records,
GTX 1070, `large-v3` on CUDA) or from a measurement taken the same day.

**Where the time went.** Partials p50 **795 ms**, p90 1 357 ms. Finals p50 **1 523 ms**,
p90 2 640 ms — and finals for utterances under three seconds still p50 823 ms, because
Whisper pads every input to a 30 s mel window and the encoder costs the same for one word
as for twenty. The final queued behind whichever partial was running (one decode thread,
no cancel). With the profile's `toggle` gesture the spoken send word was a second
utterance in full: 800 ms hangover plus ~800 ms decode, 1.6–2.5 s from "boom" to the
paste. Everything else on the release path — three 30 ms frame quantisations, a mic
reopen per hold (111–266 ms to the first block), two `profile.save()` and three
`Diag.write()` calls on the UI thread, the paste itself at 1–3 ms — summed to well under
a tenth of the decode.

**What moved, and the bar for each.**

- *The partial tier on the GPU is `small` again* (`asr.CUDA_PARTIAL_MODEL`). The
  one-model decision of 2026-08-05 bought "no partial→final rewrite" at 795 ms a partial;
  a partial that lands eight tenths of a second late is a caption, not a preview. Finals
  are unchanged. Reopen if the rewrite on accented speech is reported as worse than the
  delay was — the trade is stated in `asr.py` beside the constant.
- *A final makes the running partial stale* (`DecodeWorker._partial_stale`); a
  `cancellable` transcriber stops between segments, any other's result is discarded on
  arrival.
- *The send word fires on the silence after it* (`Session._hear_trigger`,
  `TRIGGER_QUIET_BLOCKS` = 3, `TRIGGER_MAX_SEC` = 3): the partial already heard it; ~200
  ms of quiet after a short utterance spends it without a final. Reopen if a trigger ever
  fires inside a sentence — the quiet requirement and the length cap are the two knobs.
- *The release stops reading, not the stream* (`MIC_LINGER_SEC` = 60): the next hold
  inside a minute captures from the press rather than from 111–266 ms after it. An open,
  unread stream is the idle unload's posture already; if that is ever not acceptable for
  hold mode specifically, the constant goes to zero and `talk_end` is what it was.
- *A 5 ms clock for the gesture* (`Pill._fast_tick`, `FAST_TICK_MS`), only while a hold
  or a paste wait is in flight, and `timeBeginPeriod(1)` for the process so `after()`
  means what it says on Windows' 15.6 ms timer.
- *Nothing writes a file on the frame that pastes*: the trace appends from its own thread
  (`Diag(background=True)`, bounded, flushed at close), and the profile save is owed by
  the routing frame and paid by the next (`Session._pump_saves`).
- *The pill repaints only when something it draws has changed* (`Pill._draw_key`). It
  rebuilt ~50 canvas items every 30 ms while idle — and `_row_icons` called `tag_bind`
  three times a frame, each a Tcl command Tkinter never frees (verified against
  `Misc._bind`): ~100 leaked a second for the life of the window. Bound once now, and the
  bubble's `draft` tag the same.
- *One partial render per frame, the newest; the draft body's layout and the card's
  answer layout are cached against their inputs; `place()` only when the band changes;
  the pointer's monitor is polled every fourth frame.*
- *Startup*: the voice enumeration (two PowerShell starts, now one, and off the path),
  the CUDA probe (310 ms, now on a thread after the pill), `sounddevice` imported on
  first use (172 ms), and `record_identity` ten seconds later rather than beside the
  model load. Pill-on-screen loses roughly a second on a stock machine.
- *A warm decode after each model load* (`WhisperTranscriber.warmup`), so the first real
  decode is a decode and not cuDNN's autotuning.

**What did not move, and why.** `FINAL_BEAM` stays at 5: on the three `.bench` reference
clips `large-v3` decodes 2.0 s of audio in 764 ms at beam 5 and 722 ms at beam 1 — the
padded encoder is the floor and the beam is noise beside it. Optimistic paste (paste the
last partial on release, reconcile with the final) was designed and not built: a paste
cannot be taken back in a terminal, and with the cheap partial tier the residual wait is
the final itself. **That floor is the engine's**, not this code's: FluidVoice on this
same machine runs NVIDIA Parakeet TDT 0.6B v3 (a q8 GGUF through parakeet.cpp with a
CUDA runtime), whose log shows ~500 ms per utterance and a 390 ms model load, and a TDT
decoder does not pad to 30 s. A Parakeet tier behind the `Transcriber` seam is the next
latency decision and is its own entry when it is measured, not this one.

### 2026-08-15 — The interpreter is pinned, and `trusted()` stops asking it what "absolute" means

A venv built on **CPython 3.14.7** ran the suite seven red; **3.12.13** ran the same tree
green. `ntpath.isabs("/x/pwsh")` is True on 3.12 and **False on 3.13+**, where a single
leading slash is correctly read as "the current drive" rather than as a location — and
`refine.trusted()` calls `os.path.isabs`. So seven tests that mocked `shutil.which` with
drive-less fakes had their declared CLI refused, resolved nothing, and left a mocked `Popen`
untouched. That is the Linux leg's failure of 2026-08 exactly (`tests/cli_env.py` records
it), arriving this time from the interpreter instead of from the platform. `requires-python`
allows `>=3.12`, so this was reachable by any user who let `uv` pick.

**The tests were wrong, not the code.** A fake path has to survive the predicate that will
judge it, and "absolute" is not a property a literal carries by looking like one.
`cli_env._FAKE_DIR` had already made that argument and then hedged it, choosing by asking
`os.path.isabs` — the same guess, one step closer. It asks `refine.trusted` itself now, and
`fake_exe` is the single spelling of "where a declared CLI pretends to live" across
`test_refine`, `test_voice` and `test_main`.

**But `trusted()` had the hole 3.13 closed by accident, and it was live on the version this
project pins.** Measured here: `trusted(r"\codex.EXE")` returned that path on 3.12.13 and
`None` on 3.14.7. A rooted path with no drive is `.\codex.EXE` one directory up — it names
the root of whichever drive the process is on, which `--cwd` hands to the user's project and
never to this code — and the cwd rule cannot catch it, because a drive root is not the
working directory. So the function states the rule with `splitdrive` rather than inheriting
it: the same answer on every Python. A security predicate whose answer arrives from the venv
is not a predicate, which is the general form of this and the reason it is written down.

**And the development interpreter is declared.** `.python-version` holds `3.12` — what CI
installs and what the README promises `uv` fetches — so `uv sync` builds one venv rather than
whichever the machine had. `requires-python` deliberately stays `>=3.12`: the pin is for
reproducibility, not a claim that 3.13+ is unsupported, and the suite is green on both.

**Reopens if** development wants a newer interpreter — the pin is one line, and what makes
moving it safe is that both versions are green today. The gap this leaves is named rather
than closed: **nothing runs the suite on 3.14**, so the next divergence is found by whoever
builds a venv without the pin. A second CI leg (`windows-latest` at 3.14, ~35 s) is the
answer if that happens twice; one occurrence is not yet evidence of a pattern.

**Update 2026-08-15, the same day:** the leg exists — the owner chose not to wait for a
second occurrence. `ci.yml` now runs `windows-latest` twice, 3.12 and 3.14, the second
named in the workflow for what it is: one leg past the pin, so the next divergence is
found by a machine that runs on purpose rather than by whoever builds an unpinned venv.

### 2026-08-09 — The idle pill goes 168 → 205, because the bar label is worth more than the mock

§02 of the v2 design gives the pill a status word — `Bar label · Plex Mono 11 · +.1em` —
and §03 heads its idle mock `168 idle`. Those two do not both fit. At 11 px mono with
`.1em` tracking, `LISTENING` is 71 px; a 168 px pill has 110 px for the meter and the
label together, and twelve bars need 70 of it. The spec's own HTML resolves this by
making the meter `flex:1`, so a longer word simply eats bars: at `LISTENING` there is
room for six of the twelve.

Decided: **the pill widens, the meter keeps all twelve bars, and the label gets a slot
reserved at its widest word.** The meter is the instrument that answers *am I being
heard*; one that halves the moment you start speaking is a worse lie than a wider pill,
and it fails in exactly the state the meter exists for. Reserving at the widest label —
rather than fitting the current one — is the rule §07 already states for the Ask chip's
countdown numeral, and for the same reason: a fitted slot moves the meter's right edge
on every state change. `PILL_W` is now derived from its parts (`METER_X + METER_W +
LABEL_GAP + LABEL_SLOT_W + LABEL_PAD`), and `LABEL_SLOT_W` is computed over the label
strings themselves, so adding a longer one widens the pill instead of silently drawing
through the twelfth bar.

The cost, stated: the all-day footprint grows 37 px, against a redesign that explicitly
protected it ("within a few pixels of today's 152×40"). What makes that acceptable is
where the pixels land — `_sync_dock` pins the right edge, so the pill grows leftward,
which is the direction it already grows every time a panel docks to it. Nothing moves
under a hand that was already aiming at something.

**Reopens if** the owner reads 205×40 as too much desk. The fallback is not a narrower
slot but shorter words — the label set is one dict, and dropping `LISTENING` to `HEAR`
buys back 35 px without touching the meter.

### 2026-08-08 — Listen joins the menu: a third control, for consoles that keep the keyboard

Reported from the desk: working inside a Hyper-V console, the guest owns the keyboard,
so the arm hotkey never reaches Flow — and the mouse still does. The pill click toggles
capture there already, but it is the one control in the app with no words on it, and
the welcome card that says what it does is shown once.

Decided: **Listen / Stop listening** is the first row of the right-click menu, running
the same `_toggle` as the pill click and the hotkey. It is knowingly a third control
for one action — the argument that kept "Was a command" off this menu — but that
refusal was about severing a control from the utterance it acts on, and Listen acts on
the microphone, which is everywhere the menu is. The label names the flip, as the mode
toggle's does; first row, because it starts the cycle the rest of the menu acts on.

Reopen bar: none. A row costs a row, and the menu's stall budget (§9) is unchanged by
one entry.

### 2026-08-06 — Four from one screenshot set, and a fallback that had never once fired

Five observations from one converse session, reported together. Four were real defects and
three of them shared a shape: the app knew something and did not say it.

**The fallback chain was unreachable on a timeout, which is the only failure that ever
happens.** AGENT-09 gave the walk one deadline sized `max(timeout, largest floor)` — the
size of a *single* call — so the first candidate could spend all of it and a timeout left
nothing for the second. That was known and defended: a genuine hang is one of four failure
modes, and the other three cost milliseconds. **The trace says the frequencies were
backwards.** Every ask failure in `~/.flow/diag.jsonl`, 11 of 11 across five weeks, is
`reason:"timeout"` at ~20.3 s with `provider:null`, against 39 successes spread over all
three CLIs. The rare fourth case was every case, and with codex, claude and kiro-cli all
installed and answering — 14.9 s, 19.2 s, 13.8 s when run directly — the fallback had never
rescued a single call. Reproduced on the real functions with two fakes at a 3 s budget:
`hangs timed out after 3s; then no time left to try answers`, 3 156 ms, no answer, while
the second CLI would have answered in 50 ms.

Decided: the budget covers the candidates it has to walk — each one's own wait, plus the
`ABANDON_SEC` reap an abandoned call costs. The half of AGENT-09 that stands is the half
about *division*: the per-call wait is still the user's number and is never shared out,
because shortening every call turns a slow but working codex into a failing one. The bill
is stated rather than hidden — at the shipped defaults a walk where nothing answers is
20 + 5 + 20 + 5 + 60 = **110 s**, so `--cli-timeout` is how long any one CLI may take, not
how long Ask may take. The owner took that trade on being shown both numbers. *Reopens if*
a real session waits out the full walk and the owner would rather have had the failure at
20 s — the fix then is a per-pool ceiling, not a return to a budget the size of one call.

**A fallback that rescued a call left no trace of the rescue.** `_invoke_any` dropped every
earlier reason the moment a later CLI answered, so a codex timeout saved by kiro-cli was
indistinguishable from a run where codex was never installed — in the note, in the trace,
everywhere. That is invariant 5 read from the other side: a refusal is not silent because
something else eventually said yes. `skipped` is now carried out to the session, which
names it in one sentence ("answered via kiro-cli, after codex timed out after 20s") and
records the categories in the trace. It is an out-parameter rather than a third return
value because the two-tuple is unpacked at fifteen call sites that do not care.

**kiro-cli's tool narration was rendering as the answer.** The cleaner was built on a
2026-08-02 capture taken from a prompt that ran no tools, and "the marker is on the first
line only" is not a property of the output — it is a property of that prompt. Re-measured
2026-08-06 in a real workspace: kiro-cli prefixes *everything it says* with `> `, so with
tools the old strip took the marker off the preamble and handed the card 350 characters of
grep receipts above the answer. The obvious repair — cut at the last marker — passes that
capture and breaks `test_an_angle_bracket_inside_an_answer_survives`, an answer that quotes
a shell line. So the landmark is the narration itself, matched as a shape the way the
Credits line already is: everything up to the last tool receipt is the CLI talking about
its own work. It decides where the answer began and never removes a line from inside one.
1 145 chars → 359 on the live call. *Reopens if* an answer about kiro-cli's own output gets
cut short — the fix then is asking the CLI for machine-readable output, not a cleverer
shape.

**A conversation on screen was larger than the conversation the CLI was given.** Converse
inherited `refine`'s 1 500-character context budget, and that number's whole justification
is about rewrites: enough thread to know what "the other endpoint" refers to. A
conversation *is* its context, and P9's card renders every turn — so a constant sized for
disambiguation was deciding how much of a visible conversation the CLI could remember, and
replies are stored as turns too and are the longer half, so every answer evicted a
question. Rebuilt from the owner's own session: five turns on the card, 1 765 characters,
three of the four prior turns sent. The CLI then answered "I only have this conversation,
which started with a question about a step-by-step plan" — an accurate report of what it
was handed, read as amnesia inside one session. `ASK_CONTEXT_CHARS = 8 000` is a separate
number from the rewrite's, still under half the 20 000-char store so R8's bound holds, and
**the cut now says so when it happens**: the silence was the worse half. *Reopens if* a
session outruns 8 000 in ordinary use — per-workspace CLI session resume is the better fix
and is still unbuilt, blocked on `codex exec resume` rejecting `-s read-only`.

**"nothing to send - the draft is empty", under a chip that says Ask, at a card showing
five turns.** Not a defect in the refusal — the draft really was empty — but three names
for two things, and it read as Flow denying the conversation it was displaying. Converse
now says "nothing to ask - say a question first".

The fifth observation is unresolved: the filler dropper ate "Thank you.", and separately a
10-character "Thank you." reached the CLI as a question and cost 3.2 s and a thread turn.
Left open pending the owner saying which of the two they meant.

### 2026-08-06 — An answer that outlives its mode is held, not dropped and not forced

Reported from a screenshot: a dictate draft with the conversation card standing behind it.
The sequence was ask in converse, clear, switch to dictate, start a new draft from the
clipboard — and the CLI, still working, answered several seconds into a mode that had
moved on. `Pill._swap_surfaces` promises exactly one window is up afterwards and that was
true when it ran; the reply branch then reopened the card on top of the bubble, from
behind, with nothing on screen explaining it. The owner's words were **"both modes got
activated"**, which is precisely what two windows look like.

**The defect was a comment that proved the wrong thing.** The branch read "converse only,
by construction: `Session.send()` returns "" in dictate mode and never asks". That is
true, and it constrains where a question *leaves*. It says nothing about where the answer
*arrives* — and between the two sits the whole 4-20 s the CLI takes, during which one
keypress changes the mode. A constraint on the send path was being spent on the receive
path.

**Decided: file it, do not raise it, and say so.** `ConversationCard.answer` takes
`surface=`; the text lands on the card whichever mode is up, and the window opens only
when the card is the surface that mode owns. In dictate the bubble gets `ANSWER_HELD`
instead, through `surface()` rather than `note()` because the case that needs the line
most is the one with nothing on screen to paint it on. Reading the answer costs one mode
switch: `_swap_surfaces` opens the card and it renders what it was given while down.

**Both alternatives were worse and both keep one window.** Dropping the answer at the mode
switch — the way `new_conversation` drops one at the operation id — throws away seconds of
CLI work and a question that is spent with them, for a user who switched mode to do
something else while waiting, which is the reasonable thing to do. Forcing the card up is
the reported defect. Holding is the only option that keeps the one-window rule *and* the
answer.

**Scope, taken with it:** `_tick`'s crash handler had the same bug in the other direction
— an exception in a converse frame surfaced the *bubble* over the card. It now goes
through `front`, falling back to the bubble, because the surface is a plausible thing to
have just crashed and a raise from inside that handler breaks the `after()` chain it
exists to protect.

The event drain moved out of `_frame` into `Pill._pump_events` to make any of this
testable. Nothing about it changed; it was unreachable without driving a real Tk frame,
which is why a routing rule with an invariant on it had no test to break.

Reopen bar: an answer held and then wanted *without* a mode switch — a chip on the bubble
that opens the card would be the smaller fix, and nobody has asked for one yet.

### 2026-08-06 — A voice from this decade, and the first output path that leaves the machine

Every voice Flow could speak with was from 2013, and no amount of installing better ones
changed that. The mechanism is worth recording because it closes off the obvious fixes:
Windows 11 installs Ava, Guy and Sonia as MSIX packages, each shipping a **complete and
valid SAPI token** — and then registers that token into `HKLM\SOFTWARE\Microsoft\Speech
Server\v11.0`, a hive that **does not exist**, behind an engine CLSID present in **no COM
store**. A registry-wide search for the token name returns nothing. WinRT `AllVoices`
returns the same six OneCore voices. There is no registry hack and no alternate API; the
voices are Narrator-only by construction. Measured against a machine carrying all three.

So: two optional engines, chosen per voice from one menu. `flow/piper.py` (`[voice]`) is
local neural speech. `flow/edge.py` (`[edge]`) reaches the natural voices through
Microsoft's service. R16 holds for both — they are extras, and a default install still
fetches three packages, the reading already applied to `[cuda]`.

**The part that is a real narrowing, taken deliberately.** `[edge]` is the first *output*
path in Flow that sends anything off the machine: the text of each spoken reply, to be
voiced. It was declined once on exactly that ground and then asked for again, which is the
bar this project sets for reopening. It ships because the alternative is not "a local
version of these voices" but "these voices, never" — they are on the disk and unreachable.
The narrowing is bounded and is stated in three places rather than implied: no API key or
account, no audio and no workspace path, and nothing at all unless someone has installed
the extra *and* selected one of its voices. `product.md`'s non-goal on cloud ASR is
untouched — this is not ASR, and audio never leaves.

**Two engines, two audiences, and neither is a stopgap.** The owner's framing when the
narrowing was confirmed, and it is the reason both stay: **most organisations will never
install `[edge]`** — a policy that forbids sending text to a third-party service forbids
this, whatever the guarantees around it — so **Piper carries the load**, and it has to be
good enough to be the primary engine rather than a fallback that exists to be replaced.
`[edge]` is for individuals, who can make that call for themselves and mostly will.

That is why the README leads with Piper, why `speak.py`'s module docstring lists it first,
and why effort spent on Piper's voice quality is not effort spent on a compatibility
shim. Reading `[edge]` as "the good one" and Piper as "the offline compromise" would get
the investment backwards.

**Reopen conditions.** (1) A local engine reaches the natural voices — then `[edge]` is
redundant and should go. (2) The service starts requiring a key or an account, which would
put it back under R9's flat prohibition rather than beside it. Note that neither is "Piper
turns out to be good enough": Piper being good enough is the plan, not the exit.

**The 2013 voices are hidden, not removed.** They vanish from the menu as soon as any
better voice is installed, and come back when none is — a default install has neither
extra, and dropping SAPI outright would leave it silent. Hidden is not withdrawn: `pick`
resolves against the full list, so a profile naming `Microsoft George` still gets it.

One bug worth keeping, because it was found by ear and not by a test. The first `[edge]`
build crackled continuously while the words stayed perfectly clear. A PyAV audio plane is
padded to an alignment boundary, so `bytes(plane)` returns more than was decoded — 1216
bytes for 576 samples, 64 bytes of stale buffer on every one of 133 frames — and all of it
was being written to the device. `edge.pcm` now slices to `samples * 2`, and
`TestEdgePadding` exists so it cannot come back silently.

### 2026-08-05 — The conversation should leave something behind: two verbs, one file

Converse mode answers questions now (below, part 1), and once it did, the mode grew a
gap nobody had specified: **a conversation worth having produced nothing that survived
it**. `Thread` holds what was sent, Recent holds the last twenty of everything — both in
memory, both gone on quit, and neither is a record of what the speaker judged worth
keeping, because neither was *chosen*. The owner asked for the chosen half: talk as long
as you like, mark the good parts as they go by, and have them at the end.

**This is the reopen on part 3 below, taken deliberately.** That entry says the words are
never stored and names the next shape as "an opt-in on-disk history, **never a default
one**". What ships is opt-in twice over rather than once: keeping a note is one explicit
act, writing the file is a second, and a session that takes a dozen notes and is never
told to wrap up leaves the disk untouched — asserted, not intended. The file lands in the
**workspace**, the folder the user already pointed Flow at, never in the settings folder.
Item 65's test that a whole session leaves that folder as it found it keeps passing, and
a second test now says the same thing about this feature by name.

Decided, five parts:

1. **Two verbs, and the shapes were priced before they were admitted.** `keep note` bare
   keeps the exchange on screen — the answer *and* the question that produced it, because
   an answer filed without its question reads a week later as an assertion from nowhere.
   `note that X` keeps dictated words. `wrap up` turns everything kept into one file.
   All three fire **0 times across the 580 real EdAcc utterances** (`command_bench.py`).
   A fourth was written and rejected by that same run: `remember that X` hit a real
   sentence, so it is not in the grammar, and a test pins its absence.
2. **The payload form is gated on an empty draft**, and that gate is the feature's one
   real risk closed. With a draft held, every word being said is going into it — "note
   that the API is deprecated" is a sentence somebody is dictating into a prompt, and
   swallowing it would take the words out of the thing they were being written into. An
   empty draft is exactly the state an answer arrives into, so the shape is unambiguous
   precisely where it is useful.
3. **Flow does not summarise the notes.** R9, not modesty: Flow never generates content
   on its own — it is the microphone, the editor and the courier (product.md). The
   document is what was kept, in the order it was kept, verbatim. It therefore needs no
   CLI, cannot hallucinate, costs no wait, and works on a machine with nothing on PATH.
   Somebody who wants the CLI's reading of it asks for one, which is an ordinary converse
   question and already works.
4. **The menu is the floor, and the reason is measured.** The card's chip row already
   runs to **377 px of `CARD_W`'s 420**; one more chip at its narrowest takes it to 433,
   off the card. So Keep and Wrap up are menu rows. The split that falls out is better
   than the row would have been: Keep is frequent and one tap, and Wrap up — the only act
   in this app that puts the user's words on disk — earns a deliberate two-step.
5. **No workspace, no file.** With nothing set there is no folder this app has any
   business choosing on somebody's behalf, so the notes stop at the card, where Copy
   already takes them. That is Lite's answer to the same question (the last inch is the
   clipboard) rather than a degraded version of it.

**Also settled here: P9's text, which LOOP_PLAN raised at the close of round ten and did
not take.** product.md still called converse mode a prompt workshop and scoped it to
"discuss and refine prompts only, nothing more" — written 2026-08-01, and made false four
days later by part 1 below, which removed `WORKSHOP` from the ask path precisely so the
mode would answer general questions. The mode has answered anything since; only the
document disagreed. Rewritten to say what it does.

**Three defects found by instruments, and two of them by the instrument built for this.**
Worth recording because in each case the written grammar was right and the *spoken* one
was not, which is the gap this product exists inside:

- **"keep note" decodes as "Keep node."** `selfdrive --only notes` failed on it the first
  time it ran, while the same words handed straight to the decoder came back correct —
  the padding and the gate are the difference. Admitted as a mis-hearing, but only where
  English will not carry a competing reading, because "keep node three drained" is a
  sentence and the first fix swallowed it.
- **"wrap up" decodes as "Wrap-up"**, 4 times in 6, because a two-word phrase with
  nothing around it is where Whisper reaches for the compound noun. It passed three
  selfdrive runs and failed the fourth. `follow[- ]?up` had already learned this.
- **A bare `note X` swallowed "note taking is not the same as listening"**, found by a
  new empty-draft adversarial set. The corpus could not have found it: EdAcc is
  conversation and contains "node" zero times in 580 utterances, so it scored the note
  grammar a perfect 0 whatever that grammar admitted. An absence of evidence was reading
  as evidence, and the fix was to write the developer sentences down where the harness
  runs them.

`command_bench.py` gained two columns for this: `MISROUTES` now counts the new kinds
(a grammar priced only on the kinds that existed when the harness was written scores
every new verb as free), and precision is measured against an **empty draft** as well as
a held one, since two of these routes are only reachable with no draft at all.

**And one in the harness itself, whose first fix was wrong and passed anyway.** Every
`Driver` loaded the decoder onto the GPU and none was ever released, so a full
`selfdrive` run exhausted CUDA around the sixth scenario. It presented as three
CLI-shaped failures with no CLI involved, and every affected scenario passed alone —
which is exactly what makes a leak read as flake.

The first fix closed each session between scenarios, and the suite went 62/72 → **73/73**,
which looked like proof and was not. `Session.close` gives back what `start()` took — the
microphone, the worker, the speaker, the preload — and deliberately **not** the models:
the path it was written for is quit, where the process is ending anyway, and the path
that does release them is R8's idle unload, which runs while the session is still alive.
Dropping the last reference does not help either, because CTranslate2 returns nothing on
`__del__`. Measured over four create/close cycles, `close()` + `gc.collect()` read
**+3870, +5179, +5195, +5219 MiB** — a plateau, not a release. The suite went green
because the plateau happened to sit under the ceiling for this mix of scenarios, which is
a different fact from the one the fix claimed.

Calling `asr.unload()` as well reads **+104, +371, +341, +357 MiB** over the same four
cycles, and the whole run now sits flat at its baseline scenario to scenario. **This is a
harness fix and not a product one**: the app runs one session per process and already
releases on idle (R8, `IDLE_UNLOAD_SEC`), while the harness is the only thing that builds
a dozen sessions in one interpreter. Three runs since: 73/73, 72/73, 72/73, the single
failure each time being the pre-existing `insert draft before release notes` decode
flake, which passes in isolation.

**Recorded because the near-miss is the lesson.** A green suite was taken as evidence for
a mechanism nobody had measured, and the number that would have caught it — GPU memory
after teardown — took four minutes to obtain. `measure-before-and-after` applies to
instrument fixes exactly as it does to product ones.

**Reopen bars.** If a user reports a sentence swallowed by a note verb, the payload form
loses its remaining ground and becomes bare-only. If a third mis-heard spelling of "note"
turns up, the list stops growing and decode-time command bias is the honest fix instead.
If anyone asks where their notes went after a crash, the buffer gets a periodic write —
and that, not this, is the point where the never-stored stance would actually be spent.

### 2026-08-03 — First contact: three users, one verdict, five roots, and a surface split

Flow met its first three outside users on v0.2.0 and all three reached the same
verdict: garbage. The verdict is earned, and it is not twelve bugs — every complaint
traced to five roots, each with a named mechanism:

1. **Ask answered nothing.** `session.WORKSHOP` told the CLI that every converse
   utterance was "a prompt they will hand to an agentic coding CLI… do not carry out
   the task it describes", from the most recency-weighted position in the prompt — so
   "how are you" came back as a bug-report lecture. Codex obeyed the instruction
   perfectly, which is the proof the instruction was wrong: the users were asking to
   *learn about the project*, and nobody was workshopping a prompt.
2. **CLI furniture read as UI.** Output stripping exists only for kiro-cli; codex's
   diff stats and "Create PR" hints rendered verbatim in the bubble — users quoted
   them back as buttons that would not click — and were stored into the thread as
   context for the next answer.
3. **Chips genuinely failed clicks.** `_render` deletes the whole canvas — every chip
   and its click binding — and repositions the window on every partial decode, every
   countdown second, every activity frame. A chip being aimed at is destroyed
   mid-aim, and the codebase already records one drawn-but-dead chip as precedent.
4. **The prompt vanished, uncommanded.** Auto-ask is ON by default: a 4 s pause sent
   the words, the send cleared the draft, converse mode has no sent card and no Put
   it back, and Clear draft left the thread, the reply and the mode alive — "clear
   prompt did not start fresh", mechanism by mechanism.
5. **The trigger word fails every voice but the owner's, silently.** The decoder is
   never told the word exists (the hotwords parameter is wired and nothing ever puts
   the send word in it), the match is exact whole-utterance equality, and a miss
   lands in the draft as text with no note. Recognition was measured at exactly one
   mic; the 2026-07 accent audit predicted exactly this failure.

A 1251-test suite sat green through all five because it measures mechanisms, and
nothing measured a stranger's first five minutes. First contact is now an instrument:
the reopen bar on everything below is what the next stranger reports.

**The reference was studied before deciding.** Wispr Flow — the app the users
compared against — was examined live on this machine plus its docs. What it teaches:
surfaces are separated by job (dictation streams into the focused app; drafting is a
separate, opt-in scratchpad); recovery is a history, not a rescue chip; idle presence
is a neutral, near-invisible dash; states are taught once in a hold-speak-release
tutorial rather than by legend; and its one flaw shared with Flow is that an
unrecognized spoken command types itself as text, silently — the near-miss note below
makes Flow better than the reference at precisely that point.

Decided, six parts:

1. **Ask answers.** WORKSHOP comes out of the ask path. The CLI is told to answer,
   grounded in the workspace ("consult it if the question concerns it"); the
   improve-this-prompt instruction survives only in Refine, where a prompt exists.
2. **Two surfaces, two jobs.** Converse gets its own conversation card — the question
   pinned above the answer it produced, older turns in a scrolling viewport (the Help
   sheet already built the machinery), chips Ask / Use this / Copy / New conversation.
   The draft bubble becomes dictation-only and never shows a reply again. Amber and
   violet stop being one card's moods and become window identities; the pill
   simplifies toward mic states. New conversation clears thread, card and reply in
   one act — no more half-clear.
3. **Recent, in memory only.** The last ~20 utterances, questions and answers behind
   the right-click menu, with Copy. Gone on quit, nothing on disk — the
   words-never-stored stance holds by construction. Reopen: if quit-loss actually
   bites someone, the next shape is an opt-in on-disk history, never a default one.
4. **Auto-ask stays ON in converse, with a first-entry notice.** With the question
   pinned, a premature send no longer loses anything. The first converse entry states
   on-screen that a pause sends, and names the setting that turns it off. Reopen bar:
   one stranger reporting a surprise send flips the default to OFF.
5. **The trigger word is taught, not assumed.** The configured send words join the
   final decode's hotword bias; a near-miss — phonetically close, not equal — draws a
   note naming the word. Notify, never execute: the standing refusal to let edit
   distance fire a send stands. The recording kit gains the trigger words, so
   recognition across accents becomes measurable instead of assumed.
6. **A welcome card, shaped like a tutorial.** First launch only: the arm gesture,
   right-click for the menu, the trigger word by name, and what the colors mean — the
   load-bearing lines that today print to a console no GUI user reads. The Help sheet
   gains the legend permanently.

Also in the round: codex furniture measured and stripped (and never stored into the
thread), the chip teardown replaced with a persistent row proven by a synthetic
click-storm instrument, Edit gaining a scrollbar and its earlier-lines hint while
editing, a new-draft-from-clipboard menu entry, and the draft body opening Edit on
click — the promise `help.exits_note` already makes. Spec'd as round ten, items 60–72.

### 2026-08-03 — The download must not trail the repo: v0.2.0 now, and links that cannot go stale

The owner caught it in one sentence: anyone downloading the current release misses the
updates. Measured: the only tag is **v0.1.0**, main is **53 commits past it**, and
item 59's release workflow fires on tag push alone — deliberately, so nothing refreshes
the zip by itself. The stale binary is not just short on features (trigger words, the
workspace switcher, the long-draft fixes, the kiro-cli adapter all postdate it); it
predates **round nine's security fixes**, so the download ships flaws the repo already
fixed. Decided, three parts:

1. **Cut v0.2.0 now.** Bump `pyproject.toml`, tag, and let release.yml do what item 59
   built it to do: gate on the suite, build, smoke-run, publish. The auto-generated
   notes are then replaced with a written summary of what changed since v0.1.0 — every
   claim traceable to this file, `docs/architecture.md`, or a commit message, with a
   plain line telling v0.1.0 holders to replace the binary and why.
2. **README download links go through `releases/latest/download/flow-windows-x64.zip`.**
   The asset name stays constant across versions precisely so this URL stays true
   forever — a link written today serves whatever is newest, so no old clone or cached
   page can hand someone a stale zip again. The measured size figures in the README are
   re-taken from the v0.2.0 asset, since the first-build numbers stop being true the
   moment a second build exists.
3. **The standing cadence: a round that changes behavior owes a tag.** Not per commit —
   per landed round (or accumulation of owner-visible change), the version bumps and
   the tag ships. The release costs one command now; staleness costs a stranger a
   binary with known, already-fixed defects. Reopen bar: if tagging ever stops being
   one command — the workflow gains steps a human must babysit — the cadence gets
   re-decided rather than silently skipped.

*(Noted for a future round, not this release: nothing in the app tells a user which
version they hold — a `--version` flag and a line in Help would let "am I current?" be
answered without guesswork. Parked in NEEDS_YOU rather than smuggled into a release.)*

### 2026-08-02 — Five words from the owner: the round-seven residue decided

1. **The selfdrive tripwire resolves as a fix, not a quarantine.** `capitalize
   sameer` — two flakes in two runs, both following sustained CPU load — stops
   traveling the speaker-to-microphone loop: that one check feeds its cached SAPI
   wav directly to the decoder, keeping the learning-promotion assertion (the only
   live one the gate has) while removing the room, the fan, and the acoustic
   variance that made a marginal decode flip. The other 63 checks keep the acoustic
   loop; the gate stays 64/64-shaped.
2. **The marker nickname stands.** The pill's badge says `kiro`; the menu, the
   notes, and the Help sheet say `kiro-cli` in full. A marker is a glanceable tag,
   not an identifier, and in a four-CLI product the short form collides with
   nothing.
3. **The bubble anchors below as a fallback.** Above by default exactly as today;
   below only when the pill sits high enough that "above" has no room. A fallback,
   not a mode — tooltip behavior, and the 36-placement geometry harness from item
   42 is the instrument that proves both directions.
4. **P10 ships as shape (b): the head window.** A reply renders its first lines —
   the ones triage reads — with "… N more lines" at the foot, and Copy / Use this
   carry the whole text as they already do. Shape (c), a real reading viewport, is
   deliberately not built: a bubble that becomes a document reader drifts Flow from
   courier toward viewer, against its own non-goals; if the desk ever proves
   artifacts get read in-bubble, the Help sheet's viewport is the clean upgrade
   path. §8's row tells the truth it now has.
5. **The 39-second workshop turn is parked on the owner's hands**: real kiro-cli
   turns in the MCP workspace decide it. If the owner finds themselves always
   tapping codex there, a per-workspace CLI preference becomes an entry; if the
   wait reads as the employer-brain thinking, it does not.
Alongside, a Rules line from a twice-paid papercut: loop commit messages are
written via bash heredoc, never PowerShell here-strings — two rounds each mangled
a subject to `@` and repaired it by amending an unpushed tip against Rule 3's
letter; the sentence ends the class.

### 2026-08-02 — kiro-cli's 20-second wall, the six-character marker, and the cut bubble

Three findings from the owner's first real workshop session on kiro-cli, the first
one measured to its root: **"ask failed (kiro-cli timed out after 20s)" is
structural, not flaky.** The identical one-line call measured **4.3 s in a bare
directory and 35.8 s inside a workspace whose `.kiro` settings declare MCP servers**
— kiro-cli spawns the project's MCP servers on every `chat` invocation (uvx-resolved,
cold), and Flow's global `TIMEOUT_SEC` = 20 executes the call at second twenty, every
time, in exactly the workspaces the workshop is for. No flag skips MCP startup
(`--require-mcp-startup` exists; its inverse does not), and Flow altering the user's
kiro settings is out of bounds — Flow does not reconfigure other tools. So:
1. **Per-CLI timeout.** `Cli` entries gain `timeout_sec` (default: the global 20);
   kiro-cli ships at **60**, basis 35.8 measured plus headroom. The timeout note
   already names the CLI and the seconds; §8's TIMEOUT_SEC row gains the reason a
   CLI may need more than the constant. The honest residue, stated: ~36 s per turn
   in MCP-heavy workspaces is kiro-cli's startup cost, not Flow's — the cure lives
   upstream (a persistent serve mode someday, or a trimmed server list), and until
   then the pin menu makes "codex for this workspace" one tap.
2. **The marker gets a display alias.** "kiro-cli" at 8 characters overflows item
   15's 6-character bound and falls back to `ASK` — the owner read that as "Kiro is
   not captured". Cli entries gain a marker alias ("kiro"), bounded at 6; the menu
   and the notes keep the full name.
3. **The bubble can still leave the screen by position.** Item 37 capped its height;
   the owner's screenshots show the top border cut off at the display edge — the cap
   bounds size, nothing clamps placement. The bubble's geometry must be clamped
   inside the work area at every pill position, instrumented the way item 37 was:
   position measured at the corners, before and after.

### 2026-08-02 — The long-draft incident: no draft may disable its own rescue

A very long dictation took down five layers in a chain, live at the owner's desk: the
bubble re-lays-out the whole draft on every partial, so render cost grows with the
draft until the UI thread stalls; the stall overflows the mic queue (the measured
~16 s modal-menu stall, reproduced by rendering); the dead mic decodes nothing, so
`IDLE_UNLOAD_SEC` unloads the models; now every spoken rescue is impossible — "boom"
needs a decode, a decode needs the models, the models need the mic the render killed
— while the visual rescue, the Send chip, sits below a bubble that grew past the
screen because the draft path (unlike the artifact-reply path) has no height cap.
The keyboard send hotkey worked the whole time and was announced once, at startup,
in a console. Four fixes, one principle — a draft must never disable its own exits:
1. **The chips never leave the screen.** The bubble gets a height cap; the draft
   body scrolls inside it, tail-following like a terminal; the chip row is pinned
   and always visible. The artifact path already scrolls — the draft path joins it.
2. **Render cost stops growing with the draft.** Only the visible tail is laid out
   per partial (a bounded window of characters, "… N earlier lines" above), so a
   two-hour dictation costs what a two-minute one costs — invariant 7 extended to
   rendering. Instrumented before fixing: render time vs draft size, the number
   that proves the stall and then proves it gone.
3. **When voice is down, Flow says what still works.** Mic overflow with a
   non-empty draft, or a model unload with a non-empty draft, emits one note naming
   the living exits with the *registered* combos ("voice is down — Ctrl+Alt+Enter
   still sends; click the draft to edit"), from `hotkeys.chosen`, never hardcoded.
4. **Copy joins the menu.** Lite built `_copy`; full mode gets it as a menu entry —
   the universal, model-free, target-free exit that would have ended this incident
   in one tap.

Found by item 35's live verification and measured against a synthetic shim: a `.cmd`
launcher — the shape `npm -g` writes on Windows — forwards `%*` through cmd.exe,
which stops at the first newline. Every prompt `refine.py` sends is multi-line, so a
CLI installed that way receives the framing and none of the user's text, **exits 0,
and answers fluently about nothing** — the silent-wrong-answer class this project
ranks above every other failure. This machine's `codex` and `claude` are native
builds and unaffected, which is exactly why the *repair* cannot be picked here: the
candidate that matters (stdin delivery) is per-CLI — codex was measured hanging on
an open stdin, which is why `_invoke` pins `stdin=DEVNULL` — and there is no real
npm shim of either CLI on this machine to verify against. So the decision is staged
by what can be proven today:
1. **Refusal ships now.** A resolved CLI whose executable ends `.cmd`/`.bat` is
   refused *before* the call, with the cure in the message: install the native
   build. Loud beats fluent-and-wrong; verifiable today with the four-line shim.
2. **The repair ships as a capability, off by default.** A per-CLI `stdin_ok` flag:
   where verified true on a machine that has that install, the prompt travels on
   stdin and a shim becomes usable — item 35's verify-per-machine discipline, not a
   guess. codex stays argv with the measured hang recorded beside it.
3. README's agent-CLI paragraph gains one sentence steering installs to native
   builds and saying Flow will refuse a shim and why.

### 2026-08-02 — Workspace grounding: proven by a misfire, so the ground becomes
### switchable and named at egress

First real workshop session, biggest prompt yet — asked about one project while the
workspace was still grounded in another, set at the command line and forgotten. The
answer was project-specific enough that the mismatch surfaced and the CLI asked for
clarification. Two readings, both recorded: **the grounding works** — a grounded
answer is concrete enough to be *wrong about the wrong project*, which is the
opposite of generic and substantially answers the A/B desk question — and **the
accepted stale-workspace cost came due on day one**: the mitigations (startup line,
mode-switch note) are transient signals for persistent state, the same
lesson already paid for twice (the converse marker, the editor's countdown hold).
Two fixes, one decision:
1. **The moment of egress names the ground.** The asking note becomes
   "asking codex · acme…" (workspace leaf name, bounded length), and the
   converse countdown's final state carries it too — visible at the only moment it
   matters, when the question leaves.
2. **Settings ▸ Workspace ▸** — a recents submenu, radio-checked like the trigger
   presets, one tap to switch, "(not set)" included. Every path that arrives via
   `--cwd` joins an additive `workspaces` recents list in the profile (bounded, most
   recent first, cap small per the menu-stall budget). No free text — new paths
   enter once via the flag, then live in the list.
Nailed here so the spec cannot guess: **switching the workspace starts a fresh
conversation** — the thread is cleared and the note says so. A workspace switch is a
topic switch; carrying one project's conversation into another project's grounding
is precisely the contamination this decision exists to end. Rejected again, same
reason as the original decision: inferring the "right" project from the target
window — a wrong guess is worse than a visible, tappable setting.

Owner review of the shipped Help and menu (items 30/31): structure and presets
approved, two changes, one ratification. **(1)** "goose" leaves the shipped preset
list — taste, not measurement; its gate numbers stand, and the thirteen passed-but-
unshipped words remain swappable without new measurement. **(2)** Commands &
shortcuts stops opening a text file in Notepad — the owner's words: "which is not
help" — and renders inside Flow itself: a read-only window in the app's own visual
idiom (the bubble's palette), fed by the *same* generated data — `help.COMMANDS`,
the live `hotkeys.chosen`, the currently configured trigger words — regenerated on
every open, with item 30's route-checked tests surviving unchanged. Presentation
moves; the guarantees do not. Constraints that survive: R16 (tkinter only), Flow's
windows stay out of the activation chain (a help window needs no keyboard — mouse
scroll and a click-to-close are the whole interaction), and the text-file path is
removed rather than kept as a second surface. "Open the guide" still opens the
README in the browser — the long-form guide belongs where links work. **(3)**
Ratified: the round's flagged deviation stands — "Was a command" stays a chip on the
bubble beside the utterance it rescues, with no menu duplicate. Spec'd and built as
item 32 by the next session, from this entry.

### 2026-08-02 — Flow Lite: a cross-platform clipboard-out mode; the native port waits on its evidence

Flow's value — accented dictation, the correction loop, the workshop — is welded to
Windows only by the hands: 96 Win32 call sites in `inject`/`hotkey`/`ui`, while the
brain and ear are portable Python with cross-platform wheels. **Lite** ships the
portable part everywhere: dictate, correct by voice, refine in the workshop, then the
draft is *copied* — Tk's own clipboard, OS-agnostic — and the user pastes. No
injection, no global hotkeys, no synthesized keystrokes, and therefore no OS
permission beyond the microphone; arming is a click on the pill instead of a global
combo. Demand starts with the design-center user, whose own environments include
macOS. What Lite deliberately is not: there is no "boom", no "enter boom", no
auto-paste, no target-window awareness — the hands-free magic is the price, and
paying it knowingly is the point, because **the clipboard hop is the measurement**:
sustained Lite use is what decides whether a native macOS body (weeks, plus re-taking
every §7/§8 measurement per OS) is ever funded. The CLI adapter generalizes beyond
`codex`/`claude` to the agent CLIs users actually have (candidates: `kiro`,
`copilot`, `gemini`, `opencode`) — detection ships everywhere, but invocation shapes
are verified on a machine that has the CLI, never asserted; an unverified entry stays
inert with a note. Development and the full test suite run on Windows — clipboard-out
is OS-agnostic, and item 27's platform guard relaxes to "non-Windows runs Lite, and
says so" instead of refusing outright. product.md gains an Environments paragraph and
a one-page Lite definition whose fence is explicit: features land in full Flow first,
and reach Lite only if they survive without hands.

### 2026-08-01 — Suite split: declined

All 616 tests stay in the commit gate, `test_lifecycle.py` included. The 15.0 s is an
annoyance that has never once reduced compliance, so a split would buy no change in
behaviour at the gate, while removing the repo's only real process-lifecycle coverage —
the module that exists because a 0.4 s timeout was measured returning at 1.37 s with the
CLI's grandchild still alive — would trade the most valuable 5.5 s in the suite for the
most expensive. The iteration cost that prompted this is answered by running the one
module instead: `uv run python -m unittest discover -s tests -p "test_edits.py"` measured
**0.46 s for 62 tests** against the full suite's 15.0 s, a 32× win where a `tests/slow/`
split offered 1.6×. Rule 2 is unchanged, so nothing goes to the loop.
**Revisit when** the full gate crosses ~60 s, or when a gate run is skipped for time —
and then split by *speed*, not by module, with `test_lifecycle` staying in the gate.

### 2026-08-01 — Provider badge: the pill's existing marker names the CLI, and nothing else moves

No `Converse · codex · networked` badge. The pill is 152×40 with 4 px spare once the mic
glyph and 18 level bars are drawn, so that string costs level-meter bars (R13) — but the
6 pt marker at `ui.py:637` is *already drawn* in converse mode and its presence is what
signals the mode, so its text is free to carry the provider at zero new pixels: `ASK`
becomes `codex`. Chosen over the alternative (`Ask 4s` → `Ask codex 4s` on the countdown
chip) because that chip is on screen for `AUTO_ASK_SEC` = 4 s, and auto-ask is the one
path where words leave with no press — a marker you must be looking at during those four
seconds is the wrong instrument for the case that matters most.
Recorded honestly: the owner said transparency was wanted but that no moment of real
confusion had ever occurred, so this buys a value rather than repairs a failure — which
is why it is bounded at a string change and not a redesign. Spec'd as LOOP_PLAN item 15.

### 2026-08-01 — Garbled CLI escalations: no gate. The draft becomes editable instead

**The gate as this file specified it is not built.** "Refuse escalation when the
instruction's content words appear in neither the draft nor the command vocabulary"
describes almost every legitimate free-form rewrite — "make it more formal", "add a
bulleted summary", "turn this into a bug report" — because an instruction about words not
yet in the draft is what *makes* it semantic rather than local. It would sit on
`session.py:1091`, the free-form branch (polish is dispatched at 1082 and never reaches
it), so it refuses that whole class or it refuses nothing. It is also not decisive on its
own two examples: item 14 already measured "drop" at **0.60** against "prompt", between
"problem" (0.62) and "proper" (0.67), and concluded that no bar admits the mis-hearings
without admitting the real words.

**Two numbers in the old entry were wrong about the owner, not about the code.** The 6%
rate (2 of 33) comes from a sheet where 1 of 11 items is semantic; the owner reports
semantic rewriting is the *main* reason they use Flow, so that rate is measured on the
wrong population and does not describe their exposure. And the recovery loop the gate
assumed — "a refusal just means say it again" — is the loop that does not close: with a
heavy L2 accent the retry hits the same decoder, which is why the owner ends up
correcting after Send instead.

**What replaces it: click-to-edit.** With an editable draft, a garbled instruction is a
two-word keyboard fix instead of an unwinnable retry, and a mangled draft is repairable
without noticing in time to reach undo. It touches none of the routing the owner depends
on. Spec'd as LOOP_PLAN item 17.

**Kept from the gate work, as instrument only:** LOOP_PLAN item 16 wires
`asr.take_confidence()` — the worst `avg_logprob` of the kept segments, already
calibrated per speaker (P8; this profile reads −0.193) — through to the router and into
the trace. Today it is computed on every decode and read only by `calibrate.py` and
`scripts/guardrail_bench.py`; the router never sees it. **No behaviour changes.** It
exists so this decision can be re-opened on the owner's real distribution instead of on a
33-utterance sheet, and because confidence-per-route is the field that would make a gate
designable at all.

**Recorded because it belongs in the record:** the owner's account of these failures was
"I have to train myself more, I have a heavy accent." `docs/product.md` makes the heavy
accent the design centre — P1 sets per-accent WER ≤ 12% as a floor and P3 sets ≥ 95%
command recognition. The three live runs scored **55%, 73%, 55%**. The speaker adapting
to Flow is Flow missing its own written requirement, and no decision here is built on the
speaker changing.

### 2026-08-01 — Auto-ask default: stays ON, with a numbered reopen

Kept ON because the case against it is thin by the owner's own account ("very
occasionally" fires mid-thought, said with low confidence and little converse use), and
because the owner's actual complaint runs the other way — the friction named at the desk
was a *missing* hands-free step (the spoken send trigger, now an open entry), not an
excess one. The control Feedback's manual-by-default wanted has shipped since it was
written: countdown on the Ask chip, held by speech, cancellable, OFF persisted
(`2787b2a`). **Reopens if**, once `~/.flow/diag.jsonl` exists, more than **~1 in 10**
auto-fires is cancelled or immediately corrected — derivable from state transitions and
timestamps already in the trace, no new instrument. P2 (adaptive timeout) stays parked
and is the proper fix for the 4 s constant, whose pause measurement came from
sheet-reading, not composition. No code follows; the default is already ON and Rule 4
already freezes it.

### 2026-08-01 — Selfdrive flake: rerun-once codified, with a same-check tripwire

One sighting of 63/64 (`capitalize sameer`, item 2's run, 64/64 on rerun, four green runs
since) becomes written policy in Rule 2: one automatic rerun, both scores and the failing
check's name in the Evidence line, a failed rerun blocks per Rule 8, and the *same* check
flaking in two different runs — even rerun-green — becomes a NEEDS_YOU quarantine-or-fix
entry rather than more noise. The mechanism supports it: the owner's room carries only
constant fan noise, which is stationary and already inside the calibrated floor, so the
flip lives in the decoder — `capitalize sameer` is marginal by design and `asr.py`'s
temperature fallback samples when `avg_logprob` crosses −1.0. **Declined alongside:** a
manual quiet-room/fan-noise selector the owner offered — it would be a guessed duplicate
of the measurement `--calibrate` already takes, aimed at the gate when the variance is in
the decode, and §9's no-settings-dialog stance exists to keep exactly this knob out.
Kept from the offer: if the tripwire fires, first check whether the flaking runs followed
sustained CPU load — the fan ramps under a hot suite, and calibration measured the idle
room. Accepted cost: a real intermittent regression in one live-ASR check gets one free
pass per run, bounded by the rerun and the tripwire.

### 2026-08-01 — Model revision pinning: declined again; benchmark provenance replaces it

Benchmarks run on this machine only, so the HF cache is already a pin — nothing
re-downloads unless it is cleared, and the upstream conversions have been frozen for
years, so a pin table plus an offline-mismatch policy would be bought against a
roughly-never event. Item 10's decline stands for the same reason it gave: `--model`
accepts any name, and a table covering only the defaults misses exactly the runs that
motivate it. **What was wrong in the old entry:** "runs drift and say so" is only true
of the app — identity recording went to the diag trace, and **no bench script records a
revision at all** (checked 2026-08-01: zero mentions across `scripts/`), while §9 tracks
`.bench/` results precisely because a measurement cannot be re-taken. So the tracked
measurements carry no provenance, and the reopen condition for pinning is not currently
checkable. LOOP_PLAN item 18 closes that: every bench output gains an identity block.
**Reopens if** a recorded hash ever changes between runs on this machine, or benchmarks
start running on a second machine.

### 2026-08-01 — Inferred pairs: never silent — offered for one-tap declaration instead

Silent promotion stays out for the reason the open entry gave: an inferred pair is a
guess from a word-level diff, `profile.json` still reads `"pairs": {}` so inference
quality on this voice is unmeasured, and auto-applying it would rewrite words nobody
asked to change. What changed is the other half: the owner states the hand-edited
`lexicon.txt` path will not be used without UI ("unless it is exposed to UI right click
or dedicated settings page i will not be able to use it") — a forecast rather than
experience, since item 13 shipped the same morning, but a forecast from the product's
only user, and it contradicts §9's recorded claim that "the whole gap was that nobody
could find it." So: a pair seen `PROMOTE_AFTER` = 2 times surfaces in the right-click
menu as a one-tap offer that writes the arrow line into `lexicon.txt` on the owner's
behalf. A tap on a shown pair is a declaration — the declared/inferred boundary
survives; only the typing does not. A dedicated settings page stays refused (§9's
reasoning stands; the owner named right-click as an acceptable form). Costs accepted:
Flow gains its first write *into* the user's file (bounded: append one line, on an
explicit tap, never edit or remove), wrong offers are possible until inference quality
is measured (a per-pair "never" is part of the spec), and the modal menu grows.
Spec'd as LOOP_PLAN item 19.

### 2026-08-01 — The three pinned misses: one conditional admission, two named for Phase 3

**"follow and mention the roleback plan":** the elision pattern `follow (up)? and` — never
bare "follow" — is admitted to `_FOLLOWUP` *only if* command_bench measures it at zero
cost: real-utterance misroutes stay 0/580, adversarial stays ≤5/20, recall stays 100%.
Pre-authorized by the owner (follow-ups confirmed as real usage: "yes i use that word"),
so the loop measures and either admits or reports the hits back here — no grammar change
on a failed measurement. Spec'd as LOOP_PLAN item 20.
**"delete the bit about the standard":** `MATCH_THRESHOLD` stays 0.82, permanently. The
sweep already priced the alternative — 0.75 buys this one recovery by taking corpus false
spans from 4 to 19 — and a 5× false-span multiplier is the product deciding to guess.
**"Insert before release nodes":** no grammar recovers a word the decoder never produced.
Both remaining fixtures are explicitly *not* grammar work: they are the acceptance tests
for the Phase 3 constrained re-decode, whenever that is proposed — written here so the
proposal inherits its success criteria instead of inventing them.

### 2026-08-01 — A reply can become the draft: chip + spoken command, replace, flips to dictate

Found in the owner's first ordinary session and decided the same day: `send()` hands
over the draft, a refined prompt lives in the reply, and no verb connected them —
while `docs/product.md` P9 promises one in its own scenario ("turn that last answer
into a code comment"). The owner chose **both** forms: a chip on the rendered reply and
a spoken command, whole-utterance only, admitted through the same zero-false-hit
corpus gate as item 20. Sub-choices closed by recommendation: **replace, never append**
(the draft is empty in the main loop — `send()` cleared it to ask — and undo plus a
note cover the rest; append waits for real demand); **take flips to dictate** (staying
in converse makes the next Send re-ask the answer — the exact which-button-sends-where
confusion the owner reported, rebuilt); and two guards carried from earlier decisions —
**take does not arm the auto-ask countdown** (a taken draft is not a settled utterance;
without this, converse auto-asks your own answer back 4 s after you take it) and
**take stops an in-progress read-aloud**. Spec'd as LOOP_PLAN item 21.

### 2026-08-01 — The spoken send trigger: two configurable words, whole-utterance, refusals inherited

All three cold questions answered. Two trigger words, both the owner's to choose and
both stored as additive `profile.json` fields with shipped defaults — **chosen
2026-08-01: "boom" for Send, "enter boom" for Send-then-Enter.** One presses Send, the
other presses Send-then-Enter so a terminal prompt actually submits. The owner's word
order degrades safely: whole-utterance matching means a decode that loses a word from
"enter boom" yields "enter" (nothing) or "boom" (paste without submit) — both fall away
from execution, never toward it. Whole-utterance-only
confirmed by the owner as natural ("gate opens, word, gate closes") — embedded
mid-sentence stays dictation, which is what makes false fires structurally rare. The
empty-draft case decided itself: `send()` already refuses with "nothing to send", and
the trigger inherits every refusal Send has — including invariant 10's target
revalidation, which the Enter keystroke rides behind. The physics boundary recorded
earlier stands: no spoken word interrupts a playing reply, ever (invariant 6, no AEC).
Honest wrinkle, recorded not hidden: the owner has said they will not hand-edit files,
and the trigger words live in `profile.json` — defaults must therefore work out of the
box, and re-wording them is the one step that still needs an editor. Spec'd as
LOOP_PLAN item 22.

### 2026-08-01 — First public feedback: Help in the menu, and trigger words become a
### measured preset choice — still no settings dialog

Same evening as the release, two asks: a Help surface (commands, shortcuts, the guide)
and a way for users to change the trigger words ("goose" / "enter goose") without an
editor. Help is a gap, plainly — nothing in-app names a single command or the hotkey
that arms the mic — and ships as a menu section: "Commands & shortcuts" opens a
*generated* text file (regenerated on every open, so it shows the hotkey combos that
actually registered on this machine and the trigger words currently configured, not
the defaults), and "Open the guide" opens the public README. The trigger setting had
three shapes and the chosen one keeps two standing decisions intact: **a preset
submenu** — a curated list of trigger words, each admitted only after the same 0/580
corpus gate "boom" passed, one tap to select, the enter-variant derived automatically
in the safe order. Rejected: a free-text micro-dialog (breaches the no-settings-dialog
stance that has now survived four challenges, and free text cannot be pre-measured
safe) and speak-to-set (writing config through an accented decoder is the failure
class the product exists to fight). Fully custom words remain hand-editable in
`profile.json`; Help displays whatever is current. The menu is reorganized under
submenus (Settings ▸, Help ▸) with the one-tap essentials — mode toggle, pair offers,
"Was a command" — staying top-level, inside the same modal-stall budget item 19
bounded. Items 30 and 31 are spec'd into LOOP_PLAN and executed by the next session,
from this entry as the authority.

### 2026-08-01 — Distribution, final: public in place, one repo — the split is superseded

Third position in one evening, and the one that closed it deliberately rather than by
mood: **flip this repo public as it stands.** The working notes ship — NEEDS_YOU, this
file, docs/history/, the live-check rows with the owner's decoded utterances — because
the owner's real objection dissolved on inspection: the personal-layer problem is what
their own **ai-continuum** exists to solve ("that was the reason i am building
ai-continuum — so i can store my personal notes there and you can still refer to
them"). Going forward, personal working notes belong in ai-continuum, referable by
agents and decoupled from any repo; the repo keeps the engineering record, which is its
credibility. Audio verified clean before the word was taken: all 49 tracked WAVs are
machine-synthesized or script-remade fixtures, the volunteer recordings are untracked,
outside the repo, and rewritten out of history (P4, force-push verified), and the
license-murky corpora were never committed. The one-way door was named and accepted:
public is permanent in practice — clones and mirrors survive any later flip back.
**Item 29 (publish script) and the gosaminfo transfer are retired unexecuted**; the
split entry below stands as the record of a position held for one hour. Parked,
owner-paced: migrating the live personal layer (NEEDS_YOU-style notes, future
decisions) into ai-continuum — a workflow change, not a tonight change.

**Corrected 2026-08-02, at the sweep, before the flip.** Two facts above were wrong, and
the decision survived both — but a record that keeps the wrong reason is worth less than
the decision it records, so here is what was measured.

*"Rewritten out of history (P4, force-push verified)"* was true of every branch and false
of GitHub. A force-push moves a ref; it does not remove objects. The pre-rewrite remote
tip `50d16f5` was still served by the API at sweep time, and its tree still held
`.bench/recorded/inbox/` — five clips, two of them named after a volunteer — and
`manifest-recorded.jsonl`, the file that names people. Private, that cost nothing;
public, it would have handed a stranger a volunteer's voice by SHA, three hours after
this repo committed a paragraph telling volunteers that could not happen. **So the flip
was done by deleting `samartomar/flow` and recreating it from the clean history**
(owner-decided 2026-08-02, chosen over a GitHub Support purge for being certain rather
than promised). Same name, same URL, one repo, nothing lost — 0 stars, 0 forks, one
branch, one day old. "Public in place" survives intact; only the server-side object
store did not.

*"All 49 tracked WAVs are machine-synthesized or script-remade"* was true of 45. The four
48 kHz speech fixtures are the owner at their own microphone, ~44 s, verified by
transcribing them. **Owner-decided the same day: they ship**, because `gate_bench`'s
published numbers are only re-runnable by a stranger if the audio ships with them, and
the content is two sentences about OAuth and Kubernetes. `.bench/README.md` now says
what they are instead of claiming a script remakes them. The volunteer clips keep the
opposite answer, and the difference is consent, not sensitivity.

One thing the sweep found that this entry never covered: `D:\dev\products\acme` reads
that way in the docs and the workshop test because the real path named a client.
**Owner-decided 2026-08-02: replaced everywhere.** "The working notes ship" is a decision
the owner can make about their own notes; the client's name was never theirs to publish.

### 2026-08-01 — Distribution amendment, superseded same evening: split repos — private working, public snapshot

Supersedes the single-repo flip below, on the owner's actual constraint surfacing: the
working layer (NEEDS_YOU.md, LOOP_PLAN.md, decisions.md, docs/history/,
docs/recording-kit.md, .bench/ with the owner's decoded utterances) is not for
publication. Architecture: the full repo moves private to **gosaminfo/flow** (GitHub
transfer, preserving history and issues), and **samartomar/flow is recreated public**
holding a curated source snapshot — `flow/`, `tests/`, `scripts/`, the reference docs
(README, product, architecture, analysis, roadmap as curated), LICENSE, pyproject, and
the release workflow — because "release only" cannot work: `uv tool install git+…`
needs source and CI needs code to build the zip from. The named cost, accepted: two
repos is a standing sync problem, so publishing is automated as a **publish script**
(LOOP_PLAN item 29) that copies the whitelist, proves the snapshot self-sufficient
(zero dangling links to excluded files; the unit suite green *inside the snapshot*),
and pushes it — one command per release, no hand-exporting to rot. Contributors get
snapshots, not history; public issues live on the public repo; the provenance religion
(identity blocks in bench results, measured constants in architecture.md) survives in
the public set without the personal layer.

### 2026-08-01 — Distribution (original): public via ai-harness, uv install; installer and Mac parked

Flow goes public and is listed in the owner's public
[ai-harness](https://github.com/samartomar/ai-harness) ("Enterprise AI Bootstrapping
Harness" — claude-code/codex/cli topics), whose audience is terminal-comfortable
developers already running agent CLIs. For them the dependency-free story is `uv`
(a single static binary) plus `uv tool install git+…/flow` — no bundler, no code
signing, no SmartScreen. **Widened same day by the owner:** a public **binary
release on the flow repo itself** — a PyInstaller onedir zip attached to GitHub
Releases, built by CI on tag push, so people outside ai-harness download and run
`flow.exe` with no Python at all (LOOP_PLAN item 28). Ships unsigned with the README
stating the one-time SmartScreen "Run anyway" honestly; **code signing and a proper
installer stay parked** until real non-developer demand exists (signing is a
subscription — a cost with no buyer today). The **macOS port waits for actual Mac users
asking, plus Mac hardware** — measured 2026-08-01: the three runtime deps all have Mac
wheels and the brain (asr, routing, session, lexicon, diag) is portable, but the body is
**96 Win32 call sites** (inject.py 61, ui.py 18, hotkey.py 17, SAPI via PowerShell), §7
and §8 are Windows-*measured* behaviour, and the live harnesses that verified them are
Windows-bound — a port re-takes those measurements or ships claims the repo's own rules
forbid. Prerequisites before the visibility flip (LOOP_PLAN item 27 + owner steps in
NEEDS_YOU): a LICENSE (none exists — a public repo without one is all-rights-reserved),
pyproject license/author metadata, a README install section, a friendly `sys.platform`
guard so a Mac user's first impression is one honest sentence instead of a ctypes
traceback, and the consent paragraph in recording-kit.md, which public visibility
converts from desk item to mandatory. The agent CLI stays unbundled by design (R9):
dictation works without it and the notes say so.

### 2026-10-02 — The update check became a setting, off by default — and the call-site test grew an AST

The production-readiness list named "automatic update checks" as item 1, and the
obvious build is to call `version.check_update()` at startup. That reverses a
position this file and `flow/version.py` both stated as architecture rather than
habit: *nothing checks for updates on its own*, defended by three tests and the
README, on the argument that a privacy claim is only worth anything if it is an
enumeration rather than a description of the common case.

**Opt-in, default off, and the distinction is drawn at "did a person ask" rather than
at "did code do it".** `profile.check_update` is off in every profile that has never
had it set, and absent reads as off — the opposite fallback from `auto_ask`, because
the safe reading of an undecided privacy setting is the one that sends nothing. Flow
Home's Settings page grows a switch beside the existing button. What shipped: the
feature the item asked for, without spending the enumeration to get it.

**Once per launch, on a daemon thread, never on a timer.** `version.TIMEOUT_SEC` is
3 s, and 3 s in front of the pill is a launch that looks hung on a bad network — which
is the one failure `version.py`'s own comment says is worth being quick about. No
interval: "am I current?" has a shelf life measured in releases, and a poll is a
phone-home with extra steps and a power bill.

**The startup line now reads from the setting rather than asserting a fixed
reassurance.** With the check off it says exactly what it always said; with it on it
names the one request the launch is about to make. A promise printed as a constant is
a promise that goes stale the moment the behaviour changes, which is the same argument
`flow/diag.py` makes for naming itself unprompted.

**The call-site test had to get sharper, and would not have if I had bent the code to
fit it.** It counted *files whose text contains `check_update`*, and failed the moment
`profile.py` declared a boolean with that name — a field that reaches no network.
That is a test counting mentions, not calls, and the fix that survives is walking the
AST for actual `Call` nodes. It also turned out `flow/*.py` never looked inside
`flow/home/`, so Flow Home's own "Check for updates" button has been a caller since
Home shipped, unobserved by the assertion written to catch exactly that. It is now
recursive and AST-based, so `getattr(mod, "check" + "_update")()` trips it where the
grep walked straight past.

**Reopens if** a launch ever polls rather than asks once — at that point the setting
stops being a courtesy and starts being a background network path, and the
enumeration has to say so in those words rather than this entry's.

### 2026-08-01 — P9 decided from use: converse is a prompt workshop, grounded in a workspace setting

The scoping session this waited for happened at the desk instead: the owner tried
general conversation and it failed on its own merits — the CLI answered that it has no
internet access, and hallucinated. So P9's "ChatGPT Voice mode against the CLI" is the
stale half, and converse mode becomes what the owner named: **dedicated prompt
refinement, nothing more** — discuss and refine the prompt in conversation, take the
result (item 21), send it (item 22). Grounding: an **explicit workspace setting** (e.g.
`D:\dev\products\acme`) — the owner chose the explicit-path option over launch-dir
and over reading the target window's directory. Its cost, argued once and accepted: a
workspace set once goes stale silently when the project changes; the mitigation is
visibility, not magic — the converse-mode note and the startup line name the workspace
every time, so a wrong grounding is on screen. The owner's own words for why grounding
matters: "so prompt are grounded as well … and we also know what we are sending
properly." Spec'd as LOOP_PLAN item 23, which includes the P9 rewrite in
`docs/product.md` — the build follows the definition, and the definition follows the
evidence.

### 2026-11-08 — Model revision pinning: adopted for Whisper; the release build tool joins the lock

Reverses 2026-08-01, "Model revision pinning: declined again". That entry weighed a pin
against benchmarks on one machine whose HF cache was already the pin; since then Flow has
public releases, and every first run on a stranger's PC downloads Whisper from `main` of a
third-party repo — a re-upload there would change what they all get, with nothing here to
notice. So `asr.WHISPER_PINS` names one commit per catalog and retired model (each repo's
`main` on 2026-11-08, all a year or more old, so existing caches are almost certainly that
snapshot already and load without a download), `WhisperModel` and Flow Home's
`snapshot_download` both receive it, and `models.complete` looks for it. `--model` with a
path or an unlisted repo id stays unpinned, as the old entry argued it must. The Parakeet
vocabulary and config, the two files the 2026-10-05 table left without SHA-256, are hashed
too, and a blank checksum is now a failed download rather than a skipped check.

Same day, same reasoning: the release job built with `uv run --with pyinstaller`, which
resolved PyInstaller outside `uv.lock` in the one job holding `contents: write`. It is now
an opt-in `build` dependency group (`pyinstaller==6.22.3`), installed with `--locked`.

**Reopens if** a pinned commit disappears from the hub, or a model needs an upstream fix —
a pin moves by editing the table, never by following `main`.

### 2026-11-08 — A natural voice is never the default, and listing them opens no socket

Fulfils 2026-08-06 (nothing is sent unless somebody installed the extra *and* chose one of
its voices) and 2026-09-23's "Adding is not choosing", which the frozen download had
quietly broken: it ships the `edge` extra, so with no Piper model `installed_voices` hid
Windows' voices behind the natural ones and `default_voice` picked one — every reply went
to Microsoft with nobody choosing. Now `default_voice` never returns an `edge` voice
(Piper, else None for Windows' default), only a Piper model hides the 2013 voices, and
`_legacy` ranks the natural voices last, so `--voice female` prefers Zira. `edge.voices`
reads only its cache unless asked to refresh; the catalogue is fetched when the engine is
added from Home, or when a profile or `--voice` names a `Natural ...` voice the cache lacks
— not at launch — and the first time Flow Home's voice list is opened with an empty
cache, which is a person looking for one (`Api._edge_catalogue_once`). The catalogue
request carries no reply text.

### 2026-11-08 — "Off" deletes before it saves, and every launch sweeps

Fulfils 2026-09-23 "History": "off" is a promise about the disk. `history_choice` saved
"off" and then deleted, so a bridge timeout (the save still lands later) or a failed delete
left `history.jsonl` for good — every History method returns early once off. It now deletes
first, then saves; and `History` built over an "off" profile deletes any file still there.

### 2026-11-08 — Flow Home's isolated window comes from any Chromium browser

Extends 2026-09-22 "Flow Home": only Edge got the own-profile, no-extensions window, and
without it the `#token=` address went to the default browser, where its extensions can read
it. `window.find_browser` now tries Edge, then Chrome, Brave and Chromium (Windows install
folders and App Paths, `/Applications` on macOS, `PATH` on Linux), each with its own
profile beside `~/.flow/home`. The default browser is the last resort, and the pill says so.

### 2026-11-08 — The agent CLI's process is bounded: directory, environment, output, group

Answers AGENT-01/02/03 (audit 2026-08-02) and NEEDS_YOU's residue items, after an outside
scan rated the first one high. kiro-cli launched in the workspace starts the MCP servers
that workspace's `.kiro` settings name, before `--trust-tools=` is consulted - a cloned
repository could run a command as the user. It now starts from an empty per-call directory
(`Cli.neutral_cwd`); codex and claude keep the workspace, whose doors their flags close.
Every CLI now gets Flow's environment minus forge, registry and cloud tokens no agent CLI
logs in with (`refine._SECRET_NAMES`): a deny list, not the parked allow list, because an
allow list fails as a silent "not logged in". AWS credentials stay for kiro-cli, and for
claude when `CLAUDE_CODE_USE_BEDROCK` is set. Output is read by bounded reader threads
(`OUTPUT_MAX_CHARS`), not buffered whole by `communicate`, and POSIX calls get a session of
their own so a timeout or cancel kills the group. **Still not Flow's:** filesystem and
network sandboxing of the CLI itself.

### 2026-11-22 — Refine writes for the window, a question gets a minute, and the pill uses its words

The owner's brief was that Flow's weakest spot is being easy to use for three jobs —
refining a prompt, writing a better email, talking to your code — and that something is
missing as a whole. Four things were measured before anything was changed, and they point
at one cause.

**What the owner's own profile says.** 731 words dictated since the profile was
calibrated on 2026-11-08. `converse_seen` false, `workspace` null, `apps` empty, and in
the trace not one `refine` or `ask` record against 20 dictations. History's destinations:
Notepad 19, Edge 9, ChatGPT 2. The person who built Refine and Ask does not use them.

**What Refine did with an email.** Spoken the ordinary way — *"I need to write to Priya
about the release we were supposed to ship on Thursday but the migration is not done so
I think we should move it to next Tuesday and also can you ask her to let the QA team
know and say sorry for the late notice"* — through `claude`, 8.2 s: *"Write a message to
Priya proposing that we move the release… In the message: Ask her to let the QA team
know… Apologise for the late notice."* A prompt asking somebody to write the email. The
brief said "a clear prompt for an AI coding assistant" and was obeyed.

**What Ask did with a question about this repository.** Seven grounded questions through
`refine.ask` to `claude`: 11.1, 12.6, 15.5, 19.8, 21.1, 26.5 s, and one "timed out after
20s". Three of seven are past the wall. The 2026-08-06 entry had the same numbers — three
CLIs at 14.9, 19.2 and 13.8 s run directly, 11 of 50 asks failing, all of them `timeout` —
and fixed the fallback rather than the wait.

**What a broken first choice cost.** This machine's `codex` is configured for a model its
account cannot use and exits 1 on every call. Unpinned, every Refine spent about 8 s on
that before `claude` was asked: 16.3 s for a rewrite `claude` alone returns in 8.2. The
note said `codex exited 1: OpenAI Codex v0.163.0` — the banner — and on the compact pill
said nothing at all.

The cause under all four is that **Flow knew where the words were going and did nothing
with it, and when something went wrong it changed colour.** Every comparable tool surveyed
the same day picks its behaviour from the focused app (Wispr Flow's app categories,
superwhisper's and VoiceInk's modes, OpenWhispr's tone-by-category, which is read from the
exe name and the browser title on Windows). Flow has classified the foreground window on
every paste since P7.

**Decided, in the order it matters:**

1. **Refine has kinds, chosen by the window** (`flow/kinds.py`): a prompt for terminals,
   editors and AI apps; an email for mail programs and webmail tabs; a chat message for
   chat; tidied text for everything Flow does not recognise. Three rules, each from a
   failure seen: an unrecognised window gets the kind that changes least, so a wrong
   guess costs clean prose and never a restructured ticket comment; *no window at all*
   (Lite, `--no-paste`) is a prompt, so every install without hands behaves as it did;
   and the user's own entry for a program beats detection. A browser is judged by a
   whole segment of its title being a site's name, never by a search of the title; Edge's
   "and 4 more pages" is taken off first, a single word before a colon is a headline and
   not a site, and a site that is about other things (Wikipedia, a search page) ends the
   walk, so `Gmail - Wikipedia` is not mail.
   `_POLISH_PROMPT` is untouched and is the prompt kind's brief, so its 15/15 stands.

2. **An email gets a greeting and a sign-off nobody dictated, and nothing else nobody
   dictated.** The field splits here — superwhisper adds them, VoiceInk and OpenWhispr
   forbid it. Flow adds them for a reason the others do not have: Refine never sends
   (R5), so a conventional frame is read on the panel before it leaves. Content is the
   strict side's rule: every fact as said, every "not" kept, no new dates, promises or
   pleasantries. With no name set the brief says in words to write none, because leaving
   the clause out is what produces `[Your Name]`.

3. **The dictation is material, never a request.** All three new briefs carry it, with
   "use no tools and read no files". The CLI is an agent, and "delete the old logs" is a
   sentence. Measured: *"what is the status of the build can you delete the old logs from
   the server and let me know when the deploy is finished"* came back punctuated, in
   4.9 s.

4. **A second hold says more, and now it does.** `send()` cleared `following_up` before
   `_start_refine` read it, so the footer's "hold the mic to say more" refined the second
   hold alone: the CLI was handed "and cap it at three attempts" with `context=[]`. The
   repair is not to restore the context but to drop the mechanism — the CLI gets
   everything heard so far as one dictation, which is what the heard block is showing,
   and the kind stays what the result on screen is. A spoken "make it an email" at a
   result writes the first hold's words again as that kind.

   **The surface decides when there is a result to say more about, because the session
   cannot see a panel.** The first cut of this fix let the session decide from
   `following_up` and `_refined` alone, and those look the same whether the result is on
   screen or was closed with Esc ten minutes ago - so a hold over a closed panel drew a
   fresh heard block while the CLI was handed the old words in front of the new ones.
   Caught on re-reading `_talk_start`, before it shipped. Three seams close it: the
   compact pill calls `Session.end_refine()` when its panel closes; `Session.refine_heard`
   is what the heard block shows after a send, so "heard" is what was sent and not the
   last eight words; and `Session.refine_says_more` is False on the shipped surface,
   which has no heard block and so never extends - a second Refine there is the words as
   said, as it always was.

   **An independent review then found the same defect twice more, and that is why the
   state is a flag of its own.** Told at a hold over a closed band, the session was still
   not told when the next words came by the `send` key or the spoken trigger; and "a
   result is on the panel" was being read off `following_up and _refined`, which a
   recalled prompt and a rewrite applied to a draft both make true. Each was run on the
   real session and each sent an earlier dictation in front of unrelated words. So
   `_refine_open` is armed in one place - `_pump_refine`, when a result is delivered as a
   reply - and cleared by everything that takes the result away: a new rewrite starting,
   the text handed over, the panel closing (the one door for Esc, a click outside, a mode
   switch and Send), a change of mode, a new conversation. The surface reads the same
   answer (`Session.can_say_more`) to decide whether its heard block appends.

5. **A question waits 60 s, as a floor under `--cli-timeout`** (`refine.ASK_TIMEOUT_SEC`),
   for `Cli.timeout_sec`'s reason. **A CLI that did not answer is tried last for ten
   minutes** (`refine.Health`, owned by the session and handed in, so a few hundred tests
   with failing fakes keep no memory between them). Tried last, not skipped. The walk
   where nothing answers is now 60 + 5 + 60 + 5 + 60 = 190 s on the first question and
   the same on the next, since every CLI is down and the order is the old order; the
   2026-08-06 reopen bar for a per-pool ceiling stands, and is nearer.

6. **`_why` reads the line that calls itself an error**, the last one, and the `message`
   inside it when it is JSON. **And never a line of the prompt.** codex echoes its input
   to stderr, so the stream this reads has the user's dictation in it, and the review
   showed a loose shape returning "the error is that priya's salary letter went to the
   wrong list" as the reason a CLI failed - a string that goes on to the pill, into
   `Health` for ten minutes and onto Flow Home. Two guards: the shape is strict (the
   word at the start with a colon, or an upper-case level after a timestamp), and any
   line that is part of the prompt just sent is refused whatever it looks like. `codex` gets Flow's effort setting as
   `-c model_reasoning_effort=<level>`, measured on codex-cli 0.163.0 by its own banner
   at all five levels; it had been running every rewrite at the user's config, here
   `ultra`.

7. **The compact pill says three things it used to colour.** A mode somebody chose says
   its name and what the next hold will do. A failure says why under its flash. A tap
   with no agent CLI says what the other two modes need. And while a call is out the
   panel says what, who and how long.

**This overrides two standing sentences, and says so.** The 2026-09-04 entry "A wordless
pill still has to say three things" kept mode notes off the strip as "the glyph's own
hue, said a second time", and `States.dc.html` made the no-CLI tap "grey, not red: no
flash, no error". Both were right when written. The first reopens on its own bar — "five
meanings on one ring is already the most it can carry, and a sixth needs a different
channel, not a sixth hue" — because what Refine will write is a sixth, seventh, eighth
and ninth. The second is kept as written (still grey, still no flash) and gains a
sentence, because "no error" had become "no response". The session's own mode notes stay
off the strip, and a mode the *keys* switch for one hold says nothing.

**What was not done, and why it is next rather than now.**

- **Select text, say what to do with it.** Six of the surveyed tools have it and it is
  how every one of them answers an email. It needs Flow to copy a selection out of
  another program, which in a terminal is Ctrl+C. It is a feature with its own safety
  argument and is in NEEDS_YOU as the first proposal.
- **Streaming the agent's progress.** Both CLIs emit JSONL. With a counter on the panel
  the wait is honest; with tool lines on it the wait would be legible. Still P3.
- **Teaching Refine in the first run, properly.** The wizard said "Two things, one
  pill" and showed Dictate and Ask; Refine was found by tapping. This round added one
  sentence with a spoken example to the wizard's first step and corrected the Home
  page's one line about Refine, which said "shaped for your project". What the survey's
  best onboarding does is a practice sentence per mode with the result shown, and that,
  with the reel it would put out of date, is still to do.

**Reopens if:** (1) a real session shows a window read as mail or chat that was neither —
the fix is that entry out of the list, not a cleverer match; (2) somebody reports an
email sent with a greeting or a sign-off they did not want — the brief then keeps only
what was dictated, the strict side of the split; (3) the 190 s walk is ever waited out —
the per-pool ceiling; (4) the mode line is reported as noise by somebody who cycles
often — it then says itself only the first few times, counted in the profile.

### 2026-11-22 — The pill is an indicator: a rewrite is asked for after the words land, and an answer is a card that stays

The owner, shown the round above, said two screens are right and are to be left alone —
the resting pill and Flow Home — and that *"when we switch to ask and refine and the
other clicks, the whole thing falls apart from experience"*. Neither of those two
screens is changed by this entry. Everything between them is.

**What was falling apart, each read off the code rather than guessed.**

- **A tap changed where the next sentence went.** A click on the pill shorter than
  `PILL_HOLD_SEC` cycled Type, Refine, Ask. The pill is 120 px wide and the pin sits on
  it, so a click that missed sent the next dictation to a cloud CLI instead of onto the
  page, with a colour as the only notice.
- **A window rose over the work while you were still talking.** The pill grew from 120
  to 400 px into a panel the moment a Refine or Ask hold began, over whatever was above
  it — which, with the pill at the bottom of the screen, is where people type.
- **Clicking back into your own work closed it.** Click-outside dismissed the panel, so
  the answer went away at the moment somebody turned to use it.
- **Refine took a second action to do what Type does on the release.** Result on the
  panel, then Send. And because a result could sit there, "hold again to say more"
  needed a state machine — the one whose defects fill item 4 of the entry above, found
  three times over.

**What comparable tools do**, from a teardown of ten of them the same day (Wispr Flow's
own help pages read directly; the rest from their documentation and release notes):
every one puts a rewrite straight where the cursor is, and falls back to the words as
dictated when the model fails — Wispr Flow's help says a transform that fails *"pastes
the original dictation instead"*. None changes mode when its indicator is clicked. An
answer gets a surface that stays until it is closed, with Copy and a way to the main
window, and none of them closes it on a click elsewhere. Most have a key that rewrites
the last dictation.

**Decided:**

1. **A rewrite is asked for after the words have landed.** Dictate in Type; then *"make
   it an email"*, *"polish that"*, *"make it shorter"* in the next hold (`kinds.wanted`,
   whole utterance only). The CLI is handed the words as pasted and its answer replaces
   them where they are, through the machinery a spoken correction already uses
   (`Session._restyle_paste`, the `retype` event, `inject.paste(remove=)`). This is the
   order that removes the panel: the words are on the page before anything is asked of
   a network, so a CLI that is slow, missing or wrong costs nothing. Run through the
   real session and `claude`: *"make it shorter"* 7.2 s and *"make it an email"* 5.8 s,
   each replacing the paste in place; *"polish that"* 31 s on the first call, because
   this machine's `codex` timed out first and was then tried last (`refine.Health`).
   A second request is written from the words as said (`Pasted.heard`), so two models'
   choices do not compound.

2. **In Refine mode the rewrite lands on the release** (`CompactPill._land`). No panel,
   no Send. If nothing comes back, what was said goes in. If the user has moved to
   another window, nothing is pasted anywhere and Paste last has it.

   **This changes the sentence the entry above leaned on, and says so.** Its item 2
   justified a greeting and a sign-off nobody dictated by "Refine never sends (R5), so
   a conventional frame is read on the panel before it leaves". It is now read in the
   window it was written for. R5 itself stands: landing is not sending — the text goes
   into a text box and no Enter is pressed, which is the rule Type has always had. The
   email reopen bar of that entry (2) is the one to watch.

3. **What landed can be changed like any Type paste** (`Session.refine_lands`). The
   first cut of this round left a hole: after a Refine landed, *"scratch that"* in the
   next hold was itself refined and pasted. A landed Refine is Flow's own paste in a
   window it can watch, so the corrections, *"make it shorter"* and *"make it an
   email"* all apply to it, and two landings in a row get their space. Where a result
   still waits on a panel or in a draft the flag is False and nothing changes.

4. **An Ask shows nothing but the pill until there is an answer.** While it is out the
   strip under the pill says who is being asked and for how long. The answer comes up
   on a card: the question, the answer, Copy, Continue in Flow. **It stays until it is
   closed** — its mark, the cancel key, or the next hold — and a click elsewhere leaves
   it alone.

   **The first cut of the card was wrong and was reversed the same day.** It had no
   buttons, faded after a reading time (8 s plus 15 characters a second, capped at
   45 s), and opened Flow Home on a click anywhere. The reasoning was "nothing to
   manage". The teardown came back after it was built: a timed fade takes an answer
   away from somebody half way down it, and click-anywhere opens a window on somebody
   selecting a word. Both are gone, and `TestAnAnswerStaysUntilYouCloseIt` pins it.

5. **With keys to hold, a tap on the pill changes nothing.** It says what the keys are.
   Mode is chosen from the right-click menu or `ctrl+alt+M`. Without keys (`--no-chord`,
   Lite) the pill is still the only way in, and a tap still cycles.

6. **A key for the rewrite: `alt+shift+X`** (`rewrite`, `alt+shift+C` behind it), which
   is *"polish that"* pressed. For the room where nobody says a command aloud, and
   because a thing that can only be asked for by voice cannot be found by looking. It
   sits beside Paste last and has no Ctrl in it, for that entry's AltGr reason.

   **The key's own press must not read as typing, and the hook must not learn which
   key it was.** A correction is only safe while nothing has been typed, and the
   keyboard hook's whole account of typing is one boolean (`Chord.touched`) — the guide
   promises it "never learns which key you pressed". Teaching the hook the shortcut's
   key would have been the direct fix and would have broken that sentence. Instead:
   `RegisterHotKey` reports the press, and a key it reports is one the OS kept, so the
   surface claims the key after the fact (`CompactPill._rewrite_last`) and
   `_watch_paste_run` waits `TOUCH_GRACE_SEC` (0.2 s) before believing any key, so the
   claim can arrive. Held, the key repeats; for that the surface sets one more boolean
   on the hook, `Chord.own_key`, which the hook clears on the first key to come *up*,
   whichever it is. Still no key is compared against anything but the modifiers, and
   the pinned field list in `test_chord.py` carries the argument. Nothing is made on
   the strength of the wait: a change reads the hook itself on its way out
   (`_pump_retype`) and a paste asks without it.

7. **The earlier flow is a setting, off** (`Profile.panel_flows`, Flow Home ▸ Settings ▸
   The pill). It is there so the owner can compare the two at his desk, and so a person
   who wants to read a rewrite before it touches their window can. It is not a second
   product: it comes out once the direct flow has been lived with.

**What was not done.**

- **A third hold for Refine**, as Ask has. Considered and refused: the free modifier
  pairs are worse than no key. Right Shift held eight seconds turns on FilterKeys,
  Alt+Shift released on its own switches keyboard layout, Alt+Win reaches for menus. A
  tap key has none of that.
- **A "Rewrite" row on the pill's menu.** The menu borrows the foreground to open, and
  a correction needs the window it is correcting in front. Not attempted blind.
- **Select text, say what to do with it** — P11 in NEEDS_YOU. Its brief there assumed
  the panel ("nothing replaces anything until Send"); it has to be re-argued for a flow
  where the result lands.
- **The answer is still read aloud by default, and a draft is still asked after a
  pause.** The teardown found no other tool doing either. Both are the owner's settings
  to change, and are in NEEDS_YOU as questions.
- **`design/compact/` and `docs/flow.gif` are now behind the product.** The canvas
  still draws the tap that cycles and the panel that rises. Noted at the top of its
  README; redrawing it belongs with the round that re-shoots the reel.

**Not seen by a person yet.** Everything above is tested (the suite, and the real
session against the real CLI by script), and the paste-in-place it stands on has been
in use since 2026-09-23. No hand has yet held the keys over a real Outlook or Slack
window in this flow. That is the first desk item in NEEDS_YOU.

**Reopens if:** (1) a rewrite ever lands in a window it was not written for — the
foreground check in `_land` and `_pump_retype` is then wrong, and landing stops until
it is right; (2) somebody is caught out by an email landing unread — the panel becomes
the default for the email kind alone, which is the narrow case R5 was written about;
(3) `alt+shift+X` proves to be somebody's daily shortcut in another program — the
default moves, the action stays; (4) a typed key is ever missed inside the 0.2 s —
the wait goes and the hook is taught the shortcut's key, with the guide's sentence
rewritten to say so; (5) the answer card is reported as in the way — it gains a pin
and a place, not a timer.

### 2026-11-23 — Driven in the real app: a release that switched off the next hold, a microphone read between holds, and holds that said nothing

The entry above was reported done on a green suite. The owner ran it and wrote: *"ctrl +
windows + alt does not respond back, no error; clicking the Ask button does nothing;
Refine does not work; the whole flow is still not functional."* He was right, and the
suite could not have known: every test of the pill drives a pill built without a
window, over a session that is a mock.

**What his own trace said.** `~/.flow/diag.jsonl` for that session holds the keyboard
hook's record of eight holds — four on the talk keys, four on the Ask keys, three of
those as *start, break, start* — and **not one** `state`, `decode` or `ask` record. The
keys arrived. Nothing downstream of them ever happened.

**How it was reproduced.** By running the app itself — `flow.__main__.main`, the real
pill and its frame loop, the real session, the Parakeet engine, the real CLIs — with
three things pretended and nothing else: the keys (first as the names the hook queues,
then as real key events through `SendInput`, so the hook itself was in the path), the
voice (synthesized speech put where the microphone's blocks arrive), and the paste
(recorded, never typed). It lives in `.shots/harness/`, which is not tracked.

**Found, in the order they explain the report:**

1. **A release switched off the hold that came after it.** Pressed in the order the
   keys sit — Ctrl, Win, Alt — Ctrl+Win forms for a moment, Alt breaks it, and the Ask
   hold begins on the same keystroke. The break's `disarm` event and the new hold's
   start were read off the queue together; the event was handled a frame later and took
   `armed` away from the hold that had just begun. The guard against exactly this
   tested "the session is LISTENING", which for the first half second of any hold it
   is not. **From Type it happened to work** — changing sides drains the events first —
   **so the first question was answered and every one after it, on a pill already on
   Ask, was heard by nobody**: no words, no question, no line. Reproduced twice with
   real keys, and it leaves precisely the trace the owner's session left. The guard is
   now "a hold is down, or hands-free is on".

2. **The microphone could be read between holds.** A release leaves the stream open for
   a minute so the next hold starts at once, on the argument that an unread stream is
   not a recording. `Session._pump_audio` read whatever it was handed, and the same
   guard, the other way round, kept the pill `armed` after a release whenever the room
   was louder than the gate — so the frame went on ticking and the session went on
   listening. In a driven run it put some 800 characters of a room into a draft, and
   the next question carried them to the CLI. **This is the serious one**, and it is
   closed in two places: the pill's guard no longer asks the session's state, and the
   session throws the blocks away itself while a stream is only lingering, so no
   surface can break the promise again.

3. **A hold showed almost nothing while it was down.** With the panel gone, holding the
   keys changed a ring a pixel and a half wide. "Does not respond" is the honest
   reading of that. The pill is still the pill and nothing rises, but the line under
   it now says *listening - let go to paste* (or *to ask claude*, or that it will be
   written for this window), and then the words as they are heard.

4. **A hold that ended in nothing said nothing.** A microphone muted or turned down, or
   sound the decoder made no words of: silence either way, in Ask and Refine. Now
   *heard nothing - if you spoke, check the microphone in Flow Home*, for a hold of
   0.7 s or more, and *did not catch any words - hold and say it again*.

5. **A rewrite that could not land vanished.** It takes six to twelve seconds, and
   people click back into their work in less. The change was dropped by a silent
   `return`, and the note that said so was one this pill did not show. Now it is said
   (*rewritten, but you clicked after it was pasted - Paste last has it*) and kept. A
   rewrite identical to what is there is said too, and the window is left alone.

**What the trace now keeps**, because the last one could not answer the question it was
opened for: one `hold` record per hold (how long, which mode, whether anything was
heard) and a `stall` record whenever the frame loop did not run for a second —
durations and categories, no words.

**Not explained, and said so.** Finding 1 accounts for the second and later Ask holds
of that session. It does not account for the four plain talk holds at its start, which
also left no `state` record, nor for the Ask button on Flow Home, which worked in every
reproduction — against the demo, against the real app over its API, and in the real
page in a browser. The `hold` and `stall` records exist so that the next trace settles
both. A muted microphone would produce the first and now says so; a frame loop that was
not running would produce both, and now leaves a line.

**What changes in how this project is worked on.** "The suite is green" was never
evidence that a hold works, and it was reported as if it were. A change to what the
keys, the microphone or the paste do is now driven in the real app before it is called
done.

**Reopens if:** (1) a trace ever shows a `hold` with `ok: false` beside words that were
plainly spoken — the gate, the device or the linger guard is then wrong, in that order
of likelihood; (2) a `stall` record appears — whatever blocked the loop is the bug, and
Flow Home's buttons failing with it is the same bug; (3) the listening line is reported
as noise — it then shows the words only, and the first line goes; (4) anybody shows
audio from between two holds in a draft again — the linger goes, and a hold pays the
100 to 270 ms it was added to save.

### 2026-11-23 — The CLI keeps no record: `--ephemeral` for codex, `--no-session-persistence` for claude

**What was true, and nobody had written down.** Flow's promise about what it keeps is
one file, by choice: `~/.flow/history.jsonl`. It was true of Flow and silent about the
program Flow starts. Every agent CLI keeps its own history of what it is asked, and
"History: off" never reached it. Found while cleaning up after the driven test runs of
the entry above, one of which had carried overheard speech: claude had a session file
for every call under `~/.claude/projects/` (about 310 KB each), and codex a rollout
file under `~/.codex/sessions/` plus rows in `state_5.sqlite` and
`thread_history_1.sqlite`, where the whole prompt is the session's title, first message
and preview — shown in codex's own picker, and written even for a call the server
refused. So a person who chose not to keep what they dictate had every rewrite and
every question on disk anyway, in two folders this project's docs never named.

**Decided.** Both vendors ship a switch and Flow passes it on every call:
`codex exec --ephemeral`, `claude --no-session-persistence`. Not a setting. There is no
version of "keep nothing" in which the courier keeps a copy, and nobody resumes a
one-line rewrite as a session.

**Measured, through `_invoke`, not read from help text.** A multi-line prompt carrying
a random marker, then every file either CLI had changed during the call searched for it
(databases streamed whole), with session files and database rows counted before and
after:

| | with the switch | without |
|---|---|---|
| claude 2.1.330 | answered in 6.0 s, exit 0; **no file held the marker**; session files 795 → 795 | 5.2 s; one new session file, holding it |
| codex-cli 0.171.0 | answered in 8.7 s, exit 0; **no file held the marker**; no rollout, no row | 8.4 s; one new rollout, one new `threads` row; the marker in three files |
| codex-cli 0.163.0, which refuses its model | exit 1 in 4.8 s; **no file held the marker**; no rollout, no row | exit 1; one new rollout, one new row; the marker in three files |

Then the shipped entry points, `refine.refine` and `refine.ask`, with the real CLIs:
a rewrite in 11.0 s and an answer in 8.8 s (codex refusing, claude answering), counts
unchanged, neither marker anywhere. Then the real app, driven twice. From a
development shell, codex 0.163.0 refusing and claude answering: dictate, "polish that",
a question. From the owner's own shell, codex 0.171.0 answering: "polish that" in
10.7 s, a spoken question in 9.8 s, a question typed into Flow Home in 11.6 s. All of
it worked and no session file appeared. The switch costs no time: 8.7 s with it against
8.4 s without for a call that answers, 3.5 to 3.9 s against 3.3 to 4.3 s for one that is
refused.

**Two codex versions, and a correction to this project's own record.** Until this entry
every live check here had been run from a development shell, where `codex` is 0.163.0
and exits 1 on the configured model. It was written down as "this machine's codex
cannot answer" — in NEEDS_YOU, in the 2026-11-22 audit, in `refine.py` — and the owner
was told to pin claude until it was fixed. It is not true of the shell he starts Flow
from. The trace records the CLI versions at every launch (`identity`), and his launches
say 0.171.0, which answers. The first measurements of this entry were therefore of
refused calls only; the completed ones were made the same day from the right shell and
are the ones in the table. **What changes in how this is worked on:** a live check is
run from the shell the owner uses, and the trace's `identity` lines are read before
anything is claimed about his machine.

**A CLI too old for the switch fails; it is not retried without it.** It exits
non-zero, is named, and the call goes to the next CLI — the walk `effort_config`
already relies on. Retrying without the switch would keep the record after all,
silently, on exactly the machines nobody is watching.

**Not done, and said so.**

1. **kiro-cli.** 3.1.0's `chat --help` offers `--resume`, `--resume-id` and
   `--list-sessions` and no way not to save. It keeps what it keeps, from the empty
   directory Flow starts it in. The guide says so under Known limitations.
2. **codex runs the user's own hooks on a call from Flow.** They are handed the prompt.
   On the machine this was found on they are a memory plugin's, and they cost time.
   From inside this repository, three runs each, alternating: a call that answered
   took 9.7 to 10.8 s with hooks on and 5.6 to 8.1 s with `--disable hooks`; a call
   that was refused, 5.3 to 5.8 s against 2.4 to 2.9 s. Two single calls from the
   repository took 24 s and 37 s — past the 20 s wait, which is what a person sees as
   "codex did nothing". Those two were not run to ground: the hooks are the likeliest
   cause and not a proven one. claude is the other way round: `--safe-mode` already
   turns the user's hooks off.
   Left as it is because it is the user's configuration and not a repository's, the
   rule the kiro entry set; whether a dictated sentence should reach a hook at all is
   put to the owner in NEEDS_YOU rather than decided here.
   *Decided the same day: the next entry.*
3. **What the provider keeps.** No local switch governs it.
4. **What was written before this date.** Still on disk for anybody who used Flow
   before it. The guide names the folders and how to remove a session.

**Reopens if:** (1) either CLI drops or renames its switch — the call fails loudly and
names the CLI, and the entry has to be re-measured, not patched from memory; (2) a
codex call is shown to leave a file or a row with `--ephemeral`; (3) kiro-cli ships
a way not to save — it goes in the same day, measured the same way; (4) somebody needs
to resume what Flow asked — then it is a setting, off by default.

**What the clean-up of those test runs left on the owner's PC.** Moved here from
NEEDS_YOU on 2026-11-23, when its ticked items were taken out. On his word the 25 test
entries were removed from `~/.flow/history.jsonl` (his own 32 kept byte for byte),
claude's session file for the call that carried overheard speech was deleted, codex's
was removed with `codex delete`, and the profile's counters were put back to 731 words
and 406976 ms. Not undone, and left on purpose:

- Bytes of the deleted rows inside codex's SQLite files (`state_5.sqlite` and its
  `-wal`, checked; `thread_history_1.sqlite`, 1.2 GB, not checked) until that space is
  reused. Scrubbing them is a `VACUUM` of codex's own databases with every codex session
  closed; four were open. Recommended against.
- A dozen words at most in the record of the Claude Code session that did the work.
- Whatever codex's prompt hook did with the prompt it was handed. `~/.hindsight` holds
  no copy and the call was refused before any answer; the memory server is not this
  project's to read.
- The request itself: codex's refusal was the server's (`400 model_not_found`), so the
  question travelled, as it did to claude.
- About 28 other session files from those runs (17 of claude's, 11 of codex's), which
  hold only "what is two plus two", a test sentence and Flow's own prompt.

### 2026-11-23 — codex runs none of the user's hooks on a call from Flow: `--disable hooks`

**What was put to the owner, and his answer.** Item 2 of the entry above: codex runs
its user's hooks on every `exec`, a call from Flow is an `exec`, and the hook on the
prompt is handed the prompt — the dictated sentence, on every rewrite and every
question. On his machine those hooks are a memory plugin's and a status card's, set up
for coding sessions. He was shown what a hook receives and what it costs, and said to
switch them off for Flow's calls.

**Decided.** `codex exec --disable hooks` on every call. It is codex's own switch for
one invocation — `exec --help`: "Disable a feature (repeatable). Equivalent to
`-c features.<name>=false`"; `codex features list` names `hooks`, stable, on both
versions in reach. Not a setting, on the same reasoning as `--ephemeral`: nobody
dictating an email means it for a hook. claude already ran none: `--safe-mode`, in its
argv since 2026-08-03 to keep a workspace's instructions out, disables hooks and
plugins as well, by its own help (read again on 2.1.330; not measured here).

**This is not Flow reconfiguring another tool.** That rule is about what Flow writes:
nothing in `~/.codex` is touched, `hooks.json` is as it was, and the user's hooks run
unchanged in every codex session that is theirs. A flag on a process Flow starts is the
same kind of thing as `-s read-only` and `-c project_doc_max_bytes=0`, which have been
in this argv from the beginning.

**Measured, by what codex itself says.** codex writes a `hook:` line to stderr for each
hook it starts and another when it completes, so this was counted rather than inferred
from the clock. From the repository, the shipped argv against the same argv without
the two tokens, alternating:

| | with `--disable hooks` | without |
|---|---|---|
| codex-cli 0.171.0, two rounds | 5.5 s and 5.6 s, exit 0, answered; **no `hook:` line** | 9.9 s and 9.8 s, exit 0, answered; eight: SessionStart twice, UserPromptSubmit, Stop, and a "Completed" for each |
| codex-cli 0.163.0, which refuses its model | exit 1; **no `hook:` line** | exit 1; six |

Nothing was kept in either column: 691 rollout files before and after, `threads`
unchanged, and no file under `~/.codex` or `~/.hindsight` that changed during a call
held that call's marker — with the hooks on, too. So the prompt hook left no copy on
this disk; what the plugin's server did with what it was handed cannot be seen from
here, which is the reason to stop handing it over. Through `refine._invoke`, once:
answered in 7.1 s.

**Then the real app, from the owner's shell** (the trace's `identity` line for each
launch says codex 0.171.0): "polish that" landed in 4.9 s, where it took 10.7 s the
same day with hooks on; a spoken question was on its card in 6.5 s (9.8 s); a question
typed into Flow Home was answered in 5.8 s (11.6 s). No session was kept.

**What this changes in the entry above.** codex took about ten seconds a call on this
machine and claude about six, and the owner was told the choice between them was a
choice about waiting. About four of codex's ten were the hooks. With them off the two
are within a second of each other, and that advice is withdrawn in NEEDS_YOU.

**A codex that does not know the feature fails; it is not retried with hooks on.**
Measured with a made-up name: `Error: Unknown feature flag: nosuchfeature`, exit 1.
Flow names the CLI and goes to the next one, as for any switch in this argv.

**Not done, and said so.**

1. **The two slow calls.** The 24 s and 37 s calls of the entry above are still not
   explained. Seven calls with hooks off took 4.9 to 7.1 s and none was slow. That is
   seven calls, not a cause.
2. **Whatever else codex starts on an `exec`.** MCP servers and plugins the user has
   configured were not looked at. Hooks were, because a hook is handed the prompt.
3. **kiro-cli.** Not looked at for hooks. It runs from an empty directory with an empty
   trust list; the user's global kiro settings apply, as the kiro entry says.

**Reopens if:** (1) codex renames or removes the `hooks` feature — the call fails
loudly and names codex, and this is re-measured, not patched from memory; (2) a `hook:`
line is shown on the stderr of a call Flow made; (3) somebody's codex hooks are a
control they are required to run on every call — an audit, a filter — and Flow's calls
are skipping it: then it is a setting, and which way it defaults is argued again with
that person's case in hand.

### 2026-11-23 — Parakeet v3 stays: v2, parakeet-ultra and Fluid Speech Pro measured, none better

**What was asked.** The owner asked which models Flow uses, what has changed in them, and
whether anything since gives a better result, naming NVIDIA's `parakeet-tdt-0.6b-v2`.
The reading is in [audit-2026-11-23](audit-2026-11-23/README.md). It left three models
that could run on Flow's helper as they are, and he approved downloading them to measure.

**Decided.** Nothing changes. The GPU build stays Parakeet TDT 0.6B v3 q8_0 at the
pinned commit. The bar, set before the runs, was a clear win over 14.5 errors per 100
words with nothing invented on the silent clips and no cost in speed. No candidate
cleared it.

**Measured.** `scripts/parakeet_bench.py gpu` on the GTX 1070: the 300 EdAcc clips,
`accent_bench.wer_counts`, parakeet.cpp v0.6.1's CUDA helper, greedy decoding. Each
candidate ran through the benchmark's own code with only the GGUF swapped, in the
process and not in the repository, and the shipped model ran through the same route
first as a control. Each file's size and SHA-256 matched Hugging Face's listing.

| Model | Errors per 100 words | Against the control | 95% interval, paired bootstrap | Median a clip | Invented on 8 silent clips |
|:---|---:|---:|:---:|---:|:---:|
| v3 (shipped), control | 14.55 | | | 86 ms | 0 |
| v3 again | 14.59 | +0.04 | | 82 ms | 0 |
| v2, `mudler/parakeet-cpp-gguf` at `07a08a3a…` | 15.54 | +0.99 | +0.10 to +1.86 | 86 ms | 0 |
| parakeet-ultra, the same commit | 14.76 | +0.21 | −0.40 to +0.84 | 83 ms | 0 |
| Fluid Speech Pro, `FluidVoice-Labs/fluid-speech-pro-gguf` at `fee970d9…` | 14.35 | −0.19 | −0.91 to +0.50 | 90 ms | 0 |

v2 is older than v3 (May against August 2025) and English-only; its published English
figures are slightly better and its figure here is a point worse, on four groups of
five. Fluid Speech Pro's published lead over v3 is a point (6.06 against 7.04 on the
Open ASR Leaderboard, decoded with four beams); here it made 740 errors against 750 and
was better on 45 clips and worse on 48. The shipped model's own two runs differed by two
errors. Results: `.bench/accent/results-parakeet-gpu-cuda-2026-11-23-*.json`.

**Not measured, and said so.** Beam decoding, which `parakeet-server` does not offer.
The other 24 languages. Technical dictation: the benchmark has four such sentences, on
which Fluid Speech Pro heard "PKCE" three times of three and v3 once, and v3 heard
"Priya" where both fine-tunes did not. The CPU builds of any candidate.

**Reopens if:** (1) parakeet.cpp's server can decode with a beam or take a vocabulary:
Fluid Speech Pro is then measured again, since its published figure used a beam; (2) a
model is published that Flow's helper can run and that is not a fine-tune of v3, such as
a Parakeet v4 or NVIDIA's unified models in a parakeet.cpp release; (3) Flow gains a
benchmark of technical dictation and a candidate wins it clearly; (4) Flow drops the
other 24 languages on purpose, which removes the cost of an English-only model but not
v2's result above. A leaderboard figure alone reopens nothing.

### 2026-11-23 — The Microsoft voices spoke again: edge-tts 7.3.1, an old copy is offered an update, and Preview says why

**What the owner reported.** With `Natural en-US-AvaNeural` chosen on the Models page:
"Clicking preview nothing happens." No sound and no message.

**The cause, measured.** Flow pinned `edge-tts==7.2.8`. Sent Flow's own preview
sentence from this repository's environment, Microsoft's speech service answered the
handshake with **HTTP 403** in 0.7 s; the voice catalogue still loaded (318 voices),
which is why a Natural voice could be listed, chosen and silent. The same sentence
through `edge-tts` 7.3.1 came back as 14,832 bytes of audio. Upstream dates the change
to about 2026-10-10 and the fix to 7.3.0 of 2026-10-13
([audit-2026-11-23](audit-2026-11-23/README.md)). So the add-on had been silent for
six weeks, on every Flow that added it before then, and the release download ships
7.2.8 inside it.

**And Flow hid it.** `edge.Synth._pull` caught every exception and passed, by design: a
reply that cannot be spoken is silent and the session carries on. Preview called `say`,
which returns as soon as the workers start, and answered "ok". The card under the
voice read "Added".

**Decided.**

1. **The pin moves to 7.3.1 and the floor to 7.3** (`voicepacks.ENGINES`,
   `pyproject.toml`, `uv.lock`: that one package and nothing else). 7.3.1 has the same
   four dependencies as 7.2.8. The floor is the service's, not a preference.
2. **An engine that is here but below its floor is not "Added".** `VoicePacks.outdated`
   compares the version on disk with the floor in the extra's own range; the card then
   says the voices are silent and offers **Update**, which is the Add route and
   installs the pin. A version Flow cannot read as numbers is never called old. The
   Windows download cannot install into itself and says to get a newer Flow.
3. **The update is used without a restart.** `flow/edge.py` imports `edge_tts` at the
   moment of use, so after an update of a copy this process had loaded, the loaded
   modules are dropped and the next reply imports the new ones. Only for engines named
   in `voicepacks.RELOADS`, which is `edge`: Piper holds a model and native code, and
   an update of it asks for a restart.
4. **A press that asked for sound says why there is none.** `edge.Synth` keeps the
   reason a reply made no sound (`REFUSED`, `UNREACHABLE`, `NO_SOUND`) and
   `Speaker.trouble(wait)` hands it over. Preview and Read aloud wait up to 5 s for the
   first sound or the failure and answer with the reason; a refusal of an old copy
   names the update. A reply the user cut off, and one cut short after it started, are
   not called silent.

**Not changed, on purpose.** A reply read out after a spoken question still fails
quietly: the answer is on the screen, and the pill is not given a new thing to say. The
standing line beside the voice list covers the case that can be known in advance.

**Measured after.** In this repository's environment, through Flow's own code and with
nothing played aloud:

| | before | after |
|:---|:---|:---|
| Version on disk, and what the card reads | 7.2.8, "silent", Update offered | 7.3.1, "Added" |
| A reply through `edge.Synth` | 0 bytes in 0.9 s, trouble "refused to speak" | 14,832 bytes in 0.75 s, no trouble |
| The same process, no restart, after `VoicePacks.install("edge")` | | loaded `edge_tts` is 7.3.1 and it speaks |
| `Api.replies_preview`, real `Speaker`, a counting sink for the sound device | | ok in 0.97 s; 118,656 bytes, 2.5 s of speech, written |

The page was driven in a browser on `python -m flow.home.demo --old-voices`: Preview
showed the reason in red, Update ran, the card read "Added", the line beside the voice
went, and Preview answered. 31 tests added; each of 16 single-line breakages of the
change was caught by them. The suite: 4190 tests, 5 skipped.

**Then heard.** Every check above counted bytes and played nothing. The same evening
the owner started Flow, pressed Preview with `Natural en-US-AvaNeural` chosen, and
answered that it speaks.

**Not done, and said so.**

1. **The Update button was not pressed on a real out-of-date PC by a person.** The
   owner's environment was updated through `VoicePacks.install` from a script, which is
   the code the button runs; the button itself was pressed only in the demo.
2. **The refusal was not driven through the whole API with the old copy**, because the
   old wheel was no longer on this PC once the environment was updated. It was measured
   at `edge.Synth` before the update, and the API's wording is held by tests.
3. **The release download still ships 7.2.8**, and the fix reaches those users with the
   next release, which is the owner's to cut. Not checked in a built download: whether
   it carries the package's version for the card to read. If it does not, the card
   still reads "Added" there; Preview says the service refused either way.
4. **Slower or empty answers after the fix**, which upstream users report. One reply
   here took 0.75 s. `NO_SOUND` is what Flow says if it happens.

**Reopens if:** (1) a current copy is refused - the service has moved again, and the
floor and pin are measured again, not guessed; (2) an update leaves a running Flow still
refused, which would mean dropping the loaded modules is not enough; (3) spoken replies
after a question go silent often enough that "one press of Preview away" is not an
answer: then the pill says it, and that is argued with the pill's own rules in hand.

### 2026-11-23 — One surface: compact only. The Classic pill is retired, in stages

**The question, and the owner's answer.** Open since 2026-09-04 ("One surface, and
which one"). On 2026-11-23 he asked what was left to adopt from the Classic pill, or
whether to ignore it in full and stay with compact. Checked against the code and put to
him; he answered **"Compact only"**.

**What the check found.** Nothing left to adopt.

- All five gaps [one-surface.md](one-surface.md) listed are closed: Settings and Help by
  Flow Home (2026-09-22), the hand editor, the "kept" line and Refine's "say more" on
  2026-10-02.
- Compact has been the default since 2026-09-23 and is what the owner's profile runs.
  Classic was reachable from one row in Flow Home ▸ Settings and from `--design`.
- Two things Classic has that compact does not get, named to him before he answered: a
  bubble that holds the words before they paste, and a scrolling conversation card.
  Compact shows the words under the pill during a hold, Flow Home ▸ Conversations keeps
  the history, and the panel flow (`Profile.panel_flows`) still holds a Refine for Send.
- The plan's taste call, whether a Type hold names the window the words are going to,
  stays at "nothing": the hold says "listening - let go to paste". Reopens on the first
  wrong-window paste that happens to him.

**What retiring it takes, measured the same day.** `flow/ui.py` is 7,936 lines and
`ui_compact.py` imports 59 names from it, because the plan's step 2 (move the shared
code out) was never done. 33 test files import the module, 1,658 tests between them.
`scripts/selfdrive.py`'s gate drives the Classic `Pill`; nine scripts import it. So it
is staged, with the suite green at each stage.

**Stage 1, done with this entry: nobody is offered Classic.**

- Flow Home ▸ Settings ▸ The pill lost its Design row and its "Classic panel" row
  (width and place), with their routes and payload keys. The card holds the panel-flow
  switch and nothing else.
- A profile that names Classic is told once, "the Classic pill is retired - Flow has
  one pill now, and this is it", and moved to compact. This withdraws 2026-09-23's
  "a profile that names a design keeps it": that promise was for the release in which
  Classic was one switch away, and with the switch gone a remembered "current" would be
  a pill nobody could get back from.
- `--design` is out of `--help` and out of the guide's flag table. It is still accepted,
  for one run and never stored, because the Classic classes are still on disk and their
  tests, and the cases that pin the rebuild loop, launch through it. It goes with them.
- README and guide no longer send anybody to the Classic pill.

Measured: 4192 tests, 5 skipped. The Settings page was read in a browser on the demo:
nine cards, "The pill" with one row, no error in the console.

**Not done yet, and in this order.**

1. **Done, stage 2: the 33 test files are sorted** ([one-surface.md](one-surface.md),
   "Stage 2", has a row per file). Of 1,659 tests, 1,039 stay (they test shared
   helpers, or never needed a Classic window), and 531 go with the classes. The other
   89 reached shared code through a Classic window, and all 89 are now covered without
   one: the 37 launch tests in `test_main.py`, `test_hotkey.py` and `test_stats.py`
   were changed in place to launch with no `--design` and `CompactPill` patched; 42
   were ported into 41 new tests against `Session` or `CompactPill`; and 10 were
   already asserted by a named test that needs no window. The originals stay until
   stage 3 deletes them with their classes. Measured: 4,233 tests, 5 skipped.
   The sort also found five things only the Classic pill guarantees, which no port
   can carry without product code: the 120 s hold ceiling, the per-frame drain of
   late paste warnings, refusing a hold while the editor is open, the editor's focus
   check, and a tested refusal of Flow's own window as the paste target. Reading the
   compact code also turned up an Edit chip that calls an undefined `dev`, and editor
   fonts that never scale. All are listed there, for the owner before stage 3.
2. Port `scripts/selfdrive.py`'s gate to the compact surface, or drop it on the owner's
   word.
3. Delete `Pill`, `Bubble`, `ConversationCard`, `HelpWindow`, `switch_design` on both
   surfaces, the rebuild loop in `__main__`, `--design`, and `paint.TeeCanvas`; then
   the `design`, `panel` and `place` profile fields after a release of ignoring them
   (and `mic` and `mic_at`, which only the Classic pill reads). Move the test fixtures
   other files import out of `test_menu.py`, `test_pill.py` and `test_bubble.py`
   first, and cut the Classic classes out of the mixed files rather than deleting
   those files whole. Stage 2's notes list both.
4. Move what compact borrows out of `ui.py` into modules of its own.
5. Rewrite the guide and architecture sections that describe the bubble, the marks row
   and the held draft.

**Reopens if:** (1) somebody turns out to rely on holding a draft and correcting it by
voice before it is sent, which only Classic did for Type: the answer is then that
feature on the compact surface, not the old window back; (2) a stage cannot keep the
suite green without deleting a test of session behaviour that nothing else covers: that
test is ported first or the stage stops and says so.

### 2026-11-24 — You choose, Flow does not guess: styles and lenses are selected in settings, a Refine grows into one piece, and hands-free only dictates

**What the owner hit.** On 2026-11-24 he said Refine went to codex and came back but
neither offered the result nor pasted it, that the tap was flaky, and that Refine and
Ask "look engaged but do nothing". The trace and a read of the code explained each:

- His profile had the earlier panel flow on (`Profile.panel_flows`), so every Refine
  waited on the panel for Send. Switched off on his machine the same day, on his yes.
- A Refine sent while hands-free (by "boom" or the send key) is never given a landing,
  so its result fell through to a card with Copy and no paste.
- There is no double-ctrl gesture: one short tap of the chord toggles hands-free, a
  double tap toggles only once, the Ask chord's tap toggles it too, and the guide
  describes both a single and a double tap.
- Hands-free shows no words and collects them into a draft that lands only on "boom",
  the send key or a hold, so it looked live and did nothing.
- An answer had no way into a window but Copy.
- No trace record says whether a result was pasted, refused or kept for Paste last.

**What he decided, in one grilling round** (vocabulary in [GLOSSARY.md](../GLOSSARY.md)):

1. **Styles.** A style is a named way Refine writes, with instructions he can read and
   change. Four are built in (Prompt for a coding agent, Email to send, Chat message,
   Tidy up), each editable with a way back to the original, and he can add his own.
   They live on their own Styles page in Flow Home, which replaces "What Refine writes"
   and shows where each style is used and when it last was.
2. **Selected, not spoken, not guessed.** One style is selected and stays selected until
   he changes it, in Flow Home or from the pill's right-click menu, which is the same
   setting. A program may have its own style, which wins for that program; it is a
   program-to-style entry with no instruction box of its own, because instructions
   belong to the style. The line under the pill names the style a Refine used.
3. **A Refine grows into one piece.** Each hold adds what was said; Flow rewrites the
   whole piece and replaces what it landed before. A spoken change ("shorter", "add
   that it's due Friday") applies to the whole piece. The piece ends when he edits it
   himself, lands in another window or style, or says "done" — never on a timer.
4. **The pin covers everything that lands**: dictation, Refine, an inserted answer and
   Paste last. The answer card belongs to Flow and is not affected by the pin.
5. **Ask has its own section, with lenses.** A lens is a named viewpoint Ask answers
   from, with instructions he can read and change: No lens (the default, today's
   behaviour), Architecture and Business built in, and his own. Selected the same way
   as a style, and it stays selected. Lenses are instructions only; reading his
   calendar, mail or tasks is not part of this and is his to raise later. Ask stays
   grounded in the workspace folder, as now.
6. **The answer card gets Insert**, which lands the answer in the target window, or the
   pinned window when there is one.
7. **Hands-free is dictation only.** One tap of ctrl+win turns it on and one turns it
   off; double taps mean nothing special, and the Ask chord's tap no longer toggles it.
   While on, the strip says "hands-free - each pause pastes" and shows the words live;
   each pause of about a second lands what was said. A Refine or Ask hold still works
   on top of it. It turns itself off after two minutes of silence and says so.
8. **Auto-ask is removed.** It only ever ran while hands-free, which no longer asks.
9. **Answers are not read aloud by default.** A switch in Ask's settings turns it on.

**What this supersedes.**

- 2026-11-22, "Refine writes for the window": Flow guessing the kind from the program
  and the tab title (`kinds.detect`, the "Flow decides" option). Removed: Refine writes
  in the selected style, or the program's own.
- 2026-11-22, "The pill is an indicator": the spoken restyle of what landed ("make it an
  email", "as a prompt", "tidy it up"). Those phrases are dictation again. Spoken
  *changes* to the piece, "scratch that" and "done" stay.
- 2026-11-22, "What was not done": the open questions on auto-ask and on reading
  answers aloud are closed by items 8 and 9.

**Why.** Each removal takes away a place where Flow decided something he did not see it
decide — a style guessed from a window title, a sentence taken as a command, a draft
collected out of sight, an answer spoken unasked. Every one of them reached him as
"engaged but does nothing" or as a result he did not expect.

**Built the same day, on his "Yes, build it"**, suite-green; at the desk it is the first
item in `NEEDS_YOU.md`. Where each part lives, and the two calls the build made:

- **Styles**: `flow/kinds.py` (`register`, `my:` keys, `resolve` reads no window,
  `wanted` names no style), `refine.brief(..., instructions)` with the shared closing
  lines every style gets (`_STYLE_TAIL`: the dictation is material, never a request),
  `refine.style_text` for what the page shows, and the profile's `styles`,
  `style_edits`, `style_used`. Flow Home ▸ Styles, and the pill's *Refine writes* rows.
  A built-in as shipped still sends its measured brief, byte for byte.
- **Pieces**: `Session.open_piece`, `_grow_piece`, `end_piece`. A grown piece is the
  CLI's rewrite of every hold's words as said, replacing the last landing through the
  same retype a spoken change uses. **The call:** a landing was replaceable only up to
  800 characters and one line break (`CORRECT_MAX_*`), which an email exceeds on its
  first landing. Those limits were set for dictation that an editor may have reformatted
  as it was typed; a piece was *pasted*, so outside terminals a Refine landing may now be
  replaced up to 6,000 characters and 80 line breaks (`piece_unfit`). Terminals keep the
  strict limits, so there a multi-line result cannot grow and the next Refine lands as
  new text. A piece that cannot grow keeps what landed and pastes the new words as said.
- **Lenses**: `flow/lenses.py`; a lens is a clause after the question's grounding,
  counted in the same budget, and the waiting line names it. Flow Home ▸ Lenses, under
  Ask, which also holds *Read answers aloud*; the pill's *Ask answers through* rows.
- **Insert**: a chip between Copy and the hint on the answer card (the hint shortened to
  "hold to reply" to fit). **The call:** the button only. The spoken "paste that answer"
  floated in the grilling was not part of what he confirmed, and was not built.
- **Hands-free**: `CompactPill._pump_handsfree` and `Session.send(dictate=True)`; the
  Ask chord has no tap (`ASK_ACTIONS` `toggle_action` empty). Refine by the send key or
  "boom" now takes the release's landing (`CompactPill._send`).
- **Read aloud**: `Profile.read_answers`, default off; `Session.muted` starts from it and
  `toggle_speech` saves it. `auto_ask` is gone from the profile; `Session.auto_ask` is
  held False only while the retired Classic surface still reads it.
- **The trace**: a `landed` record per handover (`how`, `pinned`, a reason category),
  so the next report from the desk can be read from `diag.jsonl`.

**Reopens if:** (1) selecting a style in settings turns out to cost him more than the
spoken switch it replaced, measured by how often he opens the menu to change it between
two Refines; (2) a piece rewritten as a whole drifts from what he said in an earlier
hold — then a piece keeps its earlier holds' text fixed and only the new part is
rewritten.

### 2026-12-11 — Keep the previous Mac recognizer only for an in-place migration

The installed Mac launcher starts Python in the checkout that `git pull` updates.
An existing profile can skip the release that introduced staged Parakeet setup.
Until the first Parakeet load succeeds, that profile can use cached Whisper models
or its already granted Apple Speech helper while the new build downloads or retries.
A fresh profile records that it started on Parakeet, including when saved partway
through setup. A saved speech build ends legacy selection for that profile, including
during cached model repair. The Mac CLI leaves hardware and weight selection to Flow.

The default Mac Python environment includes the CPU runtime so that a subsequent
`uv sync` preserves cached offline dictation. Whisper dependencies continue to serve
in-place migration and the Windows fallback. The Windows physical check is deferred.

## 2026-12-16 — Read answers aloud applies to typed Ask questions

This supersedes the typed-question silence rule. Sending a question from Home
uses the same read-aloud setting as speaking it. The answer stays in the
conversation without raising the pill panel. Muting still suppresses speech.

## 2026-12-17 — Hands-free Ask and trusted project access

Starting Hands-free explicitly requests spoken replies for the session.
Muting during a reply also interrupts queued hands-free speech. The saved
preference for ordinary Ask is unchanged by starting or ending Hands-free.

For Ask in a selected trusted workspace, this supersedes the November 8 Kiro
working-directory decision. All four CLIs read the current checkout in place.
Kiro can start workspace programs before its tool policy applies. Flow refuses
known local startup configuration in the project or its ancestors below the
home directory, including MCP settings, hooks and agents. This guard is not
a sandbox. Only select trusted folders. Refine and hands-free requests with
project access disabled retain the isolated launch for Kiro.

The real-workspace probe on macOS read an untracked source file and followed
up across a permission change with each CLI. Regression tests cover launch
directories, blocked startup configuration, project opt-out and file review.

## 2026-12-17 — Native sessions for workspace and hands-free Ask

Use the selected CLI’s planning mode and resume its session in the same
workspace. Users want the project’s own setup and continuity with their IDE.
This supersedes the Kiro startup filter above and earlier guarantees about
disabling hooks and session storage for these Ask calls. Choosing a workspace
trusts its startup configuration. Plan Mode requests planning and Flow asks
before requesting implementation. The CLI governs actual tool access.

These sessions skip Flow’s Answer style and Perspective prompts. Supply a
Grill Me fallback only when requested and absent from the workspace.
Flow History retention remains independent of native CLI session storage.
The active conversation retains its turns until closed so scrollback and
explicit Markdown export include the full retained discussion.

### 2026-12-18 — One Ask eye when DeskDive is installed on Mac

Samar chose the separate DeskDive installation as the only eye backend where
it is installed, with explicit display consent and full desktop control after
starting a visible session. The December 4 window choice still applies without
the integration. Neither a spoken phrase nor Every question authorizes an
entire display. Never still disables sharing. An unavailable configured
executable requires repair or reconnection. Do not fall back to a window
capture or send the image to a different agent.

The first implementation scopes authority to one Ask request, which can have
many actions. A fresh ephemeral Codex thread gets typed tools for that request.
This keeps desktop authority out of resumed workspace threads and avoids
persistent MCP configuration. DeskDive's local review, physical takeover and
Stop remain in the path. A display bounds the image, not the effect of input.
Revisit cross-turn authority only after validating deliberate renewal and
revocation. See the [Mac setup guide](guide.md#mac-with-deskdive).

### 2026-12-18 — Local vision alongside Codex

Samar requested local AI for DeskDive. The eye selects the vision provider
for one request. Local AI sends the current image directly to a loopback
Ollama service and uses the same DeskDive control checks as Codex. It has no
cloud retry. Keep local exchanges visible under the usual history policy
and out of later automatic CLI context. Ordinary Ask keeps its provider.

## 2026-12-18 — One Dictate shortcut on Mac

Dictate chooses the one-time override, then the app assignment, then the global
style. Clean is the initial default. The separate Refine mode and its delivery
picker are retired on Mac. Previous explicit rewrite settings do not grant
permission to send ordinary speech to an agent, so automatic rewriting has
separate preferences. Notes and Ask capture directly into their editors.
Transforms operate on existing text and leave capture preferences unchanged.
Windows retains its mode controls.


## 2026-12-24 — Opt-in third pill for NOCA desktop control (local Splash Glimmer)

Flow adds an **opt-in third pill** (`flow/noca.py`, `Settings → Agents & Models → Desktop control (NOCA)`)
that drives pinned **NVIDIA/NOCA `v0.0.2`** standalone controllers and an isolated `noca-agent` venv under
`~/.flow/noca/`.

- **Why:** Verified live on Apple silicon with Splash **Muse-Glimmer 1.5** (`127.0.0.1:8095` / `18869`):
  ~8.8 s warm plan-to-approval, ~21.9 s full write+verify round-trip, zero schema errors, and full
  voice-to-action control without Flow giving up microphone ownership (unlike the retired DeskDive HUD).
- **Zero new deps / no secrets in Flow:** Pure stdlib `flow/noca.py`; bearer tokens and self-signed TLS
  material live solely in `~/.flow/noca/creds/` (`0700`/`0600`) and pass via `NOCA_AGENT_SERVICES__AUTH_TOKEN`.
- **Approval ergonomics:** Defaults to asking before every mutating call with four pill actions:
  **Approve**, **Approve all** (auto-approves remaining tool calls for that task while still pausing on
  clarifying questions), **Deny** (lets the agent try another approach), and **Stop** (terminates immediately).
  An **Auto-approve actions** switch in Settings passes `--approve-tools` for hands-free runs.
- **Security note:** NOCA `v0.0.2` `browser_controller` (8001) and `terminal_controller` (8002) bind
  `0.0.0.0` despite `.env`, so Flow starts controllers on demand, requires TLS + 32-byte bearer token,
  sets `NOCA_SERVICE_AUTH_PUBLIC_DOCS=false`, and stops them on Flow exit.
