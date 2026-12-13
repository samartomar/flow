import subprocess
import unittest
from pathlib import Path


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


if __name__ == "__main__":
    unittest.main()
