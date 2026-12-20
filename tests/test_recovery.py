"""An already-open Home keeps its Stopped banner after the core dies."""

import json
import os
import stat
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from flow.recovery import RecoveryServer, clear_connection, load_connection, save_connection


class TestRecoveryHome(unittest.TestCase):
    def setUp(self):
        self.restarts = []
        self.reports = []
        self.server = RecoveryServer(
            lambda: self.restarts.append(True),
            lambda: self.reports.append(True),
            token="test",
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def call(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.server.origin + path, data=data, method=method)
        request.add_header("X-Flow-Token", "test")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.status, json.loads(response.read())

    def test_the_same_home_origin_and_token_serve_stopped_and_the_crash_fixes(self):
        status, state = self.call("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["health"], "stopped")
        self.assertEqual(state["failures"][0]["code"], "core_crashed")
        self.assertEqual(state["failures"][0]["fix"]["label"], "Restart dictation")
        self.assertEqual(state["mic_check"], {"state": "idle"})
        self.assertEqual(state["navigate"], None)

    def test_the_connection_record_lets_the_launcher_reuse_the_open_pages_origin(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = SimpleNamespace(path=Path(folder) / "profile.json")
            save_connection(profile, self.server)
            connection = load_connection(Path(folder) / "recovery.json")
        self.assertEqual(connection, {"token": "test", "port": self.server.port})

    def test_the_page_draws_state_banners_even_when_all_other_page_routes_are_stopped(self):
        js = (Path(__file__).resolve().parent.parent /
              "flow" / "home" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("failureSignature", js)
        self.assertIn('pageEl.innerHTML = failureBanners()', js)

    def test_restart_and_report_reach_the_supervisor_not_a_dead_core(self):
        self.assertEqual(self.call("POST", "/api/failure/fix",
                                   {"action": "restart_dictation"}),
                         (200, {"ok": True}))
        self.assertEqual(self.restarts, [True])
        self.call("POST", "/api/failure/fix", {"action": "report_crash"})
        self.assertEqual(self.reports, [True])

    def test_threading_event_set_callbacks_work_without_extra_arguments(self):
        restart = threading.Event()
        report = threading.Event()
        server = RecoveryServer(restart.set, report.set, token="ev")
        server.start()
        self.addCleanup(server.stop)
        self.assertEqual(server.timeout, 10.0)
        for action in ("restart_dictation", "report_crash"):
            req = urllib.request.Request(
                server.origin + "/api/failure/fix",
                data=json.dumps({"action": action}).encode(),
                method="POST",
            )
            req.add_header("X-Flow-Token", "ev")
            req.add_header("Content-Type", "application/json")
            with urllib.request.urlopen(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
        self.assertTrue(restart.is_set())
        self.assertTrue(report.is_set())

    def test_save_clear_and_load_connection_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = SimpleNamespace(path=Path(folder) / "profile.json")
            save_connection(profile, self.server)
            rec = Path(folder) / "recovery.json"
            self.assertTrue(rec.is_file())
            self.assertFalse((Path(folder) / "recovery.tmp").exists())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(rec.stat().st_mode), 0o600)
            clear_connection(profile)
            self.assertFalse(rec.exists())
            clear_connection(None)

            for bad in ({"token": "", "port": 1234}, {"token": "t", "port": True},
                        {"token": "t", "port": 0}, {"token": "t", "port": 70000}):
                rec.write_text(json.dumps(bad), encoding="utf-8")
                self.assertIsNone(load_connection(rec))


if __name__ == "__main__":
    unittest.main()
