"""Copy the installed wheels' legal notices beside the Windows executable."""
from importlib.metadata import distributions
from pathlib import Path
from shutil import copyfile
import sys


def _safe_dist_name(name: str | None) -> str:
    if (not name or "\x00" in name or "/" in name or "\\" in name
            or name in (".", "..") or Path(name).name != name):
        raise ValueError(f"Unsafe distribution name: {name!r}")
    return name


def _is_notice_file(item: Path) -> bool:
    filename = item.name.upper()
    if any(filename.startswith(prefix) for prefix in
           ("LICENSE", "LICENCE", "COPYING", "NOTICE", "THIRDPARTYNOTICES")):
        return True
    return item.parts[:2] == ("_sounddevice_data", "portaudio-binaries") and filename == "README.MD"


def _has_symlink_component(dist, item: Path) -> bool:
    root = Path(dist.locate_file(""))
    current = root
    for part in item.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def bundle(destination):
    destination = Path(destination)
    packaging = Path(__file__).resolve().parent
    for name in ("THIRD-PARTY-NOTICES.md", "THIRD-PARTY-SOURCES.md"):
        copyfile(packaging / name, destination / name)
    copyfile(packaging.parent / "LICENSE", destination / "LICENSE")
    for path in destination.rglob("*"):
        if path.name.lower().replace("-", "_").startswith(("faster_whisper", "ctranslate2")):
            raise RuntimeError(f"Retired recognizer in bundle: {path}")
    licenses_root = (destination / "licenses")
    if licenses_root.is_symlink():
        raise RuntimeError(f"Refusing symlinked licenses directory: {licenses_root}")
    licenses_root.mkdir(parents=True, exist_ok=True)
    licenses_resolved = licenses_root.resolve()
    found = set()
    for dist in distributions():
        name = _safe_dist_name(dist.metadata["Name"])
        dist_root = (licenses_resolved / name)
        for item in dist.files or ():
            if not _is_notice_file(item):
                continue
            if ".." in item.parts or item.is_absolute() or _has_symlink_component(dist, item):
                continue
            source = Path(dist.locate_file(item))
            if source.is_symlink() or not source.is_file():
                continue
            target = destination / "licenses" / name / item
            target_resolved = target.resolve()
            if not target_resolved.is_relative_to(dist_root):
                raise RuntimeError(f"Notice target escaped distribution directory: {target}")
            if target.is_symlink():
                raise RuntimeError(f"Refusing symlink target: {target}")
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(source, target)
            found.add(name.lower().replace("_", "-"))
    missing = {
        "piper-tts", "edge-tts", "av", "onnx-asr", "onnxruntime",
        "sounddevice", "numpy",
    } - found
    if missing:
        raise RuntimeError(f"Missing bundled license texts for {sorted(missing)}")


if __name__ == "__main__":
    bundle(Path(sys.argv[1]))
