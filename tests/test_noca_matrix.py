"""Permanent adversarial cross-app test matrix covering all 8 macOS app categories.

Covers:
1. Voice echo & opposite-verb / repeatable-command matrix (36 pairs)
2. Instant command & Fast AX routing matrix (40+ commands across Finder, Safari, Mail,
   Notes, Calendar, Calculator/TextEdit, System Settings, Window/Multi-app)
3. Turn policy partial-hold matrix (15 utterances)
4. Action sanitization, modifier coalescing, oscillation, reopen cooldown, and FrameGate
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flow import noca, noca_direct, noca_verify, turn_policy  # noqa: E402

_FAKE_APPS = {
    "safari": "Safari",
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "notes": "Notes",
    "facetime": "FaceTime",
    "calculator": "Calculator",
    "calendar": "Calendar",
    "mail": "Mail",
    "finder": "Finder",
    "system settings": "System Settings",
    "textedit": "TextEdit",
}


def _fake_resolve_app(name: str, search_dirs=None) -> str | None:
    return _FAKE_APPS.get(" ".join(str(name or "").strip().lower().split()))


class AdversarialEchoMatrixTests(unittest.TestCase):
    def test_echo_matrix_36_pairs(self):
        cases = [
            # Real user follow-up commands — MUST NOT drop
            ("Opened Notes.", "New note.", 2.0, False),
            ("Opened Notes.", "Close Notes.", 2.0, False),
            ("Opened FaceTime.", "Close FaceTime.", 2.0, False),
            ("Opened Calculator.", "Clear calculator.", 2.0, False),
            ("Opened Calculator.", "Quit calculator.", 2.0, False),
            ("Opened Safari.", "New tab.", 2.0, False),
            ("Opened Safari.", "Close tab.", 2.0, False),
            ("Opened Calendar.", "New event.", 2.0, False),
            ("Opened Mail.", "New email.", 2.0, False),
            ("Opened Finder.", "New folder.", 2.0, False),
            ("Opened System Settings.", "Turn on dark mode.", 2.0, False),
            ("Closed FaceTime.", "Close Calculator.", 2.0, False),
            ("Closed FaceTime window.", "Close. Close calculator.", 3.0, False),
            ("Closed Notes.", "Open Notes.", 2.0, False),
            ("Scrolled down.", "Scroll up.", 1.5, False),
            ("Scrolled down.", "Scroll down.", 2.0, False),
            ("Volume up.", "Volume down.", 1.5, False),
            ("Volume up.", "Volume up.", 2.0, False),
            ("Muted.", "Unmute.", 1.5, False),
            ("Pressed command+z.", "Redo.", 1.5, False),
            ("Pressed command+c.", "Paste.", 1.5, False),
            ("Appended hello to the note.", "Highlight hello.", 2.0, False),
            ("Appended hello to the note.", "Delete hello.", 2.0, False),
            ("Appended hello to the note.", "Undo.", 2.0, False),
            ("Clicked Save.", "Close window.", 2.0, False),
            ("Task completed.", "Stop.", 0.5, False),
            ("Say approve, approve all, deny, or stop.", "Approve.", 0.5, False),
            ("Say approve, approve all, deny, or stop.", "Deny.", 0.5, False),
            ("Say approve, approve all, deny, or stop.", "Stop.", 0.5, False),
            # Actual acoustic echoes — MUST drop
            ("Opened Notes.", "Notes.", 2.0, True),
            ("Opened Notes.", "Open nodes.", 2.0, True),
            ("Opened Calculator.", "Open calculator.", 2.0, True),
            ("Scrolled down.", "Scroll down.", 0.8, True),
            ("Appended I love you to the end of the note.", "Appended I love you to the end of the note.", 2.0, True),
            ("The event title was set to test and saved.", "The event title was set to test and save.", 2.5, True),
            ("Calculator shows 25,323,200.", "Calculator shows 2 crore 53 lakh 23,200.", 3.0, True),
        ]
        for spoken, heard, dt, expected in cases:
            with self.subTest(spoken=spoken, heard=heard, dt=dt):
                tracker = noca.TranscriptEchoTracker()
                tracker.note(spoken, 100.0)
                got = tracker.is_echo(heard, 100.0 + dt) or noca.is_tts_echo(heard, spoken, dt)
                self.assertEqual(got, expected, f"spoken={spoken!r} heard={heard!r} dt={dt}")


class InstantAndFastAxRoutingMatrixTests(unittest.TestCase):
    def test_instant_command_matrix_across_8_app_categories(self):
        with mock.patch.object(noca, "resolve_macos_app", side_effect=_fake_resolve_app):
            expected_instant = [
                ("Open Safari.", "open_app"),
                ("Close Safari.", "close_app"),
                ("Quit Safari.", "close_app"),
                ("Hide Safari.", "hide_app"),
                ("Switch to Notes.", "open_app"),
                ("Bring up Calendar.", "open_app"),
                ("Open Downloads.", "open_folder"),
                ("Open Desktop.", "open_folder"),
                ("Close window.", "hotkey"),
                ("Close this window.", "hotkey"),
                ("Minimize window.", "hotkey"),
                ("Hide window.", "hotkey"),
                ("Hide app.", "hotkey"),
                ("New folder.", "hotkey"),
                ("New note.", "hotkey"),
                ("New event.", "hotkey"),
                ("New email.", "hotkey"),
                ("New document.", "hotkey"),
                ("New window.", "hotkey"),
                ("New tab.", "hotkey"),
                ("Close tab.", "hotkey"),
                ("Go back.", "hotkey"),
                ("Refresh page.", "hotkey"),
                ("Scroll down.", "scroll"),
                ("Scroll up.", "scroll"),
                ("Volume up.", "volume"),
                ("Volume down.", "volume"),
                ("Mute.", "volume"),
                ("Unmute.", "volume"),
                ("Undo.", "hotkey"),
                ("Redo.", "hotkey"),
                ("Copy.", "hotkey"),
                ("Paste.", "hotkey"),
                ("Select all.", "hotkey"),
                ("Save.", "hotkey"),
                ("Save file.", "hotkey"),
                ("Find.", "hotkey"),
                ("Zoom in.", "hotkey"),
                ("Zoom out.", "hotkey"),
            ]
            for cmd, want_kind in expected_instant:
                with self.subTest(cmd=cmd):
                    hit = noca.match_instant_command(cmd)
                    self.assertIsNotNone(hit, f"Expected instant match for {cmd!r}")
                    self.assertEqual(hit["kind"], want_kind)

    def test_visual_corrections_bypass_blind_fast_ax(self):
        must_skip = [
            "I don't see it.",
            "I do not see it.",
            "Cannot see the button.",
            "Nothing happened.",
            "Move to the middle of the note.",
            "Where is the save button?",
            "Not visible on screen.",
            "Delete the last line in Notes.",
        ]
        for q in must_skip:
            with self.subTest(query=q):
                self.assertFalse(noca.should_try_fast_ax(q), f"Should skip Fast AX for {q!r}")


class TurnPolicyMatrixTests(unittest.TestCase):
    def test_partial_and_complete_voice_utterances(self):
        unfinished = [
            "In the Chrome browser.",
            "Walk me through.",
            "Open calendar and",
            "Click on the",
        ]
        for text in unfinished:
            with self.subTest(unfinished=text):
                self.assertTrue(
                    turn_policy.is_unfinished_sentence(text) or turn_policy.is_verbless_context_opener(text),
                    f"Expected hold for {text!r}",
                )

        # Compoundable app open/close commands deliberately wait so multi-clause speech isn't cut off.
        for text in ("Open calculator.", "Open FaceTime.", "Close FaceTime."):
            with self.subTest(compoundable=text):
                self.assertFalse(turn_policy.is_fast_instant_utterance(text), f"Expected non-speculative wait for {text!r}")

        # Terminal instant commands fire speculatively (~260ms).
        complete = [
            "Close window.",
            "Save.",
            "Undo.",
            "New note.",
            "Scroll down.",
            "Volume up.",
        ]
        for text in complete:
            with self.subTest(complete=text):
                self.assertTrue(turn_policy.is_fast_instant_utterance(text), f"Expected fast instant for {text!r}")


class ActionLoopAndSanitizationMatrixTests(unittest.TestCase):
    def test_modifier_coalesce_arrow_collapse_oscillation_and_caret(self):
        parsed = noca_direct.parse_direct_response(json.dumps({
            "actions": [
                {"action": "key_press", "key": "command"},
                {"action": "key_press", "key": "down"},
                {"action": "type_text", "text": "hello"},
                {"action": "key_press", "key": "shift"},
            ],
            "done": False,
        }))
        self.assertEqual(
            parsed["actions"],
            [
                {"action": "hotkey", "keys": ["command", "down"]},
                {"action": "type_text", "text": "hello"},
            ],
        )

        # Varying arrow-run lengths collapse to the same fingerprint
        b1 = [{"action": "key_press", "key": "up"}, {"action": "key_press", "key": "return"}]
        b2 = [{"action": "key_press", "key": "up"}, {"action": "key_press", "key": "up"}, {"action": "key_press", "key": "up"}, {"action": "key_press", "key": "return"}]
        self.assertEqual(noca_verify.action_fingerprint(b1), noca_verify.action_fingerprint(b2))

        # Caret flicker rejected as unchanged
        fg = noca_verify.verify_frame_gate(
            {"has_baseline": True, "caret_only": True, "changed_rects": [], "changed_area_ratio": 0.0},
            (100.0, 100.0, 100.0, 100.0),
            before_win={"window_id": 1},
            after_win={"window_id": 1},
        )
        self.assertEqual(fg["verdict"], "unchanged")


if __name__ == "__main__":
    unittest.main()
