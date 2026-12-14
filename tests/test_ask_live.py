"""Opt-in local Ask Live uses the normal agent and cannot claim progress from speech."""
import unittest
import threading
from unittest.mock import Mock, patch

from flow.ask_live import AskLive
from flow.flow_window import FlowWindow
from test_ask_stream import session, pump


class Capture:
    def __init__(self):
        self.events = []
        self.closed = False
        self.muted = False

    def start(self):
        self.events.append(("ready", ""))

    def stop(self):
        self.closed = True

    def poll(self):
        out, self.events = self.events, []
        return out

    def playback(self, active):
        self.muted = active


class AskLiveTest(unittest.TestCase):
    def setUp(self):
        self.s = s = session()
        self.addCleanup(s.close)
        s.profile = Mock(ask_live_enabled=True, ask_live_voice=None)
        self.window = FlowWindow(s, Mock())
        s.flow_window = self.window
        self.window.open("conversation")
        self.enterContext(patch.object(s, "_provider", return_value="local"))
        self.capture = Capture()
        self.voice = Mock(busy=False, playing=False)
        self.live = s.ask_live = AskLive(s, self.window, capture_factory=Mock(return_value=self.capture),
                                         speech_factory=Mock(return_value=self.voice))

    def begin(self):
        self.live.toggle()
        self.live.tick()
        self.assertTrue(self.live.enabled, self.live.status)
        self.assertTrue(self.s.mic_on_loan)

    def say(self, text):
        self.capture.events.append(("text", text))
        self.live.tick()

    def test_explicit_ownership_and_release(self):
        self.assertFalse(self.live.enabled)
        self.begin()
        self.assertFalse(self.s.set_microphone(None))
        self.assertTrue(self.s._engine_busy())
        self.live.toggle()
        self.assertTrue(self.capture.closed)
        self.assertFalse(self.s.mic_on_loan)
        self.voice.close.assert_called_once()
        self.assertFalse(self.live.enabled)

    def test_other_mic_owner_never_disturbed(self):
        self.s.lend_mic("Another task")
        self.live.toggle()
        self.assertFalse(self.live.enabled)
        self.assertEqual(self.s.mic_on_loan, "Another task")

    def test_local_small_talk_progress_and_followup_while_actual_ask_runs(self):
        release = threading.Event()
        self.addCleanup(release.set)
        def work(q, **kw):
            release.wait(3)
            return "The result is eight.", "local"
        self.begin()
        with patch("flow.session.ask", side_effect=work) as agent:
            self.say("Hello!")
            self.voice.speak.assert_called_with("Hello!", social=True)
            self.say("Are you done?")
            self.assertNotIn("working", self.voice.speak.call_args.args[0])
            self.say("What is four plus four?")
            self.assertFalse(self.s.asking)
            self.say("Ask Flow!")
            self.assertTrue(self.s.asking)
            self.say("Any updates?")
            self.voice.speak.assert_called_with("Still working on it.")
            self.say("Explain that result.")
            self.assertIn("Explain", self.live.draft)
            self.assertFalse(self.live.handoff())
            release.set()
            pump(self.s, lambda ev: not self.s.asking)
            self.live.tick()
            agent.assert_called_once()
            self.assertTrue(self.live.handoff())
            pump(self.s, lambda ev: not self.s.asking)
            self.live.tick()
            self.assertEqual(len(agent.call_args_list), 2)
            self.assertIn("Explain that result.", agent.call_args.args[0])
            self.assertEqual(self.s.reply, "The result is eight.")
            self.assertEqual(self.live.draft, "")
            self.voice.speak.assert_called_with(self.s.reply)

    def test_late_reply_after_stop_cannot_speak_or_dispatch_draft(self):
        self.begin()
        with patch("flow.session.ask", return_value=("Late answer", "local")) as agent:
            self.say("Find the bug")
            self.assertTrue(self.live.handoff())
            self.say("And fix it")
            self.live.stop()
            self.voice.reset_mock()
            pump(self.s, lambda ev: not self.s.asking)
            self.live.tick()
            agent.assert_called_once()
            self.voice.speak.assert_not_called()
            self.assertEqual(self.live.draft, "")

    def test_speaker_feedback_and_interrupt(self):
        self.begin()
        self.voice.playing = self.voice.busy = True
        self.live.tick()
        self.assertTrue(self.capture.muted)
        self.live.interrupt()
        self.voice.stop.assert_called_once()

    def test_failed_input_and_exit_release_the_mic(self):
        self.begin()
        self.capture.events.append(("error", "Input disconnected"))
        self.live.tick()
        self.assertFalse(self.s.mic_on_loan)
        self.assertFalse(self.live.enabled)
        self.assertIn("disconnected", self.live.status)

    def test_quiet_mic_recovers_on_speech(self):
        self.begin()
        self.capture.events.append(("quiet", "Very quiet input"))
        self.live.tick()
        self.assertIn("quiet", self.live.status)
        self.capture.events.append(("speech", ""))
        self.live.tick()
        self.assertEqual(self.live.status, "Hearing you…")
        self.capture.events.append(("empty", ""))
        self.live.tick()
        self.assertIn("repeat", self.live.status)

    def test_quiet_first_words_use_the_mac_calibration(self):
        from flow.live_capture import LiveCapture
        from test_live_capture import FakeMic, QUIET

        mic = FakeMic()
        self.live._capture_factory = LiveCapture
        self.s.profile = Mock(calibrated=True, floor_db=-69.8, ask_live_enabled=True)
        self.s.profile.margin_db.return_value = 11.9
        with patch("flow.live_capture.Mic", return_value=mic):
            self.begin()
            mic.blocks = [QUIET + 10 ** (-52 / 20)] * 6
            self.live.tick()
            self.assertEqual(self.live.status, "Hearing you…")

    def test_shutdown(self):
        self.begin()
        self.s.close()
        self.assertTrue(self.capture.closed)
        self.voice.close.assert_called_once()

    def test_regular_speaker_also_blocks_capture(self):
        self.begin()
        self.s.speaker = Mock(speaking=True)
        self.live.tick()
        self.assertTrue(self.capture.muted)
        self.assertIn("paused", self.live.status)
        self.s.speaker.speaking = False
        self.live.tick()
        self.assertFalse(self.capture.muted)

    def test_cancel_preserves_unsent_thoughts(self):
        self.begin()
        with patch("flow.session.ask", return_value=("late", "local")) as agent:
            self.say("First request")
            self.assertTrue(self.live.handoff())
            self.say("Then do that again")
            self.voice.reset_mock()
            self.assertTrue(self.s.stop_ask())
            self.live.tick()
            self.assertEqual(self.live.draft, "Then do that again")
            self.voice.stop.assert_called_once()
            self.assertTrue(agent.call_count <= 1)

    def test_answer_waits_for_speech_and_stop_live_is_local(self):
        self.begin()
        with patch("flow.session.ask", return_value=("Answer", "local")) as agent:
            self.say("What's the time?")
            self.assertTrue(self.live.handoff())
            self.capture.events.append(("speech", ""))
            self.live.tick()
            self.voice.reset_mock()
            pump(self.s, lambda ev: not self.s.asking)
            self.live.tick()
            self.voice.speak.assert_not_called()
            self.capture.events.append(("empty", ""))
            self.live.tick()
            self.voice.speak.assert_called_once_with("Answer")
            self.say("Stop Live.")
            self.assertFalse(self.live.enabled)
            agent.assert_called_once()

    def test_greetings_are_local_and_real_work_has_no_spoken_preamble(self):
        self.begin()
        with patch("flow.session.ask", return_value=("Eight.", "local")) as agent:
            self.say("Hey, how are you?")
            self.say("What are you doing today?")
            self.assertEqual(self.voice.speak.call_count, 2)
            self.assertTrue(all(c.kwargs.get("social") for c in self.voice.speak.call_args_list))
            agent.assert_not_called()
            self.voice.reset_mock()
            self.say("Hey, how are you handling errors?")
            self.assertTrue(self.live.handoff())
            self.voice.speak.assert_not_called()
            pump(self.s, lambda ev: not self.s.asking)
            self.live.tick()
            agent.assert_called_once()
            self.voice.speak.assert_called_once_with("Eight.")

    def test_mid_sentence_pause_does_not_dispatch_fragments(self):
        self.begin()
        with patch("flow.session.ask", return_value=("Answer", "local")) as agent:
            self.say("And then")
            self.assertFalse(self.s.asking)
            self.voice.speak.assert_not_called()
            self.say("check the project name.")
            self.assertTrue(self.live.handoff())
            pump(self.s, lambda ev: not self.s.asking)
            self.assertIn("And then check the project name.", agent.call_args.args[0])

    def test_no_timeout_or_mention_sends_and_clear_discards(self):
        self.begin()
        with patch("flow.session.ask") as agent:
            for text in ("I want to ask Flow later.", "Try another idea.", "Don't ask Flow."):
                self.say(text)
            for _ in range(30):
                self.live.tick()
            agent.assert_not_called()
            self.assertIn("another idea", self.live.draft)
            self.assertFalse(self.s.exchanges)
            self.live.clear_draft()
            self.say("Ask Flow")
            self.assertFalse(self.s.asking)
            self.assertEqual(self.live.draft, "")

    def test_disabled_or_revoked_live(self):
        self.s.profile.ask_live_enabled = False
        self.live.toggle()
        self.assertFalse(self.live.enabled)
        self.s.profile.ask_live_enabled = True
        self.begin()
        self.say("Just thinking")
        self.s.profile.ask_live_enabled = False
        self.live.tick()
        self.assertFalse(self.s.mic_on_loan)
        self.assertFalse(self.live.draft)

    def test_refused_handoff_preserves_exact_pending_draft(self):
        self.begin()
        self.say("Hello, check my idea")
        with patch.object(self.window, "ask", return_value="No provider") as send:
            self.assertFalse(self.live.handoff())
            send.assert_called_once_with("Hello, check my idea")
        self.assertEqual(self.live.draft, "Hello, check my idea")

    def test_voice_choice_survives_restart_and_leaves_regular_voice_alone(self):
        import tempfile
        from pathlib import Path
        from flow.profile import Profile
        directory = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(directory) / "profile.json"
        self.s.profile = Profile(path)
        self.s.profile.ask_live_enabled = True
        self.s.profile.voice = "Aman"
        self.begin()
        self.live.choose_voice("say:Karen")
        self.live._speech_factory.assert_called_with("say:Karen")
        profile = Profile(path)
        self.assertEqual(profile.ask_live_voice, "say:Karen")
        self.assertEqual(profile.voice, "Aman")
        self.live.preview_voice()
        self.live.tick()
        self.voice.speak.assert_called_once()

    def test_reflection_is_spoken_and_never_included_in_handoff(self):
        from pathlib import Path
        self.begin()
        self.say("Review the proposed layout.")
        proc = Mock()
        proc.communicate.return_value = (b"What should be easier to find?", None)
        with (patch("flow.live_models.pack_path", return_value=Path("/local")),
              patch("flow.live_runtime.launch", return_value=proc),
              patch("flow.session.ask", return_value=("Done", "local")) as agent):
            self.live.reflect()
            pump(self.s, lambda ev: self.live.reflection.endswith("?"))
            self.assertEqual(self.live.reflection, "What should be easier to find?")
            self.live.tick()
            self.voice.speak.assert_called_once_with(self.live.reflection)
            agent.assert_not_called()
            self.assertTrue(self.live.handoff())
            pump(self.s, lambda ev: not self.s.asking)
            self.assertIn("Review the proposed layout.", agent.call_args.args[0])
            self.assertNotIn("easier to find", agent.call_args.args[0])
            self.assertFalse(self.live.reflection)

    def test_rejected_live_fragments_are_not_recorded_in_history(self):
        self.begin()
        self.s.history = Mock()
        self.s.asr.take_drops = Mock(return_value=[Mock(final=True, text="Local only")])
        self.s._pump_drops()
        self.s.history.keep.assert_not_called()

    def test_voice_check_is_local_and_preserves_draft(self):
        self.begin()
        self.say("I'm thinking about a change.")
        self.say("Hey Flo, can you hear me?")
        self.voice.speak.assert_called_once_with("Yes, I can hear you.", social=True)
        self.assertEqual(self.live.draft, "I'm thinking about a change.")
        self.assertFalse(self.s.asking)

    def test_local_question_after_pause_never_dispatches_or_repeats(self):
        from pathlib import Path
        proc = Mock()
        proc.communicate.return_value = (b"What should be easier to find?", None)
        with (patch("flow.ask_live.monotonic", return_value=10) as clock,
              patch("flow.live_models.pack_path", return_value=Path("/local")),
              patch("flow.live_runtime.launch", return_value=proc) as launch,
              patch("flow.session.ask") as agent):
            self.begin()
            self.say("I want a simpler dashboard.")
            launch.assert_not_called()
            clock.return_value = 13
            self.live.tick()
            launch.assert_called_once()
            pump(self.s, lambda ev: self.live.reflection.endswith("?"))
            self.live.tick()
            clock.return_value = 30
            self.live.tick()
            self.voice.speak.assert_called_once_with("What should be easier to find?")
            agent.assert_not_called()
            self.assertEqual(self.live.draft, "I want a simpler dashboard.")

    def test_clear_or_disable_auto_reflection_cancels_waiting_reply(self):
        with (patch("flow.ask_live.monotonic", return_value=10) as clock,
              patch("flow.live_runtime.launch") as launch):
            self.begin()
            self.say("I have a thought about the page.")
            self.live.clear_draft()
            clock.return_value = 14
            self.live.tick()
            self.say("I have another thought about the page.")
            self.live.set_auto_reflect(False)
            clock.return_value = 19
            self.live.tick()
            launch.assert_not_called()
            self.voice.speak.assert_not_called()
