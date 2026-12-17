"""Apply declared corrections after decoding. Plain words remain on disk only."""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Callable, Sequence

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
            wrong, right = wrong.strip(), right.strip()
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


def substitute_with_spans(
    text: str,
    corrections: Sequence[tuple[str, str]],
    *,
    protected: Sequence[tuple[int, int]] = (),
) -> tuple[str, list[tuple[int, int]]]:
    """Apply declared corrections and return `(result, matched_output_spans)`.

    Each span in `matched_output_spans` is the `(start, end)` character range in the
    returned string that came from a user-declared correction, so downstream
    post-processors (such as `flow.dev_vocab`) never overwrite user choices.
    """
    if not text or not corrections:
        return text, []
    lookup: dict[str, str] = {}
    for wrong, right in corrections:
        lookup.setdefault(" ".join(wrong.split()).lower(), right)

    def phrase(wrong: str) -> str:
        return r"\s+".join(re.escape(w) for w in wrong.split())

    ordered = sorted(lookup, key=len, reverse=True)
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(phrase(w) for w in ordered) + r")(?!\w)", re.I)

    parts: list[str] = []
    out_spans: list[tuple[int, int]] = []
    out_len = 0
    cursor = 0
    for match in pattern.finditer(text):
        prefix = text[cursor:match.start()]
        parts.append(prefix)
        out_len += len(prefix)
        if any(start < match.end() and match.start() < end for start, end in protected):
            piece = match[0]
            parts.append(piece)
            out_len += len(piece)
        else:
            piece = lookup[" ".join(match[0].split()).lower()]
            parts.append(piece)
            out_spans.append((out_len, out_len + len(piece)))
            out_len += len(piece)
        cursor = match.end()
    parts.append(text[cursor:])
    return "".join(parts), out_spans


def substitute(text: str, corrections: Sequence[tuple[str, str]], *,
               protected: Sequence[tuple[int, int]] = (),
               format_unmatched: Callable[[str], str] | None = None) -> str:
    """Apply declared corrections to one line of decoded text.

    One pass, all corrections at once. Applying them in sequence would let a rewritten
    word be rewritten again by a later line — `a -> b` followed by `b -> c` turning "a"
    into "c" — which makes the file's meaning depend on line order in a way nobody
    typing it intends, and makes a cycle non-terminating.

    Longest left side first, so a two-word correction is not pre-empted by a one-word
    one that starts it. `(?<!\\w)`/`(?!\\w)` rather than `\\b`, because both sides come
    out of a text file and may begin or end with punctuation, where `\\b` means the
    opposite of what is wanted.
    """
    if not text or not corrections:
        return format_unmatched(text) if format_unmatched else text
    lookup: dict[str, str] = {}
    for wrong, right in corrections:
        lookup.setdefault(" ".join(wrong.split()).lower(), right)
    # Whitespace inside a phrase is matched loosely: `normalise` has collapsed runs by
    # the time this runs, but a correction is worth applying to text that did not come
    # through it.
    def phrase(wrong: str) -> str:
        return r"\s+".join(re.escape(w) for w in wrong.split())

    ordered = sorted(lookup, key=len, reverse=True)
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(phrase(w) for w in ordered) + r")(?!\w)", re.I)

    def replacement(match: re.Match) -> str:
        if any(start < match.end() and match.start() < end for start, end in protected):
            return match[0]
        return lookup[" ".join(match[0].split()).lower()]

    if format_unmatched is None:
        return pattern.sub(replacement, text)

    # Spoken matches own their spans. Only remaining speech can be formatted
    # and matched in its written form. Never look inside a replacement.
    def written(span: str) -> str:
        return pattern.sub(replacement, format_unmatched(span))

    parts = []
    start = 0
    for match in pattern.finditer(text):
        parts.extend((written(text[start:match.start()]), replacement(match)))
        start = match.end()
    parts.append(written(text[start:]))
    return "".join(parts)


def ensure(path: Path | str) -> bool:
    """Write the template if there is no file yet. True if it wrote one.

    Never overwrites: the file is the user's, and the second thing they do with it is
    delete these comments. The parent is created too — `~/.flow` exists as soon as
    anything has been calibrated or learned, but a first run has neither.
    """
    path = Path(path)
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TEMPLATE, encoding="utf-8")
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
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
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
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{lead}{line}\n")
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
        with path.open(encoding="utf-8", newline="") as fh:
            text = fh.read()
    except FileNotFoundError:
        return "there is no lexicon file yet"
    except (OSError, UnicodeDecodeError) as exc:
        return f"could not read {path} safely - edit it by hand ({exc})"
    key = (term if term is not None else wrong).strip().lower()
    kept: list[str] = []
    removed = 0
    for line in text.splitlines(keepends=True):
        entry = line.split("#", 1)[0].strip()
        left, arrow, _right = entry.partition("->")
        if term is not None and entry and not arrow and entry.lower() == key:
            removed += 1
            continue
        if wrong is not None and arrow and left.strip().lower() == key:
            if expected_right is not None and (removed or line.rstrip("\r\n") != f"{wrong} -> {expected_right}"):
                return "The correction changed. Check your dictionary before removing it."
            removed += 1
            continue
        kept.append(line)
    if not removed:
        return "that entry is not in the file"
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="") as fh:
            fh.write("".join(kept))
        tmp.replace(path)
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
        self._stamp: tuple[float, int] | None = None
        self._lock = threading.Lock()

    def terms(self) -> list[str]:
        with self._lock:
            self._refresh()
            return list(self._terms)

    def pairs(self) -> list[tuple[str, str]]:
        with self._lock:
            self._refresh()
            return list(self._pairs)

    def apply(self, text: str) -> str:
        """The decoded text with this file's corrections applied.

        The substitution runs outside the lock: it is a regex over an utterance, and
        the lock exists to keep two threads from re-reading the file at once, not to
        serialise work on a string nobody else can see.
        """
        return substitute(text, self.pairs())

    def apply_with_spans(self, text: str) -> tuple[str, list[tuple[int, int]]]:
        """Apply this file's corrections and return `(text, protected_output_spans)`."""
        return substitute_with_spans(text, self.pairs())

    def _refresh(self) -> None:
        try:
            st = self.path.stat()
            stamp = (st.st_mtime, st.st_size)
        except OSError:
            # No file is the normal case, not an error: Flow works without one.
            if self._stamp is not None:
                self._terms, self._pairs, self._stamp = [], [], None
            return
        if stamp == self._stamp:
            return
        try:
            text = self.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return  # mid-write, or a permissions blip; keep the previous terms
        self._terms, self._pairs = entries(text)
        self._stamp = stamp
