"""Apple's on-device recogniser using speech assets managed by macOS.

The helper runs in a subprocess to isolate Objective-C failures from the interpreter.
Flow already shells out to `codex` and `claude`, so a process that reads audio and writes
text is a shape this app has. It also puts every Objective-C API behind a pipe, where a
crash is an exit code instead of a dead interpreter.

**What it costs, stated rather than discovered.** Apple's recogniser reports no
`no_speech_prob`, so `clean.py` falls to the narrow whole-utterance filler check it
documents for exactly this case, and `take_drops()` records what it discarded. Flow skips
the second command pass because this recogniser ignores `hotwords`, and applies
`clean_speech`, `lexicon`, and `dev_vocab` after decoding. The permission prompt is
attributed to the launching terminal, because this is not a signed bundle.
"""

from __future__ import annotations

from collections import deque
import hashlib
import hmac
import os
import struct
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import numpy as np

from . import fs_safe
from .asr import DROP_HISTORY, Drop
from .clean import apply_vocabulary, clean_speech, invented_reason, normalise
from .dev_vocab import DevVocabCorrector
from .lexicon import Lexicon

#: The helper's source, and where its build lands. Built into the user's cache rather
#: than into the checkout: a repo on a read-only share still has to work, and a binary
#: in a source tree is a thing that gets committed by accident.
SOURCE = Path(__file__).resolve().parent.parent / "native" / "flow_stt.swift"
#: Embedded into the binary at link time: the usage string macOS requires before it will
#: show the Speech Recognition dialog to a command-line tool (see the Swift header).
PLIST = SOURCE.with_name("flow_stt-Info.plist")
BUILD_DIR = Path.home() / ".flow" / "bin"
BINARY = BUILD_DIR / "flow-stt"
#: The SHA-256 of the source and plist the binary was built from. **A binary is rebuilt
#: when its source changes**, which it was not before: `build()` used to stop at "the
#: file exists", so a helper compiled by an older Flow ran forever after the Swift beside
#: it was fixed - here, without `--status` and without the usage string.
STAMP = BUILD_DIR / "flow-stt.source-sha256"

#: How long a build may take before it is called a failure. `swiftc` on a cold toolchain
#: is slow; a launch is not the place to find out how slow.
BUILD_TIMEOUT_SEC = 120.0
#: How long one utterance may take. The helper has its own 30 s bound inside; this is the
#: outer one for a process that has stopped answering at all.
DECODE_TIMEOUT_SEC = 40.0


class NotAvailable(RuntimeError):
    """This machine cannot run the native engine, with the reason in the message.

    One exception for every way of not having it — wrong platform, no toolchain, a build
    that failed, a permission the user declined — because every one of them means the
    same thing to the caller: report the reason the helper cannot start.
    """


def _run(argv: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                          check=False)


def _source_digest() -> str:
    digest = hashlib.sha256()
    for path in (SOURCE, PLIST):
        try:
            digest.update(path.read_bytes())
        except OSError:
            digest.update(b"absent")
    return digest.hexdigest()


def _up_to_date() -> bool:
    """Whether the built binary is intact and came from the source and plist here now."""
    bin_stamp = BINARY.with_name("flow-stt-bin.sha256")
    if fs_safe.is_link(BINARY) or fs_safe.is_link(STAMP) or fs_safe.is_link(bin_stamp):
        return False
    try:
        src_have = fs_safe.open_read_nofollow(STAMP, max_bytes=256).decode("utf-8").strip()
        if not src_have or not hmac.compare_digest(src_have, _source_digest()):
            return False
        bin_have = fs_safe.open_read_nofollow(bin_stamp, max_bytes=256).decode("utf-8").strip()
        if not bin_have:
            return False
        fs_safe.verify_owned_executable(BINARY, expected_sha256=bin_have)
        return True
    except (OSError, ValueError, UnicodeDecodeError):
        return False


_BUILD_LOCK = threading.Lock()


def _compile_argv(output: Path | None = None) -> list[str]:
    """`swiftc`'s arguments: the plist is linked in as `__TEXT,__info_plist` when present."""
    target = output or BINARY
    argv = ["/usr/bin/xcrun", "swiftc", "-O", "-parse-as-library", "-o", str(target), str(SOURCE)]
    if PLIST.exists():
        argv += ["-Xlinker", "-sectcreate", "-Xlinker", "__TEXT", "-Xlinker", "__info_plist",
                 "-Xlinker", str(PLIST)]
    return argv


def build(force: bool = False) -> Path:
    """Compile the helper if it is not already built. Returns the binary's path.

    Built on first use rather than shipped, because a prebuilt binary would have to be
    signed and notarised to be worth anything on a Mac, and an unsigned one is a
    Gatekeeper prompt with a worse story than the source it came from. `swiftc` is
    present wherever Xcode Command Line Tools are, which is most machines that have
    ever run `git`.
    """
    if sys.platform != "darwin":
        raise NotAvailable("the native engine is macOS only")
    with _BUILD_LOCK:
        if BINARY.exists() and not force and _up_to_date():
            return BINARY
        if not SOURCE.exists():
            raise NotAvailable(f"helper source missing: {SOURCE}")
        try:
            which = _run(["/usr/bin/xcrun", "--find", "swiftc"], 20.0)
        except (OSError, subprocess.SubprocessError) as exc:
            raise NotAvailable(f"no Swift toolchain: {exc}") from exc
        if which.returncode != 0:
            raise NotAvailable("no Swift toolchain - run: xcode-select --install")
        try:
            fs_safe.ensure_private_dir(BUILD_DIR)
        except OSError as exc:
            raise NotAvailable(f"build directory unsafe: {exc}") from exc
        tmp_binary = BUILD_DIR / f".flow-stt-{uuid.uuid4().hex}"
        bin_stamp = BINARY.with_name("flow-stt-bin.sha256")
        try:
            # `-parse-as-library` is required, not tuning: a single-file executable is
            # parsed as a script, and `@main` cannot coexist with script mode.
            # 25 s measured on an M5 Pro (Swift 6.4.2, warm toolchain), inside the bound.
            built = _run(_compile_argv(tmp_binary), BUILD_TIMEOUT_SEC)
            if built.returncode != 0:
                detail = (built.stderr or built.stdout or "").strip().splitlines()
                raise NotAvailable("build failed: " + (detail[-1] if detail else "no output"))
            if tmp_binary.exists():
                if os.name == "posix":
                    os.chmod(tmp_binary, 0o700)
                if fs_safe.is_link(BINARY):
                    raise NotAvailable(f"refusing symlinked helper path: {BINARY}")
                bin_digest = hashlib.sha256(fs_safe.open_read_nofollow(tmp_binary)).hexdigest()
                os.replace(tmp_binary, BINARY)
            elif BINARY.exists() and not fs_safe.is_link(BINARY):
                if os.name == "posix":
                    os.chmod(BINARY, 0o700)
                bin_digest = hashlib.sha256(fs_safe.open_read_nofollow(BINARY)).hexdigest()
            else:
                detail = (built.stderr or built.stdout or "").strip().splitlines()
                raise NotAvailable("build failed: " + (detail[-1] if detail else "no output"))
        except NotAvailable:
            raise
        except (OSError, subprocess.SubprocessError) as exc:
            raise NotAvailable(f"build failed: {exc}") from exc
        finally:
            try:
                tmp_binary.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            fs_safe.atomic_write_private(STAMP, _source_digest() + "\n")
            fs_safe.atomic_write_private(bin_stamp, bin_digest + "\n")
        except OSError:
            pass  # the binary works; the next launch rebuilds it, which costs time, not words
        return BINARY


def status(binary: Path | None = None, timeout: float = 10.0) -> dict[str, str]:
    """The helper's `--status`, as a dict, or {} when it cannot say.

    **It asks the user nothing**, which is the point: the authorization as it already
    stands, whether an en-US recogniser exists and runs on-device, and whether the usage
    string is embedded - so a launch can tell "denied" and "never asked" apart from
    "ready" without raising the dialog the probe raises. Measured on an M5 Pro, macOS 27.2:
    `auth=undetermined recognizer=true available=true on_device=true usage_string=true`
    on a Mac where Speech Recognition was never requested, exit 0, no dialog.
    """
    try:
        done = _run([str(binary or BINARY), "--status"], timeout)
    except (OSError, subprocess.SubprocessError):
        return {}
    if done.returncode != 0:
        return {}
    return dict(part.split("=", 1) for part in (done.stdout or "").split() if "=" in part)


#: What `status()`'s `auth` means for somebody reading the startup line. ASCII, like every
#: startup line (`say` may write to a cp437 console).
_AUTH_WHY = {
    "denied": ("Speech Recognition is switched off for the terminal you started Flow "
               "from - System Settings > Privacy & Security > Speech Recognition"),
    "restricted": "Speech Recognition is restricted on this Mac (a device policy)",
}


def available(compile_if_missing: bool = True,
              timeout: float = 60.0) -> tuple[bool, str]:
    """`(usable, why not)` for this machine, without starting a session on it.

    Runs the helper's own `--probe`, which is the only honest check: the engine exists
    when the OS says it does, the locale resolves, on-device recognition is supported —
    which needs Dictation enabled so macOS has downloaded the offline model — and the
    user has granted the permission. Anything less is a guess that fails later, in the
    middle of somebody's first sentence.

    During migration Flow probes only a previously compiled helper. Prompting for
    access or compiling a new recognizer would interrupt the Parakeet setup.
    """
    if not compile_if_missing and sys.platform == "darwin" and not BINARY.exists():
        return False, "no existing helper for migration"
    if not compile_if_missing and sys.platform == "darwin" and not _up_to_date():
        return False, ("existing helper is incompatible with migration - "
                       "use Parakeet setup")
    try:
        binary = build()
    except NotAvailable as exc:
        return False, str(exc)
    # Asked before the probe, because the probe *asks the user*: a decision already made
    # is said at once, and a launch never raises a dialog nobody asked it to.
    known = status(binary, min(timeout, 10.0))
    auth = known.get("auth", "")
    if auth in _AUTH_WHY:
        return False, _AUTH_WHY[auth]
    if known.get("on_device") == "false":
        return False, ("on-device recognition unavailable - enable Dictation in System "
                       "Settings so macOS downloads the offline model")
    if auth == "undetermined" and not compile_if_missing:
        return False, ("Speech Recognition has not been granted for migration - "
                       "use Parakeet setup")
    try:
        probe = _run([str(binary), "--probe"], timeout)
    except subprocess.TimeoutExpired:
        # Almost always the permission dialog, unanswered. Named as itself rather than
        # as a generic failure, because the fix is a click and the user should hear so.
        return False, ("probe timed out - grant Speech Recognition under "
                       "System Settings > Privacy & Security")
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"probe failed: {exc}"
    if probe.returncode != 0:
        return False, (probe.stderr or "probe refused").strip().splitlines()[-1]
    return True, ""


class _StderrRing:
    """Continuously drain helper stderr into a bounded ring buffer so the pipe never fills."""

    def __init__(self, stream) -> None:
        self._stream = stream
        self._lines: deque[str] = deque(maxlen=64)
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._thread = threading.Thread(
            target=self._drain, name="flow-stt-stderr", daemon=True,
        )
        self._thread.start()

    def _drain(self) -> None:
        try:
            while True:
                line = self._stream.readline()
                if not line or not isinstance(line, (bytes, bytearray)):
                    break
                text = bytes(line).decode("utf-8", "replace").strip()
                if text:
                    with self._lock:
                        self._lines.append(text[:500])
        except (OSError, ValueError, AttributeError):
            pass
        finally:
            self._done.set()

    def last_line(self, timeout: float = 0.2) -> str:
        self._done.wait(timeout)
        with self._lock:
            return self._lines[-1] if self._lines else ""


def _close_proc(proc: subprocess.Popen | None, *, wait: bool = True,
                stdin_closed: bool = False) -> None:
    """Close helper pipes and kill/reap `proc` if it is still running."""
    if proc is None:
        return
    if not stdin_closed and proc.stdin is not None:
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass
    if wait:
        if stdin_closed:
            try:
                proc.wait(timeout=2.0)
            except (OSError, subprocess.SubprocessError):
                pass
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=2.0)
            except (OSError, subprocess.SubprocessError):
                pass
    pipes = (proc.stdout, proc.stderr) if stdin_closed else (proc.stdin, proc.stdout, proc.stderr)
    for pipe in pipes:
        if pipe is not None:
            try:
                pipe.close()
            except (OSError, ValueError):
                pass


class NativeTranscriber:
    """Satisfies `asr.Transcriber` by talking to one long-lived helper process.

    Long-lived rather than one process per utterance, because starting a process and
    authorising a recogniser costs more than the decode does. The process is started
    lazily on the first decode — `load()` is what a caller uses to pay that cost at a
    moment of its choosing, as `Session._warm` does.
    """

    #: Set so `Session._pump_health`'s idle-unload check reads something true. There is
    #: no 605 MB to give back here — the models belong to the OS — but the session asks.
    loading = False
    #: Which engine this is, as `Session.engine` and the Models page name it.
    engine = "native"

    def __init__(
        self,
        binary: Path | None = None,
        lexicon: Lexicon | None = None,
        *,
        dev_vocab: bool = True,
        dev_corrector: DevVocabCorrector | None = None,
    ) -> None:
        self._binary = Path(binary) if binary else None
        self.lexicon = lexicon if lexicon is not None else Lexicon()
        self.dev_vocab = dev_vocab
        self._dev_corrector = dev_corrector
        self._proc: subprocess.Popen | None = None
        self._stderr_ring: _StderrRing | None = None
        #: One decode at a time over one pipe. `DecodeWorker` is single-threaded today,
        #: and this makes that a guarantee of this class rather than a fact about its
        #: caller.
        self._lock = threading.Lock()
        self._drops: list[Drop] = []
        self._drops_lock = threading.Lock()
        self._decode: dict | None = None

    # -- lifecycle ---------------------------------------------------------

    @property
    def loaded(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def load(self, final=None) -> None:
        """Start the helper. Repeated calls reuse the running helper."""
        with self._lock:
            self._ensure()

    def unload(self, *, wait: bool = False) -> None:
        """Close the helper down. Non-blocking by default so UI threads never stall."""
        with self._lock:
            proc, self._proc = self._proc, None
            self._stderr_ring = None
        if proc is None:
            return
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass
        if wait:
            _close_proc(proc, wait=True, stdin_closed=True)
        else:
            threading.Thread(
                target=_close_proc,
                args=(proc,),
                kwargs={"wait": True, "stdin_closed": True},
                name="flow-stt-stop",
                daemon=True,
            ).start()

    def take_drops(self) -> list[Drop]:
        """Return and clear the recorded rejections."""
        with self._drops_lock:
            out, self._drops = self._drops, []
            return out

    def take_decode(self) -> dict | None:
        decode, self._decode = self._decode, None
        return decode

    def _ensure(self) -> None:
        if self.loaded:
            return
        if self._proc is not None:
            _close_proc(self._proc)
            self._proc = None
            self._stderr_ring = None
        binary = self._binary or build()
        try:
            proc = subprocess.Popen(
                [str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise NotAvailable(f"could not start {binary}: {exc}") from exc
        self._proc = proc
        self._stderr_ring = _StderrRing(proc.stderr) if proc.stderr is not None else None

    def _readline_timed(self, proc: subprocess.Popen, timeout: float) -> bytes:
        assert proc.stdout is not None
        out: list[bytes | BaseException] = []
        done = threading.Event()

        def _read() -> None:
            try:
                out.append(proc.stdout.readline())
            except BaseException as exc:
                out.append(exc)
            finally:
                done.set()

        threading.Thread(target=_read, name="flow-stt-read", daemon=True).start()
        if not done.wait(timeout):
            _close_proc(proc)
            self._proc = None
            self._stderr_ring = None
            raise NotAvailable(f"helper timed out after {timeout:.0f} s")
        got = out[0]
        if isinstance(got, BaseException):
            raise got
        return got

    # -- the one method the protocol asks for ------------------------------

    def text(self, audio: np.ndarray, *, final: bool = False,
             hotwords: str = "") -> str:
        """Transcribe mono float32 at 16 kHz.

        Apple uses the same recogniser for partials and finals.

        `hotwords` is accepted and ignored too.
        """
        block = np.ascontiguousarray(audio, dtype=np.float32)
        if block.size == 0:
            return ""
        with self._lock:
            self._ensure()
            proc = self._proc
            if proc is None or proc.stdin is None or proc.stdout is None:
                raise NotAvailable("helper is not running")
            try:
                proc.stdin.write(struct.pack("<I", block.size))
                proc.stdin.write(block.tobytes())
                proc.stdin.flush()
                line = self._readline_timed(proc, DECODE_TIMEOUT_SEC)
            except NotAvailable:
                raise
            except (OSError, ValueError) as exc:
                _close_proc(proc)
                self._proc = None
                self._stderr_ring = None
                raise NotAvailable(f"helper stopped: {exc}") from exc
            if not line:
                # The helper died mid-utterance. Its stderr is the only account of why,
                # and losing it would make this the silent failure the whole file is
                # written against.
                detail = ""
                if self._stderr_ring is not None:
                    detail = self._stderr_ring.last_line()
                elif proc.stderr is not None:
                    try:
                        detail = proc.stderr.read().decode("utf-8", "replace").strip()
                    except (OSError, ValueError):
                        pass
                _close_proc(proc)
                self._proc = None
                self._stderr_ring = None
                raise NotAvailable(detail.splitlines()[-1] if detail
                                   else "helper exited without answering")
            raw = line.decode("utf-8", "replace").strip()
        if not raw:
            return ""
        reason = invented_reason(raw)
        cleaned = clean_speech(raw) if reason is None else ""
        if reason is None and not cleaned:
            reason = "filler"
        if reason is not None:
            self._decode = {"heard": raw, "corrected": normalise(raw), "word_scores": []}
            with self._drops_lock:
                self._drops.append(Drop(raw, reason, None, None, final))
                del self._drops[:-DROP_HISTORY]
            return ""
        corrected = apply_vocabulary(cleaned, self)
        self._decode = {"heard": raw, "corrected": corrected, "word_scores": []}
        return corrected
