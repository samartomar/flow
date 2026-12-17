"""User-requested exports to Downloads."""
import os
from pathlib import Path


def save_download(stem, suffix, data):
    folder = Path.home() / "Downloads"
    for index in range(1000):
        path = folder / (stem + (f"-{index}" if index else "") + suffix)
        try:
            with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as out:
                out.write(data)
            return path.name
        except FileExistsError:
            continue
    raise FileExistsError("Could not find an unused filename in Downloads.")
