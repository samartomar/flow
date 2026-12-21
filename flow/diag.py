"""A content-free record of what Flow did, on this machine and nowhere else.

Every defect worth fixing in this project so far was found by *measuring* it, and the
measurements all came from harnesses that had to be set up in advance for a failure
somebody had already seen. This is the other half: a running record of shape and timing
so that the next report — "it stopped hearing me for a bit", "the answer took ages" —
has something behind it besides memory.

The whole design question is what may be written down. A voice app's log is the one log
that can quietly become a transcript, and a transcript of everything somebody dictated
is worse than no diagnostics at all. So the rule here is not "be careful with content",
it is **content cannot get in**:

  **Field names are an allow-list.** `FIELDS` is the complete set. A value is safe
  because of where it came from, and only the field name records that — a draft reading
  "yes" is indistinguishable from a status token by inspection, so inspection is not
  what decides.

  **The words are named and refused as well.** `NEVER` lists the fields that would carry
  user text. It exists so that adding one to `FIELDS` fails at import rather than
  quietly shipping somebody's draft, and so the intent is written down where the next
  person edits.

  **Values are numbers, booleans, or short tokens.** Anything else is replaced with a
  marker, so a mistake shows up in the file as a refusal instead of as content.

R9 is enforced the same way it is in `profile.py`: there is no code here that could send
anything anywhere. R8 too — the file is bounded and rotates once, so a long session
costs what a short one costs.
"""

from __future__ import annotations

import json
import math
import os
import queue
import re
import threading
import time
from pathlib import Path

DEFAULT_PATH = Path.home() / ".flow" / "diag.jsonl"

#: R8. Past this the file is rotated to `.1` and a fresh one started, so the trace costs
#: at most twice this on disk however long Flow runs. A megabyte is roughly a day of
#: heavy use at the rates below — enough to still contain yesterday's puzzle.
MAX_BYTES = 1_000_000

#: Every field that may be written, and nothing else.
#:
#: An allow-list, not a filter. What makes a value safe to record is where it came from,
#: and the field name is the only thing that knows that: `chars` is a length, `route` is
#: one of six words the router chose, `provider` is the name of an executable. None of
#: them can be a sentence somebody said.
FIELDS = frozenset({
    "t",          # seconds since the epoch, rounded to milliseconds
    "kind",       # what this record is
    "source",     # manual | typed | live | voice
    "access",     # plan | code | chat
    "project",    # selected workspace available to this turn (boolean)
    "op",         # operation id, for matching a CLI result to its request
    "state",      # a State value
    "was",        # the State it replaced
    "route",      # append | local | semantic | undo | rescue | recall | followup |
                  # take | note | wrap | handoff | paste_fix
    "tier",       # base.en | small.en
    "ms",         # a duration
    "provider",   # codex | claude
    "chars",      # a length, never the thing measured
    "words",      # how many words an utterance put into the draft. A count, never the
                  # words: an integer cannot be read back into a sentence, which is the
                  # whole of why this one is allowed and every entry in NEVER is not.
    "confidence",  # how well the decoder heard: worst avg_logprob, or null for unknown
    "sent",       # a length: how much of an over-long input the CLI was given
    "n",          # a count
    "dropped",    # microphone blocks lost, cumulative
    "echo",       # blocks discarded because Flow was talking, cumulative
    "reason",     # an error *category*, never a message
    "ok",         # whether it worked
    "mode",       # dictate | converse
    "component",  # what a version belongs to: a package, the OS, a model, a CLI
    "version",    # a version string or a revision hash, never a path
    "artifact",   # whether the ask requested a piece of work rather than an answer
    "screen",     # whether the ask carried a screenshot - never what it showed
    "kept",       # a count: notes held (P9)
    "exchange",   # whether a kept note carried the question that produced it
    "wrote",      # whether a wrap-up reached a file, never where it went
    # --- the gesture trace. `Chord` and the surfaces, arguing about a chord that does
    # not do what it was asked to. Every one is a machine verdict or a state flag, and
    # none is a key: `effect`/`queued` are the queue's own vocabulary joined with ".",
    # because `_TOKEN` refuses a comma and a refused value reads as an absence.
    "effect",     # what the chord decided: start | stop | latch | double_tap | break | idle
    "queued",     # the words that reached the surface, dot-joined. Names, never text
    "armed",      # whether the chord considers itself held right now
    "other",      # whether an outside key has gone down since it last looked
    "talking",    # whether it believes it is capturing
    "last_tap",   # the clock reading of the tap it last latched, for the pairing window
    # `hold` (one per hold: `ms`, `mode`, `ok`, and `reason` as words | silence | break)
    # and `stall` (`ms` the frame loop did not run for) use fields already above.
    # --- `landed`, one per handover (decisions.md 2026-11-24): whether words reached a
    # window, so a report from the desk can be read from the trace. Both are the code's
    # own vocabulary, never the words or the window.
    "how",        # pasted | not_pasted | copied | not_copied | replaced | not_replaced
    "pinned",     # whether a pin chose the window
    # --- what the microphone gave a hold, on its `hold` line (2026-11-24): levels and
    # counts, which cannot be played back.
    "blocks",     # microphone blocks the speech gate was handed
    "peak_db",    # the loudest of them, in dB
    "gate_db",    # the threshold applied to the peak block, in dB
    "deaf",       # blocks thrown away unheard
    "deaf_why",   # latest discard reason: speaking | editing | release
    # --- `pill`, a left press or release on the Mac pill (docs/mac-app-plan.md,
    # Phase 0), with `effect` press | release, `ms` and `talking` on the release.
    "shaped",     # whether the Mac pill's window was cut to shape (FLOW_MAC_NO_SHAPE)
    "moved",      # whether a pill press travelled past the drag slop
})

#: Named so that adding one to FIELDS fails loudly. These are the words themselves —
#: what the user said, what Flow drafted, what came back, what was on their clipboard,
#: what they taught it. A trace containing any of them is a transcript.
NEVER = frozenset({
    "text", "draft", "reply", "answer", "transcript", "utterance", "partial",
    "instruction", "question", "payload", "clipboard", "lexicon", "term", "hotwords",
    "device", "path", "window", "title",
})

assert not (FIELDS & NEVER), "a field that may never be written is on the allow-list"

#: A value that is text at all has to be a token: short, and from a vocabulary the code
#: chose rather than the user. A draft, a reply or a clipboard cannot be squeezed
#: through this and still be one.
_TOKEN = re.compile(r"\A[A-Za-z0-9._:+-]{1,40}\Z")

#: What replaces a value that does not qualify. Written rather than dropped, so a
#: mistake reads as a refusal in the file instead of as an absence nobody notices.
REFUSED = "<refused>"


def _safe(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else REFUSED
    if isinstance(value, str) and _TOKEN.fullmatch(value):
        return value
    return REFUSED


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


class NullDiag:
    """Records nothing, and is the default.

    The same shape as `profile=None` disabling learning, and for the same reason: a
    test, a benchmark or a probe constructs a `Session` in its hundreds, and a default
    that wrote to `~/.flow/diag.jsonl` would fill the real user's trace with runs that
    were never theirs. Tracing is something the app turns on, not something a `Session`
    does by existing.
    """

    path = None

    def write(self, kind: str, /, **fields) -> None: ...

    def flush(self, timeout: float = 1.0) -> bool:
        return True

    def close(self) -> None: ...


#: How many records the background writer may hold before it starts refusing them.
#: Two thousand is a minute of the busiest trace this app produces; a queue this deep
#: means the disk has stopped, and a record dropped then is counted, not hidden.
QUEUE_MAX = 2_000

_STOP = object()


class Diag:
    """Append-only JSONL, one record per line, bounded and rotated once.

    Every method is best-effort: a diagnostics writer that can raise is a diagnostics
    writer that takes the app down with it, and nothing here is worth that. A disk that
    is full or a file that is locked means no trace, not a stack trace.
    """

    def __init__(
        self, path: Path | str | None = None, max_bytes: int = MAX_BYTES,
        background: bool = False,
    ) -> None:
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self.max_bytes = max_bytes
        #: Records refused for an unknown field name. Counted rather than written,
        #: because the safest thing to do with a record nobody vetted is nothing.
        self.rejected = 0
        #: Records the background writer could not take because the disk had fallen
        #: `QUEUE_MAX` behind. Zero in any session where the file is writable.
        self.dropped = 0
        self.error = ""
        self._closed = False
        self._lock = threading.Lock()
        #: `background=True` appends from a thread of its own, and the app asks for
        #: that: `write()` is called on the UI thread for every partial, every route
        #: and every state change, and each call was a `stat`, an open, a write and a
        #: close — 0.4 ms on a quiet disk, tens of milliseconds under a virus scanner,
        #: inside a 30 ms frame budget. The tests keep the synchronous default so a
        #: record is on disk the moment `write()` returns; `flush()` is the bridge.
        self._queue: queue.Queue | None = None
        self._thread: threading.Thread | None = None
        if background:
            self._queue = queue.Queue(maxsize=QUEUE_MAX)
            self._thread = threading.Thread(
                target=self._drain, daemon=True, name="diag")
            self._thread.start()

    def write(self, kind: str, /, **fields) -> None:
        if self._closed:
            return
        record = {"t": round(time.time(), 3), "kind": _safe(kind)}
        for key, value in fields.items():
            # `t` and `kind` are this method's own, so a caller passing either as a
            # field would silently rewrite the record's identity. Positional-only
            # above stops the collision; this stops the overwrite.
            if key in ("t", "kind"):
                self.rejected += 1
            elif key in FIELDS:
                record[key] = _safe(value)
            else:
                # An unknown field is a caller this module has not agreed with. Refusing
                # the *field* rather than the record keeps the timing evidence, which is
                # the part that was never in question.
                self.rejected += 1
        line = json.dumps(record, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        q = self._queue
        if q is not None:
            if self._closed:
                return
            try:
                q.put_nowait(line)
            except queue.Full:
                self.dropped += 1
            return
        if not self._closed:
            self._append(line)

    def _append(self, line: str) -> None:
        self._append_batch([line])

    def _append_batch(self, lines: list[str]) -> None:
        if not lines:
            return
        with self._lock:
            try:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                if self.path.is_symlink():
                    raise OSError(f"Refusing symlink trace path {self.path}")
                try:
                    size = self.path.stat().st_size
                except OSError:
                    size = 0
                i = 0
                while i < len(lines):
                    first_cost = len(lines[i].encode("utf-8")) + 1
                    if size > 0 and size + first_cost > self.max_bytes:
                        self._rotate_if_needed(first_cost)
                        size = 0
                    with open(
                        self.path, "a", encoding="utf-8", newline="\n", opener=_append_opener
                    ) as fh:
                        buf = []
                        while i < len(lines):
                            cost = len(lines[i].encode("utf-8")) + 1
                            if size > 0 and size + cost > self.max_bytes:
                                break
                            buf.append(lines[i] + "\n")
                            size += cost
                            i += 1
                        if buf:
                            fh.write("".join(buf))
                self.error = ""
            except OSError as exc:
                self.error = str(exc)

    def _drain(self) -> None:
        q = self._queue
        while True:
            item = q.get()
            if item is _STOP:
                q.task_done()
                return
            batch = [item]
            stop = False
            while len(batch) < 256:
                try:
                    nxt = q.get_nowait()
                except queue.Empty:
                    break
                if nxt is _STOP:
                    stop = True
                    break
                batch.append(nxt)
            try:
                self._append_batch(batch)
            finally:
                for _ in range(len(batch) + (1 if stop else 0)):
                    q.task_done()
            if stop:
                return

    def flush(self, timeout: float = 1.0) -> bool:
        """Wait until everything written so far is on disk. True if it is.

        Bounded, because the quit path calls it and a disk that has stopped answering
        must not keep the window on screen: past the deadline the records still queued
        are abandoned with the daemon thread holding them.
        """
        q = self._queue
        if q is None:
            return True
        deadline = time.monotonic() + timeout
        while q.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.005)
        return not q.unfinished_tasks

    def close(self, timeout: float = 1.0) -> None:
        """Flush and stop the writer. Idempotent; a closed trace refuses nothing loudly."""
        self._closed = True
        q = self._queue
        if q is None:
            return
        self.flush(timeout)
        try:
            q.put_nowait(_STOP)
        except queue.Full:
            pass
        self._queue = None

    def _rotate_if_needed(self, incoming: int) -> None:
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if size + incoming <= self.max_bytes:
            return
        # One generation, deliberately. Two files with a known ceiling is a bound; a
        # numbered series is a log directory that grows until somebody notices.
        backup = self.path.with_suffix(self.path.suffix + ".1")
        try:
            os.replace(self.path, backup)
        except OSError:
            pass


# -- what produced a measurement -------------------------------------------

#: How long to wait for a CLI to say what version it is. Each costs a process start,
#: which is why this whole section runs off the startup path.
_VERSION_TIMEOUT_SEC = 10.0

_VERSION_IN = re.compile(r"\d+(?:\.\d+)+[A-Za-z0-9._+-]*")


def _packages() -> list[tuple[str, str]]:
    import importlib.metadata as md

    out = []
    for name in ("onnx-asr", "onnxruntime", "numpy", "sounddevice", "av"):
        try:
            out.append((name, md.version(name)))
        except Exception:
            out.append((name, "absent"))
    return out


def _resolved_cli(name: str) -> str | None:
    """Where `name` is, asked of the one resolver rather than of PATH a second time."""
    from . import refine

    cli = refine.named(name)
    return refine.resolve(cli) if cli is not None else None


def _cli_version(name: str) -> str:
    """`<name> --version`, reduced to the version in it. "" if it will not say.

    The absolute path, because this is the earliest thing in the app to start a foreign
    process: `identity()` runs on a profiled startup thread, before a word has been
    dictated, purely to label a measurement. A diagnostic nobody reads was the first
    place a workspace `codex.EXE` could have been reached.
    """
    import subprocess

    exe = _resolved_cli(name)
    if exe is None:
        # Same answer as before for a CLI that is not here — what changed is that no
        # process is started to find that out, so there is no search to be won.
        return ""
    try:
        done = subprocess.run(
            [exe, "--version"], capture_output=True, text=True,
            timeout=_VERSION_TIMEOUT_SEC, stdin=subprocess.DEVNULL,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    found = _VERSION_IN.search((done.stdout or "") + " " + (done.stderr or ""))
    return found.group(0) if found else ""


def _os_version() -> str:
    """The OS as a trace token. Windows' `platform.version()` is one ("10.0.26100"); a
    Mac's is the Darwin kernel banner - spaces, colons, a semicolon, 100+ characters - so
    `_TOKEN` refused it and every Mac trace recorded `<refused>` for the OS. On a Mac it is
    the product version instead, "macos-27.2.1", which is also what a reader looks up."""
    import platform
    import sys

    if sys.platform == "darwin":
        release = platform.mac_ver()[0]
        if release:
            return f"macos-{release}"
    return platform.version()


_CHIP_CACHE: str | None = None


def chip() -> str:
    """This Mac's chip as a token ("Apple-M5-Pro"), or "" anywhere else or unknown.

    Recorded on a Mac because there the chip is the whole of what a decode speed belongs
    to - CPU and GPU are one part, and CPU speed and Metal speed are both
    numbers about it. On Windows the device line and the GPU name already carry that, and
    nothing there changes.
    """
    global _CHIP_CACHE
    import subprocess
    import sys

    if sys.platform != "darwin":
        return ""
    if _CHIP_CACHE is not None:
        return _CHIP_CACHE
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    token = "-".join(out.split())
    _CHIP_CACHE = token if _TOKEN.fullmatch(token) else ""
    return _CHIP_CACHE


def identity() -> list[tuple[str, str]]:
    """Everything that decides what a measurement means, as (component, version).

    Gathered rather than assumed. Half the numbers in `docs/architecture.md` are decode
    latencies and word error rates, and every one of them belongs to a build: a
    runtime versions change the arithmetic, a model revision changes the weights, and
    neither announces itself. Without this a benchmark result six months old cannot be
    compared to a fresh one except by hoping.

    Costs several process starts and a handful of file reads, so callers run it off the
    startup path.
    """
    import platform

    out = list(_packages())
    out.append(("python", platform.python_version()))
    out.append(("os", _os_version()))
    mac_chip = chip()
    if mac_chip:
        out.append(("chip", mac_chip))
    for cli in ("codex", "claude"):
        version = _cli_version(cli)
        if version:
            out.append((f"cli:{cli}", version))
    return out


def record_identity(diag, extra=()) -> None:
    """Write `identity()` into the trace. Best-effort, like everything else here.

    The speech engine supplies its build and model revision in `extra`.
    """
    try:
        for component, version in [*identity(), *extra]:
            diag.write("identity", component=component, version=version)
        # A checkout can change without a package version bump.
        import hashlib
        digest = hashlib.sha256()
        for module in sorted(Path(__file__).parent.glob("*.py")):
            digest.update(module.name.encode())
            digest.update(module.read_bytes())
        diag.write("identity", component="flow-core", version=digest.hexdigest()[:16])
    except Exception:
        pass


#: The single key a bench result puts its provenance under.
#:
#: One key, and that is the whole design. Item 14 verified a grammar change by showing
#: two consecutive `command_bench.py` outputs were byte-identical — an idiom that a
#: block containing a date destroys if the block is spread through the payload. Under
#: one key a comparison drops that key and still means what it meant, which is why the
#: next person to re-run that verification must not conclude the grammar moved because
#: the date did.
BENCH_KEY = "identity"


def bench_identity(clis=(), device=None) -> dict:
    """Record runtime versions and optional CLI versions alongside a benchmark."""
    import importlib.metadata as md

    block: dict = {"date": time.strftime("%Y-%m-%d"), "models": {}}
    for name in ("onnx-asr", "onnxruntime"):
        try:
            block[name] = md.version(name)
        except Exception:
            block[name] = "absent"
    if device is not None:
        block["device"] = device
    mac_chip = chip()
    if mac_chip:
        # A Mac's: see `chip`. Absent elsewhere, so a Windows result file is unchanged.
        block["chip"] = mac_chip
        block["os"] = _os_version()
    if clis:
        block["clis"] = {name: _cli_version(name) or "absent" for name in clis}
    return block
