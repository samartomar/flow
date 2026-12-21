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

    def test_settings_fragments_and_interrupted_correction_require_review(self):
        self.window.view = Mock()
        draft = [""]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.window.toggle_hands_free()
        for part in ("Check if there", "if there are more settings."):
            self.capture.events.append(("text", part, {"corrected": part}))
            self.live.tick()
        self.assertEqual(draft[0], "Check if there are more settings.")
        with patch("flow.session.ask") as agent:
            self.capture.events.append(("interrupt", "Actually I meant Windows. Go Tango."))
            self.live.tick()
            self.assertNotIn("Actually I meant Windows", draft[0])
            self.assertEqual(draft[0], "Check if there are more settings.")
            self.say(self.live.enter_phrase)
            agent.assert_not_called()

    def test_settings_voice_controls(self):
        from flow.voice_turn import playback_control, spoken_turn
        words = ("tango", "go tango")
        self.assertEqual(spoken_turn("Yes go tango", words), ("Yes", "retry"))
        self.assertEqual(spoken_turn("I said. Go Tango.", words)[1], "")
        self.assertEqual(playback_control("Wait, actually I meant Windows."),
                         ("interrupt", "actually I meant Windows"))
        self.assertEqual(playback_control("Stop listening."), ("stop_session", ""))
        self.assertIsNone(playback_control("You can say stop speaking."))
        self.assertIsNone(playback_control("Go Tango."))

    def test_hands_free_interview_uses_composer_and_explicit_sends(self):
        self.s.profile.ask_live_enabled = False
        self.s.speaker = Mock(speaking=False)
        self.s.muted = False
        self.window.view = Mock()
        draft = ["Grill me about"]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        with patch("flow.session.ask", side_effect=[("Who uses it?", "local"), ("Why?", "local")]) as agent:
            self.window.toggle_hands_free()
            self.live.tick()
            self.say("the project.")
            self.say("Don't ask Flow.")
            self.assertEqual(draft[0], "Grill me about the project. Don't ask Flow.")
            agent.assert_not_called()
            self.say("Go boom!")
            pump(self.s, lambda events: not self.s.asking)
            self.live.tick()
            self.assertEqual(draft[0], "")
            self.assertEqual(agent.call_args.args[0], "Grill me about the project. Don't ask Flow.")
            self.say("Yes")
            self.say("Go boom.")
            pump(self.s, lambda events: not self.s.asking)
            self.live.tick()
            self.assertEqual(agent.call_count, 2)
            self.assertEqual(agent.call_args.kwargs["context"], [])
            self.assertFalse(agent.call_args.kwargs["conversation"].implementing)
            self.assertEqual(self.voice.speak.call_count, 2)
            self.s.speaker.say.assert_not_called()
            self.say("Unsaved thought")
            self.say("Stop listening")
            self.assertFalse(self.live.enabled)
            self.assertEqual(draft[0], "Unsaved thought")

    def test_only_configured_dictation_enter_command_submits(self):
        self.s.profile.send_word = "tango"
        self.s.profile.send_enter_word = "go tango"
        self.window.view = Mock()
        draft = [""]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.window.toggle_hands_free()
        with patch("flow.session.ask", return_value=("Good", "local")) as agent:
            self.say("Ask Flow.")
            self.say("Go boom.")
            self.say("Tango.")
            self.say("Mention go tango.")
            agent.assert_not_called()
            self.say("Okay, go tango!")
            pump(self.s, lambda events: not self.s.asking)
            agent.assert_called_once()
            self.assertIn("Ask Flow. Go boom. Tango. Mention go tango.", agent.call_args.args[0])

    def test_draft_uses_dictation_level_without_rewriting_typed_text(self):
        self.window.view = Mock()
        draft = ["Typed in order to test."]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.window.toggle_hands_free()
        self.s.profile.cleanup_level = "medium"
        phrase = "We left in order to be number one."
        self.capture.events = [("text", phrase, {"corrected": phrase, "heard": "Um, " + phrase})]
        self.live.tick()
        self.assertEqual(draft[0], "Typed in order to test. We left to be number one.")

    def test_spoken_development_request_is_a_normal_planning_turn(self):
        self.window.view = Mock()
        self.window.view.capture_input.return_value = "Switch to development mode. Fix the scroll."
        self.window.toggle_hands_free()
        with patch("flow.session.ask", return_value=("Plan", "claude")) as agent:
            self.live.tick()
            self.live.send_now()
            pump(self.s, lambda events: not self.s.asking)
            self.assertEqual(agent.call_args.args[0], "Switch to development mode. Fix the scroll.")
            self.assertFalse(agent.call_args.kwargs["conversation"].implementing)

    def test_standalone_enter_command_in_interview(self):
        self.window.view = Mock()
        draft = [""]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.window.toggle_hands_free()
        with patch("flow.session.ask", return_value=("Which option?", "local")) as agent:
            self.say("Grill with doc. skill is available?")
            agent.assert_not_called()
            self.assertIn("go boom", self.live.status)
            self.say("Go boom.")
            pump(self.s, lambda e: not self.s.asking)
            agent.assert_called_once()
            self.assertIn("grill-with-docs", agent.call_args.args[0].lower())
            self.assertNotIn("ask floor", agent.call_args.args[0].lower())
            self.live.tick()
            self.say("Don't ask Flow.")
            self.say("How do I ask Flow?")
            self.assertEqual(agent.call_count, 1)
            self.say("Check the code. Go boom.")
            self.assertNotIn("Go boom", agent.call_args.args[0])
            pump(self.s, lambda e: not self.s.asking)
            self.assertEqual(agent.call_count, 2)
            self.assertIn("How do I ask Flow?", agent.call_args.args[0])

    def test_reconnect_preserves_draft_and_requires_fresh_confirmation(self):
        self.window.view = Mock()
        draft = ["Original"]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.window.toggle_hands_free()
        self.live.tick()
        self.capture.events = [("fragment", "Ask Flow.")]
        self.live.tick()
        self.assertEqual(draft[0], "Original Ask Flow.")
        self.capture.events = [("recover", "audio lost")]
        self.live.tick()
        self.assertTrue(self.live.enabled)
        with patch.object(self.window, "ask", return_value="busy") as ask:
            self.say("Go boom.")
            ask.assert_not_called()
            self.say("Go boom.")
            ask.assert_called_once_with(draft[0], spoken=True)
        self.assertTrue(self.s.mic_on_loan)

    def test_failure_restores_draft_without_overwriting_new_words(self):
        self.window.view = Mock()
        draft = ["First question"]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.window.toggle_hands_free()
        with patch("flow.session.ask", return_value=(None, "claude usage limit reached")):
            for next_words in ("", "Next thought"):
                self.say("Go boom.")
                draft[0] = next_words
                pump(self.s, lambda events: not self.s.asking)
                self.live.tick()
                self.assertEqual(draft[0], next_words or "First question")
                self.assertIn("limit", self.voice.speak.call_args.args[0])

    def test_reconnect_is_bounded_and_releases_input(self):
        self.window.toggle_hands_free()
        for _ in range(3):
            self.capture.events.append(("recover", "device removed"))
            self.live.tick()
        self.assertFalse(self.live.enabled)
        self.assertFalse(self.s.mic_on_loan)

    def test_interrupt_suppresses_remaining_speech_and_resumes_on_both_hosts(self):
        for host in ("darwin", "win32"):
            with self.subTest(host=host), patch("sys.platform", host):
                self.window.view = Mock()
                self.window.view.capture_input.return_value = ""
                self.window.toggle_hands_free()
                self.live.tick()
                self.live._op = self.s._ask_op = 52
                self.voice.busy = self.voice.playing = True
                self.capture.events.append(("interrupt", ""))
                self.live.tick()
                self.voice.busy = self.voice.playing = False
                self.live.completed(52, "The rest of the answer.")
                self.live.tick()
                self.assertFalse(self.capture.muted)
                self.voice.speak.assert_not_called()
                self.say("One more thing")
                self.window.view.set_capture_input.assert_called_with("One more thing")
                self.live.stop()
                self.s._ask_op = None

    def test_implementation_resumes_only_the_current_answer(self):
        from pathlib import Path
        self.s._refine_cwd = str(Path.cwd())
        def answer(question, conversation, **kwargs):
            conversation.native_id = "saved-session"
            return "Plan", "claude"
        with patch("flow.session.ask", side_effect=answer) as agent:
            self.s.ask("Plan a change")
            pump(self.s, lambda events: not self.s.asking)
            self.window.current.exchanges = list(self.s.exchanges)
            with self.assertRaises(ValueError):
                self.window.implement_plan("stale")
            self.assertEqual(agent.call_count, 1)
            self.window.implement_plan(self.s.exchanges[-1]["id"])
            pump(self.s, lambda events: not self.s.asking)
            turn = agent.call_args.kwargs["conversation"]
            self.assertTrue(turn.implementing)
            self.assertEqual(turn.native_id, "saved-session")
            self.s.ask("What changed?")
            pump(self.s, lambda events: not self.s.asking)
            self.assertFalse(agent.call_args.kwargs["conversation"].implementing)

    def test_silent_engine_retries_default_then_reports_failure_and_replays(self):
        self.s.speaker = Mock(speaking=False, playback_started=None)
        self.s.speaker.say.return_value = True
        live = self.s.ask_live = AskLive(self.s, self.window, capture_factory=lambda *a, **k: self.capture)
        with patch("flow.speak.Speaker") as system:
            fallback = system.return_value
            fallback.speaking = False
            fallback.playback_started = None
            live.toggle(hands_free=True)
            live.read_aloud("First answer.")
            live.tick()
            live.tick()
            fallback.say.assert_called_once_with("First answer.")
            live.tick()
            self.assertIn("Replay", live.status)
            self.assertTrue(live.replay())
            live.tick()
            self.assertEqual(self.s.speaker.say.call_count, 2)
            live.stop()

    def test_visible_progress_survives_background_noise_until_first_reply(self):
        self.window.view = Mock()
        self.window.view.capture_input.return_value = "Discuss the next step."
        self.window.toggle_hands_free()
        gate = threading.Event()
        self.addCleanup(gate.set)
        with patch("flow.ask_live.monotonic", return_value=100) as clock, patch(
                "flow.session.ask", side_effect=lambda *a, **k: (gate.wait(2) and "Done.", "local")):
            self.say("Go boom.")
            clock.return_value = 107
            self.capture.events = [("empty", "")]
            self.live.tick()
            self.assertIn("7s", self.live.status)
            self.assertIn("Waiting", self.live.status)
            self.live.partial(self.s._ask_op, "Beginning")
            self.live.tick()
            self.assertIn("Answering", self.live.status)
            gate.set()
            pump(self.s, lambda _: not self.s.asking)
            self.live.tick()
            self.assertNotIn("7s", self.live.status)

    def test_noise_does_not_starve_a_reply(self):
        self.window.toggle_hands_free()
        self.capture.receiving = True
        with patch("flow.ask_live.monotonic", return_value=10) as now:
            self.live.read_aloud("Ready.")
            self.live.tick()
            self.voice.speak.assert_not_called()
            now.return_value = 11.5
            self.live.tick()
            self.voice.speak.assert_called_once_with("Ready.")

    def test_manual_send_finishes_speech_once(self):
        self.window.view = Mock()
        d = ["Review"]
        self.window.view.capture_input.side_effect = lambda: d[0]
        self.window.view.set_capture_input.side_effect = lambda v: d.__setitem__(0, v)
        self.window.toggle_hands_free()
        self.live.tick()
        self.capture.events = [("speech", "")]
        self.live.tick()
        self.capture.finish_input = Mock(return_value=True)
        with patch("flow.session.ask", return_value=("OK", "local")) as agent:
            self.assertTrue(self.live.send_now())
            self.live.send_now()
            agent.assert_not_called()
            self.capture.events = [("text", "the feature."), ("flushed", ""), ("text", "Next.")]
            self.live.tick()
            pump(self.s, lambda _: not self.s.asking)
            agent.assert_called_once()
            self.assertIn("Review the feature.", agent.call_args.args[0])
            self.assertEqual(self.s.exchanges[0]["via"], "typed")
            self.assertEqual(d[0], "Next.")

    def test_retry_removes_isolated_misheard_go_without_auto_sending(self):
        self.s.profile.send_word, self.s.profile.send_enter_word = "tango", "go tango"
        draft = [""]
        self.window.view = Mock()
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.window.toggle_hands_free()
        self.live.tick()
        with patch("flow.session.ask", return_value=("OK", "local")) as agent:
            self.say("We already have a dictionary future.")
            self.say("Go time boo.")
            self.say("Go time boo.")
            agent.assert_not_called()
            self.say("Go Tango.")
            pump(self.s, lambda _: not self.s.asking)
            agent.assert_called_once()
            self.assertEqual(agent.call_args.args[0].split("\n")[0], "We already have a dictionary feature.")
        from flow.voice_turn import terminology
        self.assertEqual(terminology("Discuss the dictionary future tense."), "Discuss the dictionary future tense.")

    def test_go_pronunciations_require_a_complete_isolated_command(self):
        from flow.voice_turn import split_turn
        for spoken in ("Go. Tango!", "Go tan go.", "Go Chango.", "Go Tango. Go Tango.", "Go Tengo"):
            self.assertEqual(split_turn(spoken, ("tango", "go tango")), ("", "send"))
        for spoken in ("Good thing", "go", "Enter Tango", "Don't go Tango", "Tango", "Go boom"):
            self.assertEqual(split_turn(spoken, ("tango", "go tango")), (spoken, ""))

    def test_split_go_and_tango_send_only_existing_draft(self):
        self.s.profile.send_word, self.s.profile.send_enter_word = "tango", "go tango"
        draft = ["Inspect the project."]
        self.window.view = Mock()
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.window.toggle_hands_free()
        self.live.tick()
        with patch("flow.session.ask", return_value=("OK", "local")) as agent:
            self.say("Go.")
            agent.assert_not_called()
            self.say("Tango.")
            pump(self.s, lambda _: not self.s.asking)
            agent.assert_called_once()
            self.assertEqual(agent.call_args.args[0].split("\n")[0], "Inspect the project.")

    def test_same_breath_tango_uses_cleanup_after_command(self):
        self.s.profile.send_word, self.s.profile.send_enter_word = "tango", "go tango"
        self.window.view = Mock()
        draft = [""]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.s.profile.cleanup_level = "medium"
        self.window.toggle_hands_free()
        with patch("flow.session.ask", return_value=("OK", "local")) as agent:
            text = "We left in order to arrive early. Go Tango."
            self.capture.events = [("text", text, {"corrected": text, "heard": "Um, " + text})]
            self.live.tick()
            pump(self.s, lambda _: not self.s.asking)
            self.assertEqual(agent.call_args.args[0].splitlines()[0], "We left to arrive early.")

    def test_tango_mishear_and_stop_keep_the_task(self):
        self.s.profile.send_word, self.s.profile.send_enter_word = "tango", "go tango"
        self.window.view = Mock()
        draft = [""]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.window.toggle_hands_free()
        with patch("flow.session.ask", return_value=("OK", "local")) as agent:
            self.say("Yes. Good angle.")
            self.assertEqual(draft[0], "Yes.")
            agent.assert_not_called()
            self.say("Go Tango.")
            pump(self.s, lambda _: not self.s.asking)
            self.assertEqual(self.s.exchanges[0]["via"], "voice")
            self.live.tick()
            self.say("Keep this. Don't send it.")
            self.say("Go Tango.")
            self.assertEqual(agent.call_count, 1)
            self.say("I'm good. Let's end the Hands free now. Let's stop here.")
            self.assertFalse(self.live.enabled)
            self.assertIn("Keep this.", draft[0])
            self.assertNotIn("stop here", draft[0])

    def test_uncertain_words_can_be_restored_without_sending(self):
        self.s.profile.send_word, self.s.profile.send_enter_word = "tango", "go tango"
        self.window.view = Mock()
        draft = [""]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda value: draft.__setitem__(0, value)
        self.window.toggle_hands_free()
        with patch("flow.session.ask") as agent:
            self.say("Check the camera. Good angle.")
            self.assertEqual(self.live.recovery, "Keep words")
            self.assertTrue(self.live.recover_answer("Keep words"))
            self.assertEqual(draft[0], "Check the camera. Good angle.")
            self.say("That's all for now.")
            self.assertFalse(self.live.enabled)
            agent.assert_not_called()

    def test_explicit_final_command_in_same_segment(self):
        from flow.voice_turn import spoken_turn
        words = ("tango", "go tango")
        self.assertEqual(spoken_turn("Continue. Go Tango.", words), ("Continue.", "send"))
        self.assertEqual(spoken_turn("Go. Tango!", words), ("", "send"))
        for phrase in ("Don't send. Go Tango.", "Don't send it. Go Tango.", "Mention go tango.", "Not now. Go tango.",
                       "Go tango in my notes", "Tell me about Go Tango.", "Wait. Go tango."):
            self.assertEqual(spoken_turn(phrase, words), (phrase, ""))

    def test_enter_variants_match_dictation_only(self):
        from flow.voice_turn import split_turn
        from flow.edits import SEND_WORD_PRESETS, enter_word
        for word in SEND_WORD_PRESETS:
            phrase = enter_word(word)
            for text in [word, "enter", "Task flow.", "Ask Flow.", "Mention " + phrase,
                         "Not now. " + phrase, phrase + " into the log"]:
                self.assertEqual(split_turn(text, (word, phrase)), (text, ""))
            self.assertEqual(split_turn(phrase.title() + "!", (word, phrase)), ("", "send"))

    def test_spoken_summary_keeps_decisions_examples_and_safety(self):
        from flow.voice_turn import spoken_digest
        answer = ("We have a plan.\n* **Trigger:** Run automatically.\n"
                  "* **Patterns:** Convert three point five to 3.5.\n"
                  "* **Safety:** Leave ordinary prose unchanged.\n"
                  "* **Pipeline order:** Apply before the dictionary.\n" +
                  "Further background. " * 28 + "What would you change?")
        speech = spoken_digest(answer)
        for phrase in ("automatically", "3.5", "ordinary prose", "dictionary", "What would you change?"):
            self.assertIn(phrase, speech)
        self.assertNotIn("Further background", speech)

    def test_manual_send_preserves_typed_words_and_mid_turn_mute(self):
        self.window.view = Mock()
        self.window.view.capture_input.return_value = "Type agents dot md"
        self.s.muted = False
        self.s.speaker = Mock(speaking=False)
        self.window.toggle_hands_free()
        with patch("flow.session.ask", return_value=("A complete answer.", "local")) as agent:
            self.live.send_now()
            self.s.toggle_speech()
            pump(self.s, lambda _: not self.s.asking)
            self.live.tick()
            self.assertEqual(agent.call_args.args[0].splitlines()[0], "Type agents dot md")
            self.voice.speak.assert_not_called()

    def test_spoken_digest_and_first_sentence(self):
        self.window.toggle_hands_free()
        self.live._op = self.s._ask_op = 43
        lead = "Start with the offline adapter."
        self.live.partial(self.live._op, lead)
        self.voice.speak.assert_called_once_with(lead)
        answer = lead + " More background." * 55 + " Risk: it needs network access. Which target first?"
        self.live.completed(self.live._op, answer)
        self.live.tick()
        spoken = self.voice.speak.call_args.args[0]
        self.assertIn("network access", spoken)
        self.assertTrue(spoken.endswith("Which target first?"))
        self.assertNotIn(lead, spoken)
        self.assertEqual(self.live._answer, answer)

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
            self.say("Go boom!")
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
            self.say("Go boom")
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
        proc.poll.return_value = None
        proc.stdout.readline.return_value = b'"What should be easier to find?"\n'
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
        proc.poll.return_value = None
        proc.stdout.readline.return_value = b'"What should be easier to find?"\n'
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

    def test_speak_answer_mutes_capture_immediately_and_choose_voice_closes_owned_speaker(self):
        owned = Mock(speaking=True, playback_started=None)
        owned.say.return_value = True
        self.s.speaker = None
        live = self.s.ask_live = AskLive(self.s, self.window, capture_factory=lambda *a, **k: self.capture)
        with patch("flow.speak.Speaker", return_value=owned):
            live.toggle(hands_free=True)
            live._speech_factory = Mock(return_value=self.voice)
            self.assertFalse(self.capture.muted)
            live._op = self.s._ask_op = 7
            live.partial(7, "First sentence.")
            self.assertTrue(self.capture.muted)
            live.choose_voice("say:Karen")
            owned.close.assert_called_once()
            live.stop()

    def test_recover_refreshes_devices_safely_with_live_speaker_release(self):
        self.window.toggle_hands_free()
        self.s.live = Mock()
        self.capture.events = [("recover", "audio lost")]
        with patch("flow.audio.refresh_devices", return_value=True) as refresh:
            self.live.tick()
        self.s.live.release_speaker.assert_called_once()
        refresh.assert_called_once()
        self.s.live.reopen_speaker.assert_called_once()

    def test_short_sapi_reply_with_playback_started_does_not_retry_or_double_speak(self):
        from flow.ask_live import ConversationVoice

        sp = Mock(speaking=False, playback_started=None)
        sp.say.return_value = True
        cv = ConversationVoice(sp)
        diag = Mock()
        with patch("flow.ask_live.monotonic", return_value=10.0), \
             patch("flow.speak.Speaker") as fallback:
            cv.speak("OK.")
            sp.playback_started = 10.05
            cv.check(diag, 10.0, op=1)
        fallback.assert_not_called()
        self.assertFalse(cv.failed)
        self.assertIsNone(cv.attempt)

    def test_completed_normalizes_spoken_prefix_to_avoid_double_speaking(self):
        self.window.toggle_hands_free()
        self.live._op = self.s._ask_op = 44
        self.live.partial(44, "Start **now**.")
        self.voice.speak.assert_called_once_with("Start now.")
        self.voice.speak.reset_mock()
        self.live.completed(44, "Start  now. Then finish the rest.")
        self.live.tick()
        self.voice.speak.assert_called_once_with("Then finish the rest.")

    def test_blocks_send_vetoes_stop_retry_prior_draft_and_split_go(self):
        from flow.voice_turn import spoken_turn

        self.assertEqual(spoken_turn("I said stop listening.", ("tango", "go tango"))[1], "")
        self.assertEqual(spoken_turn("Don't send it. Good angle.", ("tango", "go tango"))[1], "")

        self.s.profile.send_word, self.s.profile.send_enter_word = "tango", "go tango"
        draft = ["I said"]
        self.window.view = Mock()
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda v: draft.__setitem__(0, v)
        self.window.toggle_hands_free()
        with patch("flow.session.ask") as agent:
            self.say("Hello. Go Tango.")
            agent.assert_not_called()
            draft[0] = "Wait"
            self.say("Go.")
            self.say("Tango.")
            agent.assert_not_called()

    def test_in_home_stops_capture_immediately(self):
        self.window.toggle_hands_free()
        self.assertTrue(self.live.enabled)
        self.window.in_home = True
        self.live.tick()
        self.assertFalse(self.live.enabled)
        self.assertTrue(self.capture.closed)

    def test_spoken_digest_handles_whitespace_diffs_tilde_fences_and_local_links(self):
        from flow.voice_turn import spoken_digest

        self.assertIn("proposed code change", spoken_digest("   --- a/foo.py\n+++ b/foo.py"))
        self.assertIn("proposed code change", spoken_digest("diff --git a/x b/x\n--- a/x"))
        cleaned = spoken_digest("See [the guide](docs/guide.md).\n~~~\nsecret_code()\n~~~\nDone.")
        self.assertIn("See the guide.", cleaned)
        self.assertIn("Done.", cleaned)
        self.assertNotIn("secret_code", cleaned)
        self.assertNotIn("docs/guide.md", cleaned)

    def test_reflect_reuses_warm_worker_and_live_reflect_supports_both_modes(self):
        import io
        import json
        import sys
        import types
        from pathlib import Path
        from flow import _live_reflect

        proc = Mock()
        proc.poll.return_value = None
        proc.stdout.readline.side_effect = [b'"First question?"\n', b'"Second question?"\n']
        self.begin()
        self.say("First thought to review.")
        with patch("flow.live_models.pack_path", return_value=Path("/local")), \
             patch("flow.live_runtime.launch", return_value=proc) as launch:
            self.live.reflect()
            pump(self.s, lambda ev: self.live.reflection == "First question?")
            self.say("Second thought to review.")
            self.live.reflect()
            pump(self.s, lambda ev: self.live.reflection == "Second question?")
        launch.assert_called_once()

        # Verify _live_reflect.py works in both one-shot and --worker mode.
        fake_mlx = types.ModuleType("mlx_lm")
        fake_tok = Mock()
        fake_tok.apply_chat_template.return_value = "prompt"
        fake_mlx.load = Mock(return_value=("model", fake_tok))
        fake_mlx.generate = Mock(return_value="What matters most?")

        out_worker = io.StringIO()
        in_worker = io.StringIO(json.dumps("My thought") + "\n")
        with patch.dict(sys.modules, {"mlx_lm": fake_mlx}), \
             patch.object(sys, "stdin", in_worker), \
             patch.object(sys, "stdout", out_worker), \
             patch.object(sys, "argv", ["_live_reflect.py", "--worker"]):
            _live_reflect.main()
        self.assertEqual(out_worker.getvalue(), json.dumps("What matters most?") + "\n")

        out_once = io.StringIO()
        fake_stdin = Mock()
        fake_stdin.buffer = io.BytesIO(b"My thought")
        with patch.dict(sys.modules, {"mlx_lm": fake_mlx}), \
             patch.object(sys, "stdin", fake_stdin), \
             patch.object(sys, "stdout", out_once), \
             patch.object(sys, "argv", ["_live_reflect.py"]):
            _live_reflect.main()
        self.assertEqual(out_once.getvalue().strip(), "What matters most?")

    def test_sec21_echo_suppression_busy_mute_non_hands_free_blocks_and_flush_race(self):
        # 1. Mic pause gated on voice.busy as well as playing/talking.
        self.begin()
        self.voice.busy = True
        self.voice.playing = False
        self.live.tick()
        self.assertTrue(self.capture.muted)
        self.voice.busy = False

        # 2. Non-hands-free _turn checks _confirm_send and blocks_send before handoff.
        self.live.draft = "don't send this yet"
        with patch.object(self.live, "handoff") as handoff:
            self.say("go boom")
            handoff.assert_not_called()
        self.live.draft = "valid question"
        self.live._confirm_send = True
        with patch.object(self.live, "handoff") as handoff:
            self.say("go boom")
            handoff.assert_not_called()
        with patch.object(self.live, "handoff") as handoff:
            self.say("please don't send go boom")
            handoff.assert_not_called()

        # 3. Acoustic echo matching recent TTS cannot self-trigger stop or send.
        self.live.stop()
        self.window.view = Mock()
        draft = ["Ask something"]
        self.window.view.capture_input.side_effect = lambda: draft[0]
        self.window.view.set_capture_input.side_effect = lambda v: draft.__setitem__(0, v)
        self.window.toggle_hands_free()
        self.live.tick()
        self.live._speak_answer("You can say stop live, stop speaking, or go boom to continue.")
        with patch.object(self.live, "interrupt") as interrupt, \
                patch.object(self.live, "handoff") as handoff, \
                patch.object(self.live, "stop") as stop:
            self.say("stop speaking")
            self.say("go boom")
            self.say("stop live")
            interrupt.assert_not_called()
            handoff.assert_not_called()
            stop.assert_not_called()

        # 4. Same-batch fragment + flushed and blocks_send text + flushed do not handoff.
        self.capture.finish_input = Mock(return_value=True)
        self.assertTrue(self.live.send_now())
        with patch.object(self.live, "handoff") as handoff:
            self.capture.events = [("fragment", "extra"), ("flushed", "")]
            self.live.tick()
            handoff.assert_not_called()
        self.assertTrue(self.live.send_now())
        with patch.object(self.live, "handoff") as handoff:
            self.capture.events = [("text", "don't send"), ("flushed", "")]
            self.live.tick()
            handoff.assert_not_called()
