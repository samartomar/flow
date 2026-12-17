"""The allowlist shared by offline transfer and account sync."""

import json
from pathlib import Path

from . import answer_styles, clean, kinds, languages, lexicon
from .profile import THEMES


OPTIONS = {"theme": THEMES, "cleanup_level": clean.CLEANUP_LEVELS,
           "refine_kind": kinds.ORDER, "answer_style": answer_styles.ORDER}
FIELDS = (*OPTIONS, "languages")
CATEGORIES = ("preferences", "terms", "pairs")


def loads(text):
    def unique(items):
        if len(dict(items)) != len(items):
            raise ValueError("Duplicate field.")
        return dict(items)

    def invalid(_value):
        raise ValueError("Invalid number.")

    data = json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
    json.dumps(data, ensure_ascii=False).encode("utf-8")
    return data


def _dictionary(path):
    if path is None or Path(path) == lexicon.NUL_PATH:
        return ""
    try:
        return Path(path).read_bytes().decode("utf-8-sig")
    except FileNotFoundError:
        return ""


def export(profile, path, categories):
    if not categories or any(c not in CATEGORIES for c in categories):
        raise ValueError("Select at least one category.")
    result = {"version": 1}
    if "preferences" in categories:
        preferences = {key: getattr(profile, key) for key, values in OPTIONS.items()
                       if getattr(profile, key) in values}
        preferences["languages"] = list(profile.languages)
        result["preferences"] = preferences
    if "terms" in categories or "pairs" in categories:
        terms, pairs = lexicon.entries(_dictionary(path))
        if "terms" in categories:
            result["terms"] = terms
        if "pairs" in categories:
            result["pairs"] = [list(pair) for pair in pairs]
    return result


def _entries(terms, pairs):
    return {**{"term:" + term.lower(): term for term in terms},
            **{"pair:" + wrong.lower(): [wrong, right] for wrong, right in pairs}}


def _line(value):
    return value if isinstance(value, str) else " -> ".join(value)


def preview(profile, path, document):
    """Compare by dictionary identity, keeping omitted or unsupported values local."""
    if (not isinstance(document, dict) or type(document.get("version")) is not int
            or document["version"] != 1 or document.keys() - {"version", *CATEGORIES}):
        raise ValueError("Unsupported file format or version.")
    prefs = document.get("preferences", {})
    terms, pairs = document.get("terms", []), document.get("pairs", [])
    if not isinstance(prefs, dict) or not isinstance(terms, list) or not isinstance(pairs, list):
        raise ValueError("Invalid categories.")
    if (any(not isinstance(t, str) for t in terms)
            or any(not isinstance(p, list) or len(p) != 2
                   or not all(isinstance(v, str) for v in p) for p in pairs)):
        raise ValueError("Invalid dictionary.")
    lines = [_line(v) for v in terms + pairs]
    if any("\0" in line or line.splitlines() != [line] for line in lines):
        raise ValueError("Invalid dictionary line.")
    parsed, corrections = lexicon.entries("\n".join(lines))
    if parsed != terms or [list(p) for p in corrections] != pairs:
        raise ValueError("Invalid or duplicate dictionary entries.")

    changes, skipped = [], []
    for key, value in prefs.items():
        if key not in FIELDS:
            skipped.append(f"{key} stays on this device.")
            continue
        if key == "languages":
            if (not isinstance(value, list) or not value or any(not isinstance(v, str) for v in value)
                    or len(set(value)) != len(value)):
                raise ValueError("Invalid languages.")
            if any(v not in languages.CODES for v in value):
                skipped.append("Languages include unsupported choices. Keeping your selection.")
                continue
            value = [v for v in languages.CODES if v in value]
        elif not isinstance(value, str):
            raise ValueError("Invalid preference.")
        elif value not in OPTIONS[key]:
            skipped.append(f"{key} does not support {value} on this device.")
            continue
        current = getattr(profile, key)
        if current != value:
            changes.append(dict(key=key, local=current, incoming=value))

    if terms or pairs:
        if path is None or Path(path) == lexicon.NUL_PATH:
            skipped.append("Dictionary disabled on this device.")
        else:
            local = _entries(*lexicon.entries(_dictionary(path)))
            for key, value in _entries(terms, pairs).items():
                if local.get(key) != value:
                    changes.append(dict(key=key, local=local.get(key), incoming=value))
    return {"changes": changes, "skipped": skipped}


def _merge(text, selected):
    # Keep local comments, line endings, ordering, and unrelated lines intact.
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        for key in _entries(*lexicon.entries(line)):
            if key in selected:
                comment = line.partition("#")[2].rstrip("\r\n")
                ending = line[len(line.rstrip("\r\n")):]
                lines[index] = _line(selected.pop(key)) + (" # " + comment.strip() if "#" in line else "") + ending
    merged = "".join(lines)
    if selected:
        if merged and not merged.endswith("\n"):
            merged += "\n"
        merged += "".join(_line(v) + "\n" for v in selected.values())
    return merged


def apply(profile, path, document, choices):
    """Revalidate on the session thread before saving any chosen changes."""
    from tempfile import NamedTemporaryFile

    changes = preview(profile, path, document)["changes"]
    incoming = {row["key"]: row["incoming"] for row in changes}
    if not isinstance(choices, list) or any(not isinstance(k, str) or k not in incoming for k in choices):
        raise ValueError("Check the preview again.")
    settings = {k: incoming[k] for k in choices if k in FIELDS}
    entries = {k: incoming[k] for k in choices if k not in FIELDS}
    old = {k: getattr(profile, k) for k in settings}
    staged = None
    if entries:
        path = Path(path)
        text = _dictionary(path)
        expected = _entries(*lexicon.entries(text)) | entries
        merged = _merge(text, entries)
        if _entries(*lexicon.entries(merged)) != expected:
            raise ValueError("Dictionary full. Select fewer entries.")
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            staged = Path(handle.name)
            handle.write(merged.encode())
    try:
        for key, value in settings.items():
            setattr(profile, key, value)
        if settings and not profile.save():
            raise OSError("Cannot save preferences.")
        if staged:
            staged.replace(path)
    except OSError:
        for key, value in old.items():
            setattr(profile, key, value)
        if settings:
            profile.save()
        raise
    finally:
        if staged:
            staged.unlink(missing_ok=True)
