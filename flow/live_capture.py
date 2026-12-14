"""Hands-free Ask turns. The session lends its mic until Live stops.

Call all methods on the owner thread. Mic opens and buffers on its own threads,
and DecodeWorker runs final recognition against the session's existing model.
"""
from __future__ import annotations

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
        self._gate = SpeechGate(hang_ms=448, preroll_blocks=3)
        if profile is not None:
            from .calibrate import apply
            apply(profile, self._gate)
        self.level_db = -180.0
        self._playing = False
        self._tail = 0
        self._voiced = 0
        self._pending = 0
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
        self._tail = self._pending = 0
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
        self._voiced = 0

    def playback(self, active: bool) -> None:
        """Half duplex. Discard speaker audio including the trailing room echo."""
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

    def poll(self) -> list[tuple[str, str]]:
        if self._mic is None:
            return []
        try:
            return self._pump(self._mic)
        except Exception as exc:
            try:
                self.stop()
            except Exception as close_error:
                return [("error", f"{exc} (closing microphone failed: {close_error})")]
            return [("error", str(exc) or type(exc).__name__)]

    def _pump(self, mic: Mic) -> list[tuple[str, str]]:
        events = []
        if self._worker is None:
            if not mic.finish_start():
                if time.monotonic() >= self._deadline:
                    raise TimeoutError("Live microphone did not start.")
                return []
            self._worker = DecodeWorker(self._asr)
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
        for kind, text, *_ in self._worker.results():
            self._pending -= 1
            if kind == "error":
                raise RuntimeError(text)
            text = text.strip()
            events.append(("text", text) if text else ("empty", ""))

        if self._playing:
            return events
        for block in blocks:
            if self._tail:
                self._tail -= 1
                continue
            started, stopped = self._gate.push(block)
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
                if self._voiced == 2:  # ignore single-block clicks
                    events.append(("speech", ""))
            if len(self._blocks) * BLOCK > 45 * SAMPLE_RATE:
                raise ValueError("Live heard continuous audio. Try a quieter room or a shorter turn.")
            if stopped:
                if self._voiced >= 2:
                    if self._pending >= 3:
                        raise RuntimeError("Live transcription fell behind. Please restart Live.")
                    self._worker.submit_final(np.concatenate(self._blocks))
                    self._pending += 1
                self._voiced = 0
                self._blocks.clear()
        return events
