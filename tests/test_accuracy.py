"""Regression tests for `flow/accuracy.py`."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow import accuracy  # noqa: E402


class TestAccuracyMissed(unittest.TestCase):
    def test_missed_splits_hyphens_and_preserves_reference_case(self):
        score = accuracy.align("Set-up the Kubernetes cluster.", "the kubernetes cluster")
        self.assertEqual(score.missed, ["Set", "up"])


if __name__ == "__main__":
    unittest.main()
