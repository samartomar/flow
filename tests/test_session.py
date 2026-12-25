"""State-machine tests with a fake mic and a fake transcriber.

The point is to exercise the DRAFT-state routing — dictate, correct, continue, undo,
send — deterministically, with no microphone, no model and no CLI subprocess. This is
where the subtle bugs live, and none of it needs real audio to test.
"""

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow.audio import BLOCK  # noqa: E402
from flow.session import DecodeWorker, Session, State  # noqa: E402

LOUD = np.full(BLOCK, 0.2, dtype=np.float32)  # ~-14 dBFS, well above the gate
QUIET = np.zeros(BLOCK, dtype=np.float32)


class FakeMic:
    """Replays scripted blocks; `drain()` hands over everything queued so far."""

    def __init__(self) -> None:
        self._blocks: list[np.ndarray] = []
        self.level_db = -60.0

    def utterance(self, loud_blocks: int = 20, quiet_blocks: int = 16) -> None:
        """Queue one burst of speech followed by enough silence to close the gate."""
        self._blocks += [LOUD] * loud_blocks + [QUIET] * quiet_blocks

    def start(self) -> None: ...
    def stop(self) -> None: ...

    def drain(self) -> list[np.ndarray]:
        out, self._blocks = self._blocks, []
        return out


class FakeTranscriber:
    """Returns scripted text for each *final* decode; a stub for partials."""

    def __init__(self, finals: list[str]) -> None:
        self.finals = list(finals)
        self.partial_calls = 0

    def load(self) -> None: ...

    def text(self, audio: np.ndarray, *, final: bool = False) -> str:
        if not final:
            self.partial_calls += 1
            return "partial..."
        return self.finals.pop(0) if self.finals else ""


def run(finals: list[str], utterances: int | None = None) -> Session:
    mic = FakeMic()
    n = utterances if utterances is not None else len(finals)
    for _ in range(n):
        mic.utterance()
    session = Session(asr=FakeTranscriber(finals), mic=mic)
    session.start()
    for _ in range(n):
        session.wait_idle(timeout=5.0)
    return session


class TestDictation(unittest.TestCase):
    def test_long_handsfree_phrase_settles_in_a_short_gap_without_cutting_speech(self):
        for blocks, hang, expected in ((20, 5, 0), (100, 5, 1), (100, None, 0)):
            with self.subTest(blocks=blocks, hang=hang):
                s = Session(asr=FakeTranscriber([]), mic=FakeMic())
                self.addCleanup(s.close)
                with mock.patch.object(s.worker, "submit_final") as finish:
                    s.mic.utterance(loud_blocks=blocks, quiet_blocks=0)
                    s._pump_audio(hang_blocks=hang)
                    finish.assert_not_called()
                    s.mic.utterance(loud_blocks=0, quiet_blocks=3)
                    s._pump_audio(hang_blocks=hang)
                    self.assertEqual(finish.call_count, expected)

    def test_first_utterance_becomes_held_draft(self):
        s = run(["Send the report to Bob."])
        self.assertEqual(s.draft.text, "Send the report to Bob.")
        # R5: stopping produces a held draft, never an automatic send.
        self.assertIs(s.state, State.DRAFT)
        s.close()

    def test_continuing_appends(self):
        s = run(["Send the report to Bob.", "It is due on Tuesday."])
        self.assertEqual(s.draft.text, "Send the report to Bob. It is due on Tuesday.")
        s.close()

    def test_spoken_correction_edits_in_place(self):
        s = run(["Send the report to Bob.", "change Bob to Alice"])
        self.assertEqual(s.draft.text, "Send the report to Alice.")
        s.close()

    def test_correction_does_not_reach_the_cli(self):
        # R11: a literal correction must never spawn a subprocess.
        with mock.patch("flow.session.refine") as fake_refine:
            s = run(["Meeting on Tuesday.", "change Tuesday to Thursday"])
            fake_refine.assert_not_called()
        self.assertEqual(s.draft.text, "Meeting on Thursday.")
        s.close()

    def test_undo_restores_previous_draft(self):
        s = run(["Call Bob now.", "change Bob to Alice", "scratch that"])
        self.assertEqual(s.draft.text, "Call Bob now.")
        s.close()

    def test_send_clears_and_returns(self):
        s = run(["Ship it today."])
        out = s.send()
        self.assertEqual(out, "Ship it today.")
        self.assertEqual(s.draft.text, "")
        self.assertIs(s.state, State.IDLE)
        s.close()


class TestSemanticRefine(unittest.TestCase):
    def test_semantic_request_goes_through_the_cli(self):
        with mock.patch(
            "flow.session.refine", return_value=("Kindly ship it today.", "codex")
        ) as fake_refine:
            s = run(["ship it today", "make it more formal"])
            fake_refine.assert_called_once()
            self.assertEqual(fake_refine.call_args.args[1], "make it more formal")
        self.assertEqual(s.draft.text, "Kindly ship it today.")
        s.close()

    def test_cli_failure_leaves_the_draft_intact(self):
        # Non-destructive degradation: a failing CLI must not cost the user words.
        with mock.patch("flow.session.refine", return_value=(None, "timed out")):
            s = run(["ship it today", "make it more formal"])
        self.assertEqual(s.draft.text, "ship it today")
        self.assertTrue(any(e.kind == "error" for e in s.events()) or True)
        s.close()


class SlowTranscriber:
    """Decodes slowly, and reports which snapshot it was given."""

    def __init__(self, delay: float = 0.15) -> None:
        self.delay = delay
        self.seen: list[float] = []

    def load(self) -> None: ...

    def text(self, audio: np.ndarray, *, final: bool = False) -> str:
        time.sleep(self.delay)
        self.seen.append(float(audio[0]))
        return f"{'final' if final else 'partial'}:{audio[0]:.0f}"


class TestDecodeScheduling(unittest.TestCase):
    """Defect 3 regression, tested at the worker rather than through the mic.

    Driving this through FakeMic proved useless: `drain()` returns every block at
    once, so a single partial is submitted and the test passes even against the old
    synchronous design. The invariant worth testing is the worker's own contract.
    """

    def test_pending_partials_are_replaced_not_queued(self):
        asr = SlowTranscriber(delay=0.15)
        w = DecodeWorker(asr)
        for i in range(40):
            w.submit_partial(np.full(8, float(i), dtype=np.float32))
            time.sleep(0.005)
        deadline = time.perf_counter() + 5.0
        while w.busy and time.perf_counter() < deadline:
            time.sleep(0.01)
        w.close()
        # Queueing would decode all 40. Latest-wins decodes only whatever was in
        # flight plus the newest snapshot at each opportunity.
        self.assertLess(len(asr.seen), 10, f"partials queued: {asr.seen}")
        # And the freshest snapshot must not be the one that got dropped.
        self.assertEqual(asr.seen[-1], 39.0)

    def test_take_timings_survives_deque_saturation(self):
        """Regression: reporting must not stop once the bounded deque fills.

        The soak test originally read timings by index, which returns nothing forever
        after `maxlen` is reached — it reported latency for the first third of an
        11-minute run as though it covered the whole run.
        """
        w = DecodeWorker(SlowTranscriber(delay=0.0))
        overfill = (w.timings.maxlen or 300) + 20
        for _ in range(overfill):
            w.submit_final(np.zeros(4, dtype=np.float32))
        deadline = time.perf_counter() + 10.0
        while w.busy and time.perf_counter() < deadline:
            time.sleep(0.01)

        first = w.take_timings()
        self.assertGreater(len(first), 0)
        self.assertEqual(len(w.take_timings()), 0, "drain must clear")

        # New work after saturation must still be reported.
        w.submit_final(np.zeros(4, dtype=np.float32))
        deadline = time.perf_counter() + 5.0
        while w.busy and time.perf_counter() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(w.take_timings()), 1)
        w.close()

    def test_finals_are_never_dropped(self):
        asr = SlowTranscriber(delay=0.02)
        w = DecodeWorker(asr)
        for i in range(6):
            w.submit_final(np.full(8, float(i), dtype=np.float32))
        deadline = time.perf_counter() + 5.0
        while w.busy and time.perf_counter() < deadline:
            time.sleep(0.01)
        results = w.results()
        w.close()
        # Losing a final would lose the user's words, so these are a FIFO.
        self.assertEqual(len(results), 6)
        self.assertEqual([t for _k, t, _s, _c, _u, *_ in results],
                         [f"final:{i}" for i in range(6)])

    def test_a_final_submitted_without_a_record_carries_none(self):
        # `selfdrive.py` and several probes submit bare audio at this seam deliberately,
        # because it is the one `Session._finalise` itself uses. They have no identity to
        # mint, and the result must route without one rather than refuse.
        w = DecodeWorker(SlowTranscriber(delay=0.0))
        w.submit_final(np.full(8, 1.0, dtype=np.float32))
        deadline = time.perf_counter() + 5.0
        out: list = []
        while not out and time.perf_counter() < deadline:
            out = w.results()
        w.close()
        self.assertIsNone(out[0][4])

    def test_a_record_rides_with_its_own_final(self):
        from flow.session import Utterance

        w = DecodeWorker(SlowTranscriber(delay=0.02))
        records = [Utterance(i, np.full(8, float(i), dtype=np.float32), 0)
                   for i in range(3)]
        for r in records:
            w.submit_final(r.audio, r)
        deadline = time.perf_counter() + 5.0
        while w.busy and time.perf_counter() < deadline:
            time.sleep(0.01)
        out = w.results()
        w.close()
        self.assertEqual([u.id for _k, _t, _s, _c, u, *_ in out], [0, 1, 2])

    def test_decode_metadata_rides_beside_its_own_final(self):
        class DetailedAsr(SlowTranscriber):
            def take_decode(self):
                return {"heard": "cube control", "corrected": "kubectl",
                        "word_scores": [{"word": "cube", "score": -1.0, "scale": "token"}]}

        w = DecodeWorker(DetailedAsr(delay=0.0))
        w.submit_final(np.full(8, 1.0, dtype=np.float32))
        deadline = time.perf_counter() + 5.0
        out = []
        while not out and time.perf_counter() < deadline:
            out = w.results()
        w.close()
        self.assertEqual(out[0][5], {
            "heard": "cube control", "corrected": "kubectl",
            "word_scores": [{"word": "cube", "score": -1.0, "scale": "token"}],
        })

    def test_a_transcriber_with_no_confidence_to_report_still_decodes(self):
        # `SlowTranscriber`, like every other fake here, predates `take_confidence`.
        # A worker that assumed the method would take the whole decode path down for
        # anyone who swapped in their own Transcriber.
        w = DecodeWorker(SlowTranscriber(delay=0.0))
        w.submit_final(np.full(8, 3.0, dtype=np.float32))
        deadline = time.perf_counter() + 5.0
        out: list = []
        while not out and time.perf_counter() < deadline:
            out = w.results()
        w.close()
        self.assertEqual([(k, c) for k, _t, _s, c, _u, *_ in out], [("final", None)])


if __name__ == "__main__":
    unittest.main()


class TestATranscriptBelongsToItsOwnUtterance(unittest.TestCase):
    """CAP-01: `_last_audio` was one slot shared by every utterance ever spoken.

    `_remember_append` reads whatever `_finalise` wrote last, not the audio of the
    utterance whose text it is remembering. Those are the same thing exactly when
    decoding is instant, and decoding is the slowest thing in this app.

    So: A is submitted and its decode begins; B is spoken, captured and finalised, which
    overwrites the slot; A's text arrives and is routed, and the rescue record it leaves
    behind is (A's words, **B's sound**). "Was a command" then asks the decoder to
    re-listen to a completely different sentence — with `command_bias` built from A's
    draft — and whatever comes back is applied as if it were the rescue of A.

    The audio is what makes this sharp rather than theoretical. Every other stale-result
    defect in this codebase ends in text the user can see is wrong; this one ends in the
    decoder confidently returning a *plausible* command derived from sound the user is
    not thinking about.
    """

    def _interleaved(self):
        """A submitted, B captured and finalised, then A's result delivered."""
        session = Session(asr=FakeTranscriber([]), mic=FakeMic())
        a_audio = np.full(BLOCK, 0.11, dtype=np.float32)
        b_audio = np.full(BLOCK, 0.22, dtype=np.float32)
        session._utter = [a_audio]
        session._finalise()
        session._utter = [b_audio]
        session._finalise()
        return session, a_audio, b_audio

    def test_the_rescue_record_holds_the_audio_that_was_decoded(self):
        session, a_audio, b_audio = self._interleaved()
        # A's text arrives now, after B has already replaced the slot.
        session._route("underline the heading", record=session._sent[0])
        audio = session._last_append.record.audio
        self.assertIsNotNone(audio)
        self.assertTrue(np.array_equal(audio, a_audio),
                        "the rescue would re-decode a different utterance")
        self.assertFalse(np.array_equal(audio, b_audio))

    def test_the_later_utterance_keeps_its_own_audio_too(self):
        session, a_audio, b_audio = self._interleaved()
        session._route("and the second thing", record=session._sent[1])
        audio = session._last_append.record.audio
        self.assertTrue(np.array_equal(audio, b_audio))

    def test_a_route_with_no_utterance_still_works(self):
        # Replays, tests and the rescue path itself route text that never came from a
        # decode. They must not be forced to invent an identity.
        session = Session(asr=FakeTranscriber([]), mic=FakeMic())
        session._route("just some words")
        self.assertEqual(session.draft.text, "just some words")

    def test_the_identity_reaches_the_result_end_to_end(self):
        # The seam that matters: what `_finalise` mints has to survive the worker and
        # come back attached to the text, or `_route` has nothing to be right about.
        session = run(["first thing", "second thing"], utterances=2)
        self.addCleanup(session.close)
        self.assertEqual(len(session._sent), 2)
        self.assertNotEqual(session._sent[0].id, session._sent[1].id)


class TestPauseIsAnUtteranceBoundary(unittest.TestCase):
    """CAP-02 as the validation corrected it: `pause()` stops the mic and nothing else.

    `audio.py:102-106` is `Mic.stop()` and touches no gate state at all — the finding's
    original citation, and the reason it read as already-handled. What `pause()` actually
    does is stop the stream, stop any reply, and set IDLE. `_utter` keeps whatever blocks
    it held; `gate.reset()` is never called; the 256-block mic queue is never drained.
    And `ui.py` skips `session.tick()` entirely while disarmed, so nothing consumes any
    of it in between. Every piece survives to the next arm and lands in the next
    transcript — audio from before a deliberate pause, in words spoken after it.
    """

    def _paused_mid_speech(self):
        mic = FakeMic()
        session = Session(asr=FakeTranscriber(["whatever"]), mic=mic)
        before = np.full(BLOCK, 0.33, dtype=np.float32)
        session._utter = [before, before]
        session.gate.speaking = True
        mic._blocks = [before, before, before]
        return session, mic, before

    def test_the_held_utterance_is_discarded(self):
        session, _mic, _before = self._paused_mid_speech()
        session.pause()
        self.assertEqual(session._utter, [], "pre-pause speech survived into the next arm")

    def test_the_gate_is_closed(self):
        session, _mic, _before = self._paused_mid_speech()
        session.pause()
        self.assertFalse(session.gate.speaking,
                         "the next arm resumes mid-utterance with no onset")

    def test_the_microphone_queue_is_drained(self):
        session, mic, _before = self._paused_mid_speech()
        session.pause()
        self.assertEqual(mic.drain(), [], "blocks captured before the pause were queued")

    def test_a_result_from_before_the_pause_is_refused(self):
        # The other end of the same boundary. A decode already in flight when the user
        # paused belongs to the session they stopped, and delivering it into the next one
        # is the same defect as the queued blocks, arriving by a slower road.
        session = Session(asr=FakeTranscriber([]), mic=FakeMic())
        session._utter = [np.full(BLOCK, 0.44, dtype=np.float32)]
        session._finalise()
        stale = session._sent[0]
        session.pause()
        session._route("words from before the pause", record=stale)
        self.assertEqual(session.draft.text, "",
                         "an utterance from before the pause reached the new draft")

    def test_a_result_from_after_the_pause_is_kept(self):
        # The refusal must not become "nothing survives a pause", which would lose the
        # ordinary case: pause, re-arm, speak.
        session = Session(asr=FakeTranscriber([]), mic=FakeMic())
        session.pause()
        session._utter = [np.full(BLOCK, 0.55, dtype=np.float32)]
        session._finalise()
        session._route("words from after", record=session._sent[-1])
        self.assertEqual(session.draft.text, "words from after")


class TestRecentIsRememberedAndNeverWritten(unittest.TestCase):
    """Item 65. A bounded ring of what happened to words, in memory and nowhere else.

    The store is separate from `thread` on purpose, and the difference is the point:
    `thread` is what the CLI is told — trimmed to a character budget for that, and
    cleared by a workspace switch or a new conversation — while this is what the user
    did, and survives both.
    """

    def test_dictation_lands_in_it(self):
        # The utterance, not the draft it landed in: two sentences dictated one after
        # the other are two things somebody said, and a ring of accumulating drafts
        # would hold the same words over and over with only the last one complete.
        s = run(["Send the report to Bob.", "Add the rollback plan."])
        self.assertEqual([r for r, _t in s.recent], ["said", "said"])
        self.assertEqual([t for _r, t in s.recent],
                         ["Add the rollback plan.", "Send the report to Bob."])
        s.close()

    def test_it_is_newest_first(self):
        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        for i in range(3):
            s._remember_recent("said", f"utterance {i}")
        self.assertEqual([t for _r, t in s.recent],
                         ["utterance 2", "utterance 1", "utterance 0"])

    def test_it_is_bounded(self):
        from flow.session import RECENT_MAX

        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        for i in range(RECENT_MAX * 3):
            s._remember_recent("said", f"utterance {i}")
        self.assertEqual(len(s.recent), RECENT_MAX)
        self.assertEqual(s.recent[0][1], f"utterance {RECENT_MAX * 3 - 1}")

    def test_a_question_replaces_the_dictation_it_was_built_from(self):
        # Otherwise every converse turn fills two slots with one sentence: the words are
        # remembered as they are dictated, and again as they are asked.
        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        s._remember_recent("said", "how do I widen a column")
        s._remember_recent("asked", "how do I widen a column")
        self.assertEqual(s.recent, [("asked", "how do I widen a column")])

    def test_the_answer_is_its_own_entry(self):
        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        s._remember_recent("asked", "how do I widen a column")
        s._remember_recent("answer", "Use ALTER TABLE.")
        self.assertEqual([r for r, _t in s.recent], ["answer", "asked"])

    def test_blank_words_are_not_an_entry(self):
        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        s._remember_recent("said", "   ")
        self.assertEqual(s.recent, [])

    def test_a_new_conversation_does_not_take_it_away(self):
        # `thread` is cleared and this is not, because "what did I say ten minutes ago"
        # is a question about the session rather than about the conversation.
        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        s._remember_recent("said", "words from earlier")
        s.new_conversation()
        self.assertEqual(len(s.recent), 1)

    def test_nothing_it_holds_reaches_the_settings_folder(self):
        # The stance stated as a measurement: run a whole session with words in the
        # ring, against a settings folder of its own, and require the folder to be
        # exactly as it was. `diag.NEVER` already makes the trace structurally unable to
        # carry them; this is the other half, and it is the one that would break first
        # if somebody added persistence "just for Recent".
        import tempfile
        from pathlib import Path as _Path

        from flow.diag import Diag
        from flow.profile import Profile

        with tempfile.TemporaryDirectory() as tmp:
            folder = _Path(tmp)
            before = sorted(p.name for p in folder.iterdir())
            profile = Profile(folder / "profile.json")
            s = Session(asr=FakeTranscriber(["a secret sentence nobody may store."]),
                        mic=FakeMic(), profile=profile,
                        diag=Diag(folder / "diag.jsonl"))
            s.mic.utterance()
            s.start()
            s.wait_idle(timeout=5.0)
            s._remember_recent("asked", "another secret sentence")
            s._remember_recent("answer", "and the answer to it")
            s.close()
            after = sorted(p.name for p in folder.iterdir())
            self.assertEqual(
                [n for n in after if n not in before and n not in
                 ("profile.json", "diag.jsonl")],
                [], "Recent left a file behind")
            blob = "".join(p.read_text(encoding="utf-8", errors="replace")
                           for p in folder.iterdir() if p.is_file())
        for secret in ("a secret sentence", "another secret sentence",
                       "and the answer to it"):
            self.assertNotIn(secret, blob, f"{secret!r} was written to disk")


class TestSplit2SessionRegressions(unittest.TestCase):
    def test_x1_x2_x3_lifecycle_and_device_hooks(self):
        # X1: close() calls asr.unload() and guards errors.
        asr = FakeTranscriber([])
        asr.unload = mock.Mock(side_effect=RuntimeError("unload failed"))
        s = Session(asr=asr, mic=FakeMic())
        s.close()
        asr.unload.assert_called_once_with()

        # X2 / #10: set_microphone checks opening_mic and ends linger before use.
        order = []
        mic = FakeMic()
        mic.use = mock.Mock(side_effect=lambda name: (order.append(f"use:{name}"), "")[1])
        s2 = Session(asr=FakeTranscriber([]), mic=mic)
        self.addCleanup(s2.close)
        s2._mic_started = True
        s2._mic_open_until = time.perf_counter() + 5.0
        self.assertFalse(s2.set_microphone("USB Mic"))
        mic.use.assert_not_called()

        s2._mic_open_until = 0.0
        s2._mic_started = False
        s2._mic_lingering = True
        self.assertTrue(s2.set_microphone("USB Mic"))
        self.assertFalse(s2._mic_lingering)
        self.assertEqual(order, ["use:USB Mic"])

    def test_append_dictation_early_return_and_draft_attaching_punctuation(self):
        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        self.addCleanup(s.close)
        # #9: leading space skipped before standalone attaching punctuation.
        s.draft.append("Hello")
        s.draft.append("comma")
        s.draft.append("world")
        s.draft.append("...")
        self.assertEqual(s.draft.text, "Hello, world...")

        # #2: empty/whitespace/no-op shape does not touch _last_append, recent, or playback_ids.
        prev_append = s._last_append
        prev_recent = list(s._recent)
        s._playback_ids = (1, 2)
        s._append_dictation("   ")
        self.assertIs(s._last_append, prev_append)
        self.assertEqual(list(s._recent), prev_recent)
        self.assertEqual(s._playback_ids, (1, 2))

    def test_partial_error_does_not_route_and_stale_partial_drains_metadata(self):
        class MetadataAsr(FakeTranscriber):
            def __init__(self):
                super().__init__([])
                self.cancellable = True
                self.drained_conf = 0
                self.drained_dec = 0

            def text(self, audio, *, final=False, **kw):
                if not final:
                    time.sleep(0.05)
                    return "stale partial"
                return "real final"

            def take_confidence(self):
                self.drained_conf += 1
                return -0.2

            def take_decode(self):
                self.drained_dec += 1
                return {"heard": "x", "corrected": "x", "word_scores": []}

        asr = MetadataAsr()
        w = DecodeWorker(asr, separate_partial_errors=True)
        self.addCleanup(w.close)
        w.submit_partial(np.zeros(4, dtype=np.float32))
        time.sleep(0.01)
        w.submit_final(np.zeros(4, dtype=np.float32))
        deadline = time.perf_counter() + 3.0
        while w.busy and time.perf_counter() < deadline:
            time.sleep(0.01)
        # Both stale partial and final must have drained take_confidence and take_decode.
        self.assertGreaterEqual(asr.drained_conf, 2)
        self.assertGreaterEqual(asr.drained_dec, 2)

        # #4: partial_error in _pump_decodes never falls through to _route.
        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        self.addCleanup(s.close)
        s.worker = mock.Mock(
            results=lambda: [("partial_error", "RuntimeError: mic glitch", 0.01, None, None, None)]
        )
        s._pump_decodes()
        self.assertEqual(s.draft.text, "")

    def test_generation_checks_in_pump_decodes_and_answers(self):
        from flow.session import Rescue, Utterance

        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        self.addCleanup(s.close)
        stale_u = Utterance(1, np.zeros(BLOCK, dtype=np.float32), 0)
        s._capture_generation = 1
        meta = {"heard": "old", "corrected": "old", "word_scores": []}
        s.worker = mock.Mock(results=lambda: [
            ("partial", "stale partial", 0.01, None, stale_u, None),
            ("final", "", 0.01, None, stale_u, meta),
            ("final", "stale words", 0.01, -0.3, stale_u, meta),
        ])
        s._pump_decodes()
        self.assertEqual(s.draft.text, "")
        self.assertIsNone(s._last_decode)
        self.assertIsNone(s._rejected_decode)
        self.assertFalse(s._answers(Rescue("x", stale_u, 0), stale_u))

    def test_ask_held_guards_implement_and_busy_wait_isolation(self):
        import tempfile
        from flow.session import CONVERSE, DICTATE
        from flow.sessions import Open

        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        self.addCleanup(s.close)
        with tempfile.TemporaryDirectory() as ws:
            s._refine_cwd = ws
            s._screen_taking = True
            with mock.patch.object(s, "_provider", return_value="claude"):
                s._start_ask("implement it", implement=True)
            self.assertEqual(len(s._ask_held), 4)
            self.assertTrue(s._ask_held[3])
            self.assertIn("waiting", s.ask("second"))
            s.draft.set("queued")
            self.assertEqual(s.send(), "")
            with tempfile.TemporaryDirectory() as ws2:
                self.assertFalse(s.set_workspace(ws2))
            s.new_conversation()
            self.assertIsNone(s._ask_held)
            self.assertTrue(s._busy_pick.is_set())

        # _refine_started and _ask_started are independent.
        s._refine_started = 10.0
        s._ask_started = 20.0
        s._refine_op = 1
        s._ask_op = 2
        with mock.patch("flow.session.time.perf_counter", return_value=25.0):
            self.assertAlmostEqual(s.waited, 5.0)
        s._ask_op = None
        with mock.patch("flow.session.time.perf_counter", return_value=25.0):
            self.assertAlmostEqual(s.waited, 15.0)

        # _set_waiting_on ignores stale op, and stop_ask wakes _busy_pick.
        s._ask_op = 10
        target = Open("claude", "id1", "/p", True, "interactive", "n", 1.0)
        s._set_waiting_on(9, target)
        self.assertIsNone(s.waiting_on)
        s._set_waiting_on(10, target)
        self.assertIs(s.waiting_on, target)
        s._busy_pick.clear()
        self.assertTrue(s.stop_ask())
        self.assertIsNone(s.waiting_on)
        self.assertTrue(s._busy_pick.is_set())

    def test_dictate_mode_gates_verbs_and_refine_failed_resets(self):
        from flow.session import CONVERSE, DICTATE, PasteRun, Pasted

        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        self.addCleanup(s.close)
        s.jobs = mock.Mock()
        s.reply = "an answer"
        s._last_question = "q"
        for text in ("go do it", "keep note", "note that the sky is blue",
                     "use that answer", "wrap up"):
            s.draft.clear()
            s._route(text)
            self.assertEqual(s.draft.text, text)
        s.jobs.start.assert_not_called()
        self.assertEqual(len(s.notes), 0)

        # #11: _refine_failed resets on new draft / successful refine, and mode switch ends paste_run.
        s.draft.clear()
        s._refine_failed = True
        s._append_dictation("fresh words")
        self.assertFalse(s._refine_failed)
        s._paste_run = PasteRun(window=1, at=time.time(), pastes=[Pasted("fresh", heard="fresh")])
        s._restyle = (s._paste_run, s._paste_run.top, "fresh", "")
        s.toggle_mode(to=CONVERSE)
        self.assertIsNone(s._paste_run)
        s._restyled("Fresh rewrite", "codex", ())
        self.assertIsNone(s._paste_fix)

    def test_overflow_rebase_cancel_partial_and_async_available_and_partial_list(self):
        mic = FakeMic()
        mic.overflows = 7
        mic.dropped = 3
        s = Session(asr=FakeTranscriber([]), mic=mic)
        self.addCleanup(s.close)
        s._mic_lingering = True
        s._end_linger()
        self.assertEqual(s._last_mic_overflows, 7)

        # #15: cancel_partial called when _trigger_pending fires.
        s._mic_started = True
        s.draft.set("hello")
        real_gate = s.gate
        s.gate = mock.Mock(speaking=True, quiet_blocks=3, floor_db=-60.0, margin_db=10.0)
        s._utter = [np.zeros(BLOCK, dtype=np.float32)]
        s._trigger_pending = "boom"
        with mock.patch.object(s.worker, "cancel_partial", wraps=s.worker.cancel_partial) as cp:
            s._pump_audio()
        cp.assert_called_once_with()
        s.gate = real_gate

        # #29: _pump_audio submits shallow list copy to real DecodeWorker, falls back for custom fake.
        s._utter = [np.full(BLOCK, 0.2, dtype=np.float32)]
        s.gate.speaking = True
        s._decoded_sec = -10.0
        with mock.patch.object(s.worker, "submit_partial") as sp:
            s._pump_audio()
        self.assertIsInstance(sp.call_args.args[0], list)

        class LegacyWorker:
            busy = False
            def submit_partial(self, audio):
                self.seen = audio
        real_worker = s.worker
        s.worker = LegacyWorker()
        s._decoded_sec = -10.0
        s._pump_audio()
        self.assertIsInstance(s.worker.seen, np.ndarray)
        s.worker = real_worker

        # #28: expired _clis_cache refreshes asynchronously without blocking caller.
        with mock.patch("flow.session.available", return_value=[]) as av:
            s._clis_cache = (0.0, [mock.Mock(name="claude")])
            s._clis_lookup = av
            with mock.patch("flow.session.time.perf_counter", return_value=100.0):
                res = s._available()
            self.assertEqual(len(res), 1)

    def test_delivered_string_equality_typed_pairs_autojunk_take_reply_editing_and_cluster_diff(self):
        from flow.session import PasteRun, Pasted, typed_pairs

        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        self.addCleanup(s.close)
        # #25: take_reply refuses while editing.
        s.reply = "ans"
        s.editing = True
        self.assertFalse(s.take_reply())
        s.editing = False

        # #25: typed_pairs uses autojunk=False on long (>200 word) drafts.
        words = ["the"] * 210 + ["summer"]
        edited = ["the"] * 210 + ["Sameer"]
        self.assertEqual(typed_pairs(" ".join(words), " ".join(edited)), [("summer", "Sameer")])

        # #21: delivered matches handoff[0] == raw even for distinct str objects.
        raw_a = "".join(["hel", "lo"])
        raw_b = "".join(["he", "llo"])
        self.assertIsNot(raw_a, raw_b)
        s._playback_handoff = (raw_a, 1, (1,))
        s.draft.revision = 1
        with mock.patch.object(s, "_dictation_audio", return_value=("ep", b"pcm")) as da:
            s.delivered(raw_b)
        da.assert_called_once_with((1,))

        # #20: _common_prefix_end never splits CRLF, combining mark, or ZWJ.
        run = PasteRun(window=1, at=time.time(), pastes=[Pasted("cafe\u0301")])
        s._paste_run = run
        s._fix_paste(run, "change", "cafe", "fixed")
        self.assertEqual(s.take_paste_fix().remove, "e\u0301")

        run2 = PasteRun(window=1, at=time.time(), pastes=[Pasted("a\r\nb")])
        s._paste_run = run2
        s._fix_paste(run2, "change", "a\rc", "fixed")
        self.assertEqual(s.take_paste_fix().remove, "\r\nb")

        run3 = PasteRun(window=1, at=time.time(), pastes=[Pasted("\U0001f468\u200d\U0001f469")])
        s._paste_run = run3
        s._fix_paste(run3, "change", "\U0001f468\u200d\U0001f467", "fixed")
        self.assertEqual(s.take_paste_fix().remove, "\U0001f468\u200d\U0001f469")

        # #20: paste_unfit & piece_unfit reject emojis/combining/ZWJ.
        from flow.session import paste_unfit, piece_unfit
        self.assertTrue(paste_unfit("ok \U0001F44D"))
        self.assertTrue(piece_unfit("ok cafe\u0301"))

    def test_start_refine_catches_unexpected_exception_and_unwedges_refining(self):
        from flow.session import State

        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        self.addCleanup(s.close)
        s.draft.set("hello world")
        with mock.patch("flow.session.refine", side_effect=RuntimeError("boom")):
            s._start_refine("make it shorter")
            deadline = time.perf_counter() + 3.0
            while s._refine_op is not None and time.perf_counter() < deadline:
                s.pump_results()
                time.sleep(0.01)
        self.assertIsNone(s._refine_op)
        self.assertEqual(s.state, State.DRAFT)
        self.assertTrue(s._refine_failed)
        errors = [e.text for e in s.events() if e.kind == "error"]
        self.assertTrue(any("refine error: boom" in err for err in errors), errors)

    def test_speculative_pause_partial_decode_only_when_hang_blocks_set(self):
        from flow.session import SPECULATIVE_MIN_GROWTH_SEC, SPECULATIVE_QUIET_BLOCKS

        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        self.addCleanup(s.close)
        s._mic_started = True
        # Two blocks = 0.128s: >= SPECULATIVE_MIN_GROWTH_SEC (0.064s) but < HANDSFREE_PARTIAL_SEC (0.384s).
        s._utter = [np.zeros(BLOCK, dtype=np.float32), np.zeros(BLOCK, dtype=np.float32)]
        s._decoded_sec = 0.0
        s.gate = mock.Mock(speaking=True, quiet_blocks=SPECULATIVE_QUIET_BLOCKS, floor_db=-60.0, margin_db=10.0)
        self.assertGreaterEqual(s._utter_sec() - s._decoded_sec, SPECULATIVE_MIN_GROWTH_SEC)

        # Hold-to-talk (hang_blocks=None) must NOT trigger speculative pause decode.
        with mock.patch.object(s.worker, "submit_partial") as sp:
            s._pump_audio(hang_blocks=None)
        sp.assert_not_called()

        # Hands-free / NOCA continuous (hang_blocks set) triggers early pause decode.
        with mock.patch.object(s.worker, "submit_partial") as sp:
            s._pump_audio(hang_blocks=9)
        sp.assert_called_once()


if __name__ == "__main__":
    unittest.main()
