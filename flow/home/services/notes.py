"""Persistent Notes behind Home's public API router."""

import time

from ...flow_notes import ASK_LINE, NoteStore
from .. import api as _api
from . import SERVICES

_LABELS = {ASK_LINE: "From Ask"}


def _excerpt(text: str) -> str:
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if line.strip()), len(lines))
    return " ".join(line.strip() for line in lines[first + 1:] if line.strip())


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
    METHODS = ("notes_page",)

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
        return {
            "count": len(notes),
            "notes": [{
                "id": note.id,
                "title": note.title,
                "excerpt": _excerpt(note.text),
                "edited": _edited(note),
                "label": _LABELS.get(note.versions[-1].label, "Not sent"),
            } for note in notes],
            "shortcut": "opt+shift+s",
        }


def _handle_with_notes(self, method: str, path: str, body: dict):
    action = {("GET", "/api/notes"): "notes_page"}.get((method, path))
    if action is not None and (method, path) not in self.routes:
        self.routes[(method, path)] = getattr(self, action)
    return _api_handle(self, method, path, body)


_api_handle = _api.Api.handle
_api.Api.handle = _handle_with_notes
SERVICES.register(NotesService)
