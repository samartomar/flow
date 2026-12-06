"""Words wait as a draft in apps that ask for one (decisions.md 2026-12-04, "Companions").

An app named "draft" in `Profile.landing` holds what you say instead of pasting it: the
draft shows on the card, holds add to it or change it, Refine rewrites it in place, and
Send (the card, the send key, or "boom") puts it in the window it was meant for. An app
not named pastes at once, as Flow always has.
"""

import unittest
from unittest import mock

import flow.ui_compact as uc
from flow.session import CONVERSE, DICTATE, REFINE, State
from test_ui_compact import panel_pill

TERMINAL = "WindowsTerminal.exe"


def pill(mode=DICTATE, holds=True, draft="fix the hotkey test", target=0xBEEF):
    p = panel_pill(mode=mode, panel_flows=False)
    p.lite = False
    p.session.target_app = TERMINAL
    p.session.profile = mock.Mock(landing={TERMINAL.lower(): "draft"} if holds else {})
    p.session.busy = False
    p.session.state = State.IDLE
    p.session.draft = mock.Mock(text=draft)
    p.session.send.return_value = draft
    p.paste_target = target
    p.on_send = mock.Mock(return_value="")
    p._deliver = mock.Mock()
    p._open_panel = mock.Mock(side_effect=lambda: setattr(p, "_panel_open", True))
    p._close_panel = mock.Mock(side_effect=lambda: setattr(p, "_panel_open", False))
    return p


def release(p, paste=True):
    if paste:
        p._send_pending = True
    else:
        p._ask_pending = True
    p._pump_send()


class TestHolding(unittest.TestCase):
    def test_a_type_release_holds_the_words_instead_of_pasting_them(self):
        p = pill()
        release(p)
        p._deliver.assert_not_called()
        p.session.send.assert_not_called()
        self.assertEqual(p._panel_mode, uc.DRAFTING)
        self.assertEqual(p._panel_heard, "fix the hotkey test")
        self.assertEqual(p._drafting, 0xBEEF)
        p._open_panel.assert_called_once()

    def test_an_app_not_named_pastes_at_once_as_before(self):
        p = pill(holds=False)
        p._send = mock.Mock()
        release(p)
        p._send.assert_called_once()
        self.assertIsNone(p._drafting)

    def test_lite_never_holds(self):
        p = pill()
        p.lite = True
        p._send = mock.Mock()
        release(p)
        p._send.assert_called_once()

    def test_ask_is_not_held(self):
        p = pill(mode=CONVERSE)
        p._ask = mock.Mock()
        release(p, paste=False)
        p._ask.assert_called_once()

    def test_the_card_follows_the_draft_as_it_changes(self):
        p = pill()
        release(p)
        p.session.events.return_value = [mock.Mock(kind="draft", text="fix the chord test")]
        p._pump_events()
        self.assertEqual(p._panel_heard, "fix the chord test")


class TestWithThePanelFlowOn(unittest.TestCase):
    """Found driving the real app: the owner's profile has the panel flow on, and the
    first version held drafts only without it - so it never held anything there."""

    def test_type_still_holds_a_draft(self):
        p = pill()
        p.panel_flows = True
        release(p)
        p._deliver.assert_not_called()
        self.assertEqual(p._panel_mode, uc.DRAFTING)

    def test_refines_own_panel_is_left_as_it_was(self):
        p = pill(mode=REFINE)
        p.panel_flows = True
        p._ask = mock.Mock()
        release(p, paste=False)
        p._ask.assert_called_once()
        self.assertIsNone(p._drafting)

    def test_the_menu_carries_the_switch_wherever_the_tap_is_busy(self):
        p = pill()
        p.panel_flows = True
        menu = mock.Mock()
        with mock.patch.object(uc.tk, "BooleanVar", return_value=mock.Mock()):
            p._add_landing_row(menu)
        label = menu.add_checkbutton.call_args.kwargs["label"]
        self.assertEqual(label, "Hold a draft for windowsterminal")


class TestRefineRewritesTheDraft(unittest.TestCase):
    def test_a_refine_release_rewrites_and_the_result_comes_back_into_the_draft(self):
        p = pill(mode=REFINE)
        release(p, paste=False)
        p.session.send.assert_called_once_with()
        self.assertEqual(p._landing, (0xBEEF, "fix the hotkey test"))
        p.session.events.return_value = [mock.Mock(kind="reply", text="Task: Fix the hotkey test.")]
        p._pump_events()
        p.session.draft.set.assert_called_once_with("Task: Fix the hotkey test.")
        p._deliver.assert_not_called()
        self.assertEqual(p._panel_mode, uc.DRAFTING)

    def test_a_failed_rewrite_leaves_the_draft_as_it_was(self):
        p = pill(mode=REFINE)
        release(p, paste=False)
        p._land("", failed="claude timed out after 20s")
        p.session.draft.set.assert_called_once_with("fix the hotkey test")
        p._deliver.assert_not_called()

    def test_an_instruction_already_rewriting_the_draft_is_left_to_finish(self):
        p = pill(mode=REFINE)
        p.session.state = State.REFINING
        release(p, paste=False)
        p.session.send.assert_not_called()
        self.assertEqual(p._panel_mode, uc.DRAFTING)


class TestSending(unittest.TestCase):
    def test_the_cards_send_puts_the_draft_where_it_was_meant_to_go(self):
        p = pill()
        release(p)
        p._panel_send()
        p.session.send.assert_called_once_with(dictate=True)
        p._deliver.assert_called_once_with("fix the hotkey test", submit=False)
        self.assertIsNone(p._drafting)

    def test_the_send_key_and_boom_send_it_too_and_enter_boom_presses_enter(self):
        p = pill(mode=REFINE)
        release(p, paste=False)
        p._landing = None
        p._send(submit=True)
        p._deliver.assert_called_once_with("fix the hotkey test", submit=True)

    def test_a_draft_for_a_window_you_left_is_kept_not_pasted_elsewhere(self):
        p = pill()
        release(p)
        p.paste_target = 0xCAFE
        p._handed_over = mock.Mock()
        p._panel_send()
        p._deliver.assert_not_called()
        p._handed_over.assert_called_once()
        self.assertIn("Paste last", p._notice_text)


class TestItIsRemembered(unittest.TestCase):
    def test_the_choice_survives_a_restart_and_nonsense_is_dropped(self):
        import json
        import tempfile
        from pathlib import Path
        from flow.profile import Profile

        path = Path(tempfile.mkdtemp(prefix="flow-landing-")) / "profile.json"
        p = Profile(path)
        self.assertEqual(p.landing, {}, "nothing named: every app pastes at once")
        p.landing["windowsterminal.exe"] = "draft"
        p.save()
        self.assertEqual(Profile(path).landing, {"windowsterminal.exe": "draft"})
        data = json.loads(path.read_text(encoding="utf-8"))
        data["landing"] = {"Outlook.EXE": "paste", "x.exe": "sometimes", "y.exe": 3}
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(Profile(path).landing, {"outlook.exe": "paste"})


if __name__ == "__main__":
    unittest.main()
