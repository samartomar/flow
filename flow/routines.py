"""Unified local voice routines across Dictate, Ask, NOCA tasks, and zero-LLM macros.

Pure stdlib with zero network imports. Refuses symlinked routine files via `fs_safe` and
uses atomic writes so concurrent edits or crashes never leave a truncated file.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time

from . import fs_safe

DEFAULT_PATH = Path.home() / ".flow" / "routines.json"
KINDS: tuple[str, ...] = ("macro", "noca", "ask", "dictate")
MAX_ROUTINES = 100
MAX_STEPS = 10

_LOCK = threading.RLock()
_CACHE: dict[Path, tuple[int, int, list[dict], dict[str, dict]]] = {}


def normalize_phrase(phrase: str) -> str:
    return " ".join(str(phrase or "").casefold().split()).rstrip(".,!?。！？").strip()


def render_template(
    template: str,
    *,
    arg: str = "",
    now: time.struct_time | None = None,
) -> str:
    """Substitute `{date}`, `{time}`, `{datetime}`, `{day}`, and `{arg}` safely."""
    raw = str(template or "")
    if "{" not in raw:
        return raw
    stamp = now if now is not None else time.localtime()
    date_s = time.strftime("%Y-%m-%d", stamp)
    time_s = time.strftime("%H:%M", stamp)
    dt_s = f"{date_s} {time_s}"
    day_s = time.strftime("%A", stamp)
    return (
        raw.replace("{datetime}", dt_s)
        .replace("{date}", date_s)
        .replace("{time}", time_s)
        .replace("{day}", day_s)
        .replace("{arg}", str(arg or "").strip())
    )


def _has_arg_slot(entry: dict) -> bool:
    if "{arg}" in str(entry.get("prompt") or ""):
        return True
    if "{arg}" in str(entry.get("text") or ""):
        return True
    return any("{arg}" in str(s or "") for s in (entry.get("steps") or ()))


def _validate_entry(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("Each routine must be an object.")
    phrase = str(raw.get("phrase") or "").strip()
    if (
        not phrase
        or len(phrase) > 80
        or not phrase.isprintable()
        or not any(ch.isalnum() for ch in phrase)
    ):
        raise ValueError("Choose a spoken phrase up to 80 characters.")
    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise ValueError(f"Routine kind must be one of: {', '.join(KINDS)}.")
    out: dict = {"phrase": phrase, "kind": kind}
    if kind == "macro":
        steps = raw.get("steps")
        if not isinstance(steps, list) or not (1 <= len(steps) <= MAX_STEPS):
            raise ValueError(f"Macro routines need 1 to {MAX_STEPS} steps.")
        cleaned = []
        for s in steps:
            if not isinstance(s, str):
                raise ValueError("Each macro step must be text.")
            step = s.strip()
            if not step or len(step) > 160 or any(ord(c) < 32 for c in step):
                raise ValueError("Each macro step must be 1 to 160 printable characters.")
            cleaned.append(step)
        out["steps"] = cleaned
    elif kind in ("noca", "ask"):
        prompt = str(raw.get("prompt") or "").strip()
        if not prompt or len(prompt) > 1000:
            raise ValueError("Prompt must be 1 to 1,000 characters.")
        out["prompt"] = prompt
    else:
        text = str(raw.get("text") or "")
        if not text.strip() or len(text) > 4000 or any(
            (ord(c) < 32 and c not in "\r\n\t") or 0x7F <= ord(c) <= 0x9F for c in text
        ):
            raise ValueError("Enter up to 4,000 characters of plain text.")
        out["text"] = text
    return out


def _cached(path: Path) -> tuple[list[dict], dict[str, dict]]:
    target = Path(path)
    try:
        if fs_safe.is_link(target.parent) or fs_safe.is_link(target):
            raise OSError("Refusing symlinked routines file")
        st = target.stat()
    except FileNotFoundError:
        _CACHE.pop(target, None)
        return [], {}
    hit = _CACHE.get(target)
    if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2], hit[3]
    raw = json.loads(fs_safe.open_read_nofollow(target).decode("utf-8"))
    if not isinstance(raw, list):
        raise ValueError("Invalid routines file.")
    entries = [_validate_entry(item) for item in raw[:MAX_ROUTINES]]
    by_key: dict[str, dict] = {}
    for entry in entries:
        by_key.setdefault(normalize_phrase(entry["phrase"]), entry)
    _CACHE[target] = (st.st_mtime_ns, st.st_size, entries, by_key)
    return entries, by_key


def read(path: Path = DEFAULT_PATH) -> list[dict]:
    try:
        with _LOCK:
            entries, _ = _cached(Path(path))
            return [dict(item) for item in entries]
    except (OSError, ValueError, RecursionError):
        return []


def _write_atomic(path: Path, entries: list[dict]) -> None:
    target = Path(path)
    if fs_safe.is_link(target.parent) or fs_safe.is_link(target):
        raise OSError("Refusing symlinked routines file")
    target.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(entries, indent=2, ensure_ascii=False).encode("utf-8") + b"\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".routines-", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    _CACHE.pop(target, None)


def change(path: Path, body: dict) -> list[dict]:
    """Add, edit, or delete a routine with optimistic conflict check on edit/delete."""
    action = str((body or {}).get("action") or "").strip().lower()
    if action not in ("add", "edit", "delete"):
        raise ValueError("Choose a routine action (add, edit, or delete).")
    target = Path(path)
    with _LOCK:
        try:
            entries, _ = _cached(target)
            current = [dict(item) for item in entries]
        except FileNotFoundError:
            current = []
        if action == "add":
            if len(current) >= MAX_ROUTINES:
                raise ValueError(f"Maximum of {MAX_ROUTINES} routines reached.")
            entry = _validate_entry(body.get("routine") if isinstance(body.get("routine"), dict) else body)
            key = normalize_phrase(entry["phrase"])
            if any(normalize_phrase(e["phrase"]) == key for e in current):
                raise ValueError("A routine with that phrase already exists.")
            current.append(entry)
        else:
            prev_phrase = normalize_phrase(str(body.get("previous_phrase") or body.get("phrase") or ""))
            idx = next(
                (i for i, item in enumerate(current) if normalize_phrase(item["phrase"]) == prev_phrase),
                None,
            )
            if idx is None:
                raise ValueError("That routine no longer exists.")
            if action == "delete":
                current.pop(idx)
            else:
                entry = _validate_entry(body.get("routine") if isinstance(body.get("routine"), dict) else body)
                new_key = normalize_phrase(entry["phrase"])
                if any(i != idx and normalize_phrase(e["phrase"]) == new_key for i, e in enumerate(current)):
                    raise ValueError("Another routine already uses that phrase.")
                current[idx] = entry
        _write_atomic(target, current)
        return [dict(item) for item in current]


def match(
    path: Path,
    utterance: str,
    *,
    kinds: tuple[str, ...] | None = None,
    now: time.struct_time | None = None,
) -> dict | None:
    """Match an utterance against saved routines, returning expanded payload or None."""
    norm = normalize_phrase(utterance)
    if not norm:
        return None
    try:
        with _LOCK:
            _, by_key = _cached(Path(path))
    except (OSError, ValueError, RecursionError):
        return None
    allowed = frozenset(kinds) if kinds is not None else frozenset(KINDS)

    exact = by_key.get(norm)
    matched: dict | None = exact if (exact and exact.get("kind") in allowed) else None
    arg = ""
    if matched is None:
        # Longest-prefix match only for routines with an explicit `{arg}` placeholder.
        best_len = 0
        for key, entry in by_key.items():
            if entry.get("kind") not in allowed or not _has_arg_slot(entry):
                continue
            prefix = f"{key} "
            if norm.startswith(prefix) and len(key) > best_len:
                matched = entry
                arg = str(utterance or "").strip()[len(key):].strip().rstrip(".,!?。！？")
                best_len = len(key)
    if matched is None:
        return None
    return {
        "routine": dict(matched),
        "kind": matched["kind"],
        "phrase": matched["phrase"],
        "arg": arg,
        "expanded_text": render_template(matched.get("text", ""), arg=arg, now=now),
        "expanded_prompt": render_template(matched.get("prompt", ""), arg=arg, now=now),
        "expanded_steps": [
            render_template(s, arg=arg, now=now) for s in (matched.get("steps") or ())
        ],
    }
