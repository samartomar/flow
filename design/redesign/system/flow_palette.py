"""Flow's generated theme. Edit design/redesign/system/tokens.py, not this file."""

# The pill (dark in every theme; generated primary-capsule anchors)
BG = "#16181D"
SHELL = "#1A1D23"
TEXT = "#E6E8ED"
MUTED = "#949AA6"
DIM = "#656B78"
CHIP = "#22262E"
RING = "#2E323B"
RING_TOP = "#3A404B"
RING_OUTER = "#0B0D10"
CODE = "#C7CBD4"
PLACEHOLDER = "#7E8590"
HEARING = "#3ECF8E"
WAITING = "#7AA2F7"
ERROR = "#F2584A"
RECOVER = "#F68C36"
DICTATE = "#E6E8ED"
REFINE = "#E1B75C"
ASK = "#B48EF5"
DIMBAR_ERROR = "#4A2F2D"
DIMBAR_RECOVER = "#4D3324"
METER_UNLIT = "#333B49"
STRIP = "#15181D"
PRIMARY_FILL = "#EAECF1"
PRIMARY_TEXT = "#15171C"
DISABLED = "#5C6270"
VOICE = "#43D5DC"
MODE = "#F19FD6"
SEND = "#7BD88F"
COMMAND = "#A4CD79"
HEARING_HIT = "rgba(62, 207, 142, .16)"
STAGE_DARK = "#2B2E34"
STAGE_LIGHT = "#ECE9E4"
TOOLTIP = "#0E1013"
STAGE_CAPTION = "#A5A9B2"
PILL_W = 120
PRIMARY_PILL_W = 192
PRIMARY_MARK_X = 24
PRIMARY_MARK_W = 20
PILL_H = 34
PILL_RADIUS = 17
PILL_PAD_X = 12
PILL_GAP = 9
PANEL_W = 400
BARS = 15
BAR_W = 2
BAR_GAP = 2
METER_REST_H = 3
STROKE = 1.4
DIMBAR = {
    HEARING: HEARING, WAITING: WAITING, ERROR: DIMBAR_ERROR,
    RECOVER: DIMBAR_RECOVER, None: DIM,
}

# Home and the Flow window's roles, for Python drawing beside them.
LIGHT = {
    "canvas": "#F5F2EE",
    "sheet": "#FFFFFF",
    "sheet-sunken": "#FDFAF6",
    "raised": "#FFFFFF",
    "hover": "#FDFAF6",
    "pressed": "#F5F2EE",
    "selected": "#F5F2EE",
    "line": "#E9E6E2",
    "line-strong": "#D6D2CC",
    "focus": "#577DCF",
    "ink": "#24211C",
    "ink-2": "#504C47",
    "ink-3": "#696560",
    "ink-disabled": "#BBB7B0",
    "on-primary": "#FFFFFF",
    "primary": "#24211C",
    "primary-hover": "#383530",
    "hearing-text": "#027A4D",
    "hearing-mark": "#049862",
    "hearing-tint": "#EFFFF5",
    "hearing-tint-line": "#C8F2D9",
    "waiting-text": "#4263AB",
    "waiting-mark": "#577DCF",
    "waiting-tint": "#F8FAFF",
    "waiting-tint-line": "#DAE7FF",
    "wrong-text": "#B52B23",
    "wrong-mark": "#DB4237",
    "wrong-tint": "#FFF8F7",
    "wrong-tint-line": "#FEDED8",
    "needs-you-text": "#9B4F02",
    "needs-you-mark": "#C16301",
    "needs-you-tint": "#FFF9F5",
    "needs-you-tint-line": "#FEDFCB",
    "refine-text": "#826001",
    "refine-mark": "#A1790C",
    "refine-tint": "#FFFAEF",
    "refine-tint-line": "#F4E5C6",
    "ask-text": "#7350A8",
    "ask-mark": "#8E68CB",
    "ask-tint": "#FBF9FE",
    "ask-tint-line": "#EAE1FF",
    "dictate-mark": "#24211C",
    "destructive": "#B52B23",
    "destructive-tint": "#FFF8F7",
    "preview-bg": "#1E1F22",
    "preview-ink": "#C9CDD3",
    "control-edge": "#847F7A",
}
DARK = {
    "canvas": "#24211C",
    "sheet": "#292622",
    "sheet-sunken": "#1F1C19",
    "raised": "#33302B",
    "hover": "#383530",
    "pressed": "#403D38",
    "selected": "#403D38",
    "line": "#45423E",
    "line-strong": "#5B5753",
    "focus": "#BDD3FE",
    "ink": "#FDFAF6",
    "ink-2": "#D6D2CC",
    "ink-3": "#BBB7B0",
    "ink-disabled": "#847F7A",
    "on-primary": "#24211C",
    "primary": "#FDFAF6",
    "primary-hover": "#E9E6E2",
    "hearing-text": "#9FE5BE",
    "hearing-mark": "#66D09A",
    "hearing-tint": "#233029",
    "hearing-tint-line": "#375544",
    "waiting-text": "#BDD3FE",
    "waiting-mark": "#94B7FD",
    "waiting-tint": "#272D38",
    "waiting-tint-line": "#414D66",
    "wrong-text": "#FEC2B8",
    "wrong-mark": "#FE9789",
    "wrong-tint": "#372926",
    "wrong-tint-line": "#63443F",
    "needs-you-text": "#FFC59D",
    "needs-you-mark": "#F7A060",
    "needs-you-tint": "#352A22",
    "needs-you-tint-line": "#614735",
    "refine-text": "#E8D09F",
    "refine-mark": "#D5B36B",
    "refine-tint": "#322C20",
    "refine-tint-line": "#594B30",
    "ask-text": "#DAC8FE",
    "ask-mark": "#C3A5FA",
    "ask-tint": "#2E2A36",
    "ask-tint-line": "#514862",
    "dictate-mark": "#FDFAF6",
    "destructive": "#FEC2B8",
    "destructive-tint": "#372926",
    "preview-bg": "#1E1F22",
    "preview-ink": "#C9CDD3",
    "control-edge": "#898581",
}
MOTION_MS = {"instant": 80, "quick": 140, "settle": 220, "exit": 160, "count": 600, "meter": 150}
