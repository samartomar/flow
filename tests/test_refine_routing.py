"""Mac Refine and Ask use the shared window, never a second results panel."""
from types import SimpleNamespace
import unittest
from unittest import mock

from flow.session import CONVERSE, DICTATE, REFINE, Event
from test_ask_stream import session
from test_ui_compact import pill


@mock.patch("flow.ui_compact.sys.platform", "darwin")
class WindowRouting(unittest.TestCase):
    def setUp(self):
        self.p = p = pill(mode=REFINE, panel_flows=True, paste_target=10)
        p.session.flow_window = self.window = mock.Mock()
        self.window.refine_focused_note.return_value = False
        p.session.target_app = "Mail"
        p.session.profile = SimpleNamespace(kinds={}, refine_fallback="notes")
        p.session.draft.text = "Meet tomorrow"
        p.session.take_note_draft.return_value = p.session.draft.text
        p._open_panel = mock.Mock()
        p._deliver = mock.Mock()

    def test_unconfigured_opens_note_without_agent_or_paste(self):
        self.p._ask()
        self.p.session.send.assert_not_called()
        self.window.open_refine_note.assert_called_once_with("Meet tomorrow")
        self.p._open_panel.assert_not_called()
        self.p._deliver.assert_not_called()

    def test_pending_refine_holds_target_across_capture_and_release_paths(self):
        p = self.p
        p.session.profile.refine_fallback = "direct"
        p._ask()
        original = (10, "Meet tomorrow")
        self.assertEqual(p._landing, original)
        p.session.draft.text = "other"
        p.paste_target = 12
        for mode in (REFINE, CONVERSE):
            p.session.mode = mode
            p._toggle_capture(mode)
            p._talk_start()
            p._ask()
            self.assertEqual(p._landing, original)
        p.session.talk_start.assert_not_called()
        p.session.send.assert_called_once_with()
        self.window.open.assert_not_called()
        p.session.events.return_value = [Event("reply", "Refined first")]
        p.paste_target = 10
        p._pump_events()
        self.assertIsNone(p._landing)
        p._toggle_capture(CONVERSE)
        p.session.start.assert_called_once()

    def test_refusal_leaves_no_landing_or_clipboard_request(self):
        p = self.p
        p.session.agent_busy = False
        p.session.profile.refine_fallback = "clipboard"
        p._route_refine(self.window)
        self.assertIsNone(p._landing)
        self.assertFalse(p._refine_clipboard)

    def test_growing_a_piece_without_a_rewrite_unblocks_next_capture(self):
        p = self.p
        p._landing = (10, "first")
        p.session.agent_busy = False
        p.session.events.return_value = [Event("note", "nothing to change")]
        p._pump_events()
        self.assertIsNone(p._landing)
        p._toggle_capture(REFINE)
        p.session.start.assert_called_once()

    def test_inflight_agent_rejects_new_capture_and_release(self):
        p = self.p
        p.session.agent_busy = True
        p.session.profile.refine_fallback = "direct"
        p._toggle_capture(REFINE)
        p._route_refine(self.window)
        p._ask()
        p.session.talk_start.assert_not_called()
        p.session.send.assert_not_called()
        self.assertIsNone(p._landing)

    def test_note_dictation_needs_no_agent(self):
        self.p.session.provider = ""
        self.p._toggle_capture(REFINE)
        self.p.session.start.assert_called_once()
        self.window.begin_capture.assert_called_once_with("notes")
        self.p.session.send.assert_not_called()

    def test_focus_changed_before_release_never_delivers_to_the_new_target(self):
        p = self.p
        p.paste_target = 999
        p.session.target_app = "TextEdit"
        with mock.patch("flow.sounds.capture"):
            p._talk_start()
        p.paste_target = 10
        p.session.target_app = "Mail"
        p.session.profile.kinds = {"mail": "email"}
        p._ask()
        self.window.open_refine_note.assert_called_once_with(
            "Meet tomorrow", target=999, target_app="TextEdit")
        p.session.send.assert_not_called()

    def test_held_draft_goes_to_notes_even_with_known_style(self):
        p = self.p
        p._holds_here = mock.Mock(return_value=True)
        p.session.profile.kinds = {"mail": "email"}
        p._ask_pending = True
        p._pump_send()
        self.window.open_refine_note.assert_called_once_with("Meet tomorrow")
        p._open_panel.assert_not_called()

    def test_failed_rewrite_lands_original_with_a_notice(self):
        p = self.p
        p.session.profile.refine_fallback = "direct"
        p._ask()
        p.session.events.return_value = [Event("error", "refine failed (timeout)")]
        p._pump_events()
        p._deliver.assert_called_once_with("Meet tomorrow", typed=True)
        self.assertIn("Rewrite failed", p._notice_text)
        p._open_panel.assert_not_called()

    def test_insert_restores_the_captured_target_before_probing_it(self):
        p = self.p
        p.on_send = mock.Mock(return_value="")
        p.lite = False
        calls = []
        p.landing_probe = lambda target: calls.append(("probe", target))
        with mock.patch("flow.windows_mac.restore_panel_target",
                        side_effect=lambda target: calls.append(("restore", target))):
            p.deliver_to("edited", 10)
        self.assertEqual(calls, [("restore", 10), ("probe", 10)])
        p.on_send.assert_called_once_with("edited", 10)

    def test_insert_refusal_stays_a_strip(self):
        p = self.p
        p.on_send = mock.Mock(return_value="")
        p.landing_probe = lambda _: False
        with mock.patch("flow.windows_mac.restore_panel_target"), \
                mock.patch("flow.ui_compact._copy_to_clipboard"):
            self.assertIn("not pasted", p.deliver_to("edited", 10))
        p._show_failure_details({"code": "not_pasted", "level": 2, "sentence": "Blocked"})
        p.on_send.assert_not_called()
        p._open_panel.assert_not_called()

    def test_pinned_insert_checks_guard_only_after_switch(self):
        p = self.p
        p.pinned = 10
        p.lite = False
        p.on_send = mock.Mock(return_value="")
        calls = []
        p.landing_probe = lambda target: calls.append(("probe", target))
        fg = {"hwnd": 11}
        def activate(target):
            calls.append(("activate", target))
            fg["hwnd"] = target
            return True
        with mock.patch("flow.windows_mac.front_surface", return_value="core"), \
                mock.patch("flow.ui_compact.foreground_hwnd", side_effect=lambda: fg["hwnd"]), \
                mock.patch("flow.ui_compact.owned_by_flow", return_value=True), \
                mock.patch("flow.ui_compact.window_alive", return_value=True), \
                mock.patch("flow.ui_compact.bring_forward", side_effect=activate):
            p.deliver_to("edited", 10)
        self.assertEqual(calls, [("activate", 10), ("probe", 10)])
        p.on_send.assert_called_once_with("edited", 10)

    def test_focused_note_does_not_open_style_chooser(self):
        self.p._toggle_capture(REFINE)
        self.window.refine_focused_note.assert_not_called()
        self.p.session.start.assert_called_once()
        self.p.session.talk_start.assert_not_called()

    def test_configured_overrides_fallback_even_after_mode_restore(self):
        p = self.p
        p.session.profile.kinds = {"mail": "email"}
        p.session.profile.refine_fallback = "clipboard"
        p._ask()
        p.session.send.assert_called_once_with()
        p.session.mode = DICTATE
        p.session.events.return_value = [Event("reply", "Dear team")]
        p._pump_events()
        p._deliver.assert_called_once_with("Dear team", typed=True)
        p._open_panel.assert_not_called()

    def test_direct_delivers_even_if_already_well_written(self):
        p = self.p
        p.session.profile.refine_fallback = "direct"
        p._ask()
        p.session.events.return_value = [Event("reply", "Meet tomorrow")]
        p._pump_events()
        p._deliver.assert_called_once_with("Meet tomorrow", typed=True)
        p._open_panel.assert_not_called()

    def test_clipboard_does_not_paste_or_reopen_panel(self):
        p = self.p
        p.session.profile.refine_fallback = "clipboard"
        p._ask()
        p.session.events.return_value = [Event("reply", "Hello team")]
        with mock.patch("flow.ui_compact._copy_to_clipboard", return_value="") as copy:
            p._pump_events()
            copy.assert_called_once_with(p, "Hello team")
        p._open_panel.assert_not_called()
        p._deliver.assert_not_called()

    def test_refine_while_recording_and_unrelated_replies_never_raise_panel(self):
        p = self.p
        with mock.patch("flow.sounds.capture"):
            p._talk_start()
        p.session.events.return_value = [Event("reply_partial", "Hi"), Event("reply", "Hi team")]
        p._pump_events()
        p._open_panel.assert_not_called()


class PreviewRouting(unittest.TestCase):
    def test_note_does_not_enter_the_next_ask_context(self):
        s = session()
        s.draft.set("private note")
        self.assertEqual(s.take_note_draft(), "private note")
        self.assertEqual(s.thread.tail(), [])
        self.assertEqual(s.draft.text, "")

    def test_live_small_talk_finishes_in_the_conversation(self):
        s = session()
        s.flow_window = mock.Mock(visible=False)
        s.live = voice = mock.Mock()
        s._live_event(voice, "heard", "Hi")
        s._live_event(voice, "saying", "Hel")
        s._live_event(voice, "said", "Hello")
        s.flow_window.open.assert_called_with("conversation")
        self.assertEqual([(e.kind, e.text) for e in s.events()],
                         [("window_partial", "Hel"), ("answer", "Hello")])
        self.assertEqual([e["text"] for e in s.exchanges], ["Hi", "Hello"])
        s._live_retelling = True
        s._live_event(voice, "said", "Reworded result")
        self.assertEqual(s.exchanges[-1]["text"], "Hello")

    def test_callback_consumes_reply_without_routing_to_pill(self):
        s = session()
        done = mock.Mock()
        s._refine_reply = True
        s._refine_op = 1
        s._writing_complete = done
        s._refine_result = (1, 0, ("Hello", "local"), ())
        self.assertFalse(s.refine_writing("Other", complete=mock.Mock()))
        s._pump_refine()
        done.assert_called_once_with("Hello", "")
        self.assertNotIn("reply", [e.kind for e in s.events()])
        self.assertIsNone(s._refined)
