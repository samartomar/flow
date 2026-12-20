"""The allowlist shared by offline transfer and account sync."""

import hashlib
import json
import os
from pathlib import Path

from . import answer_styles, clean, kinds, languages, lexicon
from .history import retry_sharing
from .profile import REFINE_KIND_DEFAULT, THEME_DEFAULT, THEMES

DEFAULTS = dict(theme=THEME_DEFAULT, cleanup_level=clean.DEFAULT_CLEANUP,
                languages=list(languages.CODES), refine_kind=REFINE_KIND_DEFAULT,
                answer_style=answer_styles.NONE)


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
    if not dictionary_enabled(path):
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


def term_key(term):
    return "term:" + term.strip().lower()


def pair_key(wrong):
    return "pair:" + wrong.strip().lower()


def _entries(terms, pairs):
    return {**{term_key(term): term for term in terms},
            **{pair_key(wrong): [wrong, right] for wrong, right in pairs}}


def _line(value):
    return value if isinstance(value, str) else " -> ".join(value)


def validate(document):
    """Check the wire format independently of the receiving device."""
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

    skipped = {}
    for key, value in prefs.items():
        if key not in FIELDS:
            skipped[key] = f"{key} stays on this device."
            continue
        if key == "languages":
            if (not isinstance(value, list) or not value or any(not isinstance(v, str) for v in value)
                    or len(set(value)) != len(value)):
                raise ValueError("Invalid languages.")
            if any(v not in languages.CODES for v in value):
                skipped[key] = "Languages include unsupported choices. Keeping your selection."
                continue
        elif not isinstance(value, str):
            raise ValueError("Invalid preference.")
        elif value not in OPTIONS[key]:
            skipped[key] = f"{key} does not support {value} on this device."
    return skipped


def dictionary_enabled(path):
    return path is not None and Path(path) != lexicon.NUL_PATH


def preview(profile, path, document):
    """Compare by dictionary identity, keeping omitted or unsupported values local."""
    unsupported = validate(document)
    changes, skipped = [], list(unsupported.values())
    terms, pairs = document.get("terms", []), document.get("pairs", [])
    for key, value in document.get("preferences", {}).items():
        if key in unsupported:
            continue
        if key == "languages":
            value = [v for v in languages.CODES if v in value]
        current = getattr(profile, key)
        if current != value:
            changes.append(dict(key=key, local=current, incoming=value))

    if terms or pairs:
        if not dictionary_enabled(path):
            skipped.append("Dictionary disabled on this device.")
        else:
            local = _entries(*lexicon.entries(_dictionary(path)))
            for key, value in _entries(terms, pairs).items():
                if local.get(key) != value:
                    changes.append(dict(key=key, local=local.get(key), incoming=value))
    return {"changes": changes, "skipped": skipped}


def _merge(text, selected):
    # Keep local comments, line endings, ordering, and unrelated lines intact.
    pending = {key: value for key, value in selected.items() if value is not None}
    removed = {key for key, value in selected.items() if value is None}
    handled = set()
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        for key in _entries(*lexicon.entries(line)):
            if key in removed:
                lines[index] = ""
            elif key in pending:
                comment = line.partition("#")[2].rstrip("\r\n")
                ending = line[len(line.rstrip("\r\n")):]
                lines[index] = (_line(pending.pop(key))
                                + (" # " + comment.strip() if "#" in line else "") + ending)
                handled.add(key)
            elif key in handled:
                lines[index] = ""
    merged = "".join(lines)
    if pending:
        if merged and not merged.endswith(("\n", "\r")):
            merged += "\n"
        merged += "".join(_line(v) + "\n" for v in pending.values())
    return merged


def apply(profile, path, document, choices, *, remove=()):
    """Revalidate on the session thread before saving any chosen changes."""
    from tempfile import NamedTemporaryFile

    changes = preview(profile, path, document)["changes"]
    incoming = {row["key"]: row["incoming"] for row in changes}
    if not isinstance(choices, list) or any(not isinstance(k, str) or k not in incoming for k in choices):
        raise ValueError("Check the preview again.")
    settings = {k: incoming[k] for k in choices if k in FIELDS}
    entries = {k: incoming[k] for k in choices if k not in FIELDS}
    entries.update(dict.fromkeys(remove))
    old = {k: getattr(profile, k) for k in settings}
    staged = None
    if entries:
        path = Path(path)
        text = _dictionary(path)
        expected = _entries(*lexicon.entries(text)) | entries
        for key in remove:
            expected.pop(key, None)
        merged = _merge(text, entries)
        if _entries(*lexicon.entries(merged)) != expected:
            raise ValueError("Dictionary contains invalid or conflicting entries.")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
                staged = Path(handle.name)
                if os.name == "posix":
                    os.fchmod(handle.fileno(), 0o600)
                handle.write(merged.encode())
        except BaseException:
            if staged is not None:
                try:
                    retry_sharing(lambda: staged.unlink(missing_ok=True))
                except OSError:
                    pass
            raise
    begun = False
    active_exc = None
    try:
        if staged and settings:
            profile.begin_transfer(staged)
            begun = True
        for key, value in settings.items():
            setattr(profile, key, value)
        if settings and not profile.save():
            raise OSError("Cannot save preferences.")
        if staged:
            retry_sharing(lambda: staged.replace(path))
    except BaseException as exc:
        active_exc = exc
        if isinstance(exc, OSError):
            for key, value in old.items():
                setattr(profile, key, value)
        raise
    finally:
        cleanup_exc = active_exc
        if begun:
            try:
                profile.finish_transfer()
            except Exception as exc:
                if cleanup_exc is None:
                    cleanup_exc = exc
        if staged:
            try:
                retry_sharing(lambda: staged.unlink(missing_ok=True))
            except OSError as exc:
                if cleanup_exc is None:
                    cleanup_exc = exc
        if active_exc is None and cleanup_exc is not None:
            raise cleanup_exc


def flatten(document):
    return document.get("preferences", {}) | _entries(document.get("terms", []), document.get("pairs", []))


def category(key):
    if key in FIELDS:
        return "preferences"
    for prefix, group in (("term:", "terms"), ("pair:", "pairs")):
        if key.startswith(prefix) and key != prefix and key == key.lower():
            return group
    raise ValueError("Unknown entry")


def document(values, categories=CATEGORIES):
    result = {"preferences": {}, "terms": [], "pairs": []}
    for key, value in values.items():
        group = category(key)
        if value is not None and group in categories:
            if group == "preferences":
                result[group][key] = value
            else:
                result[group].append(value)
    return {"version": 1, **{group: result[group] for group in categories}}


def apply_with_backup(profile, path, document, choices, backup, *, remove=()):
    """Keep one recovery copy for the last local apply, regardless of source."""
    from tempfile import NamedTemporaryFile

    if not isinstance(choices, list) or not all(isinstance(key, str) for key in choices):
        raise ValueError("Invalid choices")
    keys = choices + list(remove)
    if not keys:
        return
    categories = sorted({category(key) for key in keys})
    saved = export(profile, path, categories)
    if any(key in FIELDS and key not in saved["preferences"] for key in choices):
        raise ValueError("A custom style must stay local.")
    backup.parent.mkdir(parents=True, exist_ok=True)

    def store(content):
        with NamedTemporaryFile(dir=backup.parent, delete=False) as file:
            staged = Path(file.name)
            try:
                file.write(content)
                file.close()
                staged.replace(backup)
            finally:
                staged.unlink(missing_ok=True)

    previous = backup.read_bytes() if backup.exists() else None
    data = json.dumps(dict(settings=saved, keys=keys))
    store(json.dumps([data, hashlib.sha256(data.encode()).hexdigest()]).encode())
    try:
        apply(profile, path, document, choices, remove=remove)
    except (ValueError, OSError):
        if previous is None:
            backup.unlink(missing_ok=True)
        else:
            store(previous)
        raise


def recover(profile, path, backup, body, before_restore=None):
    if not backup.exists():
        return {"available": False}
    content, checksum = loads(backup.read_text(encoding="utf8"))
    if not isinstance(content, str) or hashlib.sha256(content.encode()).hexdigest() != checksum:
        raise ValueError("Damaged recovery copy")
    data = loads(content)
    saved = data["settings"]
    review = preview(profile, path, saved)
    if review["skipped"]:
        raise ValueError("Unsupported backup")
    old = flatten(saved)
    current = flatten(export(profile, path, [group for group in CATEGORIES if group in saved]))
    changes = [row for row in review["changes"] if row["key"] in data["keys"]]
    remove = [key for key in data["keys"] if key not in old and key in current and key not in FIELDS]
    removed = [dict(key=key, local=current[key], incoming=None) for key in remove]
    result = dict(available=True, connected=before_restore is not None, remote=saved,
                  checksum=checksum, changes=changes + removed)
    if body["action"] == "recover":
        return result
    if result != body.get("reviewed"):
        raise ValueError("Preview recovery again.")
    if body["action"] == "restore":
        if before_restore:
            before_restore(data["keys"])
        apply(profile, path, saved, [row["key"] for row in changes], remove=remove)
    elif body["action"] == "forget":
        backup.unlink()
    return {"available": False}
