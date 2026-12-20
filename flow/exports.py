"""User-requested exports to Downloads."""
import os
from pathlib import Path


def _validate_component(value, *, allow_empty=False):
    if not isinstance(value, str):
        raise ValueError("Invalid export filename.")
    if not value and not allow_empty:
        raise ValueError("Invalid export filename.")
    if "\0" in value or "/" in value or "\\" in value or ".." in value:
        raise ValueError("Invalid export filename.")
    if value in (".", ".."):
        raise ValueError("Invalid export filename.")


def save_download(stem, suffix, data):
    _validate_component(stem)
    _validate_component(suffix, allow_empty=True)
    folder = Path.home() / "Downloads"
    folder.mkdir(parents=True, exist_ok=True)
    folder_resolved = folder.resolve()
    for index in range(1000):
        path = folder / (stem + (f"-{index}" if index else "") + suffix)
        if path.resolve().parent != folder_resolved:
            raise ValueError("Invalid export path.")
        try:
            with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as out:
                try:
                    out.write(data)
                except BaseException:
                    out.close()
                    path.unlink(missing_ok=True)
                    raise
            return path.name
        except FileExistsError:
            continue
    raise FileExistsError("Could not find an unused filename in Downloads.")
