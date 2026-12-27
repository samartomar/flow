"""Optional dedicated click-grounding role routing and Retina crop-zoom helpers.

Pure stdlib + NumPy + `flow.screen.png` (zero network imports). Helps local NOCA runs
pinpoint small icons on dense or canvas apps without evicting a single-slot primary VLM.
"""

from __future__ import annotations

from collections import OrderedDict
import json
import re
import threading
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
    "deixis",
    "holo",
)

_POINT_TAG_RE = re.compile(r"<point>\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*</point>", re.IGNORECASE)
_TUPLE_RE = re.compile(r"[\(\[]\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*[\)\]]")
_HALLUCINATED_COORD_RE = re.compile(
    r"(?:\bat\s*)?[\(\[]\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\s*[\)\]]"
    r"|\bat\s+-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\b"
    r"|\bx\s*[:=]\s*-?\d+(?:\.\d+)?\s*,?\s*y\s*[:=]\s*-?\d+(?:\.\d+)?\b",
    re.IGNORECASE,
)
_NOT_FOUND_TEXT_RE = re.compile(r"\bnot[_\s]+found\b", re.IGNORECASE)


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


def clean_target(label: str) -> str:
    """Strip hallucinated coordinate tuples/numbers from a target label."""
    text = _HALLUCINATED_COORD_RE.sub(" ", str(label or ""))
    text = re.sub(r"\s+", " ", text).strip(" ,;:-")
    return text


def compute_crop_box(
    width: int,
    height: int,
    cx: float,
    cy: float,
    *,
    zoom: float = 2.0,
    min_size: int = 240,
    keep_full_row_right: bool = True,
) -> tuple[int, int, int, int]:
    """Return clamped `(left, top, right, bottom)` centered around `(cx, cy)`.

    When `keep_full_row_right` is True and `cx / width >= 0.75`, expands the crop horizontally
    to the full row width so left-side labels remain visible for right-aligned toggles/switches.
    """
    w = max(1, int(width))
    h = max(1, int(height))
    z = max(1.0, float(zoom))
    crop_w = min(w, max(min_size, round(w / z)))
    crop_h = min(h, max(min_size, round(h / z)))
    left = round(float(cx) - crop_w / 2.0)
    top = round(float(cy) - crop_h / 2.0)
    left = max(0, min(w - crop_w, left))
    top = max(0, min(h - crop_h, top))
    right = left + crop_w
    if keep_full_row_right and (float(cx) / float(w)) >= 0.75:
        left = 0
        right = w
    return int(left), int(top), int(right), int(top + crop_h)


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


def parse_grounding_result(raw_reply: str) -> dict:
    """Parse grounding output into `{"found": False}` or `{"found": True, "x": float, "y": float}`."""
    text = str(raw_reply or "").strip()
    if not text:
        return {"found": False}
    if "{" in text and "}" in text:
        start = text.find("{")
        end = text.rfind("}")
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict) and obj.get("not_found"):
                return {"found": False}
        except (ValueError, TypeError, json.JSONDecodeError):
            pass
    pt = parse_grounding_point(text)
    if pt is None:
        return {"found": False}
    if _NOT_FOUND_TEXT_RE.search(text):
        return {"found": False}
    return {"found": True, "x": float(pt[0]), "y": float(pt[1])}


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


class GroundingCache:
    """Thread-safe LRU cache keyed by `(frame_sha1, roi, query)`."""

    def __init__(self, *, max_size: int = 16) -> None:
        self._max_size = max(1, int(max_size))
        self._lock = threading.Lock()
        self._items: OrderedDict[tuple[str, tuple[int, int, int, int] | None, str], tuple[float, float]] = OrderedDict()

    @staticmethod
    def _make_key(
        frame_sha1: str,
        roi: tuple[int, int, int, int] | None,
        query: str,
    ) -> tuple[str, tuple[int, int, int, int] | None, str]:
        roi_key = tuple(int(v) for v in roi) if roi is not None else None
        return (str(frame_sha1 or ""), roi_key, str(query or "").strip().lower())  # type: ignore[return-value]

    def get(
        self,
        frame_sha1: str,
        roi: tuple[int, int, int, int] | None,
        query: str,
    ) -> tuple[float, float] | None:
        key = self._make_key(frame_sha1, roi, query)
        with self._lock:
            val = self._items.get(key)
            if val is None:
                return None
            self._items.move_to_end(key)
            return val

    def put(
        self,
        frame_sha1: str,
        roi: tuple[int, int, int, int] | None,
        query: str,
        point: tuple[float, float],
    ) -> None:
        key = self._make_key(frame_sha1, roi, query)
        with self._lock:
            self._items[key] = (float(point[0]), float(point[1]))
            self._items.move_to_end(key)
            while len(self._items) > self._max_size:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
