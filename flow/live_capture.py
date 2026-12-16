"""Hands-free Ask turns. The session lends its mic until Live stops.

Call all methods on the owner thread. Mic opens and buffers on its own threads,
and DecodeWorker runs final recognition against the session's existing model.
"""
from __future__ import annotations

from collections import deque
import time

import numpy as np

from . import SAMPLE_RATE
from .audio import BLOCK, Mic, SpeechGate
from .session import DecodeWorker


class LiveCapture:
    def __init__(self, asr, device: int | str | None = None, *, profile=None):
        self._asr = asr
        self._device = device
        self._mic: Mic | None = None
        self._worker: DecodeWorker | None = None
        self._blocks: list[np.ndarray] = []
        self.interruptible = False
        self._monitor = []
        self._gate = SpeechGate(hang_ms=448, preroll_blocks=3)
        if profile is not None:
            from .calibrate import apply
            apply(profile, self._gate)
        self.level_db = -180.0
        self._playing = False
        self._tail = 0
        self._voiced = 0
        self._boundaries = deque()
        self._deferred = []
        self._flush_count = 0
        self._empty = 0
        self._quiet_blocks = 0

    def start(self) -> None:
        if self._mic is not None:
            return
        if isinstance(self._device, str):
            mic = Mic()
            mic.want = self._device
        else:
            mic = Mic(device=self._device)
        self._mic = mic
        self._losses = 0
        self._deadline = time.monotonic() + 10
        try:
            mic.start_in_background()
        except Exception:
            self.stop()
            raise

    def stop(self) -> None:
        mic, self._mic = self._mic, None
        worker, self._worker = self._worker, None
        self._playing = False
        self._tail = self._empty = 0
        self._boundaries.clear()
        self._deferred.clear()
        self._flush_count = 0
        self._reset_turn()
        # Each start owns fresh queues. In-flight decodes and late callbacks
        # can only write to abandoned queues, never to a new conversation.
        if worker is not None:
            worker.close(timeout=0.05)
        if mic is not None:
            mic.stop()

    def _reset_turn(self) -> None:
        self._quiet_blocks = 0
        self._gate.reset()
        self._blocks.clear()
        self._monitor.clear()
        self._voiced = 0

    @property
    def receiving(self):
        return bool(self._boundaries) or (self._voiced > 0 and self._voiced >= self._minimum)

    @property
    def transcribing(self):
        return bool(self._boundaries) and not self._voiced

    @property
    def settling(self) -> bool:
        return self._tail > 0

    def playback(self, active: bool) -> None:
        """Gate dictation during playback and the trailing room echo."""
        if self._mic is None or self._playing == active:
            return
        self.level_db = -180.0
        self._playing = active
        self._mic.drain()
        # Driver gaps during intentionally muted audio cannot truncate a request.
        self._losses = self._mic.dropped + self._mic.overflows
        self._reset_turn()
        self._deadline = time.monotonic() + 5
        self._tail = 0 if active else 3  # 192 ms, measured in recorded samples

    def save_fragment(self):
        if self._voiced and self._voiced >= self._minimum and self._blocks:
            self._submit(False)
        self._reset_turn()

    def finish_input(self):
        """Put a one-shot fence after all audio received up to the button press."""
        if self._mic is None or self._playing:
            return False
        events = self.poll()
        if self._mic and self._voiced >= 2 and self._blocks:
            if len(self._boundaries) >= 3:
                self._deferred = events
                raise ValueError("Transcription busy · check the draft and retry")
            self._submit(True)
        self._reset_turn()
        self._flush_count = len(self._boundaries)
        if not self._flush_count and not events:
            return False
        self._deferred = events
        if not self._flush_count and self._mic:
            self._deferred.append(("flushed", ""))
        return True

    def poll(self) -> list[tuple[str, str] | tuple[str, str, dict]]:
        if self._deferred:
            events, self._deferred = self._deferred, []
            return events
        if self._mic is None:
            return []
        try:
            return self._pump(self._mic)
        except Exception as exc:
            try:
                self.stop()
            except Exception as close_error:
                return [("error", f"{exc} (closing microphone failed: {close_error})")]
            if (self.interruptible and isinstance(exc, OSError)
                    and not isinstance(exc, PermissionError)
                    and not any(w in str(exc).lower() for w in ("permission", "denied", "authorized"))):
                return [("recover", "Microphone interrupted")]
            return [("error", str(exc) or type(exc).__name__)]

    def _pump(self, mic: Mic) -> list[tuple[str, str] | tuple[str, str, dict]]:
        events = []
        if self._worker is None:
            if not mic.finish_start():
                if time.monotonic() >= self._deadline:
                    raise TimeoutError("Live microphone did not start.")
                return []
            self._worker = DecodeWorker(self._asr, separate_partial_errors=True)
            self._deadline = time.monotonic() + 5
            events.append(("ready", ""))

        trouble = mic.trouble
        if trouble:
            raise OSError(trouble)
        blocks = mic.drain()
        if blocks or self._playing:
            self._deadline = time.monotonic() + 5
        elif time.monotonic() >= self._deadline:
            raise TimeoutError("No microphone audio · check input and restart Live")
        if not self._playing and mic.dropped + mic.overflows > self._losses:
            raise OSError("Live microphone lost audio. Please restart Live and repeat.")
        for kind, text, _, _, _, decode in self._worker.results():
            if kind == "partial_error":
                events.append(("monitor_error", ""))
                continue
            if kind == "partial":
                # Playback samples are never dictation. Even a perfect echo of a send
                # command can only be discarded here.
                words = text.casefold().strip().rstrip("!?.")
                if self._playing and words.endswith(("stop speaking", "stop talking", "stop voice")):
                    events.append(("interrupt", ""))
                continue
            if kind == "error":
                if self.interruptible:
                    raise OSError("Transcription interrupted")
                raise RuntimeError(text)
            boundary = self._boundaries.popleft()
            text = text.strip()
            self._empty = 0 if text else self._empty + 1
            if not text and self.interruptible:
                # DecodeWorker supplies recognition metadata for rejected words.
                events.append(("filtered_audio" if decode else "no_words", ""))
            event = ("text" if text else "empty", text) if boundary else ("fragment", text)
            # Keep the final decode paired with its own utterance through Send flushes.
            events.append((*event, decode) if self.interruptible and text and decode else event)
            if self._flush_count:
                self._flush_count -= 1
                if not self._flush_count:
                    events.append(("flushed", ""))

        if self._playing:
            if self.interruptible:
                for block in blocks:
                    self._monitor.append(block)
                    if len(self._monitor) == 24:
                        if not self._worker.busy:
                            self._worker.submit_partial(np.concatenate(self._monitor))
                        del self._monitor[:10]
            return events
        for block in blocks:
            if self._tail:
                self._tail -= 1
                continue
            # Temporary margin after blank decodes rejects low-level room noise.
            # Restore calibration each block and relax it as soon as words return.
            margin = self._gate.margin_db
            if self.interruptible and self._empty >= 1:
                self._gate.margin_db += min(5, self._empty)
            started, stopped = self._gate.push(block)
            self._gate.margin_db = margin
            if started:
                self._blocks = self._gate.take_preroll()
            if self._gate.speaking or stopped:
                self._blocks.append(block)
            self.level_db = self._gate.last_level_db
            # An open stream can deliver digital silence indefinitely. Warn
            # once per quiet stretch without treating the noise as a request.
            if self._gate.last_level_db < -85:
                self._quiet_blocks += 1
                if self._quiet_blocks == 64:
                    events.append(("quiet", "Mic very quiet · check input or speak closer"))
            else:
                self._quiet_blocks = 0
            if self._gate.last_level_db > self._gate.last_threshold_db:
                self._voiced += 1
                if self._voiced == 1:
                    # After repeated blanks require 256 ms, still shorter than a command.
                    self._minimum = (4 if self._empty else 3) if self.interruptible else 2
                if self._voiced == self._minimum:
                    events.append(("speech", ""))
            # Prefer a short dip, but bound even uninterrupted input. Artificial
            # cuts can add to the draft, never act as command boundaries.
            duration = len(self._blocks) * BLOCK / SAMPLE_RATE
            if self.interruptible and not stopped and (duration >= 16 or
                    (duration >= 12 and self.level_db <= self._gate.last_threshold_db)):
                self._submit(False)
            elif duration > 45:
                raise ValueError("Live heard continuous audio. Try a quieter room or a shorter turn.")
            if stopped:
                if self._voiced >= self._minimum:
                    self._submit(True)
                self._voiced = 0
                self._blocks.clear()
        return events

    def _submit(self, boundary):
        if len(self._boundaries) >= 3:
            raise TimeoutError("Live transcription fell behind. Please restart Live.")
        self._worker.submit_final(np.concatenate(self._blocks))
        self._boundaries.append(boundary)
        self._blocks.clear()
