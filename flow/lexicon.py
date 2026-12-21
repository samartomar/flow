"""Apply declared corrections after decoding. Plain words remain on disk only."""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Callable, Sequence

from . import fs_safe

#: Where the file lives unless told otherwise. `~` expands on Windows too.
DEFAULT_PATH = Path.home() / ".flow" / "lexicon.txt"

#: A path that cannot exist, for `--no-lexicon`. Pointing the loader at nothing is
#: simpler than threading an enabled flag through the transcriber, and it keeps
#: "no lexicon" and "empty lexicon" the same code path.
NUL_PATH = Path(__file__).resolve().parent / "__no_such_lexicon__"

MAX_TERM_CHARS = 40

TEMPLATE = """\
# Flow corrections apply after recognition. Plain words on their own have no effect.
# Write one correction per line, with the spelling you want on the right.
#   semir -> Samir
#   cube cuttle -> kubectl
#
# Whole words only; the left side ignores case, the right side is written exactly as
# you type it. Changes take effect on the next utterance.
#
# SETTINGS THAT HAVE A VALUE live next door in profile.json - `voice` (which installed
# voice reads replies aloud) and `auto_ask` (true or false: whether a settled converse
# draft asks itself after a pause). Plain JSON, yours to edit, but edit it with Flow
# closed - Flow writes that file too, and the last writer wins.
"""


def entries(text: str) -> tuple[list[str], list[tuple[str, str]]]:
    """Read plain words and corrections separately in file order."""
    seen_terms: set[str] = set()
    seen_wrong: set[str] = set()
    terms: list[str] = []
    corrections: list[tuple[str, str]] = []
    for line in text.splitlines():
        entry = line.split("#", 1)[0].strip()
        if not entry:
            continue
        wrong, arrow, right = entry.partition("->")
        if arrow:
            wrong, right = " ".join(wrong.split()), " ".join(right.split())
            # An identical pair is a no-op, but a case fix is the commonest correction
            # there is — "priya" -> "Priya" — so only an exact match is discarded.
            if not wrong or not right or wrong == right:
                continue
            if len(wrong) > MAX_TERM_CHARS or len(right) > MAX_TERM_CHARS:
                continue
            if wrong.lower() in seen_wrong:
                continue
            seen_wrong.add(wrong.lower())
            corrections.append((wrong, right))
        else:
            entry = " ".join(entry.split())
            if len(entry) > MAX_TERM_CHARS or entry.lower() in seen_terms:
                continue
            seen_terms.add(entry.lower())
            terms.append(entry)
    return terms, corrections


def parse(text: str) -> list[str]:
    """Plain words preserved in existing files."""
    return entries(text)[0]


def pairs(text: str) -> list[tuple[str, str]]:
    """The declared corrections: (what the decoder writes, what to write instead)."""
    return entries(text)[1]


def _compile_corrections(
    corrections: Sequence[tuple[str, str]],
) -> tuple[re.Pattern[str] | None, dict[str, str]]:
    if not corrections:
        return None, {}
    lookup: dict[str, str] = {}
    for wrong, right in corrections:
        key = " ".join(wrong.split()).lower()
        if key:
            lookup.setdefault(key, right)
    if not lookup:
        return None, {}
    # Longest left side first, so a two-word correction is not pre-empted by a one-word
    # one that starts it. `(?<!\w)`/`(?!\w)` rather than `\b`, because both sides come
    # out of a text file and may begin or end with punctuation.
    ordered = sorted(lookup, key=len, reverse=True)
    pattern = re.compile(
        r"(?<!\w)(?:"
        + "|".join(r"\s+".join(re.escape(w) for w in key.split()) for key in ordered)
        + r")(?!\w)",
        re.I,
    )
    return pattern, lookup


def _normalize_spans(spans: Sequence[tuple[int, int]], length: int) -> list[tuple[int, int]]:
    cleaned = sorted((max(0, s), min(length, e)) for s, e in spans if s < e and e > 0 and s < length)
    if not cleaned:
        return []
    merged: list[tuple[int, int]] = [cleaned[0]]
    for s, e in cleaned[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def _substitute_compiled(
    text: str,
    pattern: re.Pattern[str] | None,
    lookup: dict[str, str],
    *,
    protected: Sequence[tuple[int, int]] = (),
    format_unmatched: Callable[[str], str] | None = None,
) -> tuple[str, list[tuple[int, int]]]:
    if not text:
        return text, []
    prot = _normalize_spans(protected, len(text))

    if pattern is None:
        if format_unmatched is None:
            return text, []
        if not prot:
            return format_unmatched(text), []
        parts: list[str] = []
        cursor = 0
        for ps, pe in prot:
            if cursor < ps:
                parts.append(format_unmatched(text[cursor:ps]))
            parts.append(text[ps:pe])
            cursor = pe
        if cursor < len(text):
            parts.append(format_unmatched(text[cursor:]))
        return "".join(parts), []

    parts = []
    out_spans: list[tuple[int, int]] = []
    out_len = 0

    def emit_plain(chunk: str) -> None:
        nonlocal out_len
        if chunk:
            parts.append(chunk)
            out_len += len(chunk)

    def emit_replaced(chunk: str) -> None:
        nonlocal out_len
        parts.append(chunk)
        out_spans.append((out_len, out_len + len(chunk)))
        out_len += len(chunk)

    if format_unmatched is None:
        cursor = 0
        for match in pattern.finditer(text):
            emit_plain(text[cursor:match.start()])
            if any(start < match.end() and match.start() < end for start, end in prot):
                emit_plain(match[0])
            else:
                emit_replaced(lookup[" ".join(match[0].split()).lower()])
            cursor = match.end()
        emit_plain(text[cursor:])
        return "".join(parts), out_spans

    def emit_unprotected_formatted(chunk: str) -> None:
        formatted = format_unmatched(chunk)
        if not formatted:
            return
        sub_cursor = 0
        for m in pattern.finditer(formatted):
            emit_plain(formatted[sub_cursor:m.start()])
            emit_replaced(lookup[" ".join(m[0].split()).lower()])
            sub_cursor = m.end()
        emit_plain(formatted[sub_cursor:])

    def emit_gap(g0: int, g1: int) -> None:
        if g0 >= g1:
            return
        if not prot:
            emit_unprotected_formatted(text[g0:g1])
            return
        cur = g0
        for ps, pe in prot:
            if pe <= cur:
                continue
            if ps >= g1:
                break
            if cur < ps:
                emit_unprotected_formatted(text[cur:ps])
            overlap_end = min(pe, g1)
            emit_plain(text[max(cur, ps):overlap_end])
            cur = overlap_end
        if cur < g1:
            emit_unprotected_formatted(text[cur:g1])

    cursor = 0
    for match in pattern.finditer(text):
        if any(start < match.end() and match.start() < end for start, end in prot):
            continue
        emit_gap(cursor, match.start())
        emit_replaced(lookup[" ".join(match[0].split()).lower()])
        cursor = match.end()
    emit_gap(cursor, len(text))
    return "".join(parts), out_spans


def substitute_with_spans(
    text: str,
    corrections: Sequence[tuple[str, str]],
    *,
    protected: Sequence[tuple[int, int]] = (),
    format_unmatched: Callable[[str], str] | None = None,
) -> tuple[str, list[tuple[int, int]]]:
    """Apply declared corrections and return `(result, matched_output_spans)`.

    Each span in `matched_output_spans` is the `(start, end)` character range in the
    returned string that came from a user-declared correction, so downstream
    post-processors (such as `flow.dev_vocab`) never overwrite user choices.
    """
    pattern, lookup = _compile_corrections(corrections)
    return _substitute_compiled(
        text, pattern, lookup, protected=protected, format_unmatched=format_unmatched,
    )


def substitute(text: str, corrections: Sequence[tuple[str, str]], *,
               protected: Sequence[tuple[int, int]] = (),
               format_unmatched: Callable[[str], str] | None = None) -> str:
    """Apply declared corrections to one line of decoded text.

    One pass, all corrections at once. Applying them in sequence would let a rewritten
    word be rewritten again by a later line — `a -> b` followed by `b -> c` turning "a"
    into "c" — which makes the file's meaning depend on line order in a way nobody
    typing it intends, and makes a cycle non-terminating.
    """
    return substitute_with_spans(
        text, corrections, protected=protected, format_unmatched=format_unmatched,
    )[0]


def ensure(path: Path | str) -> bool:
    """Write the template if there is no file yet. True if it wrote one.

    Never overwrites: the file is the user's, and the second thing they do with it is
    delete these comments. The parent is created too — `~/.flow` exists as soon as
    anything has been calibrated or learned, but a first run has neither.
    """
    path = Path(path)
    if os.path.lexists(path):
        if fs_safe.is_link(path):
            raise OSError("Refusing symlinked lexicon")
        return False
    fs_safe.atomic_write_private(path, TEMPLATE)
    return True


def append_pair(path: Path | str, wrong: str, right: str) -> str:
    """Add one `wrong -> right` line. "" if it went in, otherwise the reason.

    Append only, keeping the original bytes and order.

    A missing file is created from the template first, because the alternative is a file
    containing one arrow and none of the explanation of what an arrow is.
    """
    wrong, right = " ".join(wrong.split()), " ".join(right.split())
    why = _unwritable(wrong) or _unwritable(right)
    if why:
        return why
    if wrong == right:
        return "the two sides are the same"
    path = Path(path)
    try:
        ensure(path)
        text = fs_safe.open_read_nofollow(path).decode("utf-8", "replace")
    except (OSError, ValueError) as exc:
        return f"could not open {path}: {exc}"
    _, corrections = entries(text)
    if wrong.lower() in {w.lower() for w, _r in corrections}:
        return f"there is already a correction for {wrong}"
    return _append(path, text, f"{wrong} -> {right}")


def _unwritable(text: str) -> str:
    """Why `text` cannot be one side of a line in this file, or "" when it can.

    A `#` would start a comment and an arrow would start a correction, so either would
    make the line mean something other than what was typed; the length is the file's own
    per-entry cap, which `entries` enforces by dropping the line silently.
    """
    if not text:
        return "type a word first"
    if "#" in text or "->" in text:
        return "a word cannot contain # or ->"
    if len(text) > MAX_TERM_CHARS:
        return f"keep it under {MAX_TERM_CHARS} characters"
    return ""


def _append(path: Path, text: str, line: str) -> str:
    # A file whose last line has no newline would otherwise be joined to this one, and
    # `term-> right` is a different entry from either of the two it was made of.
    lead = "" if not text or text.endswith("\n") else "\n"
    try:
        if fs_safe.is_link(path):
            raise OSError("Refusing symlinked lexicon")
        fs_safe.ensure_private_dir(path.parent)
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags, 0o600)
        fd_owned = False
        try:
            if os.name == "posix":
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fd_owned = True
                fh.write(f"{lead}{line}\n")
        finally:
            if not fd_owned:
                os.close(fd)
    except OSError as exc:
        return f"could not write {path}: {exc}"
    return ""


def remove_entry(path: Path | str, *, term: str | None = None,
                 wrong: str | None = None, expected_right: str | None = None) -> str:
    """Take one entry out of the file, on an explicit tap. "" once it is gone, else why not.

    The second thing Flow may do to this file after creating it, and held to the first
    one's discipline (decisions.md 2026-09-22): only when the person asks, in Flow Home,
    about one entry they can see; only the lines that *are* that entry; and every other
    byte back exactly as it was — comments, blank lines, order, line endings, a missing
    newline at the end. A comment on the same line as the entry goes with it, because it
    was about the entry.

    `term` names a plain word, `wrong` a correction by its left side — matched
    the way `entries` matches them, case-insensitively — and every line that would read
    as that entry is removed, so it is gone rather than shadowed by a duplicate.
    Undo passes `expected_right` to remove only a single unchanged, freshly added line.
    """
    if (term is None) == (wrong is None):
        raise ValueError("name a term or a correction, not both")
    path = Path(path)
    try:
        text = fs_safe.open_read_nofollow(path).decode("utf-8")
    except FileNotFoundError:
        return "there is no lexicon file yet"
    except (OSError, UnicodeDecodeError) as exc:
        return f"could not read {path} safely - edit it by hand ({exc})"
    key = " ".join((term if term is not None else wrong).split()).lower()
    kept: list[str] = []
    removed = 0
    for line in text.splitlines(keepends=True):
        entry = " ".join(line.split("#", 1)[0].split())
        left, arrow, _right = entry.partition("->")
        if term is not None and entry and not arrow and entry.lower() == key:
            removed += 1
            continue
        if wrong is not None and arrow and " ".join(left.split()).lower() == key:
            if expected_right is not None and (removed or line.rstrip("\r\n") != f"{wrong} -> {expected_right}"):
                return "The correction changed. Check your dictionary before removing it."
            removed += 1
            continue
        kept.append(line)
    if not removed:
        return "that entry is not in the file"
    try:
        fs_safe.atomic_write_private(path, "".join(kept))
    except OSError as exc:
        return f"could not write {path}: {exc}"
    return ""


class Lexicon:
    """A lexicon file, re-read when it changes.

    Checked by mtime on every decode: a `stat` is microseconds against a decode of
    hundreds of milliseconds, and it means a user can add a name mid-session and have
    the next utterance pick it up.
    """

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self._terms: list[str] = []
        self._pairs: list[tuple[str, str]] = []
        self._compiled: tuple[re.Pattern[str] | None, dict[str, str]] = (None, {})
        self._stamp: tuple[int, int] | None = None
        self._lock = threading.Lock()

    def terms(self) -> list[str]:
        with self._lock:
            self._refresh()
            return list(self._terms)

    def pairs(self) -> list[tuple[str, str]]:
        with self._lock:
            self._refresh()
            return list(self._pairs)

    def _get_compiled(self) -> tuple[re.Pattern[str] | None, dict[str, str]]:
        with self._lock:
            self._refresh()
            return self._compiled

    def apply(self, text: str) -> str:
        """The decoded text with this file's corrections applied.

        The substitution runs outside the lock: it is a regex over an utterance, and
        the lock exists to keep two threads from re-reading the file at once, not to
        serialise work on a string nobody else can see.
        """
        pattern, lookup = self._get_compiled()
        return _substitute_compiled(text, pattern, lookup)[0]

    def apply_with_spans(
        self,
        text: str,
        *,
        protected: Sequence[tuple[int, int]] = (),
        format_unmatched: Callable[[str], str] | None = None,
    ) -> tuple[str, list[tuple[int, int]]]:
        """Apply this file's corrections and return `(text, protected_output_spans)`."""
        pattern, lookup = self._get_compiled()
        return _substitute_compiled(
            text, pattern, lookup, protected=protected, format_unmatched=format_unmatched,
        )

    def _refresh(self) -> None:
        try:
            st = self.path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            # No file is the normal case, not an error: Flow works without one.
            if self._stamp is not None:
                self._terms, self._pairs, self._compiled, self._stamp = [], [], (None, {}), None
            return
        if stamp == self._stamp:
            return
        try:
            text = fs_safe.open_read_nofollow(self.path).decode("utf-8", "replace")
        except (OSError, ValueError):
            return  # mid-write, or a permissions blip; keep the previous terms
        self._terms, self._pairs = entries(text)
        self._compiled = _compile_corrections(self._pairs)
        self._stamp = stamp
