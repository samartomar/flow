"""Flow's one palette and token source.

Run `python3 tokens.py` to write:
  tokens.css                 the design system's stylesheet (three layers)
  flow_palette.py            the design system's Python palette
  contrast.md                every meaning colour on its real background
  flow/home/static/tokens.css  Home's stylesheet variables and bundled font paths
  flow/home/static/app.css     Home's generated components and layout (components.css, home.css, HOME_PX)
  flow/theme.py              the Tk pill's generated palette
  design/compact/theme.py    the compact design generator's generated constants

Standard library only (R16). Colour work is done in OKLCH, so every shade is derived from
one hue angle per meaning instead of being picked by hand.

The pill's own values are ANCHORS, not derived: its colours come from gen.py and its primary
geometry is the three-capsule control Samar made main on 2026-12-13. The pill stays dark in
every theme (Gate 1, C2). Every other shade of a meaning colour is derived from the hue of
its pill anchor, so Home's green is the pill's green, made darker for a light page.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

OUT = Path(__file__).resolve().parent

# --------------------------------------------------------------------------- colour maths

def _srgb_to_lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _lin_to_srgb(c: float) -> float:
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def hex_to_rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def rgb_to_hex(rgb) -> str:
    return "#" + "".join(f"{round(max(0, min(1, c)) * 255):02X}" for c in rgb)


def rgb_to_oklch(rgb):
    r, g, b = (_srgb_to_lin(c) for c in rgb)
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l, m, s = (math.copysign(abs(v) ** (1 / 3), v) for v in (l, m, s))
    L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
    a = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    bb = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return L, math.hypot(a, bb), math.degrees(math.atan2(bb, a)) % 360


def _oklch_to_lin(L, C, H):
    a, b = C * math.cos(math.radians(H)), C * math.sin(math.radians(H))
    l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)


def oklch(L: float, C: float, H: float) -> str:
    """OKLCH to hex, reducing chroma until the colour fits sRGB (no hue shift)."""
    c = C
    while c > 0:
        lin = _oklch_to_lin(L, c, H)
        if all(-1e-4 <= v <= 1 + 1e-4 for v in lin):
            return rgb_to_hex(_lin_to_srgb(max(0.0, v)) for v in lin)
        c -= 0.002
    return rgb_to_hex(_lin_to_srgb(max(0.0, v)) for v in _oklch_to_lin(L, 0, H))


def luminance(h: str) -> float:
    r, g, b = (_srgb_to_lin(c) for c in hex_to_rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# --------------------------------------------------------------------------- layer 0: anchors
# The pill's generated colour anchors and primary three-capsule geometry.
PILL = {
    "BG": "#16181D", "SHELL": "#1A1D23", "TEXT": "#E6E8ED", "MUTED": "#949AA6", "DIM": "#656B78",
    "CHIP": "#22262E", "RING": "#2E323B", "RING_TOP": "#3A404B", "RING_OUTER": "#0B0D10",
    "CODE": "#C7CBD4", "PLACEHOLDER": "#7E8590",
    "HEARING": "#3ECF8E", "WAITING": "#7AA2F7", "ERROR": "#F2584A", "RECOVER": "#F68C36",  # C8: was #E8A33D
    "DICTATE": "#E6E8ED", "REFINE": "#E1B75C", "ASK": "#B48EF5",
}
# The pill's remaining anchored fills, including its two dimmed meter colours.
PILL_EXTRA = {
    "DIMBAR_ERROR": "#4A2F2D", "DIMBAR_RECOVER": "#4D3324", "METER_UNLIT": "#333B49",
    "STRIP": "#15181D", "PRIMARY_FILL": "#EAECF1", "PRIMARY_TEXT": "#15171C",
    "DISABLED": "#5C6270", "VOICE": "#43D5DC", "MODE": "#F19FD6",
    "SEND": "#7BD88F", "COMMAND": "#A4CD79", "HEARING_HIT": "rgba(62, 207, 142, .16)",
    "STAGE_DARK": "#2B2E34", "STAGE_LIGHT": "#ECE9E4", "TOOLTIP": "#0E1013", "STAGE_CAPTION": "#A5A9B2",
}
PILL_GEOMETRY = {
    "PILL_W": 120, "PRIMARY_PILL_W": 192, "PRIMARY_MARK_X": 24, "PRIMARY_MARK_W": 20,
    "PILL_H": 34, "PILL_RADIUS": 17, "PILL_PAD_X": 12, "PILL_GAP": 9,
    "PANEL_W": 400, "BARS": 15, "BAR_W": 2, "BAR_GAP": 2, "METER_REST_H": 3,
}

# Meaning -> its pill anchor. The hue of each anchor seeds that meaning's ramp.
MEANING = {
    "hearing": "HEARING", "waiting": "WAITING", "wrong": "ERROR", "needs-you": "RECOVER",
    "refine": "REFINE", "ask": "ASK",
}

# --------------------------------------------------------------------------- layer 1: ramps
STEPS = (50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950)
# Lightness per step, shared by every ramp so step N reads as the same weight in any hue.
L_STEP = {50: .985, 100: .962, 200: .925, 300: .865, 400: .78, 500: .69,
          600: .60, 700: .51, 800: .42, 900: .33, 950: .25}
# Chroma envelope: full at the middle, tapering to the ends so pale and deep tints stay clean.
C_ENV = {50: .14, 100: .22, 200: .36, 300: .58, 400: .82, 500: 1.0,
         600: 1.0, 700: .92, 800: .78, 900: .62, 950: .5}

# Neutrals: warm, hue 75, very low chroma. One "paper" family for the light page and the
# Flow window. The pill keeps its own cool neutrals (anchors).
NEUTRAL_H, NEUTRAL_C = 75.0, 0.010


def ramp(h: float, c: float) -> dict[int, str]:
    return {s: oklch(L_STEP[s], c * C_ENV[s], h) for s in STEPS}


def neutral_ramp() -> dict[int, str]:
    out = {s: oklch(L_STEP[s], NEUTRAL_C * (0.6 if s < 300 else 1.0), NEUTRAL_H) for s in STEPS}
    out[0] = "#FFFFFF"
    out[25] = oklch(0.992, 0.004, NEUTRAL_H)
    return out


RAMPS: dict[str, dict[int, str]] = {"neutral": neutral_ramp()}
ANCHOR_LCH = {}
for meaning, key in MEANING.items():
    L, C, H = rgb_to_oklch(hex_to_rgb(PILL[key]))
    ANCHOR_LCH[meaning] = (L, C, H)
    RAMPS[meaning] = ramp(H, max(C, 0.12))

# --------------------------------------------------------------------------- layer 2: roles
N = RAMPS["neutral"]

LIGHT = {
    # surfaces: a warm canvas, white sheets on it, and a quiet raised tint
    "canvas": N[100], "sheet": N[0], "sheet-sunken": N[50], "raised": N[0],
    "hover": N[50], "pressed": N[100], "selected": N[100],
    # lines
    "line": N[200], "line-strong": N[300], "focus": RAMPS["waiting"][600],
    # ink
    "ink": N[950], "ink-2": N[800], "ink-3": N[700], "ink-disabled": N[400],
    "on-primary": N[0], "primary": N[950], "primary-hover": N[900],
}
DARK = {
    "canvas": N[950], "sheet": oklch(0.27, 0.008, NEUTRAL_H), "sheet-sunken": oklch(0.23, 0.008, NEUTRAL_H),
    "raised": oklch(0.31, 0.009, NEUTRAL_H),
    "hover": oklch(0.33, 0.009, NEUTRAL_H), "pressed": oklch(0.36, 0.009, NEUTRAL_H),
    "selected": oklch(0.36, 0.009, NEUTRAL_H),
    "line": oklch(0.38, 0.008, NEUTRAL_H), "line-strong": oklch(0.46, 0.008, NEUTRAL_H),
    "focus": RAMPS["waiting"][300],
    "ink": N[50], "ink-2": N[300], "ink-3": N[400], "ink-disabled": N[600],
    "on-primary": N[950], "primary": N[50], "primary-hover": N[200],
}

# Meaning colours as roles: text (must reach 4.5:1 on its sheet), mark (3:1 non-text),
# tint (a quiet background), tint-line (its border).
for meaning in MEANING:
    R = RAMPS[meaning]
    LIGHT[f"{meaning}-text"] = R[700]
    LIGHT[f"{meaning}-mark"] = R[600]
    LIGHT[f"{meaning}-tint"] = R[50]
    LIGHT[f"{meaning}-tint-line"] = R[200]
    DARK[f"{meaning}-text"] = R[300]
    DARK[f"{meaning}-mark"] = R[400]
    DARK[f"{meaning}-tint"] = oklch(0.295, 0.022, ANCHOR_LCH[meaning][2])
    DARK[f"{meaning}-tint-line"] = oklch(0.42, 0.045, ANCHOR_LCH[meaning][2])
# Dictate has no hue: on a light page it is plain ink, as the pill's white glyph is "no tint".
LIGHT["dictate-mark"] = LIGHT["ink"]
DARK["dictate-mark"] = DARK["ink"]
# Destructive reuses "wrong".
for T in (LIGHT, DARK):
    T["destructive"] = T["wrong-text"]
    T["destructive-tint"] = T["wrong-tint"]
    T["preview-bg"] = "#1E1F22"
    T["preview-ink"] = "#C9CDD3"


def _tune_text(T: dict, bg_key: str, step_order: list[int]) -> None:
    """If a meaning's text role misses 4.5:1 on its sheet, walk to the next step that passes."""
    for meaning in MEANING:
        R = RAMPS[meaning]
        key = f"{meaning}-text"
        if contrast(T[key], T[bg_key]) >= 4.5:
            continue
        for s in step_order:
            if contrast(R[s], T[bg_key]) >= 4.5:
                T[key] = R[s]
                break


_tune_text(LIGHT, "sheet", [700, 800, 900])


def _first_step(R: dict, bg: str, need: float, order: list[int]) -> str:
    for s in order:
        if contrast(R[s], bg) >= need:
            return R[s]
    return R[order[-1]]


# Edges that identify a control (text field, checkbox, switch track, segmented frame) need
# 3:1 (WCAG 1.4.11). Decorative dividers keep the quiet --line.
LIGHT["control-edge"] = _first_step(N, LIGHT["sheet"], 3.0, [400, 500, 600])
DARK["control-edge"] = oklch(0.62, 0.008, NEUTRAL_H)
_tune_text(DARK, "sheet", [300, 200, 100])

# --------------------------------------------------------------------------- scales
TYPE = [  # name, size px, line-height px, weight — six sizes, no more
    ("caption", 12, 16, 400),
    ("body", 14, 20, 400),
    ("lead", 16, 24, 400),
    ("title", 20, 28, 600),
    ("page", 28, 36, 600),
    ("figure", 40, 44, 500),
]
SPACE = [("0", 0), ("1", 2), ("2", 4), ("3", 8), ("4", 12), ("5", 16), ("6", 24), ("7", 32), ("8", 48), ("9", 64)]
RADIUS = [("control", 8), ("card", 12), ("sheet", 16), ("round", 999)]
MOTION = [  # name, ms, easing, what it is for
    ("instant", 80, "linear", "press feedback, focus ring"),
    ("quick", 140, "cubic-bezier(.2,0,0,1)", "hover, menu open, tooltip"),
    ("settle", 220, "cubic-bezier(.2,0,0,1)", "card rise, toast in, drawer, pill split"),
    ("exit", 160, "cubic-bezier(.4,0,1,1)", "toast out, card close"),
    ("count", 600, "cubic-bezier(.2,0,0,1)", "a figure counting to its value"),
    ("meter", 150, "linear", "meter level cadence (matches the 150 ms level updates)"),
]
STROKE = 1.4  # every glyph and icon (Gate 1, C7)
COMPACT_TYPE = {"CAPTION": 12, "BODY": 13, "LEAD": 15, "SMALL": 11, "TAG": 10}
COMPACT_RADIUS = {
    1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 9: 9, 10: 10, 12: 12, 13: 13, 18: 18,
}
HOME_PX = (
    0.2, 0.5, 1, 1.2, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 11.5, 12, 12.5, 13,
    13.5, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 26, 28, 30, 32, 34, 35,
    36, 38, 40, 42, 44, 46, 48, 50, 52, 54, 56, 60, 62, 64, 70, 80, 94, 96,
    100, 110, 120, 132, 140, 150, 160, 170, 200, 210, 220, 232, 250, 260, 280,
    292, 320, 360, 380, 390, 460, 560, 640, 720, 760, 800, 820, 1080, 1220,
)


# --------------------------------------------------------------------------- writers
def _css_block(selector: str, roles: dict) -> str:
    return selector + " {\n" + "".join(f"  --{k}: {v};\n" for k, v in roles.items()) + "}\n"


def render_css(font_prefix: str = "../../../flow/assets/fonts/") -> str:
    prefix = font_prefix.rstrip("/") + "/"
    lines = ["/* Flow tokens. GENERATED by tokens.py - edit that, not this file.",
             "   Layer 1: ramps (--base-*). Layer 2: roles (--canvas, --ink, --hearing-text...).",
             "   Layer 3: components (--btn-*, --row-*, --pill-*...). Light is the default;",
             "   [data-theme=dark] remaps layer 2 only. The pill is dark in every theme. */", ""]
    lines.append(f"@font-face {{ font-family: 'IBM Plex Sans'; src: url({prefix}IBMPlexSans-Regular.ttf); font-weight: 400; }}")
    lines.append(f"@font-face {{ font-family: 'IBM Plex Sans'; src: url({prefix}IBMPlexSans-Medium.ttf); font-weight: 500; }}")
    lines.append(f"@font-face {{ font-family: 'IBM Plex Sans'; src: url({prefix}IBMPlexSans-SemiBold.ttf); font-weight: 600; }}")
    lines.append(f"@font-face {{ font-family: 'IBM Plex Mono'; src: url({prefix}IBMPlexMono-Regular.ttf); font-weight: 400; }}")
    lines.append("")
    base = {}
    for name, R in RAMPS.items():
        for s, v in sorted(R.items()):
            base[f"base-{name}-{s}"] = v
    for k, v in PILL.items():
        base[f"base-pill-{k.lower().replace('_', '-')}"] = v
    for k, v in PILL_EXTRA.items():
        base[f"base-pill-{k.lower().replace('_', '-')}"] = v
    scale = {}
    for name, size, lh, w in TYPE:
        scale[f"text-{name}"] = f"{w} {size}px/{lh}px var(--font-ui)"
        scale[f"size-{name}"] = f"{size}px"
    scale["font-ui"] = "'IBM Plex Sans', system-ui, sans-serif"
    scale["font-code"] = "'IBM Plex Mono', ui-monospace, monospace"
    for n, v in SPACE:
        scale[f"space-{n}"] = f"{v}px"
    for n, v in RADIUS:
        scale[f"radius-{n}"] = f"{v}px"
    for n, ms, ease, _ in MOTION:
        scale[f"dur-{n}"] = f"{ms}ms"
        scale[f"ease-{n}"] = ease
    scale["stroke"] = f"{STROKE}px"
    scale["measure"] = "34em"
    lines.append(_css_block(":root", {**base, **scale}))

    def roles_with_ratios(T: dict) -> str:
        out = []
        for k, v in T.items():
            note = ""
            if k.endswith("-text") or k in ("ink", "ink-2", "ink-3"):
                note = f" /* {contrast(v, T['sheet']):.2f}:1 on sheet, {contrast(v, T['canvas']):.2f}:1 on canvas */"
            elif k.endswith("-mark") or k in ("control-edge", "focus"):
                note = f" /* {contrast(v, T['sheet']):.2f}:1 on sheet (non-text, needs 3:1) */"
            out.append(f"  --{k}: {v};{note}\n")
        return "".join(out)

    lines.append(":root, [data-theme=light] {\n  color-scheme: light;\n" + roles_with_ratios(LIGHT) + "}\n")
    lines.append("[data-theme=dark] {\n  color-scheme: dark;\n" + roles_with_ratios(DARK) + "}\n")
    lines.append("@media (prefers-color-scheme: dark) { [data-theme=system] {\n  color-scheme: dark;\n"
                 + "".join(f"  --{k}: {v};\n" for k, v in DARK.items()) + "} }\n")

    comp = {
        # elevation: borders first, shadow only where something floats
        "elev-0": "0 0 0 1px var(--line)",
        "elev-1": "0 0 0 1px var(--line), 0 1px 2px rgb(20 18 14 / .06)",
        "elev-2": "0 0 0 1px var(--line), 0 4px 12px rgb(20 18 14 / .08), 0 1px 3px rgb(20 18 14 / .06)",
        "elev-3": "0 0 0 1px var(--line), 0 12px 32px rgb(20 18 14 / .14), 0 2px 6px rgb(20 18 14 / .08)",
        "focus-ring": "0 0 0 2px var(--sheet), 0 0 0 4px var(--focus)",
        # buttons
        "btn-h": "32px", "btn-h-sm": "28px", "btn-pad": "0 14px", "btn-radius": "var(--radius-control)",
        "btn-primary-bg": "var(--primary)", "btn-primary-fg": "var(--on-primary)",
        "btn-primary-hover": "var(--primary-hover)",
        "btn-secondary-bg": "var(--sheet)", "btn-secondary-fg": "var(--ink)", "btn-secondary-line": "var(--control-edge)",
        "btn-quiet-fg": "var(--ink-2)",
        "btn-destructive-fg": "var(--destructive)", "btn-destructive-line": "var(--wrong-tint-line)",
        # rows, cards, keycaps, meter
        "row-h": "52px", "row-hover": "var(--hover)", "card-pad": "var(--space-6)",
        "keycap-bg": "var(--sheet)", "keycap-line": "var(--control-edge)", "keycap-fg": "var(--ink-2)",
        "keycap-lit-bg": "var(--hearing-tint)", "keycap-lit-line": "var(--hearing-mark)",
        "meter-bar-w": "2px", "meter-gap": "2px", "meter-rest-h": "3px",
        "meter-on": "var(--hearing-mark)", "meter-off": "var(--control-edge)",
        "toast-w": "360px", "dialog-w": "640px", "menu-w": "240px",
        # the pill: gen.py's values, in every theme (C2)
        "pill-w": f"{PILL_GEOMETRY['PILL_W']}px", "pill-h": f"{PILL_GEOMETRY['PILL_H']}px",
        "pill-radius": f"{PILL_GEOMETRY['PILL_RADIUS']}px", "pill-pad": f"0 {PILL_GEOMETRY['PILL_PAD_X']}px",
        "pill-gap": f"{PILL_GEOMETRY['PILL_GAP']}px",
        "pill-shell": "var(--base-pill-shell)", "pill-hairline-outer": "var(--base-pill-ring-outer)",
        "pill-hairline-top": "var(--base-pill-ring-top)", "pill-line": "var(--base-pill-ring)",
        "pill-text": "var(--base-pill-text)", "pill-muted": "var(--base-pill-muted)", "pill-dim": "var(--base-pill-dim)",
        "pill-chip": "var(--base-pill-chip)", "pill-panel-w": f"{PILL_GEOMETRY['PANEL_W']}px",
    }
    lines.append(_css_block(":root", comp))
    lines.append("@media (prefers-reduced-motion: reduce) { :root {"
                 + " --dur-quick: 0ms; --dur-settle: 0ms; --dur-exit: 0ms; --dur-count: 0ms; } }\n")
    return "\n".join(lines)


def render_home_css() -> str:
    values = {str(value): value for value in HOME_PX}
    template = (OUT / "home.css").read_text(encoding="utf-8")

    def replace(match) -> str:
        name = match.group(1)
        if name not in values:
            raise ValueError(f"Home size {name}px is not in HOME_PX")
        return f"{name}px"

    home = re.sub(r"\{\{px:([0-9.]+)\}\}", replace, template)
    components = (OUT / "components.css").read_text(encoding="utf-8")
    return home + "\n" + components


def _python_pill() -> list[str]:
    body = ["# The pill (dark in every theme; generated primary-capsule anchors)"]
    for k, v in {**PILL, **PILL_EXTRA}.items():
        body.append(f'{k} = "{v}"')
    for k, v in PILL_GEOMETRY.items():
        body.append(f"{k} = {v}")
    body.append(f"STROKE = {STROKE}")
    body.extend([
        "DIMBAR = {",
        "    HEARING: HEARING, WAITING: WAITING, ERROR: DIMBAR_ERROR,",
        "    RECOVER: DIMBAR_RECOVER, None: DIM,",
        "}",
    ])
    return body


def render_python() -> str:
    body = ['"""Flow\'s generated theme. Edit design/redesign/system/tokens.py, not this file."""', ""]
    body.extend(_python_pill())
    body.append("")
    body.append("# Home and the Flow window's roles, for Python drawing beside them.")
    body.append("LIGHT = {")
    for k, v in LIGHT.items():
        body.append(f'    "{k}": "{v}",')
    body.append("}")
    body.append("DARK = {")
    for k, v in DARK.items():
        body.append(f'    "{k}": "{v}",')
    body.append("}")
    body.append("MOTION_MS = {" + ", ".join(f'"{n}": {ms}' for n, ms, _, _ in MOTION) + "}")
    return "\n".join(body) + "\n"


def render_compact() -> str:
    body = ['"""The compact design generator\'s constants. GENERATED by redesign/system/tokens.py."""', ""]
    body.extend(_python_pill())
    for name, size in COMPACT_TYPE.items():
        body.append(f"FONT_{name} = {size}")
    for name, value in COMPACT_RADIUS.items():
        body.append(f"RADIUS_{name} = {value}")
    return "\n".join(body) + "\n"


def write_css(path: Path | None = None, font_prefix: str = "../../../flow/assets/fonts/") -> str:
    css = render_css(font_prefix)
    (path or OUT / "tokens.css").write_text(css, encoding="utf-8")
    return css


def write_python(path: Path | None = None) -> None:
    (path or OUT / "flow_palette.py").write_text(render_python(), encoding="utf-8")


def render_contrast() -> tuple[str, list[str]]:
    rows, fails = [], []

    def check(label, fg, bg, need):
        r = contrast(fg, bg)
        ok = r >= need
        rows.append(f"| {label} | `{fg}` | `{bg}` | {r:.2f}:1 | {need}:1 | {'pass' if ok else '**FAIL**'} |")
        if not ok:
            fails.append(label)

    rows.append("| pair | fg | bg | measured | needs | result |")
    rows.append("|---|---|---|---|---|---|")
    for theme, T in (("light", LIGHT), ("dark", DARK)):
        for bg in ("sheet", "canvas"):
            for k in ("ink", "ink-2", "ink-3"):
                check(f"{theme} · {k} on {bg}", T[k], T[bg], 4.5)
            for m in MEANING:
                check(f"{theme} · {m}-text on {bg}", T[f"{m}-text"], T[bg], 4.5)
                check(f"{theme} · {m}-mark on {bg}", T[f"{m}-mark"], T[bg], 3.0)
                check(f"{theme} · {m}-text on its tint", T[f"{m}-text"], T[f"{m}-tint"], 4.5)
        check(f"{theme} · primary button label", T["on-primary"], T["primary"], 4.5)
        check(f"{theme} · primary hover button label", T["on-primary"], T["primary-hover"], 4.5)
        check(f"{theme} · destructive solid label", T["on-primary"], T["destructive"], 4.5)
        check(f"{theme} · secondary button label", T["ink"], T["sheet"], 4.5)
        check(f"{theme} · quiet button label", T["ink-2"], T["sheet"], 4.5)
        check(f"{theme} · tooltip text", T["sheet"], T["ink"], 4.5)
        check(f"{theme} · lit keycap text", T["hearing-text"], T["hearing-tint"], 4.5)
        check(f"{theme} · switch knob", T["on-primary"], T["primary"], 3.0)
        check(f"{theme} · focus ring on sheet", T["focus"], T["sheet"], 3.0)
        check(f"{theme} · control edge on sheet", T["control-edge"], T["sheet"], 3.0)
        check(f"{theme} · control edge on canvas", T["control-edge"], T["canvas"], 3.0)
        check(f"{theme} · preview text", T["preview-ink"], T["preview-bg"], 4.5)
    # the pill: its meaning colours on its own shell (dark, every theme)
    for key in ("TEXT", "MUTED", "CODE", "PLACEHOLDER"):
        check(f"pill · {key} text on SHELL", PILL[key], PILL["SHELL"], 4.5)
    check("pill · DIM (rest meter, non-text) on SHELL", PILL["DIM"], PILL["SHELL"], 3.0)
    check("pill · primary button label", PILL_EXTRA["PRIMARY_TEXT"], PILL_EXTRA["PRIMARY_FILL"], 4.5)
    check("pill · secondary button label", PILL["CODE"], PILL["CHIP"], 4.5)
    for key in ("HEARING", "WAITING", "ERROR", "RECOVER", "REFINE", "ASK", "DICTATE"):
        check(f"pill · {key} ring/glyph on SHELL (non-text)", PILL[key], PILL["SHELL"], 3.0)
        check(f"pill · {key} ring against the hairline RING_OUTER", PILL[key], PILL["RING_OUTER"], 3.0)
    text = ["# Contrast, measured (generated by tokens.py)", "",
            "WCAG 2.x relative luminance. Text needs 4.5:1; marks, rings, focus and control edges",
            "need 3:1 (1.4.11). The strong line is a decorative edge measured for information only.",
            "", *rows, "", f"Failures: {', '.join(fails) if fails else 'none'}"]
    return "\n".join(text) + "\n", fails


def check_contrast() -> list[str]:
    return render_contrast()[1]


def write_contrast() -> list[str]:
    text, fails = render_contrast()
    (OUT / "contrast.md").write_text(text, encoding="utf-8")
    return fails


if __name__ == "__main__":
    root = OUT.parents[2]
    write_css()
    write_css(root / "flow" / "home" / "static" / "tokens.css", "/fonts/")
    (root / "flow" / "home" / "static" / "app.css").write_text(render_home_css(), encoding="utf-8")
    write_python()
    write_python(root / "flow" / "theme.py")
    (root / "design" / "compact" / "theme.py").write_text(render_compact(), encoding="utf-8")
    fails = write_contrast()
    print("wrote design tokens, Home tokens.css, flow/theme.py, compact/theme.py, contrast.md")
    print("failures:", fails or "none")
