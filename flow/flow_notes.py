"""Deliberate writing for the Flow window: Markdown files and labelled versions.

This store is independent of History. Creating or changing a note is the explicit
act that keeps it; the older in-memory kept-answer feature in ``flow.notes`` is
unchanged and unrelated.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

YOU_SAID = "You said"
YOU_TYPED = "You typed"
REFINE_PROMPT = "Refine as a prompt"
ASK_LINE = "Ask added a line"
LABELS = (YOU_SAID, YOU_TYPED, REFINE_PROMPT, ASK_LINE)
DEFAULT_FOLDER = Path.home() / ".flow" / "notes"
COALESCE_TYPED_SEC = 5.0


@dataclass(frozen=True)
class Version:
    id: str
    label: str
    text: str
    at: float
    restored_from: str = ""


@dataclass(frozen=True)
class Note:
    id: str
    title: str
    text: str
    path: Path
    versions: tuple[Version, ...]


def _title(text: str) -> str:
    for line in text.splitlines():
        title = line.strip().lstrip("#").strip()
        if title:
            return title[:80]
    return "Untitled note"


def _is_junction(path: Path) -> bool:
    check = getattr(path, "is_junction", None)
    return bool(check()) if callable(check) else False


def _reject_link(path: Path) -> None:
    if os.path.islink(path) or _is_junction(path):
        raise OSError(f"Refusing symlink or junction: {path}")


def _ensure_dir(folder: Path) -> None:
    _reject_link(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _reject_link(folder)
    if os.name == "posix":
        os.chmod(folder, 0o700)


def _read_text_nofollow(path: Path) -> tuple[str, os.stat_result]:
    _reject_link(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    opened = False
    try:
        info = os.fstat(fd)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise OSError(f"Not a regular file: {path}")
        handle = os.fdopen(fd, "r", encoding="utf-8")
        opened = True
        with handle:
            return handle.read(), info
    except BaseException:
        if not opened:
            try:
                os.close(fd)
            except OSError:
                pass
        raise


def _backup_corrupt(sidecar: Path) -> None:
    if not os.path.lexists(sidecar):
        return
    _reject_link(sidecar)
    for n in range(1, 100):
        suffix = ".corrupt" if n == 1 else f".corrupt-{n}"
        target = sidecar.with_name(f"{sidecar.name}{suffix}")
        if not os.path.lexists(target):
            try:
                os.replace(sidecar, target)
            except OSError:
                pass
            return


def _atomic(path: Path, text: str) -> None:
    _ensure_dir(path.parent)
    _reject_link(path)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    opened = False
    try:
        handle = os.fdopen(fd, "w", encoding="utf-8", newline="")
        opened = True
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "posix":
            os.chmod(temporary, 0o600)
        _reject_link(path)
        os.replace(temporary, path)
    finally:
        if not opened:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _valid_label(label) -> bool:
    # A custom style may be renamed or deleted after its version is saved.
    return label in LABELS or (
        isinstance(label, str) and len(label) <= 80 and label.isprintable()
        and label.startswith(("Refine as ", "Refine in ", "Rewrite as ", "Rewrite in "))
    )


def _version(raw: dict) -> Version | None:
    if not isinstance(raw, dict):
        return None
    ident, label, text, at = (raw.get(k) for k in ("id", "label", "text", "at"))
    if (not isinstance(ident, str) or not ident or not _valid_label(label)
            or not isinstance(text, str) or isinstance(at, bool)
            or not isinstance(at, (int, float))):
        return None
    restored = raw.get("restored_from", "")
    return Version(ident, label, text, float(at),
                   restored if isinstance(restored, str) else "")


def _is_valid_id(note_id: str) -> bool:
    return (isinstance(note_id, str) and bool(note_id)
            and all(c in "0123456789abcdef" for c in note_id))


def _latest_version_from_sidecar(sidecar: Path, text: str, fallback_mtime: float) -> tuple[Version, ...]:
    try:
        _reject_link(sidecar)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(sidecar, flags)
    except FileNotFoundError:
        return (Version("current", YOU_TYPED, text, fallback_mtime),)
    opened = False
    try:
        info = os.fstat(fd)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise OSError(f"Not a regular file: {sidecar}")
        if info.st_size > 32768:
            offset = max(0, info.st_size - 65536)
            os.lseek(fd, offset, os.SEEK_SET)
            raw_bytes = os.read(fd, 65536)
            os.close(fd)
            opened = True
            tail = raw_bytes.decode("utf-8", errors="ignore")
            pos = tail.rfind("\n  {")
            if pos >= 0:
                chunk = tail[pos + 1:].rstrip()
                if chunk.endswith("]"):
                    chunk = chunk[:-1].rstrip()
                try:
                    obj = json.loads(chunk)
                    v = _version(obj)
                    if v is not None:
                        return (v,)
                except json.JSONDecodeError:
                    pass
            # Fall back to full read if tail parse could not isolate the last object.
            content, _ = _read_text_nofollow(sidecar)
        else:
            handle = os.fdopen(fd, "r", encoding="utf-8")
            opened = True
            with handle:
                content = handle.read()
    except BaseException:
        if not opened:
            try:
                os.close(fd)
            except OSError:
                pass
        raise
    try:
        raw = json.loads(content)
    except json.JSONDecodeError:
        _backup_corrupt(sidecar)
        return (Version("current", YOU_TYPED, text, fallback_mtime),)
    if not isinstance(raw, list):
        _backup_corrupt(sidecar)
        return (Version("current", YOU_TYPED, text, fallback_mtime),)
    for item in reversed(raw):
        v = _version(item)
        if v is not None:
            return (v,)
    return (Version("current", YOU_TYPED, text, fallback_mtime),)


class NoteStore:
    """One ``.md`` and one ``.versions.json`` per note in ``folder``."""

    def __init__(self, folder: Path | str | None = None) -> None:
        self.folder = Path(folder) if folder is not None else DEFAULT_FOLDER
        self._lock = threading.RLock()
        self._revision = 0
        self._list_cache: list[Note] | None = None
        self._list_sig: tuple | None = None
        self._list_rev = -1
        self._note_cache: dict[str, tuple[tuple, Note]] = {}

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    def _invalidate(self) -> None:
        self._revision += 1
        self._list_cache = None
        self._list_sig = None

    def create(self, text: str = "", label: str = YOU_TYPED) -> Note:
        note_id = secrets.token_hex(12)
        return self._write(note_id, text, label)

    def get(self, note_id: str) -> Note:
        with self._lock:
            if os.path.lexists(self.folder):
                _reject_link(self.folder)
            path = self._path(note_id)
            text, info = _read_text_nofollow(path)
            sidecar = path.with_suffix(".versions.json")
            versions: tuple[Version, ...] = ()
            corrupt = False
            try:
                raw_text, _ = _read_text_nofollow(sidecar)
                raw = json.loads(raw_text)
                if not isinstance(raw, list):
                    corrupt = True
                    raw = []
            except FileNotFoundError:
                raw = []
            except (json.JSONDecodeError, UnicodeError):
                corrupt = True
                raw = []
            if corrupt:
                _backup_corrupt(sidecar)
            else:
                versions = tuple(v for v in (_version(item) for item in raw) if v is not None)
            if not versions:
                versions = (Version("current", YOU_TYPED, text, info.st_mtime),)
            return Note(note_id, _title(text), text, path, versions)

    def list(self) -> list[Note]:
        with self._lock:
            if not os.path.lexists(self.folder):
                return []
            _reject_link(self.folder)
            if not self.folder.is_dir():
                return []
            md_entries: dict[str, tuple[Path, os.stat_result]] = {}
            sidecar_sigs: dict[str, tuple] = {}
            with os.scandir(self.folder) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    if name.endswith(".md"):
                        stem = name[:-3]
                        if not _is_valid_id(stem):
                            continue
                        try:
                            if entry.is_symlink() or _is_junction(Path(entry.path)):
                                continue
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat.S_ISREG(st.st_mode):
                            md_entries[stem] = (Path(entry.path), st)
                    elif name.endswith(".versions.json"):
                        stem = name[:-14]
                        if not _is_valid_id(stem):
                            continue
                        try:
                            if entry.is_symlink() or _is_junction(Path(entry.path)):
                                continue
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat.S_ISREG(st.st_mode):
                            sidecar_sigs[stem] = (st.st_ino, st.st_mtime_ns, st.st_size)

            dir_sig = tuple(
                (nid, st.st_ino, st.st_mtime_ns, st.st_size, sidecar_sigs.get(nid))
                for nid, (_p, st) in sorted(md_entries.items())
            )
            if (self._list_cache is not None and self._list_rev == self._revision
                    and self._list_sig == dir_sig):
                return list(self._list_cache)

            notes: list[Note] = []
            for nid, _ino, _mt, _sz, sc_sig in dir_sig:
                path, st = md_entries[nid]
                entry_sig = ((st.st_ino, st.st_mtime_ns, st.st_size), sc_sig)
                cached = self._note_cache.get(nid)
                if cached is not None and cached[0] == entry_sig:
                    notes.append(cached[1])
                    continue
                try:
                    text, info = _read_text_nofollow(path)
                    versions = _latest_version_from_sidecar(
                        path.with_suffix(".versions.json"), text, info.st_mtime)
                    note = Note(nid, _title(text), text, path, versions)
                    self._note_cache[nid] = (entry_sig, note)
                    notes.append(note)
                except (OSError, UnicodeError, KeyError):
                    continue
            for stale in set(self._note_cache) - set(md_entries):
                self._note_cache.pop(stale, None)
            self._list_cache = list(notes)
            self._list_sig = dir_sig
            self._list_rev = self._revision
            return notes

    def update(self, note_id: str, text: str, label: str = YOU_TYPED) -> Note:
        with self._lock:
            self.get(note_id)
            return self._write(note_id, text, label)

    def delete(self, note_id: str) -> None:
        with self._lock:
            if os.path.lexists(self.folder):
                _reject_link(self.folder)
            path = self._path(note_id)
            if os.path.lexists(path):
                _reject_link(path)
            if not path.is_file():
                raise FileNotFoundError(path)
            sidecar = path.with_suffix(".versions.json")
            if os.path.lexists(sidecar):
                _reject_link(sidecar)
            path.unlink()
            sidecar.unlink(missing_ok=True)
            for corrupt in self.folder.glob(f"{path.stem}.versions.json.corrupt*"):
                if not os.path.islink(corrupt):
                    corrupt.unlink(missing_ok=True)
            self._note_cache.pop(note_id, None)
            self._invalidate()

    def restore(self, note_id: str, version_id: str) -> Note:
        with self._lock:
            note = self.get(note_id)
            version = next((v for v in note.versions if v.id == version_id), None)
            if version is None:
                raise KeyError(version_id)
            return self._write(note_id, version.text, version.label, version.id)

    def _write(self, note_id: str, text: str, label: str,
               restored_from: str = "") -> Note:
        with self._lock:
            if not _valid_label(label):
                raise ValueError(f"unknown note version label: {label}")
            if not isinstance(text, str):
                raise TypeError("note text must be a string")
            if os.path.lexists(self.folder):
                _reject_link(self.folder)
            path = self._path(note_id)
            try:
                previous = self.get(note_id).versions
            except FileNotFoundError:
                previous = ()
            now = time.time()
            coalesce = (
                label == YOU_TYPED
                and not restored_from
                and len(previous) >= 2
                and previous[-1].label == YOU_TYPED
                and not previous[-1].restored_from
                and (now - previous[-1].at) < COALESCE_TYPED_SEC
            )
            version = Version(secrets.token_hex(8), label, text, now, restored_from)
            versions = (*previous[:-1], version) if coalesce else (*previous, version)
            raw = [{"id": v.id, "label": v.label, "text": v.text, "at": v.at,
                    **({"restored_from": v.restored_from} if v.restored_from else {})}
                   for v in versions]
            _atomic(path, text)
            _atomic(path.with_suffix(".versions.json"),
                    json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
            self._note_cache.pop(note_id, None)
            self._invalidate()
            return Note(note_id, _title(text), text, path, versions)

    def _path(self, note_id: str) -> Path:
        if not _is_valid_id(note_id):
            raise KeyError(note_id)
        return self.folder / f"{note_id}.md"
