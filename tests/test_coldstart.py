"""`coldstart.origin` on a Mac: the kernel's `kinfo_proc` start time, because CPython there
has no `time._start_time` either (tests/test_first_run.py holds the Windows half)."""

import sys
import time
import unittest
from unittest import mock

from flow import coldstart


class TestTheMacStartTime(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "the kernel call is macOS's")
    def test_it_is_a_real_elapsed_time_on_a_mac(self):
        started = coldstart._mac_start()
        self.assertIsNotNone(started)
        self.assertLessEqual(started, time.time())
        elapsed = coldstart.origin()
        self.assertGreater(elapsed, 0.0)
        self.assertLess(elapsed, 86_400.0, "that is a timestamp, not an elapsed time")

    def test_it_answers_none_off_a_mac(self):
        with mock.patch.object(sys, "platform", "win32"):
            self.assertIsNone(coldstart._mac_start())

    @unittest.skipUnless(sys.platform == "darwin", "the kernel call is macOS's")
    def test_a_refused_call_is_none_not_an_exception(self):
        with mock.patch("ctypes.CDLL", side_effect=OSError("no libc")):
            self.assertIsNone(coldstart._mac_start())

    def test_load_stages_records_import_before_model_load(self):
        calls = []

        def fake_origin():
            # If stage_times() were called after load(), import would include model load.
            return 0.1 if not calls else 5.0

        def fake_load():
            calls.append("load")
            time.sleep(0.02)

        with mock.patch.object(coldstart, "origin", side_effect=fake_origin):
            marks = coldstart.load_stages(load=fake_load)
        self.assertEqual(marks[coldstart.STAGE_IMPORT], 0.1)
        self.assertGreaterEqual(marks[coldstart.STAGE_MODEL], 0.01)

    def test_origin_clamps_negative_clock_skew_to_zero(self):
        with mock.patch.object(coldstart, "_windows_start", return_value=None), \
                mock.patch.object(coldstart, "_mac_start", return_value=time.time() + 60.0), \
                mock.patch("time._start_time", None, create=True):
            self.assertEqual(coldstart.origin(), 0.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
