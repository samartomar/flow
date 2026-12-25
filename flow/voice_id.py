"""Optional on-device Speaker Voice ID verifier for hands-free / continuous voice.

Pure NumPy + lazy optional `onnxruntime`, symlink-safe via `fs_safe`, zero network
imports. Stores ONLY L2-normalized float embedding vectors in `~/.flow/voiceprint.json`
(never raw audio).

Safety guardrail: manual push-to-talk (`manual_hold=True`) ALWAYS bypasses verification
so switching mics or having a cold can never lock a user out.
"""

from __future__ import annotations

from functools import lru_cache
import json
import os
from pathlib import Path
import tempfile
import threading

import numpy as np

from . import fs_safe

SAMPLE_RATE = 16_000
MIN_SAMPLES = 8_000   # 0.5 s minimum speech
MAX_SAMPLES = 64_000  # 4.0 s window
MAX_ENROLLED = 6
DEFAULT_THRESHOLD = 0.62
VOICEPRINT_PATH = Path.home() / ".flow" / "voiceprint.json"

MODEL_PATHS: tuple[Path, ...] = (
    Path.home() / ".flow" / "models" / "wespeaker_en_resnet34.onnx",
    Path.home() / ".flow" / "models" / "voxceleb_resnet34.onnx",
)

_N_FFT = 512
_WIN_LEN = 400
_HOP_LEN = 160


def find_model_path() -> Path | None:
    for path in MODEL_PATHS:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


@lru_cache(maxsize=4)
def _mel_filterbank(n_mels: int = 80) -> np.ndarray:
    f_min = 20.0
    f_max = SAMPLE_RATE / 2.0
    n_freqs = _N_FFT // 2 + 1

    def hz_to_mel(hz: np.ndarray) -> np.ndarray:
        return 2595.0 * np.log10(1.0 + hz / 700.0)

    def mel_to_hz(mel: np.ndarray) -> np.ndarray:
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    freqs = np.linspace(0.0, f_max, n_freqs, dtype=np.float32)
    pts = mel_to_hz(
        np.linspace(hz_to_mel(np.array(f_min)), hz_to_mel(np.array(f_max)), n_mels + 2)
    ).astype(np.float32)
    fb = np.zeros((n_mels, n_freqs), dtype=np.float32)
    for m in range(n_mels):
        fl, fc, fr = pts[m], pts[m + 1], pts[m + 2]
        up = (freqs - fl) / max(1e-6, fc - fl)
        dn = (fr - freqs) / max(1e-6, fr - fc)
        fb[m] = np.maximum(0.0, np.minimum(up, dn))
    return fb


def extract_fbank_features(samples: np.ndarray, n_mels: int = 80) -> np.ndarray:
    """Compute `(1, T, n_mels)` CMN-normalized log-mel filterbank features."""
    wav = np.asarray(samples, dtype=np.float32).reshape(-1)
    if wav.size > MAX_SAMPLES:
        wav = wav[-MAX_SAMPLES:]
    if wav.size < _WIN_LEN:
        padded = np.zeros(_WIN_LEN, dtype=np.float32)
        padded[: wav.size] = wav
        wav = padded
    n_frames = 1 + (wav.size - _WIN_LEN) // _HOP_LEN
    win = np.hanning(_WIN_LEN).astype(np.float32)
    frames = np.empty((n_frames, _WIN_LEN), dtype=np.float32)
    for i in range(n_frames):
        s = i * _HOP_LEN
        frames[i] = wav[s : s + _WIN_LEN] * win
    mag_sq = np.abs(np.fft.rfft(frames, n=_N_FFT, axis=1)) ** 2
    fb = _mel_filterbank(n_mels)
    mel = np.maximum(mag_sq @ fb.T, 1e-10)
    log_fb = np.log(mel)
    log_fb -= np.mean(log_fb, axis=0, keepdims=True)
    return log_fb.astype(np.float32)[np.newaxis, :, :]


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    va = np.asarray(a, dtype=np.float32).reshape(-1)
    vb = np.asarray(b, dtype=np.float32).reshape(-1)
    if va.size == 0 or va.shape != vb.shape:
        return 0.0
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na <= 1e-8 or nb <= 1e-8:
        return 0.0
    val = float(np.dot(va, vb) / (na * nb))
    if not np.isfinite(val):
        return 0.0
    return max(-1.0, min(1.0, val))


def load_voiceprint(path: Path = VOICEPRINT_PATH) -> list[list[float]]:
    target = Path(path)
    try:
        if fs_safe.is_link(target.parent) or fs_safe.is_link(target):
            return []
        raw = json.loads(fs_safe.open_read_nofollow(target).decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return []
    embs = raw.get("embeddings") if isinstance(raw, dict) else None
    if not isinstance(embs, list):
        return []
    cleaned: list[list[float]] = []
    for row in embs[:MAX_ENROLLED]:
        if isinstance(row, list) and row and all(isinstance(x, (int, float)) for x in row):
            cleaned.append([float(x) for x in row])
    return cleaned


def save_voiceprint(path: Path, embeddings: list[list[float]]) -> None:
    target = Path(path)
    if fs_safe.is_link(target.parent) or fs_safe.is_link(target):
        raise OSError("Refusing symlinked voiceprint file")
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"schema": 1, "embeddings": embeddings[:MAX_ENROLLED]}).encode("utf-8") + b"\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".voiceprint-", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def clear_voiceprint(path: Path = VOICEPRINT_PATH) -> bool:
    target = Path(path)
    try:
        if fs_safe.is_link(target):
            return False
        if target.exists():
            target.unlink()
            return True
    except OSError:
        return False
    return False


class VoiceIdVerifier:
    """Lazy wrapper around an optional speaker-embedding ONNX model."""

    def __init__(
        self,
        *,
        model_path: Path | None = None,
        voiceprint_path: Path = VOICEPRINT_PATH,
        threshold: float = DEFAULT_THRESHOLD,
        enabled: bool = False,
        session=None,
    ) -> None:
        self._model_path = model_path
        self._voiceprint_path = Path(voiceprint_path)
        self.threshold = max(0.45, min(0.85, float(threshold)))
        self.enabled = bool(enabled)
        self._session = session
        self._init_attempted = session is not None
        self._input_name = ""
        self._lock = threading.Lock()
        if session is not None:
            self._inspect_session(session)

    def _inspect_session(self, session) -> None:
        inp = session.get_inputs()[0]
        self._input_name = inp.name

    def _ensure_session(self):
        with self._lock:
            if self._session is not None:
                return self._session
            path = self._model_path if self._model_path is not None else find_model_path()
            if path is None or not Path(path).is_file():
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
    def model_installed(self) -> bool:
        path = self._model_path if self._model_path is not None else find_model_path()
        try:
            return bool(self._session is not None or (path is not None and Path(path).is_file()))
        except OSError:
            return False

    def embed(self, samples: np.ndarray) -> np.ndarray | None:
        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        if arr.size < MIN_SAMPLES:
            return None
        sess = self._ensure_session()
        if sess is None:
            return None
        try:
            feat = extract_fbank_features(arr)
            out = sess.run(None, {self._input_name: feat})
            vec = np.asarray(out[0], dtype=np.float32).reshape(-1)
            norm = float(np.linalg.norm(vec))
            if vec.size == 0 or norm <= 1e-8 or not np.all(np.isfinite(vec)):
                return None
            return (vec / norm).astype(np.float32)
        except Exception:
            return None

    def enroll(self, samples: np.ndarray) -> dict:
        vec = self.embed(samples)
        if vec is None:
            raise ValueError("Speaker Voice ID model unavailable or sample too short (need >= 0.5s).")
        existing = load_voiceprint(self._voiceprint_path)
        existing.append([float(x) for x in vec.tolist()])
        save_voiceprint(self._voiceprint_path, existing[-MAX_ENROLLED:])
        return self.status()

    def clear(self) -> dict:
        clear_voiceprint(self._voiceprint_path)
        return self.status()

    def verify(self, samples: np.ndarray) -> tuple[bool, float | None]:
        enrolled = load_voiceprint(self._voiceprint_path)
        if not enrolled:
            return True, None
        vec = self.embed(samples)
        if vec is None:
            return True, None
        best = max(cosine_similarity(vec, np.asarray(ref, dtype=np.float32)) for ref in enrolled)
        return best >= self.threshold, best

    def should_accept(
        self,
        samples: np.ndarray | None,
        *,
        manual_hold: bool = False,
    ) -> tuple[bool, float | None]:
        """Gate hands-free/continuous utterances only; manual push-to-talk always passes."""
        if manual_hold:
            return True, None
        if not self.enabled or samples is None or not self.model_installed:
            return True, None
        return self.verify(samples)

    def status(self) -> dict:
        count = len(load_voiceprint(self._voiceprint_path))
        installed = self.model_installed
        return {
            "enabled": self.enabled,
            "threshold": round(self.threshold, 2),
            "model_installed": installed,
            "enrolled_count": count,
            "active": bool(self.enabled and installed and count > 0),
        }
