"""An already-open Home keeps its Stopped banner after the core dies."""

import json
import tempfile
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from flow.recovery import RecoveryServer, load_connection, save_connection


class TestRecoveryHome(unittest.TestCase):
    def setUp(self):
        self.restarts = []
        self.reports = []
        self.server = RecoveryServer(self.restarts.append, self.reports.append, token="test")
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


if __name__ == "__main__":
    unittest.main()
