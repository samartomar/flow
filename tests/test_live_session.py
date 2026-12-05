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
        self.assertEqual(self.voice.results, ["Result from claude: There are 7 files."])
        self.assertEqual(self.s.reply, "There are 7 files.", "and it is on the card")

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
