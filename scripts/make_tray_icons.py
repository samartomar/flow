"""Export the runtime-generated Windows waveform health icons for verification."""

from __future__ import annotations

import argparse
from pathlib import Path

from flow import tray_icons

try:
    from . import make_icon
except ImportError:
    import make_icon

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "flow" / "assets" / "tray"


def wanted():
    return {ASSETS / f"tray-{theme}-{health}.ico": tray_icons.ico(health, theme)
            for theme in tray_icons.THEMES for health in tray_icons.HEALTH}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, default=ASSETS,
                        help="directory for exported ICO files")
    args = parser.parse_args(argv)
    files = wanted() if args.output == ASSETS else {
        args.output / path.name: data for path, data in wanted().items()}
    if args.check:
        stale = [path for path, data in files.items() if not make_icon.same(path, data)]
        for path in stale:
            print(f"out of date: {path}")
        return bool(stale)
    args.output.mkdir(parents=True, exist_ok=True)
    for path, data in files.items():
        path.write_bytes(data)
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
