"""Persistent Notes behind Home's public API router."""

from __future__ import annotations

import os
import time

from ... import agents, clean
from ...flow_notes import ASK_LINE, NoteStore
from ..api import ApiError, _writing
from . import SERVICES, call_mutating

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


@SERVICES.register
class NotesService:
    METHODS = ("notes_page", "notes_new", "notes_delete", "_notes_count")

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

    def _notes_count(self) -> int:
        store = self._store()
        folder = getattr(store, "folder", None)
        if folder is not None:
            try:
                with os.scandir(folder) as entries:
                    return sum(1 for entry in entries
                               if entry.name.endswith(".md") and entry.is_file())
            except OSError:
                return 0
        return len(self.api._call(store.list))

    def notes_page(self, _body: dict) -> dict:
        notes = self.api._call(lambda: self._store().list())
        notes.sort(key=lambda note: (
            note.versions[-1].at if note.versions else note.path.stat().st_mtime,
            note.id,
        ))
        profile = self.api.profile
        session = self.api.session
        styles = (
            [{"key": row["key"], "label": row["label"]} for row in _writing(profile)["styles"]]
            if profile is not None
            else []
        )
        send_words = getattr(session, "send_words", None)
        if not isinstance(send_words, (tuple, list)) or len(send_words) < 2:
            send_words = ("boom", "go boom")
        try:
            route = agents.config(session)
        except Exception:
            route = {}
        cli_obj = route.get("cli") if isinstance(route, dict) else None
        agent_info = {
            "name": getattr(cli_obj, "name", "") or "",
            "model": route.get("model", "") if isinstance(route, dict) else "",
            "effort": route.get("effort", "") if isinstance(route, dict) else "",
        }
        return {
            "count": len(notes),
            "notes": [{
                "id": note.id,
                "title": note.title,
                "excerpt": _excerpt(note.text),
                "edited": _edited(note),
                "label": _LABELS.get(note.versions[-1].label, "Not sent")
                if note.versions else "Not sent",
            } for note in notes],
            "shortcut": (getattr(self.api.home.hotkeys, "chosen", None) or {}).get("open_notes", ""),
            "cleanup_level": getattr(profile, "cleanup_level", clean.DEFAULT_CLEANUP),
            "refine_kind": getattr(profile, "refine_kind", "prompt"),
            "styles": styles,
            "send": {"word": send_words[0], "enter_word": send_words[1]},
            "agent": agent_info,
        }

    def notes_delete(self, body: dict) -> dict:
        if body.get("confirmed") is not True:
            raise ApiError("Confirm deletion of the note and its versions")
        note_id = body.get("id")

        def delete():
            window = getattr(self.api.home, "flow_window", None) or getattr(self.api.session, "flow_window", None)
            if window is not None:
                window.delete_library_item("note", note_id)
            else:
                self._store().delete(note_id)

        try:
            call_mutating(self.api, delete)
        except (OSError, KeyError, ValueError) as exc:
            raise ApiError(str(exc) if isinstance(exc, ValueError) else "Could not delete this note") from exc
        return self.notes_page({})

    def notes_new(self, _body: dict) -> dict:
        note = call_mutating(self.api, lambda: self._store().create())
        return {"tab": "notes", "item": note.id}
