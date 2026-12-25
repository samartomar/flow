from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from flow import grounding, noca, profile as profile_mod, voice_id
from test_home import Pumped


class _FakeSpeakerSession:
    def __init__(self, embedding: np.ndarray) -> None:
        self._emb = np.asarray(embedding, dtype=np.float32)

    def get_inputs(self):
        return [SimpleNamespace(name="feats", shape=(1, 100, 80))]

    def run(self, _outputs, _feeds):
        return [self._emb[np.newaxis, :]]


class TestVoiceId(unittest.TestCase):
    def test_fbank_and_cosine_similarity(self):
        wav = np.sin(np.linspace(0, 200 * np.pi, 16_000, dtype=np.float32)) * 0.2
        feat = voice_id.extract_fbank_features(wav)
        self.assertEqual(feat.ndim, 3)
        self.assertEqual(feat.shape[0], 1)
        self.assertEqual(feat.shape[2], 80)
        self.assertAlmostEqual(voice_id.cosine_similarity(np.array([1.0, 0.0]), np.array([1.0, 0.0])), 1.0, places=5)
        self.assertAlmostEqual(voice_id.cosine_similarity(np.array([1.0, 0.0]), np.array([0.0, 1.0])), 0.0, places=5)

    def test_enroll_verify_manual_bypass_and_fail_open(self):
        wav = np.zeros(16_000, dtype=np.float32)
        with tempfile.TemporaryDirectory() as tmp:
            vp = Path(tmp) / "voiceprint.json"
            s_owner = _FakeSpeakerSession(np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32))
            v = voice_id.VoiceIdVerifier(voiceprint_path=vp, threshold=0.62, enabled=True, session=s_owner)

            # Unenrolled fails open.
            self.assertEqual(v.should_accept(wav, manual_hold=False), (True, None))

            st = v.enroll(wav)
            self.assertTrue(st["active"])
            self.assertEqual(st["enrolled_count"], 1)

            ok, score = v.should_accept(wav, manual_hold=False)
            self.assertTrue(ok)
            self.assertGreater(score, 0.99)

            # Different speaker rejected on hands-free, ALWAYS accepted on manual_hold.
            s_other = _FakeSpeakerSession(np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32))
            v_other = voice_id.VoiceIdVerifier(voiceprint_path=vp, threshold=0.62, enabled=True, session=s_other)
            ok2, score2 = v_other.should_accept(wav, manual_hold=False)
            self.assertFalse(ok2)
            self.assertLess(score2, 0.1)
            self.assertEqual(v_other.should_accept(wav, manual_hold=True), (True, None))

            # Disabled always passes.
            v_other.enabled = False
            self.assertEqual(v_other.should_accept(wav, manual_hold=False), (True, None))

            v.clear()
            self.assertEqual(v.status()["enrolled_count"], 0)

    def test_refuses_symlinked_voiceprint(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.json"
            real.write_text('{"schema": 1, "embeddings": []}', encoding="utf-8")
            link = Path(tmp) / "voiceprint.json"
            link.symlink_to(real)
            with self.assertRaises(OSError):
                voice_id.save_voiceprint(link, [[1.0, 0.0]])

    def test_profile_and_api_voice_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            p_path = Path(tmp) / "profile.json"
            p = profile_mod.Profile(path=p_path)
            p.voice_id_enabled = True
            p.voice_id_threshold = 0.72
            self.assertTrue(p.save())
            loaded = profile_mod.Profile(path=p_path)
            self.assertTrue(loaded.load())
            self.assertTrue(loaded.voice_id_enabled)
            self.assertAlmostEqual(loaded.voice_id_threshold, 0.72, places=2)

        h = Pumped(self)
        code, data = h.call("POST", "/api/settings/voice_id", {"on": True, "threshold": 0.7})
        self.assertEqual(code, 200)
        self.assertTrue(data["voice_id"]["enabled"])
        self.assertAlmostEqual(data["voice_id"]["threshold"], 0.7, places=2)


class TestGrounding(unittest.TestCase):
    def test_resolve_grounding_model_avoids_same_endpoint(self):
        primary = {"id": "muse-glimmer-30b", "base_url": "http://127.0.0.1:18870/v1"}
        same_port = {"id": "ui-tars-2b", "base_url": "http://127.0.0.1:18870/v1"}
        other_port = {"id": "swooplet-omni-2b", "base_url": "http://127.0.0.1:8088/v1"}
        self.assertIsNone(grounding.resolve_grounding_model(primary, [primary, same_port]))
        self.assertEqual(grounding.resolve_grounding_model(primary, [primary, same_port, other_port]), other_port)
        self.assertEqual(grounding.resolve_grounding_model(other_port, [primary]), other_port)

    def test_crop_parse_and_coordinate_roundtrip(self):
        box = grounding.compute_crop_box(1000, 800, 500, 400, zoom=2.0)
        self.assertEqual(box, (250, 200, 750, 600))
        rgb = np.zeros((800, 1000, 3), dtype=np.uint8).tobytes()
        png_bytes, cw, ch = grounding.crop_rgb_and_encode_png(rgb, 1000, 800, box, scale=2)
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual((cw, ch), (1000, 800))

        self.assertEqual(grounding.parse_grounding_point('{"x": 500, "y": 500}'), (500.0, 500.0))
        self.assertEqual(grounding.parse_grounding_point("<point>250 750</point>"), (250.0, 750.0))
        self.assertEqual(grounding.parse_grounding_point("(100, 200)"), (100.0, 200.0))
        self.assertIsNone(grounding.parse_grounding_point("no coords here"))

        sx, sy = grounding.map_crop_point_to_screen(box, cw, ch, 500.0, 500.0)
        self.assertEqual((sx, sy), (500.0, 400.0))

    def test_noca_refine_click_point_and_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = SimpleNamespace(
                noca_enabled=True,
                noca_auto_approve=True,
                noca_talkback=False,
                noca_continuous=False,
                noca_debug_log=False,
                noca_endpoint="",
                noca_model="",
                privacy_shield=True,
                privacy_shield_apps=[],
                save=lambda: True,
            )
            mgr = noca.NocaManager(profile=prof, root=Path(tmp))
            self.addCleanup(mgr.close)
            primary = {"id": "muse-glimmer-30b", "base_url": "http://127.0.0.1:18870/v1"}
            ground = {"id": "ui-tars-2b", "base_url": "http://127.0.0.1:8088/v1"}
            with mgr._lock:
                mgr._model = primary
                mgr._models = [primary, ground]
            snap = mgr.snapshot()
            self.assertEqual(snap["grounding_model"]["id"], "ui-tars-2b")

            rgb = np.zeros((400, 600, 3), dtype=np.uint8).tobytes()
            with mock.patch.object(mgr, "_llm_chat_once", return_value='{"x": 500, "y": 500}') as llm:
                pt = mgr.refine_click_point(label="Save", rgb=rgb, width=600, height=400, approx_x=300, approx_y=200)
            self.assertEqual(pt, (300.0, 200.0))
            self.assertEqual(llm.call_args.args[0]["id"], "ui-tars-2b")


if __name__ == "__main__":
    unittest.main()
