"""Tests for optional media pause behavior (`flow/media.py`)."""

import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow import media  # noqa: E402


class TestMediaPause(unittest.TestCase):
    def test_macos_pause_guards_running_music_and_runs_in_background_thread(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def fake_run(argv, **kwargs):
            calls.append(argv)
            started.set()
            release.wait(2.0)

        with mock.patch.object(media.sys, "platform", "darwin"), \
                mock.patch.object(media.subprocess, "run", side_effect=fake_run):
            t0 = time.monotonic()
            self.assertTrue(media.pause(SimpleNamespace(pause_media=True)))
            self.assertLess(time.monotonic() - t0, 0.3)
            self.assertTrue(started.wait(1.0))
            try:
                # Overlapping pause calls while _pausing is held do not stack.
                media._pause_macos()
                self.assertEqual(len(calls), 1)
                self.assertIn('if application "Music" is running then', calls[0][-1])
            finally:
                release.set()

    def test_unsupported_platform_returns_false(self):
        with mock.patch.object(media.sys, "platform", "linux"):
            self.assertFalse(media.pause(SimpleNamespace(pause_media=True)))


if __name__ == "__main__":
    unittest.main()
