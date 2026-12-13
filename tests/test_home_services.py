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
