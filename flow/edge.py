"""The Microsoft natural voices, reached the only way they can be (P9).

**This is the one part of Flow that sends anything off the machine, and it is off by
default.** Everything else — dictation, corrections, the lexicon, calibration, refinement
through an already-authenticated CLI — runs locally, and R9's "no API key" holds here too:
this engine needs no key and no account. But it is a network engine. Choosing one of these
voices means the *text of each spoken reply* is sent to Microsoft's speech service to be
synthesised. Nothing else goes with it: not audio, not the draft, not the workspace path.
Install the extra and pick the voice and you have opted into that; do neither and no
socket is ever opened. `docs/decisions.md` records the narrowing and its date.

**Why it exists at all.** `speak.installed_voices` documents the dead end: Windows 11
installs Ava, Guy and Sonia as MSIX packages for Narrator, ships a complete and valid SAPI
token for each, and then registers that token into a hive which does not exist, behind an
engine CLSID present in no COM store. They are on the disk, they are excellent, and no
public API on the machine can reach them. This service serves the same voice family. It is
the only way to hear them, which is why the guarantee was narrowed rather than the feature
dropped — and `flow/piper.py` remains the local answer for anyone who would rather not.

**Streaming, because the alternative is a second of silence.** The service returns MP3, not
PCM — there is no output-format parameter to ask otherwise — so a decode step is
unavoidable. PyAV decodes it locally. Buffering the whole reply
before decoding measured 1.18 s to first sound. Feeding the demuxer from a queue as the
bytes arrive measured 1.94 s, which was *worse*, because PyAV probes the stream before
returning and the probe waited on data. Capping the probe fixed it: `probesize` 2048 and
`analyzeduration` 0 give **0.58 s to first sound**, only 0.13 s behind the first byte off
the wire. That is network latency and nothing else, which is as good as this can be.

Synthesis runs about six times faster than playback, so once sound starts it does not
stall.
"""

from __future__ import annotations

from collections import deque
import json
import os
import queue
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # `speak` imports this module, so the Voice import cannot be circular.
    from .speak import Voice

HOME = Path.home() / ".flow"

#: The voice list, kept so the menu works without a network round trip — and so it works
#: at all on a machine that is offline right now but was not when it last ran. Refreshed
#: only when asked, because 322 voices do not change between sessions.
CACHE_PATH = HOME / "edge-voices.json"

#: What the service returns, and what `Synth` therefore resamples to. Fixed by the
#: `audio-24khz-48kbitrate-mono-mp3` format `edge_tts` requests and does not expose.
SAMPLE_RATE = 24000

#: Only English is offered. The service lists 322 voices across every locale it supports,
#: and putting all of them in a right-click menu would make the menu useless. Flow
#: produces English to read, which is the same reason `speak.pick` prefers it.
LOCALE_PREFIX = "en-"

#: English locales in the order they are offered, best first; everything else follows in
#: name order. This is ordering and not filtering — en-IN, en-NG and the rest are all
#: still in the menu, just below.
#:
#: It is load-bearing rather than cosmetic. `speak.pick` breaks a tie with `min`, which is
#: stable, so *list order decides what `--voice female` returns* once several voices match
#: on gender and engine. Left in the service's own order that was `en-AU-NatashaNeural`:
#: alphabetically first, Australian, and chosen for a user who asked only for "female".
#: The machine's own locale goes first so the answer sounds local, then the two largest.
PREFERRED_LOCALES = ("en-US", "en-GB")


#: Categories the service tags each voice with. `Cartoon` is a novelty voice — `en-US-Ana`
#: is tagged `Cartoon`/`Cute` — and must not be what someone who typed `--voice female`
#: gets, which is exactly what alphabetical order gave before this existed. `Conversation`
#: is ranked up for the obvious reason: converse mode is a conversation.
NOVELTY = "Cartoon"
CONVERSATIONAL = "Conversation"


def _system_locale() -> str:
    """This machine's locale as `en-GB`, or "" if it cannot be read.

    `ctypes` first, and on Windows that is the only branch that works. `locale.getlocale`
    returns `('English_United States', '1252')` there — a display name, not a tag — so the
    obvious implementation produced `Engli` after normalising and matched no locale at
    all. `GetUserDefaultLocaleName` returns `en-US`, which is what is wanted.

    On a Mac the answer is CoreFoundation's, for the same kind of reason. The POSIX locale
    comes from `LANG`, and a Mac sets that only in Terminal: a Flow started from Finder or
    the Dock has none, and with none set this module's interpreter reported `('C',
    'UTF-8')` (measured on macOS 27.2) - so a British Mac was ordered like an American one.
    `CFLocaleCopyCurrent` reads the region from System Settings whatever started the
    process: `en_US` here, in 2.7 ms, through the framework every Mac has, so no
    dependency. A region override arrives as `en_US@rg=gbzzzz`; the part before `@` is
    the tag.

    `locale.getlocale` is the last resort off Windows rather than `getdefaultlocale`,
    which is deprecated, slated for removal in Python 3.15, and warned so on every call.

    Best-effort and never raises: this only decides an ordering, so a wrong answer costs a
    voice from the wrong side of an ocean rather than a failure.
    """
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(85)
        if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85):
            return buf.value
    except (AttributeError, OSError, ValueError):
        pass
    if sys.platform == "darwin":
        tag = _mac_locale()
        if tag:
            return tag
    try:
        import locale as _locale

        if os.name == "nt" and hasattr(_locale, "getdefaultlocale"):
            # Windows keeps the call it always made here, for the reason the first
            # paragraph gives: `getlocale` answers with a display name there. Quietly,
            # and only while it exists - this is the fallback under a fallback.
            import warnings

            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                tag = _locale.getdefaultlocale()[0] or ""
        else:
            tag = _locale.getlocale()[0] or ""
    except (ValueError, AttributeError):
        return ""
    return _tag(tag)


def _tag(raw: str) -> str:
    """`en_GB`, `en_GB.UTF-8` or `en_GB@rg=...` as `en-GB`; "" for no locale at all."""
    tag = raw.split("@")[0].split(".")[0]
    return "" if tag in ("", "C", "POSIX") else tag.replace("_", "-")


def _mac_locale() -> str:
    """The System Settings region from CoreFoundation, or "" if it cannot be read."""
    try:
        import ctypes
        import ctypes.util

        path = ctypes.util.find_library("CoreFoundation")
        if not path:
            return ""
        cf = ctypes.cdll.LoadLibrary(path)
        cf.CFLocaleCopyCurrent.restype = ctypes.c_void_p
        cf.CFLocaleGetIdentifier.restype = ctypes.c_void_p
        cf.CFLocaleGetIdentifier.argtypes = [ctypes.c_void_p]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long,
                                          ctypes.c_uint32]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        current = cf.CFLocaleCopyCurrent()
        if not current:
            return ""
        try:
            buf = ctypes.create_string_buffer(128)
            # 0x08000100 is kCFStringEncodingUTF8. The identifier is borrowed from the
            # locale (a Get, not a Copy), so only the locale is released.
            ok = cf.CFStringGetCString(cf.CFLocaleGetIdentifier(current), buf, 128,
                                       0x08000100)
        finally:
            cf.CFRelease(current)
        return _tag(buf.value.decode("utf-8", "replace")) if ok else ""
    except (AttributeError, OSError, ValueError):
        return ""

#: How long to wait on the service when listing. Short: a slow network must not hold up
#: the menu, and there is a cache to fall back to.
LIST_TIMEOUT_SEC = 10.0

#: Bytes the demuxer may read before it decides what it is looking at. The default probe
#: is large enough to out-wait the network and cost a second of silence; see the module
#: docstring for the three measurements.
PROBE_SIZE = "2048"
BUFFER_SIZE = 4096

#: Audio held before the first sample is written, and frames per write after that. Both
#: mean here exactly what `piper.PREBUFFER_SEC` and `piper.CHUNK_FRAMES` mean there: a
#: cushion so a stalled producer does not break the reply up, and slices small enough that
#: `stop()` is heard promptly rather than at the end of the sentence.
PREBUFFER_SEC = 0.5
CHUNK_FRAMES = 4096
LATENCY = "high"
QUEUE_MAX = 64
CHUNK_TIMEOUT_SEC = LIST_TIMEOUT_SEC

#: Why a reply made no sound, in words for the person who asked for it. A silent reply
#: is still this engine's contract when the service fails - the session carries on - but
#: it used to be silent about *why* as well, and that is how "Preview does nothing"
#: reached the owner on 2026-11-23: the service had been refusing the installed copy for
#: six weeks (HTTP 403) and nothing on the screen had ever said so. `Synth.trouble` hands
#: one of these to whoever asked for the sound.
REFUSED = "Microsoft's voice service refused to speak"
RATE_LIMITED = "Microsoft's voice service is busy - try again shortly"
SERVER_ERROR = "Microsoft's voice service had an error - try again"
UNREACHABLE = "could not reach Microsoft's voice service - check the connection"
NO_SOUND = "Microsoft's voice service answered with no sound - try again"


def why_silent(exc: BaseException) -> str:
    """Which of the reasons above an exception from the service is.

    Read off the exception's shape, not its class: the classes are aiohttp's and
    edge-tts's, neither is imported until a reply is spoken, and both have renamed theirs
    before. A refusal carries the HTTP status; a network failure is an `OSError` or a
    timeout; anything else is the service answering and sending nothing usable.
    """
    import asyncio

    status = getattr(exc, "status", None)
    if status is None:
        status = getattr(exc, "status_code", None)
    if status in (401, 403):
        return REFUSED
    if status == 429:
        return RATE_LIMITED
    if isinstance(status, int) and 500 <= status < 600:
        return SERVER_ERROR
    if isinstance(exc, (OSError, asyncio.TimeoutError, TimeoutError)):
        return UNREACHABLE
    return NO_SOUND


def _linked(path) -> bool:
    return isinstance(path, Path) and (path.is_symlink() or path.is_junction())


def available() -> bool:
    """Whether the `edge` extra is installed. False is the ordinary case."""
    try:
        import av  # noqa: F401
        import edge_tts  # noqa: F401
    except Exception:
        return False
    return True


def rate_percent(rate: int) -> str:
    """`speak`'s SAPI rate as the percentage string the service takes.

    10% per step, so `speak.DEFAULT_RATE` of 1 is a touch quick — the same intent the SAPI
    path has. Clamped to what the service accepts.
    """
    return "%+d%%" % max(-50, min(100, rate * 10))


def _from_service(entry: dict) -> Voice | None:
    from .speak import Voice

    short = str(entry.get("ShortName") or "")
    locale = str(entry.get("Locale") or "")
    if not short or not locale:
        return None
    gender = str(entry.get("Gender") or "NotSet")
    # Named by ShortName for the reason `piper._read` names by file stem: `Voice.name` is
    # the only handle the menu, the profile, `--voice` and `Speaker`'s routing carry, so
    # it has to be unique. `ShortName` already is, service-wide. It also keeps the word
    # people search for — `--voice ava` still matches by substring.
    return Voice(
        name=f"Natural {short}",
        gender=gender if gender in ("Male", "Female") else "NotSet",
        culture=locale,
        engine="edge",
        path=short,
        sample_rate=SAMPLE_RATE,
    )


def _fetch() -> list[dict]:
    """Ask the service what it has. Network; returns [] rather than raising."""
    import asyncio

    import edge_tts

    async def go():
        return await asyncio.wait_for(edge_tts.list_voices(), LIST_TIMEOUT_SEC)

    try:
        return list(asyncio.run(go()))
    except Exception:
        return []


def _cached() -> list[dict]:
    if _linked(CACHE_PATH) or _linked(CACHE_PATH.parent):
        return []
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _write_cache(raw: list[dict]) -> None:
    if not isinstance(CACHE_PATH, Path):
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(json.dumps(raw), encoding="utf-8")
        return
    if _linked(CACHE_PATH.parent) or _linked(CACHE_PATH):
        return
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=CACHE_PATH.parent,
            prefix=".edge-voices-", suffix=".tmp", delete=False,
        ) as handle:
            tmp_path = handle.name
            json.dump(raw, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, CACHE_PATH)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


_CACHE: list[Voice] | None = None
_CACHE_LOCK = threading.Lock()


def voices(refresh: bool = False) -> list[Voice]:
    """The English natural voices, as `speak.Voice` rows the menu can render.

    Without `refresh=True` this never opens a socket: it reads `~/.flow/edge-voices.json`
    and nothing else. Only `refresh=True` asks the service, and the callers that pass it
    are each something a person did — adding the engine from Flow Home, or naming one of
    these voices (`speak.voices_changed`, `speak.pick`). So a session that has run before
    opens its menu with no socket at all, and a machine that is offline today still shows
    the voices it found yesterday.

    It used to fetch on a cold cache too, and that put a request to Microsoft on the
    launch path of every frozen download — which ships this extra — before anybody had
    chosen anything (decisions.md 2026-08-06, 2026-11-08). The catalogue request carries
    no reply text, but it is still a connection nobody asked for.

    Empty — not an error — when the extra is absent, or when nothing has asked for the
    catalogue yet. `speak.installed_voices` concatenates this with the other engines.
    """
    global _CACHE
    with _CACHE_LOCK:
        if _CACHE is not None and not refresh:
            return list(_CACHE)
        found: list[Voice] = []
        if available():
            raw = _fetch() if refresh else []
            if raw:
                try:
                    _write_cache(raw)
                except OSError:
                    pass  # A cache that cannot be written is slow, not broken.
            else:
                # Not asked to refresh, or asked while offline: what the last fetch found is
                # still the best answer, and reading it opens no socket.
                raw = _cached()
            order = [loc for loc in (_system_locale(),) if loc.startswith(LOCALE_PREFIX)]
            order += [loc for loc in PREFERRED_LOCALES if loc not in order]

            ranked: list[tuple[tuple, Voice]] = []
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                if not str(entry.get("Locale") or "").startswith(LOCALE_PREFIX):
                    continue
                if (v := _from_service(entry)) is None:
                    continue
                tag = entry.get("VoiceTag") or {}
                cats = tag.get("ContentCategories") or []
                ranked.append(((
                    # This tuple is what `--voice female` resolves through, because
                    # `speak.pick` breaks ties with a stable `min` and so takes whatever is
                    # first here. Every term below was put in by watching it pick badly.
                    order.index(v.culture) if v.culture in order else len(order),
                    NOVELTY in cats,           # a cartoon voice is never the right default
                    CONVERSATIONAL not in cats,  # converse mode is a conversation
                    # Plain before Multilingual: both match `--voice ava`, and
                    # `en-US-AvaNeural` is the one somebody means by "Ava". Name order alone
                    # returns the Multilingual variant, which is a different voice.
                    "Multilingual" in v.path,
                    v.name,
                ), v))
            ranked.sort(key=lambda pair: pair[0])
            found = [v for _, v in ranked]
        _CACHE = found
        return list(found)


def pcm(frame) -> bytes:
    """The real samples of a decoded frame, without the padding PyAV leaves after them.

    A function rather than an expression inline in `_play` because it is the fix for a bug
    that reached a user's ears and there should be somewhere to point a test at.

    An audio plane is allocated to an alignment boundary, so its buffer is longer than
    what was decoded into it: measured at 1216 bytes for 576 samples, on every one of 133
    frames of one reply. `bytes(plane)` returns all of it, and those extra 64 bytes are
    whatever the allocator last left there. Written to the device they are a burst of
    noise spliced into the speech every 1152 bytes — the words come through, the audio
    crackles the whole way, and that is how it was reported: "sounds good but breaking".
    """
    return bytes(frame.planes[0])[: frame.samples * 2]


class _Feeder:
    """A blocking file object over a queue, so the demuxer can pull as bytes arrive.

    `av.open` wants something with `read`; `edge_tts` produces chunks on an event loop in
    another thread. This is the join between them. `read` returns short only at the end of
    the stream, which is how the demuxer learns the file is over.
    """

    def __init__(self, q: queue.Queue) -> None:
        self._q = q
        self._chunks: deque[bytes] = deque()
        self._pos = 0
        self._avail = 0
        self._eof = False

    def read(self, n: int) -> bytes:
        if n <= 0:
            return b""
        while self._avail < n and not self._eof:
            item = self._q.get()
            if item is None:
                self._eof = True
                break
            if item:
                self._chunks.append(item)
                self._avail += len(item)
        if not self._avail:
            return b""
        take = min(n, self._avail)
        head = self._chunks[0]
        if len(head) - self._pos >= take:
            end = self._pos + take
            out = head[self._pos:end]
            self._avail -= take
            if end == len(head):
                self._chunks.popleft()
                self._pos = 0
            else:
                self._pos = end
            return out
        parts = []
        remaining = take
        while remaining:
            head = self._chunks[0]
            avail_head = len(head) - self._pos
            if avail_head <= remaining:
                parts.append(head[self._pos:] if self._pos else head)
                self._chunks.popleft()
                self._pos = 0
                remaining -= avail_head
            else:
                end = self._pos + remaining
                parts.append(head[self._pos:end])
                self._pos = end
                remaining = 0
        self._avail -= take
        return b"".join(parts)


class Synth:
    """Speech through the service, with the same five verbs `speak.Speaker` exposes.

    Constructed per voice by `speak.Speaker` when the chosen voice is one of these, and
    closed when the choice changes. Holds nothing expensive — there is no model to load,
    only a socket per utterance.
    """

    def __init__(self, voice: Voice, rate: int = 0) -> None:
        self._voice = voice
        try:
            rate = int(rate)
        except (TypeError, ValueError):
            rate = 0
        self._rate = max(-10, min(10, rate))
        self._lock = threading.Lock()
        self._stream_lock = threading.Lock()
        self._stream = None
        self._stream_closed: list[bool] | None = None
        self._q: queue.Queue | None = None
        #: Bumped by every `say` and every `stop`. Both worker threads compare it against
        #: the value they started with and return when they differ, which is what stops a
        #: cancelled reply from writing into the stream the next one is using.
        self._epoch = 0
        self._speaking = False
        self._deadline = 0.0
        self.started_at = None
        #: The latest reply's outcome: set when its first sound arrives from the service
        #: or when it is known that none will, with `_trouble` saying why in the second
        #: case. One event per reply, so a reader waiting on an earlier one is not woken
        #: by a later one's success.
        self._settled: threading.Event | None = None
        self._trouble = ""

    @property
    def voice(self) -> Voice:
        return self._voice

    def trouble(self, wait: float = 0.0) -> str:
        """Why the reply last asked for makes no sound, or "" if it has not failed.

        Waits up to `wait` seconds for the service to either send sound or fail, which
        is under a second for a refusal and about one for a first chunk. "" after the
        wait means "nothing wrong yet", not "it spoke": a slow network may still deliver.
        A reply the user cut off is not trouble.
        """
        with self._lock:
            settled = self._settled
        if settled is None:
            return ""
        settled.wait(max(0.0, wait))
        with self._lock:
            return self._trouble if settled is self._settled else ""

    @property
    def ready(self) -> bool:
        """Nothing to load, so this is just "is the extra installed"."""
        return available()

    @property
    def speaking(self) -> bool:
        """True while samples are still going to the speakers.

        The microphone is gated on this (`Session._pump_audio`), so the ceiling from
        `speak.py` is enforced here as it is in every engine — and it matters more here
        than anywhere else, because this one can be stalled by somebody else's network. A
        latched True would leave Flow permanently deaf, so the deadline is read by the
        reader and never depends on a worker that may itself be blocked on a socket.
        """
        stream = state = q = None
        with self._lock:
            if not self._speaking:
                return False
            if time.monotonic() >= self._deadline:
                self._epoch += 1
                self._speaking = False
                stream, self._stream = self._stream, None
                state, self._stream_closed = self._stream_closed, None
                q, self._q = self._q, None
            else:
                return True
        if q is not None:
            self._finish_queue(q)
        if stream is not None:
            self._close_stream(stream, state, abort=True)
        return False

    def _put(self, q: queue.Queue, item: bytes, epoch: int) -> bool:
        while True:
            with self._lock:
                if epoch != self._epoch:
                    return False
            try:
                q.put(item, timeout=0.1)
                return True
            except queue.Full:
                continue

    @staticmethod
    def _finish_queue(q: queue.Queue) -> None:
        while True:
            try:
                q.put_nowait(None)
                return
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass

    def _close_stream(self, stream, state: list[bool] | None, *, abort: bool) -> None:
        if abort:
            try:
                stream.abort()
            except Exception:
                pass
        with self._stream_lock:
            if state is not None:
                if state[0]:
                    return
                state[0] = True
            if not abort:
                try:
                    stream.stop()
                except Exception:
                    pass
            try:
                stream.close()
            except Exception:
                pass

    def _pull(self, text: str, q: queue.Queue, epoch: int,
              settled: threading.Event | None = None,
              stream_timeout: float | None = None) -> None:
        """Fetch MP3 from the service into `q`. Always terminates the queue with None,
        and always settles the reply: sound arrived, or `_trouble` says why not."""
        import asyncio
        from .speak import CEILING_SLACK_SEC, WORDS_PER_SEC

        heard = False
        why = ""
        budget = stream_timeout if stream_timeout is not None else (
            len(text.split()) / WORDS_PER_SEC + CEILING_SLACK_SEC + LIST_TIMEOUT_SEC * 2
        )

        async def go():
            nonlocal heard
            import edge_tts

            c = edge_tts.Communicate(text, self._voice.path, rate=rate_percent(self._rate))
            deadline = time.monotonic() + max(CHUNK_TIMEOUT_SEC, budget)
            it = c.stream().__aiter__()
            try:
                while True:
                    with self._lock:
                        if epoch != self._epoch:
                            return
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("edge-tts stream timed out")
                    try:
                        chunk = await asyncio.wait_for(
                            it.__anext__(), timeout=min(CHUNK_TIMEOUT_SEC, remaining)
                        )
                    except StopAsyncIteration:
                        break
                    with self._lock:
                        if epoch != self._epoch:
                            return
                    if isinstance(chunk, dict) and chunk.get("type") == "audio" and chunk.get("data"):
                        if not self._put(q, chunk["data"], epoch):
                            return
                        if not heard:
                            heard = True
                            if settled is not None:
                                settled.set()
            finally:
                aclose = getattr(it, "aclose", None)
                if aclose is not None:
                    try:
                        await aclose()
                    except Exception:
                        pass

        try:
            asyncio.run(go())
            if not heard:
                why = NO_SOUND
        except Exception as exc:
            # No network, a refused connection, a service error. The reply is silent and
            # the session carries on — the same contract every other engine here has.
            # What changed on 2026-11-23 is that the reason is kept, for `trouble`.
            if not heard:
                why = why_silent(exc)
        finally:
            with self._lock:
                # Only for the reply still wanted: one the user cut off was not refused.
                if why and epoch == self._epoch:
                    self._trouble = why
            if settled is not None:
                settled.set()
            self._finish_queue(q)

    def _play(self, q: queue.Queue, epoch: int) -> None:
        """Decode what arrives and write it to the device until one of them ends."""
        import av
        import sounddevice as sd
        from .audio import register_output_stream, unregister_output_stream

        stream = None
        container = None
        registered = False
        wrote_audio = False
        state = [False]
        current = False

        def open_stream():
            nonlocal stream, registered
            with self._lock:
                if epoch != self._epoch:
                    return None
            register_output_stream()
            registered = True
            s = sd.RawOutputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="int16", latency=LATENCY,
            )
            stream = s
            s.start()
            with self._lock:
                if epoch != self._epoch:
                    return None
                self._stream = s
                self._stream_closed = state
            return s

        def write_slice(s, data: bytes) -> bool:
            nonlocal wrote_audio
            with self._stream_lock:
                with self._lock:
                    if epoch != self._epoch or state[0]:
                        return False
                s.write(data)
            wrote_audio = True
            with self._lock:
                if self._epoch == epoch and self.started_at is None:
                    self.started_at = time.monotonic()
            return True

        try:
            container = av.open(
                _Feeder(q), format="mp3", buffer_size=BUFFER_SIZE,
                options={"probesize": PROBE_SIZE, "analyzeduration": "0"},
            )
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            need = int(SAMPLE_RATE * 2 * PREBUFFER_SEC)
            pending = bytearray()
            for frame in container.decode(container.streams.audio[0]):
                for out in resampler.resample(frame):
                    with self._lock:
                        if epoch != self._epoch:
                            return
                    pending += pcm(out)
                    if stream is None and len(pending) < need:
                        # A cushion before the first sample, for the reason
                        # `piper.PREBUFFER_SEC` explains at length: the producer here is a
                        # network rather than a model, but the failure is the same one —
                        # the device drains during a gap and the reply breaks up.
                        continue
                    if stream is None:
                        if open_stream() is None:
                            return
                    for i in range(0, len(pending), CHUNK_FRAMES * 2):
                        if not write_slice(stream, bytes(pending[i:i + CHUNK_FRAMES * 2])):
                            return
                    pending = bytearray()
            if pending:
                if stream is None and open_stream() is None:
                    return
                for i in range(0, len(pending), CHUNK_FRAMES * 2):
                    if not write_slice(stream, bytes(pending[i:i + CHUNK_FRAMES * 2])):
                        return
        except Exception:
            pass
        finally:
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass
            settled = None
            with self._lock:
                current = epoch == self._epoch
                if current:
                    self._speaking = False
                    self._stream = None
                    self._stream_closed = None
                    if self._q is q:
                        self._q = None
                    if not wrote_audio and not self._trouble:
                        self._trouble = NO_SOUND
                        settled = self._settled
            if settled is not None:
                settled.set()
            if stream is not None:
                self._close_stream(stream, state, abort=not current)
            if registered:
                unregister_output_stream()

    def say(self, text: str) -> bool:
        """Speak `text`, cutting off whatever is already speaking. False if silent."""
        if not text.strip() or not available():
            return False
        from .speak import CEILING_SLACK_SEC, WORDS_PER_SEC

        self.stop()
        # The ceiling covers the round trip as well as the speech, because this engine
        # waits on a network before its first sample.
        ceiling = (len(text.split()) / WORDS_PER_SEC + CEILING_SLACK_SEC
                   + LIST_TIMEOUT_SEC)
        q: queue.Queue = queue.Queue(maxsize=QUEUE_MAX)
        settled = threading.Event()
        with self._lock:
            self._epoch += 1
            epoch = self._epoch
            # Set before either worker starts, for the reason `speak.Speaker.say` gives:
            # the microphone has to be gated before the first sample, or the reply's
            # opening syllable is transcribed as the user's.
            self.started_at = None
            self._speaking = True
            self._deadline = time.monotonic() + ceiling
            self._settled, self._trouble = settled, ""
            self._q = q
        threading.Thread(target=self._pull, args=(text, q, epoch, settled, ceiling),
                         daemon=True, name="edge-pull").start()
        threading.Thread(target=self._play, args=(q, epoch),
                         daemon=True, name="edge-play").start()
        return True

    def stop(self) -> bool:
        """Cut off the current reply — the user has taken the answer back.

        Bumping the epoch ends both workers at their next check. `abort` rather than
        `stop` on the device, which is the difference between silence now and silence
        after the rest of the sentence has played.
        """
        with self._lock:
            self._epoch += 1
            self._speaking = False
            stream, self._stream = self._stream, None
            state, self._stream_closed = self._stream_closed, None
            q, self._q = self._q, None
        if q is not None:
            self._finish_queue(q)
        if stream is not None:
            self._close_stream(stream, state, abort=True)
        return True

    def close(self) -> None:
        self.stop()
