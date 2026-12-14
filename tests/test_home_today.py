import json
import time
import unittest

from test_home import Pumped


class TestTodayApi(unittest.TestCase):
    def test_home_supplies_the_local_calendar_date_for_its_header(self):
        h = Pumped(self)
        status, page = h.call("GET", "/api/home")
        self.assertEqual(status, 200)
        expected = time.strftime("%A %d %B").replace(" 0", " ")
        self.assertEqual(page["date"], expected)

    def test_day_one_setup_has_the_drawn_seven_steps_in_order(self):
        h = Pumped(self)
        page = h.call("GET", "/api/home")[1]
        self.assertEqual([step["id"] for step in page["setup"]],
                         ["mic", "permissions", "agent", "languages", "model", "workspace", "history"])
        self.assertEqual(len(page["setup"]), 7)
        self.assertEqual(page["setup"][3]["action"], "Choose languages")
        self.assertEqual(page["setup"][5]["action"], "Choose folder")
        self.assertEqual(page["setup"][6]["action"], "Keep 30 days")

    def test_day_one_comes_from_setup_not_an_empty_recent_history(self):
        established = Pumped(self)
        established.profile.welcomed = True
        established.session._recent = []
        page = established.call("GET", "/api/home")[1]
        self.assertFalse(page["day_one"])
        self.assertEqual(page["recent"], [])

        first_run = Pumped(self)
        first_run.session._recent = []
        page = first_run.call("GET", "/api/home")[1]
        self.assertEqual(page["first_run"]["current"], "welcome")
        self.assertTrue(page["day_one"])

    def test_home_groups_earlier_dates_separately_from_today(self):
        h = Pumped(self)
        h.profile.history = "keep"
        now = time.time()
        now = time.mktime((*time.localtime(now)[:3], 12, 0, 0, 0, 0, -1))
        for days in (4, 3, 2, 1):
            for i in range(6):
                h.session.history.add("dictated", f"word {i}", at=now - days * 86400 - 6 + i)
        h.session.history.flush()
        page = h.call("GET", "/api/home")[1]
        self.assertEqual(page["stats"]["today_count"], 0)
        self.assertEqual(len(page["earlier"]), 3)
        yesterday = page["earlier"][0]
        self.assertEqual(yesterday["day"], "Yesterday")
        self.assertEqual(yesterday["count"], 6)
        self.assertEqual(len(yesterday["entries"]), 5)
        self.assertEqual(yesterday["entries"][0]["text"], "word 5")
        h.profile.history = "off"
        self.assertEqual(h.call("GET", "/api/home")[1]["earlier"], [])

    def test_counts_apps_and_ask_answers_come_from_real_kept_entries(self):
        h = Pumped(self)
        h.profile.history = "keep"
        now = time.time()
        h.session.history.add("dictated", "one", at=now, app="SLACK.EXE")
        h.session.history.add("refined", "two", at=now + 1, app="OUTLOOK.EXE", cli="claude")
        h.session.history.add("asked", "question", at=now + 2, conv="c1", ws="/work/billing")
        h.session.history.add("answered", "real answer", at=now + 3, conv="c1", cli="claude")
        h.session.history.add("dictated", "three", at=now + 4, app="SLACK.EXE")
        h.session.history.flush()
        page = h.call("GET", "/api/home")[1]
        self.assertEqual(page["stats"]["today_count"], 4)
        self.assertEqual(page["stats"]["apps"], 2)
        asked = next(row for row in page["recent"] if row["outcome"] == "asked")
        self.assertEqual(asked["answer"], "real answer")
        self.assertEqual(asked["workspace"], "billing")

    def test_accuracy_series_and_failure_details_feed_the_drawn_states(self):
        h = Pumped(self)
        h.profile.history = "keep"
        now = time.time()
        (h.folder / "accuracy.json").write_text(json.dumps([
            {"at": now - 100, "errors_per_hundred": 9},
            {"at": now, "errors_per_hundred": 6},
        ]), encoding="utf-8")
        h.session.failures = [{"code": "permission_off"}]
        page = h.call("GET", "/api/home")[1]
        self.assertEqual(len(page["accuracy"]["series"]), 2)
        self.assertEqual(page["accuracy"]["previous_at"], now - 100)
        self.assertEqual(page["failures"][0]["code"], "permission_off")
        h.session.failures = [{"code": "core_crashed"}]
        self.assertEqual(h.call("GET", "/api/home")[1]["failures"][0]["code"], "core_crashed")


if __name__ == "__main__":
    unittest.main()
