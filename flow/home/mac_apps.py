"""Mac app labels for Refine and the executable names Flow sees at capture."""
from pathlib import Path
import plistlib
from xml.parsers.expat import ExpatError


def applications():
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
