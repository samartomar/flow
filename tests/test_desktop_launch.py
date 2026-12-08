import subprocess
import sys
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from flow.desktop_launch import DesktopLaunch


@unittest.skipUnless(sys.platform == "win32", "the desktop launch signal uses Win32")
class TestDesktopLaunch(unittest.TestCase):
    def test_a_second_process_signals_the_owner_and_exits(self):
        name = rf"Local\SamarTomar.Flow.Test.{uuid.uuid4()}"
        with DesktopLaunch(name) as owner:
            self.assertTrue(owner.primary)
            self.assertFalse(owner.requested())
            result = subprocess.run(
                [sys.executable, "-c", """
import sys
from unittest.mock import patch
from flow.desktop_launch import DesktopLaunch
from flow.__main__ import main
with patch("flow.desktop_launch.DesktopLaunch", lambda: DesktopLaunch(sys.argv[1])):
    with patch("flow.__main__._run_app", side_effect=AssertionError("second desktop")):
        raise SystemExit(main(sys.argv[2:]))
""", name, "--home"],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("opening Flow Home", result.stdout)
            self.assertTrue(owner.requested())
            self.assertFalse(owner.requested())
        with DesktopLaunch(name) as replacement:
            self.assertTrue(replacement.primary)

    def test_a_contender_can_take_over_after_the_owner_quits(self):
        name = rf"Local\SamarTomar.Flow.Test.{uuid.uuid4()}"
        contender_ready = threading.Event()
        owner_closed = threading.Event()

        def reopen():
            with DesktopLaunch(name) as contender:
                self.assertFalse(contender.primary)
                contender_ready.set()
                self.assertTrue(owner_closed.wait(5))
                self.assertFalse(contender.reopen())
                self.assertTrue(contender.primary)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with DesktopLaunch(name):
                result = pool.submit(reopen)
                self.assertTrue(contender_ready.wait(5))
            owner_closed.set()
            result.result(timeout=5)


@unittest.skipIf(sys.platform == "win32", "the POSIX guard; Windows has its own above")
class TestPosixDesktopLaunch(unittest.TestCase):
    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name

    def test_the_first_is_primary_and_a_second_in_another_process_asks_it_for_home(self):
        from flow.desktop_launch import PosixDesktopLaunch

        with PosixDesktopLaunch(self.dir) as owner:
            self.assertTrue(owner.primary)
            self.assertFalse(owner.requested())
            # Another process: `flock` is per open file, so a second object in this
            # process would contend too, but the case that matters is a second launch.
            result = subprocess.run([sys.executable, "-c", """
import sys
from flow.desktop_launch import PosixDesktopLaunch
with PosixDesktopLaunch(sys.argv[1]) as second:
    print(second.primary, second.reopen())
""", self.dir], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.stdout.split(), ["False", "True"], result.stderr)
            self.assertTrue(owner.requested())
            self.assertFalse(owner.requested())  # consumed

    def test_a_hard_killed_owner_leaves_no_lock_behind(self):
        from flow.desktop_launch import PosixDesktopLaunch

        owner = subprocess.Popen([sys.executable, "-c", """
import sys, time
from flow.desktop_launch import PosixDesktopLaunch
launch = PosixDesktopLaunch(sys.argv[1])
print(launch.primary, flush=True)
time.sleep(60)
""", self.dir], stdout=subprocess.PIPE, text=True)
        self.addCleanup(owner.kill)
        self.addCleanup(owner.stdout.close)
        self.assertEqual(owner.stdout.readline().strip(), "True")
        with PosixDesktopLaunch(self.dir) as contender:
            self.assertFalse(contender.primary)
            owner.kill()  # no atexit, no __exit__
            owner.wait(timeout=10)
            self.assertFalse(contender.reopen())  # nobody to send it to: it took over
            self.assertTrue(contender.primary)

    def test_a_stale_request_is_not_honoured_by_the_next_owner(self):
        from pathlib import Path

        from flow.desktop_launch import PosixDesktopLaunch

        (Path(self.dir) / "desktop.open").touch()
        with PosixDesktopLaunch(self.dir) as owner:
            self.assertTrue(owner.primary)
            self.assertFalse(owner.requested())

    def test_the_factory_picks_by_platform(self):
        from flow import desktop_launch

        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(desktop_launch, "PosixDesktopLaunch") as posix:
            desktop_launch.for_this_platform()
        posix.assert_called_once_with()
