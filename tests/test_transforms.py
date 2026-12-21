"""One-time transforms are isolated from standing preferences and delivery."""

import time
import unittest
from unittest.mock import Mock, patch

from flow.profile import Profile
from flow.transforms import TransformRequest, catalog
from test_home import Pumped


class Transforms(unittest.TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.p = self.h.profile
        self.p.answer_style = "concise"
        self.p.perspective = "business"
        self.p.refine_kind = "email"
        self.rows = self.h.call("GET", "/api/transforms")[1]["items"]

    def post(self, action, **values):
        return self.h.call("POST", "/api/transforms/" + action, values)

    def test_mac_palette_never_falls_back_to_an_entire_external_field(self):
        from flow import transforms
        home = self.h.home
        with patch("flow.transforms.sys") as platform, patch(
            "flow.windows_mac.selected_text", return_value=None
        ) as read, patch.object(home, "open") as opened:
            platform.platform = "darwin"
            transforms.request(home, transforms.PALETTE)
            read.assert_called_once_with()
            opened.assert_called_once_with("transforms")
            status, source = self.post("source", id=home.transform_request.token)
            self.assertEqual(status, 200)
            self.assertEqual(source["text"], "")
            self.assertEqual(self.post("replace", id=source["id"], text="New text")[0], 400)

    def test_preserve_selection_boundaries_and_reject_invalid_agent_output(self):
        with patch("flow.refine.refine", return_value=("New words", "")) as agent:
            self.assertEqual(self.post("preview", **self.rows[0], text="\tOld words \n"),
                             (200, {"text": "\tNew words \n"}))
            agent.return_value = ("Truncated\x00value", "")
            self.assertEqual(self.post("preview", **self.rows[0], text="Before")[0], 400)

    def test_custom_shortcut_round_trip_and_delete(self):
        self.assertEqual(len(self.rows), 6)
        status, page = self.post("save", key="", name="Summary", instructions="Summarize.",
                                 rules=["short"], shortcut="alt+shift+7")
        self.assertEqual(status, 200, page)
        key = page["items"][-1]["key"]
        saved = Profile(self.p.path)
        self.assertEqual(catalog(saved)[key]["rules"], ["short"])
        self.assertIn(key, saved.style_shortcuts)
        self.assertEqual(self.post("save", key="tx:palette", shortcut="alt+shift+7")[0], 400)
        self.assertEqual(self.post("save", key=key, delete=True)[0], 200)
        saved = Profile(self.p.path)
        self.assertNotIn(key, saved.style_shortcuts)
        self.assertNotIn(key, saved.transforms)
        self.assertEqual((saved.answer_style, saved.perspective, saved.refine_kind),
                         ("concise", "business", "email"))

    def test_shortcut_rewrites_in_place_without_opening_home(self):
        from flow.ui_compact import CompactPill
        import queue
        pill = CompactPill.__new__(CompactPill)
        pill._ask_hold = pill._click_utterance = False
        pill.session = self.h.session
        pill.session.capturing = False
        pill.session.home = self.h.home
        pill.hotkeys = Mock()
        pill._say = Mock()
        callbacks = queue.Queue()
        pill.after = lambda ms, callback: callbacks.put(callback) if ms < 1000 else None
        selection = Mock(text="An original draft.")
        with patch("flow.ui_compact.sys") as platform, patch(
            "flow.transform_panel.selected_text", return_value=selection
        ), patch("flow.transform_panel.foreground_hwnd", return_value=10) as owner, patch(
            "flow.refine.refine", return_value=("Rewritten.", "")
        ) as agent, patch.object(self.h.home, "open") as opened:
            platform.platform = "darwin"
            for key in ("tx:polish", "tx:prompt", "tx:concise"):
                pill.hotkeys.drain.return_value = ["style:" + key] * 2
                pill._drain_hotkeys()
                while pill.transform_job:
                    time.sleep(.005)
                    callbacks.get(timeout=1)()
                selection.replace.assert_called_once_with("Rewritten.")
                selection.replace.reset_mock()
                self.assertEqual(pill._say.call_args.kwargs["action_label"], "See changes")
            self.assertEqual(agent.call_count, 3)
            for failure in ("focus", "cancel", "unchanged", "error"):
                owner.return_value = 10
                if failure == "unchanged":
                    agent.return_value = (selection.text, "")
                if failure == "error":
                    agent.return_value = (None, "Timed out")
                pill._drain_hotkeys()
                if failure == "focus":
                    owner.return_value = 11
                if failure == "cancel":
                    pill._cancel()
                while not callbacks.empty():
                    time.sleep(.005)
                    callbacks.get(timeout=1)()
                selection.replace.assert_not_called()
            opened.assert_not_called()

    def test_mac_comparison_key_opens_last_change_without_requesting_another_rewrite(self):
        from flow import transform_panel
        from flow.transforms import VIEW_CHANGES
        with patch("flow.home.services.settings.sys") as platform:
            platform.platform = "darwin"
            status, page = self.h.call("POST", "/api/settings/recorder", {
                "action": "style:" + VIEW_CHANGES, "shortcut": "alt+shift+o",
            })
            self.assertEqual(status, 200, page)
            self.assertIn(VIEW_CHANGES, page["transform_names"])
            self.assertIn(VIEW_CHANGES, Profile(self.p.path).style_shortcuts)
        pill = Mock(transform_job=None, transform_change=(Mock(applied=True),))
        with patch.object(transform_panel, "show_changes") as show, patch.object(
            transform_panel, "selected_text"
        ) as capture:
            transform_panel.run_shortcut(pill, self.h.home, VIEW_CHANGES)
            show.assert_called_once_with(pill)
            capture.assert_not_called()

    def test_preview_only_and_limits(self):
        with patch("flow.refine.refine", return_value=("Revised", "")) as agent:
            self.assertEqual(self.post("preview", **self.rows[2], text="My draft"),
                             (200, {"text": "Revised"}))
            self.assertIn("Remove wordiness", agent.call_args.kwargs["instructions"])
            self.assertEqual(self.post("preview", **self.rows[2], text="a " * 3001)[0], 400)
            agent.assert_called_once()
        self.assertEqual(self.p.refine_kind, "email")
        self.assertEqual(self.p.transforms, {})

    def test_external_selection_expires_and_is_single_use(self):
        selection = Mock(text="original")
        self.h.home.transform_request = TransformRequest("first", "tx:prompt", selection, time.monotonic()-130)
        self.assertEqual(self.post("replace", id="first", text="change")[0], 400)
        self.h.home.transform_request = TransformRequest("second", "tx:prompt", selection, time.monotonic())
        self.assertEqual(self.post("replace", id="first", text="change")[0], 400)
        selection.replace.assert_not_called()
        self.assertEqual(self.post("replace", id="second", text="change")[0], 200)
        self.assertEqual(self.post("replace", id="second", text="change")[0], 400)
        selection.replace.assert_called_once_with("change")

    def test_reject_malformed_choices(self):
        for update in ({"rules": ["bad"]}, {"name": " "}, {"key": "email"}, {"delete": True}):
            self.assertEqual(self.post("save", **{**self.rows[0], **update})[0], 400)
        self.assertEqual(self.p.transforms, {})

    def test_catalog_filters_malformed_profile_transforms_and_cancel_uses_stored_api(self):
        from types import SimpleNamespace
        from flow import transform_panel
        bad_profile = SimpleNamespace(transforms={
            "bad-key": {"name": "Evil", "instructions": "x", "rules": []},
            "tx:custom-1": {"name": "Good", "instructions": "Do it", "rules": ["short"]},
            "tx:custom-bad": {"name": "BadRule", "instructions": "Do it", "rules": ["nope"]},
        })
        cat = catalog(bad_profile)
        self.assertIn("tx:custom-1", cat)
        self.assertNotIn("bad-key", cat)
        self.assertNotIn("tx:custom-bad", cat)

        api = Mock()
        root = SimpleNamespace(transform_job="j1", transform_api=api, transform_home=SimpleNamespace(api=api),
                               hotkeys=Mock(), _say=Mock())
        self.assertTrue(transform_panel.cancel(root))
        api.cancel_transform.assert_called_once_with({"id": "j1"})

    def test_unapplied_transform_copy_routes_through_ui_copy_to_clipboard(self):
        from types import SimpleNamespace
        from flow import transform_panel

        change = transform_panel.Change({"name": "Polish"}, "orig", "orig", "rewritten", False)
        root = SimpleNamespace(
            transform_change=(None, None, None, change),
            _say=Mock(),
        )
        with patch.object(transform_panel, "_copy_to_clipboard", return_value="") as copy:
            transform_panel.show_changes(root)
        copy.assert_called_once_with(root, "rewritten")
        root._say.assert_called_once_with("Copied")
