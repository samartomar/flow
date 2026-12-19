"""Deliberate writing for the Flow window: Markdown files and labelled versions.

This store is independent of History. Creating or changing a note is the explicit
act that keeps it; the older in-memory kept-answer feature in ``flow.notes`` is
unchanged and unrelated.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

YOU_SAID = "You said"
YOU_TYPED = "You typed"
REFINE_PROMPT = "Refine as a prompt"
ASK_LINE = "Ask added a line"
LABELS = (YOU_SAID, YOU_TYPED, REFINE_PROMPT, ASK_LINE)
DEFAULT_FOLDER = Path.home() / ".flow" / "notes"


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


def _atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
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


class NoteStore:
    """One ``.md`` and one ``.versions.json`` per note in ``folder``."""

    def __init__(self, folder: Path | str | None = None) -> None:
        self.folder = Path(folder) if folder is not None else DEFAULT_FOLDER

    def create(self, text: str = "", label: str = YOU_TYPED) -> Note:
        note_id = secrets.token_hex(12)
        return self._write(note_id, text, label)

    def get(self, note_id: str) -> Note:
        path = self._path(note_id)
        text = path.read_text(encoding="utf-8")
        sidecar = path.with_suffix(".versions.json")
        try:
            raw = json.loads(sidecar.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            raw = []
        versions = tuple(v for v in (_version(item) for item in raw) if v is not None)
        if not versions:
            versions = (Version("current", YOU_TYPED, text, path.stat().st_mtime),)
        return Note(note_id, _title(text), text, path, versions)

    def list(self) -> list[Note]:
        if not self.folder.is_dir():
            return []
        notes = []
        for path in sorted(self.folder.glob("*.md")):
            try:
                notes.append(self.get(path.stem))
            except (OSError, UnicodeError):
                continue
        return notes

    def update(self, note_id: str, text: str, label: str = YOU_TYPED) -> Note:
        self.get(note_id)
        return self._write(note_id, text, label)

    def delete(self, note_id: str) -> None:
        path = self._path(note_id)
        if not path.is_file():
            raise FileNotFoundError(path)
        path.with_suffix(".versions.json").unlink(missing_ok=True)
        path.unlink()

    def restore(self, note_id: str, version_id: str) -> Note:
        note = self.get(note_id)
        version = next((v for v in note.versions if v.id == version_id), None)
        if version is None:
            raise KeyError(version_id)
        return self._write(note_id, version.text, version.label, version.id)

    def _write(self, note_id: str, text: str, label: str,
               restored_from: str = "") -> Note:
        if not _valid_label(label):
            raise ValueError(f"unknown note version label: {label}")
        if not isinstance(text, str):
            raise TypeError("note text must be a string")
        path = self._path(note_id)
        try:
            previous = self.get(note_id).versions
        except FileNotFoundError:
            previous = ()
        version = Version(secrets.token_hex(8), label, text, time.time(), restored_from)
        versions = (*previous, version)
        raw = [{"id": v.id, "label": v.label, "text": v.text, "at": v.at,
                **({"restored_from": v.restored_from} if v.restored_from else {})}
               for v in versions]
        _atomic(path.with_suffix(".versions.json"),
                json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
        _atomic(path, text)
        return Note(note_id, _title(text), text, path, versions)

    def _path(self, note_id: str) -> Path:
        if (not isinstance(note_id, str) or not note_id
                or any(c not in "0123456789abcdef" for c in note_id)):
            raise KeyError(note_id)
        return self.folder / f"{note_id}.md"
