"""Unit tests for the opt-in Hindi (Koyal) and English & Hindi (Qwen3) speech builds."""

from __future__ import annotations

import hashlib
import io
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from flow import languages, parakeet, transcribe_runtime
from flow.home import models as models_mod
from flow.profile import PARAKEET_MODELS

STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class TestHindiModelCatalog(unittest.TestCase):
    def test_variants_are_pinned_and_listed_in_profile_and_models(self):
        self.assertEqual(PARAKEET_MODELS, parakeet.VARIANT_CHOICES)
        for key in ("koyal-hi-int8", "qwen3-0.6b"):
            self.assertIn(key, parakeet.VARIANTS)
            self.assertIn(key, models_mod.BY_VARIANT)
            variant = parakeet.VARIANTS[key]
            self.assertEqual(len(variant.revision), 40)
            for f in variant.files:
                self.assertEqual(len(f.sha256), 64)
                self.assertGreater(f.size, 0)
        self.assertEqual(parakeet.VARIANTS["koyal-hi-int8"].model_name, "nemo-conformer-tdt")
        self.assertFalse(parakeet.VARIANTS["koyal-hi-int8"].dev_vocab_supported)
        self.assertEqual(parakeet.VARIANTS["qwen3-0.6b"].runtime, "transcribe")
        self.assertIn("Qwen3", languages.UNSUPPORTED_NOTE)
        self.assertIn("Koyal", languages.UNSUPPORTED_NOTE)

    def test_language_choices_keeps_english_default_and_persists_opt_in_builds(self):
        with mock.patch.object(parakeet, "missing_runtime", return_value=""):
            selected, choices = parakeet.language_choices("cpu", "", use_cache=False)
            self.assertEqual(selected, "v2-int8")
            self.assertEqual(choices, ("v2-int8", "int8", "qwen3-0.6b", "koyal-hi-int8"))

            selected_q, choices_q = parakeet.language_choices("cpu", "qwen3-0.6b", use_cache=False)
            self.assertEqual(selected_q, "qwen3-0.6b")
            self.assertIn("qwen3-0.6b", choices_q)

            selected_k, choices_k = parakeet.language_choices("cpu", "koyal-hi-int8", use_cache=False)
            self.assertEqual(selected_k, "koyal-hi-int8")
            self.assertIn("koyal-hi-int8", choices_k)

    def test_koyal_disables_english_dev_vocab(self):
        asr = parakeet.ParakeetTranscriber("koyal-hi-int8", dev_vocab=True)
        self.assertFalse(asr.dev_vocab)

    def test_make_transcriber_routes_qwen3_to_transcribe_runtime(self):
        asr = parakeet.make_transcriber("qwen3-0.6b")
        self.assertIsInstance(asr, transcribe_runtime.TranscribeTranscriber)
        self.assertEqual(asr.variant, "qwen3-0.6b")
        self.assertEqual(asr.engine, "parakeet")


class TestTranscribeRuntime(unittest.TestCase):
    def test_pinned_runtime_archives_have_valid_sha256s(self):
        for key, rt in transcribe_runtime.RUNTIMES.items():
            self.assertEqual(len(rt.archive_sha256), 64, key)
            self.assertTrue(rt.files, key)
            for f in rt.files:
                self.assertEqual(len(f.sha256), 64, f.name)
                self.assertGreater(f.size, 0, f.name)

    def test_extract_and_verify_runtime(self):
        payload = b"hello transcribe runtime"
        digest = hashlib.sha256(payload).hexdigest()
        rt = transcribe_runtime.NativeRuntime(
            "test-plat", "test.tar.gz", 100, digest, "libtest.dylib",
            (transcribe_runtime.NativeFile("libtest.dylib", len(payload), digest),),
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            archive = root / "test.tar.gz"
            with tarfile.open(archive, "w:gz") as tf:
                info = tarfile.TarInfo("pkg/libtest.dylib")
                info.size = len(payload)
                tf.addfile(info, io.BytesIO(payload))
            dest = root / rt.dirname
            transcribe_runtime.extract_verified_archive(archive, rt, dest)
            self.assertTrue(transcribe_runtime.runtime_present(rt, root))
            verified = transcribe_runtime.verify_runtime(rt, root)
            self.assertEqual(verified, dest / "libtest.dylib")

            # Tampering is caught before dlopen.
            verified.write_bytes(b"corrupted" + b"!" * (len(payload) - 9))
            with self.assertRaises(parakeet.NotAvailable):
                transcribe_runtime.verify_runtime(rt, root)

    def test_transcribe_transcriber_cleans_and_records_filler_drop(self):
        class FakeHandle:
            def __init__(self, out):
                self._out = out
                self.closed = False

            def run(self, _audio):
                return self._out

            def close(self):
                self.closed = True

        asr = transcribe_runtime.TranscribeTranscriber("qwen3-0.6b")
        asr._handle = FakeHandle("Um, hello Priya.")
        self.assertEqual(asr.text(np.zeros(1600, dtype=np.float32), final=True), "Hello Priya.")
        self.assertEqual(asr.take_drops(), [])

        asr._handle = FakeHandle("Uh")
        self.assertEqual(asr.text(np.zeros(1600, dtype=np.float32), final=True), "")
        drops = asr.take_drops()
        self.assertEqual(len(drops), 1)
        self.assertEqual(drops[0].reason, "filler")

        ids = dict(asr.identity())
        self.assertEqual(ids["engine"], "parakeet-qwen3-0.6b")
        self.assertIn("transcribe.cpp@v0.6.0", ids["runtime"])
        self.assertEqual(transcribe_runtime._strip_asr_header("language Hindi<asr_text>नमस्ते"), "नमस्ते")
        self.assertEqual(transcribe_runtime._strip_asr_header("language None<asr_text>"), "")
        self.assertEqual(transcribe_runtime._strip_asr_header("Plain text"), "Plain text")
        asr.unload()
        self.assertFalse(asr.loaded)


class TestSpeechSettingsRendersNewModels(unittest.TestCase):
    def test_settings_renders_custom_family_and_hints(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const document = {head: {appendChild() {}}, querySelector: () => null, addEventListener() {}};
const window = {FlowPages: {register() {}}};
const sandbox = {window, document, console, setTimeout, clearTimeout};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const context = {esc: (value) => String(value), icon: () => '', C: {}, HERE: 'this Mac'};
const html = window.FlowSettings.render('speech', {speech_model: {
  active: 'qwen3-0.6b', engine: 'parakeet', state: 'ready', label: 'English & Hindi (Qwen3)',
  backend: 'metal', choices: ['v2-gpu', 'gpu', 'qwen3-0.6b', 'koyal-hi-int8'], show_selector: true,
  active_build: {key: 'qwen3-0.6b', language: 'English & Hindi (Qwen3)', family: 'Qwen3-ASR',
    precision: 'Q8_0', size_text: '814 MB'},
  options: [
    {key: 'v2-gpu', label: 'English only', english_only: true, installed: true, size_text: '862 MB'},
    {key: 'qwen3-0.6b', label: 'English & Hindi (Qwen3)', hint: '30 languages including English & Hindi',
      english_only: false, installed: true, size_text: '814 MB'},
    {key: 'koyal-hi-int8', label: 'Hindi (Koyal)', hint: 'Hindi Devanagari with punctuation · CPU',
      english_only: false, installed: false, size_text: '192 MB'},
  ],
}}, context);
assert.match(html, /Qwen3-ASR English &amp; Hindi \(Qwen3\) · Q8_0 · 814 MB · metal/);
assert.match(html, /30 languages including English &amp; Hindi/);
assert.match(html, /Hindi Devanagari with punctuation · CPU/);
assert.match(html, /Download Hindi \(Koyal\)/);
"""
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "settings.js"), str(STATIC / "settings_speech_agent.js")],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
