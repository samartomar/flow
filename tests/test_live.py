"""The live voice (decisions.md 2026-12-04): codex's realtime voice talks, the agent
works. No codex, no WebRTC and no sound device here: each is a fake standing in for its
side of the conversation, steered by the test."""

import queue
import threading
import time
import unittest
from unittest import mock

import numpy as np

import flow.codex_daemon as cd
import flow.live as live


class FakeServer:
    def __init__(self):
        self.calls = []
        self.notes = queue.Queue()
        self.closed = False
        self.notes.put({"method": "thread/realtime/sdp", "params": {"threadId": "t1",
                                                                     "sdp": "ANSWER"}})

    def call(self, method, params, timeout=5):
        self.calls.append((method, params))
        if method == "thread/start":
            return {"thread": {"id": "t1"}}
        return {}

    def next_note(self, wait):
        try:
            return self.notes.get(timeout=min(wait, 0.02))
        except queue.Empty:
            return None

    def close(self):
        self.closed = True

    def methods(self):
        return [m for m, _ in self.calls]


class FakeRtc:
    def __init__(self, on_message, on_audio):
        self.on_message, self.on_audio = on_message, on_audio
        self.sent, self.answered, self.closed = [], None, False

    def offer(self):
        return "OFFER"

    def answer(self, sdp):
        self.answered = sdp

    def send(self, samples):
        self.sent.append(samples)

    def close(self):
        self.closed = True


class FakePlayer:
    def __init__(self):
        self.pushed, self.flushes, self.closed = [], 0, False

    def push(self, samples):
        self.pushed.append(samples)

    def flush(self):
        self.flushes += 1

    def close(self):
        self.closed = True


LOUD = np.full(960, 4000, np.int16)


def wait_for(cond, limit=3.0):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class LiveTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.events = []
        self.got = threading.Event()
        self.v = live.Live(self.on_event, cwd="C:/flow-home",
                           server_factory=lambda: self.server, rtc_factory=FakeRtc,
                           player_factory=FakePlayer)
        self.addCleanup(self.v.stop)
        self.v.start()
        self.assertTrue(wait_for(lambda: self.v._rtc is not None
                                 and self.v._rtc.answered == "ANSWER"))
        self.rtc, self.player = self.v._rtc, self.v._player
        self.rtc.on_message({"type": "session.started"})

    def on_event(self, kind, text):
        self.events.append((kind, text))
        self.got.set()

    def kinds(self):
        return [k for k, _ in self.events]


class TestStartingTheVoice(LiveTest):
    def test_the_thread_is_codexs_own_read_only_and_out_of_the_project(self):
        method, params = self.server.calls[0]
        self.assertEqual(method, "thread/start")
        self.assertEqual(params, {"cwd": "C:/flow-home", "ephemeral": True,
                                  "sandbox": "read-only", "approvalPolicy": "never"})

    def test_the_voice_is_the_voice_only(self):
        params = dict(self.server.calls)["thread/realtime/start"]
        self.assertTrue(params["clientManagedHandoffs"])
        self.assertFalse(params["includeStartupContext"], "nothing of codex's set-up")
        self.assertEqual(params["prompt"], live.VOICE_PROMPT)
        self.assertEqual(params["transport"], {"type": "webrtc", "sdp": "OFFER"})
        self.assertEqual(params["version"], "v3")
        self.assertIn("ready", self.kinds())
        self.assertTrue(self.v.ready)

    def test_codex_starting_work_of_its_own_is_interrupted(self):
        self.server.notes.put({"method": "turn/started",
                               "params": {"threadId": "t1", "turn": {"id": "turn-9"}}})
        self.assertTrue(wait_for(lambda: "turn/interrupt" in self.server.methods()))
        self.assertIn(("turn/interrupt", {"threadId": "t1", "turnId": "turn-9"}),
                      self.server.calls)


class TestTalking(LiveTest):
    def test_the_microphone_goes_over_at_webrtcs_rate(self):
        self.v.feed([np.zeros(320, np.float32)])
        self.assertEqual(len(self.rtc.sent), 1)
        self.assertEqual(self.rtc.sent[0].size, 960)
        self.assertEqual(self.rtc.sent[0].dtype, np.int16)

    def test_what_is_said_while_it_connects_goes_once_it_is_ready(self):
        self.v.ready = False
        self.v.feed([np.zeros(320, np.float32)] * 3)
        self.assertEqual(self.rtc.sent, [])
        self.rtc.on_message({"type": "session.started"})
        self.assertEqual(len(self.rtc.sent), 3)

    def test_what_is_kept_while_it_connects_is_bounded(self):
        self.v.ready = False
        second = np.zeros(16000, np.float32)
        self.v.feed([second] * int(live.BACKLOG_SEC + 5))
        self.rtc.on_message({"type": "session.started"})
        self.assertEqual(len(self.rtc.sent), int(live.BACKLOG_SEC))

    def test_what_was_heard_and_said_are_reported(self):
        self.rtc.on_message({"type": "turn.done", "turn": {"role": "user",
                                                            "transcript": " What is two plus two?"}})
        self.rtc.on_message({"type": "output_transcript.added", "item": {"text": " Four"}})
        self.rtc.on_message({"type": "turn.created", "turn": {"role": "assistant"}})
        self.rtc.on_message({"type": "output_transcript.added", "item": {"text": "."}})
        self.rtc.on_message({"type": "turn.done", "turn": {"role": "assistant",
                                                            "transcript": " Four."}})
        self.assertEqual(self.events[1:], [("heard", "What is two plus two?"),
                                           ("saying", "Four"), ("saying", "Four."),
                                           ("said", "Four.")])

    def test_a_hand_off_is_a_task_and_its_result_goes_back_as_a_developer_message(self):
        self.rtc.on_message({"type": "delegation.created", "item": {
            "content": [{"text": "Count the files in the working folder"}]}})
        self.assertEqual(self.events[-1], ("task", "Count the files in the working folder"))
        self.v.result("Result from claude: 7 files.")
        self.assertTrue(wait_for(lambda: "thread/realtime/appendText" in self.server.methods()))
        self.assertIn(("thread/realtime/appendText",
                       {"threadId": "t1", "role": "developer",
                        "text": "Result from claude: 7 files."}), self.server.calls)


class TestHushing(LiveTest):
    def test_a_press_silences_the_voice_at_once(self):
        self.rtc.on_audio(LOUD)
        self.assertTrue(self.v.talking)
        self.v.hush()
        self.assertEqual(self.player.flushes, 1, "what was still to come is dropped")
        self.assertFalse(self.v.talking)
        self.rtc.on_audio(LOUD)
        self.assertEqual(len(self.player.pushed), 1, "the rest of that answer is not played")

    def test_after_a_press_on_silence_your_next_words_are_answered_aloud(self):
        self.v.hush()
        self.rtc.on_audio(LOUD)
        self.assertEqual(self.player.pushed, [], "nothing new said yet")
        # Measured order: the answer's sound comes before its turn is announced and
        # before yours is marked done, so the start of your turn is what counts.
        self.rtc.on_message({"type": "turn.created", "turn": {"role": "user"}})
        self.rtc.on_audio(LOUD)
        self.assertEqual(len(self.player.pushed), 1)

    def test_an_answer_cut_off_stays_cut_off_until_it_ends(self):
        self.rtc.on_message({"type": "turn.created", "turn": {"role": "assistant"}})
        self.rtc.on_audio(LOUD)
        self.v.hush()
        self.rtc.on_message({"type": "turn.created", "turn": {"role": "user"}})
        self.rtc.on_audio(LOUD)
        self.assertEqual(len(self.player.pushed), 1, "the tail of the old answer")
        self.rtc.on_message({"type": "turn.done", "turn": {"role": "assistant",
                                                            "transcript": "Once upon"}})
        self.assertNotIn(("said", "Once upon"), self.events, "never said, as far as you know")
        self.rtc.on_audio(LOUD)
        self.assertEqual(len(self.player.pushed), 2)

    def test_the_speaker_is_closed_for_a_reset_and_a_fresh_one_plays_after(self):
        old = self.player
        self.v.release_speaker()
        self.assertTrue(old.closed)
        self.rtc.on_audio(LOUD)
        self.assertEqual(old.pushed, [], "nothing goes to a closed speaker")
        self.v.reopen_speaker()
        self.assertIsNot(self.v._player, old)
        self.rtc.on_audio(LOUD)
        self.assertEqual(len(self.v._player.pushed), 1)

    def test_no_speaker_is_reopened_once_the_voice_has_hung_up(self):
        self.v.stop()
        self.assertTrue(wait_for(lambda: "closed" in self.kinds()))
        self.v.reopen_speaker()
        self.assertIsNone(self.v._player)

    def test_a_result_is_always_heard(self):
        self.v.hush()
        self.v.result("Result: done.")
        self.rtc.on_audio(LOUD)
        self.assertEqual(len(self.player.pushed), 1)


class TestEnding(LiveTest):
    def test_stopping_hangs_up_and_says_no_reason(self):
        self.v.stop()
        self.assertTrue(wait_for(lambda: "closed" in self.kinds()))
        self.assertEqual(self.events[-1], ("closed", ""))
        self.assertIn("thread/realtime/stop", self.server.methods())
        self.assertTrue(self.rtc.closed and self.player.closed and self.server.closed)

    def test_the_voice_failing_says_why(self):
        self.server.notes.put({"method": "thread/realtime/error",
                               "params": {"threadId": "t1", "message": "quota reached"}})
        self.assertTrue(wait_for(lambda: "closed" in self.kinds()))
        self.assertEqual(self.events[-1], ("closed", "quota reached"))
        self.assertFalse(self.v.ready)


class TestWithoutCodex(unittest.TestCase):
    def test_no_codex_is_a_reason_not_a_crash(self):
        events = []

        def gone():
            raise cd.DaemonError("codex is not installed")
        v = live.Live(lambda k, t: events.append((k, t)), server_factory=gone)
        v.start()
        self.assertTrue(wait_for(lambda: events))
        self.assertEqual(events, [("closed", "codex is not installed")])

    def test_available_names_what_is_missing(self):
        with mock.patch.object(live.importlib.util, "find_spec", return_value=None):
            self.assertIn('".[live]"', live.available())
        with mock.patch.object(live.importlib.util, "find_spec", return_value=object()), \
                mock.patch.object(cd, "_codex", return_value=None):
            self.assertIn("codex", live.available())
        with mock.patch.object(live.importlib.util, "find_spec", return_value=object()), \
                mock.patch.object(cd, "_codex", return_value="codex.exe"):
            self.assertEqual(live.available(), "")


class TestPlayerAndDrain(LiveTest):
    def test_player_registers_output_stream_and_tracks_active_drain(self):
        from flow import audio

        stream = mock.Mock()
        with mock.patch("sounddevice.OutputStream", return_value=stream):
            player = live.Player()
            self.assertEqual(audio.active_output_streams(), 1)
            self.assertFalse(audio.refresh_devices())
            player.push(np.full(500, 1000, np.int16))
            player.push(np.full(700, 2000, np.int16))
            out = np.zeros((960, 1), np.int16)
            player._fill(out, 960, None, None)
            self.assertTrue(player.active)
            self.assertGreater(player.last_played_at, 0.0)
            self.assertTrue(np.all(out[:500, 0] == 1000))
            self.assertTrue(np.all(out[500:, 0] == 2000))
            # Remaining 240 samples then drain to empty.
            out2 = np.zeros((960, 1), np.int16)
            player._fill(out2, 960, None, None)
            self.assertTrue(player.active)
            self.assertTrue(np.all(out2[:240, 0] == 2000))
            self.assertTrue(np.all(out2[240:, 0] == 0))
            out3 = np.zeros((960, 1), np.int16)
            player._fill(out3, 960, None, None)
            self.assertFalse(player.active)
            player.close()
            player.close()  # idempotent unregister
            self.assertEqual(audio.active_output_streams(), 0)
            stream.abort.assert_called_once()
            stream.close.assert_called_once()

    def test_live_talking_tracks_player_active_and_tail_and_result_flushes(self):
        stream = mock.Mock()
        with mock.patch("sounddevice.OutputStream", return_value=stream):
            player = live.Player()
            self.addCleanup(player.close)
        with self.v._speaker_lock:
            self.v._player = player
        player.push(np.full(960, 1000, np.int16))
        out = np.zeros((960, 1), np.int16)
        player._fill(out, 960, None, None)
        self.assertTrue(self.v.talking)
        player._fill(out, 960, None, None)
        self.assertFalse(player.active)
        # Still talking during TALKING_TAIL_SEC after last played audio.
        self.assertTrue(self.v.talking)
        # Hush during open assistant turn sets _cut_open; result() clears it and flushes.
        self.rtc.on_message({"type": "turn.created", "turn": {"role": "assistant"}})
        self.v.hush()
        self.assertFalse(self.v.talking)
        self.assertTrue(self.v._cut_open)
        self.v.result("Done.")
        self.assertFalse(self.v._cut_open)
        self.assertFalse(self.v._muted)

    def test_pop_samples_bounds_and_slices_deque_without_full_concat(self):
        from collections import deque

        buf = deque([np.arange(5, dtype=np.int16), np.arange(5, 12, dtype=np.int16)])
        chunk, taken = live._pop_samples(buf, 8)
        self.assertEqual(taken, 8)
        np.testing.assert_array_equal(chunk, np.arange(8, dtype=np.int16))
        rest, taken2 = live._pop_samples(buf, 10)
        self.assertEqual(taken2, 4)
        np.testing.assert_array_equal(rest, np.arange(8, 12, dtype=np.int16))


if __name__ == "__main__":
    unittest.main()
