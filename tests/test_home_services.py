import unittest
from types import SimpleNamespace

from test_home import Pumped

from flow.home.services import Registry


class RegistryTest(unittest.TestCase):
    def test_registered_actions_dispatch_and_unknown_actions_are_refused(self):
        class Service:
            METHODS = ("echo",)

            def __init__(self, api):
                self.api = api

            def echo(self, body):
                return {"api": self.api, **body}

        registry = Registry()
        registry.register(Service)
        api = SimpleNamespace()
        self.assertEqual(registry.dispatch(api, "echo", {"ok": True}),
                         {"api": api, "ok": True})
        with self.assertRaises(AttributeError):
            registry.dispatch(api, "../echo", {})


class ApiCompositionTest(unittest.TestCase):
    def test_today_and_legacy_history_routes_use_fake_sessions(self):
        h = Pumped(self)
        status, today = h.call("GET", "/api/home")
        self.assertEqual(status, 200)
        self.assertEqual(today["recent"][0]["id"], "memory-0")
        self.assertEqual(h.call("POST", "/api/home/receipt"),
                         (200, {**today["receipt"], "items": []}))
        self.assertEqual(h.call("GET", "/api/history")[0], 200)
        self.assertEqual(h.call("GET", "/api/nope"),
                         (404, {"error": "no such page"}))

    def test_settings_service_is_extracted_without_changing_its_public_api(self):
        from flow.home.page_services import SettingsService
        from flow.home.services.settings import SettingsService as ExtractedSettingsService

        self.assertIs(SettingsService, ExtractedSettingsService)
        h = Pumped(self)
        status, before = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        for theme in ("dark", "system", "light"):
            status, page = h.call("POST", "/api/settings/theme", {"theme": theme})
            self.assertEqual(status, 200)
            self.assertEqual(page["theme"], theme)
            self.assertEqual(set(page), set(before))

    def test_service_modules_import_cleanly_in_isolation(self):
        import subprocess
        import sys

        modules = (
            "flow.home.page_services",
            "flow.home.services.ask",
            "flow.home.services.dictate",
            "flow.home.services.history",
            "flow.home.services.notes",
            "flow.home.services.onboarding",
            "flow.home.services.refine",
            "flow.home.services.settings",
            "flow.home.services.settings_mac_data",
            "flow.home.services.settings_speech_agent",
            "flow.home.services.today",
            "flow.home.services.transforms",
        )
        script = "; ".join(f"import {m}" for m in modules)
        res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, res.stderr)
