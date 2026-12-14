"""Exercise the real gate and recognition worker without opening a room mic."""
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from flow.live_capture import BLOCK, LiveCapture


QUIET = np.zeros(BLOCK, dtype=np.float32)
LOUD = np.full(BLOCK, 0.1, dtype=np.float32)
TURN = [LOUD] * 4 + [QUIET] * 7


class FakeMic:
    def __init__(self, device=None):
        self.device = device
        self.blocks = []
        self.ready = True
        self.stopped = False
        self.trouble = ""
        self.overflows = self.dropped = 0

    def start_in_background(self):
        self.opening = True

    def finish_start(self):
        if self.ready and self.opening:
            self.opening = False
            return True
        return False

    def drain(self):
        blocks, self.blocks = self.blocks, []
        return blocks

    def stop(self):
        self.stopped = True


class TestLiveCapture(unittest.TestCase):
    def setUp(self):
        self.mics = []

        def make_mic(**kwargs):
            mic = FakeMic(**kwargs)
            self.mics.append(mic)
            return mic

        patcher = patch("flow.live_capture.Mic", side_effect=make_mic)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.asr = Mock(spec=["text"])
        self.asr.text.return_value = " hello "
        self.live = LiveCapture(self.asr, device="Studio")
        self.addCleanup(self.live.stop)
        self.live.start()
        self.mic = self.mics[-1]

    def test_near_silence_warns_once_then_recovers_without_submitting_noise(self):
        self.live.poll()
        self.mic.blocks = [QUIET + 10 ** (-99.3 / 20)] * 172
        self.assertEqual([k for k, _ in self.live.poll()], ["quiet"])
        self.mic.blocks = [QUIET] * 64
        self.assertEqual(self.live.poll(), [])
        self.asr.text.assert_not_called()
        self.mic.blocks = TURN
        self.assertIn(("speech", ""), self.live.poll())
        self.assertEqual(self.wait_result(), [("text", "hello")])

    def test_input_opens_but_no_audio_arrives(self):
        self.live.poll()
        with patch("flow.live_capture.time.monotonic", return_value=time.monotonic() + 15):
            self.assertEqual(self.live.poll()[0][0], "error")
        self.assertTrue(self.mic.stopped)

    def wait_result(self):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            events = self.live.poll()
            if events:
                return events
            time.sleep(0.005)
        self.fail("missing Live result")

    def test_hands_free_repeat_and_empty(self):
        self.assertEqual(self.mic.want, "Studio")
        self.assertEqual(self.live.poll(), [("ready", "")])
        self.mic.blocks = [QUIET] * 8 + [LOUD] + [QUIET] * 10
        self.assertEqual(self.live.poll(), [])
        self.mic.blocks = TURN[:-1]
        self.assertEqual(self.live.poll(), [("speech", "")])
        self.asr.text.assert_not_called()
        self.mic.blocks = [QUIET]
        self.assertEqual(self.wait_result(), [("text", "hello")])
        args, kwargs = self.asr.text.call_args
        self.assertEqual(kwargs, {"final": True})
        np.testing.assert_array_equal(args[0], np.concatenate([QUIET] * 3 + TURN))
        self.asr.text.return_value = " "
        self.mic.blocks = TURN
        self.assertEqual(self.live.poll(), [("speech", "")])
        self.assertEqual(self.wait_result(), [("empty", "")])

    def test_no_echo_or_partial_turn_survives_playback(self):
        self.live.poll()
        self.mic.blocks = [LOUD] * 3
        self.assertEqual(self.live.poll(), [("speech", "")])
        self.live.playback(True)
        self.mic.overflows += 1
        self.mic.blocks = TURN
        self.assertEqual(self.live.poll(), [])
        self.mic.blocks = TURN
        self.live.playback(False)
        self.mic.blocks = [LOUD] * 3 + [QUIET] * 8
        self.assertEqual(self.live.poll(), [])
        self.live.playback(False)
        self.mic.blocks = [LOUD] * 2 + [QUIET] * 7
        self.assertEqual(self.live.poll(), [("speech", "")])
        self.assertEqual(self.wait_result(), [("text", "hello")])
        self.assertEqual(self.asr.text.call_count, 1)

    def test_stop_while_opening(self):
        self.mic.ready = False
        self.assertEqual(self.live.poll(), [])
        self.live.stop()
        self.assertTrue(self.mic.stopped)
        self.mic.ready = True
        self.assertEqual(self.live.poll(), [])

    def test_device_failure_closes_capture(self):
        self.mic.trouble = "device removed"
        self.assertEqual(self.live.poll(), [("error", "device removed")])
        self.assertTrue(self.mic.stopped)
        self.assertEqual(self.live.poll(), [])

    def test_audio_loss_does_not_submit_truncated_request(self):
        self.mic.blocks = TURN
        self.mic.overflows = 1
        self.assertEqual(self.live.poll()[0][0], "error")
        self.assertTrue(self.mic.stopped)
        self.asr.text.assert_not_called()

    def test_decode_failure_closes_capture(self):
        self.asr.text.side_effect = ValueError("bad audio")
        self.mic.blocks = TURN
        self.live.poll()
        self.assertEqual(self.wait_result(), [("error", "ValueError: bad audio")])
        self.assertTrue(self.mic.stopped)

    def test_restart_drops_stale_decode(self):
        started, resume, finished = (threading.Event() for _ in range(3))
        self.addCleanup(resume.set)

        def slow_decode(audio, final):
            started.set()
            resume.wait(2)
            finished.set()
            return "stale"

        self.asr.text.side_effect = slow_decode
        self.mic.blocks = TURN
        self.live.poll()
        self.assertTrue(started.wait(1))
        self.live.stop()
        self.live.start()
        self.assertEqual(self.live.poll(), [("ready", "")])
        resume.set()
        self.assertTrue(finished.wait(1))
        self.asr.text.side_effect = None
        self.mics[-1].blocks = TURN
        self.assertEqual(self.live.poll(), [("speech", "")])
        self.assertEqual(self.wait_result(), [("text", "hello")])


class TestLiveStream(unittest.TestCase):
    @patch("flow.audio.sd")
    def test_real_mic_with_simulated_portaudio(self, sd):
        stream = sd.InputStream.return_value
        stream.device = 5
        stream.active = True
        sd.query_devices.return_value = {"name": "Simulated"}
        live = LiveCapture(Mock(spec=["text"]), device=5)
        self.addCleanup(live.stop)
        live.start()
        deadline = time.monotonic() + 2
        while not (events := live.poll()) and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(events, [("ready", "")])
        options = sd.InputStream.call_args.kwargs
        self.assertEqual(options["device"], 5)
        self.assertEqual(options["channels"], 1)
        self.assertEqual(options["samplerate"], 16000)
        for _ in range(2):
            options["callback"](LOUD[:, None], BLOCK, None, None)
        self.assertEqual(live.poll(), [("speech", "")])
        live.stop()
        stream.stop.assert_called_once()
        stream.close.assert_called_once()
        for _ in range(8):
            options["callback"](QUIET[:, None], BLOCK, None, None)
        self.assertEqual(live.poll(), [])
