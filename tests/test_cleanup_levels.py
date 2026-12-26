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
        self.enterContext(mock.patch("flow.noca.smart_polish_text", return_value=None))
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

    def check_dictation(self, raw, expected, dictionary=""):
        self.s.asr.lexicon.path.write_text(dictionary)
        for level in ("none", "light", "medium"):
            with self.subTest(level=level, raw=raw, dictionary=dictionary):
                self.s.draft.clear()
                self.set_level(level)
                self.decode(raw)
                self.assertNotIn("send", [event.kind for event in self.s.events()])
                self.assertEqual(self.s.draft.text, expected)
                self.assertEqual(self.s._last_decode["heard"], raw)
                pasted = self.s.send()
                self.assertEqual(pasted, expected)
                self.s.delivered(pasted)

    def test_digit_sequences(self):
        self.check_dictation("one, two, three", "1, 2, 3")
        self.check_dictation("four five six", "456")
        self.check_dictation("zero zero five", "005")

    def test_decimals_and_versions(self):
        self.check_dictation("three point five", "3.5")
        self.check_dictation("zero point zero five", "0.05")
        self.check_dictation("three point five 1.2.0", "3.5 1.2.0")
        self.check_dictation("one dot two dot zero", "1.2.0")
        self.check_dictation("Number one, version one dot two dot zero, value three point five.",
                             "Number 1, version 1.2.0, value 3.5.")
        self.check_dictation("Use 2 dot zero, 3.5 and 1.2.0.", "Use 2.0, 3.5 and 1.2.0.")

    def test_list_labels_do_not_consume_following_prose_or_compounds(self):
        self.check_dictation("Number one, one of the reasons is cost.",
                             "Number 1, one of the reasons is cost.")
        self.check_dictation("Number one, two hundred people attended.",
                             "Number 1, 200 people attended.")
        self.check_dictation("one, two, one of the reasons", "1, 2, one of the reasons")
        self.check_dictation("one hundred, two, three", "100, 2, 3")
        self.check_dictation("twenty one, two, three", "21, 2, 3")

    def test_ambiguous_numbers(self):
        for raw in ("the point is", "one dot", "dot zero", "one of the reasons", "one plus two"):
            self.check_dictation(raw, raw)
        self.check_dictation("twenty one", "21")
        self.check_dictation("twenty one point five", "21.5")
        self.check_dictation("one two hundred", "one 200")
        self.check_dictation("number one hundred", "number 100")

    def test_decimal_dictionary_priority(self):
        self.check_dictation("three point five", "half", "three point five -> half\n3.5 -> value")
        self.check_dictation("three point five", "value", "3.5 -> value")
        self.check_dictation("three point five", "value", "3.5 -> value\nvalue -> other")
        self.check_dictation("three point five", "boom", "3.5 -> boom")
        self.check_dictation("one dot two", "boom", "one dot two -> boom")

    def test_explicit_labels(self):
        self.check_dictation("Number zero, number one, number nine.", "Number 0, number 1, number 9.")

        self.check_dictation(
            "Number two, number three, number four, number five, number six, number seven, number eight.",
            "Number 2, number 3, number 4, number 5, number 6, number 7, number 8.")
        self.check_dictation("number one", "number 1")

    def test_labels_respect_one_dictionary_choice(self):
        self.check_dictation("number one", "first", "number one -> first\nnumber 1 -> item")
        self.check_dictation("number one", "item", "number 1 -> item\nitem -> second")
        self.check_dictation("number one", "number two", "number one -> number two")
        self.check_dictation("number one, open eye, number two", "first, OpenAI, second",
                             "number one -> first\nopen eye -> OpenAI\nnumber 2 -> second")

    def test_labels_do_not_trigger_commands(self):
        self.check_dictation("number one", "boom", "number one -> boom")
        self.check_dictation("number one", "boom", "number 1 -> boom")

    def test_numeric_dictionary_entries_cannot_send_a_held_draft(self):
        for raw in ("number 1", "3.5"):
            self.s.asr.lexicon.path.write_text(f"{raw} -> boom")
            self.s.draft.clear()
            self.s.draft.append("Keep this.")
            self.decode(raw)
            self.assertNotIn("send", [event.kind for event in self.s.events()])
            self.assertEqual(self.s.draft.text, "Keep this. boom")

    def test_commands_keep_unrelated_dictionary_corrections(self):
        self.s.asr.lexicon.path.write_text("open eye -> OpenAI\nnumber one -> boom")
        self.s.draft.append("Use OpenAI here.")
        self.decode("change open eye to number one")
        self.assertEqual(self.s.draft.text, "Use number one here.")

    def test_only_single_digits_after_labels(self):
        raw = "Keep number 4, number twenty one, number one hundred and one of the reasons."
        expected = "Keep number 4, number 21, number 100 and one of the reasons."
        self.check_dictation(raw, expected)

    def test_scratch_removes_formatted_speech_without_sending(self):
        self.decode("number one")
        self.assertEqual(self.s.draft.text, "number 1")
        self.decode("scratch that", index=2)
        self.assertFalse(self.s.draft.text)
        self.assertNotIn("send", [event.kind for event in self.s.events()])

    def test_labels_stay_spoken_in_refine_and_typed_input_and_format_in_ask(self):
        self.s.mode = CONVERSE
        self.decode("number one")
        self.assertEqual(self.s.draft.text, "number 1")
        self.s.draft.clear()
        self.s.mode = REFINE
        self.decode("number one")
        self.assertEqual(self.s.draft.text, "number one")
        self.s.draft.clear()
        self.s.mode = DICTATE
        self.s.begin_edit()
        self.s.commit_edit("number one")
        self.assertEqual(self.s.draft.text, "number one")

    def test_preview_is_local_bounded_and_matches_actual_dictation(self):
        expected = {"none": RAW, "light": LIGHT, "medium": MEDIUM, "smart": MEDIUM}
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

    def test_dev_vocab_survives_numeric_routing_and_none_cleanup(self):
        for level, raw, expected in (
            ("none", "Um, deploy the Helm chart to the communities operator.",
             "Um, deploy the Helm chart to the Kubernetes operator."),
            ("light", "Um, deploy version one dot two to the Helm communities operator.",
             "Deploy version 1.2 to the Helm Kubernetes operator."),
            ("none", "Um, deploy version one dot two to the Helm communities operator.",
             "Um, deploy version 1.2 to the Helm Kubernetes operator."),
        ):
            with self.subTest(level=level, raw=raw):
                self.s.draft.clear()
                self.set_level(level)
                self.decode(raw)
                self.assertEqual(self.s.draft.text, expected)
