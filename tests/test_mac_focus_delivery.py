"""Mac dictation should never replace Flow Home with the last external app."""
from unittest import TestCase, mock

from flow import ui_compact as uc, windows_mac as wm
from flow.flow_window import FlowWindow
from flow.flow_window_tk import TkFlowWindow
from test_history import session, KEEP, OFF
from test_ui_compact import pill


class FocusDelivery(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(uc.sys, "platform", "darwin"))
        self.enterContext(mock.patch.dict(wm.os.environ, {"FLOW_APP": "1"}))
        self.front = self.enterContext(mock.patch.object(wm, "_front_pid", return_value=wm.os.getppid()))
        self.copy = self.enterContext(mock.patch.object(uc, "_copy_to_clipboard"))
        self.send = mock.Mock(return_value="")
        self.probe = mock.Mock(return_value=None)
        self.p = pill(on_send=self.send, paste_target=88, landing_probe=self.probe, lite=False)

    def test_home_keeps_words_without_stealing_focus_or_replacing_clipboard(self):
        for choice in (KEEP, OFF):
            self.p.session, history = session(self, choice)
            self.p.session.target_app = "ChatGPT"
            self.p._deliver("next phrase", typed=True)
            self.assertEqual(self.p.session.last_handed, "next phrase")
            self.assertIn("Paste last", self.p._notice_text)
            self.assertEqual("History" in self.p._notice_text, choice == KEEP)
            if choice == KEEP:
                entry, = history.entries()
                self.assertEqual((entry["app"], entry["how"]), ("Flow", "kept"))
            else:
                self.assertFalse(history.entries())
        self.send.assert_not_called()
        self.probe.assert_not_called()
        self.copy.assert_not_called()

    def test_while_handsfree_home_message_survives_and_stop_remains_available(self):
        self.p.session, _ = session(self)
        self.p._handsfree = True
        self.p._deliver("sentence", typed=True)
        self.p._pump_listening()
        self.assertEqual(self.p._notice_text, "In History")
        self.assertEqual(self.p._notice_action, "stop_handsfree")
        self.p._quicken = mock.Mock()
        self.p._run_notice_action()
        self.assertIn("Paste last", self.p._notice_text)
        self.assertFalse(self.p._notice_action)

    def test_next_external_phrase_goes_to_the_editor(self):
        self.front.return_value = 444
        self.p._deliver("external", typed=True)
        self.send.assert_called_once_with("external", 88)
        self.probe.assert_called_once_with(88)

    def test_an_external_draft_preference_does_not_intercept_local_dictation(self):
        self.p.session.target_app = "ChatGPT"
        self.p.session.profile.landing = {"chatgpt": "draft"}
        self.assertFalse(self.p._holds_here())
        self.front.return_value = wm.os.getpid()
        self.p.session.flow_window = mock.Mock(visible=True)
        self.assertFalse(self.p._holds_here())
        self.p.pinned = 88
        self.assertTrue(self.p._holds_here())
        self.p.pinned = 0
        self.front.return_value = 999999
        self.assertTrue(self.p._holds_here())

    def test_activated_note_gets_the_phrase_directly(self):
        self.front.return_value = wm.os.getpid()
        view = mock.Mock()
        view.insert_dictation.return_value = True
        self.p.session.flow_window = mock.Mock(view=view, visible=True)
        self.p._deliver("in the note", typed=True)
        self.send.assert_not_called()
        view.insert_dictation.assert_called_once_with("in the note")

    def test_pin_checks_target_after_switch_and_hands_home_back(self):
        self.p.pinned = 88
        with mock.patch.object(uc, "window_alive", return_value=True), \
                mock.patch.object(uc, "owned_by_flow", return_value=True), \
                mock.patch.object(uc, "foreground_hwnd", side_effect=[12, 88]), \
                mock.patch.object(uc, "bring_forward", return_value=True) as activate, \
                mock.patch.object(uc.time, "sleep"):
            self.probe.side_effect = lambda _: self.assertEqual(activate.call_args, mock.call(88))
            self.p._deliver("in the pin", typed=True)
            self.assertEqual(activate.call_args_list, [mock.call(88), mock.call(12)])
            self.send.assert_called_once_with("in the pin", 88)

    def test_activating_a_note_focuses_the_rebuilt_widget_that_was_clicked(self):
        view = TkFlowWindow.__new__(TkFlowWindow)
        view.window = mock.Mock(activated=False, capture_mode=None)
        view.window.activate.side_effect = view.activate
        view.tk, view._entry, view._editor = mock.Mock(), mock.Mock(), mock.Mock()
        view._focus_after = None
        entry, editor = mock.Mock(), mock.Mock()

        def redraw():
            view._entry, view._editor = entry, editor

        view.refresh = redraw
        with mock.patch("flow.flow_window_tk.mac_allow_activation"):
            view._clicked(mock.Mock(widget=view._entry))
        view.tk.after.assert_called_once_with(20, view._take_focus, entry)

    def test_pill_events_do_not_destroy_the_active_note_editor(self):
        window = FlowWindow.__new__(FlowWindow)
        window.session = mock.Mock()
        window.session.events.return_value = [
            mock.Mock(kind=kind, text="phrase") for kind in ("state", "draft", "partial", "disarm")
        ]
        window._dictating_note = ""
        window._dictation_stopping = False
        window._refresh = mock.Mock()
        window.pump_events()
        window._refresh.assert_not_called()

    def test_rejected_pin_stays_unpasted_and_returns_to_home(self):
        self.p.pinned = 88
        self.probe.return_value = False
        with mock.patch.object(uc, "window_alive", return_value=True), \
                mock.patch.object(uc, "owned_by_flow", return_value=True), \
                mock.patch.object(uc, "foreground_hwnd", side_effect=[12, 88]), \
                mock.patch.object(uc, "bring_forward", return_value=True) as activate, \
                mock.patch.object(uc.time, "sleep"):
            self.p._deliver("in the pin", typed=True)
            self.assertEqual(activate.call_args_list, [mock.call(88), mock.call(12)])
            self.copy.assert_called_once_with(self.p, "in the pin")
            self.send.assert_not_called()

    def test_editor_requires_actual_focus_and_saves_the_full_buffer(self):
        view = TkFlowWindow.__new__(TkFlowWindow)
        view.tk, view._editor, view._entry = mock.Mock(), mock.Mock(), None
        view._editor.cget.return_value = "normal"
        view._editor.tag_ranges.return_value = ()
        view._editor.get.return_value = " "
        view._save_after = "pending edit"
        view.window = mock.Mock()
        view.note_markdown = mock.Mock(return_value="typed text")
        view.tk.focus_get.return_value = None
        self.assertFalse(view.insert_dictation("text"))
        view.tk.focus_get.return_value = view._editor
        self.assertTrue(view.insert_dictation("text"))
        view._editor.insert.assert_called_once_with("insert", "text")
        view.tk.after_cancel.assert_called_once_with("pending edit")
        view.window.dictate_note.assert_called_once_with("typed text")
        view.window.type_note.assert_not_called()
