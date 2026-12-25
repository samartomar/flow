"""Optional on-device Smart Turn v3.2 prosodic end-of-turn detector.

Pure NumPy + lazy optional `onnxruntime` (zero network imports, zero new required
dependencies). Fails open (`None`) when `onnxruntime` or the optional ONNX model is
absent so Flow falls back seamlessly to `flow.turn_policy`'s linguistic rules.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import threading

import numpy as np

SAMPLE_RATE = 16_000
WINDOW_SAMPLES = 128_000  # 8.0 seconds
N_MELS = 80
N_FFT = 400
HOP_LENGTH = 160
N_FRAMES = 800

MODEL_PATHS: tuple[Path, ...] = (
    Path.home() / ".flow" / "models" / "smart-turn-v3.2-cpu.onnx",
    Path(__file__).with_name("assets") / "smart_turn" / "smart-turn-v3.2-cpu.onnx",
)


def find_model_path() -> Path | None:
    for path in MODEL_PATHS:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


@lru_cache(maxsize=1)
def _mel_filterbank() -> np.ndarray:
    """Whisper-compatible 80-bin Slaney-scaled mel filterbank over 0..8000 Hz."""
    f_min = 0.0
    f_max = SAMPLE_RATE / 2.0
    n_freqs = N_FFT // 2 + 1

    def hz_to_mel(hz: np.ndarray) -> np.ndarray:
        return 2595.0 * np.log10(1.0 + hz / 700.0)

    def mel_to_hz(mel: np.ndarray) -> np.ndarray:
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    fft_freqs = np.linspace(0.0, f_max, n_freqs, dtype=np.float32)
    mel_pts = np.linspace(hz_to_mel(np.array(f_min)), hz_to_mel(np.array(f_max)), N_MELS + 2)
    hz_pts = mel_to_hz(mel_pts).astype(np.float32)

    fb = np.zeros((N_MELS, n_freqs), dtype=np.float32)
    for m in range(N_MELS):
        f_left, f_center, f_right = hz_pts[m], hz_pts[m + 1], hz_pts[m + 2]
        up = (fft_freqs - f_left) / max(1e-6, f_center - f_left)
        down = (f_right - fft_freqs) / max(1e-6, f_right - f_center)
        fb[m] = np.maximum(0.0, np.minimum(up, down))
        enorm = 2.0 / max(1e-6, f_right - f_left)
        fb[m] *= enorm
    return fb


@lru_cache(maxsize=1)
def _hann_window() -> np.ndarray:
    return np.hanning(N_FFT).astype(np.float32)


def _prepare_window(samples: np.ndarray) -> np.ndarray:
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    if arr.size >= WINDOW_SAMPLES:
        return arr[-WINDOW_SAMPLES:]
    out = np.zeros(WINDOW_SAMPLES, dtype=np.float32)
    if arr.size > 0:
        out[-arr.size:] = arr
    return out


def extract_log_mel_features(samples: np.ndarray) -> np.ndarray:
    """Compute Whisper-compatible `(1, 80, 800)` float32 log-mel spectrogram."""
    wav = _prepare_window(samples)
    pad = N_FFT // 2
    padded = np.pad(wav, (pad, pad), mode="reflect")
    win = _hann_window()
    frames = np.empty((N_FRAMES, N_FFT), dtype=np.float32)
    for i in range(N_FRAMES):
        start = i * HOP_LENGTH
        seg = padded[start : start + N_FFT]
        if seg.size < N_FFT:
            tmp = np.zeros(N_FFT, dtype=np.float32)
            tmp[: seg.size] = seg
            seg = tmp
        frames[i] = seg * win
    mag_sq = np.abs(np.fft.rfft(frames, n=N_FFT, axis=1)) ** 2
    mel = _mel_filterbank() @ mag_sq.T
    log_spec = np.log10(np.maximum(mel, 1e-10))
    log_spec = np.maximum(log_spec, float(np.max(log_spec)) - 8.0)
    log_spec = (log_spec + 4.0) / 4.0
    return log_spec.astype(np.float32)[np.newaxis, :, :]


class SmartTurnPredictor:
    """Lazy wrapper around the optional Smart Turn v3.2 ONNX model."""

    def __init__(self, model_path: Path | None = None, *, session=None) -> None:
        self._model_path = model_path
        self._session = session
        self._init_attempted = session is not None
        self._input_name = ""
        self._expects_mel = True
        self._lock = threading.Lock()
        if session is not None:
            self._inspect_session(session)

    def _inspect_session(self, session) -> None:
        inp = session.get_inputs()[0]
        self._input_name = inp.name
        shape = getattr(inp, "shape", ()) or ()
        self._expects_mel = len(shape) != 2

    def reload(self) -> None:
        """Reset lazy init state so a newly downloaded model file loads without restart."""
        with self._lock:
            self._init_attempted = False
            self._session = None

    def _ensure_session(self):
        with self._lock:
            if self._session is not None:
                return self._session
            path = self._model_path if self._model_path is not None else find_model_path()
            if path is None or not Path(path).is_file():
                # Do not latch `_init_attempted` when absent so a one-click download
                # activates on the next utterance without requiring an app restart.
                return None
            if self._init_attempted:
                return None
            self._init_attempted = True
            try:
                import onnxruntime as ort

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 1
                opts.inter_op_num_threads = 1
                sess = ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
                self._inspect_session(sess)
                self._session = sess
            except Exception:
                self._session = None
            return self._session

    @property
    def available(self) -> bool:
        return self._ensure_session() is not None

    def predict(self, samples: np.ndarray) -> float | None:
        """Return completion probability in `[0.0, 1.0]`, or `None` when unavailable."""
        sess = self._ensure_session()
        if sess is None:
            return None
        try:
            if self._expects_mel:
                feat = extract_log_mel_features(samples)
            else:
                wav = _prepare_window(samples)
                mean = float(np.mean(wav))
                std = float(np.std(wav))
                feat = ((wav - mean) / max(std, 1e-6)).astype(np.float32)[np.newaxis, :]
            out = sess.run(None, {self._input_name: feat})
            val = float(np.asarray(out[0]).reshape(-1)[0])
            if not np.isfinite(val):
                return None
            return max(0.0, min(1.0, val))
        except Exception:
            return None


class SmartTurnMonitor:
    """Single-worker latest-wins background evaluator for live turn probabilities."""

    def __init__(self, predictor: SmartTurnPredictor | None = None) -> None:
        self._predictor = predictor if predictor is not None else SmartTurnPredictor()
        self._lock = threading.Lock()
        self._pending: tuple[int, np.ndarray] | None = None
        self._running = False
        self._latest_key: int | None = None
        self._latest_prob: float | None = None

    @property
    def available(self) -> bool:
        return self._predictor.available

    def submit(self, utter_key: int, samples: np.ndarray) -> None:
        if not self._predictor.available:
            return
        with self._lock:
            self._pending = (int(utter_key), np.asarray(samples, dtype=np.float32).copy())
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._drain, daemon=True, name="smart-turn").start()

    def _drain(self) -> None:
        while True:
            with self._lock:
                job = self._pending
                self._pending = None
                if job is None:
                    self._running = False
                    return
            key, audio = job
            prob = self._predictor.predict(audio)
            with self._lock:
                self._latest_key = key
                self._latest_prob = prob

    def latest(self, utter_key: int) -> float | None:
        with self._lock:
            if self._latest_key == int(utter_key):
                return self._latest_prob
            return None

    def reset(self) -> None:
        with self._lock:
            self._pending = None
            self._latest_key = None
            self._latest_prob = None
