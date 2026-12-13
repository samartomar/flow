import subprocess
import unittest
from pathlib import Path


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


def run_node(source, *args):
    return subprocess.run(["node", "-e", source, *map(str, args)],
                          capture_output=True, text=True, timeout=10)


class TestEveryDaySettings(unittest.TestCase):
    def test_drawn_rows_and_switches_render_from_the_settings_payload(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const document = {
  head: {appendChild: (el) => el.onload?.()}, querySelector: () => null,
  createElement: (kind) => ({kind, dataset: {}}), addEventListener: () => {},
};
let page;
const window = {FlowPages: {register: (_name, value) => { page = value; }}};
const sandbox = {window, document, console, setTimeout, clearTimeout};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const data = {
  mic: {current: 'MacBook Pro Microphone', devices: [], order: ['AirPods Pro']},
  languages: {selected: ['en', 'es'], unsupported: 'Hindi and Hinglish speech isn’t supported. English with an Indian accent is.'},
  send: {word: 'boom', enter_word: 'enter boom'},
  this_mac: {sounds: true, pause_media: false}, pill: {shown: true},
};
const html = window.FlowSettings.render('everyday', data, {esc: (v) => String(v), icon: () => '', C: {}});
for (const copy of ['Listening', 'Microphone', 'Languages', 'Sending and sounds', 'Send word',
  'Say “boom” to send a held draft', '“enter boom” also presses Enter', 'Sounds',
  'Pause media', 'Show the pill', 'English, Español', 'Prefers AirPods Pro when connected']) {
  assert.ok(html.includes(copy), copy);
}
assert.equal((html.match(/>Change</g) || []).length, 3);
assert.equal((html.match(/role="switch"/g) || []).length, 3);
assert.ok(html.includes('data-act="listening-pill"'));
assert.ok(html.includes('<span>On</span>'));
assert.ok(html.includes('<span>Off</span>'));
"""
        result = run_node(script, STATIC / "settings.js", STATIC / "settings_listening.js")
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
