"""Mac Dictate owns style choice without switching capture modes."""
import unittest
from types import SimpleNamespace
from unittest import mock

from flow import kinds, shortcuts
from flow.profile import Profile
from flow.session import CONVERSE, DICTATE, REFINE, Event
from test_converse import session
from test_home import Pumped
from test_ui_compact import pill


class DictateStyles(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch("sys.platform", "darwin"))
        self.enterContext(mock.patch("flow.windows_mac.front_surface", return_value=""))
        self.enterContext(mock.patch("flow.sounds.capture"))
        self.p = p = pill(mode=DICTATE, paste_target=42)
        p.session.flow_window = mock.Mock()
        p.session.profile = SimpleNamespace(dictate_apps={"mail": "email"}, dictate_default="clean")
        p.session.provider = "codex"
        p.session.target_app = "Mail"
        p.session.agent_busy = p.session.busy = False
        p.session.worker.results_waiting = False
        p.session.draft.text = ""
        p.session.draft.revision = 0
        p.session.talk_start.return_value = True
        p.session.talk_end.return_value = False

    def test_mac_pill_targets_and_menus(self):
        p = self.p
        p._split = True
        p._split_tooltip_visible = True
        p._shell_w = 192
        p._hovering = True
        p._open_capsule_menu = mock.Mock()
        p._open_library = mock.Mock()
        p._open_notes = mock.Mock()
        p._activate_capsule = mock.Mock()
        dx = p._group_inset()
        for x, action in [(dx + 12, DICTATE), (dx + 73, CONVERSE),
                          (dx + 103, CONVERSE + "-menu"), (dx + 133, "notes")]:
            event = SimpleNamespace(x=x, y=17, x_root=x, y_root=17)
            p._on_hover(event)
            self.assertEqual(p._hover_part, action)
            self.assertEqual(p._split_hit(event), action)
            if action == "notes":
                self.assertEqual(p._split_tooltip(), ("Open Notes",))
            p._on_press(event)
            p._on_release()
            if action.endswith("-menu"):
                p._open_capsule_menu.assert_called_once_with(action[:-5])
                p._open_capsule_menu.reset_mock()
            elif action == "notes":
                p._open_notes.assert_called_once_with()
                p._open_notes.reset_mock()
            elif action == CONVERSE:
                p._open_library.assert_called_once_with("conversation")
                p._open_library.reset_mock()
            else:
                p._activate_capsule.assert_called_once_with(action)
                p._activate_capsule.reset_mock()

    def test_real_mac_groups_offer_one_time_styles(self):
        p = self.p
        p._pill_menu = mock.Mock(side_effect=[mock.Mock(), mock.Mock()])
        p._open_home = mock.Mock()
        p._set_split = mock.Mock()
        p._add_answer_style_rows = p._add_perspective_rows = mock.Mock()
        p.no_activate = False
        p._shell_xy = (200, 300)
        p._capsule_y = 300
        p.work = (0, 0, 1440, 900)
        p._open_capsule_menu(CONVERSE)
        commands = {c.kwargs["label"]: c.kwargs.get("command")
                    for c in p._capsule_menu.add_command.call_args_list}
        self.assertNotIn("Desktop control…", commands)
        commands["Style for next dictation…"]()
        choices = {c.kwargs["label"]: c.kwargs.get("command")
                   for c in p._capsule_menu.add_command.call_args_list}
        choices["Verbatim"]()
        self.assertEqual(p._next_style, "verbatim")
        self.assertEqual(p.session.profile.dictate_default, "clean")

    def test_right_click_and_chevron_share_a_short_menu(self):
        p = self.p
        p._menu = mock.Mock()
        p._set_split = mock.Mock()
        p._pill_menu = mock.Mock(side_effect=lambda: mock.Mock())
        p._add_answer_style_rows = mock.Mock()
        p._add_perspective_rows = mock.Mock()
        p._capsule_menu_origin = mock.Mock(return_value=(100, 100))
        p.no_activate = False
        p._open_capsule_menu(CONVERSE)

        def commands(menu):
            return {c.kwargs["label"]: c.kwargs.get("command")
                    for c in menu.add_command.call_args_list}

        first = commands(p._capsule_menu)
        self.assertLessEqual(len(first), 9)
        self.assertIn("Paste last", first)
        self.assertIn("Transforms…", first)
        p._menu.reset_mock()
        p._on_menu(SimpleNamespace(x_root=100, y_root=100))
        p._menu.tk_popup.assert_called_once()
        self.assertEqual(list(first), list(commands(p._capsule_menu)))
        p._add_answer_style_rows.assert_not_called()
        first["Ask options"]()
        p._add_answer_style_rows.assert_called_once()
        p._add_perspective_rows.assert_called_once()
        p.hotkeys = SimpleNamespace(chosen={"open_notes": "Ctrl+1"})
        first["Pill options"]()
        p._capsule_menu.add_command.assert_any_call(
            label="Open notes", accelerator="Ctrl+1", command=p._open_notes)
        self.assertIn("Microphone", commands(p._capsule_menu))
        self.assertIn("Hide the pill", commands(p._capsule_menu))

    def capture(self):
        p = self.p
        p._talk_start()
        p.session.draft.text = "send the plan"
        p._talk_end(send=True)
        p._pump_send()

    def test_agent_result_lands_once_and_original_survives_failure(self):
        p = self.p
        p._deliver = mock.Mock()
        def started(**kwargs):
            p.session.agent_busy = True
            return ""
        p.session.send.side_effect = started
        self.capture()
        p.session.send.assert_called_once_with(writing_style="email")
        p._deliver.assert_not_called()
        self.assertEqual(p.session.mode, DICTATE)
        p.session.events.return_value = [Event("error", "refine failed (offline)")]
        p._pump_events()
        p._deliver.assert_called_once_with("send the plan", typed=True)

    def test_clean_override_is_consumed_by_external_dictation_only(self):
        p = self.p
        p._override_style("clean")
        p._click_return_mode = DICTATE
        p._begin_dictation_style()
        p._click_return_mode = None
        p.session.send.return_value = "send the plan"
        p._deliver = mock.Mock()
        self.capture()
        p.session.send.assert_called_once_with()
        p._begin_dictation_style()
        self.assertEqual(p.session.dictate_style, "email")
        self.assertEqual(p.session.profile.dictate_apps, {"mail": "email"})

    def test_changed_target_keeps_original_without_agent_or_insertion(self):
        p = self.p
        p._deliver = mock.Mock()
        p._talk_start()
        p.paste_target = 99
        p.session.draft.text = "private words"
        p.session.send.return_value = "private words"
        p._talk_end(send=True)
        p._pump_send()
        p.session.send.assert_called_once_with()
        p._deliver.assert_not_called()
        self.assertEqual(p.session.delivered.call_args.args[0], "private words")

    def test_tap_events_keep_the_override_through_the_stop_gesture(self):
        p = self.p
        p._override_style("message")
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["talk", "talk-end", "toggle"]
        p._drain_hotkeys()
        p.session.draft.text = "one thought"
        p.session.draft.revision = 1
        p._drain_hotkeys()
        p._pump_send()
        p.session.send.assert_called_once_with(writing_style="message")
        self.assertEqual(p._next_style, "")

    def test_handsfree_waits_for_stop(self):
        from flow.session import State
        p = self.p
        p._toggle()
        p.session.draft.text = "one thought"
        p.session.draft.revision = 1
        p.session.state = State.DRAFT
        p._pump_handsfree()
        p.session.send.assert_not_called()
        p._toggle()
        p._pump_send()
        p.session.send.assert_called_once_with(writing_style="email")

    def test_legacy_agent_preferences_never_enable_automatic_sending(self):
        h = Pumped(self)
        h.profile.refine_kind = "prompt"
        h.profile.kinds = {"mail": "email"}
        h.profile.save()
        self.assertEqual(kinds.dictate_style(Profile(h.profile.path), "Mail"), "clean")
        bindings = shortcuts.mac_bindings({})
        self.assertNotIn("mode", bindings)
        self.assertNotIn("rewrite", bindings)
        self.assertEqual(bindings["style:tx:palette"], shortcuts.DEFAULT_BINDINGS["rewrite"])
        self.assertNotIn("style:tx:palette", shortcuts.mac_bindings({"tx:palette": ""}))
        self.assertEqual(h.call("POST", "/api/settings/writing", {"default": "message"})[0], 200)
        self.assertEqual(h.call("POST", "/api/settings/apps", {"exe": "Mail", "kind": "verbatim"})[0], 200)
        saved = Profile(h.profile.path)
        self.assertEqual(kinds.dictate_style(saved, "Mail"), "verbatim")
        self.assertEqual(kinds.dictate_style(saved, "Slack"), "message")
        self.assertEqual(saved.kinds, {"mail": "email"})

    def test_undo_palette_shortcut_preserves_disabled_or_default(self):
        h = Pumped(self)
        for saved in ({"tx:palette": ""}, {}):
            with self.subTest(saved=saved):
                h.profile.style_shortcuts = saved.copy()
                status, page = h.call("POST", "/api/settings/recorder",
                                      {"action": "style:tx:palette", "shortcut": "alt+shift+7"})
                self.assertEqual(status, 200)
                self.assertTrue(page["recorder"]["accepted"])
                status, _ = h.call("POST", "/api/settings/recorder", {"undo": page["recorder"]["undo"]})
                self.assertEqual(status, 200)
                self.assertEqual(Profile(h.profile.path).style_shortcuts, saved)

    def test_session_rewrites_in_dictate_and_tracks_original(self):
        s = session()
        self.addCleanup(s.close)
        s.draft.set("send the plan")
        with mock.patch("flow.session.refine", return_value=("Please send the plan.", "fake")) as run:
            self.assertEqual(s.send(writing_style="email"), "")
            s.wait_idle(timeout=5)
            s.pump_results()
        self.assertEqual(s.mode, DICTATE)
        self.assertEqual(run.call_args.kwargs["kind"], "email")
        self.assertEqual(s._refined["heard"], "send the plan")
        self.assertEqual([e.text for e in s.events() if e.kind == "reply"], ["Please send the plan."])
