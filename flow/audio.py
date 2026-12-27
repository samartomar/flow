"""Microphone capture and end-of-speech detection.

Two things live here:

`Mic`         - pulls float32 mono blocks off the input device into a bounded queue.
`SpeechGate`  - decides when the user started and stopped talking.

`SpeechGate` is an RMS gate with an adaptive noise floor rather than Silero VAD.
That is a deliberate choice: Silero would mean carrying `onnxruntime` for a question
this only has to answer coarsely ("has the talking stopped?"), where being 200 ms late
is invisible to the user because the draft is held rather than sent (R5). Twenty lines
of stdlib maths beats a 13 MB dependency here.
"""

from __future__ import annotations

import contextlib
import math
import threading
import time
from collections import deque
from concurrent.futures import Future, InvalidStateError

import numpy as np


class _LazySounddevice:
    """`sounddevice`, imported the first time anything here asks for it.

    Measured 172 ms at import on this machine — PortAudio initialises and enumerates
    every host API the moment the module loads — and `flow.session` imports this file
    before the pill exists, so that cost was paid on the path that puts the window on
    screen. A `Mic` is constructed at startup but opens nothing; the first attribute
    read here is the first time a stream is opened or a device is listed, which is
    after the window is up.

    A proxy rather than an import inside each method so the name stays a module
    attribute: `tests/test_resilience.py` patches `audio.sd` with a fake, and that has
    to keep working.
    """

    _module = None

    def __getattr__(self, name: str):
        if _LazySounddevice._module is None:
            import sounddevice

            _LazySounddevice._module = sounddevice
        return getattr(_LazySounddevice._module, name)


sd = _LazySounddevice()

from . import SAMPLE_RATE

BLOCK = 1024  # 64 ms at 16 kHz — fine enough for a responsive level meter (R13)

#: How long PortAudio may go without handing over a block before the stream counts as
#: dead, whatever the stream says about itself.
#:
#: **This is not a silence heuristic, and the distinction is the whole reason it is
#: allowed to exist.** A working microphone in a silent room delivers blocks of
#: near-zero samples at exactly the rate a loud one does. What is timed here is
#: *delivery* — PortAudio's own half of the contract — and never loudness. `SpeechGate`
#: below is the only thing in this file with an opinion about how loud a block is, and
#: it is deliberately not consulted here.
#:
#: Two seconds, measured rather than guessed. On this machine (PortAudio 19.7-devel,
#: sounddevice 0.5.5, a USB mic at 16 kHz/1024) the gap between callbacks is a median
#: **63.0 ms** — the block period — with a p99 of 79 ms and a maximum of 79 ms when
#: nothing else is running. Under four CPU-bound threads, standing in for a decode
#: running beside capture, the median does not move and the worst gap seen over ~109 s
#: is **453 ms**. Two seconds is 4.4x that worst case and 31 block periods.
#:
#: That much headroom is right because this is the *backstop*, not the detector. The
#: detector is `InputStream.active`, which flips within one 30 ms frame; this only has
#: to catch a host API that keeps reporting a dead stream as running. A false positive
#: tears down a working stream mid-sentence, so the bias is deliberately toward late.
STALL_SEC = 2.0

# Bounds on the adaptive noise floor. Without them, a stretch of true digital silence
# drags the floor arbitrarily low and every subsequent block reads as speech.
#
# The minimum was −70 dB, and the first live-microphone run showed what that costs: a
# quiet room with a decent USB mic measures **−96.7 dB**, so the floor could never
# descend to meet it. It stayed pinned at its −55 dB start, the trigger stayed at
# −45 dB, and the gate simply never opened. The adaptive floor was not adapting at
# all — every file-driven test had either speech or true digital silence in it, and
# neither exercises a real room's noise floor.
FLOOR_MIN_DB = -100.0
FLOOR_MAX_DB = -25.0

#: How much audio to keep from *before* the gate opened, in blocks of 64 ms.
#:
#: Defect 5: a gate can only open after it has heard something loud enough, so the
#: quiet head of the word that opened it is already gone. That head is not silence —
#: it is the unaspirated stop, the soft fricative, the approximant that carries the
#: consonant. Deleting it turns "delete" into "leet". The cost of keeping it is
#: bounded and tiny: four blocks of float32 at 16 kHz is 16 kB.
PREROLL_BLOCKS = 4


_pa_lock = threading.RLock()
_output_streams = 0
_active_opens = 0
_closing_streams = 0

#: Maximum time `Mic.stop()` waits for PortAudio's `stop()` + `close()` before
#: detaching the teardown thread so an upstream CoreAudio AB-BA deadlock
#: (`FinishStoppingStream` <-> `startStopCallback`) can never freeze the UI thread.
STOP_TIMEOUT_SEC = 0.75


def register_output_stream() -> None:
    """Record an active PortAudio output stream so `refresh_devices()` stands down."""
    global _output_streams
    with _pa_lock:
        _output_streams += 1


def unregister_output_stream() -> None:
    """Release an active PortAudio output stream registration."""
    global _output_streams
    with _pa_lock:
        _output_streams = max(0, _output_streams - 1)


def active_output_streams() -> int:
    """Number of currently registered in-process PortAudio output streams."""
    with _pa_lock:
        return _output_streams


@contextlib.contextmanager
def output_stream_guard():
    """Keep PortAudio alive across the lifetime of a `RawOutputStream`."""
    register_output_stream()
    try:
        yield
    finally:
        unregister_output_stream()


def rms_db(block: np.ndarray) -> float:
    n = len(block)
    if n == 0:
        return -180.0
    vec = block if block.ndim == 1 else block.ravel()
    mean_sq = float(np.dot(vec, vec)) / n
    if mean_sq < 0.0:
        return math.nan
    return 20.0 * math.log10(math.sqrt(mean_sq) + 1e-9)


def refresh_devices() -> bool:
    """Make PortAudio look at the machine's audio hardware again. True if it did.

    PortAudio takes its device list once, when it initialises, and never looks again.
    The headset plugged in after launch is not in that list, and neither is the new
    system default that arrived with it — so `device=None`, which means "whatever the
    default input is", keeps meaning the default *as it was at startup*. That is
    precisely the wrong answer for the one case reopening exists to serve: the user
    plugged something in, and the new default is what they want. Terminating and
    re-initialising is what sounddevice offers for this, and it is the only thing that
    does.

    Costs 12.2 ms on this machine (11.5-13.8 ms over six rounds), with a 20.6 ms reopen
    behind it — small enough to pay on every attempt rather than reason about when it is
    needed.

    **Only safe when this process has no PortAudio stream open at all**, and the second
    half of that sentence is the trap. `Pa_Terminate` closes every open stream, and the
    Python object still holding one is then pointing at freed memory — a use-after-free
    on the next write or close, which no `except` catches. `Mic.restart` closes its own
    stream first, but Flow has a *second* PortAudio user: a spoken reply, played through
    a `RawOutputStream` by `flow/piper.py` and `flow/edge.py`. Only the session can see
    whether one is playing, which is why `Session._pump_device` holds the whole recovery
    while Flow is talking rather than this function trying to decide for itself.

    Never raises otherwise. This runs on the recovery path, where the caller already has
    one failure to report and a second one from the diagnosis would bury it; False here
    only means the reopen behind it is working from the older list.
    """
    with _pa_lock:
        if _output_streams > 0 or _active_opens > 0 or _closing_streams > 0:
            return False
        try:
            sd._terminate()
            sd._initialize()
            return True
        except Exception:
            return False


class NotConnected(OSError):
    """The microphone somebody chose by name is not in today's device list."""


class Mic:
    """Bounded, non-blocking capture, and whether it is still happening.

    The queue drops the oldest block when full rather than growing. If the consumer
    stalls (a slow decode, say), memory stays flat and we lose audio instead of
    accumulating an ever-growing backlog — the right trade for R8.

    The second job is `trouble`. A microphone that fails at startup fails loudly, but
    one that goes away *mid-session* — a headset unplugged, a Bluetooth link dropping,
    Windows moving the default device out from under an open stream — fails as an
    absence: the callback simply stops being called. Nothing raises on the session's
    thread, so this object is where the question "is capture still happening" has to be
    answerable, and it answers it from PortAudio's own signals rather than from the
    audio (see `trouble` and `STALL_SEC`).
    """

    def __init__(self, device: int | None = None, max_blocks: int = 256) -> None:
        self._device = device
        #: The name of a microphone somebody chose (Flow Home, or the profile at launch),
        #: or None. The index above is still the pin; this is how `start` finds the
        #: same microphone again after the machine's device list has changed under it.
        self.want: str | None = None
        self._max_blocks = max(0, max_blocks)
        self._q: deque[np.ndarray] = deque(maxlen=self._max_blocks)
        self._stream: sd.InputStream | None = None
        self._live_by_stream: dict[int, list[bool]] = {}
        self.stop_timeouts = 0
        self._open_result: Future | None = None
        self._open_thread: threading.Thread | None = None
        self._level = -90.0
        self.dropped = 0
        #: Monotonic time of the last block PortAudio handed over, and the whole of the
        #: liveness check. Written on the PortAudio thread and read on the session's; a
        #: float store is atomic under the GIL, so this deliberately does *not* take
        #: `_lock` — the callback must never queue behind a reader.
        self._last_block = 0.0
        #: Set by PortAudio's own `finished_callback` when a stream ends without our
        #: having asked it to. The earliest death signal there is, and the only pushed
        #: one; `_stopping` is what keeps our own teardown from setting it.
        self._ended = False
        self._stopping = False
        #: What the open stream is called, read once at open time. Recorded rather than
        #: asked for later because the question is unanswerable exactly when it matters:
        #: `device_name` has to reach PortAudio, and a device that is being unplugged is
        #: the case where that fails. A pinned index that reopens onto a different name
        #: is the one substitution Flow can make without choosing to, and this is what
        #: lets the session notice and say so.
        self.opened_name = ""
        #: How many callbacks arrived with PortAudio's input-overflow flag set: audio
        #: the hardware threw away before Flow ever saw it. Distinct from `dropped`,
        #: which is this process's own queue discarding blocks it did receive. Counted
        #: rather than ignored because invariant 4 does not care which side of the API
        #: lost the words.
        self.overflows = 0

    def _callback(self, indata, _frames, _time, status) -> None:
        # Runs on the PortAudio thread: no allocation-heavy or blocking work here.
        #
        # The timestamp first, and before anything that could go wrong with the block
        # itself: a block that arrived is proof this stream is still delivering,
        # whatever else is true of it.
        self._last_block = time.monotonic()
        if status:
            # Over/underflows are non-fatal — the level meter will show the gap — and a
            # status flag is emphatically *not* how a device announces that it is gone;
            # there is no such flag. What it does announce is loss, and an input
            # overflow is audio dropped in the driver, upstream of the queue. Counted
            # here, said out loud by `Session._pump_overflow`.
            if status.input_overflow:
                self.overflows += 1
        block = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
        level = rms_db(block)
        if math.isfinite(level):
            self._level = level
        if self._max_blocks == 0:
            self.dropped += 1
            return
        if len(self._q) >= self._max_blocks:
            try:
                self._q.popleft()
                self.dropped += 1
            except IndexError:
                pass
        self._q.append(block)

    @property
    def opening(self) -> bool:
        return self._open_result is not None or (
            self._open_thread is not None and self._open_thread.is_alive()
        )

    def start(self) -> None:
        self._check_opening()
        stream = self._open_stream()
        assert stream is not None  # synchronous opens cannot be cancelled
        self._accept_stream(stream)

    def start_in_background(self) -> None:
        global _active_opens
        self._check_opening()
        # Leave the future cancellable while the driver is opening. If the hold
        # ends first, the worker owns closing any late stream.
        self.drain()
        result = self._open_result = Future()
        self._open_thread = threading.Thread(
            target=self._open_in_background, args=(result,), name="mic-open", daemon=True,
        )
        with _pa_lock:
            _active_opens += 1
        try:
            self._open_thread.start()
        except Exception:
            with _pa_lock:
                _active_opens = max(0, _active_opens - 1)
            raise

    def _check_opening(self) -> None:
        if self.opening:
            raise OSError("Windows is still opening the microphone")

    def _open_in_background(self, result: Future) -> None:
        global _active_opens
        try:
            try:
                stream = self._open_stream(result)
            except Exception as exc:
                try:
                    result.set_exception(exc)
                except InvalidStateError:
                    pass  # the hold ended while the driver was opening
                return
            if stream is None:
                return
            opened_name = self._stream_device_name(stream)
            try:
                result.set_result((stream, opened_name))
            except InvalidStateError:
                self._teardown_stream(stream)
        finally:
            with _pa_lock:
                _active_opens = max(0, _active_opens - 1)

    def finish_start(self) -> bool:
        result = self._open_result
        if result is None or not result.done():
            return False
        self._open_result = None
        got = result.result()
        stream, opened_name = got if isinstance(got, tuple) else (got, None)
        self._accept_stream(stream, opened_name)
        return True

    def _accept_stream(self, stream: sd.InputStream, opened_name: str | None = None) -> None:
        self._stream = stream
        self.opened_name = self._stream_device_name(stream) if opened_name is None else opened_name

    def _open_stream(self, result: Future | None = None) -> sd.InputStream | None:
        # A microphone chosen by name is opened by name, every time: indexes are handed
        # out in enumeration order, so once anything is plugged in or pulled out its old
        # one can belong to a different microphone. Not in the list is refused rather
        # than opened by that old number — never quietly recording through something
        # nobody chose. Asked before anything below changes, so a refusal leaves this
        # object as it was, and the session's retry asks again until it is back.
        if self.want:
            index = find_input(self.want)
            if index is None:
                raise NotConnected(f"{self.want} is not connected")
            self._device = index
        # Ask the device for 16 kHz mono directly and let the driver resample; the
        # local mic is natively 44.1 kHz stereo, and doing it here would mean writing
        # a resampler we do not need.
        self._ended = False
        self._stopping = False
        live = [True]

        def _on_block(indata, frames, time_info, status) -> None:
            if not live[0]:
                return
            self._callback(indata, frames, time_info, status)

        def _on_finished() -> None:
            if not live[0]:
                return
            self._finished()

        with _pa_lock:
            stream = sd.InputStream(
                device=self._device,
                channels=1,
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK,
                dtype="float32",
                callback=_on_block,
                # PortAudio's own "this stream is over", however it got there — including a
                # host API abandoning a device that has been removed, which raises nowhere.
                finished_callback=_on_finished,
            )
        if result is not None and result.cancelled():
            live[0] = False
            with _pa_lock:
                stream.close()
            return None
        self._live_by_stream[id(stream)] = live
        # Start the liveness clock after the driver returns. It measures delivery
        # of the first callback, which can take another 111-266 ms.
        self._last_block = time.monotonic()
        try:
            stream.start()
        except Exception:
            self._live_by_stream.pop(id(stream), None)
            live[0] = False
            with _pa_lock:
                stream.close()
            raise
        return stream

    def _teardown_stream(self, stream: sd.InputStream, *, timeout: float | None = None) -> bool:
        """Stop and close `stream` off-thread with a hard join timeout.

        Returns True when teardown completed within `timeout`, or False when PortAudio
        stalled (e.g. CoreAudio `FinishStoppingStream` <-> `startStopCallback` deadlock)
        and the worker was detached as a daemon thread.
        """
        global _closing_streams
        live = self._live_by_stream.pop(id(stream), None)
        if live is not None:
            live[0] = False
        wait_sec = STOP_TIMEOUT_SEC if timeout is None else timeout
        err: list[BaseException | None] = [None]

        def _worker() -> None:
            global _closing_streams
            try:
                try:
                    stream.stop()
                except BaseException as exc:
                    err[0] = exc
                finally:
                    try:
                        with _pa_lock:
                            stream.close()
                    except BaseException as exc:
                        if err[0] is None:
                            err[0] = exc
            finally:
                with _pa_lock:
                    _closing_streams = max(0, _closing_streams - 1)

        with _pa_lock:
            _closing_streams += 1
        closer = threading.Thread(target=_worker, name="mic-stop", daemon=True)
        try:
            closer.start()
        except Exception:
            with _pa_lock:
                _closing_streams = max(0, _closing_streams - 1)
            raise
        closer.join(timeout=wait_sec)
        if closer.is_alive():
            self.stop_timeouts += 1
            return False
        if err[0] is not None:
            raise err[0]
        return True

    def _finished(self) -> None:
        """PortAudio's own end-of-stream, delivered on the PortAudio thread.

        Recorded only when nobody here asked for it, which is what makes it evidence:
        a stream that finished with no `stop()` behind it finished because the device
        did. `stop()` claims the flag before it calls into PortAudio, since this fires
        from inside that call and would otherwise file our own teardown as a fault.
        """
        if not self._stopping:
            self._ended = True

    def stop(self, *, wait: bool = False) -> None:
        result, self._open_result = self._open_result, None
        if result is not None and not result.cancel() and result.exception() is None:
            # The worker handed the stream back just before cancellation.
            got = result.result()
            self._stream = got[0] if isinstance(got, tuple) else got
        self._ended = False
        self.opened_name = ""
        if self._stream is not None:
            self._stopping = True
            stream, self._stream = self._stream, None
            self._teardown_stream(stream)
        thread = self._open_thread
        if thread is not None and thread is not threading.current_thread():
            if wait:
                thread.join(timeout=2.0)
            if not thread.is_alive():
                thread.join(0)
                self._open_thread = None

    def __enter__(self) -> "Mic":
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()

    @property
    def level_db(self) -> float:
        return self._level

    @property
    def trouble(self) -> str:
        """Why capture is not working, in one ASCII phrase — or "" while it is.

        A dead PortAudio stream stops delivering blocks without raising anywhere the
        session can see, so over a long run this has to be polled (R8). Four questions,
        cheapest and most certain first, and every one of them reads a signal PortAudio
        itself produces rather than inferring anything from the audio:

        1. **Is there a stream at all.** Nothing opened yet, or `stop()` closed it.
        2. **Did PortAudio end it.** `finished_callback` fires when a stream finishes
           for any reason that was not our own `stop()` — a callback raising
           `CallbackAbort`, a host API giving up on a device that has been removed.
        3. **Does it still say it is running.** `Pa_IsStreamActive`, measured at
           **0.43 us** a call here, which is what makes it affordable on every 30 ms
           frame rather than on a five-second heartbeat. A raise counts as an answer:
           a stream whose device is being pulled can throw out of the accessor, and an
           exception from the stream machinery is a death signal like any other.
        4. **Is it still delivering.** The backstop for a host API that reports a dead
           stream as active — see `STALL_SEC`, which times *blocks arriving*, not
           quiet. Silence is a working microphone in a quiet room.

        A phrase and not a bool because the session has to say what happened, and a
        note reading "the microphone stopped" with no reason attached is the kind
        people learn to scroll past. ASCII because it ends up in a note and notes are
        also printed (`__main__.say`).
        """
        stream = self._stream
        if stream is None:
            return "capture is not open"
        if self._ended:
            return "PortAudio ended the stream"
        try:
            if not stream.active:
                return "the stream stopped running"
        except Exception as exc:
            return f"the stream could not be read ({type(exc).__name__})"
        quiet = time.monotonic() - self._last_block
        if quiet >= STALL_SEC:
            return f"no blocks arrived for {quiet:.1f} s"
        return ""

    @property
    def active(self) -> bool:
        """False if the device went away mid-session (unplugged, driver reset).

        `trouble` asked as a yes/no, for the callers that only need to draw a label
        with the answer. One implementation, so the pill's `NO INPUT` and the session's
        recovery can never disagree about whether there is a microphone.
        """
        return not self.trouble

    @property
    def pinned(self) -> int | None:
        """The device index a person chose, or None for "whatever is default".

        What reopening is allowed to do turns on this. With no pin, the right device
        after a change is whatever the system now calls default, and following it is
        the feature — plug in a headset and Flow moves to it. With a pin, the index is
        an instruction, and quietly opening a different microphone because this one
        stopped answering would be Flow overruling it in the one direction nobody can
        check: a recording that keeps going, from somewhere else.
        """
        return self._device

    def _stream_device_name(self, stream: sd.InputStream | None) -> str:
        try:
            index = stream.device if stream is not None else self._device
            if index is None:
                index = sd.default.device[0]
            return str(sd.query_devices(index)["name"])
        except Exception:
            return ""

    @property
    def device_name(self) -> str:
        """Which input device this is, by name, or "" when it cannot be named.

        By name and never by index: indexes are assigned in enumeration order and shift
        when anything is plugged in, so a stored index would quietly come to mean a
        different microphone — which is the exact confusion the profile records this to
        catch. Asks the open stream first, because `device=None` means "whatever the
        system default is" and the answer to that changes between sessions.

        Never raises. This is decoration on an advisory note, and PortAudio will happily
        refuse to describe a device that is being unplugged as we ask.

        The name is whatever the host API gives, truncation included — MME caps device
        names at 31 characters, so the local mic reports as "OBSBOT Tiny 3 Lite
        Microphone (" with the bracket left open. Compared, not parsed, so a stable
        truncation is as good as a full name.
        """
        return self._stream_device_name(self._stream)

    def restart(self) -> None:
        """Close whatever is left, and open again against the machine as it is now.

        The refresh in the middle is the whole difference between this and
        `stop(); start()`, and without it the auto-device promise is empty: `device=None`
        would reopen onto the default *as it was at launch*, which is the one answer
        guaranteed to be wrong when the reason for reopening is that the hardware
        changed. A pinned index is re-read from the same fresh list, so `--device 3`
        keeps meaning index 3 on the machine as it is now — and `opened_name` is what
        lets the caller notice when index 3 has become a different microphone. A
        microphone chosen by name is found again by name in that same fresh list, and
        one that is not there raises `NotConnected` rather than opening its old index
        (`start`).

        Between the close and the open, because that is the only window in which
        `refresh_devices` is safe — read its second paragraph before moving this line.
        """
        self.stop()
        self.refresh()
        self.start()

    def refresh(self) -> bool:
        """`refresh_devices`, reachable through the object the session already holds.

        A method rather than the bare function at the session's call sites, so a fake
        microphone simply does not have it and the suite never terminates the real
        PortAudio — the `getattr` idiom `dropped` and `trouble` are read through.
        """
        thread = self._open_thread
        if thread is not None and thread is not threading.current_thread():
            if thread.is_alive():
                thread.join(timeout=0.05)
            if not thread.is_alive():
                self._open_thread = None
        return not self.opening and refresh_devices()

    def use(self, name: str | None) -> str:
        """Capture from the input device called `name`, or the system default for None.

        Returns "" when it switched, or why it did not. The stream is reopened only if
        one was open, so choosing a microphone while Flow is not listening changes what
        the next arm opens and nothing else.

        The device list is refreshed first, between the close and the open — the only
        window in which that is safe (see `refresh_devices`) — so a headset plugged in
        after launch can be chosen. **The caller has to know no reply is playing**, for
        the reason that function's second paragraph gives; `Session.set_microphone`
        refuses while Flow is talking.

        A name that is not connected leaves the old device in place and reopened: a
        failed switch must not be the thing that leaves somebody with no microphone.
        """
        if self.opening:
            return "Windows is still opening the microphone"
        if active_output_streams() > 0:
            return "finish the reply first - switching the microphone would cut it off"
        was_open = self._stream is not None
        old_device, old_want = self._device, self.want
        if was_open:
            self.stop()
        self.refresh()
        index = None
        if name:
            index = find_input(name)
            if index is None:
                if was_open:
                    try:
                        self.start()
                    except (OSError, NotConnected) as exc:
                        return f"{name} is not connected (could not reopen previous microphone: {exc})"
                return f"{name} is not connected"
        self._device = index
        self.want = name or None
        if was_open:
            try:
                self.start()
            except (OSError, NotConnected) as exc:
                self._device, self.want = old_device, old_want
                try:
                    self.start()
                except (OSError, NotConnected) as rollback_exc:
                    return (
                        f"could not switch to {name or 'the system default'} "
                        f"({exc}; previous microphone failed too: {rollback_exc})"
                    )
                return f"could not switch to {name or 'the system default'}: {exc}"
        return ""

    def drain(self) -> list[np.ndarray]:
        """Take every block captured since the last call."""
        out = []
        while True:
            try:
                out.append(self._q.popleft())
            except IndexError:
                return out


#: Names a host API gives its "the default device" entry. See `input_devices`.
STAND_INS = ("Microsoft Sound Mapper", "Primary Sound Capture Driver")


def input_devices() -> list[dict]:
    """The microphones a person could choose, once each: `{"index", "name", "default"}`.

    Windows lists every device once per host API — MME, DirectSound, WASAPI and WDM-KS
    each number it again, and MME truncates the name to 31 characters — so the raw list
    shows one headset four times under three spellings. Only the default input's host
    API is kept, which is the one `device=None` opens through, so the names here are
    exactly the names `Mic.device_name` reports and the choice round-trips.

    The host API's own stand-ins for "whatever the default is" — MME's Sound Mapper,
    DirectSound's Primary Sound Capture Driver — are left out: the page's first choice
    is already "the system default", and a second row meaning the same thing under a
    driver's name is a choice nobody can tell apart from the first.

    Never raises. This fills a settings page, and PortAudio refusing to describe a
    device that is being unplugged must cost that page one row, not the page.
    """
    try:
        default = sd.default.device[0]
        devices = sd.query_devices()
    except Exception:
        return []
    try:
        api = sd.query_devices(default)["hostapi"] if default is not None and default >= 0 \
            else None
    except Exception:
        api = None
    out = []
    for index, dev in enumerate(devices):
        try:
            if dev["max_input_channels"] <= 0:
                continue
            if api is not None and dev["hostapi"] != api:
                continue
            name = str(dev["name"])
            if name.startswith(STAND_INS):
                continue
            out.append({"index": index, "name": name, "default": index == default})
        except Exception:
            continue
    return out


def find_input(name: str) -> int | None:
    """The index of the input device called `name` in today's list, or None.

    By name because indexes shift whenever anything is plugged in (see
    `Mic.device_name`); exact match first, then a prefix either way, which is what
    survives MME's 31-character truncation of the same device's name.
    """
    if not name:
        return None
    devices = [dev for dev in input_devices() if dev["name"]]
    for dev in devices:
        if dev["name"] == name:
            return dev["index"]
    for dev in devices:
        if dev["name"].startswith(name) or name.startswith(dev["name"]):
            return dev["index"]
    return None


class SpeechGate:
    """Adaptive-threshold speech detector with hangover.

    While quiet, the noise floor tracks the room. Speech starts when a block rises
    `margin_db` above that floor and stops after `hang_ms` of continuous quiet, so
    natural pauses mid-sentence do not end the utterance.
    """

    def __init__(
        self,
        block_ms: float = 1000.0 * BLOCK / SAMPLE_RATE,
        margin_db: float = 10.0,
        hang_ms: float = 800.0,
        floor_db: float = -55.0,
        preroll_blocks: int = PREROLL_BLOCKS,
    ) -> None:
        self.margin_db = margin_db
        self.hang_blocks = max(1, int(hang_ms / block_ms))
        self.floor_db = floor_db
        self.last_level_db = 0.0
        self.last_threshold_db = 0.0
        self.speaking = False
        self._quiet_blocks = 0
        #: The last few blocks heard while quiet, so the onset that opened the gate is
        #: not the first thing the model gets to hear.
        self._preroll: deque[np.ndarray] = deque(maxlen=max(0, preroll_blocks))

    def push(self, block: np.ndarray, *, hang_blocks: int | None = None, manual: bool = False) -> tuple[bool, bool]:
        """Feed one block. A temporary pause threshold leaves the gate default intact."""
        level = rms_db(block)
        if not math.isfinite(level):
            return False, False
        self.last_level_db = level
        self.last_threshold_db = self.floor_db + self.margin_db
        if manual:
            self.last_threshold_db = min(self.last_threshold_db, -58.0)
        loud = level > self.last_threshold_db

        if not self.speaking:
            if loud:
                # The pre-roll now holds the blocks just before this one; the caller
                # takes them with `take_preroll()`.
                self.speaking = True
                self._quiet_blocks = 0
                return True, False
            # Track the room only while nobody is talking, otherwise speech would
            # drag the floor up and the gate would slowly go deaf.
            #
            # Two clamps, both found by running this against padded silence, where the
            # floor ran away to -142 dB and the gate turned hypersensitive:
            #   - digital silence is not room noise, so it must not train the floor
            #   - the floor is bounded, so no input can make the gate deaf or paranoid
            #
            # Digital silence is tested exactly, not by loudness. It used to be "below
            # -80 dB", which is a guess about where rooms stop and files begin — and a
            # real quiet room came in at -96.7 dB, was classified as a padded WAV, and
            # never trained the floor. A block of literal zeros is the only thing this
            # clamp was ever meant to catch, and `any()` catches exactly that.
            if block.any():
                self.floor_db += 0.05 * (level - self.floor_db)
                self.floor_db = min(FLOOR_MAX_DB, max(FLOOR_MIN_DB, self.floor_db))
            self._preroll.append(block)
            return False, False

        if loud:
            self._quiet_blocks = 0
        else:
            self._quiet_blocks += 1
            if self._quiet_blocks >= (self.hang_blocks if hang_blocks is None else hang_blocks):
                self.speaking = False
                self._quiet_blocks = 0
                return False, True
        return False, False

    @property
    def quiet_blocks(self) -> int:
        """How many blocks of quiet the open gate has heard in a row.

        Zero whenever the gate is shut or the last block was loud. Read by
        `Session._pump_audio` to act on a spoken send trigger the *partial* decoder has
        already heard, once the speaker has stopped — well before the hangover would
        close the gate and a final decode would say the same word again, slower.
        """
        return self._quiet_blocks if self.speaking else 0

    def take_preroll(self) -> list[np.ndarray]:
        """The quiet blocks captured just before the gate opened, oldest first.

        Drained rather than read, so a second utterance cannot begin with the head of
        the first one.
        """
        out = list(self._preroll)
        self._preroll.clear()
        return out

    def reset(self) -> None:
        self.speaking = False
        self._quiet_blocks = 0
        self._preroll.clear()


# -- macOS microphone permission ---------------------------------------------------------
#
# On a Mac the microphone is a TCC permission, charged to the *app* Flow was started
# from (Terminal, iTerm, VS Code, Claude), not to Python. Reported from a Mac,
# 2026-12-06: the pill showed "listening" and every hold ended as `silence` at a peak
# of -50 dB, because that app had never been allowed the microphone. The first open
# then blocked for ~30 s behind a dialog and failed with PortAudio -9986. Nothing on
# screen said any of it. These read the answer without asking the question.

#: `AVAuthorizationStatus`, in AVFoundation's order.
_AV_STATUS = {0: "undetermined", 1: "restricted", 2: "denied", 3: "authorized"}


def mac_mic_permission() -> str:
    """`AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio` for this
    process's responsible app: authorized, denied, restricted or undetermined. "" off
    a Mac or when it cannot be read. Never prompts - only `requestAccess` and opening
    the device do that."""
    import sys

    if sys.platform != "darwin":
        return ""
    import ctypes

    try:
        objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        avf = ctypes.CDLL("/System/Library/Frameworks/AVFoundation.framework/AVFoundation")
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.c_void_p)(("objc_msgSend", objc))
        media = ctypes.c_void_p.in_dll(avf, "AVMediaTypeAudio").value
        status = send(objc.objc_getClass(b"AVCaptureDevice"),
                      objc.sel_registerName(b"authorizationStatusForMediaType:"), media)
    except (OSError, ValueError, AttributeError):
        return ""
    return _AV_STATUS.get(int(status), "")


def mac_host_app(pid: int | None = None, ps=None) -> str:
    """The app macOS charges Flow's permissions to: the nearest ancestor process that
    runs from inside an `.app` bundle, by its bundle name ("Terminal", "Claude"). ""
    when there is none (launchd, ssh) or it cannot be read."""
    import os
    import re
    import subprocess

    try:
        if ps is None:
            out = subprocess.run(["/bin/ps", "-eo", "pid=,ppid=,comm="],
                                 capture_output=True, text=True, timeout=2).stdout
            table: dict[int, tuple[int, str]] = {}
            for line in out.splitlines():
                parts = line.split(None, 2)
                if len(parts) < 3:
                    continue
                try:
                    table[int(parts[0])] = (int(parts[1]), parts[2].strip())
                except ValueError:
                    continue
            ps = lambda p: table.get(p, (0, ""))

        p = os.getpid() if pid is None else pid
        seen: set[int] = set()
        for _ in range(32):
            if p <= 1 or p in seen:
                return ""
            seen.add(p)
            p, comm = ps(p)
            m = re.search(r"/([^/]+)\.app/Contents/MacOS/", comm)
            if m:
                # The outermost bundle: a helper app nested inside Claude.app is Claude's.
                return re.search(r"([^/]+)\.app/", comm).group(1)
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    return ""


def mac_mic_line(status: str, host: str) -> str:
    """The startup line for a microphone macOS will not give Flow, or "" when it will."""
    who = host or "the app you started Flow from"
    where = "System Settings > Privacy & Security > Microphone"
    if status in ("denied", "restricted"):
        return (f"microphone: macOS has not allowed {who} to use the microphone, so Flow "
                f"hears silence - turn {who} on in {where}, then restart Flow")
    if status == "undetermined":
        return (f"microphone: macOS is asking whether {who} may use the microphone - "
                f"click Allow, or Flow hears silence")
    return ""


def mac_ask_for_mic(open_stream=None) -> threading.Thread:
    """Raise macOS's microphone dialog now, from a background thread, rather than at
    the first hold - where opening the device blocked the hold for ~30 s and then
    failed. Opening the default input is what asks; the stream is closed at once and
    nothing it delivers is read."""
    def _open() -> None:
        try:
            if open_stream is not None:
                open_stream()
                return
            import sounddevice as sd

            with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, blocksize=BLOCK):
                time.sleep(0.05)
        except Exception:
            pass  # denied or no device: the hold will say so, as it always has

    t = threading.Thread(target=_open, name="flow-mic-permission", daemon=True)
    t.start()
    return t
