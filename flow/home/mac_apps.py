"""Mac app labels for Refine and the executable names Flow sees at capture."""
from pathlib import Path
import plistlib
import threading
import time
from xml.parsers.expat import ExpatError

_CACHE_TTL_SEC = 45.0
_CACHE_LOCK = threading.Lock()
_CACHE: tuple[float, str, dict[str, str]] | None = None


def applications():
    global _CACHE
    home_key = str(Path.home())
    now = time.monotonic()
    with _CACHE_LOCK:
        if _CACHE is not None and _CACHE[1] == home_key and now - _CACHE[0] < _CACHE_TTL_SEC:
            return dict(_CACHE[2])
    names = {}
    for root in (Path.home() / "Applications", Path("/Applications"), Path("/System/Applications")):
        for folder in (root, root / "Utilities"):
            for bundle in folder.glob("*.app"):
                try:
                    with (bundle / "Contents/Info.plist").open("rb") as f:
                        exe = plistlib.load(f).get("CFBundleExecutable")
                except (OSError, ValueError, ExpatError, AttributeError, plistlib.InvalidFileException):
                    continue
                if isinstance(exe, str) and exe and "/" not in exe:
                    names.setdefault(bundle.stem, exe)
    with _CACHE_LOCK:
        _CACHE = (time.monotonic(), home_key, dict(names))
    return names


def suggestions():
    """One choice per process, preferring the main app over a helper."""
    labels = {}
    for name, exe in applications().items():
        key = exe.lower()
        if key not in labels or name.lower() == key:
            labels[key] = name
    return {name: key for key, name in labels.items()}


def executable(name):
    """Accept a bundle name, a display name, or the process name itself."""
    label = name.removesuffix(".app").strip()
    return next((exe.lower() for display, exe in applications().items()
                 if display.lower() == label), label)
