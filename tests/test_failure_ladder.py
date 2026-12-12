"""The failure ladder is one decision, shared by every surface (R3)."""

import unittest

from flow.failure import ladder


class TestTheFailureLadder(unittest.TestCase):
    def test_named_causes_have_the_decided_loudness_and_one_fix(self):
        cases = {
            "mic_silent": 1,
            "download_stalled": 1,
            "not_pasted": 2,
            "secure_input": 2,
            "cli_missing": 2,
            "permission_off": 3,
            "key_helper_exited": 3,
            "model_missing": 3,
            "core_crashed": 3,
        }
        for code, level in cases.items():
            with self.subTest(code=code):
                failure = ladder(code, pill_visible=True)
                self.assertEqual(failure["code"], code)
                self.assertEqual(failure["level"], level)
                self.assertTrue(failure["sentence"])
                self.assertLessEqual(len(failure["sentence"]), 75)
                self.assertEqual(set(failure["fix"]), {"label", "action"})
                self.assertTrue(all(failure["fix"].values()))

    def test_a_level_three_cause_becomes_a_notification_only_while_hidden(self):
        self.assertEqual(ladder("permission_off", pill_visible=False)["level"], 4)
        self.assertEqual(ladder("permission_off", pill_visible=True)["level"], 3)
        self.assertEqual(ladder("not_pasted", pill_visible=False)["level"], 2)

    def test_the_microphone_and_agent_use_the_hold_context_not_surface_rules(self):
        self.assertEqual(ladder("mic_gone", True, holding=True)["level"], 2)
        self.assertEqual(ladder("mic_gone", True, holding=False)["level"], 3)
        self.assertEqual(ladder("mic_gone", False, holding=False)["level"], 4)
        self.assertEqual(ladder("cli_missing", True, agent_used=True)["level"], 2)

    def test_a_missing_agent_never_turns_dictation_health_red(self):
        for visible in (False, True):
            for used in (False, True):
                with self.subTest(visible=visible, used=used):
                    self.assertLessEqual(
                        ladder("cli_missing", visible, agent_used=used)["level"], 2)

    def test_unknown_causes_are_refused_instead_of_leaking_raw_errors(self):
        with self.assertRaises(ValueError):
            ladder("traceback from a command line", True)


if __name__ == "__main__":
    unittest.main()
