import unittest

from test_home import Pumped


class HistoryServiceCompositionTest(unittest.TestCase):
    def test_history_routes_dispatch_from_the_registered_history_service(self):
        from flow.home.page_services import HistoryService as CompatibleService
        from flow.home.services.history import HistoryService

        self.assertIs(CompatibleService, HistoryService)
        self.assertEqual(HistoryService.__module__, "flow.home.services.history")
        h = Pumped(self)
        status, page = h.call("POST", "/api/history/list", {"kind": "all", "query": ""})
        self.assertEqual(status, 200)
        self.assertIn("entries", page)


if __name__ == "__main__":
    unittest.main()
