"""Persistent Notes behind Home's public API router."""

import time

from ...flow_notes import ASK_LINE, NoteStore
from .. import api as _api
from . import SERVICES

_LABELS = {ASK_LINE: "From Ask"}


def _excerpt(text: str) -> str:
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if line.strip()), len(lines))
    if first == len(lines):
        return ""
    # The title only shows the first 80 characters. Keep the rest searchable.
    tail = lines[first].strip().lstrip("#").strip()[80:]
    return " ".join(line.strip() for line in [tail, *lines[first + 1:]] if line.strip())


def _edited(note) -> str:
    at = note.versions[-1].at if note.versions else note.path.stat().st_mtime
    current = time.localtime()
    edited = time.localtime(at)
    if edited.tm_yday == current.tm_yday and edited.tm_year == current.tm_year:
        return time.strftime("%H:%M", edited)
    if edited.tm_year == current.tm_year:
        return time.strftime("%d %b", edited).lstrip("0")
    return time.strftime("%d %b %Y", edited).lstrip("0")


class NotesService:
    METHODS = ("notes_page", "notes_new", "notes_delete")

    def __init__(self, api) -> None:
        self.api = api

    def _store(self) -> NoteStore:
        store = getattr(self.api.home, "note_store", None)
        if store is not None:
            return store
        window = getattr(self.api.home, "flow_window", None)
        if window is None:
            window = getattr(self.api.session, "flow_window", None)
        store = getattr(window, "notes", None)
        if store is None:
            store = NoteStore()
            self.api.home.note_store = store
        return store

    def notes_page(self, _body: dict) -> dict:
        notes = self._store().list()
        notes.sort(key=lambda note: (note.versions[-1].at, note.id))
        return {
            "count": len(notes),
            "notes": [{
                "id": note.id,
                "title": note.title,
                "excerpt": _excerpt(note.text),
                "edited": _edited(note),
                "label": _LABELS.get(note.versions[-1].label, "Not sent"),
            } for note in notes],
            "shortcut": (getattr(self.api.home.hotkeys, "chosen", None) or {}).get("open_notes", ""),
        }

    def notes_delete(self, body: dict) -> dict:
        if body.get("confirmed") is not True:
            raise _api.ApiError("Confirm deletion of the note and its versions")
        note_id = body.get("id")

        def delete():
            window = getattr(self.api.home, "flow_window", None) or getattr(self.api.session, "flow_window", None)
            if window is not None:
                window.delete_library_item("note", note_id)
            else:
                self._store().delete(note_id)

        try:
            self.api._call(delete)
        except (OSError, KeyError, ValueError) as exc:
            raise _api.ApiError(str(exc) if isinstance(exc, ValueError) else "Could not delete this note") from exc
        return self.notes_page({})

    def notes_new(self, _body: dict) -> dict:
        note = self._store().create()
        return {"tab": "notes", "item": note.id}


def _handle_with_notes(self, method: str, path: str, body: dict):
    action = {
        ("GET", "/api/notes"): "notes_page",
        ("POST", "/api/notes/delete"): "notes_delete",
        ("POST", "/api/notes/new"): "notes_new",
    }.get((method, path))
    if action is not None and (method, path) not in self.routes:
        self.routes[(method, path)] = getattr(self, action)
    status, payload = _api_handle(self, method, path, body)
    if (method, path) == ("GET", "/api/state") and status == 200:
        payload = dict(payload)
        payload["badges"] = {**payload.get("badges", {}), "notes": self.notes_page({})["count"]}
    return status, payload


_api_handle = _api.Api.handle
_api.Api.handle = _handle_with_notes
SERVICES.register(NotesService)
