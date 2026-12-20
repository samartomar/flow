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

    def test_snapshot_and_landing_and_takeback_guards(self):
        from types import SimpleNamespace
        from flow import landing, snapshot, takeback

        for bad in (["not_pasted"], {"code": "not_pasted"}, 123, "unknown"):
            self.assertEqual(landing.check(lambda _t, v=bad: v), "")

        self.assertIsNone(takeback.backspaces("a\u200db"))
        self.assertIsNone(takeback.backspaces("a\ufe0f"))

        sess = SimpleNamespace(
            asr=None, mic=None, capturing=True, talking=False,
            failures=[{"code": "unknown_garbage"}, {"code": "mic_silent"}],
            draft=SimpleNamespace(text=""),
            failure_history=[{"code": "old", "at": 1.0}],
            _snapshot_failure_codes={"mic_gone", "mic_silent"},
        )
        snap = snapshot.build_snapshot(sess)
        self.assertEqual(snap["health"], "needs_you")
        self.assertEqual([f["code"] for f in snap["failures"]], ["mic_silent", "mic_gone"])
        # No new failure codes appeared -> failure_history not mutated.
        self.assertEqual(sess.failure_history, [{"code": "old", "at": 1.0}])


if __name__ == "__main__":
    unittest.main()
