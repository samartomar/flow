"""Regression tests for calibration robustness (`flow/calibrate.py`)."""

import sys
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow import calibrate  # noqa: E402
from flow.audio import BLOCK  # noqa: E402


class _TroubledMic:
    def __init__(self, blocks):
        self._blocks = list(blocks)
        self.trouble = ""

    def drain(self):
        out, self._blocks = self._blocks, []
        if not self._blocks:
            self.trouble = "the stream stopped running"
        return out


class TestCalibrateHardening(unittest.TestCase):
    def test_measure_exits_early_when_mic_trouble_is_non_empty(self):
        rng = np.random.default_rng(3)
        blocks = [(rng.standard_normal(BLOCK) * 0.05).astype(np.float32) for _ in range(10)]
        mic = _TroubledMic(blocks)
        t0 = time.monotonic()
        res = calibrate.measure(mic, seconds=10.0)
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertGreater(res.speech_sec + res.quiet_sec, 0.0)

    def test_measure_ignores_non_finite_blocks_and_preserves_inter_speech_gap(self):
        rng = np.random.default_rng(7)
        loud = [(rng.standard_normal(BLOCK) * 0.1).astype(np.float32) for _ in range(140)]
        quiet = [(rng.standard_normal(BLOCK) * 0.001).astype(np.float32) for _ in range(45)]
        nan_block = np.full(BLOCK, np.nan, dtype=np.float32)
        feed = [nan_block] + quiet[:20] + loud[:120] + quiet[20:23] + loud[120:] + quiet[23:]

        class _Asr:
            def __init__(self):
                self.audio = None

            def text(self, audio, *, final=False):
                self.audio = audio
                return "ok"

        class _FeedMic:
            def __init__(self, items):
                self._items = list(items)
                self.trouble = ""

            def drain(self):
                out, self._items = self._items, []
                return out

        asr = _Asr()
        calls = []
        res = calibrate.measure(
            _FeedMic(feed),
            asr=asr,
            seconds=1.0,
            stop=lambda: len(calls) > 0 or bool(calls.append(1)),
        )
        self.assertTrue(np.all(np.isfinite(asr.audio)))
        # 140 loud blocks + 3 intervening quiet blocks preserved between the two loud runs.
        self.assertEqual(len(asr.audio), 143 * BLOCK)
        self.assertEqual(res.text, "ok")


if __name__ == "__main__":
    unittest.main()
