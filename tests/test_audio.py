"""Tests for the speech gate, and specifically for what it throws away.

A gate opens only after hearing something loud, so the quiet head of the word that
opened it is already past. In an accent that head is often the consonant — the
unaspirated stop, the soft fricative — and losing it turns "delete" into "leet".
"""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow.audio import (  # noqa: E402
    BLOCK,
    FLOOR_MAX_DB,
    PREROLL_BLOCKS,
    SpeechGate,
)
from flow.session import Session, State  # noqa: E402

LOUD = np.full(BLOCK, 0.2, dtype=np.float32)
QUIET = np.full(BLOCK, 0.0005, dtype=np.float32)  # room tone, not digital silence
SILENT = np.zeros(BLOCK, dtype=np.float32)


class TestPreroll(unittest.TestCase):
    def test_the_blocks_before_the_gate_opened_are_kept(self):
        gate = SpeechGate(preroll_blocks=4)
        for _ in range(10):
            gate.push(QUIET)
        started, _ = gate.push(LOUD)
        self.assertTrue(started)
        pre = gate.take_preroll()
        self.assertEqual(len(pre), 4, "the ring should be full")

    def test_the_opening_block_is_not_in_the_preroll(self):
        # The session appends that block itself; duplicating it would repeat audio.
        gate = SpeechGate(preroll_blocks=4)
        for _ in range(4):
            gate.push(QUIET)
        gate.push(LOUD)
        for block in gate.take_preroll():
            self.assertFalse(np.array_equal(block, LOUD))

    def test_taking_the_preroll_drains_it(self):
        gate = SpeechGate(preroll_blocks=4)
        for _ in range(4):
            gate.push(QUIET)
        gate.push(LOUD)
        self.assertEqual(len(gate.take_preroll()), 4)
        self.assertEqual(gate.take_preroll(), [])

    def test_a_second_utterance_does_not_begin_with_the_first(self):
        gate = SpeechGate(preroll_blocks=4, hang_ms=128.0)
        for _ in range(4):
            gate.push(QUIET)
        gate.push(LOUD)
        first = gate.take_preroll()
        self.assertEqual(len(first), 4)
        # Talk, stop, then start again with only one quiet block in between.
        for _ in range(5):
            gate.push(LOUD)
        for _ in range(5):
            gate.push(QUIET)
        self.assertFalse(gate.speaking)
        gate.push(LOUD)
        self.assertLessEqual(len(gate.take_preroll()), 5)

    def test_reset_clears_it(self):
        gate = SpeechGate(preroll_blocks=4)
        for _ in range(4):
            gate.push(QUIET)
        gate.reset()
        gate.push(LOUD)
        self.assertEqual(gate.take_preroll(), [])

    def test_zero_disables_it(self):
        gate = SpeechGate(preroll_blocks=0)
        for _ in range(4):
            gate.push(QUIET)
        gate.push(LOUD)
        self.assertEqual(gate.take_preroll(), [])

    def test_the_default_is_the_measured_one(self):
        # 256 ms. Measured: without pre-roll the gate drops 2.6% of the audio and
        # costs ~2.5% relative WER; any setting from 128 ms up restores it.
        self.assertEqual(PREROLL_BLOCKS, 4)
        self.assertEqual(SpeechGate()._preroll.maxlen, 4)

    def test_digital_silence_does_not_train_the_floor(self):
        # Regression: the pre-roll rearranged this branch, and the clamp that stops a
        # silent stretch making the gate hypersensitive lives inside it.
        gate = SpeechGate()
        before = gate.floor_db
        for _ in range(50):
            gate.push(SILENT)
        self.assertEqual(gate.floor_db, before)


class RecordingAsr:
    """Captures how much audio each final actually received."""

    def __init__(self):
        self.final_samples = []

    def load(self) -> None: ...
    def unload(self) -> None: ...
    loaded = True

    def text(self, audio: np.ndarray, *, final: bool = False) -> str:
        if final:
            self.final_samples.append(len(audio))
            return "captured"
        return ""


class ScriptedMic:
    def __init__(self, blocks):
        self._blocks = list(blocks)
        self.level_db = -60.0

    def start(self) -> None: ...
    def stop(self) -> None: ...

    @property
    def active(self) -> bool:
        return True

    def restart(self) -> None: ...

    def drain(self):
        out, self._blocks = self._blocks, []
        return out


class TestSessionKeepsTheOnset(unittest.TestCase):
    @staticmethod
    def _captured(preroll: int) -> int:
        """Samples the decoder received for one utterance at this pre-roll setting."""
        blocks = [QUIET] * 6 + [LOUD] * 10 + [QUIET] * 16
        asr = RecordingAsr()
        s = Session(asr=asr, mic=ScriptedMic(blocks))
        s.gate = SpeechGate(preroll_blocks=preroll)
        s.start()
        s.wait_idle(timeout=5.0)
        s.close()
        assert len(asr.final_samples) == 1, asr.final_samples
        return asr.final_samples[0]

    def test_the_utterance_gains_exactly_the_preroll(self):
        # Asserted as a difference rather than an absolute: the captured audio also
        # contains the hangover blocks, and pinning that total here would make this
        # test fail for a reason it is not about.
        without = self._captured(0)
        with_preroll = self._captured(PREROLL_BLOCKS)
        self.assertEqual(with_preroll - without, PREROLL_BLOCKS * BLOCK)

    def test_the_draft_still_arrives(self):
        blocks = [QUIET] * 6 + [LOUD] * 10 + [QUIET] * 16
        asr = RecordingAsr()
        s = Session(asr=asr, mic=ScriptedMic(blocks))
        s.start()
        s.wait_idle(timeout=5.0)
        self.assertEqual(s.draft.text, "captured")
        self.assertIs(s.state, State.DRAFT)
        s.close()


if __name__ == "__main__":
    unittest.main()


class TestQuietRoomFloor(unittest.TestCase):
    """The adaptive floor has to be able to descend to a real room.

    The first live-microphone run failed here: a quiet room with a USB mic measures
    about -96.7 dB, the floor was clamped at -70 and classified anything under -80 as
    digital silence, so it never trained at all. It stayed at its -55 dB start, the
    trigger stayed at -45, and the gate simply never opened. Every file-driven test
    fed it speech or literal zeros, and neither is a room.
    """

    def _room(self, db, blocks=60, seed=7):
        rng = np.random.default_rng(seed)
        amp = 10 ** (db / 20)
        return [rng.normal(0, amp, BLOCK).astype(np.float32) for _ in range(blocks)]

    def test_the_floor_descends_to_a_quiet_room(self):
        gate = SpeechGate()
        for block in self._room(-96.7):
            gate.push(block)
        self.assertLess(gate.floor_db, -80.0)

    def test_a_normal_voice_then_opens_the_gate(self):
        gate = SpeechGate()
        for block in self._room(-96.7):
            gate.push(block)
        rng = np.random.default_rng(11)
        voice = rng.normal(0, 10 ** (-60 / 20), BLOCK).astype(np.float32)
        self.assertTrue(gate.push(voice)[0])

    def test_literal_zeros_are_still_not_a_room(self):
        # The clamp's real job: padded silence in a WAV must not train the floor.
        gate = SpeechGate()
        before = gate.floor_db
        for _ in range(50):
            gate.push(np.zeros(BLOCK, dtype=np.float32))
        self.assertEqual(gate.floor_db, before)

    def test_a_loud_room_still_cannot_deafen_the_gate(self):
        gate = SpeechGate()
        for block in self._room(-10.0):
            gate.push(block)
        self.assertLessEqual(gate.floor_db, FLOOR_MAX_DB)


class TestPortAudioGuardAndMicHardening(unittest.TestCase):
    def test_refresh_devices_refuses_while_output_stream_guard_or_open_active(self):
        from unittest import mock

        from flow import audio

        fake_sd = mock.Mock()
        with mock.patch.object(audio, "sd", fake_sd):
            self.assertEqual(audio.active_output_streams(), 0)
            with audio.output_stream_guard():
                self.assertEqual(audio.active_output_streams(), 1)
                self.assertFalse(audio.refresh_devices())
                fake_sd._terminate.assert_not_called()
            self.assertEqual(audio.active_output_streams(), 0)
            self.assertTrue(audio.refresh_devices())
            fake_sd._terminate.assert_called_once()

            # Simulate an active background open thread.
            with audio._pa_lock:
                audio._active_opens += 1
            try:
                self.assertFalse(audio.refresh_devices())
                self.assertEqual(fake_sd._terminate.call_count, 1)
            finally:
                with audio._pa_lock:
                    audio._active_opens = max(0, audio._active_opens - 1)
            self.assertTrue(audio.refresh_devices())
            self.assertEqual(fake_sd._terminate.call_count, 2)

    def test_mic_callback_never_drops_newest_block_when_full_and_ignores_non_finite_level(self):
        from flow import audio

        mic = audio.Mic(max_blocks=2)
        b1 = np.full(BLOCK, 0.1, dtype=np.float32)
        b2 = np.full(BLOCK, 0.2, dtype=np.float32)
        b3 = np.full(BLOCK, 0.3, dtype=np.float32)
        mic._callback(b1, BLOCK, None, None)
        mic._callback(b2, BLOCK, None, None)
        mic._callback(b3, BLOCK, None, None)
        drained = mic.drain()
        self.assertEqual(len(drained), 2)
        self.assertTrue(np.allclose(drained[-1], b3))
        self.assertEqual(mic.dropped, 1)

        prev_level = mic.level_db
        mic._callback(np.full(BLOCK, np.nan, dtype=np.float32), BLOCK, None, None)
        self.assertEqual(mic.level_db, prev_level)

    def test_speech_gate_ignores_non_finite_blocks(self):
        gate = SpeechGate()
        before_floor = gate.floor_db
        before_level = gate.last_level_db
        self.assertEqual(gate.push(np.full(BLOCK, np.nan, dtype=np.float32)), (False, False))
        self.assertEqual(gate.push(np.full(BLOCK, np.inf, dtype=np.float32)), (False, False))
        self.assertFalse(gate.speaking)
        self.assertEqual(gate.floor_db, before_floor)
        self.assertEqual(gate.last_level_db, before_level)
        self.assertEqual(gate.take_preroll(), [])

    def test_mic_use_restores_device_and_returns_refusal_on_open_error(self):
        from unittest import mock

        from flow import audio

        mic = audio.Mic(device=1)
        mic.want = "OldMic"
        mic._stream = mock.Mock()
        with mock.patch.object(mic, "stop"), \
                mock.patch.object(mic, "refresh", return_value=True), \
                mock.patch.object(audio, "find_input", return_value=2), \
                mock.patch.object(mic, "start", side_effect=[OSError("busy"), None]):
            why = mic.use("NewMic")
        self.assertIn("could not switch", why)
        self.assertEqual((mic._device, mic.want), (1, "OldMic"))

        # Even if reopening the old device fails too, it returns a string rather than raising.
        with mock.patch.object(mic, "stop"), \
                mock.patch.object(mic, "refresh", return_value=True), \
                mock.patch.object(audio, "find_input", return_value=2), \
                mock.patch.object(mic, "start", side_effect=OSError("no device")):
            why = mic.use("NewMic")
        self.assertIn("previous microphone failed", why)
        self.assertEqual((mic._device, mic.want), (1, "OldMic"))

    def test_mic_use_refuses_while_output_stream_is_active(self):
        from flow import audio

        mic = audio.Mic()
        with audio.output_stream_guard():
            self.assertIn("reply", mic.use("Headset"))

    def test_rms_db_matches_definition_without_temp_square(self):
        from flow.audio import rms_db

        self.assertEqual(rms_db(np.zeros(0, dtype=np.float32)), -180.0)
        self.assertAlmostEqual(rms_db(LOUD), 20.0 * np.log10(0.2 + 1e-9), places=4)
        self.assertAlmostEqual(rms_db(LOUD.reshape(-1, 1)), 20.0 * np.log10(0.2 + 1e-9), places=4)

    def test_mac_host_app_reads_process_table_once(self):
        from unittest import mock

        from flow import audio

        ps_out = "  10     1 /sbin/launchd\n  20    10 /Applications/Claude.app/Contents/MacOS/Claude\n  30    20 /usr/bin/python3\n"
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout=ps_out)) as run:
            self.assertEqual(audio.mac_host_app(pid=30), "Claude")
        run.assert_called_once()

    def test_background_open_fetches_device_name_in_worker(self):
        from unittest import mock

        from flow import audio

        fake_sd = mock.Mock()
        fake_stream = mock.Mock(device=0)
        fake_sd.InputStream.return_value = fake_stream
        fake_sd.query_devices.return_value = {"name": "Worker Mic"}
        mic = audio.Mic()
        with mock.patch.object(audio, "sd", fake_sd):
            mic.start_in_background()
            mic._open_thread.join(2.0)
            self.assertTrue(mic.finish_start())
        self.assertEqual(mic.opened_name, "Worker Mic")
        # Only called once inside worker, not again inside _accept_stream.
        fake_sd.query_devices.assert_called_once_with(0)
        mic.stop(wait=True)

    def test_mic_stop_bounds_deadlocked_portaudio_stop_and_allows_reopen(self):
        import threading
        import time
        from unittest import mock

        from flow import audio

        release_stop = threading.Event()
        stop_entered = threading.Event()
        closed_first = threading.Event()
        callbacks: list[dict] = []

        class _FakeStream:
            def __init__(self, *, block_on_stop: bool, device: int = 0, **kw):
                self._block_on_stop = block_on_stop
                self.device = device
                self.active = False
                self.callback = kw.get("callback")
                self.finished_callback = kw.get("finished_callback")
                callbacks.append({"cb": self.callback, "fin": self.finished_callback, "stream": self})

            def start(self):
                self.active = True

            def stop(self):
                self.active = False
                if self._block_on_stop:
                    stop_entered.set()
                    release_stop.wait(timeout=5.0)

            def close(self):
                self.active = False
                if self._block_on_stop:
                    closed_first.set()

        created = [0]

        def _make_stream(**kw):
            created[0] += 1
            return _FakeStream(block_on_stop=(created[0] == 1), **kw)

        fake_sd = mock.Mock()
        fake_sd.InputStream.side_effect = _make_stream
        fake_sd.query_devices.return_value = {"name": "Test Mic"}

        mic = audio.Mic()
        try:
            with mock.patch.object(audio, "sd", fake_sd), \
                    mock.patch.object(audio, "STOP_TIMEOUT_SEC", 0.05):
                mic.start()
                self.assertEqual(len(callbacks), 1)

                t0 = time.monotonic()
                mic.stop()
                elapsed = time.monotonic() - t0

                self.assertTrue(stop_entered.is_set())
                self.assertLess(elapsed, 0.5)
                self.assertIsNone(mic._stream)
                self.assertEqual(mic.stop_timeouts, 1)

                # Late callbacks on the wedged old stream must be ignored.
                callbacks[0]["cb"](np.full((BLOCK, 1), 0.5, dtype=np.float32), BLOCK, None, None)
                callbacks[0]["fin"]()
                self.assertEqual(mic.drain(), [])
                self.assertFalse(mic._ended)

                # refresh_devices must refuse while the wedged teardown is still in flight.
                self.assertFalse(audio.refresh_devices())
                fake_sd._terminate.assert_not_called()

                # Opening a fresh stream must work even while the old teardown thread is blocked.
                mic.start()
                self.assertEqual(len(callbacks), 2)
                b_new = np.full((BLOCK, 1), 0.25, dtype=np.float32)
                callbacks[1]["cb"](b_new, BLOCK, None, None)
                drained = mic.drain()
                self.assertEqual(len(drained), 1)
                self.assertTrue(np.allclose(drained[0], b_new[:, 0]))

                # Cleanly stop the new stream while the old one is still wedged.
                mic.stop()
                # Still refused until the first stream's teardown finishes.
                self.assertFalse(audio.refresh_devices())
                fake_sd._terminate.assert_not_called()

                # Unblock the wedged teardown thread and verify refresh_devices works again.
                release_stop.set()
                self.assertTrue(closed_first.wait(timeout=2.0))
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and audio._closing_streams > 0:
                    time.sleep(0.005)
                self.assertEqual(audio._closing_streams, 0)
                self.assertTrue(audio.refresh_devices())
                fake_sd._terminate.assert_called_once()
        finally:
            release_stop.set()
