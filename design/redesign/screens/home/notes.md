# Home: notes, scores and review log
Explanations live here, never on the screen.

## States drawn (each at 1440 × 900 and 1024 × 768)
| file | state | what it shows |
|---|---|---|
| default | day three, many items | today's words first (41 today, the newest 7, then All history); every outcome kind; one hovered row with its actions; P6 accent numbers; P5 privacy receipt; one tip |
| day-one | empty, setup in progress | checklist 3 of 6 with the model downloading; languages with Hindi said plainly; an empty list with a drawn example; history consent |
| loading | loading | skeleton rows and rail |
| needs-you | error (permission) | P2 failure ladder: amber banner with one fix; sidebar health "Needs you" |
| no-agent | offline / degraded | Refine and Ask off, dictation fine; one secondary action |
| not-running | error (stopped) | P2 top rung: Start Flow, setup report |
| long-text | very long text, long German word | a 92-word row clamped to 3 lines with Show all; a long compound German word wraps |
| focus | keyboard focus | focus ring on a row, its actions visible |
RTL: not applicable. Flow writes the language spoken and Parakeet hears 25 European languages, none right-to-left. The long German word stands in for it.

## Decisions taken on this screen
- **Superseded at Gate 4:** the rail is now Today, History, Notes, Dictate, Refine, Ask, the status card, then Settings (docs/decisions.md, 2026-12-12). The `build_home.py` sidebar draws that rail; the line below records the first draft.
- **Title "Today"** is the page, not "Home". The rail item says Today too.
- **Sidebar:** Today, History, Notes, then Dictate (Corrections, Voice), Refine (Styles) and Ask (Conversations, Lenses), each group naming its keys as keycaps. Notes and Conversations both open the Flow window, on its notes tab or its conversations tab. Speech model and Settings sit at the foot under the live status card.
- **Status card** (P2): health in words with a shape icon, the live mic with its meter, the model, the agent. It is never a colour alone.
- **Right rail** is about the person: accuracy in their voice (P6), what left the Mac (P5), and one tip. It holds no promotion and no setting.
- **Row actions** (Copy, Paste again, Fix a word, What Flow heard [P1]) show on hover or focus, floating over the row's end.
- **One primary action per view:** none on the default view (the page is for reading); Open Input Monitoring on needs-you; Start Flow on not-running.

## My score against the anti-slop bar (after fixes)
| rule | result |
|---|---|
| mono as decoration | pass: no mono on the screen |
| uppercase tracked headers | pass |
| coloured dots without words | pass: outcome tags are icon plus word |
| grey text under 4.5:1 | pass: ink-3 is 5.78:1 on the sheet, 5.18:1 on the canvas |
| lines over ~75 characters | pass after the fix: measure is now 58ch (about 72 characters) |
| empty space with no structure | pass: not-running is one focused message, and day-one's empty list draws an example |
| rationale in the UI | pass |
| text-glyph meters | pass: 15-bar meter |
| plain-text controls | pass: "Paste it" and "Paste last" are quiet buttons with a hover surface |
| one primary per view | pass |
| one decorative accent | pass: hue only where it means something |
| plumbing first | pass: "~/work/billing" appears only as the Ask row's subject, in its meta line |
| only the happy state | pass: 8 states |

## Against the craft list
- **Containers and depth:** a white sheet on a warm canvas, cards with hairline borders, shadow only on floating things. ✓
- **A scannable menu:** icons and words, grouped by job, with keys as keycaps. ✓
- **Hierarchy:** page title, then section, then rows, then meta. The 40 px figure leads the rail. ✓
- **Numbers as a feature:** 6.1 with its trend, 1,284 and 38. ✓
- **Rows that act:** hover actions, plus inline Paste it, Paste last and Recover. ✓
- **Restraint:** one tip, and no banner unless something is wrong. ✓
- **Chrome out of the way:** no top bar of selects; the window controls sit in the sidebar. ✓
- **Real affordances:** buttons look like buttons, and keycaps look like keys. ✓

## Fixes made in my own loop
1. The browser hyphenated mid-word ("fig-ures"). Turned hyphenation off.
2. At 1024, rows wrapped to four lines because the actions reserved a column. Actions now float over the row's end, and the sidebar and rail are narrower.
3. "Notes and conversations" wrapped. It is now "Notes" at the top and "Conversations" under Ask, which matches the decided groups.
4. The top of the rail cards was clipped by the page's overflow. Added 2 px of padding.
5. Long dictations ran to about 86 characters a line and filled the row. The measure is now 58ch, and rows over about 260 characters clamp to 3 lines with "Show all N words".

## Reviewer pass 1 (fresh subagent, photographs only): all 7 failed. What I did

**Fixed (agreed):**
- **Colour soup.** Five tinted tag colours made the list read as tag soup. Mode tags are now neutral with a coloured icon. Only failure states (Set aside, Not pasted) keep a tint.
- **Plain-text controls.** "Paste it" and "Paste last" are now bordered buttons. The verb is "Paste it" in both rows.
- **Hover actions covered the text.** They now sit at the end of the meta line, with tooltips.
- **Plumbing.** "claude" became "Claude Code". "~/work/billing" became "About the billing project". "Asked · Architect" became "Asked", with the lens in its detail view. Parakeet left the status card; the Speech model nav item covers it.
- **The privacy card contradicted itself.** It is now titled "What left this Mac today", reading "No audio, ever. 9 texts went to Claude Code…", with "Show the 9 texts".
- **The accuracy figure was backwards.** It is now "1 in 16 words needs fixing, was 1 in 11". Both side figures use one timeframe (today). The button is "Measure again", and a line says what that involves.
- **The tip card looked like a coach mark.** It now has a real title, "Fix a word by saying it", and the same treatment as the other cards.
- **At 1024 the rail was crushed.** The rail now drops below the list in two columns, and the status card wraps instead of truncating.
- **Sidebar keycaps were decoration.** They are gone. Group labels are plain, and keys live in tooltips, Settings and Voice. The shortcut is also gone from the Open notes button; it is a tooltip now.
- **"→ Terminal" was a glyph doing a word's job.** It now reads "Pasted in Terminal".
- **The Ask answer was greyed and smaller.** It now has the same size and ink as the question, set off by a quiet rule.
- **The "Show all" count disagreed with the meta count.** Fixed: one count, and Show all is a quiet button.
- **Loading.** The skeleton was near-invisible and the wrong shape. It is now visible, matches the real layout, and no longer says "Loading…" twice.
- **Needs-you banner.** It is shorter and explains what the pill is.
- **Day one.** One primary action: the next step, Choose languages. Cancel became a Pause button. One progress colour. The empty-state heading sits below the section in rank. The example is a real row. The history choice moved into its own card. The title is "Today", with the welcome as the subtitle.
- **Not running.** The title is "Flow's listener stopped", and it explains that this window is still open. Recent words stay visible underneath. The secondary action is "Report the crash…". The block is centred.

**Rejected, with reasons:**
- **"Use SF Pro."** IBM Plex is the approved type (Gate 3). It ships identically on Windows, where SF Pro cannot be bundled, and it is Flow's identity on the pill.
- **"Run the detail area edge to edge, with no inset sheet."** The sheet on a warm canvas was approved at Gate 3 as Home's depth model. On Windows, Home is an Edge app window, where a native source list doesn't exist either.
- **"The 15-bar meter is a text-glyph meter."** It is drawn bars matching the pill's meter, not text glyphs. Kept.
- **"Needs-you is said twice (banner and sidebar)."** That is the failure ladder (P2): the sidebar card is the standing health state on every page, and the banner is this page's one fix. Kept.
- **"Drop the tip."** "Teach once, at the moment" allows one tip at a time on Home. It was restyled instead.
- **"No primary action on default."** Reading is the job of this view, so no primary is correct.

## Reviewer pass 2 (a new fresh subagent): all 8 failed, with milder flaws. What I did

**Found the real cause of the line length.** The headless browser was serving a cached old tokens.css (68ch). The measure is now 34em (about 70 characters of Plex), and every photograph is taken with a cleared cache (`shoot.sh`).

**Fixed:**
- **Chips.** Mode chips are monochrome. Only Set aside (amber) and Not pasted (red) keep colour.
- **Contradictory numbers.** Accuracy is now a positive share, "94% of your words come out right the first time, up from 91% on 3 November". The side figures are words today and dictations today, with no fix count to contradict.
- **The right column was a stack of generated-looking cards.** It is now one quiet summary card: accuracy with a dated axis, today's figures, a privacy line with "Show what left", and the tip folded in as a single dismissible line.
- **Rail top aligned** with the list's top edge.
- **Row actions are labelled.** Copy and Paste again are visible, with More (⋯) for Fix a word, What Flow heard and Delete.
- **List end.** The list now ends with "34 more today · Show all".
- **Day one hangs together.** The sidebar says "Setting up · 3 of 7" and shows no fixture counts. The header keeps the date and Open notes. History is a checklist step, the caption is gone, and the example row carries an "Example" tag.
- **Not running** is now the same page with a red banner: "Flow has stopped…", Start Flow again (the primary action) and Report the crash. Paste buttons are disabled while it is stopped, and "listener" is gone.
- **Loading** skeleton matches the real row and card heights and keeps the header pieces.
- **Focus** ring is rounded and inset to the row.
- **Copy.** "Too quiet to be sure it was you, so nothing was pasted."
- **Sidebar meter.** Fewer, taller bars, so it no longer reads as dots.

**Rejected:**
- **"the pill" is jargon.** Flow's own Home already says "the pill" to people (app.js:49, 229), and the first run introduces it. Kept.
- **The Hindi/Hinglish line is a caption.** Decision 2026-12-11 requires it to be said plainly wherever languages are shown. Kept.
- **"Speech model" as a top-level item.** The decided rail has it (Models). Kept.
- **A local list shouldn't show a skeleton.** Kept for the one real case: the first open after a restart, while History is read from disk. Note for the spec: show it only after 300 ms.

## Reviewer pass 3 (a third fresh subagent): loading passed; the rest failed narrowly on copy and consistency. What I did

**Fixed:**
- **Banners** are now one bold status and one short clause, each under 75 characters. "Input Monitoring is off. Your shortcut does nothing until it’s on." "Dictation has stopped. Flow’s background part quit at 16:58." The button reads "Restart dictation", which avoids saying "Flow has stopped" inside an open Flow window.
- **Captions with reasons** were cut to a status: "Too quiet to be sure it was you". The day-one rows say "All 25 for now. Hindi and Hinglish aren’t supported." and "Off. Keeping it lets you find and paste things again." The Hindi clause stays because decision 12-11 requires it.
- **Chips** lost their borders, so they no longer look like buttons.
- **Row actions** use one slot, at the right. "Paste it" stays visible there for set-aside and not-pasted rows; the others appear on hover.
- **One link style:** a quiet button with a chevron, used for All history, Show all N words, See the 9 texts and Show all.
- **Row counts** are the same in every state: 7 rows plus "N more today".
- **Numerals** in the side card are one family (500 weight). The redundant "41 dictations" became "6 apps you dictated into". Dates are consistent ("3 Nov").
- **Privacy line:** "Your audio never left this Mac. 9 texts went to Claude Code." The link reads "See the 9 texts".
- **Focus ring** is full-bleed on the row.
- **Footer tint** now differs from the hover tint.
- **Nav** is regular weight, with the selected item in medium.
- **Day one:** one accent (green) for progress and done, and setup progress shown once in the list plus the sidebar status. The download bar sits in the row's action slot. The example row is set off by a sunken tint, not a card in a card. There is no header button, since there are no notes yet.
- **Status card** now gives the agent a state: "Claude Code, ready".

**Rejected:**
- **"The right column vanishes at 1024."** It is stacked below the list (two cards side by side) and reached by scrolling. The list comes first by design.
- **"Lenses is an unexplained product term."** It is the glossary's word for Ask's viewpoints, and its page explains it.

## Loop status
My own score passes every rule on the bar. Reviewer 3's remaining points are fixed or rejected above. Home passed Gate 4 (2026-12-12).
