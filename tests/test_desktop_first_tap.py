import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

import numpy as np

from test_ui_compact import panel_pill
from flow.session import DICTATE


class FirstTap(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("flow.ui_compact.sys.platform", "darwin"))
        p = self.p = panel_pill(mode=DICTATE, armed=False)
        p.session.flow_window = Mock()
        p._open_notes = self.notes = Mock()
        p._hovering = True
        p._hover_part = "notes"
        p.after_idle = Mock(side_effect=lambda f: setattr(self, "idle", f))
        dx = p._group_inset()
        self.event = SimpleNamespace(x=p.dev(p._row_x() + dx + 133), y=p.dev(p._capsule_off + 17), x_root=268, y_root=417)

    def test_missing_tk_click_dispatches_once_after_release(self):
        self.p._track_pill_tap(False, (268, 417), "notes")
        self.p._track_pill_tap(True, (268, 417), "notes")
        self.notes.assert_not_called()
        self.p._track_pill_tap(False, (268, 417), "notes")
        self.idle()
        self.notes.assert_called_once()

    def test_normal_tk_click_wins_even_when_queued(self):
        p = self.p
        for down in (False, True, False):
            p._track_pill_tap(down, (268, 417), "notes")
        p._on_press(self.event)
        p._on_release(self.event)
        self.idle()
        self.notes.assert_called_once()

    def test_drag_or_entering_held_never_dispatches(self):
        for down, pos in [(True, (268, 417)), (False, (268, 417)), (True, (268, 417)),
                          (True, (280, 417)), (False, (268, 417))]:
            self.p._track_pill_tap(down, pos, "notes")
        self.p.after_idle.assert_not_called()


    def test_lost_click_uses_the_same_action_as_a_tk_release(self):
        p = self.p
        p._activate_capsule = Mock()
        p._toggle_pin = Mock()
        p._open_capsule_menu = Mock()
        p._handsfree_off = Mock()
        for hit in (DICTATE, "pin", "converse-menu", "recording"):
            p._handsfree = hit == "recording"
            p._hover_part = hit
            for down in (False, True, False):
                p._track_pill_tap(down, (120, 417), hit)
            self.idle()
            self.idle()
        p._activate_capsule.assert_called_once_with(DICTATE)
        p._toggle_pin.assert_called_once_with()
        p._open_capsule_menu.assert_called_once_with("converse")
        p._handsfree_off.assert_called_once_with()

    def test_crossing_control_boundary_or_window_cover_cancels_tap(self):
        for state, hit in [(False, "pin"), (True, "pin"), (False, DICTATE),
                           (True, DICTATE), (None, ""), (False, DICTATE)]:
            self.p._track_pill_tap(state, (129, 417), hit)
        self.p.after_idle.assert_not_called()

    def test_lost_hold_is_not_replayed_as_a_tap(self):
        with patch("flow.ui_compact.time.perf_counter", return_value=1):
            for down in (False, True):
                self.p._track_pill_tap(down, (120, 417), DICTATE)
        with patch("flow.ui_compact.time.perf_counter", return_value=3):
            self.p._track_pill_tap(False, (120, 417), DICTATE)
        self.p.after_idle.assert_not_called()


class LeadingNoise(unittest.TestCase):
    def test_keep_first_word_and_all_audio_after_it(self):
        from flow.speech_edges import speech_start
        self.assertEqual(speech_start([0.01]*30 + [.9]*5), 24)
        self.assertEqual(speech_start([.25, .8, .9, .9]), 0)
        self.assertEqual(speech_start([.01]*40), 0)
        self.assertEqual(speech_start([.01]*18 + [.5] + [.01]*20 + [.9]*5), 33)

    def test_rounds_back_to_a_full_mic_block(self):
        from flow.speech_edges import trim_leading_noise
        samples = np.arange(32000, dtype=np.float32)
        with patch("flow.speech_edges._scores", return_value=[.01] * 35 + [.97] * 4):
            self.assertEqual(trim_leading_noise(samples)[0], 14 * 1024)

    def test_missing_detector_does_not_drop_dictation(self):
        from flow.speech_edges import trim_leading_noise
        samples = np.ones(32000, dtype=np.float32)
        with patch("flow.speech_edges._model", side_effect=OSError):
            self.assertIs(trim_leading_noise(samples), samples)

    def test_only_final_dictation_is_trimmed_and_original_is_preserved(self):
        from threading import Event
        from flow.session import DecodeWorker, Utterance

        original = np.ones(32000, dtype=np.float32)
        done = Event()
        seen = []

        def capture(audio, **kwargs):
            seen.append(audio)
            if len(seen) == 2:
                done.set()
            return "words"

        worker = DecodeWorker(SimpleNamespace(text=capture))
        self.addCleanup(worker.close)
        with patch("flow.speech_edges._scores", return_value=[0.] * 28 + [.95] * 6):
            for i in range(2):
                worker.submit_final(original, Utterance(i, original, 0, dictation=i == 0))
            self.assertTrue(done.wait(3))
        self.assertEqual(len(seen[0]), len(original) - 22 * 512)
        self.assertIs(seen[1], original)
