"""Optional Mac Live assets. Only an explicit Settings action can install a pack.

The checked-in manifest pins the HF revision, byte count and SHA-256 of each
file. Small files were checked against the revision's Git blob IDs first.
Only the text thinker is needed for reflection, not Amphion's encoder/talker.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
from dataclasses import dataclass, field

from . import fs_safe, parakeet

_MANIFEST = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
_COPY = {
    "qwen": ("Qwen voices", "Adds four local voices for Live replies."),
    "amphion": ("AmphionLive 1.7B", "Suggests a short reflection question locally while "
                "you think aloud. Never sends work."),
}
_MARKER = ".flow-live.json"


@dataclass
class _Job:
    cancel: threading.Event = field(default_factory=threading.Event)
    progress: int = 0
    error: str = ""


_lock = threading.RLock()
_jobs: dict[str, _Job] = {}


def _root() -> Path:
    return Path.home() / ".flow/models/live"


def _target(key: str) -> Path:
    if not isinstance(key, str) or key not in _MANIFEST:
        raise ValueError("Unknown Live model.")
    return _root() / key


def _size(key: str) -> int:
    return sum(size for size, _ in _MANIFEST[key]["files"].values())


def _linked(path: Path) -> bool:
    return fs_safe.is_link(path)


_SMALL_ASSET_MAX_BYTES = 10 * 1024 * 1024


def _stamp(folder: Path, key: str) -> dict:
    # Cheap status check on each Settings refresh. Never hash a GB on the UI thread.
    manifest = _MANIFEST[key]
    files = {}
    for name, (size, _) in manifest["files"].items():
        path = folder / name
        if _linked(path) or _linked(path.parent) or not path.is_file():
            raise ValueError("Missing Live model file.")
        stat = path.stat()
        if stat.st_size != size:
            raise ValueError("Incomplete Live model file.")
        files[name] = stat.st_mtime_ns
    return {"pack": key, "revision": manifest["revision"], "times": files}


def _receipt(folder: Path, key: str) -> dict:
    marker = folder / _MARKER
    if _linked(folder) or _linked(folder.parent) or _linked(marker):
        return {}
    try:
        value = json.loads(marker.read_text(encoding="utf-8"))
        if isinstance(value, dict) and value.get("pack") == key:
            return value
    except (OSError, ValueError):
        pass
    return {}


def _validate_tree(folder: Path, key: str) -> None:
    expected = set(_MANIFEST[key]["files"]) | {_MARKER}
    directories = {
        p.as_posix()
        for name in expected
        for p in Path(name).parents
        if p.as_posix() != "."
    }
    for path in folder.rglob("*"):
        allowed = directories if path.is_dir() else expected
        if _linked(path) or path.relative_to(folder).as_posix() not in allowed:
            raise ValueError("Unexpected files in this Live pack. Nothing was removed.")


def _verify_small_hashes(folder: Path, key: str) -> None:
    for name, (size, digest) in _MANIFEST[key]["files"].items():
        if size <= _SMALL_ASSET_MAX_BYTES:
            data = fs_safe.open_read_nofollow(folder / name, max_bytes=_SMALL_ASSET_MAX_BYTES)
            if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), str(digest).lower()):
                raise ValueError("Corrupt Live model metadata.")


def _assets(pack_id: str) -> Path | None:
    folder = _target(pack_id)
    receipt = _receipt(folder, pack_id)
    try:
        if receipt and receipt == _stamp(folder, pack_id):
            _validate_tree(folder, pack_id)
            _verify_small_hashes(folder, pack_id)
            return folder
    except (ValueError, OSError):
        pass
    return None


def pack_path(pack_id: str) -> Path | None:
    """Root of a usable pack, never the external cache or a partial install."""
    folder = _assets(pack_id)
    if folder:
        from .live_runtime import runtime_python
        if runtime_python() is not None:
            return folder
    return None


def packs() -> list[dict]:
    result = []
    with _lock:
        for key, (title, description) in _COPY.items():
            job = _jobs.get(key)
            installed = pack_path(key) is not None
            error = job.error if job else ""
            state = ("downloading" if job and not error else "installed" if installed else
                     "error" if error else "available")
            result.append(dict(id=key, title=title,
                               description=description,
                               bytes=_size(key), state=state, error=error,
                               progress=100 if installed else job.progress if job else 0))
    return result


def _remove(folder: Path, key: str) -> None:
    # Never recursively remove an unknown folder, even after a failed install.
    receipt = _receipt(folder, key)
    if not receipt:
        raise ValueError("This folder is not a Flow-managed Live pack.")
    _validate_tree(folder, key)
    target = fs_safe.resolve_deletable(
        folder,
        allowed_root=_root(),
        marker_name=_MARKER,
        expected_marker=None,
    )
    shutil.rmtree(target)


def change(pack_id: str, action: str) -> None:
    folder = _target(pack_id)
    with _lock:
        job = _jobs.get(pack_id)
        if job and not job.error:
            if action == "cancel":
                job.cancel.set()
                return
            raise ValueError("A download is already running for this pack.")
        if action == "remove":
            from .live_runtime import remove_runtime
            _remove(folder, pack_id)
            _jobs.pop(pack_id, None)
            if not any(not other.error for other in _jobs.values()) and not any(
                    _receipt(_target(key), key) for key in _MANIFEST):
                remove_runtime()
            return
        if action != "download":
            raise ValueError("No such Live model action is available.")
        if pack_path(pack_id):
            return
        if _linked(folder.parent) or _linked(folder):
            raise ValueError("Live packs need a local folder, not a symbolic link.")
        if folder.exists() and not _receipt(folder, pack_id):
            raise ValueError("The Live model folder is already in use.")
        job = _jobs[pack_id] = _Job()
        threading.Thread(target=_install, args=(pack_id, folder, job), daemon=True,
                         name=f"live-pack-{pack_id}").start()


def _cache(key: str) -> Path | None:
    """Reuse local prototype files by verified copy only, never execute from them."""
    try:
        value = os.getenv("FLOW_LIVE_VOICE_DIR") or (
            Path.home() / ".flow/live-voice-dir").read_text(encoding="utf-8")
        base = Path(value.strip())
        if base.is_absolute():
            return base / ("qwen" if key == "qwen" else "weights")
    except (OSError, ValueError):
        pass
    return None


def _install(key: str, folder: Path, job: _Job) -> None:
    def report(done, total):
        if done > total:
            raise ValueError("Oversized Live pack")
        job.progress = min(99, int(done * 100 / total))

    def check():
        if job.cancel.is_set():
            raise parakeet.Cancelled()

    def runtime():
        from .live_runtime import ensure_runtime

        nonlocal error
        error = "Live runtime setup failed. Check the connection and try again."
        try:
            ensure_runtime()
        except ValueError as exc:
            # The runtime exposes actionable messages, including missing uv.
            error = str(exc) or error
            raise

    error = "Live model installation failed. Please retry."
    try:
        if _assets(key):
            # Assets may still be intact after the shared runtime went away.
            check()
            runtime()
            return
        error = "Download failed. Check the connection and available space, then retry."
        if _linked(folder.parent) or _linked(folder):
            raise ValueError("Live packs need a local folder, not a symbolic link.")
        fs_safe.ensure_private_dir(folder.parent)
        total = _size(key)
        if shutil.disk_usage(folder.parent).free < total:
            error = "Not enough disk space. Free some space and retry."
            raise OSError()
        cache = _cache(key)
        manifest = _MANIFEST[key]
        with tempfile.TemporaryDirectory(prefix=f".{key}-", dir=folder.parent) as tmp:
            scratch = Path(tmp)
            done = 0
            for name, (size, digest) in manifest["files"].items():
                check()
                dest = scratch / name
                dest.parent.mkdir(exist_ok=True, parents=True)
                local = cache / name if cache else None
                url = parakeet.hub_url(name, manifest["repo"], manifest["revision"])
                file = parakeet.File(name, size, digest)
                if local and local.is_file() and local.stat().st_size == size:
                    try:
                        parakeet._download(local.as_uri(), dest, file, done, total, report,
                                           job.cancel.is_set)
                    except parakeet.NotAvailable:
                        # A stale local cache should never make fresh downloads impossible.
                        check()
                    else:
                        done += size
                        continue
                parakeet._download(url, dest, file, done, total, report, job.cancel.is_set)
                done += size
            check()
            runtime()
            check()
            error = "Could not finish installing the Live pack. Check its folder and retry."
            fs_safe.atomic_write_private(scratch / _MARKER, json.dumps(_stamp(scratch, key)))
            backup_dir = None
            backup = None
            installed = False
            try:
                with _lock:
                    check()
                    if folder.exists():
                        if not _receipt(folder, key):
                            raise ValueError("This folder is not a Flow-managed Live pack.")
                        _validate_tree(folder, key)
                        backup_dir = Path(tempfile.mkdtemp(prefix=f".{key}-old-", dir=folder.parent))
                        backup = backup_dir / key
                        folder.rename(backup)
                # Windows can briefly hold a new pack open after verification.
                # Keep the rename atomic and allow cancellation between attempts.
                for attempt in range(4):
                    with _lock:
                        check()
                        try:
                            scratch.rename(folder)
                            installed = True
                            break
                        except PermissionError:
                            if sys.platform != "win32" or attempt == 3:
                                raise
                    job.cancel.wait(0.05)
            finally:
                if backup is not None:
                    if not installed and backup.exists() and not folder.exists():
                        try:
                            backup.rename(folder)
                        except OSError:
                            pass
                    if backup_dir is not None and backup_dir.exists():
                        shutil.rmtree(backup_dir, ignore_errors=True)
    except parakeet.Cancelled:
        pass
    except Exception:
        with _lock:
            if not job.cancel.is_set():
                job.error = error
    finally:
        with _lock:
            if _jobs.get(key) is job and not job.error:
                _jobs.pop(key)
