"""A runaway test must not take the desktop down with it."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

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

    def test_counts_child_subprocess_rss_in_process_group(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("test_guard_mod", GUARD)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fake = subprocess.CompletedProcess([], 0, stdout="100 1024\n100 2048\n200 9999\n", stderr="")
        with mock.patch("subprocess.run", return_value=fake):
            self.assertEqual(mod._group_rss_kib(100), 3072)


class Probe(unittest.TestCase):
    def test_ok(self):
        if os.environ.get("FLOW_GUARD_TEST_SLEEP"):
            import time
            time.sleep(4)
