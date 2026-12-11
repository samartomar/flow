/to-spec

Goal: build Flow's redesign. Everything it needs is decided and drawn. Turn it into one spec, then /to-tickets, then /implement-spec, one ticket at a time.

## Where everything is
On main once the redesign PR (branch `design/redesign-system`) merges. PR samartomar/flow#47, the 2026-12-11 decisions, is already merged.
- **The decisions, the authority.** Read these first, in docs/decisions.md:
  - **2026-12-12, "The redesign: light Home, one token source, and the split as capsules":** what Samar decided at the design gates.
  - **2026-12-12, "The redesign's open questions, decided by Claude on Samar's behalf":** R1–R16. Samar may reopen any of them by word alone. If one changes, follow it through to the screens it names and to its ticket.
  - **The three 2026-12-11 entries:** the split pill, the Flow window, and Corrections only with languages you speak.
- **The visual target:** `design/redesign/`. Start with its README.
  - **The design system:** `design/redesign/system/`.
    - `tokens.py` is the one source for palette, type, spacing, radius, motion and stroke.
    - It generates `tokens.css` and `flow_palette.py`, plus `contrast.md` with measured ratios.
    - `icons.py` draws Flow's own 55 icons at 1.4 px.
    - `components.css` and `index.html` show every component in every state, light and dark.
    - `system/README.md` gives the pipeline into `flow/home/static/app.css`, the Tk pill (`flow/ui_compact.py`) and `design/compact/gen.py`, and lists what Tk/GDI+ and a Mac can't draw.
  - **The screens:** `design/redesign/screens/`. Every screen and state, each with a `notes.md` giving its reasons.
- **Vocabulary:** GLOSSARY.md. It now has a "Surfaces" section: pill, capsule, strip, card, Flow window, note, conversation, health light, ladder level, What Flow heard.
- **Rules:** AGENTS.md and the docs it routes to; docs/product.md; docs/one-surface.md; docs/architecture.md; design/compact/README.md (the resting pill is gen.py's and does not change).

## Before the spec
1. **Start from main** with the redesign PR merged. Check main's rulesets and branch protection before each push (AGENTS.md).
2. **Run the languages measurement (R13)** before the languages-picker slice is ticketed. Ask: can Parakeet v3 be held to the chosen languages?

## The spec: vertical slices, foundations first
Each slice ships alone and leaves Windows behaviour unchanged unless a decision says otherwise. Each has measurable acceptance:
- tests, with the full unittest suite green;
- a desk check on Windows and on the M5 Pro Mac;
- a photograph of the real UI beside its `design/redesign/screens/` state.

Suggested order; refine it in the spec:
1. **Tokens and theme.**
   - `tokens.py` becomes the source for app.css, the Tk constants and gen.py.
   - `RECOVER` becomes `#F68C36` (C8), and `flow/glyphs.py` `STROKE` becomes 1.4. Re-photograph the pill at 100% and 300%.
   - Register Plex with GDI so the compact pill's text is Plex on Windows.
   - Home becomes light, with a dark remap.
2. **The snapshot and outcome codes (R1)** and the Flow.app link (R2).
3. **The failure ladder (R3, P2):**
   - health light and tray states;
   - Home banners;
   - notifications under R3's rule;
   - the crash supervisor (R4) on both OSes.
4. **Home's shell:** the rail (Today, History, Notes, Dictate, Refine, Ask, status card, Settings), plus Today with its numbers (P6) and privacy receipt (P5).
5. **History:**
   - row outcomes with Recover;
   - search;
   - What Flow heard (P1), which keeps Parakeet's per-word scores with each entry.
6. **The Dictate, Refine and Ask pages:**
   - Corrections (R12) and Voice with Test the whole chain (P4);
   - styles shown by their result, with per-style keys (C3);
   - conversations and lenses.
7. **The Settings dialog:**
   - every row as its value plus Change;
   - the mic picker with live levels;
   - languages (after R13);
   - the shortcut recorder with R7's refusals, plus mouse and headset buttons;
   - speech model, agent and projects, this Mac, your data with the report preview (R14), update.
8. **The pill:**
   - split capsules (R6);
   - menus anchored to their chevron;
   - every card;
   - Refine shows its changes (P3);
   - target read back during a hold (P7);
   - Flow in this app (P8);
   - "Hide the pill for an hour" (R7).
9. **The Flow window** (R8–R10): notes with versions, conversations, Send preview, Expand from a held draft, opening on each OS.
10. **The first run:** 8 steps, including the style step, with `firstrun.json` (R11, R14) and the stall rule.
11. **R16's two inclusions:** keeping dictation out of clipboard history, and not-pasted detection where the OS can tell.
12. **Sounds (R5)**, then the stale text:
    - guide.md's "Settings is a menu" and "Mac runs Lite";
    - the shortcuts.py comment;
    - "Words to listen for" in Voice, toasts and the checklist.

Also in the spec: find and remove the stray small Mac window (C4), and show History's skeleton only after 300 ms.

## Then
- **/to-tickets:**
  - one issue per slice on samartomar/flow, with labels from docs/agents/triage-labels.md;
  - blocked-by links;
  - each issue names its screens under `design/redesign/screens/`.
- **/implement-spec:**
  - one branch and one PR per ticket, TDD;
  - check AGENTS.md's branch rules before each push (main needs a PR, linear history and resolved conversations);
  - each PR shows the real UI's photograph beside its design screen, and nothing ships with the marks listed in `design/redesign/README.md`.

If anything in a slice contradicts a decision, don't design around it. Write it down as a challenge with the evidence, and ask Samar.
