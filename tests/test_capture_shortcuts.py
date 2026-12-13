"""One capture gesture borrows its mode only until the final decode settles."""
import time
import unittest
from unittest import mock

from flow.session import CONVERSE, DICTATE, REFINE, State, Event
from flow.ui_compact import PTT_PASTE_WAIT_SEC
from test_ui_compact import pill


class CaptureShortcuts(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch("flow.sounds.capture"))
        self.p = p = pill(State.IDLE, mode=DICTATE, armed=False)
        p.session.toggle_mode.side_effect = lambda to=None: setattr(p.session, "mode", to)
        p.hotkeys = mock.Mock()
        p.session.talk_end.return_value = False

    def press(self, *events):
        self.p.hotkeys.drain.return_value = events
        self.p._drain_hotkeys()

    def released(self):
        self.assertFalse(self.p._press_talking)
        self.assertFalse(self.p._click_utterance)
        self.assertFalse(self.p._ask_pending)
        self.assertIsNone(self.p._click_return_mode)
        self.assertEqual(self.p.session.mode, DICTATE)

    def test_repeated_silent_stop_then_switch(self):
        for key in ("refine_once", "refine_once", "ask_once", "refine_once"):
            self.press(key, key)
            self.released()
        self.assertEqual(self.p.session.talk_start.call_count, 4)
        self.p.session.send.assert_not_called()

    def test_pending_decode_is_neither_stopped_twice_nor_sent_if_empty(self):
        p = self.p
        p.session.busy = p.session.talk_end.return_value = True
        self.press("refine_once", "refine_once", "refine_once")
        p.session.talk_end.assert_called_once()
        p._pump_send()
        self.assertTrue(p._ask_pending)
        p.session.busy = False
        p._pump_send()
        self.released()
        p.session.send.assert_not_called()

    def test_final_in_flight_when_gate_already_closed_is_sent_once(self):
        p = self.p
        self.press("refine_once")
        p.session.busy = True
        self.press("refine_once")
        self.assertTrue(p._ask_pending)
        p.session.draft.text = "finish this"
        p.session.state = State.DRAFT
        p.session.busy = False
        p._pump_click_utterance()
        p._pump_send()
        p.session.talk_end.assert_called_once()
        p.session.send.assert_called_once()
        self.released()

    def test_cancel_or_timeout_during_decode_releases_mode(self):
        for cancel in (True, False):
            p = self.p
            p.session.busy = p.session.talk_end.return_value = True
            self.press("refine_once", "refine_once")
            if cancel:
                self.press("cancel")
            else:
                p._send_since = time.perf_counter() - PTT_PASTE_WAIT_SEC - 1
                p._pump_send()
            self.released()
            p.session.send.assert_not_called()

    def test_chords_and_other_capture_cannot_take_over_a_live_recording(self):
        p = self.p
        self.press("refine_once", "talk", "talk-end", "toggle", "ask", "ask-end",
                   "ask-toggle", "ask_once")
        self.assertFalse(p._handsfree)
        p.session.talk_start.assert_called_once()
        p.session.talk_end.assert_not_called()
        self.assertEqual(p.session.mode, REFINE)
        self.press("refine_once")
        self.released()
        self.press("talk", "talk-end", "toggle")
        self.assertTrue(p._handsfree)
        self.assertEqual(p.session.mode, DICTATE)
        self.press("refine_once")
        self.assertFalse(p._click_utterance)

    def test_rejected_final_never_sends_an_earlier_draft(self):
        p = self.p
        p.session.draft.text = "older words"
        p.session.talk_end.return_value = True
        self.press("refine_once", "refine_once")
        p._pump_send()
        self.released()
        p.session.send.assert_not_called()

    def test_closing_the_panel_while_waiting_never_strands_the_next_capture(self):
        p = self.p
        p.session.talk_end.return_value = True
        self.press("refine_once", "refine_once")
        p._close_panel()
        p._pump_click_utterance()
        p._pump_send()
        self.released()
        self.press("ask_once")
        self.assertEqual(p.session.mode, CONVERSE)

    def test_tray_toggle_cannot_start_handsfree_inside_refine(self):
        self.press("refine_once")
        self.p._toggle()
        self.assertFalse(self.p._handsfree)
        self.assertTrue(self.p._press_talking)
        self.press("refine_once")
        self.released()

    def test_dead_mic_does_not_leave_a_one_shot_armed(self):
        self.press("ask_once")
        self.p.session.events.return_value = [Event("disarm", "gone")]
        self.p._pump_events()
        self.released()


class WindowClearance(unittest.TestCase):
    def test_ask_leaves_pill_and_refine_controls_reachable(self):
        from test_ui_compact import panel_pill
        p = panel_pill(x=477, y=633, mode=REFINE)
        p.work = (0, 35, 1147, 691)
        p._reserve_flow_window((647, 47, 1107, 679))
        self.assertLessEqual(p._shell_xy[0] + p._shell_w, 635)
        p._open_panel()
        self.assertLessEqual(p._shell_xy[0] + p._shell_w, 635)
        p._close_panel()
        p._reserve_flow_window(None)
        self.assertEqual(p._shell_xy[0], 477)

    def test_minimised_window_leaves_pill_in_place(self):
        from test_ui_compact import panel_pill
        p = panel_pill(x=477, y=633)
        p._reserve_flow_window((647, 47, 1107, 91))
        self.assertEqual(p._shell_xy[0], 477)
