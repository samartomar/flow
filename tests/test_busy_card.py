"""An Ask waiting for a busy session, on the card (decisions.md 2026-12-04, "Companions").

The question waits for the session on its own; the card says so and offers the other
two answers - Side chat where Send sits, Copy anyway beside Copy.
"""

import unittest
from unittest import mock

import flow.ui_compact as uc
from flow.session import CONVERSE, State
from flow.sessions import Open
from test_ui_compact import panel_pill

BUSY = Open("claude", "term-busy", "C:/p", True, "interactive", "the release", 1.0)


def card_pill():
    p = panel_pill(mode=CONVERSE, panel_flows=False)
    p.session.state = State.ASKING
    p.session.waiting_on = None
    p.session._last_question = "why does the fallback key not register"
    p._open_panel = mock.Mock(side_effect=lambda: setattr(p, "_panel_open", True))
    return p


def busy(p, target=BUSY):
    p.session.waiting_on = target
    text = f"{target.agent}\t{target.name}" if target is not None else ""
    p.session.events.return_value = [mock.Mock(kind="busy", text=text)]
    p._pump_events()


class TestTheCardSaysSo(unittest.TestCase):
    def test_it_comes_up_with_the_question_and_who_it_is_waiting_for(self):
        p = card_pill()
        busy(p)
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_heard, "why does the fallback key not register")
        self.assertIn('Your claude session "the release" is working in the terminal',
                      p._panel_result)
        spec = p._spec()
        self.assertTrue(spec["send"] and spec["decline"])
        self.assertFalse(spec["insert"] or spec["continue"])
        self.assertFalse(p._can_edit(), "nothing to edit in a question being asked")
        self.assertEqual((p._send_label(), p._decline_label()),
                         (uc.SIDE_LABEL, uc.COPY_LABEL))

    def test_when_the_wait_ends_the_card_is_an_ask_again(self):
        p = card_pill()
        busy(p)
        busy(p, None)
        self.assertEqual(p._panel_result, "")
        self.assertEqual(p._send_label(), "Send")
        self.assertTrue(p._spec()["continue"])


class TestTheChoices(unittest.TestCase):
    def test_side_chat_is_the_send_slot(self):
        p = card_pill()
        busy(p)
        p._panel_send()
        p.session.choose_busy.assert_called_once_with("side")

    def test_copy_anyway_is_beside_copy(self):
        p = card_pill()
        busy(p)
        layout = p._panel_layout()
        x1, y1, x2, y2 = p._card_action_rects(layout.footer_y)["busy_copy"]
        p._panel_click(mock.Mock(x=p.dev((x1 + x2) // 2), y=p.dev((y1 + y2) // 2)))
        p.session.choose_busy.assert_called_once_with("copy")

    def test_an_ordinary_answer_card_has_neither(self):
        p = card_pill()
        p._panel_mode, p._panel_open = CONVERSE, True
        self.assertFalse(p._spec().get("decline"))
        self.assertEqual(p._send_label(), "Send")


if __name__ == "__main__":
    unittest.main()
