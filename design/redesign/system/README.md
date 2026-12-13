# Flow design system (Phase 3)

Open `index.html` through a local server (it loads `tokens.css`, `components.css`, the fonts).
Use the Light/Dark switch, or add `#dark` to the URL.

## Files
| file | what | edit? |
|---|---|---|
| `tokens.py` | **the one source**: the pill anchors (gen.py's values), derived OKLCH ramps, light and dark roles, type, space, radius, motion, stroke | yes |
| `tokens.css` | generated: layer 1 ramps (`--base-*`), layer 2 roles (light default; `[data-theme=dark]` and `[data-theme=system]` remap), layer 3 components (`--btn-*`, `--row-*`, `--pill-*`), with measured ratios as comments | no |
| `flow_palette.py` | generated design-time Python palette + LIGHT/DARK roles + motion ms | no |
| `flow/home/static/tokens.css` | generated Home variables, with `/fonts/...` URLs | no |
| `home.css` + `components.css` → `flow/home/static/app.css` | generated Home layout and the complete component layer; edit the two sources, never the bundled output | sources only |
| `flow/theme.py` | generated runtime palette and geometry for the Tk surfaces | no |
| `design/compact/theme.py` | generated constants consumed by `design/compact/gen.py` | no |
| `contrast.md` | generated: every meaning colour on its real background, measured. **Failures: none** | no |
| `icons.py` → `icons.svg`, `icons.md` | 55 icons in the pill mic's language: 16 box, 1.4 stroke (C7), round caps, no fills; Flow's own drawing, so no third-party licence | `icons.py` |
| `components.css` | every component, from tokens only; plain CSS, no build | yes |
| `build_index.py` → `index.html` | the system page | `build_index.py` |
| fonts | IBM Plex Sans 400/500/600 and Mono 400, loaded from the repo's `flow/assets/fonts/` (OFL, `LICENSE.txt` there); no copy | — |

Rebuild: `python3 -I tokens.py && python3 -I icons.py && python3 build_index.py`. The first
command also refreshes Home's `tokens.css` and `app.css`, `flow/theme.py`, and
`design/compact/theme.py`.

## Decisions this system carries
- Light by default for Home and the Flow window; dark is a remap of the same roles (Gate 1, C1).
- **The pill is dark in every theme, and its rest is gen.py exactly** (C2). `tokens.py` holds gen.py's values as *anchors* that nothing derives into or overwrites.
- Each meaning's ramp is derived from the hue of its pill anchor, so Home's green is the pill's green made darker for a white page. The light text roles step down the ramp until they pass 4.5:1, and the result is measured, not assumed.
- Type: IBM Plex Sans, kept (bundled, OFL, no runtime fetch, R16). Six sizes: 12, 14, 16, 20, 28, 40. Weights 400, 500, 600. Mono only for code and keys. No display face: the 40 px figure weight carries the numbers.
- Spacing: a 4 px rhythm, 2–64. Radius: control 8, card 12, sheet 16, round. Elevation: borders first; shadow only where something floats (menus, toasts, dialogs, pill cards).
- Motion: six named durations, with a reduced-motion fallback. The meter cadence is 150 ms, matching the level updates.
- `control-edge` (≥ 3:1) is kept separate from the quiet `line`: control boundaries meet WCAG 1.4.11, and dividers stay calm.
- Every outcome is words plus an icon (`.tag`), never a dot alone.

## One palette source, three consumers
1. **Flow Home and the Flow window** (`flow/home/static/app.css`): `tokens.css` becomes the first stylesheet, and app.css's own `:root` block (app.css:10–23) is deleted. Its old names map onto roles: `--bg → --canvas`, `--text → --ink`, `--muted → --ink-2`, `--dim → --ink-3`, `--line → --line`, `--hearing → --hearing-mark`, and so on. The full map goes in the spec.
2. **The Tk pill** (`flow/ui_compact.py` and the shared constants it imports from `flow/ui.py`): `from flow.theme import *`, where `flow/theme.py` is `flow_palette.py` (one-surface.md already named `flow/theme.py` as this module's home). The hand-typed hex values in the pill code are replaced by names.
3. **gen.py** (`design/compact/gen.py:6–10`): its constant lines become `from flow.theme import BG, SHELL, …`. Its artboards stop fetching Plex from Google Fonts (gen.py:21) and point at `flow/assets/fonts`.

`tokens.py` lives once, here at `design/redesign/system/tokens.py`; tests assert that every generated consumer matches it. Nobody edits a generated file.

## What each platform can't draw, said now
| thing | Home / Flow window (WebView2, WKWebView) | Pill on Windows (Tk + GDI+ layered window) | Pill on Mac (NSPanel) |
|---|---|---|---|
| OKLCH, `color-mix()` | supported (Chromium ≥ 111, Safari ≥ 16.2). tokens.css itself emits hex only. | not used: Python gets hex from flow_palette.py | not used: hex |
| soft shadow on pill cards | yes | only inside the layered window's own bitmap. Each card window needs a margin as wide as the blur (~28 px) for the shadow to fall into, and the hit-test must ignore that margin | the window server draws it (`hasShadow`); no margin needed |
| 1 px ring and 1.4 px stroke, antialiased | yes | yes, through GDI+ (flow/paint.py). A plain Tk canvas would draw one hard pixel | yes |
| IBM Plex in the strip, cards and split labels | `@font-face` | needs Plex registered with GDI before Tk text draws. **Today only the classic pill registers it** (one-surface.md, "Found on the way"), so compact Tk text may fall back to a system face. This must be fixed for the new cards | needs `CTFontManagerRegisterFontsForURL` at launch |
| motion (card rise, split morph, toast) | CSS transitions | frame-stepped by the pill's own frame loop. Durations come from `MOTION_MS`. No springs | Core Animation, or the same frame loop |
| reduced motion | `prefers-reduced-motion` | read `SPI_GETCLIENTAREAANIMATION` | read `accessibilityDisplayShouldReduceMotion` |
| theme switch | `[data-theme]`, or `system` via `prefers-color-scheme` | **none needed: the pill is dark in every theme (C2)** | none needed (C2) |
| menu-bar icon | — | — | template images (black and clear), exported from icons.svg (`voice`, `mic`, `working`, `warning`, `stopped`) as PDF or @1x/@2x PNG. The system tints them |
| notification-area icon | — | one waveform `.ico` at 16/20/24/32 px, plus status **overlays** (not full recolours, per Microsoft's guidance) | — |
| the split on hover with words | — | text at 12 px through GDI+. The hover width is a state of its own; the rest stays 120 × 34 | same |

## Self-check against the anti-slop bar (system page)
- **No mono as decoration.** Mono appears only in token names and the type spec, which are code. The product components never use it.
- **No uppercase tracked labels.**
- **No colour without words.** Tags carry an icon and a word, and switches say On or Off.
- **Contrast.** Every text pair is at least 4.5:1 and every control edge at least 3:1, as measured in `contrast.md`.
- **Line length.** Intro lines are capped at 68ch.
- **One primary action per component example.** The system page itself is a catalogue, not a view.
- **No rationale inside components.** The page's short captions are documentation and are not part of any screen.
- **Every component in every state.** This covers rest, hover, pressed, focus, disabled and loading, plus error where the component has one.
