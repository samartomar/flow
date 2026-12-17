"""Tests for the decode parameters themselves.

These are one-line settings with measured, load-bearing consequences — an uncapped
temperature ladder cost 2.40 s on a 1 s accented prefix against a 1.5 s budget, and
7.6 s on 5 s of room noise. Settings that expensive are worth a test that fails when
someone "tidies" them.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow.asr import (  # noqa: E402
    DROP_HISTORY,
    FINAL_BEAM,
    FINAL_TEMPERATURES,
    LOG_PROB_THRESHOLD,
    NO_SPEECH_THRESHOLD,
    PARTIAL_BEAM,
    PARTIAL_TEMPERATURES,
    TASK,
    WhisperTranscriber,
    decode_options,
)

AUDIO = np.zeros(1600, dtype=np.float32)


class FakeSegment:
    def __init__(self, text, no_speech_prob=0.01, avg_logprob=-0.2):
        self.text = text
        self.no_speech_prob = no_speech_prob
        self.avg_logprob = avg_logprob


def transcribe_with(segments, final=True, lexicon=None):
    """Run text() over canned segments and return (text, transcriber)."""
    fake = mock.Mock()
    fake.transcribe.return_value = (iter(segments), None)
    with mock.patch("faster_whisper.WhisperModel", return_value=fake):
        asr = WhisperTranscriber("base.en", lexicon=lexicon)
        out = asr.text(AUDIO, final=final)
    return out, asr


def call_kwargs(final: bool) -> dict:
    fake = mock.Mock()
    fake.transcribe.return_value = ([], None)
    with mock.patch("faster_whisper.WhisperModel", return_value=fake):
        WhisperTranscriber("base.en").text(AUDIO, final=final)
    return fake.transcribe.call_args.kwargs


class TestDecodeOptions(unittest.TestCase):
    def test_partials_never_retry(self):
        # The whole point: a partial is replaced within seconds, so it must not buy
        # quality with latency. One temperature means one decode, always.
        self.assertEqual(decode_options(final=False)["temperature"], (0.0,))
        self.assertEqual(len(PARTIAL_TEMPERATURES), 1)

    def test_finals_retry_but_only_three_times(self):
        self.assertEqual(decode_options(final=True)["temperature"], (0.0, 0.2, 0.4))
        self.assertLessEqual(len(FINAL_TEMPERATURES), 3)
        self.assertEqual(FINAL_TEMPERATURES[0], 0.0)

    def test_partials_are_greedy_and_finals_are_not(self):
        self.assertEqual(decode_options(final=False)["beam_size"], PARTIAL_BEAM)
        self.assertEqual(decode_options(final=True)["beam_size"], FINAL_BEAM)
        self.assertLess(PARTIAL_BEAM, FINAL_BEAM)

    def test_language_is_pinned_and_vad_stays_off(self):
        for final in (False, True):
            opts = decode_options(final)
            self.assertEqual(opts["language"], "en")
            self.assertIs(opts["vad_filter"], False)
            self.assertIs(opts["condition_on_previous_text"], False)

    def test_output_is_english_by_task_not_by_accident(self):
        # The pinned `<|en|>` token on Hindi audio already translated emergently, and
        # emergently it could transliterate instead. The task token is the trained
        # switch. Both tiers, because the draft the user reads must agree with the
        # final that gets pasted; the English-only CPU models ignore it inside
        # faster-whisper's tokenizer, so on CPU this asserts a harmless no-op.
        self.assertEqual(TASK, "translate")
        for final in (False, True):
            self.assertEqual(decode_options(final)["task"], TASK)


class TestOptionsReachTheModel(unittest.TestCase):
    """decode_options() is only useful if text() actually passes it through."""

    def test_partial_call(self):
        kw = call_kwargs(final=False)
        self.assertEqual(kw["temperature"], PARTIAL_TEMPERATURES)
        self.assertEqual(kw["beam_size"], PARTIAL_BEAM)
        self.assertEqual(kw["task"], TASK)

    def test_final_call(self):
        kw = call_kwargs(final=True)
        self.assertEqual(kw["temperature"], FINAL_TEMPERATURES)
        self.assertEqual(kw["beam_size"], FINAL_BEAM)
        self.assertEqual(kw["task"], TASK)

    def test_the_library_filter_is_turned_off_explicitly(self):
        # Defect 2: with a threshold set, faster-whisper deletes segments before Flow
        # sees them. 5 of 9 measured silent deletions happened there.
        for final in (False, True):
            self.assertIsNone(decode_options(final)["no_speech_threshold"])
        self.assertIsNone(NO_SPEECH_THRESHOLD)
        self.assertIsNone(call_kwargs(final=True)["no_speech_threshold"])

    def test_low_confidence_alone_never_triggers_a_retry(self):
        # Retrying because the model was unsure is what cost 3.66s on a 5s noise clip
        # while buying no measurable accuracy. Degenerate output still retries, via
        # the library's compression_ratio_threshold, which stays at its default.
        for final in (False, True):
            self.assertIsNone(decode_options(final)["log_prob_threshold"])
        self.assertIsNone(LOG_PROB_THRESHOLD)
        self.assertNotIn("compression_ratio_threshold", decode_options(True))

    def test_empty_audio_never_reaches_the_model(self):
        fake = mock.Mock()
        with mock.patch("faster_whisper.WhisperModel", return_value=fake):
            asr = WhisperTranscriber("base.en")
            self.assertEqual(asr.text(np.zeros(0, dtype=np.float32)), "")
        fake.transcribe.assert_not_called()


class TestDropLog(unittest.TestCase):
    """P2: a rejection is allowed; an unexplained one is not."""

    def test_a_dropped_segment_is_recorded_with_its_signals(self):
        out, asr = transcribe_with([FakeSegment("You", 0.9, -0.95)])
        self.assertEqual(out, "")
        drops = asr.take_drops()
        self.assertEqual(len(drops), 1)
        self.assertEqual(drops[0].text, "You")
        self.assertEqual(drops[0].reason, "filler")
        self.assertAlmostEqual(drops[0].no_speech_prob, 0.9)
        self.assertAlmostEqual(drops[0].avg_logprob, -0.95)
        self.assertTrue(drops[0].final)

    def test_kept_segments_are_not_recorded(self):
        out, asr = transcribe_with([FakeSegment("send the report to the team")])
        self.assertEqual(out, "send the report to the team")
        self.assertEqual(asr.take_drops(), [])

    def test_partial_survivors_and_drops_coexist(self):
        out, asr = transcribe_with([
            FakeSegment("You", 0.9, -0.95),
            FakeSegment("the real sentence"),
        ])
        self.assertEqual(out, "the real sentence")
        self.assertEqual([d.reason for d in asr.take_drops()], ["filler"])

    def test_describe_carries_the_evidence(self):
        _, asr = transcribe_with([FakeSegment("You", 0.9, -0.95)], final=False)
        line = asr.take_drops()[0].describe()
        for fragment in ("'You'", "filler", "ns=0.90", "lp=-0.95", "partial"):
            self.assertIn(fragment, line)

    def test_taking_drops_clears_them(self):
        _, asr = transcribe_with([FakeSegment("You", 0.9, -0.95)])
        self.assertEqual(len(asr.take_drops()), 1)
        self.assertEqual(asr.take_drops(), [])

    def test_announce_carries_no_evidence_numbers(self):
        # The compact surface *speaks* this string, so anything a speech synthesiser
        # would read as gibberish is a defect. "ns=0.90" becomes "n s equals zero point
        # nine" — which is how the evidence form reached a speaker when it should never
        # have left the trace.
        _, asr = transcribe_with([FakeSegment("You", 0.9, -0.95)], final=False)
        line = asr.take_drops()[0].announce()
        for absent in ("ns=", "lp=", "partial", "0.90", "-0.95"):
            self.assertNotIn(absent, line)

    def test_and_announce_says_the_reason_in_words_a_person_can_use(self):
        _, asr = transcribe_with([FakeSegment("You", 0.9, -0.95)], final=False)
        self.assertIn("not speech", asr.take_drops()[0].announce())

    def test_announce_never_repeats_a_hallucination_back(self):
        # **The bug this method exists for.** Whisper emits "Thank you for watching."
        # into silence, the filter drops it, and the *reporting* of that drop used to
        # put the sentence back in front of the user — spoken, on the pill. Measured on
        # this machine: 19 such drops in the history file, every one `reason="empty"`.
        from flow.asr import Drop

        d = Drop("Thank you for watching.", "empty", 0.85, -1.10, True)
        self.assertNotIn("thank you", d.announce().lower())
        # And the evidence form is untouched, so a trace and the History page keep it.
        self.assertIn("Thank you for watching.", d.describe())

    def test_and_an_unknown_reason_still_says_something_true(self):
        # A reason added to `clean.py` without a matching word must not make the
        # announcement empty or crash: P2 is that a rejection is never silent, and the
        # guard against a silent rejection is a fallback rather than a lookup failure.
        from flow.asr import Drop

        line = Drop("something", "a-reason-nobody-translated", None, None, True).announce()
        self.assertTrue(line.strip())
        self.assertIn("did not catch", line)

    def test_announce_handles_an_empty_text(self):
        from flow.asr import Drop

        # `empty` is the reason name, but `Drop.text` can still be blank after a strip.
        # The count must not become the word "None", and the line must still be the
        # sentence a person can act on rather than "I did not catch 0 words".
        line = Drop("   ", "empty", 0.9, -0.8, True).announce()
        self.assertNotIn("None", line)
        self.assertIn("did not catch", line)
        self.assertIn("model talking", line)

    def test_announce_counts_words_rather_than_quoting_them(self):
        # The count is the one number worth keeping: it says whether the refusal was
        # one stray word or a whole utterance, without revealing what was in it.
        from flow.asr import Drop

        self.assertIn("4 words", Drop("Thank you for watching.", "empty",
                                      0.85, -1.1, True).announce())
        self.assertIn("a word", Drop("you", "filler", 0.9, -0.7, True).announce())

    def test_the_log_is_bounded(self):
        # R8: a long session costs what a short one costs, even one that drops a lot.
        _, asr = transcribe_with(
            [FakeSegment("You", 0.9, -0.95) for _ in range(DROP_HISTORY + 50)]
        )
        self.assertEqual(len(asr.take_drops()), DROP_HISTORY)


class TestAModelThatCannotSayNoSpeech(unittest.TestCase):
    """`no_speech_prob` is the hallucination filter's first gate, and some models lie.

    `clean.invented_reason` returns early when `no_speech_prob` is low — before it
    consults the filler list at all — because a model reporting "this is speech" is
    trusted about that. The distilled and turbo decoders drop the no-speech token
    behaviour along with the layers and report near-zero on anything, so for them that
    early return is not a softer filter, it is no filter.

    Measured on three seconds of digital silence, all decoding to "you"/"Thank you.":
    `small.en` 0.878 and `large-v3` 0.849, both dropped as `filler`; `large-v3-turbo`
    **0.000** and `distil-large-v3.5` **0.130**, both kept and pasted into the draft.
    """

    def test_the_families_are_classified(self):
        from flow.asr import reports_no_speech

        for name in ("base.en", "small.en", "medium.en", "large-v2", "large-v3"):
            self.assertTrue(reports_no_speech(name), name)
        for name in ("large-v3-turbo", "turbo", "distil-large-v3",
                     "distil-large-v3.5", "distil-small.en"):
            self.assertFalse(reports_no_speech(name), name)

    def test_an_unknown_model_is_trusted(self):
        # `--model` takes any CTranslate2 repo. Assuming the signal is broken would
        # start dropping real short utterances from a model that reports it fine, and
        # P2 says losing a word the user said is the worse failure.
        from flow.asr import reports_no_speech

        self.assertTrue(reports_no_speech("org/some-ct2-whisper"))

    def _decode(self, model_name, segment):
        fake = mock.Mock()
        fake.transcribe.return_value = (iter([segment]), None)
        with mock.patch("faster_whisper.WhisperModel", return_value=fake):
            asr = WhisperTranscriber(model_name, model_name)
            out = asr.text(AUDIO, final=True)
        return out, asr

    def test_a_blind_models_zero_does_not_disable_the_filter(self):
        # The defect, pinned: 0.000 on a hallucination must not read as "speech".
        out, asr = self._decode("distil-large-v3.5",
                                FakeSegment("you", no_speech_prob=0.0,
                                            avg_logprob=-0.30))
        self.assertEqual(out, "")
        self.assertEqual([d.reason for d in asr.take_drops()], ["filler"])

    def test_the_same_for_turbo(self):
        out, asr = self._decode("large-v3-turbo",
                                FakeSegment("Thank you.", no_speech_prob=0.0,
                                            avg_logprob=-0.25))
        self.assertEqual(out, "")
        self.assertEqual([d.reason for d in asr.take_drops()], ["filler"])

    def test_a_blind_model_still_keeps_real_speech(self):
        out, _ = self._decode("distil-large-v3.5",
                              FakeSegment("delete the last sentence",
                                          no_speech_prob=0.0, avg_logprob=-0.30))
        self.assertEqual(out, "delete the last sentence")

    def test_a_trusting_model_is_unchanged(self):
        # The other half of the bargain: a model that *does* report the signal keeps
        # its existing behaviour exactly, including keeping a confident "you" that it
        # says is speech. This is the path that was never broken.
        out, asr = self._decode("large-v3",
                                FakeSegment("you", no_speech_prob=0.01,
                                            avg_logprob=-0.20))
        self.assertEqual(out, "you")
        self.assertEqual(asr.take_drops(), [])

    def test_and_still_drops_when_it_says_no_speech(self):
        out, asr = self._decode("large-v3",
                                FakeSegment("Thank you.", no_speech_prob=0.85,
                                            avg_logprob=-0.24))
        self.assertEqual(out, "")
        self.assertEqual([d.reason for d in asr.take_drops()], ["filler"])


class TestTheCpuFallbackSaysWhichCheckFailed(unittest.TestCase):
    """The three ways `cuda_ready()` says no, and what each one tells the reader.

    Untested until an owner with a GTX 1070 in the machine read "no usable CUDA device
    found" and asked whether it was noise. It was not — CTranslate2 saw the card and the
    cuBLAS/cuDNN DLLs were simply absent — but nothing on the line distinguished that
    from having no GPU at all, and only one of the two is worth doing anything about.
    """

    def setUp(self):
        # Memoised in module globals, so every case starts by forgetting the answer —
        # otherwise the first test to run decides the rest of them.
        self._reset()
        self.addCleanup(self._reset)

    @staticmethod
    def _reset():
        import flow.asr

        flow.asr._cuda_ok = None
        flow.asr._cuda_why = ""

    def _probe(self, devices: int, dlls_load: bool, platform: str | None = None):
        """Run the probe against a machine described by its two interesting facts.

        On a PC's platform: a Mac answers before any of this is asked (its own test below),
        so a Mac running the suite is told it is Linux, which asks the same questions
        Windows does less the DLL step."""
        import flow.asr

        if platform is None:
            platform = "win32" if sys.platform == "win32" else "linux"
        ct2 = mock.Mock()
        ct2.get_cuda_device_count.return_value = devices
        cdll = mock.DEFAULT if dlls_load else OSError("Could not find module")
        with mock.patch.dict(sys.modules, {"ctranslate2": ct2}), \
                mock.patch.object(sys, "platform", platform), \
                mock.patch.object(flow.asr, "_wheel_dll_dirs", return_value=[]), \
                mock.patch("ctypes.CDLL", side_effect=None if dlls_load else cdll):
            return flow.asr.cuda_ready(), flow.asr.cuda_reason()

    def test_no_card_says_so_and_offers_nothing_to_install(self):
        ok, why = self._probe(devices=0, dlls_load=False)
        self.assertFalse(ok)
        self.assertEqual(why, "no NVIDIA device")
        # The one thing this reader must not be told is to install a runtime for a GPU
        # they do not have.
        self.assertNotIn("install", why)

    @unittest.skipUnless(sys.platform == "win32", "the DLL probe is Windows-only")
    def test_a_card_with_no_runtime_names_the_card_and_the_command(self):
        ok, why = self._probe(devices=1, dlls_load=False)
        self.assertFalse(ok)
        self.assertIn("GPU found", why)
        self.assertIn('uv pip install -e ".[cuda]"', why)

    def test_a_working_gpu_gives_no_reason_at_all(self):
        ok, why = self._probe(devices=1, dlls_load=True)
        self.assertTrue(ok)
        self.assertEqual(why, "")

    def test_every_reason_survives_a_legacy_console(self):
        # Same rule as every other startup line: `say()` writes these to a stdout that
        # may be on cp437, and a line carrying anything else crashes instead of printing.
        for devices, dlls, platform in ((0, False, None), (1, False, None), (0, False, "darwin")):
            self._reset()
            _ok, why = self._probe(devices=devices, dlls_load=dlls, platform=platform)
            why.encode("cp437")
            why.encode("ascii")

    def test_a_mac_is_told_whisper_is_a_cpu_engine_there_not_that_a_card_is_missing(self):
        ok, why = self._probe(devices=0, dlls_load=False, platform="darwin")
        self.assertFalse(ok)
        self.assertIn("Metal", why)
        self.assertNotIn("NVIDIA", why)
        self.assertNotIn("install", why)


class TestTheModelsArePinned(unittest.TestCase):
    """Every Whisper name Flow offers loads one commit, not whatever `main` is today.

    A branch can be re-uploaded under every user; a commit hash cannot. A path or a repo
    id somebody passes with `--model` is theirs, so it gets faster-whisper's default.
    """

    def test_every_pin_is_a_full_commit_hash(self):
        from flow.asr import WHISPER_PINS

        for name, (repo, revision) in WHISPER_PINS.items():
            with self.subTest(name=name):
                self.assertIn("/", repo)
                self.assertRegex(revision, r"^[0-9a-f]{40}$")

    def test_the_load_hands_faster_whisper_the_pinned_commit(self):
        from flow.asr import WHISPER_PINS

        fake = mock.Mock()
        fake.transcribe.return_value = ([], None)
        with mock.patch("faster_whisper.WhisperModel", return_value=fake) as ctor:
            WhisperTranscriber("base.en", "small.en", device="cpu").load()
        got = {c.args[0]: c.kwargs["revision"] for c in ctor.call_args_list}
        self.assertEqual(got, {"base.en": WHISPER_PINS["base.en"][1],
                               "small.en": WHISPER_PINS["small.en"][1]})

    def test_a_path_or_an_unknown_repo_is_left_to_faster_whisper(self):
        fake = mock.Mock()
        with mock.patch("faster_whisper.WhisperModel", return_value=fake) as ctor:
            WhisperTranscriber("C:/models/mine", "someone/else", device="cpu").load()
        self.assertEqual([c.kwargs["revision"] for c in ctor.call_args_list], [None, None])


if __name__ == "__main__":
    unittest.main()
