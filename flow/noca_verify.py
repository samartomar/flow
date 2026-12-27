"""Pure-stdlib + NumPy frame verification, change filtering, and command guards for NOCA.

Zero network imports (`urllib` / `http.client` / `socket`). Decodes PNGs using Pillow when
installed and falls back to a self-contained stdlib `struct` + `zlib` PNG decoder (8-bit
Grayscale, RGB, Grayscale+Alpha, and RGBA with filter types 0-4).
"""

from __future__ import annotations

from collections import OrderedDict, deque
import math
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import time
import zlib

import numpy as np

try:  # Optional fast path when Pillow is present in the environment.
    from PIL import Image as _PILImage  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - optional dependency
    _PILImage = None

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE = b"\xff\xd8\xff"
_MAX_PNG_PIXELS = 64_000_000
_MAX_PNG_DECOMPRESSED_BYTES = 256_000_000
_URL_PARTS_RE = re.compile(r"^([a-z][a-z0-9+.-]*://)(?:[^/@?#]+@)?([^/?#]+)([^?#]*)", re.I)
_GENERIC_LABELS = frozenset({"", "button", "link", "item", "target", "this", "that", "it", "click"})
_DEICTIC_CMD_RE = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+)?"
    r"(?:click|press|tap|hit|open|select|activate)\s+"
    r"(?:on\s+)?(?:the\s+)?"
    r"(?:this|that|it)(?:\s+(?:one|button|link|item|thing|target|control|icon|tab))?"
    r"[.?!]*\s*$",
    re.IGNORECASE,
)
_POINTER_ACTION_NAMES = frozenset({"click", "double_click", "right_click", "zoom_click"})
_LEADING_ARTICLE_RE = re.compile(r"^(?:the|a|an|this|that)\s+", re.IGNORECASE)


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _decode_png_stdlib(raw_png: bytes) -> tuple[np.ndarray, int, int] | None:
    if not raw_png or len(raw_png) < 33 or not raw_png.startswith(_PNG_SIGNATURE):
        return None
    pos = 8
    width = 0
    height = 0
    bit_depth = 0
    color_type = -1
    interlace = 0
    idat_chunks: list[bytes] = []
    saw_ihdr = False
    saw_iend = False
    total = len(raw_png)
    while pos + 8 <= total:
        length = struct.unpack_from(">I", raw_png, pos)[0]
        ctype = raw_png[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + length
        crc_end = data_end + 4
        if crc_end > total:
            return None
        if ctype == b"IHDR":
            if length != 13:
                return None
            width, height, bit_depth, color_type, compression, filter_method, interlace = struct.unpack_from(
                ">IIBBBBB", raw_png, data_start
            )
            if width <= 0 or height <= 0 or compression != 0 or filter_method != 0 or interlace != 0:
                return None
            if bit_depth != 8 or color_type not in (0, 2, 4, 6):
                return None
            if width * height > _MAX_PNG_PIXELS:
                return None
            saw_ihdr = True
        elif ctype == b"IDAT":
            idat_chunks.append(raw_png[data_start:data_end])
        elif ctype == b"IEND":
            saw_iend = True
            break
        pos = crc_end
    if not saw_ihdr or not saw_iend or not idat_chunks:
        return None
    if width * height > _MAX_PNG_PIXELS:
        return None
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    stride = width * channels
    expected = height * (1 + stride)
    if expected <= 0 or expected > _MAX_PNG_DECOMPRESSED_BYTES:
        return None
    try:
        decomp = zlib.decompressobj()
        raw = decomp.decompress(b"".join(idat_chunks), expected)
    except zlib.error:
        return None
    if len(raw) < expected:
        return None

    out = bytearray(height * stride)
    in_pos = 0
    out_pos = 0
    bpp = channels

    for y in range(height):
        ftype = raw[in_pos]
        in_pos += 1
        row_end = in_pos + stride
        if ftype == 0:
            out[out_pos : out_pos + stride] = raw[in_pos:row_end]
        elif ftype == 1:  # Sub
            prev_row = out_pos
            for i in range(stride):
                a = out[prev_row + i - bpp] if i >= bpp else 0
                out[prev_row + i] = (raw[in_pos + i] + a) & 0xFF
        elif ftype == 2:  # Up
            if y == 0:
                out[out_pos : out_pos + stride] = raw[in_pos:row_end]
            else:
                up_base = out_pos - stride
                for i in range(stride):
                    out[out_pos + i] = (raw[in_pos + i] + out[up_base + i]) & 0xFF
        elif ftype == 3:  # Average
            up_base = out_pos - stride
            for i in range(stride):
                a = out[out_pos + i - bpp] if i >= bpp else 0
                b = out[up_base + i] if y > 0 else 0
                out[out_pos + i] = (raw[in_pos + i] + ((a + b) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            up_base = out_pos - stride
            for i in range(stride):
                a = out[out_pos + i - bpp] if i >= bpp else 0
                b = out[up_base + i] if y > 0 else 0
                c = out[up_base + i - bpp] if (y > 0 and i >= bpp) else 0
                out[out_pos + i] = (raw[in_pos + i] + _paeth_predictor(a, b, c)) & 0xFF
        else:
            return None
        in_pos = row_end
        out_pos += stride

    arr = np.frombuffer(out, dtype=np.uint8).reshape(height, width, channels)
    if color_type == 0:
        rgb = np.repeat(arr, 3, axis=2)
    elif color_type == 4:
        rgb = np.repeat(arr[:, :, :1], 3, axis=2)
    elif color_type == 6:
        rgb = arr[:, :, :3].copy()
    else:
        rgb = arr.copy()
    return np.ascontiguousarray(rgb, dtype=np.uint8), int(width), int(height)


def _decode_jpeg_sips(data: bytes) -> tuple[np.ndarray, int, int] | None:
    """Decode JPEG bytes on macOS via `/usr/bin/sips` -> temp PNG -> stdlib PNG decoder."""
    if sys.platform != "darwin":
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="flow-noca-jpg-") as tmpdir:
            src = Path(tmpdir) / "in.jpg"
            dst = Path(tmpdir) / "out.png"
            src.write_bytes(data)
            proc = subprocess.run(
                ["/usr/bin/sips", "-s", "format", "png", str(src), "--out", str(dst)],
                capture_output=True,
                timeout=4.0,
                check=False,
            )
            if proc.returncode != 0 or not dst.is_file():
                return None
            return _decode_png_stdlib(dst.read_bytes())
    except Exception:
        return None


def decode_image_rgb(raw_bytes: bytes) -> tuple[np.ndarray, int, int] | None:
    """Decode PNG or JPEG bytes into `(rgb_uint8_hwc, width, height)`, or `None` on invalid input."""
    if not isinstance(raw_bytes, (bytes, bytearray, memoryview)):
        return None
    data = bytes(raw_bytes)
    is_png = data.startswith(_PNG_SIGNATURE)
    is_jpeg = data.startswith(_JPEG_SIGNATURE)
    if not (is_png or is_jpeg):
        return None
    if _PILImage is not None:
        try:
            import io

            with _PILImage.open(io.BytesIO(data)) as img:
                pw, ph = img.size
                if pw <= 0 or ph <= 0 or (pw * ph) > _MAX_PNG_PIXELS:
                    return None
                rgb_img = img.convert("RGB")
                arr = np.asarray(rgb_img, dtype=np.uint8)
                h, w = arr.shape[:2]
                return np.ascontiguousarray(arr), int(w), int(h)
        except Exception:
            pass
    if is_png:
        try:
            return _decode_png_stdlib(data)
        except Exception:
            return None
    return _decode_jpeg_sips(data)


def decode_png_rgb(raw_png: bytes) -> tuple[np.ndarray, int, int] | None:
    """Decode PNG bytes into `(rgb_uint8_hwc, width, height)`, or `None` on invalid input."""
    if not isinstance(raw_png, (bytes, bytearray, memoryview)):
        return None
    data = bytes(raw_png)
    if not data.startswith(_PNG_SIGNATURE):
        return None
    return decode_image_rgb(data)


def compute_luma_grid(rgb: np.ndarray, *, gw: int = 64, gh: int = 36) -> np.ndarray:
    """Compute a fast block-averaged `uint8` grayscale grid of shape `(gh, gw)`."""
    arr = np.asarray(rgb, dtype=np.float32)
    if arr.ndim == 2:
        luma = arr
    else:
        luma = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    h, w = luma.shape[:2]
    tw = max(1, int(gw))
    th = max(1, int(gh))
    if h == 0 or w == 0:
        return np.zeros((th, tw), dtype=np.uint8)

    if h >= th and w >= tw and (h % th == 0) and (w % tw == 0):
        grid = luma.reshape(th, h // th, tw, w // tw).mean(axis=(1, 3))
        return np.clip(np.rint(grid), 0, 255).astype(np.uint8)

    y_edges = np.linspace(0, h, th + 1)
    x_edges = np.linspace(0, w, tw + 1)
    out = np.empty((th, tw), dtype=np.float32)
    for r in range(th):
        y0 = int(y_edges[r])
        y1 = max(y0 + 1, min(h, int(round(y_edges[r + 1]))))
        row_band = luma[y0:y1]
        if row_band.shape[0] == 0:
            row_band = luma[min(h - 1, y0) : min(h, y0 + 1)]
        for c in range(tw):
            x0 = int(x_edges[c])
            x1 = max(x0 + 1, min(w, int(round(x_edges[c + 1]))))
            patch = row_band[:, x0:x1]
            if patch.size == 0:
                patch = row_band[:, min(w - 1, x0) : min(w, x0 + 1)]
            out[r, c] = float(patch.mean())
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def filter_caret_and_clock(diff_mask: np.ndarray, *, top_bar_frac: float = 0.03) -> np.ndarray:
    """Zero out top menu-bar clock strip and suppress isolated narrow caret components."""
    mask = np.asarray(diff_mask, dtype=bool).copy()
    if mask.ndim != 2 or mask.size == 0:
        return mask
    h, w = mask.shape
    if top_bar_frac > 0:
        top_rows = int(h * float(top_bar_frac))
        if top_rows > 0:
            mask[:top_rows, :] = False

    active = int(np.count_nonzero(mask))
    if active == 0 or active > 4000:
        return mask

    is_thumb = h <= 64 and w <= 96
    visited = np.zeros_like(mask, dtype=bool)
    ys, xs = np.nonzero(mask)
    for sy_raw, sx_raw in zip(ys.tolist(), xs.tolist()):
        if visited[sy_raw, sx_raw]:
            continue
        q: deque[tuple[int, int]] = deque([(sy_raw, sx_raw)])
        visited[sy_raw, sx_raw] = True
        comp: list[tuple[int, int]] = []
        min_x = max_x = sx_raw
        min_y = max_y = sy_raw
        while q:
            cy, cx = q.popleft()
            comp.append((cy, cx))
            if cx < min_x:
                min_x = cx
            elif cx > max_x:
                max_x = cx
            if cy < min_y:
                min_y = cy
            elif cy > max_y:
                max_y = cy
            for ny in range(max(0, cy - 1), min(h, cy + 2)):
                for nx in range(max(0, cx - 1), min(w, cx + 2)):
                    if mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        q.append((ny, nx))
        bw = max_x - min_x + 1
        bh = max_y - min_y + 1
        if (bw <= 4 and 8 <= bh <= 80) or (is_thumb and len(comp) == 1):
            for cy, cx in comp:
                mask[cy, cx] = False
    return mask


def patch_matches(
    before_rgb: np.ndarray,
    after_rgb: np.ndarray,
    cx: float,
    cy: float,
    *,
    patch_w: int = 96,
    patch_h: int = 96,
    pixel_threshold: int = 8,
    min_ratio: float = 0.015,
    min_pixels: int = 6,
) -> bool:
    """Return True if the clamped patch centered at `(cx, cy)` still matches across frames."""
    if before_rgb is None or after_rgb is None:
        return False
    a = np.asarray(before_rgb)
    b = np.asarray(after_rgb)
    if a.ndim != 3 or b.ndim != 3 or a.shape != b.shape or a.size == 0:
        return False
    h, w = a.shape[:2]
    hw = max(1, int(patch_w) // 2)
    hh = max(1, int(patch_h) // 2)
    icx = int(round(float(cx)))
    icy = int(round(float(cy)))
    left = max(0, icx - hw)
    right = min(w, icx + hw)
    top = max(0, icy - hh)
    bottom = min(h, icy + hh)
    if right <= left or bottom <= top:
        return False
    pa = a[top:bottom, left:right].astype(np.int16)
    pb = b[top:bottom, left:right].astype(np.int16)
    diff_mask = np.max(np.abs(pa - pb), axis=2) > int(pixel_threshold)
    filtered = filter_caret_and_clock(diff_mask, top_bar_frac=0.0)
    changed_pixels = int(np.count_nonzero(filtered))
    ratio = changed_pixels / float(filtered.size)
    if changed_pixels >= int(min_pixels) and ratio >= float(min_ratio):
        return False
    return True


def _window_identity_changed(before_win: dict | None, after_win: dict | None) -> bool:
    if not isinstance(before_win, dict) or not isinstance(after_win, dict):
        return False
    keys = ("root_id", "window_id", "app_name", "bundle_id", "title", "bounds")
    saw_any = False
    for k in keys:
        if k in before_win or k in after_win:
            saw_any = True
            if before_win.get(k) != after_win.get(k):
                return True
    return False if not saw_any else False


def verify_roi_change(
    before_rgb: np.ndarray | None,
    after_rgb: np.ndarray | None,
    roi: tuple[int, int, int, int] | None,
    *,
    before_win: dict | None = None,
    after_win: dict | None = None,
) -> dict:
    """Verify whether an action produced a meaningful OS window or ROI pixel change."""
    if _window_identity_changed(before_win, after_win):
        return {"verdict": "confirmed", "reason": "window_changed", "ratio": 1.0}
    if before_rgb is None or after_rgb is None:
        return {"verdict": "uncertain", "reason": "missing_frames", "ratio": 0.0}
    a = np.asarray(before_rgb)
    b = np.asarray(after_rgb)
    if a.ndim != 3 or b.ndim != 3 or a.shape != b.shape or a.size == 0:
        return {"verdict": "uncertain", "reason": "shape_mismatch", "ratio": 0.0}
    h, w = a.shape[:2]
    if roi is None:
        left, top, right, bottom = 0, 0, w, h
    else:
        rl, rt, rr, rb = roi
        left = max(0, min(w, int(rl)))
        top = max(0, min(h, int(rt)))
        right = max(0, min(w, int(rr)))
        bottom = max(0, min(h, int(rb)))
    if right <= left or bottom <= top:
        return {"verdict": "uncertain", "reason": "empty_roi", "ratio": 0.0}

    pa = a[top:bottom, left:right].astype(np.int16)
    pb = b[top:bottom, left:right].astype(np.int16)
    diff_mask = np.max(np.abs(pa - pb), axis=2) > 8
    filtered = filter_caret_and_clock(diff_mask, top_bar_frac=0.0)
    top_bar_px = int(h * 0.03)
    if top < top_bar_px and top_bar_px > 0:
        mask_rows = min(filtered.shape[0], top_bar_px - top)
        if mask_rows > 0:
            filtered[:mask_rows, :] = False

    changed_pixels = int(np.count_nonzero(filtered))
    ratio = changed_pixels / float(filtered.size)
    if ratio >= 0.002 and changed_pixels >= 4:
        return {"verdict": "confirmed", "reason": "roi_changed", "ratio": round(ratio, 6)}
    return {"verdict": "unchanged", "reason": "no_visible_change", "ratio": round(ratio, 6)}


def verify_scroll_direction(
    before_rgb: np.ndarray,
    after_rgb: np.ndarray,
    cx: float,
    cy: float,
    direction: str,
) -> bool | None:
    """Lightweight strip-shift check around `(cx, cy)` for `up|down|left|right` scrolls."""
    dir_low = str(direction or "").strip().lower()
    if dir_low not in ("up", "down", "left", "right"):
        return None
    if before_rgb is None or after_rgb is None:
        return None
    a = np.asarray(before_rgb)
    b = np.asarray(after_rgb)
    if a.ndim != 3 or b.ndim != 3 or a.shape != b.shape or a.size == 0:
        return None
    h, w = a.shape[:2]
    half_w = min(w // 2, 120)
    half_h = min(h // 2, 120)
    icx = int(round(max(0.0, min(float(w - 1), float(cx)))))
    icy = int(round(max(0.0, min(float(h - 1), float(cy)))))
    left = max(0, icx - half_w)
    right = min(w, left + max(16, half_w * 2))
    left = max(0, right - max(16, half_w * 2))
    top = max(0, icy - half_h)
    bottom = min(h, top + max(16, half_h * 2))
    top = max(0, bottom - max(16, half_h * 2))
    if right - left < 12 or bottom - top < 12:
        return None

    ga = 0.299 * a[top:bottom, left:right, 0] + 0.587 * a[top:bottom, left:right, 1] + 0.114 * a[top:bottom, left:right, 2]
    gb = 0.299 * b[top:bottom, left:right, 0] + 0.587 * b[top:bottom, left:right, 1] + 0.114 * b[top:bottom, left:right, 2]
    ga = ga.astype(np.float32)
    gb = gb.astype(np.float32)

    zero_err = float(np.mean(np.abs(ga - gb)))
    if zero_err < 0.8:
        return False
    if float(np.std(ga)) < 1.0 or float(np.std(gb)) < 1.0:
        return None

    vertical = dir_low in ("up", "down")
    dim = ga.shape[0] if vertical else ga.shape[1]
    max_shift = min(64, max(4, dim // 3))
    step = 1 if max_shift <= 24 else 2

    best_d = 0
    best_err = zero_err
    shifts = list(range(-max_shift, max_shift + 1, step))
    for d in shifts:
        if d == 0:
            continue
        if vertical:
            if d > 0:
                # Positive d: content moved UP (scroll down): after[0:H-d] ~= before[d:H]
                err = float(np.mean(np.abs(gb[:-d, :] - ga[d:, :])))
            else:
                k = -d
                err = float(np.mean(np.abs(gb[k:, :] - ga[:-k, :])))
        else:
            if d > 0:
                # Positive d: content moved LEFT (scroll right): after[:, 0:W-d] ~= before[:, d:W]
                err = float(np.mean(np.abs(gb[:, :-d] - ga[:, d:])))
            else:
                k = -d
                err = float(np.mean(np.abs(gb[:, k:] - ga[:, :-k])))
        if err < best_err:
            best_err = err
            best_d = d

    if best_err >= 18.0 or best_err > 0.7 * zero_err:
        return None
    if best_d == 0:
        return False
    expected_sign = 1 if dir_low in ("down", "right") else -1
    if (best_d * expected_sign) > 0 and abs(best_d) >= 1:
        return True
    return False


class RollingNoChangeGuard:
    """Bounded rolling guard that catches repeated no-change actions across observations."""

    def __init__(self, *, max_history: int = 8, limit: int = 2) -> None:
        self._max_history = max(1, int(max_history))
        self._limit = max(1, int(limit))
        self._counts: OrderedDict[tuple[str, tuple[int, int] | None], int] = OrderedDict()

    @staticmethod
    def _make_key(sig: str, coord: tuple[float, float] | None) -> tuple[str, tuple[int, int] | None]:
        bucket: tuple[int, int] | None = None
        if coord is not None:
            bucket = (int(float(coord[0]) // 12), int(float(coord[1]) // 12))
        return (str(sig or "").strip(), bucket)

    def record(self, sig: str, coord: tuple[float, float] | None, verdict: str) -> bool:
        """Record verification verdict; return True when unchanged count reaches `limit`."""
        key = self._make_key(sig, coord)
        v = str(verdict or "").strip().lower()
        if v == "confirmed":
            self._counts.pop(key, None)
            return False
        if v != "unchanged":
            return False
        count = self._counts.get(key, 0) + 1
        self._counts[key] = count
        self._counts.move_to_end(key)
        while len(self._counts) > self._max_history:
            self._counts.popitem(last=False)
        return count >= self._limit

    def reset(self) -> None:
        self._counts.clear()


def check_ambiguous_voice_command(
    query: str,
    actions: list[dict],
    ax_controls: list[dict] | None = None,
) -> str | None:
    """Return a 1-sentence clarifying question for generic deictic clicks with no target ref/label."""
    q = str(query or "").strip()
    if not q or not actions:
        return None
    if not _DEICTIC_CMD_RE.match(q):
        return None
    pointer_actions: list[dict] = []
    for act in actions:
        if not isinstance(act, dict):
            continue
        name = str(act.get("action") or "").strip().lower()
        if name == "click_control" and str(act.get("ref") or "").strip():
            return None
        if name in _POINTER_ACTION_NAMES:
            pointer_actions.append(act)
    if not pointer_actions:
        return None
    for act in pointer_actions:
        raw_lbl = str(act.get("label") or "").strip().lower()
        stripped = _LEADING_ARTICLE_RE.sub("", raw_lbl).strip()
        if stripped not in _GENERIC_LABELS:
            return None
    return "Which item on screen would you like me to click?"


_LOOP_POINTER_VERBS = frozenset({
    "click", "double_click", "right_click", "drag", "scroll", "zoom_click", "click_control",
})


def _bucket_coord(val: object, size: int = 24) -> int:
    try:
        return int(float(val) // size)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def action_fingerprint(actions: list[dict]) -> str:
    """Build a normalized semantic fingerprint for loop and oscillation detection.

    Buckets pointer coordinates to 16-unit (~1.6%) cells, ignores transient `why`
    narration, and lowercases verbs/keys/labels/refs.
    """
    norm: list[dict] = []
    for act in actions or []:
        if not isinstance(act, dict):
            continue
        name = str(act.get("action") or "").strip().lower()
        if not name:
            continue
        item: dict = {"a": name}
        if name in ("click", "double_click", "right_click", "move_pointer", "zoom_click"):
            item["x"] = _bucket_coord(act.get("x"))
            item["y"] = _bucket_coord(act.get("y"))
            lbl = " ".join(str(act.get("label") or "").lower().split())
            if lbl:
                item["l"] = lbl
        elif name in ("drag", "copy_region"):
            item["x1"] = _bucket_coord(act.get("x1"))
            item["y1"] = _bucket_coord(act.get("y1"))
            item["x2"] = _bucket_coord(act.get("x2"))
            item["y2"] = _bucket_coord(act.get("y2"))
        elif name == "click_control":
            item["r"] = str(act.get("ref") or "").strip().lower()
            lbl = " ".join(str(act.get("label") or "").lower().split())
            if lbl:
                item["l"] = lbl
        elif name == "type_text":
            item["t"] = str(act.get("text") or "").strip()
        elif name == "select_text":
            item["t"] = str(act.get("text") or "").strip().lower()
            if act.get("ref"):
                item["r"] = str(act.get("ref") or "").strip().lower()
        elif name == "key_press":
            k = str(act.get("key") or "").strip().lower()
            item["k"] = k
            if k in ("up", "down", "left", "right") and norm and norm[-1].get("a") == "key_press" and norm[-1].get("k") == k:
                norm[-1]["run"] = True
                continue
            if k in ("up", "down", "left", "right"):
                item["run"] = True
        elif name == "hotkey":
            item["ks"] = sorted(str(k).strip().lower() for k in (act.get("keys") or []) if str(k).strip())
        elif name == "scroll":
            item["d"] = str(act.get("direction") or "down").strip().lower()
            item["x"] = _bucket_coord(act.get("x", 500.0), size=32)
            item["y"] = _bucket_coord(act.get("y", 500.0), size=32)
        elif name == "open_app":
            item["app"] = " ".join(str(act.get("app") or "").lower().split())
        elif name == "open_url":
            item["u"] = str(act.get("url") or "").strip().lower().rstrip("/")
        elif name == "inspect":
            item["x"] = _bucket_coord(act.get("x"), size=32)
            item["y"] = _bucket_coord(act.get("y"), size=32)
            item["w"] = _bucket_coord(act.get("w"), size=32)
            item["h"] = _bucket_coord(act.get("h"), size=32)
        norm.append(item)
    if not norm:
        return ""
    import json as _json
    return _json.dumps(norm, sort_keys=True, separators=(",", ":"))


def _strip_url_sensitive(raw_url: str) -> str:
    """Strip userinfo, query string, and fragment from a URL without importing urllib."""
    raw = str(raw_url or "").strip()
    m = _URL_PARTS_RE.match(raw)
    if not m:
        return raw.split("?", 1)[0].split("#", 1)[0].lower().rstrip("/")
    scheme, host, path = m.group(1).lower(), m.group(2).lower(), m.group(3)
    return f"{scheme}{host}{path}".rstrip("/")


class ActionLoopGuard:
    """Verdict-independent loop, oscillation, reopen-cooldown, and still-pointer guard."""

    def __init__(
        self,
        *,
        repeat_warn: int = 2,
        repeat_stop: int = 3,
        still_limit: int = 3,
        reopen_cooldown_sec: float = 30.0,
        clock_fn=None,
    ) -> None:
        self._repeat_warn = max(2, int(repeat_warn))
        self._repeat_stop = max(self._repeat_warn + 1, int(repeat_stop))
        self._still_limit = max(2, int(still_limit))
        self._reopen_cooldown_sec = max(1.0, float(reopen_cooldown_sec))
        self._clock = clock_fn if callable(clock_fn) else time.monotonic
        self._history: deque[str] = deque(maxlen=12)
        self._reopen_times: dict[str, tuple[float, int]] = {}
        self._still_pointer_streak = 0
        self._warned_fps: set[str] = set()

    def reset(self) -> None:
        self._history.clear()
        self._reopen_times.clear()
        self._still_pointer_streak = 0
        self._warned_fps.clear()

    def check_before_execute(self, actions: list[dict]) -> tuple[str, str]:
        """Inspect upcoming actions BEFORE execution.

        Returns `(decision, reason)` where decision is `"ok"`, `"warn"`, or `"stop"`.
        `"warn"` means inject a strategy-switch warning and do not execute blindly;
        `"stop"` means abort the loop cleanly.
        """
        fp = action_fingerprint(actions)
        if not fp:
            return "ok", ""
        now = float(self._clock())

        # 1. Same-URL / same-app reopen cooldown (30s default)
        for act in actions or []:
            if not isinstance(act, dict):
                continue
            name = str(act.get("action") or "").strip().lower()
            reopen_key = ""
            if name == "open_url" and act.get("url"):
                reopen_key = f"url:{_strip_url_sensitive(str(act['url']))}"
            elif name == "open_app" and act.get("app"):
                reopen_key = f"app:{' '.join(str(act['app']).lower().split())}"
            if reopen_key:
                prev = self._reopen_times.get(reopen_key)
                if prev is not None and (now - prev[0]) <= self._reopen_cooldown_sec:
                    count = prev[1] + 1
                    self._reopen_times[reopen_key] = (now, count)
                    if count >= self._repeat_stop:
                        return "stop", f"reopen_cooldown:{reopen_key}"
                    return "warn", f"reopen_cooldown:{reopen_key}"

        # 2. Consecutive normalized repeat (independent of luma verdict!)
        streak = 1
        for prev_fp in reversed(self._history):
            if prev_fp == fp:
                streak += 1
            else:
                break
        if streak >= self._repeat_stop:
            return "stop", "consecutive_repeat"
        if streak >= self._repeat_warn:
            return "warn", "consecutive_repeat"

        # 3. A -> B -> A -> B oscillation detection
        hist = list(self._history)
        if len(hist) >= 3 and hist[-1] != fp and hist[-2] == fp and hist[-3] == hist[-1]:
            return "stop", "oscillation_abab"
        if len(hist) >= 2 and hist[-1] != fp and hist[-2] == fp:
            osc_key = f"osc:{fp}:{hist[-1]}"
            if osc_key in self._warned_fps:
                return "stop", "oscillation_aba"
            self._warned_fps.add(osc_key)
            return "warn", "oscillation_aba"

        return "ok", ""

    def record_executed(self, actions: list[dict], *, verdict: str = "") -> str:
        """Record an executed action batch and its verification verdict.

        Returns `"stop"` when `still_pointer_streak` hits `still_limit`, else `"ok"`.
        """
        fp = action_fingerprint(actions)
        if fp:
            self._history.append(fp)
        now = float(self._clock())
        for act in actions or []:
            if not isinstance(act, dict):
                continue
            name = str(act.get("action") or "").strip().lower()
            if name == "open_url" and act.get("url"):
                reopen_key = f"url:{_strip_url_sensitive(str(act['url']))}"
                prev = self._reopen_times.get(reopen_key)
                if prev is None or (now - prev[0]) > self._reopen_cooldown_sec:
                    self._reopen_times[reopen_key] = (now, 1)
            elif name == "open_app" and act.get("app"):
                reopen_key = f"app:{' '.join(str(act['app']).lower().split())}"
                prev = self._reopen_times.get(reopen_key)
                if prev is None or (now - prev[0]) > self._reopen_cooldown_sec:
                    self._reopen_times[reopen_key] = (now, 1)

        has_pointer = any(
            isinstance(a, dict) and str(a.get("action") or "").strip().lower() in _LOOP_POINTER_VERBS
            for a in (actions or [])
        )
        v = str(verdict or "").strip().lower()
        if v == "confirmed":
            self._still_pointer_streak = 0
        elif has_pointer and v == "unchanged":
            self._still_pointer_streak += 1
            if self._still_pointer_streak >= self._still_limit:
                return "stop"
        elif not has_pointer:
            self._still_pointer_streak = 0
        return "ok"

    def record_warned(self, actions: list[dict]) -> None:
        """Record a warned fingerprint so the next identical emission escalates to `stop`."""
        fp = action_fingerprint(actions)
        if fp:
            self._history.append(fp)


def _rects_intersect(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    """Return True when two `(x, y, w, h)` rectangles overlap with positive area."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    if not all(math.isfinite(v) for v in (ax, ay, aw, ah, bx, by, bw, bh)):
        return False
    if aw <= 0.0 or ah <= 0.0 or bw <= 0.0 or bh <= 0.0:
        return False
    return ax < (bx + bw) and (ax + aw) > bx and ay < (by + bh) and (ay + ah) > by


def verify_frame_gate(
    frame_gate: dict | None,
    roi_norm: tuple[float, float, float, float] | None,
    *,
    before_win: dict | None = None,
    after_win: dict | None = None,
    ax_changed: bool = False,
) -> dict:
    """Verify action outcome using FrameGate changed rects, OS window identity, and AX delta."""
    if _window_identity_changed(before_win, after_win):
        return {"verdict": "confirmed", "reason": "window_changed", "changed_area_ratio": 1.0}
    if ax_changed:
        return {"verdict": "confirmed", "reason": "ax_changed", "changed_area_ratio": 0.0}
    if not isinstance(frame_gate, dict) or frame_gate.get("has_baseline") is False:
        return {"verdict": "uncertain", "reason": "missing_frame_gate", "changed_area_ratio": 0.0}
    try:
        ratio = float(frame_gate.get("changed_area_ratio") or 0.0)
    except (TypeError, ValueError):
        ratio = 0.0
    if not math.isfinite(ratio) or ratio < 0.0:
        ratio = 0.0
    if bool(frame_gate.get("caret_only")):
        return {"verdict": "unchanged", "reason": "caret_flicker_only", "changed_area_ratio": round(ratio, 6)}
    rects_raw = frame_gate.get("changed_rects") or []
    rects: list[tuple[float, float, float, float]] = []
    if isinstance(rects_raw, list):
        for r in rects_raw:
            if isinstance(r, (list, tuple)) and len(r) == 4:
                try:
                    rx, ry, rw, rh = float(r[0]), float(r[1]), float(r[2]), float(r[3])
                    if all(math.isfinite(v) for v in (rx, ry, rw, rh)) and rw > 0.0 and rh > 0.0:
                        rects.append((rx, ry, rw, rh))
                except (TypeError, ValueError):
                    pass
    if roi_norm is not None and rects:
        for r in rects:
            if _rects_intersect(r, roi_norm) and (r[2] * r[3]) >= 12.0:
                return {"verdict": "confirmed", "reason": "roi_changed", "changed_area_ratio": round(ratio, 6)}
    if ratio >= 0.002:
        return {"verdict": "confirmed", "reason": "screen_changed", "changed_area_ratio": round(ratio, 6)}
    return {"verdict": "unchanged", "reason": "no_visible_change", "changed_area_ratio": round(ratio, 6)}
