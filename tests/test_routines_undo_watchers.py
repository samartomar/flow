from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from flow import noca, routines, watchers
from test_home import Pumped


class TestRoutines(unittest.TestCase):
    def test_add_edit_delete_and_template_expansion(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "routines.json"
            now = time.strptime("2026-12-25 09:30", "%Y-%m-%d %H:%M")

            items = routines.change(
                path,
                {
                    "action": "add",
                    "phrase": "standup note",
                    "kind": "dictate",
                    "text": "Standup {date} ({day}) {time}: {json}",
                },
            )
            self.assertEqual(len(items), 1)
            hit = routines.match(path, "Standup note!", kinds=("dictate",), now=now)
            self.assertIsNotNone(hit)
            self.assertEqual(hit["expanded_text"], "Standup 2026-12-25 (Friday) 09:30: {json}")
            self.assertIsNone(routines.match(path, "standup note", kinds=("macro",), now=now))

            routines.change(
                path,
                {
                    "action": "add",
                    "phrase": "explain error",
                    "kind": "ask",
                    "prompt": "Explain this error simply: {arg}",
                },
            )
            ask_hit = routines.match(path, "Explain error segmentation fault", kinds=("ask",), now=now)
            self.assertIsNotNone(ask_hit)
            self.assertEqual(ask_hit["expanded_prompt"], "Explain this error simply: segmentation fault")

            routines.change(
                path,
                {
                    "action": "edit",
                    "previous_phrase": "standup note",
                    "phrase": "daily standup",
                    "kind": "macro",
                    "steps": ["open Calendar", "volume up"],
                },
            )
            macro_hit = routines.match(path, "daily standup", kinds=("macro",), now=now)
            self.assertIsNotNone(macro_hit)
            self.assertEqual(macro_hit["expanded_steps"], ["open Calendar", "volume up"])

            remaining = routines.change(path, {"action": "delete", "phrase": "daily standup"})
            self.assertEqual([r["phrase"] for r in remaining], ["explain error"])

    def test_refuses_symlinked_routines_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.json"
            real.write_text("[]", encoding="utf-8")
            link = Path(tmp) / "routines.json"
            link.symlink_to(real)
            with self.assertRaises(OSError):
                routines.change(link, {"action": "add", "phrase": "hi", "kind": "dictate", "text": "hello"})

    def test_api_dictate_routine_isolated(self):
        h = Pumped(self)
        code, page = h.call(
            "POST",
            "/api/dictate/routine",
            {
                "action": "add",
                "phrase": "morning workspace",
                "kind": "macro",
                "steps": ["open Notes", "open Calendar"],
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(len(page["routines"]), 1)
        self.assertEqual(page["routines"][0]["phrase"], "morning workspace")

        code, page = h.call("POST", "/api/dictate/routine", {"action": "delete", "phrase": "morning workspace"})
        self.assertEqual(code, 200)
        self.assertEqual(page["routines"], [])


class TestWatchers(unittest.TestCase):
    def test_parse_watch_commands(self):
        self.assertEqual(watchers.parse_watch_command("stop watching"), {"action": "clear"})
        self.assertEqual(watchers.parse_watch_command("list watchers"), {"action": "list"})
        add = watchers.parse_watch_command("tell me when the build finishes")
        self.assertEqual(add["action"], "add")
        self.assertIn("build finishes", add["condition"])
        app = watchers.parse_watch_command("watch Terminal for tests passed")
        self.assertEqual(app["target_app"], "Terminal")
        self.assertEqual(app["condition"], "tests passed")
        self.assertIsNone(watchers.parse_watch_command("open Calculator"))

    def test_keyword_and_progress_triggers_and_privacy_block(self):
        state = {"title": "CI", "text": "Build running"}
        seen: list[tuple[dict, str]] = []
        mgr = watchers.ScreenWatcherManager(
            probe_fn=lambda _rid, _app: (state["title"], state["text"]),
            on_trigger=lambda w, msg: seen.append((w, msg)),
            privacy_check_fn=lambda app, _title: "1password" in app.lower(),
            poll_interval=60.0,
        )
        self.addCleanup(mgr.stop)

        with self.assertRaises(ValueError):
            mgr.add(label="vault", root_id="w1", app_name="1Password", condition="change")

        mgr.add(
            label="CI build",
            root_id="w2",
            app_name="Terminal",
            condition="build finishes",
            baseline_title=state["title"],
            baseline_text=state["text"],
        )
        self.assertEqual(mgr.check_once(), [])
        state["text"] = "Build passed!"
        hits = mgr.check_once()
        self.assertEqual(len(hits), 1)
        self.assertEqual(len(seen), 1)
        self.assertIn("passed", hits[0][1].lower())
        self.assertEqual(mgr.snapshot(), [])


class TestNocaUndoAndRoutines(unittest.TestCase):
    def _make_mgr(self, tmp: str):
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
        mgr = noca.NocaManager(profile=prof, root=Path(tmp), routines_path=Path(tmp) / "routines.json")
        mgr._native_ctrl = None
        return mgr

    def test_undo_command_parsing_and_volume_inverse(self):
        self.assertEqual(noca.match_instant_command("undo that"), {"kind": "undo_last"})
        self.assertEqual(noca.match_instant_command("revert that"), {"kind": "undo_last"})
        with tempfile.TemporaryDirectory() as tmp:
            mgr = self._make_mgr(tmp)
            self.addCleanup(mgr.close)
            with mock.patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as run_mock:
                self.assertEqual(
                    mgr._execute_instant_command("t1", "volume up", {"kind": "volume", "op": "up"}),
                    "Volume up.",
                )
                self.assertTrue(mgr.snapshot()["can_undo"])
                undone = mgr._execute_instant_command("t2", "undo that", {"kind": "undo_last"})
                self.assertIn("Undid", undone)
                self.assertFalse(mgr.snapshot()["can_undo"])
                self.assertEqual(run_mock.call_count, 2)
                self.assertIn("- 10", run_mock.call_args.args[0][2])

    def test_empty_undo_falls_back_to_cmd_z(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = self._make_mgr(tmp)
            self.addCleanup(mgr.close)
            with mock.patch.object(mgr, "_send_focused_hotkey", return_value=True) as hk:
                self.assertEqual(mgr._execute_undo(), "Pressed undo.")
                hk.assert_called_once_with(["command", "z"])

    def test_watch_command_add_list_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = self._make_mgr(tmp)
            self.addCleanup(mgr.close)
            msg = mgr._handle_watch_command({"action": "add", "target_app": "Terminal", "condition": "tests pass"})
            self.assertIn("Watching Terminal", msg)
            self.assertIn("Terminal", mgr._handle_watch_command({"action": "list"}))
            self.assertIn("Cleared 1", mgr._handle_watch_command({"action": "clear"}))


if __name__ == "__main__":
    unittest.main()
