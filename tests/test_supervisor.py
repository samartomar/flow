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

    def test_restart_strips_transient_flags_and_handles_unlink_or_spawn_errors(self):
        import importlib.util
        import tempfile

        path = Path(__file__).resolve().parent.parent / "packaging" / "entrypoint.py"
        spec = importlib.util.spec_from_file_location("flow_test_entrypoint_sup", path)
        entrypoint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(entrypoint)

        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            flow_dir = home / ".flow"
            flow_dir.mkdir()
            req = flow_dir / "restart.request"
            req.write_text("1", encoding="utf-8")
            with mock.patch.object(Path, "home", return_value=home), \
                    mock.patch.object(Path, "unlink", side_effect=OSError("busy")):
                self.assertFalse(entrypoint._restart_requested())

            # First launch keeps --home/--arm; restart strips both; Popen OSError enters recovery cleanly.
            seen_argv = []

            def fake_popen(cmd, **_kw):
                seen_argv.append(cmd)
                proc = mock.Mock()
                if len(seen_argv) == 1:
                    req.write_text("1", encoding="utf-8")
                    proc.wait.return_value = 0
                else:
                    proc.wait.return_value = 0
                return proc

            with mock.patch.object(Path, "home", return_value=home), \
                    mock.patch.object(sys, "argv", ["Flow Desktop.exe", "--home", "--arm", "--lite"]), \
                    mock.patch("subprocess.Popen", side_effect=fake_popen):
                self.assertEqual(entrypoint._supervise_windows(), 0)
            self.assertEqual(seen_argv[0], [sys.executable, "--home", "--arm", "--lite"])
            self.assertEqual(seen_argv[1], [sys.executable, "--lite"])

            with mock.patch.object(Path, "home", return_value=home), \
                    mock.patch.object(sys, "argv", ["Flow Desktop.exe"]), \
                    mock.patch("subprocess.Popen", side_effect=OSError("missing exe")), \
                    mock.patch.object(entrypoint, "_recover", return_value=1) as recover:
                self.assertEqual(entrypoint._supervise_windows(), 1)
            recover.assert_called_once_with(1)

    def test_recover_falls_back_to_ephemeral_port_clears_stale_and_uses_window_launch(self):
        import importlib.util
        import queue
        import tempfile
        from flow import recovery, tray

        path = Path(__file__).resolve().parent.parent / "packaging" / "entrypoint.py"
        spec = importlib.util.spec_from_file_location("flow_test_entrypoint_rec", path)
        entrypoint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(entrypoint)

        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            flow_dir = home / ".flow"
            flow_dir.mkdir()
            rec_file = flow_dir / "recovery.json"
            rec_file.write_text('{"token": "tok", "port": 9999}', encoding="utf-8")

            server_ephemeral = mock.Mock(port=54321, window_query="window=1")
            calls = []

            def make_server(*_a, port=0, **_kw):
                calls.append(port)
                if port == 9999:
                    srv = mock.Mock()
                    srv.start.side_effect = OSError("address in use")
                    return srv
                return server_ephemeral

            icon = mock.Mock()
            icon.events = queue.Queue()
            icon.events.put(tray.HOME)
            icon.events.put(tray.QUIT)
            icon.start.return_value = True

            with mock.patch.object(Path, "home", return_value=home), \
                    mock.patch.object(recovery, "RecoveryServer", side_effect=make_server), \
                    mock.patch.object(tray, "Tray", return_value=icon), \
                    mock.patch.object(tray, "available", return_value=True), \
                    mock.patch("flow.home.window.launch", return_value="window") as launch:
                self.assertEqual(entrypoint._recover(2), 2)
            self.assertEqual(calls, [9999, 0])
            self.assertIn("127.0.0.1:54321", launch.call_args.args[0])
            self.assertFalse(rec_file.exists())

    def test_entrypoint_sets_no_default_cwd_exe_path_for_cuda_install(self):
        import importlib.util
        import os

        path = Path(__file__).resolve().parent.parent / "packaging" / "entrypoint.py"
        spec = importlib.util.spec_from_file_location("flow_test_entrypoint_env", path)
        entrypoint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(entrypoint)

        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(sys, "argv", ["flow.exe", "--install-cuda-runtime", "tmp"]), \
                mock.patch("flow.cuda_setup.install") as install:
            self.assertEqual(entrypoint.main(), 0)
            self.assertEqual(os.environ.get("NoDefaultCurrentDirectoryInExePath"), "1")
            install.assert_called_once()


if __name__ == "__main__":
    unittest.main()
