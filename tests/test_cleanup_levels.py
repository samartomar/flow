"""Local cleanup changes dictation only. Routing and drop gates always run first."""

from types import SimpleNamespace
from unittest import TestCase, mock

import numpy as np

from flow import clean
from flow.asr import Drop
from flow.history import History, KEEP
from flow.lexicon import Lexicon
from flow.parakeet import ParakeetTranscriber
from flow.profile import Profile
from flow.session import Session, Utterance, CONVERSE, REFINE, DICTATE
from test_home import Pumped
from test_session import FakeMic

RAW = "Um, we need to leave early in order to catch the train."
LIGHT = "We need to leave early in order to catch the train."
MEDIUM = "We need to leave early to catch the train."


class CleanupLevels(TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.model = mock.Mock()
        self.enterContext(mock.patch("flow.parakeet.model_present", return_value=True))
        self.enterContext(mock.patch("flow.parakeet.load_model", return_value=self.model))
        asr = ParakeetTranscriber("v2-int8", lexicon=Lexicon(self.h.folder / "lexicon.txt"))
        self.s = Session(asr=asr, mic=FakeMic(), profile=self.h.profile)
        self.addCleanup(self.s.close)

    def set_level(self, level):
        return self.h.call("POST", "/api/dictate/cleanup", {"level": level})

    def decode(self, raw=RAW, index=1):
        decoder = self.s.asr
        self.model.recognize.return_value = SimpleNamespace(text=raw, logprobs=[-0.1])
        text = decoder.text(np.zeros(16), final=True)
        record = Utterance(index, np.zeros(16), 0)
        decode = decoder.take_decode()
        self.assertIsNone(decoder.take_decode())
        with mock.patch.object(self.s.worker, "results", return_value=[
            ("final", text, .1, None, record, decode),
        ]):
            self.s._pump_decodes()

    def test_preview_is_local_bounded_and_matches_actual_dictation(self):
        expected = {"none": RAW, "light": LIGHT, "medium": MEDIUM}
        self.assertEqual(self.h.call("GET", "/api/refine")[1]["cleanup_examples"], expected)
        self.assertEqual(self.h.call("GET", "/api/dictate")[1]["cleanup_level"], "light")
        preview = "/api/dictate/cleanup/preview"
        self.assertEqual(self.h.call("POST", preview, {"text": RAW}), (200, {"cleanup_examples": expected}))
        for text in ([], None, "a" * 1001):
            self.assertEqual(self.h.call("POST", preview, {"text": text})[0], 400)
        self.assertFalse(self.h.profile.path.exists())
        for level, result in expected.items():
            with self.subTest(level=level):
                self.assertEqual(self.set_level(level), (200, {"cleanup_level": level}))
                saved = Profile(self.h.profile.path)
                self.assertTrue(saved.load())
                self.assertEqual(saved.cleanup_level, level)
                self.decode()
                self.assertEqual(self.s.draft.text, result)
                self.assertEqual(self.s._last_decode["heard"], RAW)
                self.assertEqual(self.s.send(), result)

    def test_invalid_or_failed_save_leaves_preference_intact(self):
        for invalid in (None, 42, [], "heavy"):
            self.assertEqual(self.set_level(invalid)[0], 400)
        with mock.patch.object(self.h.profile, "save", return_value=False):
            self.assertNotEqual(self.set_level("medium")[0], 200)
        self.assertEqual(self.h.profile.cleanup_level, "light")

    def test_none_preserves_dictionary_corrections_but_never_inventions(self):
        self.set_level("none")
        self.s.asr.lexicon.path.write_text("open eye -> OpenAI\n")
        self.decode("Um, I work with open eye.")
        self.assertEqual(self.s.draft.text, "Um, I work with OpenAI.")
        self.s.send()
        self.decode("Um.")
        self.assertEqual(self.s.draft.text, "")

    def test_command_rescue_skips_a_second_decode_without_hint_support(self):
        self.decode("Meeting on Tuesday.")
        self.decode("and we discussed the budget", index=2)
        draft = self.s.draft.text
        self.assertFalse(self.s.rescue_last_append())
        self.assertEqual(self.s.draft.text, draft)
        with mock.patch.object(self.s, "_start_refine") as refine:
            self.decode("change Blarg to Friday", index=3)
            refine.assert_called_once()
        self.assertEqual(self.model.recognize.call_count, 3)

    def test_medium_respects_literals_and_qualifiers(self):
        for literal in ('Write "in order to" twice.', "We might, possibly, arrive late.",
                        "Use `in order to`.", "We did not agree to leave."):
            self.assertEqual(clean.cleanup_examples(literal)["medium"], literal)
        self.assertEqual(clean.cleanup_examples("In order to do so.")["medium"], "To do so.")

    def test_held_draft_retains_all_originals_across_a_pause_and_a_rejected_segment(self):
        self.h.profile.history = KEEP
        self.s.history = History(self.h.folder / "history.jsonl", self.h.profile)
        self.set_level("medium")
        self.decode()
        self.decode("Uh, please bring tickets.", index=2)
        self.s.asr.take_drops = lambda: [Drop("You.", "filler", 0.9, -1.0, True)]
        self.s._pump_drops()
        self.s.delivered(self.s.send())
        row, dropped = self.s.history.entries()
        self.assertEqual(row["text"], MEDIUM + " Please bring tickets.")
        self.assertEqual(row["heard"], RAW + " Uh, please bring tickets.")
        self.assertEqual(dropped["text"], "You.")
        self.assertNotIn("tickets", dropped.get("heard", ""))

    def test_modes_and_voice_commands_keep_existing_interpretation(self):
        for mode in (CONVERSE, REFINE):
            self.s.mode = mode
            self.set_level("medium")
            self.decode()
            self.assertEqual(self.s.draft.text, LIGHT)
            self.s.draft.clear()
        self.s.mode = DICTATE
        self.set_level("none")
        self.decode()
        self.decode("Um, scratch that.", index=2)
        self.assertFalse(self.s.draft.text)
