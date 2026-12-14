"""The compact pill draws ladder output, never a second set of failure rules."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flow.ui_compact as uc  # noqa: E402
from flow.failure import ladder  # noqa: E402
from flow.session import State  # noqa: E402
from test_ui_compact import pill  # noqa: E402


def texts(p):
    return [item[1] for item in p.canvas.texts]


class TestSnapshotFailuresOnThePill(unittest.TestCase):
    def test_a_self_clearing_failure_is_the_ladder_sentence_on_the_strip(self):
        p = pill(State.IDLE)
        p.session.failures = [{"code": "mic_silent", "holding": True}]
        p._sync_failures()
        p._draw()
        expected = ladder("mic_silent", True, holding=True)
        self.assertEqual(p._notice_text, expected["sentence"])
        self.assertIn(expected["sentence"], texts(p))
        self.assertLessEqual(len(p._notice_text), 75)
        self.assertEqual(p._snapshot["failures"], [expected])

    def test_a_hold_failure_is_a_card_with_the_ladders_one_fix(self):
        p = pill(State.IDLE, panel_flows=False)
        p._outside_click_now = mock.Mock(return_value=False)
        p.session.failures = [{"code": "not_pasted"}]
        p._sync_failures()
        p._draw()
        expected = ladder("not_pasted", True)
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_mode, uc.FAILURE)
        self.assertIn("This app blocked typing. Your words are on the clipboard.",
                      " ".join(texts(p)).replace("\n", " "))
        self.assertIn(expected["fix"]["label"], texts(p))
        self.assertNotIn("Send", texts(p))

    def test_the_card_action_uses_the_existing_surface_command(self):
        p = pill(State.IDLE, panel_flows=False)
        p._paste_last = mock.Mock()
        p.session.failures = [{"code": "not_pasted"}]
        p._sync_failures()
        p._panel_send()
        p._paste_last.assert_called_once_with()
        self.assertFalse(p._panel_open)

    def test_no_failures_leaves_the_resting_pill_alone(self):
        p = pill(State.IDLE)
        p.session.failures = []
        p._sync_failures()
        p._draw()
        self.assertFalse(p._panel_open)
        self.assertFalse(p._notice)
        self.assertEqual(p._draw_key()[0], "")


if __name__ == "__main__":
    unittest.main()
