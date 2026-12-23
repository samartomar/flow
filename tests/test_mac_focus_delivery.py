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

    def test_gap_beside_capsule_never_switches_dictation_to_draft(self):
        p = self.p
        p._split = True
        p.panel_flows = False
        p.hotkeys = mock.Mock(hook=None)
        p.hotkeys.chord.describe.return_value = "ctrl+cmd"
        p.session.flow_window = object()
        p.session.target_app = "ChatGPT"
        p.session.profile = mock.Mock(landing={})
        self.front.return_value = 444
        gap = mock.Mock(x=p.dev(p._row_x() + p._group_inset() + 53), y=p.dev(p._capsule_off + 16))
        for pin in (0, 88):
            with self.subTest(pin=pin):
                p.pinned = pin
                p.session.profile.landing.clear()
                p._on_press(gap)
                p._on_release(gap)
                self.assertEqual(p.session.profile.landing, {})
                p.session.profile.save.assert_not_called()
                p.session.draft.text = p.session.send.return_value = "next phrase"
                p._send_pending = True
                with mock.patch.object(uc, "window_alive", return_value=True), \
                        mock.patch.object(uc, "foreground_hwnd", return_value=88):
                    p._pump_send()
                self.send.assert_called_once_with("next phrase", 88)
                self.send.reset_mock()
        p._toggle_landing()
        self.assertEqual(p.session.profile.landing, {"chatgpt": "draft"})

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

    def test_unpin_to_new_home_ask_appends_only_while_that_draft_has_focus(self):
        from flow.home.editor import editor_action
        from flow.flow_notes import NoteStore
        self.p.session, history = session(self)
        s = self.p.session
        window = s.flow_window = FlowWindow(s, NoteStore(history.path.parent / "notes"))
        window.in_home = True
        view = window.view = mock.Mock()
        view.capture_input.return_value = "Already typed"
        view.set_capture_input.side_effect = lambda text: setattr(view.capture_input, "return_value", text)
        window.open("conversations")
        self.p.pinned = 88
        self.p._unpin()
        self.p._landing_run = object()
        window.new_library_item()
        focus = dict(action="read", id=window.current.id, mode="ask", capture="", focused=True)
        editor_action(window, focus)
        self.p._deliver("continue", typed=True)
        self.p._deliver("here", typed=True)
        self.assertEqual(view.capture_input(), "Already typed continue here")
        editor_action(window, dict(focus, focused=False))
        self.p._deliver("elsewhere", typed=True)
        window.new_library_item()
        editor_action(window, focus)
        self.p._deliver("other chat", typed=True)
        self.assertEqual(view.capture_input(), "Already typed continue here")
        self.assertFalse(s.exchanges)
        self.send.assert_not_called()
        self.assertIn("other chat", history.entries()[0]["text"])

    def test_home_note_dictation_at_caret_only_while_focused(self):
        from flow.home.editor import editor_action
        from flow.flow_notes import NoteStore, YOU_SAID
        s, history = session(self)
        self.p.session = s
        w = s.flow_window = FlowWindow(s, NoteStore(history.path.parent / "notes"))
        w.view = mock.Mock()
        w.in_home = True
        w.open("notes")
        w.new_note()
        def focus(start, end, focused=True):
            return editor_action(w, dict(action="read", mode="notes", id=w.current.id,
                                         focused=focused, selection=[start, end],
                                         version=w.current_note.versions[-1].id))
        focus(0, 0)
        self.p._deliver("blue folder", typed=True)
        self.assertEqual(w.current_note.text, "blue folder")
        self.assertEqual(w.current_note.versions[-1].label, YOU_SAID)
        w.type_note("📘 blue folder")
        focus(3, 7)
        self.p._deliver("green", typed=True)
        self.assertEqual(w.current_note.text, "📘 green folder")
        self.assertEqual(editor_action(w, {"action":"read"})["caret"], 8)
        focus(8, 8, False)
        self.p._deliver("search", typed=True)
        self.assertEqual(w.current_note.text, "📘 green folder")
        focus(8, 8)
        w.new_note()
        self.p._deliver("stale", typed=True)
        self.assertEqual(w.current_note.text, "")
        self.send.assert_not_called()

    def test_activated_note_gets_the_phrase_directly(self):
        self.front.return_value = wm.os.getpid()
        view = mock.Mock()
        view.insert_dictation.return_value = True
        self.p.session.flow_window = mock.Mock(view=view, visible=True)
        self.p._deliver("in the note", typed=True)
        self.send.assert_not_called()
        view.insert_dictation.assert_called_once_with("in the note")

    def test_pin_closing_before_final_never_redirects_words_to_the_next_app(self):
        self.front.return_value = 444
        for state in ("_press_talking", "_handsfree", "_send_pending"):
            with self.subTest(state=state):
                p = self.p
                p.session, history = session(self)
                p.pinned = p.paste_target = 88
                p.pinned_name = "ChatGPT"
                setattr(p, state, True)
                with mock.patch.object(uc, "window_alive", return_value=False), \
                        mock.patch.object(uc, "foreground_hwnd", return_value=99), \
                        mock.patch.object(uc, "owned_by_flow", return_value=False), \
                        mock.patch.object(uc, "classify", return_value=mock.Mock(process="Mail")):
                    p._track_target()
                self.assertFalse(p.pinned)
                self.assertEqual(p.paste_target, 99)
                p._deliver("private sentence", typed=True)
                self.send.assert_not_called()
                self.copy.assert_not_called()
                self.assertEqual(p.session.last_handed, "private sentence")
                self.assertEqual(history.entries()[0]["how"], "kept")
                if state == "_handsfree":
                    self.assertEqual(p._notice_action, "stop_handsfree")
                setattr(p, state, False)

    def test_lost_pin_keeps_every_unlanded_phrase_until_recovered(self):
        p = self.p
        p.session, history = session(self, OFF)
        p.pinned = p.paste_target = 88
        p._handsfree = True
        p._handsfree_run = object()
        p._unpin(closed=True)

        def phrase(text):
            p.session.draft.set(text)
            p._land_handsfree()

        phrase("First part.")
        phrase("After a pause.")
        self.assertEqual(p.session.last_handed, "First part. After a pause.")
        self.assertFalse(history.entries())
        self.send.assert_not_called()
        self.copy.assert_not_called()
        p.paste_target = 99
        with mock.patch.object(uc, "modifiers_held", return_value=False):
            p._paste_last(restore=False)
            p._pump_paste_last()
        self.send.assert_called_once_with("First part. After a pause.", 99)
        phrase("After recovery.")
        self.assertEqual(p.session.last_handed, "After recovery.")
        p._handsfree_run = object()
        phrase("Next run.")
        self.assertEqual(p.session.last_handed, "Next run.")

    def test_kept_phrases_never_replay_already_delivered_words(self):
        s, history = session(self, KEEP)
        run = object()
        s.delivered("Already there.", handsfree_run=run)
        s.delivered("Kept one.", handsfree_run=run, local="kept")
        s.delivered("Kept two.", handsfree_run=run, local="kept")
        self.assertEqual(s.last_handed, "Kept one. Kept two.")
        entry, = history.entries()
        self.assertEqual(entry["text"], "Already there. Kept one. Kept two.")
        s.delivered("Inserted.", handsfree_run=run, local="inserted")
        self.assertEqual(s.last_handed, "Inserted.")
        s.delivered("New unlanded.", handsfree_run=run, local="kept")
        self.assertEqual(s.last_handed, "New unlanded.")

    def test_pin_closing_at_handover_preserves_first_phrase_in_the_run(self):
        p = self.p
        p.session, history = session(self, KEEP)
        p.pinned = p.paste_target = 88
        p._handsfree = True
        p._handsfree_run = object()
        with mock.patch.object(uc, "window_alive", return_value=False):
            for phrase in ("Before the pause.", "After it."):
                p.session.draft.set(phrase)
                p._land_handsfree()
        self.send.assert_not_called()
        self.assertEqual(p.session.last_handed, "Before the pause. After it.")
        entry, = history.entries()
        self.assertEqual(entry["text"], p.session.last_handed)

    def test_pin_checks_target_after_switch_and_hands_home_back(self):
        self.p.pinned = 88
        with mock.patch.object(uc, "window_alive", return_value=True), \
                mock.patch.object(uc, "owned_by_flow", return_value=True), \
                mock.patch.object(uc, "foreground_hwnd", side_effect=[12, 88, 88]), \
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
                mock.patch.object(uc, "foreground_hwnd", side_effect=[12, 88, 88]), \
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
        view._editor.search.return_value = ""  # No task markers in the typed buffer.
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
