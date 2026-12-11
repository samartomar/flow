# The pill: notes, scores and review log

## Boards (1440 × 900, the pill at real size; 2× shots for detail)
| board | states |
|---|---|
| 1-rest-split | 1 rest (gen.py exactly) · 2 draft mark · 3 pinned · 4 the split on hover · 5 tooltip over Refine · 6 tooltip over the Refine menu button |
| 1b-menus | 7 Refine ▲ menu with per-style keys (C3) · 8 Ask ▲ menu (lens, project, session) · 9 right-click menu |
| 2-talking-waiting | 10 opening the mic · 11 hearing in Dictate, with the target read back (P7) · 12 Refine · 13 Ask · 14 hands-free with a visible stop · 15 taking the last words · 16 silence during the hold · 17 waiting on Refine · 18 waiting on Ask · 19 still starting · 20 Esc cancelled + Recover · 21 landed |
| 3-refine | 22 Refine landed with changes (P3) · 23 See changes opened (diff) · 24 nothing to change · 25 Refine failed, words kept · 26 piece open · 27 Flow in this app (P8) |
| 4-cards | 28 permission off · 29 learning offer · 30 broken hold · 31 not pasted · 32 Secure Keyboard Entry · 33 Ask job needs a go-ahead · 34 busy session · 35 key helper stopped · 36 mic unplugged mid-hold · 37 no mic · 38 hold ceiling · 39 copied (Lite) |

Every item on the brief's pill list is here: rest; split; Type/Refine/Ask; talking, silent mic, waiting, Refine landed; every card (permission, learning offer, broken hold, not pasted with Paste last, agent job go-ahead, busy session, Secure Keyboard Entry, key helper stopped, mic unplugged mid-hold, Esc cancel); the right-click menu; the draft mark. Added from the ledger: opening, finishing, still starting, hold ceiling, nothing to change, Refine failed, piece, no mic, Lite, and P3, P7 and P8.

## Rules the drawing keeps
- **Rest is gen.py exactly** (120 × 34, SHELL, three hairlines, a 1 px ring, the 15-bar meter, the 1.4 stroked mic). C2: dark over any app.
- **The ring keeps five meanings.** Opening, finishing, still starting, cancelled and silent-during-hold each use an existing ring plus strip words or meter motion, never a new hue (decision 2026-09-04).
- **The split on hover** shows the three modes in their glyph colours, with words, because a click starts that mode once (12-11). Refine and Ask carry a ▲ for their menus; Dictate has none, since it has no lasting choice.
- **Lasting choices live in menus beside the mode** (12-11). The right-click menu holds what is about this app or this pill: Paste last, Pin, Hold drafts, Flow in this app, Open Flow or notes, Hide, Quit.
- **Every card** has a title that states the problem, one sentence, and at most one primary button (the white one, from gen.py's Send style), and it says where the words are.
- **Words on the strip** are in the UI face, sentence case, under 75 characters, with an icon where it helps.

## What each platform must do (from system/README)
- **Windows (GDI+ layered windows):** each card or strip is its own layered window above the pill, with a margin for the soft shadow. The split on hover is a wider state of the same window. Text is drawn through GDI+ with Plex registered first.
- **Mac (NSPanel):** the cards are panels that never take focus; a first click acts (acceptFirstMouse). The window server draws the shadows.

## My score against the anti-slop bar
| rule | result |
|---|---|
| no mono, no uppercase tracking | pass |
| no dot without words | pass: the draft and pin marks are icons with tooltips; every status has words on the strip or a card |
| grey on dark | pass: MUTED is 5.97:1 on SHELL (contrast.md) |
| line length | pass: the strip is capped at 330 px, and card text wraps at about 60 characters |
| rationale | pass: cards say status and the way out |
| plain-text controls | fixed: "Change" and "Pin" on the P8 card were plain text and are now buttons |
| one primary per card | pass |
| plumbing first | pass: "Claude Code" is the person's own agent, and the project is shown by name ("billing"), not by path |

## Fixes in my own loop
1. The menus overflowed their cells, so they moved to their own board (1b).
2. Fourth-column cards overflowed the board, and captions ran into the pills. Fixed with grid min-width, card max-width and more cell padding.
3. The keycaps on the "Copied" strip had a white background. Fixed.
4. "Say **done**" broke onto three lines because of a card title style. Fixed.
5. The failed-Refine card paired an amber icon with a red ring. Both are amber now: the words landed, so it is "needs you", not "wrong".

## Reviewer pass 1 (fresh subagent): 17 of 39 states failed. What I did

**Fixed (agreed):**
- **The ring is held to its five meanings.**
  - No ring while the mic is opening (10).
  - Amber for silence during a hold (16), a broken hold (30) and the hold ceiling (38), because each needs attention.
  - Red for things that failed: Refine failed (25), not pasted (31), shortcut stopped (35), mic gone (36, 37).
  - The learning offer is optional, so it has no ring (29).
- **The meter is green while hearing in every mode**, Ask included. Before, it was violet in Ask, so the meter meant mode in one place and hearing in another.
- **Outcome first, internals second.**
  - Strips: "Rewriting your words · 4 s", "Answering · 9 s".
  - Cards: "Change 3 files in billing?" (with "Claude Code waits for you." underneath), "Still answering your last question", "Your shortcut stopped working" (no "helper"), "Your 14 words are held" (the cause in the body), "Still writing this email" (no "holds"), and "Pasted as you said it".
- **One card template.** Fixed width (300), a neutral title icon (the ring carries state), × dismiss on every card, buttons on the right, at most one primary, and the primary moves forward.
  - 22 has no primary, because it leaves on its own.
  - 27 has none, because it is a settings popover reached from the menu.
  - 34's primary is "Stop it", not "Wait".
- **Toggles are checkmark items in menus**, not "Off" text. "…" is a real ellipsis. Quit has an icon. "Hold drafts in Terminal" uses a checkmark.
- **Keys are inline glyphs** everywhere (⌥⇧X, ⌘V). No boxed keycaps on the pill's surfaces.
- **No plain-text controls.** "Recover" and "Stop" are buttons on the strip. The stop square became a "Stop ⌃⌘" button.
- **See changes** no longer relies on red and green. Removed text is grey and struck through, added text is white and underlined, and a small legend explains both. The missing space before a deletion is fixed.
- **Copy:**
  - "Finishing what you said" (was "Taking the last words").
  - "Choose how Refine writes".
  - "Don’t ask again / Always" (was "Never").
  - "Paste again" is the one verb on every not-pasted card.
  - "How to turn it off" for Secure Keyboard Entry.
  - Fewer "·" joiners, with sentences instead.
- **Pin and draft marks** are drawn at 14 px and have tooltips.
- **The Ask menu** shows "Project: billing" and "New conversation" instead of a status line about the session.

**Rejected, with reasons:**
- **SF Pro, the native HUD material, NSMenu, and grey default buttons instead of the white capsule.** Plex and gen.py's styling were approved at Gate 3, and they ship the same on Windows. The menus are Flow's own dark menus today (`_dark_menu`) and stay that way, so the pill and its menus read as one object.
- **"The red slashed mic breaks glyph colour = mode".** gen.py draws the slashed glyph in the state colour (gen.py:90). That is the one exception, and it is deliberate.
- **"The meter is reused as progress while waiting".** That is gen.py's waiting state (the blue run that fills left to right, gen.py:156). The seconds count is in words on the strip too.
- **"Menus should anchor to the chevron."** A fair point. The anchor is the right end of the split. Spec note: place the menu with its leading edge at the chevron's centre and clamp it to the screen.

## Reviewer pass 2 (a new fresh subagent): close. Colour discipline, a few text-like controls, and states that disagreed with each other. What I did

**Fixed:**
- **One ring table, applied literally.** Red means it can’t proceed: shortcut stopped (35), no mic (37). Amber means your words are safe and you choose: not pasted (31), Secure Keyboard Entry (32), mic unplugged (36), broken hold (30), hold ceiling (38), Refine didn’t finish (25). Blue means waiting: busy session (34), whose "Stop it" is no longer the primary.
- **The slashed mic always takes the ring colour.** It is amber in 36 and red in 37.
- **One progress indicator per wait.** The spinner is gone from strips 17 and 18, leaving words with seconds plus the blue meter.
- **Real buttons on strips.** Stop (14) and Recover (20) are full-size buttons now.
- **P8 card.** Standard 26 px buttons, "Hold a draft: No, paste at once" using the decided wording, and no shortcut crammed into a value.
- **Cards are a fixed 300 px wide.**
- **Finishing (15)** no longer looks like a fill: the meter settles low and uneven.
- **See changes (23).** Removed words are struck through in grey (5.97:1). Added words are bold white, with no underline, so they don't read as links. The body line says what striking means, and the stray legend is gone.
- **Copy:**
  - "kept" is the one word for words Flow holds back.
  - "Restart to use it again".
  - "Starting up. Listening in a moment." It promises to listen rather than telling you to retry.
  - "Already reads well".
  - "Three changes."
  - The example word is "Kubernetes" (the product's own model name no longer appears).
- **The split** has even end padding and one hover shape (14 px radius) on both modes and chevrons.
- **Draft and pin marks** are 16 px.

**Rejected:**
- **"Take colour away from the modes."** Glyph colour is the mode (decisions 2026-12-11, gen.py). The real point inside it is that Refine gold sits too close to needs-you amber. That is raised to Samar as **C8**, with a measured proposal (docs/decisions.md, 2026-12-12).
- **"× next to Discard is ambiguous."** × means keep and dismiss, which is the card template's rule, and the tooltip says "Dismiss · Esc". Discard is explicit. Kept.
- **"Hold drafts" overloads "hold".** It is the decided wording (12-11, "Hold a draft for *app*"). Kept.

## Loop status
After round 2 the remaining disagreements are the decided constraints, plus C8 for Samar.

## Samar at Gate 4: the split, redrawn (2026-12-12)
- **Direction:** "my expectation was not what you have developed", with an example of a hover bar. I took its logic, not its look (docs/decisions.md, 2026-12-12).
- **Now:** on hover the 120 × 34 pill becomes **three capsules**: Dictate, Refine and Ask. Each is icon-only, the pill's own height and shell (hairlines and the 1.4 mic in its mode tint), with 6 px between them.
  - Refine and Ask carry their **chevron inside their own capsule**, as a second hit area.
  - Pointing at an icon or a chevron lights only that part, with one hover shape (13 px radius).
  - The **name appears in a fully rounded tooltip** above the part pointed at, with its keys ("Dictate ⌃⌘", "Refine ⌥⇧X", "How Refine writes").
  - **Menus open from the chevron that opened them**, anchored to its right edge.
- **The orange needs-you ring (C8)** is in every board, and its dimmed meter colour follows it.
- **Aligned:** the system page's split example now draws these capsules (`build_index.py` uses `build_pill.split`).
