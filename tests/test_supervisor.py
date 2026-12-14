"""Crash supervision with a fake clock and process, at the launcher seam."""

import runpy
import sys
import unittest
from pathlib import Path
from unittest import mock

from flow.supervisor import render_swift, run_supervised


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now


class Process:
    def __init__(self, clock, status, runtime):
        self.clock, self.status, self.runtime = clock, status, runtime

    def wait(self):
        self.clock.now += self.runtime
        return self.status


class Factory:
    def __init__(self, clock, runs):
        self.clock, self.runs = clock, list(runs)
        self.started = 0

    def __call__(self):
        status, runtime = self.runs[self.started]
        self.started += 1
        return Process(self.clock, status, runtime)


class TestCrashSupervision(unittest.TestCase):
    def run_crashes(self, runs):
        clock = Clock()
        factory = Factory(clock, runs)
        stopped = []
        notified = []
        status = run_supervised(factory, clock.monotonic, stopped.append, notified.append)
        return status, factory.started, stopped, notified

    def test_one_late_crash_restarts_silently_and_a_clean_exit_finishes(self):
        status, started, stopped, notified = self.run_crashes([(1, 30), (0, 20)])
        self.assertEqual((status, started, stopped, notified), (0, 2, [], []))

    def test_a_second_crash_within_ten_minutes_stops_and_notifies_once(self):
        status, started, stopped, notified = self.run_crashes([(1, 31), (2, 40)])
        self.assertEqual(status, 2)
        self.assertEqual(started, 2)
        self.assertEqual(stopped, [2])
        self.assertEqual(notified, ["core_crashed"])

    def test_a_crash_before_thirty_seconds_is_never_restarted(self):
        for runtime in (0, 29.999):
            with self.subTest(runtime=runtime):
                status, started, stopped, notified = self.run_crashes([(1, runtime)])
                self.assertEqual((status, started), (1, 1))
                self.assertEqual(stopped, [1])
                self.assertEqual(notified, ["core_crashed"])

    def test_exactly_thirty_seconds_is_eligible_for_the_one_restart(self):
        _status, started, _stopped, _notified = self.run_crashes([(1, 30), (0, 1)])
        self.assertEqual(started, 2)

    def test_a_crash_after_the_ten_minute_window_starts_a_new_sequence(self):
        status, started, stopped, notified = self.run_crashes(
            [(1, 30), (1, 601), (0, 1)])
        self.assertEqual((status, started, stopped, notified), (0, 3, [], []))

class TestOneGeneratedCrashPolicy(unittest.TestCase):
    def test_the_native_decision_equals_the_supervisor_source(self):
        generated = Path(__file__).resolve().parent.parent / "native" / "crash_policy.swift"
        self.assertEqual(generated.read_text(encoding="utf-8"), render_swift())
        swift = (generated.parent / "flow_app.swift").read_text(encoding="utf-8")
        self.assertIn("CrashPolicy.mayRestart", swift)
        self.assertIn("CrashPolicy.windowSeconds", swift)


class TestTheWindowsLauncherOwnsRecovery(unittest.TestCase):
    def test_desktop_launch_forwards_only_the_user_arguments_to_the_core(self):
        path = Path(__file__).resolve().parent.parent / "packaging" / "entrypoint.py"
        launcher = runpy.run_path(str(path))
        with mock.patch.object(sys, "argv", ["Flow Desktop.exe", "--home"]), \
                mock.patch("subprocess.Popen") as start, \
                mock.patch.object(Path, "exists", return_value=False):
            start.return_value.wait.return_value = 0
            self.assertEqual(launcher["_supervise_windows"](), 0)
        self.assertEqual(start.call_args.args[0], [sys.executable, "--home"])
        self.assertEqual(start.call_args.kwargs["env"]["FLOW_CORE"], "1")

    def test_the_packaged_parent_supervises_and_serves_stopped(self):
        source = (Path(__file__).resolve().parent.parent /
                  "packaging" / "entrypoint.py").read_text(encoding="utf-8")
        for bit in ("run_supervised", 'CHILD_ENV = "FLOW_CORE"', "RecoveryServer",
                    'icon.set_health("stopped"', "restart.request", "webbrowser.open"):
            self.assertIn(bit, source)


if __name__ == "__main__":
    unittest.main()
