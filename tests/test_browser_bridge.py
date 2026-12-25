from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from flow import browser_bridge, noca


class TestBrowserBridge(unittest.TestCase):
    def test_normalize_browser_and_asks_about_page(self):
        self.assertEqual(browser_bridge.normalize_browser("chrome"), "Google Chrome")
        self.assertEqual(browser_bridge.normalize_browser("Google Chrome.app"), "Google Chrome")
        self.assertEqual(browser_bridge.normalize_browser("Safari"), "Safari")
        self.assertEqual(browser_bridge.normalize_browser("arc"), "Arc")
        self.assertEqual(browser_bridge.normalize_browser("brave"), "Brave Browser")
        self.assertEqual(browser_bridge.normalize_browser("edge"), "Microsoft Edge")
        self.assertIsNone(browser_bridge.normalize_browser("Calculator"))

        self.assertTrue(browser_bridge.asks_about_page("Summarize this page"))
        self.assertTrue(browser_bridge.asks_about_page("Draft a reply to this email"))
        self.assertTrue(browser_bridge.asks_about_page("What changed in this PR?"))
        self.assertFalse(browser_bridge.asks_about_page("Explain recursion in Python"))

    def test_read_page_context_blocks_sensitive_before_js(self):
        with mock.patch.object(
            browser_bridge,
            "active_tab_info",
            return_value=("https://openrouter.ai/keys", "API Keys"),
        ), mock.patch.object(browser_bridge, "execute_tab_js") as exec_js:
            ctx, err = browser_bridge.read_page_context("Google Chrome", privacy_shield_enabled=True)
        self.assertIsNone(ctx)
        self.assertTrue(err.startswith("Privacy Shield blocked"))
        exec_js.assert_not_called()

    def test_read_page_context_scrubs_secrets(self):
        raw = json.dumps({
            "selection": "Bearer abcdefghijklmnopqrstuvwxyz12345",
            "text": "key is sk-or-v1-abcdefghijklmnopqrstuvwxyz123456 on page",
        })
        with mock.patch.object(
            browser_bridge,
            "active_tab_info",
            return_value=("https://github.com/samartomar/flow", "Flow Repo"),
        ), mock.patch.object(browser_bridge, "execute_tab_js", return_value=(raw, "")):
            ctx, err = browser_bridge.read_page_context("Google Chrome", privacy_shield_enabled=True)
        self.assertEqual(err, "")
        self.assertEqual(ctx["selection"], "Bearer [REDACTED]")
        self.assertIn("[REDACTED]", ctx["text"])
        self.assertNotIn("sk-or-v1-", ctx["text"])

    def test_snapshot_and_execute_privacy_gates(self):
        with mock.patch.object(
            browser_bridge,
            "active_tab_info",
            return_value=("https://chase.com/dashboard", "Chase"),
        ), mock.patch.object(browser_bridge, "execute_tab_js") as exec_js:
            snap, err = browser_bridge.snapshot_interactive_dom("Safari", privacy_shield_enabled=True)
            self.assertIsNone(snap)
            self.assertTrue(err.startswith("Privacy Shield blocked"))
            res, err2 = browser_bridge.execute_dom_actions(
                "Safari", [{"action": "click", "id": "1"}], privacy_shield_enabled=True
            )
            self.assertEqual(res, [])
            self.assertTrue(err2.startswith("Privacy Shield blocked"))
            exec_js.assert_not_called()

    def test_format_and_parse_dom_plan(self):
        table = browser_bridge.format_dom_table([
            {"id": "1", "role": "button", "label": "Submit", "value": ""},
            {"id": "2", "role": "input", "label": "Search", "value": "flow"},
        ])
        self.assertIn('[1] button "Submit"', table)
        self.assertIn('[2] input "Search" = "flow"', table)

        raw = '```json\n{"can_do": true, "summary": "Searched", "actions": [{"action": "fill", "id": "2", "text": "noca"}, {"action": "press_enter", "id": "2"}]}\n```'
        parsed = browser_bridge.parse_dom_plan(raw, {"1", "2"})
        self.assertIsNotNone(parsed)
        actions, summary = parsed
        self.assertEqual(summary, "Searched")
        self.assertEqual(len(actions), 2)

        self.assertIsNone(browser_bridge.parse_dom_plan('{"can_do": false, "actions": []}', {"1"}))
        self.assertIsNone(browser_bridge.parse_dom_plan('{"can_do": true, "actions": [{"action": "click", "id": "99"}]}', {"1"}))
        self.assertIsNone(browser_bridge.parse_dom_plan('{"can_do": true, "actions": [{"action": "eval", "id": "1"}]}', {"1"}))

    def test_noca_live_browser_task_success_and_shield_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = SimpleNamespace(
                noca_enabled=True,
                noca_auto_approve=True,
                noca_talkback=False,
                noca_continuous=False,
                noca_debug_log=False,
                noca_endpoint="",
                noca_model="",
                privacy_shield=True,
                privacy_shield_apps=[],
                save=lambda: True,
            )
            mgr = noca.NocaManager(profile=prof, root=Path(tmp))
            self.addCleanup(mgr.close)
            win = {"ok": True, "data": {"roots": [{"root_id": "w1", "app_name": "Google Chrome", "focused": True}]}}
            snap = {
                "browser": "Google Chrome",
                "url": "https://example.com",
                "title": "Example",
                "elements": [{"id": "1", "role": "button", "label": "Next", "value": ""}],
            }
            with mock.patch("sys.platform", "darwin"), \
                 mock.patch.object(mgr, "_computer_request", return_value=win), \
                 mock.patch.object(browser_bridge, "snapshot_interactive_dom", return_value=(snap, "")), \
                 mock.patch.object(mgr, "_llm_chat_once", return_value='{"can_do": true, "summary": "Clicked Next.", "actions": [{"action": "click", "id": "1"}]}'), \
                 mock.patch.object(browser_bridge, "execute_dom_actions", return_value=([{"ok": True}], "")):
                res = mgr._try_live_browser_task(
                    "t1", "click Next", {"id": "m", "base_url": "http://127.0.0.1:8095/v1"}, {"computer_ready": True}
                )
            self.assertEqual(res, "Clicked Next.")
            self.assertTrue(mgr.snapshot()["can_undo"])

            with mock.patch("sys.platform", "darwin"), \
                 mock.patch.object(mgr, "_computer_request", return_value=win), \
                 mock.patch.object(browser_bridge, "snapshot_interactive_dom", return_value=(None, "Privacy Shield blocked Google Chrome (sensitive page)")), \
                 mock.patch.object(mgr, "_fail_task") as fail_mock:
                res2 = mgr._try_live_browser_task(
                    "t2", "click Next", {"id": "m", "base_url": "http://127.0.0.1:8095/v1"}, {"computer_ready": True}
                )
            self.assertEqual(res2, "__PRIVACY_SHIELD_BLOCKED__")
            fail_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
