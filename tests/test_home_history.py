import time
import unittest

from test_home import Pumped

from flow.history import ANSWERED, ASKED, DICTATED, REFINED, SET_ASIDE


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


class HistoryPageTest(unittest.TestCase):
    def test_home_and_history_pair_each_ask_with_its_own_answer(self):
        h = Pumped(self)
        h.profile.history = "keep"
        store = h.session.history
        for kind, text, conv in [
            (ASKED, "First?", "chat"), (ASKED, "Other?", "other"),
            (ANSWERED, "First answer", "chat"), (ANSWERED, "Other answer", "other"),
            (ASKED, "Second?", "chat"), (ANSWERED, "Second answer", "chat"),
            (ASKED, "Pending?", "chat")
        ]:
            store.add(kind, text, conv=conv)
        for method, path, key in (("POST", "/api/history/list", "entries"),
                                  ("GET", "/api/home", "recent")):
            with self.subTest(path=path):
                status, page = h.call(method, path, {})
                self.assertEqual(status, 200)
                self.assertEqual({r["text"]: r.get("answer", "") for r in page[key]}, {
                    "First?": "First answer", "Second?": "Second answer",
                    "Other?": "Other answer", "Pending?": "",
                })

    def test_hand_overrides_content_kind_when_reporting_where_words_landed(self):
        from flow.home.api import _entry_view

        entry = dict(id="one", kind=DICTATED, text="words", at=1, outcome="dictated",
                     app="Field", how="not pasted")
        for outcome in ("dictated", "refined"):
            view = _entry_view({**entry, "outcome": outcome}, 1)
            self.assertEqual(view["outcome"], "not_pasted")
            self.assertTrue(view["recover"])
        for how, label in (("kept", "Kept in History"), ("inserted", "Inserted in Flow"),
                           ("copied", "Copied to clipboard")):
            view = _entry_view({**entry, "how": how}, 1)
            self.assertEqual(view["landing"], label)
            self.assertEqual(view["outcome"], "dictated")

    def test_unclear_speech_has_a_plain_reason_and_can_be_recovered(self):
        from flow.home.api import _entry_view
        for reason, expected in (("unconfident", "Speech was unclear"),
                                 ("filler", "Possible background noise")):
            row = _entry_view(dict(id="a", kind=SET_ASIDE, text="Okay.", at=1, reason=reason), 1)
            self.assertEqual(row["why"], expected)
            self.assertTrue(row["recover"])

    def seed(self, h):
        h.profile.history = "keep"
        now = time.time()
        h.session.history.add(DICTATED, "Send the staging link.", at=now - 86400,
                              how="pasted", app="Slack")
        h.session.history.add(DICTATED, "Ask whether the cache key includes the platform.",
                              at=now - 3, how="not pasted", app="Terminal")
        h.session.history.add(SET_ASIDE, "and the cache key should still",
                              at=now - 2, reason="unconfident")
        h.session.history.add(ASKED, "Should the retry live in the scheduler?",
                              at=now - 1, outcome="asked", ws="billing", conv="conversation-1")
        h.session.history.add(ANSWERED, "In the scheduler, which sees every batch.",
                              at=now - 0.5, conv="conversation-1")
        h.session.history.add(REFINED, "Look at why the export queue drains early.",
                              at=now, heard="look at why the export cue drains early",
                              corrected="look at why the export queue drains early",
                              outcome="refined", style="Prompt", app="Terminal")
        h.session.history.flush()

    def test_search_counts_groups_and_asked_filter_come_from_real_entries(self):
        h = Pumped(self)
        self.seed(h)
        status, page = h.call("POST", "/api/history/list", {"query": "cache key"})
        self.assertEqual(status, 200)
        self.assertEqual(page["match_count"], 2)
        self.assertEqual(page["total_count"], 5)
        self.assertEqual(page["counts"], {
            "all": 2, "dictated": 1, "refined": 0, "asked": 0, "set_aside": 1,
        })
        self.assertEqual([(group["day"], group["count"], len(group["entries"]))
                          for group in page["groups"]], [("Today", 2, 2)])
        status, asked = h.call("POST", "/api/history/list", {"kind": "asked"})
        self.assertEqual(status, 200)
        self.assertEqual([row["kind"] for row in asked["entries"]], ["asked"])
        self.assertEqual(asked["entries"][0]["answer"], "In the scheduler, which sees every batch.")
        self.assertEqual(asked["entries"][0]["workspace"], "billing")
        _status, all_rows = h.call("POST", "/api/history/list", {})
        self.assertEqual([group["day"] for group in all_rows["groups"]],
                         ["Today", "Yesterday"])

    def test_recording_omits_rejected_fragments_but_keeps_recovery(self):
        h = Pumped(self)
        h.profile.history = "keep"
        run = object()
        for text in ("Start.", "End."):
            h.session.history.add(DICTATED, text, handsfree_run=run, how="pasted")
            h.session.history.add(SET_ASIDE, "Yeah.", reason="filler")
        _, page = h.call("POST", "/api/history/list", {"kind": "all"})
        self.assertEqual([e["text"] for e in page["entries"]], ["Start. End."])
        _, recovery = h.call("POST", "/api/history/list", {"kind": "set_aside"})
        self.assertEqual(recovery["entries"][0]["text"], "Yeah.")

    def test_no_matches_keeps_filter_counts_and_reports_zero_matches(self):
        h = Pumped(self)
        self.seed(h)
        _status, page = h.call("POST", "/api/history/list", {"query": "quarterly forecast"})
        self.assertEqual(page["match_count"], 0)
        self.assertEqual(page["entries"], [])
        self.assertEqual(page["counts"]["all"], 5)

    def test_confirmed_heard_correction_queues_pair_when_landed_text_is_already_fixed(self):
        h = Pumped(self)
        self.seed(h)
        entry = next(row for row in h.session.history.entries() if row["kind"] == REFINED)
        body = {"id": entry["id"], "wrong": "cue", "right": "queue", "always": True}
        status, answer = h.call("POST", "/api/history/fix", body)
        self.assertEqual(status, 200)
        self.assertIn("confirmation", answer)
        status, page = h.call("POST", "/api/history/fix", {**body, "confirmed": True})
        self.assertEqual(status, 200)
        self.assertEqual(page["entries"][0]["text"], "Look at why the export queue drains early.")
        self.assertTrue((h.folder / "lexicon.txt").read_text(encoding="utf-8").endswith("\ncue -> queue\n"))

    def test_history_fix_returns_404_when_update_returns_false(self):
        from unittest import mock

        h = Pumped(self)
        self.seed(h)
        entry = next(row for row in h.session.history.entries() if row["kind"] == DICTATED)
        with mock.patch.object(h.session.history, "update", return_value=False):
            status, _ = h.call("POST", "/api/history/fix", {
                "id": entry["id"], "wrong": "cache", "right": "memory"})
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
