import subprocess
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_home import Pumped

from flow import audio
from flow.home import models as models_mod
from flow.home.models import BY_VARIANT, Download


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class TestSpeechSettings(unittest.TestCase):
    def test_installed_local_build_has_privacy_and_open_dictate(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const document = {head: {appendChild() {}}, querySelector: () => null, addEventListener() {}};
const window = {FlowPages: {register() {}}};
const sandbox = {window, document, console, setTimeout, clearTimeout};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const context = {esc: (value) => String(value), icon: () => '', C: {}};
const html = window.FlowSettings.render('speech', {speech_model: {
  active: 'Parakeet', state: 'ready', size_text: '640 MB', choices: [], show_selector: false,
}}, context);
assert.match(html, /On this Mac\. Your voice never leaves it\./);
assert.match(html, /Parakeet/);
assert.match(html, /Open Dictate/);
assert.equal((html.match(/settings-speech-build/g) || []).length, 1);
assert.doesNotMatch(html, /<select/);
"""
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "settings.js"), str(STATIC / "settings_speech_agent.js")],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class TestSpeechModelApi(unittest.TestCase):
    def test_download_bytes_pause_and_resume_cross_the_public_settings_api(self):
        h = Pumped(self)
        h.home.build_choices = ("int8", "fp32")
        h.home.requested_build = "int8"
        h.session.asr = SimpleNamespace(engine="parakeet", variant="int8", loaded=True,
                                       loading=False, names=())
        name = BY_VARIANT["int8"].name
        h.home.models.downloads._jobs[name] = Download(
            name, done=400 * 1024 * 1024, total=640 * 1024 * 1024,
            cancel=threading.Event(),
        )
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, page = h.call("GET", "/api/settings")
            self.assertEqual(status, 200)
            card = page["speech_model"]
            self.assertEqual(card["state"], "downloading")
            self.assertEqual(card["download"]["done"], 400 * 1024 * 1024)
            self.assertEqual(card["download"]["total"], 640 * 1024 * 1024)
            self.assertTrue(card["dictation_available"])
            self.assertEqual(card["choices"], ["int8", "fp32"])
            status, page = h.call("POST", "/api/settings/build", {"action": "pause"})
            self.assertEqual(status, 200)
            self.assertEqual(page["speech_model"]["state"], "paused")
            with mock.patch.object(models_mod.threading, "Thread") as thread:
                status, page = h.call("POST", "/api/settings/build", {"action": "resume"})
                thread.return_value.start.assert_called_once_with()
            self.assertEqual(status, 200)
            self.assertEqual(page["speech_model"]["state"], "downloading")
            self.assertEqual(page["speech_model"]["download"]["done"], 400 * 1024 * 1024)

    def test_selector_requires_two_distinct_validated_builds(self):
        h = Pumped(self)
        h.home.build_choices = ("int8", "not-a-build", "int8")
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(page["speech_model"]["choices"], [])
        self.assertFalse(page["speech_model"]["show_selector"])


if __name__ == "__main__":
    unittest.main()
