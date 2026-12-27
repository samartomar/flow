"""Pure-NumPy acoustic echo cancellation (PBFDAF) and full-duplex barge-in detector.

Zero new required dependencies (uses `numpy`, plus optional `flow.speech_edges._model`
Silero VAD when `onnxruntime` is available). Inspired by Benson's `EchoPathFilter` and
`TalkOverPolicy` safety guardrails.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import re
import threading
import time

import numpy as np

SAMPLE_RATE = 16_000
BLOCK = 256  # 16 ms subblock at 16 kHz
FFT_SIZE = 512
BINS = FFT_SIZE // 2 + 1
PARTITIONS = 16  # 256 ms impulse-response tail

_UNSAFE_APPROVAL_WORDS = frozenset({
    "yes", "yeah", "yep", "yup", "ok", "okay",
    "approve", "approved", "confirm", "confirmed", "sure",
    "allow", "allowed", "all", "everything", "go", "ahead",
    "proceed", "do", "it", "always",
})
_SAFE_NEGATIVE_WORDS = frozenset({"no", "nope", "stop", "deny", "denied", "cancel", "abort", "halt"})


def _rms(arr: np.ndarray) -> float:
    if arr.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(arr * arr, dtype=np.float64)))


def _resample_linear(samples: np.ndarray, src_rate: int, dst_rate: int = SAMPLE_RATE) -> np.ndarray:
    if src_rate == dst_rate or samples.size == 0:
        return samples
    out_len = max(1, int(round(samples.size * float(dst_rate) / float(src_rate))))
    x_old = np.linspace(0.0, 1.0, samples.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, out_len, endpoint=False)
    return np.interp(x_new, x_old, samples).astype(np.float32)


class PlaybackReferenceRing:
    """Thread-safe 16 kHz mono float32 ring buffer holding recent TTS playback samples."""

    def __init__(self, capacity: int = 32_000) -> None:
        self._capacity = int(capacity)
        self._buf = np.zeros(self._capacity, dtype=np.float32)
        self._read = 0
        self._write = 0
        self._size = 0
        self._last_push_at = 0.0
        self._lock = threading.Lock()

    def push(self, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
        arr = np.asarray(samples, dtype=np.float32)
        if arr.ndim == 2:
            arr = np.mean(arr, axis=1, dtype=np.float32)
        else:
            arr = arr.reshape(-1)
        if arr.size == 0:
            return
        if sample_rate != SAMPLE_RATE:
            arr = _resample_linear(arr, int(sample_rate), SAMPLE_RATE)
        with self._lock:
            n = arr.size
            if n >= self._capacity:
                self._buf[:] = arr[-self._capacity:]
                self._read = 0
                self._write = 0
                self._size = self._capacity
            else:
                first = min(n, self._capacity - self._write)
                self._buf[self._write : self._write + first] = arr[:first]
                rem = n - first
                if rem > 0:
                    self._buf[:rem] = arr[first:]
                self._write = (self._write + n) % self._capacity
                if self._size + n > self._capacity:
                    overflow = self._size + n - self._capacity
                    self._read = (self._read + overflow) % self._capacity
                    self._size = self._capacity
                else:
                    self._size += n
            self._last_push_at = time.monotonic()

    def pop(self, n: int) -> np.ndarray | None:
        need = int(n)
        if need <= 0:
            return np.zeros(0, dtype=np.float32)
        with self._lock:
            now = time.monotonic()
            recent = self._last_push_at > 0.0 and (now - self._last_push_at) <= 0.35
            if self._size == 0:
                return None if not recent else np.zeros(need, dtype=np.float32)
            take = min(need, self._size)
            out = np.zeros(need, dtype=np.float32)
            first = min(take, self._capacity - self._read)
            out[:first] = self._buf[self._read : self._read + first]
            rem = take - first
            if rem > 0:
                out[first:take] = self._buf[:rem]
            self._read = (self._read + take) % self._capacity
            self._size -= take
            return out

    def active(self) -> bool:
        with self._lock:
            if self._size > 0:
                return True
            return self._last_push_at > 0.0 and (time.monotonic() - self._last_push_at) <= 0.25

    def clear(self) -> None:
        with self._lock:
            self._read = 0
            self._write = 0
            self._size = 0
            self._last_push_at = 0.0


@dataclass(frozen=True)
class AECResult:
    clean: np.ndarray
    echo: np.ndarray
    mic_rms: float
    clean_rms: float
    erle_db: float


class EchoPathFilter:
    """Gradient-constrained Partitioned-Block Frequency-Domain Adaptive Filter (PBFDAF)."""

    def __init__(
        self,
        *,
        partitions: int = PARTITIONS,
        step_size: float = 0.45,
        reg: float = 1e-4,
    ) -> None:
        self.partitions = int(partitions)
        self.step_size = float(step_size)
        self.reg = float(reg)
        self.reset()

    def reset(self) -> None:
        self._history = np.zeros((self.partitions, BINS), dtype=np.complex64)
        self._weights = np.zeros((self.partitions, BINS), dtype=np.complex64)
        self._last_ref = np.zeros(BLOCK, dtype=np.float32)
        self._power = np.full(BINS, self.reg, dtype=np.float32)
        self._frame = np.zeros(FFT_SIZE, dtype=np.float32)

    def process_subblock(self, mic_256: np.ndarray, ref_256: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
        mic = np.asarray(mic_256, dtype=np.float32).reshape(BLOCK)
        ref = np.asarray(ref_256, dtype=np.float32).reshape(BLOCK)

        self._frame[:BLOCK] = self._last_ref
        self._frame[BLOCK:] = ref
        self._last_ref[:] = ref

        x_spec = np.fft.rfft(self._frame, n=FFT_SIZE).astype(np.complex64)
        self._history[1:] = self._history[:-1]
        self._history[0] = x_spec

        # Overlap-save echo prediction.
        y_spec = np.sum(self._weights * self._history, axis=0)
        echo = np.fft.irfft(y_spec, n=FFT_SIZE)[BLOCK:].astype(np.float32)
        clean = mic - echo

        # Reference power smoothing + simple double-talk step-size damping.
        ref_pow = np.abs(x_spec) ** 2
        self._power = 0.7 * self._power + 0.3 * ref_pow
        total_pow = np.sum(np.abs(self._history) ** 2, axis=0) + self.reg

        mic_e = float(np.mean(mic * mic, dtype=np.float64))
        clean_e = float(np.mean(clean * clean, dtype=np.float64))
        echo_e = float(np.mean(echo * echo, dtype=np.float64))
        erle_db = 10.0 * math.log10(max(mic_e, 1e-12) / max(clean_e, 1e-12))

        # Damp adaptation during strong near-end speech (double-talk).
        mu = self.step_size
        if echo_e > 1e-6 and clean_e > max(mic_e * 1.15, echo_e * 2.5):
            mu *= 0.05

        err_frame = np.zeros(FFT_SIZE, dtype=np.float32)
        err_frame[BLOCK:] = clean
        e_spec = np.fft.rfft(err_frame, n=FFT_SIZE).astype(np.complex64)

        norm = total_pow + self.power_floor()
        grad_spec = (mu * e_spec[np.newaxis, :] * np.conj(self._history)) / norm[np.newaxis, :]
        # Enforce linear convolution constraint by zeroing second half of each gradient partition.
        grad_time = np.fft.irfft(grad_spec, n=FFT_SIZE, axis=1)
        grad_time[:, BLOCK:] = 0.0
        self._weights += np.fft.rfft(grad_time, n=FFT_SIZE, axis=1).astype(np.complex64)
        return clean, echo, erle_db

    def power_floor(self) -> np.ndarray:
        return self._power * 0.2 + self.reg

    def process_block(self, mic: np.ndarray, ref: np.ndarray) -> AECResult:
        m = np.asarray(mic, dtype=np.float32).reshape(-1)
        r = np.asarray(ref, dtype=np.float32).reshape(-1)
        n = min(m.size, r.size)
        if n == 0:
            z = np.zeros(0, dtype=np.float32)
            return AECResult(z, z, 0.0, 0.0, 0.0)
        m = m[:n]
        r = r[:n]
        n_full = (n // BLOCK) * BLOCK
        clean_out = np.zeros(n, dtype=np.float32)
        echo_out = np.zeros(n, dtype=np.float32)
        for off in range(0, n_full, BLOCK):
            c, e, _ = self.process_subblock(m[off : off + BLOCK], r[off : off + BLOCK])
            clean_out[off : off + BLOCK] = c
            echo_out[off : off + BLOCK] = e
        if n > n_full:
            pad_m = np.zeros(BLOCK, dtype=np.float32)
            pad_r = np.zeros(BLOCK, dtype=np.float32)
            rem = n - n_full
            pad_m[:rem] = m[n_full:]
            pad_r[:rem] = r[n_full:]
            c, e, _ = self.process_subblock(pad_m, pad_r)
            clean_out[n_full:] = c[:rem]
            echo_out[n_full:] = e[:rem]
        mic_rms = _rms(m)
        clean_rms = _rms(clean_out)
        erle_db = 20.0 * math.log10(max(mic_rms, 1e-6) / max(clean_rms, 1e-6))
        return AECResult(clean_out, echo_out, mic_rms, clean_rms, erle_db)


@dataclass(frozen=True)
class BargeInEvent:
    triggered: bool
    clean_blocks: list[np.ndarray]
    vad_prob: float | None
    erle_db: float


class TalkOverDetector:
    """Detect near-end human talk-over on PBFDAF-cleaned residual audio."""

    def __init__(
        self,
        *,
        aec: EchoPathFilter | None = None,
        warmup_blocks: int = 4,
        sustained_blocks: int = 3,
        min_speech_rms: float = 0.022,
        vad_threshold: float = 0.72,
        use_vad: bool = True,
    ) -> None:
        self.aec = aec if aec is not None else EchoPathFilter()
        self.warmup_blocks = int(warmup_blocks)
        self.sustained_blocks = int(sustained_blocks)
        self.min_speech_rms = float(min_speech_rms)
        self.vad_threshold = float(vad_threshold)
        self._use_vad = bool(use_vad)
        self._vad_state: np.ndarray | None = None
        self._vad_ctx: np.ndarray | None = None
        self._blocks_seen = 0
        self._hits = 0
        self._residual_floor = 0.008
        self._preroll: deque[np.ndarray] = deque(maxlen=4)

    def reset(self) -> None:
        self.aec.reset()
        self._blocks_seen = 0
        self._hits = 0
        self._residual_floor = 0.008
        self._preroll.clear()
        self._vad_state = None
        self._vad_ctx = None

    def _vad_score(self, clean: np.ndarray) -> float | None:
        if not self._use_vad or clean.size < 512:
            return None
        try:
            from .speech_edges import _model

            model = _model()
        except Exception:
            return None
        if self._vad_state is None:
            self._vad_state = np.zeros((2, 1, 128), dtype=np.float32)
            self._vad_ctx = np.zeros(64, dtype=np.float32)
        sr = np.array(SAMPLE_RATE, dtype=np.int64)
        best = 0.0
        for off in range(0, clean.size - 511, 512):
            frame = np.empty((1, 64 + 512), dtype=np.float32)
            frame[0, :64] = self._vad_ctx
            frame[0, 64:] = clean[off : off + 512]
            score, self._vad_state = model.run(None, {"input": frame, "state": self._vad_state, "sr": sr})
            self._vad_ctx[:] = clean[off + 448 : off + 512]
            best = max(best, float(np.asarray(score).item()))
        return best

    def push(self, mic_block: np.ndarray, ref_block: np.ndarray) -> BargeInEvent:
        res = self.aec.process_block(mic_block, ref_block)
        self._blocks_seen += 1
        self._preroll.append(res.clean)
        vad_prob = self._vad_score(res.clean)

        if self._blocks_seen <= self.warmup_blocks:
            self._residual_floor = 0.7 * self._residual_floor + 0.3 * res.clean_rms
            return BargeInEvent(False, [], vad_prob, res.erle_db)

        if vad_prob is not None:
            is_speech = (
                res.clean_rms >= max(self.min_speech_rms, self._residual_floor * 1.8)
                and vad_prob >= self.vad_threshold
            )
        else:
            is_speech = res.clean_rms >= max(0.025, self._residual_floor * 2.2)

        if is_speech:
            self._hits += 1
            if self._hits >= self.sustained_blocks:
                captured = list(self._preroll)
                self._hits = 0
                return BargeInEvent(True, captured, vad_prob, res.erle_db)
        else:
            self._hits = 0
            self._residual_floor = 0.85 * self._residual_floor + 0.15 * res.clean_rms
        return BargeInEvent(False, [], vad_prob, res.erle_db)


def is_safe_barge_in_confirmation(
    text: str,
    *,
    was_barge_in: bool,
    capture_kind: str,
    in_tts_tail: bool = False,
) -> bool:
    """Prevent speaker echo or accidental talk-over from ever approving a confirmation prompt."""
    if not (was_barge_in or in_tts_tail) or capture_kind != "approval":
        return True
    words = set(re.findall(r"[a-z]+", str(text or "").lower()))
    if not words:
        return False
    if words & _SAFE_NEGATIVE_WORDS:
        return True
    if words & _UNSAFE_APPROVAL_WORDS:
        return False
    return True
