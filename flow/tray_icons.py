"""Draw Flow's Windows notification-area health icons in memory."""

from __future__ import annotations

import struct
from functools import lru_cache

import numpy as np

SIZES = (16, 20, 24, 32, 48)
HEALTH = ("ready", "listening", "working", "needs_you", "stopped")
THEMES = ("light", "dark")
INK = {"light": "#1B1B1B", "dark": "#F3F3F3"}
TASKBAR = {"light": "#F3F3F3", "dark": "#202020"}
BADGES = {"listening": "#107C10", "working": "#005FB8",
          "needs_you": "#C25E00", "stopped": "#C42B1C"}
SUPERSAMPLE = 8


def _rgb(colour: str) -> np.ndarray:
    return np.array([int(colour[i:i + 2], 16) for i in (1, 3, 5)],
                    dtype=np.float64) / 255


def _coverage(size: int, x, y, w, h, r) -> np.ndarray:
    n = SUPERSAMPLE
    ticks = (np.arange(size * n) + 0.5) / n
    px, py = np.meshgrid(ticks, ticks)
    cx, cy = x + w / 2, y + h / 2
    bx, by = w / 2, h / 2
    qx = np.abs(px - cx) - (bx - r)
    qy = np.abs(py - cy) - (by - r)
    outside = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
    inside = np.minimum(np.maximum(qx, qy), 0)
    hit = (outside + inside - r) <= 0
    return hit.reshape(size, n, size, n).mean(axis=(1, 3))


def _paint(rgb, alpha, coverage, colour: str) -> None:
    rgb[:] = _rgb(colour) * coverage[..., None] + rgb * (1 - coverage[..., None])
    alpha[:] = coverage + alpha * (1 - coverage)


def _circle(size: int, x: float, y: float, radius: float) -> np.ndarray:
    n = SUPERSAMPLE
    ticks = (np.arange(size * n) + 0.5) / n
    px, py = np.meshgrid(ticks, ticks)
    hit = np.hypot(px - x, py - y) <= radius
    return hit.reshape(size, n, size, n).mean(axis=(1, 3))


def _line(size: int, start, end, width: float) -> np.ndarray:
    n = SUPERSAMPLE
    ticks = (np.arange(size * n) + 0.5) / n
    px, py = np.meshgrid(ticks, ticks)
    ax, ay = start
    bx, by = end
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = np.clip(((px - ax) * dx + (py - ay) * dy) / length2, 0, 1)
    hit = np.hypot(px - (ax + t * dx), py - (ay + t * dy)) <= width / 2
    return hit.reshape(size, n, size, n).mean(axis=(1, 3))


def _arc(size: int, x: float, y: float, radius: float, width: float) -> np.ndarray:
    n = SUPERSAMPLE
    ticks = (np.arange(size * n) + 0.5) / n
    px, py = np.meshgrid(ticks, ticks)
    dx, dy = px - x, py - y
    angle = np.degrees(np.arctan2(dy, dx)) % 360
    ring = np.abs(np.hypot(dx, dy) - radius) <= width / 2
    hit = ring & ((angle >= 35) | (angle <= 285))
    return hit.reshape(size, n, size, n).mean(axis=(1, 3))


def render(size: int, health: str, theme: str) -> np.ndarray:
    """Return straight-alpha RGBA pixels, rows top to bottom."""
    rgb = np.zeros((size, size, 3))
    alpha = np.zeros((size, size))
    for index, height in enumerate((0.24, 0.52, 0.82, 0.52, 0.24)):
        w = max(1.25, round(size * 0.075 * 2) / 2)
        h = max(3.0, round(size * height))
        x = round((2 + index * 3) * size / 16)
        y = round((size * 0.46 - h / 2) * 2) / 2
        _paint(rgb, alpha, _coverage(size, x, y, w, h, w / 2), INK[theme])
    if health != "ready":
        radius = max(3.5, round(size * 0.21))
        x, y = size - radius - 1, size - radius - 1
        _paint(rgb, alpha, _circle(size, x, y, radius + 1), TASKBAR[theme])
        _paint(rgb, alpha, _circle(size, x, y, radius), BADGES[health])
        white = "#FFFFFF"
        unit = max(1.0, size / 16)
        if health == "working":
            _paint(rgb, alpha, _arc(size, x, y, radius * 0.48, unit), white)
            _paint(rgb, alpha, _line(size, (x + radius * 0.1, y - radius * 0.62),
                                     (x + radius * 0.65, y - radius * 0.62), unit), white)
            _paint(rgb, alpha, _line(size, (x + radius * 0.65, y - radius * 0.62),
                                     (x + radius * 0.48, y - radius * 0.15), unit), white)
        elif health == "needs_you":
            _paint(rgb, alpha, _line(size, (x, y - radius * 0.52),
                                     (x, y + radius * 0.16), unit), white)
            _paint(rgb, alpha, _circle(size, x, y + radius * 0.52, unit * 0.6), white)
        elif health == "stopped":
            d = radius * 0.42
            _paint(rgb, alpha, _line(size, (x - d, y - d), (x + d, y + d), unit), white)
            _paint(rgb, alpha, _line(size, (x + d, y - d), (x - d, y + d), unit), white)
    straight = np.where(alpha[..., None] > 0,
                        rgb / np.maximum(alpha[..., None], 1e-9), 0)
    return np.clip(np.round(np.dstack([straight, alpha]) * 255), 0, 255).astype(np.uint8)


def _dib(pixels: np.ndarray) -> bytes:
    h, w, _ = pixels.shape
    header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    bgra = pixels[::-1][..., [2, 1, 0, 3]].tobytes()
    mask_row = ((w + 31) // 32) * 4
    return header + bgra + bytes(mask_row * h)


@lru_cache(maxsize=None)
def ico(health: str, theme: str) -> bytes:
    """Return the five native-size DIB frames as one ICO container."""
    images = [(size, _dib(render(size, health, theme))) for size in SIZES]
    out = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    for size, data in images:
        out += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return out + b"".join(data for _, data in images)


def icon_resource(health: str, theme: str, side: int) -> bytes:
    """Return the closest native DIB frame for CreateIconFromResourceEx."""
    selected = min(SIZES, key=lambda size: (abs(size - side), size))
    data = ico(health, theme)
    for index in range(len(SIZES)):
        directory = struct.unpack_from("<BBBBHHII", data, 6 + 16 * index)
        length, offset = directory[-2:]
        if directory[0] == selected:
            return data[offset:offset + length]
    raise ValueError(f"missing {selected}px tray icon")
