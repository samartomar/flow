"""What Flow handed over and what it was asked — kept on this PC when, and only when,
somebody chose to keep it (decisions.md 2026-09-23, "History").

**Opt-in, and the choice is never made for anybody.** decisions.md 2026-08-03 part 3
settled that the words are never stored, and named its own reopen: "if quit-loss actually
bites someone, the next shape is an opt-in on-disk history, never a default one". Flow Home
is where somebody can finally see what they said (decisions.md 2026-09-22, decision 3), so
this is that shape. `Profile.history` starts as None — not chosen — and not chosen keeps
nothing, exactly as "off" does. The History page asks with nothing preselected; the first
run will ask the same question the same way.

**One file, five kinds.** What a Send handed over (dictated, or refined by the agent CLI),
what the speech filter set aside, and both halves of an Ask. One file rather than two
because one choice governs all of it. Optional playback is kept separately in bounded
memory until disabled or quit. Only an explicit export writes a WAV file.

**Written off the session's thread.** A Send ends in a paste on the UI thread, and the
2026-08-15 measurement that moved `profile.save()` off that frame applies here with more
force: an append is a file open, and a rewrite is the whole file. So the session only ever
enqueues, and one writer thread owns the list and the file. Flow Home's reads go through
the same queue, which is what makes a page that was just told "deleted" unable to show the
entry again.

**Nothing here decides what is worth keeping.** The session says what happened; this
module keeps it, bounds it by age and by count, and forgets it when asked. Every write is
an explicit act of somebody who chose "keep" — the same line `flow/notes.py` draws for the
notes file, drawn once more.
"""

from __future__ import annotations

import json
import math
import os
import queue
import re
import secrets
import threading
import time
import traceback
import wave
from collections import OrderedDict
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import SAMPLE_RATE

# Mono, signed 16-bit PCM. Never include these bytes in an entry or writer queue.
# Persisted as individual 0o600 WAV files beside history.jsonl for up to 7 days.
PLAYBACK_BYTES = 250 * 1024 * 1024
PLAYBACK_COUNT = 2000
PLAYBACK_RAM_BYTES = 32 * 1024 * 1024
AUDIO_RETENTION_DAYS = 7
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")

#: Beside the profile, in the folder that already holds everything Flow knows about
#: somebody — the Settings page's "Settings folder" button opens it.
DEFAULT_PATH = Path.home() / ".flow" / "history.jsonl"

#: The two answers to "keep a history?". Not chosen is neither, and keeps nothing.
KEEP = "keep"
OFF = "off"
CHOICES = (KEEP, OFF)

#: How long an entry is kept. Thirty days is what the canvas drew and what the first run
#: will offer; a week and a quarter are the two other answers people give when asked.
DAYS = (7, 30, 90)
DAYS_DEFAULT = 30

#: What an entry is.
DICTATED = "dictated"
REFINED = "refined"
SET_ASIDE = "set_aside"
ASKED = "asked"
ANSWERED = "answered"
KINDS = (DICTATED, REFINED, SET_ASIDE, ASKED, ANSWERED)
#: The History page's kinds, and the two of them that went somewhere.
DICTATION = (DICTATED, REFINED, SET_ASIDE)
HANDED = (DICTATED, REFINED)
#: The Conversations page's kinds.
ASK = (ASKED, ANSWERED)

#: A ceiling under the age limit, for the person who dictates all day for ninety days:
#: the file is read whole at launch, and a bound is what keeps that a fraction of a
#: second forever. Twenty thousand is two hundred handovers a day for a quarter.
MAX_ENTRIES = 20_000

#: What one entry's text may carry. An Ask answer can run to sixty lines, so this is
#: generous; it exists to stop one pathological paste from being the whole file.
MAX_TEXT = 20_000

#: How long a Flow Home request waits on the writer before it says so. The writer's
#: slowest honest job is rewriting the whole file, which is milliseconds.
CALL_WAIT_SEC = 2.0

#: How long a repeat of the same set-aside words is folded into the one before it. The
#: filter's commonest catch is Whisper writing "Thank you." at the end of a hold, and a
#: page with that line twelve times is a page nobody reads down.
SET_ASIDE_REPEAT_SEC = 120.0

#: The fields an entry may carry beyond its four, and the type each must have. Anything
#: else in a line is dropped on load — a hand edit can add a field, and this is what
#: stops it from reaching the page.
_FIELDS: dict[str, type | tuple[type, ...]] = {
    "app": str,        # the executable a Send pasted into, as inject names it
    "words": int,
    "how": str,        # "pasted", "copied" or "not pasted"; a paste changed by voice
                       # after it landed is "pasted, then changed", and one taken back
                       # whole is "taken back" (decisions.md 2026-09-23)
    "note": str,       # what went wrong, when something did
    "heard": str,      # a refined entry: the words before the CLI shaped them
    "native_id": str,
    "implemented": bool,
    "plan_ready": bool,
    "cli": str,        # which agent CLI answered or refined, as it reported itself
    "secs": (int, float),
    "reason": str,     # a set-aside entry: why the filter took it
    "conv": str,       # an Ask entry: which conversation
    "ws": str,         # an Ask entry: the workspace it was grounded in
    "via": str,        # an asked entry: "voice" or "typed"
    "screen": str,     # an asked entry: the app whose window went with it as a
                       # screenshot. The picture itself is never kept, nor the title
    "failed": str,     # an answered entry with no answer: what the CLI said instead
    "fixed": bool,     # the text was corrected here after it was kept
    "outcome": str,    # the person's result, including cancelled and kept_as_said
    "last_phrase": int,  # suffix length for Paste last after a hands-free session
    "style": str,      # a refined entry: the chosen style's name
    "corrected": str,  # the words after Flow's own corrections, before an agent or landing
    "word_scores": list,  # raw ASR words with token log-probs or word confidences
}

OUTCOMES = {"dictated", "refined", "asked", "set_aside", "not_pasted", "cancelled",
            "kept_as_said"}

REWRITE_DEBOUNCE_SEC = 0.2
_UNSET = object()


def retry_sharing(fn):
    """Retry brief Windows sharing/access violations (winerror 5 or 32) with backoff."""
    for delay in (0.04, 0.08, 0.16, None):
        try:
            return fn()
        except OSError as exc:
            if delay is None or getattr(exc, "winerror", None) not in (5, 32):
                raise
            time.sleep(delay)


def _read_opener(name, flags):
    flags |= getattr(os, "O_NOFOLLOW", 0)
    return os.open(name, flags)


def _append_opener(name, flags):
    flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(name, flags, 0o600)
    if os.name == "posix" and hasattr(os, "fchmod"):
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            os.close(fd)
            raise
    return fd


def _clean_word_scores(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    clean = []
    for item in value[:4000]:
        if not isinstance(item, dict):
            continue
        word, score, scale = item.get("word"), item.get("score"), item.get("scale")
        if (not isinstance(word, str) or not word.strip() or len(word) > 200
                or isinstance(score, bool) or not isinstance(score, (int, float))
                or not math.isfinite(score) or scale not in ("token", "word")):
            continue
        clean.append({"word": word.strip(), "score": score, "scale": scale})
    return clean


def _clean_field(key: str, value):
    if value is None or key not in _FIELDS:
        return _UNSET
    wanted = _FIELDS[key]
    if isinstance(value, bool) and wanted is not bool:
        return _UNSET
    if not isinstance(value, wanted):
        return _UNSET
    if isinstance(value, float) and not math.isfinite(value):
        return _UNSET
    if key == "word_scores":
        return _clean_word_scores(value)
    if key == "outcome" and value not in OUTCOMES:
        return _UNSET
    return _cut(value) if isinstance(value, str) else value


def _apply_changes(entry: dict, changes: dict) -> None:
    for key, value in changes.items():
        if key == "text":
            if isinstance(value, str):
                entry["text"] = _cut(value)
        else:
            cleaned = _clean_field(key, value)
            if cleaned is not _UNSET:
                entry[key] = cleaned


def new_id() -> str:
    """Twelve hex characters: unique enough for one person's ninety days."""
    return secrets.token_hex(6)


def _cut(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


def make_entry(kind: str, text: str, *, at: float | None = None, **fields) -> dict:
    """One record, as the file and both pages read it. Empty fields are left out.

    Made here rather than inside `History` because the session keeps the conversation
    on screen in memory whether or not history is kept, and one shape for both is what
    lets the Conversations page draw them the same way.
    """
    entry = {"id": new_id(), "at": round(time.time() if at is None else at, 3),
             "kind": kind, "text": _cut((text or "").strip())}
    for key, value in fields.items():
        if value is None or value == "" or key not in _FIELDS:
            continue
        if key == "word_scores":
            value = _clean_word_scores(value)
        if key == "outcome" and value not in OUTCOMES:
            continue
        entry[key] = _cut(value) if isinstance(value, str) else value
    return entry


def _valid(raw) -> dict | None:
    """A line of the file as an entry, or None. Never raises.

    Judged the way `profile.py` judges its fields — "is this usable as what it claims to
    be", never "can it be coerced into one" — because this file is plain text in a folder
    people open, and a hand edit must cost the line it broke rather than the page.
    """
    if not isinstance(raw, dict):
        return None
    ident, at, kind, text = raw.get("id"), raw.get("at"), raw.get("kind"), raw.get("text")
    if not isinstance(ident, str) or not 0 < len(ident) <= 32:
        return None
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at):
        return None
    if kind not in KINDS or not isinstance(text, str):
        return None
    entry = {"id": ident, "at": at, "kind": kind, "text": _cut(text)}
    for key, wanted in _FIELDS.items():
        value = raw.get(key)
        if value is None:
            continue
        # `True` is an `int` in Python; a count or a duration that is a boolean is a
        # wrong type, not the number 1.
        if isinstance(value, bool) and wanted is not bool:
            continue
        if not isinstance(value, wanted):
            continue
        if isinstance(value, float) and not math.isfinite(value):
            continue
        if key == "word_scores":
            value = _clean_word_scores(value)
        if key == "outcome" and value not in OUTCOMES:
            continue
        entry[key] = _cut(value) if isinstance(value, str) else value
    return entry


def answers_by_question(entries: list[dict]) -> dict[str, str]:
    """Pair a newest-first snapshot before filtering or paginating its questions."""
    replies = {}
    pending = {}
    for entry in entries:
        conv = entry.get("conv")
        if not conv:
            continue
        if entry["kind"] == ANSWERED:
            pending[conv] = entry["text"]
        elif entry["kind"] == ASKED and conv in pending:
            replies[entry["id"]] = pending.pop(conv)
    return replies


def matches(entry: dict, query: str) -> bool:
    if not query:
        return True
    q = query.casefold()
    return any(q in str(entry.get(key, "")).casefold() for key in ("text", "heard", "app"))


class History:
    """The kept entries, oldest first, and the file they live in."""

    def __init__(self, path: Path | str | None = None, profile=None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self.audio_dir = self.path.with_name("audio")
        #: Where the choice and the retention live. None — `--no-profile` — has nowhere
        #: to have made a choice, so it keeps nothing, which is what the flag promises.
        self.profile = profile
        self._items: list[dict] = []
        # Writer-only state. Keep the individual paste boundaries for voice
        # corrections, without storing another copy of the words or audio.
        self._active_run = None
        self._run_parts: dict[str, int] = {}
        self._audio_lock = threading.Lock()
        self._audio: OrderedDict[str, bytes] = OrderedDict()
        self._audio_sizes: OrderedDict[str, int] = OrderedDict()
        self._pending_audio: set[str] = set()
        self._audio_epoch = object()
        self._ops: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self._dirty: bool = False
        self._dirty_deadline: float | None = None
        #: Keeping stops for the rest of this launch without changing the choice: the
        #: Pause button, for the minute somebody is about to dictate a password.
        self._paused = False
        #: What went wrong the last time the file was read or written, or "". The page
        #: says it, because a history that silently stopped saving is the P2 failure in
        #: a new place.
        self.error = ""
        #: Lines of the file that could not be read, and were left out.
        self.unreadable = 0
        #: The newest entry that went somewhere, for Paste last after a restart. Set on
        #: the writer thread and read on the UI thread; one assignment, never mutated.
        self.newest: dict | None = None
        if self.choice == KEEP:
            if getattr(self.profile, "keep_audio_session", False) is True:
                self._scan_audio_dir()
            # Read at launch, on the writer, so the first Send never waits on it.
            self._start()
        elif self.choice == OFF:
            self._sweep()

    # -- the choice ----------------------------------------------------------------

    @property
    def choice(self) -> str:
        """"keep", "off", or "" for not chosen yet."""
        value = getattr(self.profile, "history", None) if self.profile is not None else None
        return value if value in CHOICES else ""

    @property
    def days(self) -> int:
        value = getattr(self.profile, "history_days", DAYS_DEFAULT) \
            if self.profile is not None else DAYS_DEFAULT
        return value if value in DAYS else DAYS_DEFAULT

    @property
    def paused(self) -> bool:
        return self._paused

    @paused.setter
    def paused(self, value: bool) -> None:
        self.set_paused(bool(value))

    def set_paused(self, paused: bool) -> None:
        paused = bool(paused)
        with self._audio_lock:
            self._paused = paused
            if paused:
                self._clear_audio()

    @property
    def keeping(self) -> bool:
        return self.choice == KEEP and not self._paused

    @property
    def playback_epoch(self) -> object | None:
        # An old decode must not become eligible after an off/on round trip.
        if self.keeping and getattr(self.profile, "keep_audio_session", False) is True:
            return self._audio_epoch
        return None

    def set_playback(self, enabled: bool) -> None:
        with self._audio_lock:
            self.profile.keep_audio_session = enabled
            if not enabled:
                self._clear_audio()

    def clear_playback(self) -> None:
        """Forget recordings on pause or wipe while preserving the preference."""
        with self._audio_lock:
            self._clear_audio()

    def _audio_path(self, entry_id: str) -> Path | None:
        if not isinstance(entry_id, str) or not _SAFE_ID.fullmatch(entry_id):
            return None
        return self.audio_dir / f"{entry_id}.wav"

    def _audio_retention_seconds(self) -> float:
        return min(self.days, AUDIO_RETENTION_DAYS) * 86400.0

    def _write_wav(self, entry_id: str, pcm: bytes) -> None:
        target = self._audio_path(entry_id)
        if target is None or not pcm:
            return
        tmp = None
        try:
            if self.audio_dir.is_symlink():
                return
            self.audio_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            with NamedTemporaryFile(
                mode="wb", dir=self.audio_dir,
                prefix=f".{entry_id}.", suffix=".tmp", delete=False,
            ) as fh:
                tmp = Path(fh.name)
                if os.name == "posix":
                    os.fchmod(fh.fileno(), 0o600)
                with wave.open(fh, "wb") as out:
                    out.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
                    out.writeframes(pcm)
            retry_sharing(lambda: tmp.replace(target))
        except OSError as exc:
            if tmp is not None:
                try:
                    retry_sharing(lambda: tmp.unlink(missing_ok=True))
                except OSError:
                    pass
            self.error = f"could not save audio for {entry_id}: {exc}"
        except BaseException:
            if tmp is not None:
                try:
                    retry_sharing(lambda: tmp.unlink(missing_ok=True))
                except OSError:
                    pass
            raise

    def _read_wav(self, path: Path) -> bytes | None:
        if path.is_symlink():
            return None
        try:
            with open(path, "rb", opener=_read_opener) as fh:
                with wave.open(fh, "rb") as wav:
                    if (wav.getnchannels() != 1
                            or wav.getsampwidth() != 2
                            or wav.getframerate() != SAMPLE_RATE):
                        return None
                    frames = wav.readframes(wav.getnframes())
                    return frames if frames else None
        except (OSError, wave.Error, EOFError):
            return None

    def _unlink_audio_files(self, entry_ids) -> None:
        for entry_id in entry_ids:
            path = self._audio_path(entry_id)
            if path is None or path.is_symlink():
                continue
            try:
                retry_sharing(lambda p=path: p.unlink(missing_ok=True))
            except OSError:
                pass

    def _wipe_audio_dir(self) -> None:
        if not self.audio_dir.is_dir() or self.audio_dir.is_symlink():
            return
        try:
            entries = list(self.audio_dir.iterdir())
        except OSError:
            return
        for item in entries:
            if item.is_symlink():
                continue
            if item.suffix in (".wav", ".tmp"):
                try:
                    retry_sharing(lambda p=item: p.unlink(missing_ok=True))
                except OSError:
                    pass

    def _trim_ram_audio(self) -> None:
        ram = sum(map(len, self._audio.values()))
        while self._audio and ram > PLAYBACK_RAM_BYTES:
            _, old = self._audio.popitem(last=False)
            ram -= len(old)

    def _scan_audio_dir(self) -> None:
        if not self.audio_dir.is_dir() or self.audio_dir.is_symlink():
            return
        cutoff = time.time() - self._audio_retention_seconds()
        found: list[tuple[float, str, int]] = []
        expired: list[str] = []
        try:
            items = list(self.audio_dir.iterdir())
        except OSError:
            return
        for item in items:
            if item.is_symlink():
                continue
            if item.suffix == ".tmp":
                try:
                    retry_sharing(lambda p=item: p.unlink(missing_ok=True))
                except OSError:
                    pass
                continue
            if item.suffix != ".wav":
                continue
            entry_id = item.stem
            if not _SAFE_ID.fullmatch(entry_id):
                continue
            try:
                st = item.stat()
            except OSError:
                continue
            if st.st_mtime < cutoff:
                expired.append(entry_id)
                continue
            found.append((st.st_mtime, entry_id, max(0, st.st_size - 44)))
        if expired:
            self._unlink_audio_files(expired)
        found.sort(key=lambda row: (row[0], row[1]))
        evicted: list[str] = []
        with self._audio_lock:
            self._audio_sizes.clear()
            total = 0
            for _mtime, entry_id, size in found:
                if size <= 0 or size > PLAYBACK_BYTES:
                    evicted.append(entry_id)
                    continue
                self._audio_sizes[entry_id] = size
                total += size
                while len(self._audio_sizes) > PLAYBACK_COUNT or total > PLAYBACK_BYTES:
                    old_id, old_size = self._audio_sizes.popitem(last=False)
                    total -= old_size
                    self._audio.pop(old_id, None)
                    evicted.append(old_id)
        if evicted:
            self._unlink_audio_files(evicted)

    def _clear_audio(self) -> None:
        self._audio_epoch = object()
        self._audio.clear()
        self._audio_sizes.clear()
        self._pending_audio.clear()
        self._wipe_audio_dir()

    def playable_ids(self) -> set[str]:
        with self._audio_lock:
            return set(self._audio_sizes) if self.playback_epoch is not None else set()

    def audio(self, entry_id: str) -> bytes | None:
        with self._audio_lock:
            if self.playback_epoch is None or entry_id not in self._audio_sizes:
                return None
            cached = self._audio.get(entry_id)
            if cached is not None:
                self._audio.move_to_end(entry_id)
                return cached
            epoch = self._audio_epoch
        path = self._audio_path(entry_id)
        pcm = self._read_wav(path) if path is not None else None
        with self._audio_lock:
            if self._audio_epoch is not epoch or entry_id not in self._audio_sizes:
                return None
            if pcm is None:
                self._audio_sizes.pop(entry_id, None)
                return None
            self._audio[entry_id] = pcm
            self._audio.move_to_end(entry_id)
            self._audio_sizes[entry_id] = len(pcm)
            self._trim_ram_audio()
            return pcm

    def audio_clips(self, days: int = AUDIO_RETENTION_DAYS) -> list[tuple[dict, Path]]:
        """Return (entry, wav_path) pairs for kept HANDED entries within `days`."""
        if not self.keeping or getattr(self.profile, "keep_audio_session", False) is not True:
            return []
        cutoff = time.time() - max(1, days) * 86400.0
        entries = self.entries(kinds=HANDED)
        playable = self.playable_ids()
        out: list[tuple[dict, Path]] = []
        for entry in entries:
            if entry["at"] < cutoff or entry["id"] not in playable:
                continue
            path = self._audio_path(entry["id"])
            if path is not None and not path.is_symlink() and path.is_file():
                out.append((entry, path))
        return out

    def _discard_audio(self, entries):
        ids = [entry["id"] for entry in entries]
        if not ids:
            return
        with self._audio_lock:
            for entry_id in ids:
                self._audio.pop(entry_id, None)
                self._audio_sizes.pop(entry_id, None)
                self._pending_audio.discard(entry_id)
        self._unlink_audio_files(ids)

    # -- the session's side: enqueue, never wait -----------------------------------

    def keep(self, entry: dict | None, *, handsfree_run=None) -> bool:
        """Keep `entry` if history is being kept. True if it was queued."""
        if not entry or not self.keeping:
            return False
        self._start()
        self._ops.put((self._append, (dict(entry), handsfree_run), None))
        return True

    def add(self, kind: str, text: str, *, playback=None, handsfree_run=None, **fields) -> dict | None:
        """Make an entry and keep it. None when nothing is being kept."""
        if not self.keeping:
            return None
        entry = make_entry(kind, text, **fields)
        if not entry["text"] and kind != ANSWERED:
            return None
        evicted: list[str] = []
        if kind in HANDED and playback:
            epoch, pcm = playback
            with self._audio_lock:
                if epoch is not None and epoch is self.playback_epoch and 0 < len(pcm) <= PLAYBACK_BYTES:
                    self._audio[entry["id"]] = pcm
                    self._audio_sizes[entry["id"]] = len(pcm)
                    self._pending_audio.add(entry["id"])
                    total = sum(self._audio_sizes.values())
                    while len(self._audio_sizes) > PLAYBACK_COUNT or total > PLAYBACK_BYTES:
                        old_id, old_size = self._audio_sizes.popitem(last=False)
                        total -= old_size
                        self._audio.pop(old_id, None)
                        self._pending_audio.discard(old_id)
                        evicted.append(old_id)
                    self._trim_ram_audio()
        if evicted:
            self._unlink_audio_files(evicted)
        if not self.keep(entry, handsfree_run=handsfree_run):
            self._discard_audio([entry])
        return entry

    def revise(self, entry_id: str, **changes) -> bool:
        """`update`, queued rather than waited on: the session's side of it.

        A paste corrected by voice changes the words its entry kept (decisions.md
        2026-09-23, "Correcting a Type paste"), and the session must not wait on a disk
        to say so — the keystroke is what somebody is waiting on. Behind the entry's own
        `keep` on the same queue, so the entry is there by the time this runs. True if
        it was queued.
        """
        if not entry_id or self.choice != KEEP:
            return False
        self._start()

        def change() -> None:
            if self.choice != KEEP:
                return
            if entry_id in self._run_parts and len(self._run_parts) > 1:
                self._revise_phrase(entry_id, changes)
                return
            new_text = changes.get("text")
            if entry_id in self._run_parts and isinstance(new_text, str):
                self._run_parts[entry_id] = len(_cut(new_text))
            for e in self._items:
                if e["id"] == entry_id:
                    _apply_changes(e, changes)
                    self._mark_dirty()
                    return

        self._ops.put((change, (), None))
        return True

    # -- Flow Home's side: ask the writer and wait ---------------------------------

    def entries(self, kinds=None, *, query: str = "", limit: int | None = None) -> list[dict]:
        """Kept entries, newest first."""
        if self.choice != KEEP or (limit is not None and limit <= 0):
            return []

        def read() -> list[dict]:
            self._prune()
            out = []
            for e in reversed(self._items):
                if (kinds is None or e["kind"] in kinds) and matches(e, query):
                    out.append(dict(e))
                    if limit is not None and len(out) >= limit:
                        break
            return out

        return self._call(read)

    def conversations(self) -> list[dict]:
        """Every kept conversation, most recently active first."""
        if self.choice != KEEP:
            return []

        def read() -> list[dict]:
            self._prune()
            found: dict[str, dict] = {}
            for e in self._items:
                conv = e.get("conv")
                if e["kind"] not in ASK or not conv:
                    continue
                c = found.get(conv)
                if c is None:
                    c = found[conv] = {"conv": conv, "title": "", "started": e["at"],
                                       "last": e["at"], "ws": "", "asked": 0}
                c["last"] = e["at"]
                if e["kind"] == ASKED:
                    c["asked"] += 1
                    if not c["title"]:
                        c["title"] = e["text"]
                    if not c["ws"] and e.get("ws"):
                        c["ws"] = e["ws"]
            return sorted(found.values(), key=lambda c: c["last"], reverse=True)

        return self._call(read)

    def conversation(self, conv: str) -> list[dict]:
        """One kept conversation's entries, oldest first."""
        if self.choice != KEEP or not conv:
            return []
        return self._call(lambda: [dict(e) for e in self._items
                                   if e.get("conv") == conv and e["kind"] in ASK])

    def get(self, entry_id: str) -> dict | None:
        """One kept entry, by id, or None."""
        if self.choice != KEEP or not entry_id:
            return None
        return self._call(lambda: next((dict(e) for e in self._items
                                        if e["id"] == entry_id), None))

    def update(self, entry_id: str, **changes) -> dict | None:
        """Change one entry's fields and rewrite the file. The entry as it now is."""
        if self.choice != KEEP:
            return None

        def change() -> dict | None:
            for e in self._items:
                if e["id"] != entry_id:
                    continue
                new_text = changes.get("text")
                if isinstance(new_text, str):
                    if entry_id in self._run_parts:
                        # A whole-row correction replaces the old paste boundaries.
                        self._run_parts = {entry_id: len(_cut(new_text))}
                    e.pop("last_phrase", None)
                _apply_changes(e, changes)
                self._rewrite()
                return dict(e)
            return None

        return self._call(change)

    def remove(self, entry_id: str) -> bool:
        return self._drop(lambda e: e["id"] == entry_id) > 0

    def remove_conversation(self, conv: str) -> int:
        return self._drop(lambda e: bool(conv) and e.get("conv") == conv)

    def clear(self, kinds) -> int:
        kinds = tuple(kinds)
        return self._drop(lambda e: e["kind"] in kinds)

    def _doomed_paths(self) -> list[Path]:
        paths = [self.path, self.path.with_suffix(".tmp")]
        parent = self.path.parent
        if parent.is_dir() and not parent.is_symlink():
            for extra in parent.glob(f".{self.path.name}.*.tmp"):
                if not extra.is_symlink():
                    paths.append(extra)
        return paths

    def forget(self) -> bool:
        """Everything kept, and the file. What choosing "off" means."""

        if self.profile is not None:
            self.clear_playback()

        def wipe() -> bool:
            self._items = []
            self._run_parts.clear()
            self._active_run = None
            self._dirty = False
            self._dirty_deadline = None
            self.newest = None
            self.unreadable = 0
            try:
                for doomed in self._doomed_paths():
                    retry_sharing(lambda p=doomed: p.unlink(missing_ok=True))
            except OSError as exc:
                self.error = f"could not delete {self.path}: {exc}"
                return False
            self.error = ""
            return True

        return self._call(wipe)

    def _sweep(self) -> None:
        """Delete a file that "off" left behind. Run at launch, when the choice is off.

        Choosing off deletes the file and saves the choice as two steps, and either can
        go wrong on its own: the delete can hit a locked file, and a save that timed out
        on the bridge still runs later. Once the choice reads off every method here
        returns early, so nothing would touch the file again — last month's words kept
        forever by somebody who chose not to keep them (decisions.md 2026-11-08). So the
        promise is kept here too, every launch. Inline rather than on the writer: there
        is no writer when nothing is kept, and an unlink is not a rewrite.
        """
        for doomed in self._doomed_paths():
            try:
                retry_sharing(lambda p=doomed: p.unlink(missing_ok=True))
            except OSError as exc:
                # Said on the page rather than raised: a launch must not fail over this,
                # and the next one tries again.
                self.error = f"could not delete {doomed}: {exc}"
        self._wipe_audio_dir()

    def flush(self, wait: float = 1.0) -> bool:
        """Wait for everything queued to reach the file. For the quit path and tests."""
        if self._thread is None:
            return True
        try:
            self._call(self._flush_dirty, wait=wait)
            return True
        except TimeoutError:
            return False

    # -- the writer ----------------------------------------------------------------

    def _start(self) -> None:
        with self._start_lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True,
                                                name="history")
                self._thread.start()

    def _call(self, fn, wait: float = CALL_WAIT_SEC):
        self._start()
        done = threading.Event()
        box: dict = {}
        self._ops.put((fn, (), (done, box)))
        if not done.wait(wait):
            raise TimeoutError("history is busy - try again in a moment")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _mark_dirty(self) -> None:
        self._dirty = True
        if self._dirty_deadline is None:
            self._dirty_deadline = time.monotonic() + REWRITE_DEBOUNCE_SEC

    def _flush_dirty(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        self._dirty_deadline = None
        if self.choice == KEEP:
            self._rewrite()

    def _run(self) -> None:
        self._load()
        while True:
            if self._dirty and self._dirty_deadline is not None:
                wait = max(0.0, self._dirty_deadline - time.monotonic())
                try:
                    fn, args, reply = self._ops.get(timeout=wait)
                except queue.Empty:
                    self._flush_dirty()
                    continue
            else:
                fn, args, reply = self._ops.get()
            try:
                value = fn(*args)
                if reply is not None:
                    reply[1]["value"] = value
            except Exception as exc:
                if reply is not None:
                    reply[1]["error"] = exc
                else:
                    traceback.print_exc()
            finally:
                if reply is not None:
                    reply[0].set()
            if self._dirty and self._dirty_deadline is not None and time.monotonic() >= self._dirty_deadline:
                self._flush_dirty()

    def _load(self) -> None:
        if self.choice != KEEP:
            return
        items, bad = [], 0
        try:
            with open(
                self.path, "r", encoding="utf-8", errors="replace", opener=_read_opener
            ) as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    try:
                        entry = _valid(json.loads(line))
                    except ValueError:
                        entry = None
                    if entry is None:
                        bad += 1
                        continue
                    items.append(entry)
        except FileNotFoundError:
            pass
        except OSError as exc:
            self.error = f"could not read {self.path}: {exc}"
        # Appends arrive in order; a hand edit need not have kept it.
        items.sort(key=lambda e: e["at"])
        self._items = items
        self.unreadable = bad
        self._prune()
        self._prune_audio_files()
        self.newest = next((e for e in reversed(self._items) if e["kind"] in HANDED), None)

    def _run_row(self):
        first = next(iter(self._run_parts))
        return next((e for e in reversed(self._items) if e["id"] == first), None)

    def _revise_phrase(self, entry_id, changes):
        row = self._run_row()
        if row is None:
            return
        # Voice edits and take-back operate on the most recent paste only.
        offset = 0
        phrases = []
        withdrawn = None
        for key, length in self._run_parts.items():
            if not length:  # Already taken back, including its separator.
                continue
            phrase = row["text"][offset:offset + length]
            offset += length + 1
            if key == entry_id:
                if changes.get("how") == "taken back":
                    withdrawn, phrase = phrase, ""
                else:
                    raw_text = changes.get("text", phrase)
                    phrase = raw_text if isinstance(raw_text, str) else phrase
                    how = _clean_field("how", changes.get("how", "pasted, then changed"))
                    if how is not _UNSET:
                        row["how"] = how
                self._run_parts[key] = len(phrase)
                if not phrase:
                    self._discard_audio([row])
            if phrase:
                phrases.append(phrase)
        if phrases:
            joined = " ".join(phrases)
            row["text"] = _cut(joined)
            if len(joined) > MAX_TEXT:
                remaining = MAX_TEXT - 1
                for key in list(self._run_parts):
                    length = self._run_parts[key]
                    if not length:
                        continue
                    if remaining <= 0:
                        self._run_parts[key] = 0
                    else:
                        kept_len = min(length, remaining)
                        self._run_parts[key] = kept_len
                        remaining -= kept_len + 1
            row["words"] = len(row["text"].split())
            last_key = next((k for k in reversed(list(self._run_parts)) if self._run_parts[k]), None)
            row["last_phrase"] = self._run_parts[last_key] if last_key is not None else len(phrases[-1])
            if withdrawn:
                # Keep the withdrawn paste independently recoverable without
                # putting it back into the active transcript.
                for field in ("heard", "corrected", "word_scores"):
                    row.pop(field, None)
                withdrawn_entry = make_entry(
                    DICTATED, withdrawn, how="taken back",
                    app=row.get("app"), words=len(withdrawn.split()),
                    outcome="dictated",
                )
                self._items.append(withdrawn_entry)
                self.newest = withdrawn_entry
        else:
            row["how"] = "taken back"
            self._run_parts.clear()
        self._mark_dirty()

    def _extend_run(self, entry: dict, run) -> bool:
        if run is not self._active_run or not self._run_parts:
            return False
        previous = self._run_row()
        if previous is None:
            return False
        first = previous["id"]
        joined = previous["text"] + " " + entry["text"]
        if len(joined) > MAX_TEXT:
            return False  # Keep the overflow separately rather than lose words.
        # A change of editor does not end the recording. Avoid attributing
        # the entire transcript to the first application or handoff.
        if previous.get("app") != entry.get("app"):
            previous["app"] = "multiple apps"
        if previous.get("how") != entry.get("how") and not (
                previous.get("how") == "pasted, then changed" and entry.get("how") == "pasted"):
            previous["how"] = "mixed"
        for key in ("heard", "corrected"):
            if key in previous or key in entry:
                previous[key] = _cut(previous.get(key, previous["text"]) + " " + entry.get(key, entry["text"]))
        if "word_scores" in previous or "word_scores" in entry:
            previous["word_scores"] = (previous.get("word_scores", []) + entry.get("word_scores", []))[:4000]
        # A kept handoff can include earlier unlanded pauses. A successful
        # handoff still replays only the most recent phrase.
        previous["last_phrase"] = min(len(joined), entry.get("last_phrase", len(entry["text"])))
        previous["text"] = joined
        previous["words"] = len(joined.split())
        self._run_parts[entry["id"]] = len(entry["text"])
        start = self.audio(first)
        tail = self.audio(entry["id"])
        combined: bytes | None = None
        evicted: list[str] = []
        with self._audio_lock:
            self._audio.pop(first, None)
            self._audio_sizes.pop(first, None)
            self._pending_audio.discard(first)
            self._audio.pop(entry["id"], None)
            self._audio_sizes.pop(entry["id"], None)
            self._pending_audio.discard(entry["id"])
            # A partial recording would misrepresent the combined transcript.
            if start and tail and self.playback_epoch is not None:
                merged = start + tail
                if 0 < len(merged) <= PLAYBACK_BYTES:
                    combined = merged
                    self._audio[first] = combined
                    self._audio_sizes[first] = len(combined)
                    total = sum(self._audio_sizes.values())
                    while len(self._audio_sizes) > PLAYBACK_COUNT or total > PLAYBACK_BYTES:
                        old_id, old_size = self._audio_sizes.popitem(last=False)
                        total -= old_size
                        self._audio.pop(old_id, None)
                        evicted.append(old_id)
                    self._trim_ram_audio()
        self._unlink_audio_files([entry["id"], *evicted])
        if combined is not None:
            self._write_wav(first, combined)
        else:
            self._unlink_audio_files([first])
        self.newest = previous
        self._mark_dirty()
        return True

    def _append(self, entry: dict, handsfree_run=None) -> None:
        # Asked again here, because keeping can stop between the enqueue and now:
        # "off" or pause chosen a moment after a Send must not land on disk.
        if not self.keeping:
            self._discard_audio([entry])
            return
        if entry["kind"] == SET_ASIDE and self._repeat(entry):
            return
        withdrawn = entry.get("how") == "taken back"
        if handsfree_run is not None and not withdrawn and self._extend_run(entry, handsfree_run):
            return
        if handsfree_run is not None:
            # A new row starts its own suffix even when the in-memory recovery
            # predates opting into History or the previous row was deleted.
            entry.pop("last_phrase", None)
        if entry["kind"] in HANDED and not withdrawn:
            self._active_run = handsfree_run
            self._run_parts = {entry["id"]: len(entry["text"])} if handsfree_run is not None else {}
        self._items.append(entry)
        if entry["kind"] in HANDED:
            self.newest = entry
        if self._dirty:
            self._rewrite()
        else:
            try:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with open(
                    self.path, "a", encoding="utf-8", newline="\n", opener=_append_opener
                ) as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                self.error = ""
            except OSError as exc:
                self.error = f"could not write {self.path}: {exc}"
        if entry["kind"] in HANDED and self.playback_epoch is not None:
            with self._audio_lock:
                self._pending_audio.discard(entry["id"])
                has_audio = entry["id"] in self._audio_sizes
                pcm = self._audio.get(entry["id"]) if has_audio else None
            if has_audio and pcm:
                self._write_wav(entry["id"], pcm)
        self._prune()

    def _repeat(self, entry: dict) -> bool:
        """True when `entry` is the set-aside words just kept, said again."""
        for e in reversed(self._items):
            if entry["at"] - e["at"] > SET_ASIDE_REPEAT_SEC:
                return False
            if e["kind"] == SET_ASIDE:
                return e["text"].casefold() == entry["text"].casefold()
        return False

    def _prune_audio_files(self) -> None:
        cutoff = time.time() - self._audio_retention_seconds()
        valid_ids = {
            e["id"] for e in self._items
            if e["kind"] in HANDED and e["at"] >= cutoff
        }
        with self._audio_lock:
            protected = valid_ids | self._pending_audio
            stale = [eid for eid in self._audio_sizes if eid not in protected]
            for eid in stale:
                self._audio.pop(eid, None)
                self._audio_sizes.pop(eid, None)
        if self.audio_dir.is_dir() and not self.audio_dir.is_symlink():
            try:
                for item in self.audio_dir.iterdir():
                    if item.is_symlink() or item.suffix != ".wav":
                        continue
                    if item.stem not in protected:
                        stale.append(item.stem)
            except OSError:
                pass
        if stale:
            self._unlink_audio_files(set(stale))

    def _prune(self) -> bool:
        """Drop what is older than the retention or past the ceiling. True if it did."""
        if not self._items:
            return False
        cutoff = time.time() - self.days * 86400
        if self._items[0]["at"] >= cutoff and len(self._items) <= MAX_ENTRIES:
            self._prune_audio_files()
            return False
        kept = [e for e in self._items if e["at"] >= cutoff][-MAX_ENTRIES:]
        retained = {e["id"] for e in kept}
        self._discard_audio(e for e in self._items if e["id"] not in retained)
        self._items = kept
        if self.newest is not None and self.newest["id"] not in retained:
            self.newest = None
        self._rewrite()
        self._prune_audio_files()
        return True

    def _drop(self, doomed) -> int:
        if self.choice != KEEP:
            return 0

        def drop() -> int:
            before = self._items
            self._items = [e for e in before if not doomed(e)]
            gone = len(before) - len(self._items)
            if gone:
                # A locked history file must not look deleted until restart.
                # Keep the entry and its recording available for a retry.
                if not self._rewrite():
                    self._items = before
                    raise OSError("Could not delete from History. Check storage and try again.")
                self._discard_audio(e for e in before if doomed(e))
                if self.newest is not None and doomed(self.newest):
                    self.newest = next((e for e in reversed(self._items)
                                        if e["kind"] in HANDED), None)
            return gone

        return self._call(drop)

    def _rewrite(self) -> bool:
        """The whole file from the list: written whole, then moved, like the profile."""
        tmp = None
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="\n", dir=self.path.parent,
                prefix=f".{self.path.name}.", suffix=".tmp", delete=False,
            ) as f:
                tmp = Path(f.name)
                if os.name == "posix":
                    os.fchmod(f.fileno(), 0o600)
                for e in self._items:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
            # Windows can briefly lock the just-appended file. Retry the move
            # before another append can hide a failed retention rewrite.
            retry_sharing(lambda: tmp.replace(self.path))
            self._dirty = False
            self._dirty_deadline = None
            self.error = ""
            self.unreadable = 0
            return True
        except OSError as exc:
            if tmp is not None:
                try:
                    retry_sharing(lambda: tmp.unlink(missing_ok=True))
                except OSError:
                    pass
            self.error = f"could not write {self.path}: {exc}"
            return False
        except BaseException:
            if tmp is not None:
                try:
                    retry_sharing(lambda: tmp.unlink(missing_ok=True))
                except OSError:
                    pass
            raise


class NullHistory:
    """No history at all — `--no-profile`, the tests, the harnesses — with the same
    methods answering "nothing kept", so no caller needs to ask which it has."""

    playback_epoch = None

    def playable_ids(self) -> set[str]:
        return set()

    def audio(self, entry_id):
        return None

    def audio_clips(self, days: int = AUDIO_RETENTION_DAYS) -> list:
        return []

    path = None
    profile = None
    choice = ""
    days = DAYS_DEFAULT
    keeping = False
    paused = False
    error = ""
    unreadable = 0
    newest = None

    def keep(self, entry) -> bool:
        return False

    def add(self, kind, text, **fields):
        return None

    def entries(self, kinds=None, *, query: str = "", limit=None) -> list:
        return []

    def conversations(self) -> list:
        return []

    def conversation(self, conv) -> list:
        return []

    def get(self, entry_id):
        return None

    def update(self, entry_id, **changes):
        return None

    def revise(self, entry_id, **changes) -> bool:
        return False

    def remove(self, entry_id) -> bool:
        return False

    def remove_conversation(self, conv) -> int:
        return 0

    def clear(self, kinds) -> int:
        return 0

    def forget(self) -> bool:
        return True

    def set_paused(self, paused: bool) -> None:
        pass

    def flush(self, wait: float = 1.0) -> bool:
        return True
