"""A runaway test must not take the desktop down with it."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

GUARD = Path(__file__).resolve().parents[1] / "scripts" / "test_guard.py"


@unittest.skipUnless(os.name == "posix", "POSIX process groups")
class Guard(unittest.TestCase):
    def run_guard(self, *args):
        return subprocess.run([sys.executable, "-B", str(GUARD), *args],
                              capture_output=True, text=True, timeout=8,
                              env={**os.environ, "FLOW_GUARD_TEST_SLEEP": "1" if args[0].startswith("--") else ""})

    def test_limits_stop_a_real_test_worker(self):
        for flag in ("--seconds", "--mib"):
            with self.subTest(flag=flag):
                result = self.run_guard(flag, "1", "test_test_guard.Probe")
                self.assertEqual(result.returncode, 124, result.stderr)
                self.assertIn(flag, result.stderr)

    def test_returns_the_workers_status(self):
        result = self.run_guard("test_test_guard.Probe.test_ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("test_ok", result.stderr)
        result = self.run_guard("test_test_guard.Probe.test_missing")
        self.assertEqual(result.returncode, 1, result.stderr)


class Probe(unittest.TestCase):
    def test_ok(self):
        if os.environ.get("FLOW_GUARD_TEST_SLEEP"):
            import time
            time.sleep(4)
