"""Find the first speech in a 16 kHz dictation, on the decoder thread."""
from functools import lru_cache
from pathlib import Path

import numpy as np

from .audio import BLOCK


@lru_cache(maxsize=1)
def _model():
    import onnxruntime as ort

    # MIT-licensed 16 kHz graph from silero-vad 6.2.0. No network or torch.
    path = Path(__file__).with_name("assets") / "silero" / "silero_vad_16k_op15.onnx"
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = opts.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])


def _scores(samples):
    model = _model()
    state = np.zeros((2, 1, 128), dtype=np.float32)
    frame = np.zeros((1, 64 + 512), dtype=np.float32)
    sr = np.array(16000, dtype=np.int64)
    for i in range(0, samples.size - 511, 512):
        frame[0, 64:] = samples[i:i + 512]
        score, state = model.run(None, {"input": frame, "state": state, "sr": sr})
        yield float(score.item())
        frame[0, :64] = frame[0, -64:]


def speech_start(scores):
    # Retain 192 ms before sustained speech for quiet initial consonants.
    # An isolated spike should not anchor the entire noisy lead-in.
    strong = 0
    possible = None
    weak = 0
    for i, score in enumerate(scores):
        weak = weak + 1 if score >= .15 else 0
        if weak == 2 and possible is None:
            possible = i - 1
        strong = strong + 1 if score >= .85 else 0
        if strong == 3:
            return max(0, possible - 6)
    return 0


def trim_leading_noise(samples):
    if samples.size < 16000:
        return samples
    try:
        start = speech_start(_scores(samples)) * 512
    except Exception:
        # Recognition must still work without the optional detector.
        return samples
    # Keep a complete microphone block at the boundary. A half-block
    # shift changes the Metal recognizer’s segmentation on noisy audio.
    start -= start % BLOCK
    return samples[start:] if start else samples


def noise_acknowledgement(samples, text):
    """Check isolated Parakeet hums without imposing a minimum word length."""
    if not text or not 512 <= samples.size <= 16000:
        return False
    word = text.casefold().strip(" \t\n.,!?…").replace("-", "").replace(" ", "")
    if word not in {"mmhmm", "mhm", "mmhm", "mhmm", "hmm", "mmm", "mm"}:
        return False
    try:
        # The same weak evidence that protects a soft onset above is enough
        # even in a single frame. Never discard an ambiguous acknowledgement.
        return max(_scores(samples), default=1.0) < .15
    except Exception:
        return False
