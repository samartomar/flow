from unittest import TestCase, mock
import numpy as np
from flow.session import Session, DICTATE
from flow.audio import BLOCK
from flow.speech_edges import trim_leading_noise
from test_session import FakeMic, FakeTranscriber, LOUD


class Dictate(TestCase):
    def test_soft_start_pause_and_release_are_in_the_same_recording(self):
        mic = FakeMic()
        s = Session(asr=FakeTranscriber([]), mic=mic)
        self.addCleanup(s.close)
        s.mode = DICTATE
        soft = np.full(BLOCK, .002, dtype=np.float32)
        with mock.patch('flow.session.sys.platform', 'darwin'), mock.patch.object(s.worker, 'submit_final') as send:
            s.talk_start()
            mic._blocks = [soft]*12 + [LOUD]*5 + [soft]*20
            s._pump_audio()
            mic._blocks = [LOUD]
            s.talk_end()
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0].size, BLOCK*38)

    def test_uncertain_speech_before_a_loud_word_is_retained(self):
        audio = np.ones(32000, dtype=np.float32)
        with mock.patch('flow.speech_edges._scores', return_value=[.32]*28 + [.98]*5):
            self.assertIs(trim_leading_noise(audio), audio)

    def test_release_without_a_tick_keeps_short_value(self):
        s = Session(asr=FakeTranscriber(["789"]), mic=FakeMic())
        self.addCleanup(s.close)
        with mock.patch("flow.session.sys.platform", "darwin"):
            s.talk_start()
            s.mic._blocks = [LOUD]*3
            self.assertTrue(s.talk_end())
            self.assertEqual(s.hold_audio()["deaf"], 0)

    def test_noise_only_acknowledgement_does_not_reach_paste(self):
        from flow.speech_edges import noise_acknowledgement
        for size in (5120, 9216):
            samples = np.zeros(size, dtype=np.float32)
            with mock.patch('flow.speech_edges._scores', return_value=[.09] * (size // 512)):
                self.assertTrue(noise_acknowledgement(samples, "Mm-hmm."))
                self.assertTrue(noise_acknowledgement(samples, "Hmm…"))
                for word in ("four", "no", "789", "Mm-hmm, go on.", "I said mm-hmm"):
                    self.assertFalse(noise_acknowledgement(samples, word))
            with mock.patch('flow.speech_edges._scores', return_value=[.01, .18, .01]):
                self.assertFalse(noise_acknowledgement(samples, "Mm-hmm."))
            with mock.patch('flow.speech_edges._model', side_effect=OSError):
                self.assertFalse(noise_acknowledgement(samples, "Mm-hmm."))

    def test_only_noise_in_hands_free_finals_is_suppressed(self):
        from threading import Event
        from types import SimpleNamespace
        from flow.session import DecodeWorker, Utterance

        decoded = iter(["Mm-hmm.", "Mm-hmm.", "seven", "sentinel"])
        ready = Event()

        def recognize(audio, **kwargs):
            text = next(decoded)
            if text == "sentinel":
                ready.set()
            return text

        worker = DecodeWorker(SimpleNamespace(text=recognize))
        self.addCleanup(worker.close)
        samples = np.zeros(5120, dtype=np.float32)
        with mock.patch("flow.speech_edges._scores", return_value=[.01] * 10):
            for i, hands_free in enumerate([True, False, True, False]):
                worker.submit_final(samples, Utterance(i, samples, 0, dictation=hands_free))
            self.assertTrue(ready.wait(3))
        self.assertEqual([result[1] for result in worker.results()][:3], ["", "Mm-hmm.", "seven"])
