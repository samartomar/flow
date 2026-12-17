"""Scoring utilities for recorded ASR prefix timing and word error results."""

import re

import numpy as np

PARTIAL_BUDGET_SEC = 1.5


def words(s: str):
    return re.sub(r"[^a-z0-9 ]", " ", s.lower()).split()


def wer(ref: str, hyp: str) -> float:
    r, h = words(ref), words(hyp)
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
    return float(d[len(r), len(h)]) / max(1, len(r))


# -- R4 gate ---------------------------------------------------------------


def median(xs) -> float:
    s = sorted(xs)
    if not s:
        return 0.0
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def summarise_gate(
    rows: list[tuple[int, float]], budget: float = PARTIAL_BUDGET_SEC
) -> dict:
    """Fold (prefix_seconds, decode_seconds) samples into a verdict.

    A prefix length passes on its **worst** observed decode, not its median: the gate
    exists to bound what the user feels, and they feel the slow one. `longest_pass` is
    the longest prefix reachable without any shorter length already having failed —
    a length that passes above a failing one is not a usable operating point.

    Each input sample should already be one *source's* median across repeats.
    The worst case is the slowest voice across those medians.
    """
    by_len: dict[int, list[float]] = {}
    for secs, elapsed in rows:
        by_len.setdefault(secs, []).append(elapsed)

    per_length = []
    for secs in sorted(by_len):
        times = by_len[secs]
        per_length.append({
            "secs": secs,
            "n": len(times),
            "median": median(times),
            "max": max(times),
            "pass": max(times) < budget,
        })

    longest_pass = None
    for row in per_length:
        if not row["pass"]:
            break
        longest_pass = row["secs"]

    return {
        "budget": budget,
        "per_length": per_length,
        "longest_pass": longest_pass,
        "verdict": "PASS" if per_length and all(r["pass"] for r in per_length) else "FAIL",
    }
