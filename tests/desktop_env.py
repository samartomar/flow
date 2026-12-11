"""Keep mocked app launches separate from a developer's running Flow."""

import shutil
import tempfile
import unittest
import uuid
from unittest import mock

from flow.desktop_launch import DesktopLaunch, PosixDesktopLaunch


def isolate_desktop():
    name = rf"Local\SamarTomar.Flow.Test.{uuid.uuid4()}"
    patch = mock.patch("flow.desktop_launch.DesktopLaunch",
                       side_effect=lambda: DesktopLaunch(name))
    patch.start()
    unittest.addModuleCleanup(patch.stop)
    # The Mac's guard is a lock file under ~/.flow; a test launch must take its own,
    # never the one a developer's running Flow holds.
    folder = tempfile.mkdtemp(prefix="flow-launch-test-")
    unittest.addModuleCleanup(shutil.rmtree, folder, ignore_errors=True)
    posix = mock.patch("flow.desktop_launch.PosixDesktopLaunch",
                       side_effect=lambda: PosixDesktopLaunch(folder))
    posix.start()
    unittest.addModuleCleanup(posix.stop)
    # The Mac's hands, for the same reason. A launch faked as darwin would otherwise
    # compile `flow_keys.swift` into the developer's real ~/.flow/bin and start the
    # helper — on a real Mac that is a process asking TCC about Input Monitoring from
    # inside a test run. `tests/test_main.py` drives `keys_mac.start` through fakes
    # where the wiring is what is under test.
    keys = mock.patch("flow.keys_mac.start", return_value=(None, None))
    keys.start()
    unittest.addModuleCleanup(keys.stop)
    # These wiring tests use fake sessions but real Home objects. A mock launch
    # must not fetch a production model into the developer's cache.
    downloads = mock.patch("flow.home.models.Downloader.start")
    downloads.start()
    unittest.addModuleCleanup(downloads.stop)
