"""Mac Live playback without opening an output device."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from flow import live_speech as live


class Player:
    def __init__(self, code=0, block=False):
        self.entered = threading.Event()
        self.ended = threading.Event()
        self.returncode = code
        self.block = block

    def communicate(self, input=None, timeout=None):
        self.input = input
        self.entered.set()
        if self.block:
            assert self.ended.wait(2)
        return b"", b""

    def kill(self):
        self.ended.set()

    def wait(self):
        return self.returncode


class TestLiveSpeech(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)
        self.enterContext(patch.dict(os.environ, {"FLOW_LIVE_VOICE_DIR": str(self.path)}))
        self.real_popen = subprocess.Popen
        self.launch = self.enterContext(patch.object(subprocess, "Popen"))
        self.player = Player()
        self.launch.return_value = self.player
        self.voice = live.LiveSpeech()
        self.addCleanup(self.voice.close)

    def wait_idle(self):
        until = time.monotonic() + 2
        while self.voice.busy and time.monotonic() < until:
            time.sleep(.005)
        self.assertFalse(self.voice.busy)
        self.assertFalse(self.voice.playing)

    def test_no_runtime_uses_say_via_stdin_with_speech_controls_disabled(self):
        self.voice.speak("**Version** 0.8.4. [[rate 10]] [details](https://place.test)\n"
                         "```python\nprint('do not speak this')\n```")
        self.wait_idle()
        self.assertEqual(self.launch.call_args.args[0], ["/usr/bin/say"])
        self.assertIn(b"zero point eight point four", self.player.input)
        self.assertIn(b"details", self.player.input)
        for forbidden in (b"**", b"[[", b"print", b"https"):
            self.assertNotIn(forbidden, self.player.input)

    def test_social_channel_rejects_task_claims(self):
        self.voice.speak("You're welcome. The work succeeded.", social=True)
        self.wait_idle()
        self.launch.assert_not_called()

    def test_substituted_cache_is_never_played(self):
        (self.path / "greeting.wav").write_bytes(b"other speech")
        self.voice.speak("Hello!", social=True)
        self.wait_idle()
        self.assertEqual(self.launch.call_args.args[0], ["/usr/bin/say"])

    def test_verified_clip_uses_afplay_and_failure_uses_say(self):
        self.launch.side_effect = [Player(code=1), self.player]
        with patch.object(live, "_clip", return_value=self.path / 'greeting.wav'):
            self.voice.speak("Hello!", social=True)
            self.wait_idle()
        self.assertEqual(self.launch.call_args_list[0].args[0][0], "/usr/bin/afplay")
        self.assertEqual(self.player.input.strip(), b"Hello!")

    def test_stop_and_close_cancel_playback_without_late_fallback(self):
        self.player.block = True
        self.voice.speak("Still working on it.")
        self.assertTrue(self.player.entered.wait(1))
        self.assertTrue(self.voice.playing)
        self.voice.stop()
        self.assertTrue(self.player.ended.wait(1))
        self.wait_idle()
        self.voice.close()
        self.voice.speak("Do not speak after closing")
        self.assertEqual(self.launch.call_count, 1)

    def test_new_reply_interrupts_old_one(self):
        first = Player(block=True)
        self.launch.side_effect = [first, self.player]
        self.voice.speak("Let me check.")
        self.assertTrue(first.entered.wait(1))
        self.voice.speak("Done.")
        self.assertTrue(first.ended.wait(1))
        self.wait_idle()
        self.assertEqual(self.player.input.strip(), b"Done.")

    def test_dynamic_worker_starts_playback_only_after_pcm_and_stops_when_closed(self):
        # No device: exercise the real IPC protocol against an isolated subprocess.
        script = """
import sys
for line in sys.stdin:
    print('playing', flush=True)
    sys.stdin.readline()
"""
        proc = self._worker(script)
        try:
            with patch.object(live, "_neural", return_value=proc):
                self.voice.speak("Here is an answer.")
                limit = time.monotonic() + 2
                while not self.voice.playing and time.monotonic() < limit:
                    time.sleep(.005)
                self.assertTrue(self.voice.playing)
                self.voice.close()
                self.wait_idle()
                proc.wait(timeout=2)
                self.launch.assert_not_called()
        finally:
            proc.kill()
            proc.wait()

    def test_failed_neural_start_falls_back_to_native(self):
        proc = self._worker("import sys; sys.stdin.readline(); sys.exit(1)")
        try:
            with patch.object(live, "_neural", return_value=proc):
                self.voice.speak("The answer is here.")
                self.wait_idle()
            self.assertEqual(self.launch.call_args.args[0], ["/usr/bin/say"])
            self.assertEqual(self.player.input, b"The answer is here.")
        finally:
            proc.kill()
            proc.wait()

    def _worker(self, script):
        return self.real_popen([sys.executable, "-I", "-c", script], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, bufsize=0)

    def test_selected_mac_voice_bypasses_clips_and_neural_speech(self):
        self.voice.close()
        self.voice = live.LiveSpeech("say:Karen")
        self.addCleanup(self.voice.close)
        with patch.object(live, "_clip") as clip, patch.object(live, "_neural") as neural:
            self.voice.speak("Hello!", social=True)
            self.wait_idle()
            self.voice.speak("Here's the result.")
            self.wait_idle()
            self.assertEqual(self.launch.call_count, 2)
            for call in self.launch.call_args_list:
                self.assertEqual(call.args[0], ["/usr/bin/say", "-v", "Karen"])
            clip.assert_not_called()
            neural.assert_not_called()
