from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from flow import smart_turn
from flow.home import voicepacks
from test_home import Pumped


class _FakeResp(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class TestSmartTurnInstaller(unittest.TestCase):
    def test_download_verifies_sha256_and_writes_atomically(self):
        payload = b"smart-turn-test-model-bytes"
        good_sha = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            models_dir = Path(tmp)
            with mock.patch.dict(voicepacks.SMART_TURN_MODEL, {"sha256": good_sha, "size": len(payload)}), \
                 mock.patch("urllib.request.urlopen", return_value=_FakeResp(payload)):
                st = voicepacks.download_smart_turn(models_dir)
            self.assertTrue(st["installed"])
            self.assertFalse(st["downloading"])
            self.assertEqual(voicepacks.smart_turn_path(models_dir).read_bytes(), payload)

            removed = voicepacks.remove_smart_turn(models_dir)
            self.assertFalse(removed["installed"])
            self.assertFalse(voicepacks.smart_turn_path(models_dir).exists())

    def test_download_rejects_bad_sha256_and_cleans_part(self):
        payload = b"corrupted-bytes"
        with tempfile.TemporaryDirectory() as tmp:
            models_dir = Path(tmp)
            with mock.patch.dict(voicepacks.SMART_TURN_MODEL, {"sha256": "0" * 64, "size": len(payload)}), \
                 mock.patch("urllib.request.urlopen", return_value=_FakeResp(payload)):
                with self.assertRaises(ValueError):
                    voicepacks.download_smart_turn(models_dir)
            target = voicepacks.smart_turn_path(models_dir)
            self.assertFalse(target.exists())
            self.assertFalse(target.with_name(f".{target.name}.part").exists())
            st = voicepacks.smart_turn_status(models_dir)
            self.assertFalse(st["installed"])
            self.assertIn("checksum", st["error"].lower())

    def test_predictor_loads_when_model_appears_without_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            model_path = Path(tmp) / "smart-turn-v3.2-cpu.onnx"
            pred = smart_turn.SmartTurnPredictor(model_path=model_path)
            self.assertFalse(pred.available)
            # Now simulate file arriving after one-click download.
            model_path.write_bytes(b"fake-onnx")
            fake_session = mock.MagicMock()
            fake_inp = mock.MagicMock()
            fake_inp.name = "input_features"
            fake_inp.shape = (1, 80, 800)
            fake_session.get_inputs.return_value = [fake_inp]
            fake_ort = mock.MagicMock()
            fake_ort.InferenceSession.return_value = fake_session
            with mock.patch.dict("sys.modules", {"onnxruntime": fake_ort}):
                self.assertTrue(pred.available)

    def test_settings_api_routes_for_privacy_shield_and_smart_turn(self):
        h = Pumped(self)
        code, data = h.call("POST", "/api/settings/privacy_shield", {"on": False, "extra_apps": ["MyVault"]})
        self.assertEqual(code, 200)
        self.assertFalse(data["privacy_shield"]["enabled"])
        self.assertEqual(data["privacy_shield"]["extra_apps"], ["MyVault"])

        with mock.patch.object(voicepacks, "smart_turn_status", return_value={"id": "smart-turn-v3.2-cpu", "installed": False, "downloading": False}):
            code, st = h.call("POST", "/api/settings/smart_turn", {"action": "status"})
        self.assertEqual(code, 200)
        self.assertFalse(st["installed"])


if __name__ == "__main__":
    unittest.main()
