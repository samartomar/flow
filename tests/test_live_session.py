"""The live voice inside a session (decisions.md 2026-12-04, "Companions").

`tests/test_live.py` covers the conversation with codex's voice; this is Flow's side of
it: when the voice runs, what reaches it, what Flow still does itself, and that a task
the voice hands over is asked of the agent and answered back to the voice. `Live` here
is a fake that records.
"""

import unittest
from unittest import mock

import numpy as np

import flow.live as live
import flow.session as session
from flow.session import CONVERSE, DICTATE, Session
from test_ask_stream import FakeAsr, FakeMic


class FakeLive:
    made = []

    def __init__(self, on_event, **_kw):
        self.on_event = on_event
        self.fed, self.results, self.hushes = [], [], 0
        self.started = self.stopped = False
        self.talking = False
        FakeLive.made.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def feed(self, blocks):
        self.fed.extend(blocks)

    def hush(self):
        self.hushes += 1

    def result(self, text):
        self.results.append(text)

    def release_speaker(self):
        Order.log.append("speaker closed")

    def reopen_speaker(self):
        Order.log.append("speaker reopened")


class Order:
    log = []


class ResettingMic(FakeMic):
    """A microphone that resets PortAudio, as the real one does on every arm."""

    def refresh(self):
        Order.log.append("portaudio reset")
        return True

    def restart(self):
        self.stop()
        self.refresh()
        self.start()


class LiveSession(unittest.TestCase):
    def setUp(self):
        FakeLive.made = []
        for target, value in (("flow.session.live.Live", FakeLive),
                              ("flow.session.live.available", lambda: "")):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.s = Session(asr=FakeAsr(), mic=FakeMic())
        self.addCleanup(self.s.close)
        self.s.live_voice = True

    def notes(self):
        return [e.text for e in self.s.events() if e.kind == "note"]

    def ask_mode(self):
        self.s.toggle_mode(to=CONVERSE)
        return FakeLive.made[-1]


class TestTheSpeakerSurvivesResets(unittest.TestCase):
    """Measured: Flow resets PortAudio on every arm, which frees every open stream, so
    the voice's speaker was dead from the first press and nothing was ever heard."""

    def setUp(self):
        FakeLive.made, Order.log = [], []
        for target, value in (("flow.session.live.Live", FakeLive),
                              ("flow.session.live.available", lambda: "")):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.s = Session(asr=FakeAsr(), mic=ResettingMic())
        self.addCleanup(self.s.close)
        self.s.live_voice = True
        self.s.toggle_mode(to=CONVERSE)

    def test_a_press_closes_the_voices_speaker_around_the_reset(self):
        Order.log = []
        self.s.talk_start()
        self.assertEqual(Order.log, ["speaker closed", "portaudio reset", "speaker reopened"])

    def test_a_microphone_recovery_does_too(self):
        Order.log = []
        self.s._retry_device()
        self.assertEqual(Order.log, ["speaker closed", "portaudio reset", "speaker reopened"])

    def test_without_the_voice_the_reset_is_as_before(self):
        self.s._end_live()
        Order.log = []
        self.s._retry_device()
        self.assertEqual(Order.log, ["portaudio reset"])


class TestWhenItRuns(LiveSession):
    def test_it_connects_when_ask_opens(self):
        voice = self.ask_mode()
        self.assertTrue(voice.started)
        self.assertTrue(any("goes to OpenAI as audio" in n for n in self.notes()),
                        "said every time it connects")

    def test_it_stays_connected_a_while_after_ask_closes_and_then_hangs_up(self):
        voice = self.ask_mode()
        self.s.toggle_mode(to=DICTATE)
        self.s.pump_results()
        self.assertFalse(voice.stopped, "back to Ask soon costs no connect")
        self.assertFalse(self.s._live_on(), "but it hears nothing outside Ask")
        self.s.toggle_mode(to=CONVERSE)
        self.assertIs(self.s.live, voice)
        self.assertEqual(len(FakeLive.made), 1)
        self.s.toggle_mode(to=DICTATE)
        with mock.patch("flow.session.time.monotonic",
                        return_value=self.s._live_until + 1):
            self.s.pump_results()
        self.assertTrue(voice.stopped)
        self.assertIsNone(self.s.live)

    def test_off_means_flows_own_voice_as_before(self):
        self.s.live_voice = False
        self.s.toggle_mode(to=CONVERSE)
        self.assertEqual(FakeLive.made, [])

    def test_quitting_hangs_up(self):
        voice = self.ask_mode()
        self.s.close()
        self.assertTrue(voice.stopped)

    def test_the_switch_is_refused_aloud_where_it_cannot_run(self):
        self.s.live_voice = False
        with mock.patch("flow.session.live.available", return_value="needs the live extra"):
            self.assertFalse(self.s.set_live_voice(True))
        self.assertFalse(self.s.live_voice)
        self.assertIn("needs the live extra", self.notes())

    def test_the_switch_is_remembered_and_takes_effect_in_ask(self):
        self.s.live_voice = False
        self.s.profile = mock.Mock(live_voice=False)
        self.s.toggle_mode(to=CONVERSE)
        self.assertTrue(self.s.set_live_voice(True))
        self.assertTrue(self.s.profile.live_voice)
        self.assertTrue(FakeLive.made[-1].started)
        self.assertTrue(self.s.set_live_voice(False))
        self.assertTrue(FakeLive.made[-1].stopped)

    def test_a_conversation_that_ends_by_itself_says_why_and_the_next_hold_reconnects(self):
        voice = self.ask_mode()
        self.s._live_event(voice, "closed", "quota reached")
        self.assertIsNone(self.s.live)
        self.assertTrue(any("quota reached" in n for n in self.notes()))
        self.s.talk_start()
        self.assertIsNot(self.s.live, None)
        self.assertIsNot(FakeLive.made[-1], voice)


class TestWhatReachesIt(LiveSession):
    def setUp(self):
        super().setUp()
        self.voice = self.ask_mode()
        self.s._mic_started = True
        self.block = np.zeros(320, np.float32)

    def test_the_microphone_goes_to_the_voice(self):
        self.s.mic.drain = lambda: [self.block]
        self.s._pump_audio()
        self.assertEqual(len(self.voice.fed), 1)

    def test_while_it_talks_only_a_hold_reaches_it(self):
        self.voice.talking = True
        self.s.mic.drain = lambda: [self.block]
        self.s._pump_audio()
        self.assertEqual(self.voice.fed, [], "it would hear itself")
        self.s._holding = True
        self.s._pump_audio()
        self.assertEqual(len(self.voice.fed), 1)

    def test_a_press_stops_it_talking(self):
        self.s.talk_start()
        self.assertEqual(self.voice.hushes, 1)
        self.assertTrue(self.s._holding)
        self.s.talk_end()
        self.assertFalse(self.s._holding)


class TestAHoldIsOneTurn(LiveSession):
    """Found by the owner, 2026-12-05: "it answered the latest part of my message but
    missed the first part". The voice ends a turn on a pause it hears, so a breath in
    the middle of a held question sent the first half to the agent on its own. While
    the keys are down, a pause reaches the voice cut short."""

    SPEECH = np.full(1024, 0.1, np.float32)
    PAUSE = np.full(1024, 1e-5, np.float32)

    def setUp(self):
        super().setUp()
        self.voice = self.ask_mode()
        self.s._mic_started = True

    def say(self, *blocks):
        self.s.mic.drain = lambda: list(blocks)
        self.s._pump_audio()

    def quiet_heard(self):
        return sum(b.size for b in self.voice.fed if abs(b).max() < 0.01)

    def test_a_long_pause_in_a_hold_reaches_the_voice_short(self):
        self.s._holding = True
        self.say(*[self.SPEECH] * 5, *[self.PAUSE] * 30, *[self.SPEECH] * 5)
        self.assertEqual(sum(1 for b in self.voice.fed if abs(b).max() >= 0.01), 10,
                         "every word is heard")
        self.assertLessEqual(self.quiet_heard(),
                             session.HOLD_PAUSE_SEC * session.SAMPLE_RATE + 1024)
        self.assertGreater(self.quiet_heard(), 0, "a pause still sounds like one")

    def test_a_short_pause_is_left_as_it_is(self):
        self.s._holding = True
        self.say(self.SPEECH, *[self.PAUSE] * 3, self.SPEECH)
        self.assertEqual(len(self.voice.fed), 5)

    def test_talking_freely_the_voice_hears_every_pause(self):
        # No keys down, so a pause is how you tell it you have finished.
        self.say(self.SPEECH, *[self.PAUSE] * 30)
        self.assertEqual(len(self.voice.fed), 31)

    def test_each_hold_starts_with_no_pause_counted(self):
        self.s._holding = True
        self.say(*[self.PAUSE] * 30)
        self.s._holding = False
        self.s.talk_start()
        before = len(self.voice.fed)
        self.say(*[self.PAUSE] * 2)
        self.assertEqual(len(self.voice.fed) - before, 2)


class TestTalkingFreely(LiveSession):
    """A tap of the Ask keys with the live voice on: the microphone stays open in Ask, so
    you talk with the voice instead of holding keys for every sentence. The owner's
    words: Ask "suppose to listen, interrupt and whole nine yard"."""

    def setUp(self):
        super().setUp()
        self.voice = self.ask_mode()
        self.block = np.zeros(320, np.float32)
        self.s.mic.drain = lambda: [self.block]

    def test_a_tap_opens_the_microphone_and_says_how_to_stop(self):
        self.assertTrue(self.s.toggle_free_talk())
        self.assertTrue(self.s.free_talk)
        self.assertTrue(self.s._mic_started, "armed, not borrowed for a hold")
        self.assertTrue(any("talking freely" in n for n in self.notes()))

    def test_the_voice_hears_you_with_no_keys_down(self):
        self.s.toggle_free_talk()
        self.s._pump_audio()
        self.assertEqual(len(self.voice.fed), 1)

    def test_while_it_talks_it_still_does_not_hear_itself(self):
        self.s.toggle_free_talk()
        self.voice.talking = True
        self.s._pump_audio()
        self.assertEqual(self.voice.fed, [], "no echo cancellation: a press cuts in")

    def test_a_room_the_gate_hears_never_silences_it(self):
        # Found by the owner: "did not speak back to me, no sound". A rule that hushed
        # the voice when it began over an open gate cut off every answer, because in a
        # room the gate hears it is open nearly all the time.
        self.s.toggle_free_talk()
        self.s.gate.speaking = True
        self.voice.talking = True
        for _ in range(5):
            self.s._pump_audio()
            self.s.gate.speaking = True
        self.assertEqual(self.voice.hushes, 0)
        self.assertEqual(self.voice.fed, [], "and it still does not hear itself")

    def test_a_hold_in_the_middle_leaves_the_microphone_open(self):
        self.s.toggle_free_talk()
        self.s.talk_start()
        self.assertEqual(self.voice.hushes, 1, "a press still cuts the voice off")
        self.s.talk_end()
        self.assertTrue(self.s._mic_started)
        self.assertTrue(self.s.free_talk)

    def test_a_second_tap_closes_it(self):
        self.s.toggle_free_talk()
        self.assertFalse(self.s.toggle_free_talk())
        self.assertFalse(self.s.free_talk)
        self.assertFalse(self.s._mic_started)
        self.assertIn("free talk", [e.text for e in self.s.events() if e.kind == "disarm"])

    def test_the_tap_as_the_keys_send_it_still_opens_it(self):
        # A quick press is a hold too: ask, ask-end, then the tap.
        self.s.talk_start()
        self.s.talk_end()
        self.assertTrue(self.s.toggle_free_talk())
        self.assertTrue(self.s._mic_started)

    def test_without_the_live_voice_a_tap_does_nothing(self):
        self.s.set_live_voice(False)
        self.s.events()
        self.assertFalse(self.s.toggle_free_talk())
        self.assertFalse(self.s._mic_started, "a brushed key never opens the microphone")
        self.assertEqual(self.notes(), [])

    def test_outside_ask_a_tap_does_nothing(self):
        self.s.toggle_mode(to=DICTATE)
        self.assertFalse(self.s.toggle_free_talk())
        self.assertFalse(self.s._mic_started)

    def test_leaving_ask_ends_it(self):
        self.s.toggle_free_talk()
        self.s.toggle_mode(to=DICTATE)
        self.assertFalse(self.s.free_talk)
        self.assertFalse(self.s._mic_started)

    def test_leaving_ask_mid_hold_keeps_the_hold(self):
        # The talk keys pressed from Ask dictate, and the pill leaves Ask mid-hold.
        self.s.toggle_free_talk()
        self.s.talk_start()
        self.s.toggle_mode(to=DICTATE)
        self.assertFalse(self.s.free_talk)
        self.assertTrue(self.s._mic_started, "the hold is still talking")
        self.s.talk_end()
        self.assertFalse(self.s._mic_started, "and its release closes it, as a hold's does")

    def test_turning_the_voice_off_ends_it(self):
        self.s.toggle_free_talk()
        self.s.set_live_voice(False)
        self.assertFalse(self.s.free_talk)
        self.assertFalse(self.s._mic_started)

    def test_the_voice_hanging_up_ends_it_and_says_so(self):
        self.s.toggle_free_talk()
        self.s._live_event(self.voice, "closed", "network")
        self.assertFalse(self.s.free_talk)
        self.assertFalse(self.s._mic_started)

    def test_two_minutes_of_silence_ends_it(self):
        from flow import session as session_mod

        self.s.toggle_free_talk()
        later = self.s._free_heard_at + session_mod.FREE_TALK_IDLE_SEC + 1
        with mock.patch("flow.session.time.monotonic", return_value=later):
            self.s.pump_results()
        self.assertFalse(self.s.free_talk)
        self.assertTrue(any("two minutes" in n for n in self.notes()))

    def test_the_voice_talking_is_not_silence(self):
        from flow import session as session_mod

        self.s.toggle_free_talk()
        self.voice.talking = True
        later = self.s._free_heard_at + session_mod.FREE_TALK_IDLE_SEC + 1
        with mock.patch("flow.session.time.monotonic", return_value=later):
            self.s.pump_results()
        self.assertTrue(self.s.free_talk)

    def test_what_you_say_is_the_voices(self):
        self.s.toggle_free_talk()
        self.s._route("what does the fallback key do")
        self.assertEqual(self.s.draft.text, "")


class TestWhatFlowStillDoes(LiveSession):
    def setUp(self):
        super().setUp()
        self.voice = self.ask_mode()

    def test_what_you_say_is_the_voices_not_the_drafts(self):
        self.s._route("what does the fallback key do")
        self.assertEqual(self.s.draft.text, "")
        self.assertIsNone(self.s._ask_op, "the voice decides whether to hand it over")

    def test_flows_own_commands_still_work_and_the_voice_keeps_quiet_about_them(self):
        with mock.patch.object(self.s, "hand_off") as hand_off:
            self.s._route("go do it")
        hand_off.assert_called_once()
        self.assertEqual(self.voice.hushes, 1)


class TestATaskHandedOver(LiveSession):
    def setUp(self):
        super().setUp()
        self.voice = self.ask_mode()
        self.asked = []

        def fake_ask(question, **kw):
            self.asked.append(question)
            return ("There are 7 files.", "claude (claude-agent-acp)")

        patch = mock.patch("flow.session.ask", side_effect=fake_ask)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_agent_is_asked_and_the_voice_says_its_answer(self):
        self.s._live_event(self.voice, "task", "Count the files in the working folder")
        self.assertTrue(self.s.wait_idle(5))
        self.assertTrue(self.asked[0].startswith("Count the files in the working folder"))
        self.assertEqual(len(self.voice.results), 1)
        self.assertIn("Result from claude: There are 7 files.", self.voice.results[0])
        self.assertEqual(self.s.reply, "There are 7 files.", "and it is on the card")

    def test_the_voice_hears_the_question_with_the_answer_and_says_every_part(self):
        # Found by the owner, 2026-12-05: asked about the project and the screen, the
        # agent answered both, and the voice folded the first into the second ("On your
        # screen is Flow, a voice companion...") - so only the last part seemed answered.
        asked = "Tell me about this project. And what do you see on the screen?"
        self.s._live_event(self.voice, "task", asked)
        self.assertTrue(self.s.wait_idle(5))
        said = self.voice.results[0]
        self.assertIn(asked, said)
        self.assertIn("every part", said)

    def test_flows_own_voice_does_not_read_it_too(self):
        self.s.speaker = mock.Mock(speaking=False)
        self.s._live_event(self.voice, "task", "Count the files")
        self.assertTrue(self.s.wait_idle(5))
        self.s.speaker.say.assert_not_called()

    def test_a_failed_ask_is_said_by_the_voice(self):
        with mock.patch("flow.session.ask", return_value=(None, "claude timed out")):
            self.s._live_event(self.voice, "task", "Count the files")
            self.assertTrue(self.s.wait_idle(5))
        self.assertIn("claude timed out", self.voice.results[0])

    def test_the_card_keeps_the_agents_answer_while_the_voice_retells_it(self):
        self.s._live_event(self.voice, "task", "Count the files")
        self.assertTrue(self.s.wait_idle(5))
        self.s.events()
        self.s._live_event(self.voice, "saying", "Seven files, it says.")
        self.assertNotIn("reply_partial", [e.kind for e in self.s.events()])
        self.s._live_event(self.voice, "heard", "thanks, and how are you")
        self.s._live_event(self.voice, "saying", "Good, thanks.")
        self.assertIn("reply_partial", [e.kind for e in self.s.events()])

    def test_small_talk_is_shown_as_the_voice_says_it(self):
        self.s._live_event(self.voice, "saying", "Four.")
        self.assertIn(("reply_partial", "Four."),
                      [(e.kind, e.text) for e in self.s.events()])

    def test_words_from_a_conversation_already_ended_are_ignored(self):
        old = self.voice
        self.s.set_live_voice(False)
        self.s.live_voice = True
        self.s.toggle_mode(to=DICTATE)
        self.s.toggle_mode(to=CONVERSE)
        self.assertIsNot(self.s.live, old)
        self.s._live_event(old, "task", "Count the files")
        self.assertEqual(self.asked, [])

    def test_half_duplex_guards_block_live_during_editing_or_tts_and_finalise_on_talk(self):
        self.s._mic_started = True
        block = np.full(320, 0.2, np.float32)

        # Editing blocks feeding OpenAI Live.
        self.s.editing = True
        self.s.mic.drain = lambda: [block]
        self.s._pump_audio()
        self.assertEqual(self.voice.fed, [])
        self.s.editing = False

        # Local TTS speaker blocks feeding OpenAI Live.
        self.s.speaker = mock.Mock(speaking=True)
        self.s.mic.drain = lambda: [block]
        self.s._pump_audio()
        self.assertEqual(self.voice.fed, [])
        self.s.speaker = None

        # live.talking flipping mid-utterance finalises buffered speech before gate.reset().
        self.s._utter = [block]
        self.s.gate.speaking = True
        self.voice.talking = True
        self.s.mic.drain = lambda: []
        with mock.patch.object(self.s, "_finalise", wraps=self.s._finalise) as fin:
            self.s._pump_audio()
        fin.assert_called_once()
        self.assertFalse(self.s.gate.speaking)

    def test_live_task_is_guarded_when_ask_is_in_flight(self):
        gate = __import__("threading").Event()
        self.addCleanup(gate.set)

        def slow_ask(q, **kw):
            gate.wait(3)
            return ("First.", "claude")

        with mock.patch("flow.session.ask", side_effect=slow_ask):
            self.s._live_event(self.voice, "task", "First task")
            op = self.s._ask_op
            self.assertIsNotNone(op)
            self.s._live_event(self.voice, "task", "Second task")
            self.assertEqual(self.s._ask_op, op)
            gate.set()
            self.assertTrue(self.s.wait_idle(5))


class TestTheProfile(unittest.TestCase):
    def test_off_by_default_and_kept(self):
        import tempfile
        from pathlib import Path

        from flow.profile import Profile
        path = Path(tempfile.mkdtemp(prefix="flow-live-")) / "profile.json"
        p = Profile(path)
        self.assertFalse(p.live_voice)
        p.live_voice = True
        p.save()
        self.assertTrue(Profile(path).live_voice)


if __name__ == "__main__":
    unittest.main()
