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
_TOKEN = re.compile(r"^[A-Za-z0-9._:+-]{1,40}$")

#: What replaces a value that does not qualify. Written rather than dropped, so a
#: mistake reads as a refusal in the file instead of as an absence nobody notices.
REFUSED = "<refused>"


def _safe(value):
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if isinstance(value, str) and _TOKEN.match(value):
        return value
    return REFUSED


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
        line = json.dumps(record, separators=(",", ":"), ensure_ascii=False)
        if self._queue is not None:
            try:
                self._queue.put_nowait(line)
            except queue.Full:
                self.dropped += 1
            return
        self._append(line)

    def _append(self, line: str) -> None:
        with self._lock:
            try:
                self._rotate_if_needed(len(line) + 1)
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass

    def _drain(self) -> None:
        q = self._queue
        while True:
            item = q.get()
            try:
                if item is _STOP:
                    return
                self._append(item)
            finally:
                q.task_done()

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

#: Where *most* of faster-whisper's short names come from, and the fallback when its own
#: table cannot be read. Recorded so a decode result can be matched to the weights that
#: produced it: "base.en" names a model, not a build of one.
#:
#: A fallback rather than the rule, because the pattern does not hold for the names that
#: matter most now: `large-v3-turbo` lives at `mobiuslabsgmbh/faster-whisper-large-v3-turbo`
#: and `distil-large-v3` at `Systran/faster-distil-whisper-large-v3`. Assuming the prefix
#: made both resolve to a cache directory that does not exist, so every GPU-era result
#: recorded `"uncached"` — which is exactly the provenance the model-pinning decision's
#: reopen condition needs, quietly absent on the runs that have it.
_HF_PREFIX = "Systran/faster-whisper-"


def _hf_repo(name: str) -> str:
    """The Hugging Face repo a faster-whisper model name resolves to.

    Asked of the library's own table rather than reconstructed, because the mapping is
    data and a second copy of it is a second thing to keep true. Private, and knowingly:
    `available_models()` is the public surface and returns only the names, not what they
    point at. Guarded, so a library that reorganises it degrades to the old guess rather
    than taking the trace down — this is provenance, and nothing here may raise.
    """
    if "/" in name:
        return name
    try:
        from faster_whisper.utils import _MODELS

        return _MODELS.get(name) or _HF_PREFIX + name
    except Exception:
        return _HF_PREFIX + name

_VERSION_IN = re.compile(r"\d+(?:\.\d+)+[A-Za-z0-9._+-]*")


def _packages() -> list[tuple[str, str]]:
    import importlib.metadata as md

    out = []
    # ctranslate2 is not a declared dependency of this project and is the one that
    # actually decides decode speed and numerics, so it is worth more here than most
    # of the things that are.
    for name in ("faster-whisper", "ctranslate2", "numpy", "sounddevice", "tokenizers"):
        try:
            out.append((name, md.version(name)))
        except Exception:
            out.append((name, "absent"))
    return out


def _hub_cache() -> Path:
    hub = os.environ.get("HF_HUB_CACHE")
    if hub:
        return Path(hub)
    home = os.environ.get("HF_HOME")
    if home:
        return Path(home) / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def model_revision(name: str) -> str:
    """The commit the local cache resolved a model name to, or "".

    Read from the cache's own `refs/main` rather than asked over the network: the point
    is to record what this machine actually decoded with, and a lookup that could
    disagree with the files on disk would be recording the wrong thing.

    Recorded and not pinned, which was a decision rather than an omission.
    `WhisperModel(...)` does take a `revision`, so pinning is available; what is not
    available is a complete table to pin *from*. `--model` accepts any name, the
    benchmarks use several beyond the two defaults, and a pin covering only `base.en`
    and `small.en` would quietly not apply to exactly the runs whose reproducibility is
    the reason for wanting it. A guarantee that silently does not hold where it is
    needed is worse than a recorded fact that always does. The pin is a decision for
    the owner, with the cost written down in NEEDS_YOU.md.
    """
    ref = (_hub_cache() / ("models--" + _hf_repo(name).replace("/", "--"))
           / "refs" / "main")
    try:
        return ref.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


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


def chip() -> str:
    """This Mac's chip as a token ("Apple-M5-Pro"), or "" anywhere else or unknown.

    Recorded on a Mac because there the chip is the whole of what a decode speed belongs
    to - CPU and GPU are one part, and Whisper's speed and Parakeet's Metal speed are both
    numbers about it. On Windows the device line and the GPU name already carry that, and
    nothing there changes.
    """
    import subprocess
    import sys

    if sys.platform != "darwin":
        return ""
    try:
        out = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    token = "-".join(out.split())
    return token if _TOKEN.match(token) else ""


def identity(models=()) -> list[tuple[str, str]]:
    """Everything that decides what a measurement means, as (component, version).

    Gathered rather than assumed. Half the numbers in `docs/architecture.md` are decode
    latencies and word error rates, and every one of them belongs to a build: a
    ctranslate2 release changes the arithmetic, a model revision changes the weights, and
    neither announces itself. Without this a benchmark result six months old cannot be
    compared to a fresh one except by hoping.

    Costs several process starts and a handful of file reads, so callers run it off the
    startup path.
    """
    import platform

    out = list(_packages())
    out.append(("python", platform.python_version()))
    out.append(("os", _os_version()))
    if chip():
        out.append(("chip", chip()))
    for name in models:
        revision = model_revision(name)
        out.append((f"model:{name}", revision or "uncached"))
    for cli in ("codex", "claude"):
        version = _cli_version(cli)
        if version:
            out.append((f"cli:{cli}", version))
    return out


def record_identity(diag, models=(), extra=()) -> None:
    """Write `identity()` into the trace. Best-effort, like everything else here.

    `extra` is what the speech engine says about itself when it is not Whisper — the
    Parakeet build, its pinned model and its runtime — appended after the rest.
    """
    try:
        for component, version in [*identity(models), *extra]:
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


def bench_identity(models=(), clis=(), device=None) -> dict:
    """What produced a measurement, as one block for a result file.

    The same question `identity()` answers for the app's trace, in the shape a `.bench`
    result wants and without the parts it does not: no OS build, no numpy, and no CLI
    version unless the bench actually used one — each of those costs a process start,
    and most benches never touch a CLI at all.

    `device` belongs in here rather than beside it, and only became worth recording when
    it stopped being a constant: the same weights at the same revision decode on CPU or
    on CUDA now, the tiers the defaults pick differ between them, and a WER that does not
    say which one it came from is a number two runs can disagree on for a reason nothing
    in the file explains. Omitted when the caller does not know, never guessed.

    Records the model revisions rather than pinning them, for the reason
    `model_revision` gives: there is no complete table to pin from. What this does buy
    is that the pinning decision's own reopen condition — a hash that changed between
    two runs — becomes checkable from the results, which it was not while the identity
    lived only in a trace file that does not exist on this machine.
    """
    import importlib.metadata as md

    block: dict = {"date": time.strftime("%Y-%m-%d")}
    for name in ("faster-whisper", "ctranslate2"):
        try:
            block[name] = md.version(name)
        except Exception:
            block[name] = "absent"
    if device is not None:
        block["device"] = device
    if chip():
        # A Mac's: see `chip`. Absent elsewhere, so a Windows result file is unchanged.
        block["chip"] = chip()
        block["os"] = _os_version()
    block["models"] = {name: model_revision(name) or "uncached" for name in models}
    if clis:
        block["clis"] = {name: _cli_version(name) or "absent" for name in clis}
    return block
