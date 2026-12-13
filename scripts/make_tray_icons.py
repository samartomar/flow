"""Export Flow's Windows waveform health icons at native notification-area sizes."""

from __future__ import annotations

import argparse
import struct
from pathlib import Path

import numpy as np

try:
    from . import make_icon
except ImportError:
    import make_icon

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "flow" / "assets" / "tray"
SIZES = (16, 20, 24, 32, 40, 48, 64)
HEALTH = ("ready", "listening", "working", "needs_you", "stopped")
THEMES = ("light", "dark")
INK = {"light": "#1B1B1B", "dark": "#F3F3F3"}
TASKBAR = {"light": "#F3F3F3", "dark": "#202020"}
BADGES = {"listening": "#107C10", "working": "#005FB8",
          "needs_you": "#C25E00", "stopped": "#C42B1C"}


def _blank(size: int):
    return np.zeros((size, size, 3)), np.zeros((size, size))


def _paint(rgb, alpha, coverage, colour: str):
    rgb[:] = make_icon._rgb(colour) * coverage[..., None] + rgb * (1 - coverage[..., None])
    alpha[:] = coverage + alpha * (1 - coverage)


def _circle(size: int, x: float, y: float, radius: float):
    n = make_icon.SUPERSAMPLE
    ticks = (np.arange(size * n) + 0.5) / n
    px, py = np.meshgrid(ticks, ticks)
    hit = np.hypot(px - x, py - y) <= radius
    return hit.reshape(size, n, size, n).mean(axis=(1, 3))


def _line(size: int, start, end, width: float):
    n = make_icon.SUPERSAMPLE
    ticks = (np.arange(size * n) + 0.5) / n
    px, py = np.meshgrid(ticks, ticks)
    ax, ay = start
    bx, by = end
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = np.clip(((px - ax) * dx + (py - ay) * dy) / length2, 0, 1)
    hit = np.hypot(px - (ax + t * dx), py - (ay + t * dy)) <= width / 2
    return hit.reshape(size, n, size, n).mean(axis=(1, 3))


def _arc(size: int, x: float, y: float, radius: float, width: float):
    n = make_icon.SUPERSAMPLE
    ticks = (np.arange(size * n) + 0.5) / n
    px, py = np.meshgrid(ticks, ticks)
    dx, dy = px - x, py - y
    angle = np.degrees(np.arctan2(dy, dx)) % 360
    ring = np.abs(np.hypot(dx, dy) - radius) <= width / 2
    hit = ring & ((angle >= 35) | (angle <= 285))
    return hit.reshape(size, n, size, n).mean(axis=(1, 3))


def render(size: int, health: str, theme: str) -> np.ndarray:
    rgb, alpha = _blank(size)
    widths = (0.24, 0.52, 0.82, 0.52, 0.24)
    for index, height in enumerate(widths):
        w = max(1.25, round(size * 0.075 * 2) / 2)
        h = max(3.0, round(size * height))
        x = round((2 + index * 3) * size / 16)
        y = round((size * 0.46 - h / 2) * 2) / 2
        _paint(rgb, alpha, make_icon._coverage(size, 1, x, y, w, h, w / 2), INK[theme])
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
    straight = np.where(alpha[..., None] > 0, rgb / np.maximum(alpha[..., None], 1e-9), 0)
    return np.clip(np.round(np.dstack([straight, alpha]) * 255), 0, 255).astype(np.uint8)


def ico(health: str, theme: str) -> bytes:
    images = [(size, make_icon.dib(render(size, health, theme))) for size in SIZES]
    out = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    for size, data in images:
        out += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return out + b"".join(data for _, data in images)


def wanted():
    return {ASSETS / f"tray-{theme}-{health}.ico": ico(health, theme)
            for theme in THEMES for health in HEALTH}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    files = wanted()
    if args.check:
        stale = [path for path, data in files.items() if not make_icon.same(path, data)]
        for path in stale:
            print(f"out of date: {path.relative_to(ROOT)}")
        return bool(stale)
    ASSETS.mkdir(parents=True, exist_ok=True)
    for path, data in files.items():
        path.write_bytes(data)
        print(f"wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
