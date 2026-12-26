"""Unit tests for OpenSky Batch 1: instant commands, numbered AX overlay, and point highlight."""

from __future__ import annotations

from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from flow import noca, noca_numbers


class NocaNumbersParserTest(unittest.TestCase):
    def test_parse_number_command(self):
        self.assertEqual(noca_numbers.parse_number_command("show numbers"), {"action": "show"})
        self.assertEqual(noca_numbers.parse_number_command("Hey NOCA, can you show the numbers?"), {"action": "show"})
        self.assertEqual(noca_numbers.parse_number_command("hide numbers"), {"action": "hide"})
        self.assertEqual(noca_numbers.parse_number_command("click 3"), {"action": "click", "number": 3})
        self.assertEqual(noca_numbers.parse_number_command("press number twenty one"), {"action": "click", "number": 21})
        self.assertEqual(noca_numbers.parse_number_command("select three"), {"action": "click", "number": 3})
        # Bare number only allowed while numbers overlay is active
        self.assertIsNone(noca_numbers.parse_number_command("5", active=False))
        self.assertEqual(noca_numbers.parse_number_command("5", active=True), {"action": "click", "number": 5})
        self.assertEqual(noca_numbers.parse_number_command("four", active=True), {"action": "click", "number": 4})
        self.assertIsNone(noca_numbers.parse_number_command("click 99"))
        self.assertIsNone(noca_numbers.parse_number_command("click save"))

    def test_parse_point_command(self):
        self.assertEqual(noca_numbers.parse_point_command("point to the Save button"), "save")
        self.assertEqual(noca_numbers.parse_point_command("highlight mute"), "mute")
        self.assertEqual(noca_numbers.parse_point_command("where is the Search field?"), "search")
        self.assertIsNone(noca_numbers.parse_point_command("open Notes and point to Save"))
        self.assertIsNone(noca_numbers.parse_point_command("click Save"))


class NocaNumbersLayoutAndMatchTest(unittest.TestCase):
    def test_layout_number_badges_filters_dedupes_and_avoids_overlap(self):
        outline = [
            {"ref": "r-bg", "role": "group", "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}},
            {"ref": "r-1", "role": "button", "name": "Back", "actions": ["press"], "bounds": {"x": 100, "y": 80, "width": 60, "height": 28}},
            # Duplicate overlapping rect should be skipped
            {"ref": "r-dup", "role": "button", "name": "Back", "actions": ["press"], "bounds": {"x": 102, "y": 81, "width": 60, "height": 28}},
            {"ref": "r-2", "role": "button", "name": "Forward", "actions": ["press"], "bounds": {"x": 170, "y": 80, "width": 60, "height": 28}},
            {"ref": "r-3", "role": "text_field", "name": "Search", "actions": ["focus"], "bounds": {"x": 260, "y": 80, "width": 200, "height": 28}},
        ]
        badges = noca_numbers.layout_number_badges(outline, limit=10)
        self.assertEqual(len(badges), 3)
        self.assertEqual([b["n"] for b in badges], [1, 2, 3])
        self.assertEqual([b["name"] for b in badges], ["Back", "Forward", "Search"])
        # Badges should not overlap each other
        for i in range(len(badges)):
            for j in range(i + 1, len(badges)):
                dx = abs(badges[i]["bx"] - badges[j]["bx"])
                dy = abs(badges[i]["by"] - badges[j]["by"])
                self.assertTrue(dx >= 28 or dy >= 24, f"badges {i+1} and {j+1} too close: ({dx},{dy})")

    def test_match_ax_control_by_name(self):
        outline = [
            {"ref": "r1", "role": "button", "name": "Save Changes", "bounds": {"x": 100, "y": 100, "width": 120, "height": 32}},
            {"ref": "r2", "role": "button", "name": "Cancel", "bounds": {"x": 240, "y": 100, "width": 80, "height": 32}},
        ]
        exact = noca_numbers.match_ax_control_by_name(outline, "Cancel")
        self.assertIsNotNone(exact)
        self.assertEqual(exact["ref"], "r2")
        sub = noca_numbers.match_ax_control_by_name(outline, "save")
        self.assertIsNotNone(sub)
        self.assertEqual(sub["ref"], "r1")
        self.assertIsNone(noca_numbers.match_ax_control_by_name(outline, "nonexistent control"))


class InstantCommandsExpandedTest(unittest.TestCase):
    def test_expanded_browser_text_folder_and_scroll_commands(self):
        self.assertEqual(noca.match_instant_command("zoom in"), {"kind": "hotkey", "keys": ["command", "equal"], "label": "zoom in"})
        self.assertEqual(noca.match_instant_command("reset zoom"), {"kind": "hotkey", "keys": ["command", "0"], "label": "reset zoom"})
        self.assertEqual(noca.match_instant_command("reopen closed tab"), {"kind": "hotkey", "keys": ["command", "shift", "t"], "label": "reopen closed tab"})
        self.assertEqual(noca.match_instant_command("switch to tab 3"), {"kind": "hotkey", "keys": ["command", "3"], "label": "switch to tab 3"})
        self.assertEqual(noca.match_instant_command("last tab"), {"kind": "hotkey", "keys": ["command", "9"], "label": "last tab"})
        self.assertEqual(noca.match_instant_command("address bar"), {"kind": "hotkey", "keys": ["command", "l"], "label": "address bar"})
        self.assertEqual(noca.match_instant_command("bold the selection"), {"kind": "hotkey", "keys": ["command", "b"], "label": "bold the selection"})
        self.assertEqual(noca.match_instant_command("scroll down 400"), {"kind": "scroll", "direction": "down", "amount": 7})
        self.assertEqual(noca.match_instant_command("scroll up a bit"), {"kind": "scroll", "direction": "up", "amount": 2})
        self.assertEqual(noca.match_instant_command("a little more"), {"kind": "scroll_more"})
        self.assertEqual(noca.match_instant_command("open downloads"), {"kind": "open_folder", "folder": "downloads"})
        self.assertEqual(noca.match_instant_command("open my desktop folder"), {"kind": "open_folder", "folder": "desktop"})
        self.assertEqual(noca.match_instant_command("select all the text"), {"kind": "hotkey", "keys": ["command", "a"], "label": "select all the text"})

    def test_numbers_ax_press_and_point_highlight_and_scroll_more(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=True, noca_talkback=False,
                noca_continuous=False, noca_debug_log=False,
                noca_endpoint="", noca_model="", save=lambda: True,
            )
            cues: list[dict] = []
            mgr = noca.NocaManager(profile=profile, root=root, on_overlay_event=cues.append)
            mgr.token_path.parent.mkdir(parents=True, exist_ok=True)
            mgr.token_path.write_text("tok", encoding="utf-8")
            mgr.ca_path.write_text("ca", encoding="utf-8")

            posted: list[dict] = []

            def fake_computer(method, path, payload=None, timeout=5.0):
                if path.startswith("/accessibility/windows"):
                    return {"ok": True, "data": {"roots": [{"root_id": "w1", "provider": "macos_ax", "app_name": "Notes", "title": "Draft", "focused": True, "bounds": {"x": 100, "y": 100, "width": 800, "height": 600}}]}}
                if path.startswith("/accessibility/snapshot"):
                    return {"ok": True, "data": {"outline": [
                        {"ref": "r1", "role": "button", "name": "Bold", "actions": ["press"], "bounds": {"x": 120, "y": 120, "width": 50, "height": 28}},
                        {"ref": "r2", "role": "button", "name": "Save", "actions": ["press"], "bounds": {"x": 200, "y": 120, "width": 60, "height": 28}},
                    ]}}
                if path.startswith("/screenshot/"):
                    return {"ok": True, "data": {"state": {"header": {"state_id": "st-1"}}}}
                if path == "/actions":
                    posted.append(payload)
                    return {"ok": True, "data": {"results": [{"dispatched": True}]}}
                return {"ok": False}

            with mock.patch.object(mgr, "_computer_request", side_effect=fake_computer):
                # 1. Show numbers emits 2 badges
                msg = mgr._handle_number_command("t1", {"action": "show"})
                self.assertIn("Showing 2 controls", msg)
                self.assertEqual(cues[-1]["kind"], "numbers")
                self.assertEqual(len(cues[-1]["items"]), 2)

                # 2. Click 2 uses AXPress directly on r2 and clears badges
                click_msg = mgr._handle_number_command("t2", {"action": "click", "number": 2})
                self.assertEqual(click_msg, "Clicked Save.")
                self.assertEqual(posted[-1]["actions"], [{"action": "press", "target": {"ref": "r2"}}])
                self.assertEqual(mgr._number_targets, [])

                # 3. Point to Save emits highlight cue with zero action POSTs
                before_posts = len(posted)
                pt_msg = mgr._handle_point_command("Save")
                self.assertEqual(pt_msg, "Highlighted Save.")
                self.assertEqual(len(posted), before_posts)
                self.assertEqual(cues[-1]["kind"], "highlight")
                self.assertEqual(cues[-1]["label"], "Save")

                # 4. Stateful "a little more" repeats last scroll direction within 15s
                mgr._last_scroll = ("down", time.monotonic())
                more_msg = mgr._execute_instant_command("t3", "a little more", {"kind": "scroll_more"})
                self.assertEqual(more_msg, "Scrolled down.")
                self.assertEqual(posted[-1]["actions"][0]["action"], "scroll")
                self.assertEqual(posted[-1]["actions"][0]["direction"], "down")


if __name__ == "__main__":
    unittest.main()
