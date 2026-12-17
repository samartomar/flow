"""Shared WAV and word error rate scoring for Parakeet benchmarks."""

import re
import wave
from pathlib import Path

import numpy as np

BENCH = Path(__file__).resolve().parent.parent / ".bench" / "accent"

_FILLERS = {"uh", "um", "erm", "mm", "mhm", "hmm", "ah", "eh", "huh", "mmm"}

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve "
         "thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
         "eighty", "ninety"]


def _num_words(n: int) -> list[str]:
    if n < 20:
        return [_ONES[n]]
    if n < 100:
        return [_TENS[n // 10]] + ([_ONES[n % 10]] if n % 10 else [])
    if n < 1000:
        out = [_ONES[n // 100], "hundred"]
        return out + (_num_words(n % 100) if n % 100 else [])
    if n < 1_000_000:
        out = _num_words(n // 1000) + ["thousand"]
        return out + (_num_words(n % 1000) if n % 1000 else [])
    return list(str(n))  # beyond scope; per-digit is stable on both sides


def norm_words(s: str) -> list[str]:
    """Shared ref/hyp normalisation. Basic on purpose — see module docstring."""
    # EdAcc annotation tags (<LIPSMACK>, <OVERLAP>, <LAUGH>...) are events, not
    # words; scoring them as words charges the model for silence it never heard.
    s = re.sub(r"<[A-Z_' -]+>", " ", s)
    s = re.sub(r"([a-zA-Z])(\d)", r"\1 \2", s)
    s = re.sub(r"(\d)([a-zA-Z])", r"\1 \2", s)
    s = re.sub(r"[^a-z0-9' ]", " ", s.lower())
    out: list[str] = []
    for tok in s.split():
        tok = tok.strip("'")
        if not tok or tok in _FILLERS:
            continue
        if tok.isdigit() and len(tok) <= 7:
            out.extend(_num_words(int(tok)))
        else:
            out.append(tok)
    return out


def wer_counts(ref: str, hyp: str) -> tuple[int, int]:
    """(edit_distance, ref_len) so corpus WER can be pooled across clips."""
    r, h = norm_words(ref), norm_words(hyp)
    d = np.zeros((len(r) + 1, len(h) + 1), dtype=np.int32)
    d[:, 0] = np.arange(len(r) + 1)
    d[0, :] = np.arange(len(h) + 1)
    for i in range(1, len(r) + 1):
        for j in range(1, len(h) + 1):
            d[i, j] = min(
                d[i - 1, j] + 1,
                d[i, j - 1] + 1,
                d[i - 1, j - 1] + (r[i - 1] != h[j - 1]),
            )
    return int(d[len(r), len(h)]), max(1, len(r))


def load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
