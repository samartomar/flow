"""Small native view models shared by the Flow-window controller and Tk adapter."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import NamedTuple

from . import answer_styles, perspectives


class AskChoiceRow(NamedTuple):
    key: str
    label: str
    description: str
    current: bool


@dataclass(frozen=True)
class VersionRow:
    id: str
    label: str
    snippet: str
    time: str
    current: bool


@dataclass(frozen=True)
class JobView:
    number: int
    title: str
    detail: str
    files: tuple[str, ...]
    options: tuple[object, ...]


_FILE = re.compile(r"`([^`\n]+\.[A-Za-z0-9]+)`")


def perspective_rows(profile):
    return _choice_rows(profile, perspectives)


def answer_style_rows(profile):
    return _choice_rows(profile, answer_styles)


def _choice_rows(profile, catalog) -> list[AskChoiceRow]:
    keys = getattr(profile, catalog.FIELD + "_keys", None)
    labels = getattr(profile, catalog.FIELD + "_label", None)
    available = tuple(keys()) if callable(keys) else catalog.ORDER
    selected = getattr(profile, catalog.FIELD, catalog.NONE)
    rows = []
    for key in available:
        builtin = catalog.BUILT_IN.get(key)
        fallback = builtin.label if builtin else key
        label = labels(key) if callable(labels) else fallback
        description = catalog.SUMMARIES.get(key, "Your " + catalog.TITLE)
        if key in (getattr(profile, catalog.FIELD + "_edits", {}) or {}):
            description = "Custom instructions"
        rows.append(AskChoiceRow(key, label, description, key == selected))
    return rows


def _first_diff(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    if a[:limit] == b[:limit]:
        return limit
    lo, hi = 0, limit
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if a[:mid] == b[:mid]:
            lo = mid
        else:
            hi = mid - 1
    return lo


def version_rows(note) -> list[VersionRow]:
    current = note.versions[-1].id
    rows = []
    for index in reversed(range(len(note.versions))):
        version = note.versions[index]
        previous = note.versions[index - 1].text if index else ""
        # Show the changed passage even when every snapshot has the same title.
        offset = _first_diff(previous, version.text)
        start = version.text.rfind("\n", 0, offset + 1) + 1
        if offset - start > 12:
            start = version.text.rfind(" ", start, offset + 1) + 1
        first = " ".join(version.text[start:].split()) or "Empty note"
        if previous.startswith(version.text) and previous != version.text:
            first = "Removed “" + " ".join(previous[offset:].split()) + "”"
        snippet = first if len(first) <= 52 else first[:51] + "…"
        rows.append(VersionRow(version.id, version.label, snippet,
                               time.strftime("%H:%M", time.localtime(version.at)),
                               version.id == current))
    return rows


def job_view(job) -> JobView:
    question = job.question
    files = tuple(getattr(job, "files", ()) or _FILE.findall(question.detail))
    options = tuple(sorted(question.options, key=lambda option: option.label == "Go ahead"))
    return JobView(job.num, question.title, question.detail, files, options)
