"""Offline DSP and integration tests for Smart Turn v3.2, PBFDAF AEC, and barge-in talk-over."""

from __future__ import annotations

import math
from types import SimpleNamespace
import unittest

import numpy as np

from flow import aec, smart_turn, turn_policy
from flow.audio import BLOCK
from flow.session import Session
from tests.test_session import FakeMic, FakeTranscriber


def _speech_like(rng: np.random.Generator, n: int, *, amp: float = 0.25) -> np.ndarray:
    """Deterministic broadband modulated signal resembling speech spectrum."""
    raw = rng.standard_normal(n).astype(np.float32)
    # Simple moving-average coloration + slow syllabic amplitude envelope.
    kernel = np.array([0.25, 0.5, 0.25], dtype=np.float32)
    colored = np.convolve(raw, kernel, mode="same")
    t = np.arange(n, dtype=np.float32) / float(aec.SAMPLE_RATE)
    env = 0.55 + 0.45 * np.sin(2.0 * math.pi * 3.5 * t)
    sig = colored * env
    rms = float(np.sqrt(np.mean(sig * sig))) or 1.0
    return (sig * (amp / rms)).astype(np.float32)


class SmartTurnTest(unittest.TestCase):
    def test_extract_log_mel_features_shape_finite_and_padded(self):
        short = np.linspace(-0.2, 0.2, 16_000, dtype=np.float32)
        feat = smart_turn.extract_log_mel_features(short)
        self.assertEqual(feat.shape, (1, smart_turn.N_MELS, smart_turn.N_FRAMES))
        self.assertEqual(feat.dtype, np.float32)
        self.assertTrue(np.all(np.isfinite(feat)))
        # Longer audio trims cleanly to last 8 seconds.
        long_wav = np.zeros(smart_turn.WINDOW_SAMPLES + 8_000, dtype=np.float32)
        feat_long = smart_turn.extract_log_mel_features(long_wav)
        self.assertEqual(feat_long.shape, (1, smart_turn.N_MELS, smart_turn.N_FRAMES))

    def test_predictor_fails_open_and_supports_3d_mel_and_2d_waveform(self):
        missing = smart_turn.SmartTurnPredictor(model_path=smart_turn.Path("/nonexistent/smart-turn.onnx"))
        self.assertFalse(missing.available)
        self.assertIsNone(missing.predict(np.zeros(4096, dtype=np.float32)))

        class FakeSess:
            def __init__(self, shape, value):
                self._shape = shape
                self._value = value
                self.seen_shape = None

            def get_inputs(self):
                return [SimpleNamespace(name="input_features", shape=self._shape)]

            def run(self, _out, feed):
                self.seen_shape = feed["input_features"].shape
                return [np.array([[self._value]], dtype=np.float32)]

        s3 = FakeSess((1, 80, 800), 0.88)
        p3 = smart_turn.SmartTurnPredictor(session=s3)
        self.assertTrue(p3.available)
        self.assertAlmostEqual(p3.predict(np.zeros(8000, dtype=np.float32)), 0.88, places=5)
        self.assertEqual(s3.seen_shape, (1, 80, 800))

        s2 = FakeSess((1, 128000), 1.4)
        p2 = smart_turn.SmartTurnPredictor(session=s2)
        self.assertEqual(p2.predict(np.ones(8000, dtype=np.float32)), 1.0)
        self.assertEqual(s2.seen_shape, (1, smart_turn.WINDOW_SAMPLES))

    def test_fused_settle_sec_combines_prosody_and_syntax(self):
        self.assertEqual(turn_policy.fused_settle_sec("open Notes", turn_prob=None, base_sec=0.85), 0.85)
        # High completion prob tightens complete commands.
        self.assertLess(turn_policy.fused_settle_sec("open Notes", turn_prob=0.90, base_sec=0.85), 0.5)
        # Low completion prob extends even syntactically complete text.
        self.assertGreaterEqual(turn_policy.fused_settle_sec("open Notes", turn_prob=0.15, base_sec=0.85), 1.8)
        # Unfinished sentences stay protected.
        self.assertGreaterEqual(turn_policy.fused_settle_sec("open Notes and", turn_prob=0.40, base_sec=0.85), 2.8)
        self.assertGreaterEqual(turn_policy.fused_settle_sec("open Notes and", turn_prob=0.92, base_sec=0.85), 2.0)


class AcousticEchoCancellationTest(unittest.TestCase):
    def test_playback_reference_ring_alignment_resampling_and_clear(self):
        ring = aec.PlaybackReferenceRing(capacity=16_000)
        src = np.linspace(-0.5, 0.5, 2205, dtype=np.float32)  # 0.1s at 22050 Hz
        ring.push(src, sample_rate=22_050)
        self.assertTrue(ring.active())
        out = ring.pop(1024)
        self.assertIsNotNone(out)
        self.assertEqual(out.shape, (1024,))
        self.assertTrue(np.all(np.isfinite(out)))
        ring.clear()
        self.assertFalse(ring.active())
        self.assertIsNone(ring.pop(1024))

    def test_echo_path_filter_achieves_high_erle_on_multitap_room_echo(self):
        rng = np.random.default_rng(42)
        n_blocks = 40
        total = n_blocks * BLOCK
        ref = _speech_like(rng, total, amp=0.25)

        # Realistic delayed 3-tap room impulse response (~8 ms delay + reflections).
        rir = np.zeros(220, dtype=np.float32)
        rir[128] = 0.60
        rir[160] = 0.25
        rir[192] = -0.10
        mic = np.convolve(ref, rir)[:total].astype(np.float32)

        filt = aec.EchoPathFilter()
        late_mic_e = 0.0
        late_clean_e = 0.0
        for i in range(n_blocks):
            s = i * BLOCK
            e = s + BLOCK
            res = filt.process_block(mic[s:e], ref[s:e])
            if i >= 20:
                late_mic_e += float(np.sum(mic[s:e] ** 2))
                late_clean_e += float(np.sum(res.clean ** 2))
        erle_db = 10.0 * math.log10(max(late_mic_e, 1e-12) / max(late_clean_e, 1e-12))
        self.assertGreaterEqual(erle_db, 12.0, f"expected >= 12 dB ERLE, got {erle_db:.2f} dB")

    def test_talk_over_detector_rejects_pure_echo_and_catches_human_barge_in(self):
        rng = np.random.default_rng(7)
        n_blocks = 40
        total = n_blocks * BLOCK
        ref = _speech_like(rng, total, amp=0.28)
        rir = np.zeros(200, dtype=np.float32)
        rir[96] = 0.55
        rir[132] = 0.20
        echo_only = np.convolve(ref, rir)[:total].astype(np.float32)

        # Pure TTS echo must never falsely trigger barge-in (even without Silero ONNX).
        det = aec.TalkOverDetector(use_vad=False)
        for i in range(n_blocks):
            s = i * BLOCK
            ev = det.push(echo_only[s : s + BLOCK], ref[s : s + BLOCK])
            self.assertFalse(ev.triggered, f"false barge-in at block {i} (erle={ev.erle_db:.1f} dB)")

        # Adding near-end human speech on top of TTS echo triggers cleanly within a few blocks.
        near_speech = _speech_like(np.random.default_rng(99), 8 * BLOCK, amp=0.30)
        triggered_at = None
        captured = []
        for i in range(8):
            s = i * BLOCK
            ref_blk = ref[20 * BLOCK + s : 20 * BLOCK + s + BLOCK]
            mic_blk = echo_only[20 * BLOCK + s : 20 * BLOCK + s + BLOCK] + near_speech[s : s + BLOCK]
            ev = det.push(mic_blk, ref_blk)
            if ev.triggered:
                triggered_at = i
                captured = ev.clean_blocks
                break
        self.assertIsNotNone(triggered_at)
        self.assertLessEqual(triggered_at, 4)
        self.assertGreaterEqual(len(captured), 2)

    def test_is_safe_barge_in_confirmation_guardrail(self):
        # Never allow barge-in talk-over to auto-approve a confirmation prompt.
        self.assertFalse(aec.is_safe_barge_in_confirmation("yes", was_barge_in=True, capture_kind="approval"))
        self.assertFalse(aec.is_safe_barge_in_confirmation("approve all", was_barge_in=True, capture_kind="approval"))
        # Negatives and stops always allowed; normal non-barge-in approval always allowed.
        self.assertTrue(aec.is_safe_barge_in_confirmation("stop", was_barge_in=True, capture_kind="approval"))
        self.assertTrue(aec.is_safe_barge_in_confirmation("deny", was_barge_in=True, capture_kind="approval"))
        self.assertTrue(aec.is_safe_barge_in_confirmation("yes", was_barge_in=False, capture_kind="approval"))
        self.assertTrue(aec.is_safe_barge_in_confirmation("yes open notes", was_barge_in=True, capture_kind="task"))

    def test_talk_over_detector_vad_requires_energy_above_residual_floor(self):
        rng = np.random.default_rng(11)
        ref = _speech_like(rng, BLOCK, amp=0.25)
        quiet_leak = _speech_like(np.random.default_rng(12), BLOCK, amp=0.024)
        loud_voice = _speech_like(np.random.default_rng(13), BLOCK, amp=0.18)

        det = aec.TalkOverDetector(use_vad=True)
        det._vad_score = lambda _clean: 0.95  # type: ignore[method-assign]

        # Even if Silero VAD hears TTS leakage (0.95), low clean_rms near the residual
        # floor must NOT falsely trigger barge-in.
        for i in range(10):
            ev = det.push(quiet_leak, np.zeros(BLOCK, dtype=np.float32))
            self.assertFalse(ev.triggered, f"false VAD barge-in on quiet leak at block {i}")

        # Genuine near-end voice rising well above 1.8x the residual floor triggers cleanly.
        triggered = False
        for _ in range(5):
            ev = det.push(loud_voice + ref * 0.0, np.zeros(BLOCK, dtype=np.float32))
            if ev.triggered:
                triggered = True
                break
        self.assertTrue(triggered)


class SessionBargeInIntegrationTest(unittest.TestCase):
    def test_session_barge_in_stops_speaker_and_preserves_default_half_duplex(self):
        rng = np.random.default_rng(123)
        ref_blocks = [_speech_like(rng, BLOCK, amp=0.25) for _ in range(12)]
        near_blocks = [ref_blocks[i] * 0.5 + _speech_like(np.random.default_rng(200 + i), BLOCK, amp=0.35) for i in range(6)]

        class FakeSpeaker:
            def __init__(self, ref):
                self.speaking = True
                self.playback_ref = ref
                self.stopped = 0

            def stop(self):
                self.stopped += 1
                self.speaking = False

        # Default barge_in=False stays completely deaf while speaking.
        ring1 = aec.PlaybackReferenceRing()
        for b in ref_blocks[:6]:
            ring1.push(b, sample_rate=aec.SAMPLE_RATE)
        mic1 = FakeMic()
        mic1._blocks = list(near_blocks)
        sp1 = FakeSpeaker(ring1)
        s1 = Session(asr=FakeTranscriber([]), mic=mic1, speaker=sp1, barge_in=False)
        self.addCleanup(s1.close)
        s1._mic_started = True
        s1._pump_audio()
        self.assertEqual(sp1.stopped, 0)
        self.assertTrue(sp1.speaking)
        self.assertFalse(s1.last_utterance_was_barge_in)

        # barge_in=True detects near-end speech, stops speaker, and seeds utterance!
        ring2 = aec.PlaybackReferenceRing()
        for b in ref_blocks[:6]:
            ring2.push(b, sample_rate=aec.SAMPLE_RATE)
        mic2 = FakeMic()
        mic2._blocks = list(near_blocks)
        sp2 = FakeSpeaker(ring2)
        s2 = Session(asr=FakeTranscriber([]), mic=mic2, speaker=sp2, barge_in=True)
        self.addCleanup(s2.close)
        s2._talk_over = aec.TalkOverDetector(use_vad=False, warmup_blocks=1, sustained_blocks=2)
        s2._mic_started = True
        s2._pump_audio()
        self.assertEqual(sp2.stopped, 1)
        self.assertFalse(sp2.speaking)
        self.assertTrue(s2.last_utterance_was_barge_in)
        self.assertGreaterEqual(len(s2._utter), 2)

    def test_speaker_enable_disable_playback_ref(self):
        from flow import speak

        fake_synth = SimpleNamespace(playback_ref=None)
        sp = speak.Speaker.__new__(speak.Speaker)
        sp.playback_ref = None
        sp._synth = fake_synth
        sp._live = lambda: fake_synth

        ring = sp.enable_playback_ref()
        self.assertIsNotNone(ring)
        self.assertIs(sp.playback_ref, ring)
        self.assertIs(fake_synth.playback_ref, ring)

        sp.disable_playback_ref()
        self.assertIsNone(sp.playback_ref)
        self.assertIsNone(fake_synth.playback_ref)

    def test_session_send_keep_listening_preserves_utter_and_state(self):
        from flow.session import State

        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        self.addCleanup(s.close)
        s.draft.append("first clause")
        s._set_state(State.LISTENING)
        s._utter = [np.zeros(BLOCK, dtype=np.float32)]

        out = s.send(dictate=True, keep_listening=True)
        self.assertEqual(out, "first clause")
        self.assertEqual(s.draft.text, "")
        self.assertIs(s.state, State.LISTENING)
        self.assertEqual(len(s._utter), 1)

    def test_session_take_note_draft_keep_listening_preserves_utter_and_state(self):
        from flow.session import State

        s = Session(asr=FakeTranscriber([]), mic=FakeMic())
        self.addCleanup(s.close)
        s.draft.append("note clause")
        s._set_state(State.LISTENING)
        s._utter = [np.zeros(BLOCK, dtype=np.float32)]

        out = s.take_note_draft(keep_listening=True)
        self.assertEqual(out, "note clause")
        self.assertEqual(s.draft.text, "")
        self.assertIs(s.state, State.LISTENING)
        self.assertEqual(len(s._utter), 1)


if __name__ == "__main__":
    unittest.main()
