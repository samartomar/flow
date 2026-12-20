"""Local spoken shortcuts. Match a complete dictation after voice command routing."""

import json
import os
from pathlib import Path
import tempfile
import threading

from .lexicon import NUL_PATH

_LOCK = threading.RLock()
_CACHE: dict[Path, tuple[int, int, dict[str, str], dict[str, str]]] = {}


def path_for(lexicon: Path) -> Path:
    return lexicon.with_name(lexicon.name + ".snippets.json")


def _key(phrase: str) -> str:
    return " ".join(phrase.casefold().split()).rstrip(".,!?。！？").strip()


def _validate(phrase, text):
    if (not isinstance(phrase, str) or len(phrase) > 80 or not phrase.isprintable()
            or not any(c.isalnum() for c in phrase)):
        raise ValueError("Choose a spoken phrase up to 80 characters.")
    if (not isinstance(text, str) or not text.strip() or len(text) > 4000
            or any((ord(c) < 32 and c not in "\r\n\t") or 0x7F <= ord(c) <= 0x9F for c in text)):
        raise ValueError("Enter up to 4,000 characters of plain text.")


def _cached(lexicon: Path) -> tuple[dict[str, str], dict[str, str]]:
    if lexicon == NUL_PATH:
        return {}, {}
    target = path_for(lexicon)
    try:
        st = target.stat()
    except FileNotFoundError:
        _CACHE.pop(target, None)
        return {}, {}
    hit = _CACHE.get(target)
    if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2], hit[3]
    entries = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(entries, dict):
        raise ValueError("Invalid snippets file.")
    for phrase, text in entries.items():
        _validate(phrase, text)
    by_key: dict[str, str] = {}
    for phrase, text in entries.items():
        by_key.setdefault(_key(phrase), text)
    _CACHE[target] = (st.st_mtime_ns, st.st_size, entries, by_key)
    return entries, by_key


def read(lexicon: Path) -> dict[str, str]:
    with _LOCK:
        entries, _ = _cached(lexicon)
        return dict(entries)


def expand(lexicon: Path, text: str) -> str:
    key = _key(text)
    if not key or len(key) > 160:
        return text
    try:
        with _LOCK:
            _, by_key = _cached(lexicon)
            return by_key.get(key, text)
    except (OSError, ValueError, RecursionError):
        # A damaged sidecar must not lose the original dictation.
        return text


def change(lexicon: Path, body: dict) -> None:
    """Compare the original entry before an edit or delete so stale windows cannot overwrite it."""
    action = body.get("action")
    if action not in ("add", "edit", "delete") or lexicon == NUL_PATH:
        raise ValueError("Choose a snippet action.")
    with _LOCK:
        entries = read(lexicon)
        if action != "add":
            previous = body.get("previous")
            if (not isinstance(previous, dict) or not isinstance(previous.get("phrase"), str)
                    or previous["phrase"] not in entries or entries[previous["phrase"]] != previous.get("text")):
                raise ValueError("The snippet changed. Reopen Dictionary and try again.")
            del entries[previous["phrase"]]
        if action != "delete":
            phrase, text = body.get("phrase"), body.get("text")
            _validate(phrase, text)
            if any(_key(phrase) == _key(existing) for existing in entries):
                raise ValueError("That phrase already has a snippet. Edit it or choose another phrase.")
            entries[phrase.strip()] = text
        target = path_for(lexicon)
        target.parent.mkdir(parents=True, exist_ok=True)
        out = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
        temporary = Path(out.name)
        try:
            with out:
                out.write(json.dumps(entries, ensure_ascii=False, indent=2).encode("utf-8"))
            os.replace(temporary, target)
            _CACHE.pop(target, None)
        finally:
            temporary.unlink(missing_ok=True)
