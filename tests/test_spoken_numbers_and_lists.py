"""Unit tests for spoken number multipliers (`triple seven` -> `777`) and numbered lists (`1. / 2. / 3.`)."""

from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from flow import clean
from flow.lexicon import Lexicon
from flow.parakeet import ParakeetTranscriber
from flow.session import CONVERSE, DICTATE, Draft, REFINE, Session, Utterance
from test_home import Pumped
from test_session import FakeMic


class MultipliersAndListsUnitTest(unittest.TestCase):
    def test_multipliers_and_prose_guards(self):
        self.assertEqual(clean.format_numbers("Shubhangi Parmar triple seven."), "Shubhangi Parmar 777.")
        self.assertEqual(clean.format_numbers("triple seven"), "777")
        self.assertEqual(clean.format_numbers("triple 7"), "777")
        self.assertEqual(clean.format_numbers("double zero"), "00")
        self.assertEqual(clean.format_numbers("double oh"), "00")
        self.assertEqual(clean.format_numbers("double 5"), "55")
        self.assertEqual(clean.format_numbers("quadruple nine"), "9999")
        # Mixed multiplier + adjacent digits join into one compact code
        self.assertEqual(clean.format_numbers("double oh seven"), "007")
        self.assertEqual(clean.format_numbers("double zero seven"), "007")
        self.assertEqual(clean.format_numbers("double oh 7"), "007")
        self.assertEqual(clean.format_numbers("double five double six"), "5566")
        self.assertEqual(clean.format_numbers("nine double zero"), "900")
        self.assertEqual(clean.format_numbers("oh double seven"), "077")
        self.assertEqual(clean.format_numbers("seven triple zero one"), "70001")
        self.assertEqual(clean.format_numbers("double zero seven point five"), "00 7.5")
        self.assertEqual(clean.format_numbers("triple seven point five"), "777.5")
        self.assertEqual(clean.format_numbers("twenty two double zero"), "22 00")
        # Plain space-separated single-digit runs compact; comma lists stay spaced
        self.assertEqual(clean.format_numbers("four five six"), "456")
        self.assertEqual(clean.format_numbers("zero zero five"), "005")
        self.assertEqual(clean.format_numbers("zero zero seven"), "007")
        self.assertEqual(clean.format_numbers("zero zero seven plus zero zero one zero."), "007 plus 0010.")
        self.assertEqual(clean.format_numbers("Seven four zero."), "740.")
        self.assertEqual(clean.format_numbers("one two three four five six"), "123456")
        self.assertEqual(clean.format_numbers("One, two, three, four, five, six."), "1, 2, 3, 4, 5, 6.")
        self.assertEqual(clean.format_numbers("four oh four"), "404")
        # Compound & large numbers
        self.assertEqual(clean.format_numbers("Forty-seven."), "47.")
        self.assertEqual(clean.format_numbers("Seven forty."), "740.")
        self.assertEqual(clean.format_numbers("seven forty-five"), "745")
        self.assertEqual(clean.format_numbers("seven forty pm"), "seven forty pm")
        self.assertEqual(clean.format_numbers("Say eleven thousand two hundred forty."), "Say 11,240.")
        self.assertEqual(clean.format_numbers("eleven thousand two hundred and forty"), "11,240")
        self.assertEqual(clean.format_numbers("twelve hundred"), "1,200")
        self.assertEqual(clean.format_numbers("two thousand twenty-six"), "2,026")
        self.assertEqual(clean.format_numbers("a hundred percent"), "a hundred percent")
        self.assertEqual(clean.format_numbers("I'll be there in ten minutes."), "I'll be there in ten minutes.")
        self.assertEqual(clean.format_numbers("one twenty-dollar bill"), "one twenty-dollar bill")
        self.assertEqual(clean.format_numbers("twenty-one-year-old"), "twenty-one-year-old")
        # Ordinary prose stays untouched
        for prose in ("double check", "double click the icon", "triple threat", "double o'clock"):
            self.assertEqual(clean.format_numbers(prose), prose, msg=prose)
        # Existing sequences and decimals stay intact
        self.assertEqual(clean.format_numbers("one, two, three"), "1, 2, 3")
        self.assertEqual(clean.format_numbers("three point five"), "3.5")

    def test_numbered_lists_single_utterance_and_explicit_dot(self):
        self.assertEqual(
            clean.format_numbered_list("One drop here two J 2027 3 Alan four"),
            "1. Drop here\n2. J 2027\n3. Alan\n4.",
        )
        self.assertEqual(
            clean.format_numbered_list("One yes, two no, three maybe"),
            "1. Yes\n2. No\n3. Maybe",
        )
        self.assertEqual(
            clean.format_numbered_list("1 alpha 2 beta 3 gamma"),
            "1. Alpha\n2. Beta\n3. Gamma",
        )
        # Explicit "<num> dot <non-digit>"
        self.assertEqual(
            clean.format_numbered_list("one dot yes, two dot no"),
            "1. Yes\n2. No",
        )
        self.assertEqual(
            clean.format_numbered_list("1 dot drop here"),
            "1. Drop here",
        )
        # Decimals, extensions, & bare "one dot" are NOT converted to list items
        self.assertEqual(clean.format_numbered_list("one dot two"), "one dot two")
        self.assertEqual(clean.format_numbered_list("one dot"), "one dot")
        self.assertEqual(clean.format_numbered_list("one dot com"), "one dot com")
        # Mid-utterance explicit dot after a digit run
        self.assertEqual(
            clean.format_numbered_list(clean.format_numbers("zero four seven one dot drop here")),
            "047\n1. Drop here",
        )
        # Sequential labeled lists
        self.assertEqual(
            clean.format_numbered_list("question one question two question three"),
            "Question 1\nQuestion 2\nQuestion 3",
        )
        self.assertEqual(
            clean.format_numbered_list("question one yes, question two no, question three maybe"),
            "Question 1. Yes\nQuestion 2. No\nQuestion 3. Maybe",
        )
        self.assertEqual(
            clean.format_numbered_list("Okay, one yes, two no, three maybe"),
            "Okay,\n1. Yes\n2. No\n3. Maybe",
        )
        self.assertEqual(clean.format_numbered_list("This is question one."), "This is question one.")

    def test_numbered_list_false_positive_prose_guards(self):
        for prose in (
            "I have one apple and two oranges.",
            "One of the two options works.",
            "Take one or two pills a day.",
            "One day, two weeks later, three months ago.",
            "From one to two o'clock.",
            "1, 2, 3",
            "one, two, three",
            "one dash two",
            "number one",
            "Number 1, version 1.2.0, value 3.5.",
        ):
            self.assertEqual(clean.format_numbered_list(prose), prose, msg=prose)

    def test_multi_pause_continuation(self):
        self.assertEqual(clean.continue_numbered_list("1. Drop here", "two J 2027"), "\n2. J 2027")
        self.assertEqual(clean.continue_numbered_list("1. Yes\n2. No", "3 maybe 4 later"), "\n3. Maybe\n4. Later")
        self.assertEqual(clean.continue_numbered_list("1. Yes", "number two no"), "\n2. No")
        self.assertIsNone(clean.continue_numbered_list("1. Yes", "two hundred people"))
        self.assertIsNone(clean.continue_numbered_list("1. Yes", "hello world"))
        self.assertIsNone(clean.continue_numbered_list("plain sentence", "two items"))
        self.assertEqual(clean.continue_numbered_list("Question 1. Yes", "question two no"), "\nQuestion 2. No")
        self.assertEqual(clean.continue_numbered_list("Question 1", "question two"), "\nQuestion 2")
        self.assertIsNone(clean.continue_numbered_list("Question 1. Yes", "item two no"))

        draft = Draft()
        draft.append("1. Drop here")
        draft.append("two J 2027")
        draft.append("3 Alan")
        self.assertEqual(draft.text, "1. Drop here\n2. J 2027\n3. Alan")


class AllSurfacesIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.model = mock.Mock()
        self.enterContext(mock.patch("flow.parakeet.model_present", return_value=True))
        self.enterContext(mock.patch("flow.parakeet.load_model", return_value=self.model))
        asr = ParakeetTranscriber("v2-int8", lexicon=Lexicon(self.h.folder / "lexicon.txt"))
        self.s = Session(asr=asr, mic=FakeMic(), profile=self.h.profile)
        self.addCleanup(self.s.close)

    def _decode(self, raw: str, index: int = 1, kind: str = "final"):
        decoder = self.s.asr
        self.model.recognize.return_value = SimpleNamespace(text=raw, logprobs=[-0.1])
        text = decoder.text(np.zeros(16), final=(kind == "final"))
        record = Utterance(index, np.zeros(16), 0)
        decode = decoder.take_decode()
        with mock.patch.object(self.s.worker, "results", return_value=[
            (kind, text, 0.05, None, record, decode),
        ]):
            self.s._pump_decodes()

    def test_dictation_ask_notes_and_live_format_multipliers_and_lists(self):
        # 1. Dictation (DICTATE) + Notes (take_note_draft) + NOCA/Live (DICTATE capture)
        self.s.mode = DICTATE
        self.s.draft.clear()
        self._decode("Shubhangi Parmar triple seven.")
        self.assertEqual(self.s.draft.text, "Shubhangi Parmar 777.")
        self.assertEqual(self.s.take_note_draft(keep_listening=True), "Shubhangi Parmar 777.")

        self.s.draft.clear()
        self._decode("One drop here two J 2027 3 Alan four", index=2)
        self.assertEqual(self.s.draft.text, "1. Drop here\n2. J 2027\n3. Alan\n4.")

        # 2. Continuous paste join_paste across pauses
        self.s._track_paste("1. Drop here", "pasted", ("w", 1), False, "e1")
        self.assertEqual(self.s.join_paste("two J 2027", ("w", 1)), "\n2. J 2027")

        # 3. Ask (CONVERSE) formats multipliers and lists WITHOUT concise_speech shortening
        self.s.mode = CONVERSE
        self.h.profile.cleanup_level = "medium"
        self.s.draft.clear()
        self._decode("Shubhangi Parmar triple seven.", index=3)
        self.assertEqual(self.s.draft.text, "Shubhangi Parmar 777.")

        self.s.draft.clear()
        self._decode("One drop here two J 2027 3 Alan four", index=4)
        self.assertEqual(self.s.draft.text, "1. Drop here\n2. J 2027\n3. Alan\n4.")

        self.s.draft.clear()
        self._decode("Um, we need to leave early in order to catch the train.", index=5)
        self.assertEqual(self.s.draft.text, "We need to leave early in order to catch the train.")

        # 4. Verbatim dictation keeps raw words literal (no list splitting)
        self.s.mode = DICTATE
        self.s.dictate_style = "verbatim"
        self.s.draft.clear()
        self._decode("One drop here two J 2027 3 Alan four", index=6)
        self.assertEqual(self.s.draft.text, "One drop here two J 2027 3 Alan four")

        # 5. Refine keeps literal wording untouched
        self.s.mode = REFINE
        self.s.draft.clear()
        self._decode("Shubhangi Parmar triple seven.", index=7)
        self.assertEqual(self.s.draft.text, "Shubhangi Parmar triple seven.")

        # 6. End-to-end compounds, compact digit runs, and resilient lists in DICTATE and CONVERSE
        self.s.dictate_style = "clean"
        for idx_offset, (raw, expected) in enumerate([
            ("Forty-seven.", "47."),
            ("Say eleven thousand two hundred forty.", "Say 11,240."),
            ("Seven forty.", "740."),
            ("Zero zero seven.", "007."),
            ("question one question two question three", "Question 1\nQuestion 2\nQuestion 3"),
            ("zero four seven one dot drop here", "047\n1. Drop here"),
        ], start=10):
            for mode_i, mode in enumerate((DICTATE, CONVERSE)):
                self.s.mode = mode
                self.s.draft.clear()
                self._decode(raw, index=idx_offset * 10 + mode_i)
                self.assertEqual(self.s.draft.text, expected, msg=f"{mode}: {raw!r}")

    def test_smart_cleanup_tier_only_runs_on_final_dictate_and_converse(self):
        with mock.patch("flow.noca.smart_polish_text", return_value="1. First\n2. Second") as smart:
            # Never runs on none/light/medium
            for lvl in ("none", "light", "medium"):
                self.h.profile.cleanup_level = lvl
                self.s.mode = DICTATE
                self.s.dictate_style = "clean"
                self.s.draft.clear()
                self._decode("First one and second two", index=300)
            smart.assert_not_called()

            # cleanup_examples stays 100% offline
            ex = clean.cleanup_examples("Um, triple seven in order to test.")
            self.assertIn("smart", ex)
            self.assertEqual(ex["smart"], "777 to test.")
            smart.assert_not_called()

            # Partials never trigger smart polish
            self.h.profile.cleanup_level = "smart"
            self.s.mode = DICTATE
            self.s.draft.clear()
            self._decode("First one and second two", index=301, kind="partial")
            smart.assert_not_called()

            # Finals DO trigger smart polish in DICTATE and CONVERSE
            self._decode("First one and second two", index=302, kind="final")
            self.assertEqual(self.s.draft.text, "1. First\n2. Second")
            self.assertEqual(smart.call_count, 1)

            self.s.mode = CONVERSE
            self.s.draft.clear()
            self._decode("First one and second two", index=303, kind="final")
            self.assertEqual(self.s.draft.text, "1. First\n2. Second")
            self.assertEqual(smart.call_count, 2)

            # Verbatim and REFINE never call smart polish
            self.s.mode = DICTATE
            self.s.dictate_style = "verbatim"
            self.s.draft.clear()
            self._decode("First one and second two", index=304, kind="final")
            self.s.mode = REFINE
            self.s.draft.clear()
            self._decode("First one and second two", index=305, kind="final")
            self.assertEqual(smart.call_count, 2)


class ItnAndSmartPolishUnitTest(unittest.TestCase):
    def test_indian_numbering_and_four_digit_shorthand_and_multi_and(self):
        self.assertEqual(clean.format_numbers("Four lakhs, fifty thousand."), "4,50,000.")
        self.assertEqual(clean.format_numbers("Two lakhs fifty thousand."), "2,50,000.")
        self.assertEqual(clean.format_numbers("Let's write five lakhs fifty thousand."), "Let's write 5,50,000.")
        self.assertEqual(clean.format_numbers("One lakh four thousand fifty. Okay."), "1,04,050. Okay.")
        self.assertEqual(clean.format_numbers("two crores fifty lakhs"), "2,50,00,000")
        self.assertEqual(clean.format_numbers("Twelve thirty four."), "1234.")
        self.assertEqual(clean.format_numbers("nineteen ninety-nine"), "1999")
        self.assertEqual(clean.format_numbers("twelve thirty pm"), "twelve thirty pm")
        self.assertEqual(clean.format_numbers("Four thousand and two hundred and fifty."), "4,250.")
        self.assertEqual(clean.format_numbers("One million two hundred"), "1,000,200")
        self.assertEqual(clean.format_numbers("Four million."), "4,000,000.")
        self.assertEqual(clean.format_numbers("four oh oh four"), "4004")

    def test_explicit_dot_with_comma_and_anti_hijacking_paragraph(self):
        self.assertEqual(
            clean.format_numbered_list("One dot, everything is good."),
            "1. Everything is good.",
        )
        messy = (
            "One I wanted to ask Two. Is it good? Sure. One dot, everything is good. "
            "One, two, three, four, five, six. One, two, three, four. "
            "Twelve thirty four. Fourteen, thirteen. Twelve. Eleven. One one. "
            "Four hundred and fifty. Four thousand and two hundred and fifty. 42.50."
        )
        out = clean.format_numbered_list(clean.format_numbers(messy))
        self.assertIn("1, 2, 3, 4, 5, 6.", out)
        self.assertIn("1, 2, 3, 4.", out)
        self.assertIn("1234.", out)
        self.assertIn("450.", out)
        self.assertIn("4,250.", out)
        self.assertIn("42.50.", out)
        self.assertIn("1. Everything is good.", out)
        self.assertNotIn("3. 4, 5, 6.", out)
        self.assertNotIn("4. Twelve", out)

    def test_smart_polish_model_picker_validation_and_fallback(self):
        import io
        import json
        from flow import noca, noca_codex

        # Never picks codex subprocess
        prof = SimpleNamespace(noca_endpoint=noca_codex.CODEX_ENDPOINT, noca_model="gpt-5")
        with (
            mock.patch.object(noca, "_read_vault_key", return_value=""),
            mock.patch.object(noca, "discover_models", return_value=[
                {"id": "codex-default", "base_url": noca_codex.CODEX_ENDPOINT},
            ]),
        ):
            noca._SMART_LOCAL_CACHE["at"] = 0.0
            self.assertIsNone(noca.pick_smart_cleanup_model(prof))

        # Prefers fast BYOK provider with saved key
        with mock.patch.object(noca, "_read_vault_key", side_effect=lambda ep: "gk" if "groq.com" in ep else ""):
            picked = noca.pick_smart_cleanup_model(SimpleNamespace(noca_endpoint="", noca_model=""))
            self.assertIsNotNone(picked)
            self.assertEqual(picked[0]["id"], "llama-3.3-70b-versatile")
            self.assertEqual(picked[1], "gk")

        # Validation guards
        self.assertEqual(noca._validate_smart_polish("hello world", "```text\nHello world.\n```"), "Hello world.")
        self.assertIsNone(noca._validate_smart_polish("hello world", ""))
        self.assertIsNone(noca._validate_smart_polish("hello world", "Here is the formatted text: Hello world."))
        self.assertIsNone(noca._validate_smart_polish("hello world", "x" * 200))

        # Mocked HTTP success & graceful fallback on error
        body = json.dumps({"choices": [{"message": {"content": "I added OpenRouter keys; they just say 1, 1, 2, 3."}}]}).encode()

        class _Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        with (
            mock.patch.object(noca, "pick_smart_cleanup_model", return_value=({"id": "llama-3.3-70b-versatile", "base_url": "https://api.groq.com/openai/v1"}, "gk")),
            mock.patch("urllib.request.urlopen", return_value=_Resp(body)),
        ):
            out = noca.smart_polish_text(
                "I added open router keys; they just say 1123.",
                SimpleNamespace(),
                heard="I added open router keys; they just say one one two three.",
            )
            self.assertEqual(out, "I added OpenRouter keys; they just say 1, 1, 2, 3.")

        with (
            mock.patch.object(noca, "pick_smart_cleanup_model", return_value=({"id": "llama-3.3-70b-versatile", "base_url": "https://api.groq.com/openai/v1"}, "gk")),
            mock.patch("urllib.request.urlopen", side_effect=TimeoutError("slow")),
        ):
            self.assertIsNone(noca.smart_polish_text("Hello world", SimpleNamespace()))


if __name__ == "__main__":
    unittest.main()
