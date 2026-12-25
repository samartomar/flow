"""Optional dedicated click-grounding role routing and Retina crop-zoom helpers.

Pure stdlib + NumPy + `flow.screen.png` (zero network imports). Helps local NOCA runs
pinpoint small icons on dense or canvas apps without evicting a single-slot primary VLM.
"""

from __future__ import annotations

import json
import re
from typing import Sequence

import numpy as np

from . import screen

GROUNDING_MODEL_HINTS: tuple[str, ...] = (
    "ui-tars",
    "showui",
    "swooplet",
    "os-atlas",
    "uground",
    "aguvis",
    "aria-ui",
    "grounding",
)

_POINT_TAG_RE = re.compile(r"<point>\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*</point>", re.IGNORECASE)
_TUPLE_RE = re.compile(r"[\(\[]\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*[\)\]]")


def is_grounding_model(model: dict | None) -> bool:
    if not isinstance(model, dict):
        return False
    low = str(model.get("id") or "").lower()
    return any(hint in low for hint in GROUNDING_MODEL_HINTS)


def resolve_grounding_model(
    primary_model: dict,
    available_models: Sequence[dict] | None = None,
) -> dict | None:
    """Return a dedicated grounding model on a separate endpoint, or primary if itself one."""
    if is_grounding_model(primary_model):
        return primary_model
    if not available_models:
        return None
    primary_id = str(primary_model.get("id") or "")
    primary_url = str(primary_model.get("base_url") or "").rstrip("/")
    for cand in available_models:
        if not isinstance(cand, dict):
            continue
        cid = str(cand.get("id") or "")
        curl = str(cand.get("base_url") or "").rstrip("/")
        if not cid or not curl or cid == primary_id or curl == primary_url:
            continue
        if is_grounding_model(cand):
            return cand
    return None


def compute_crop_box(
    width: int,
    height: int,
    cx: float,
    cy: float,
    *,
    zoom: float = 2.0,
    min_size: int = 240,
) -> tuple[int, int, int, int]:
    """Return clamped `(left, top, right, bottom)` centered around `(cx, cy)`."""
    w = max(1, int(width))
    h = max(1, int(height))
    z = max(1.0, float(zoom))
    crop_w = min(w, max(min_size, round(w / z)))
    crop_h = min(h, max(min_size, round(h / z)))
    left = round(float(cx) - crop_w / 2.0)
    top = round(float(cy) - crop_h / 2.0)
    left = max(0, min(w - crop_w, left))
    top = max(0, min(h - crop_h, top))
    return int(left), int(top), int(left + crop_w), int(top + crop_h)


def crop_rgb_and_encode_png(
    rgb: bytes,
    width: int,
    height: int,
    box: tuple[int, int, int, int],
    *,
    scale: int = 2,
) -> tuple[bytes, int, int]:
    """Crop an RGB frame to `box`, nearest-upscale by `scale`, and encode as PNG bytes."""
    w = int(width)
    h = int(height)
    left, top, right, bottom = box
    arr = np.frombuffer(rgb, dtype=np.uint8).reshape(h, w, 3)
    crop = arr[top:bottom, left:right]
    sc = max(1, int(scale))
    if sc > 1:
        crop = np.repeat(np.repeat(crop, sc, axis=0), sc, axis=1)
    ch, cw, _ = crop.shape
    return screen.png(crop.tobytes(), int(cw), int(ch)), int(cw), int(ch)


def parse_grounding_point(raw_reply: str) -> tuple[float, float] | None:
    """Parse `(x, y)` from JSON, `<point>x y</point>`, `(x, y)`, or `[x, y]`."""
    text = str(raw_reply or "").strip()
    if not text:
        return None
    if "{" in text and "}" in text:
        start = text.find("{")
        end = text.rfind("}")
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict) and "x" in obj and "y" in obj:
                return float(obj["x"]), float(obj["y"])
        except (ValueError, TypeError, json.JSONDecodeError):
            pass
    m = _POINT_TAG_RE.search(text)
    if m:
        return float(m.group(1)), float(m.group(2))
    m = _TUPLE_RE.search(text)
    if m:
        return float(m.group(1)), float(m.group(2))
    return None


def map_crop_point_to_screen(
    box: tuple[int, int, int, int],
    crop_w: int,
    crop_h: int,
    local_x: float,
    local_y: float,
    *,
    normalized_max: float = 1000.0,
) -> tuple[float, float]:
    """Map crop-local `[0..1000]` normalized or pixel coordinates back to screen space."""
    left, top, right, bottom = box
    box_w = max(1.0, float(right - left))
    box_h = max(1.0, float(bottom - top))
    lx = float(local_x)
    ly = float(local_y)
    if normalized_max > 0 and 0.0 <= lx <= normalized_max and 0.0 <= ly <= normalized_max:
        fx = lx / normalized_max
        fy = ly / normalized_max
    else:
        fx = lx / max(1.0, float(crop_w))
        fy = ly / max(1.0, float(crop_h))
    sx = max(float(left), min(float(right), left + fx * box_w))
    sy = max(float(top), min(float(bottom), top + fy * box_h))
    return round(sx, 1), round(sy, 1)
