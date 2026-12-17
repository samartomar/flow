"""Flow — local English dictation with a talk-to-it refine loop.

Design constraints that shape every module here (see docs/analysis.md):
  R11  the agent CLI is never on the hot path
  R16  GUI, hotkeys and injection come from stdlib
  R8   fixed-size buffers, so a long session costs what a short one costs
"""

from pathlib import Path as _Path

SAMPLE_RATE = 16_000

#: Flow's icon — the pill's level bars ending in a text cursor (decisions.md 2026-09-23,
#: "Flow gets an icon") — for the tray, the windows and Flow Home. Drawn by
#: `scripts/make_icon.py`, which also writes `flow.svg` beside it.
ICON = _Path(__file__).resolve().parent / "assets" / "flow.ico"

# Bound audio buffered per decode even when speech never pauses.
MAX_UTTERANCE_SEC = 24.0
