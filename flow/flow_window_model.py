"""Small native view models shared by the Flow-window controller and Tk adapter."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import NamedTuple


class LensRow(NamedTuple):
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


_LENS_COPY = {
    "none": ("Plain", "Short and direct"),
    "architecture": ("Architect", "How it fits together"),
    "business": ("Sceptic", "What could go wrong"),
}
_FILE = re.compile(r"`([^`\n]+\.[A-Za-z0-9]+)`")


def lens_rows(profile) -> list[LensRow]:
    keys = getattr(profile, "lens_keys", None)
    labels = getattr(profile, "lens_label", None)
    available = tuple(keys()) if callable(keys) else ("none", "architecture", "business")
    selected = getattr(profile, "lens", "none")
    rows = []
    for key in available:
        fallback, description = _LENS_COPY.get(key, (key, "Your lens"))
        label = labels(key) if callable(labels) else fallback
        rows.append(LensRow(key, label, description, key == selected))
    return rows


def version_rows(note) -> list[VersionRow]:
    current = note.versions[-1].id
    rows = []
    for index in reversed(range(len(note.versions))):
        version = note.versions[index]
        previous = note.versions[index - 1].text if index else ""
        # Show the changed passage even when every snapshot has the same title.
        offset = next((i for i, (a, b) in enumerate(zip(previous, version.text)) if a != b),
                      min(len(previous), len(version.text)))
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
