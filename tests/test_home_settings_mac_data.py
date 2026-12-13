import subprocess
import unittest
from pathlib import Path


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


def run_script(body: str) -> subprocess.CompletedProcess:
    script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const sections = {};
const window = {
  FlowSettings: {
    registerSection: (name, definition) => { sections[name] = definition; },
    valueRow: ({name, value, detail = '', action = '', actionValue = ''}) =>
      `<div class="settings-value-row"><span>${name}</span><span>${value}${detail}</span>` +
      `${action ? `<button data-act="${action}" data-value="${actionValue}">Change</button>` : ''}</div>`,
    switchRow: ({name, value, on, action}) =>
      `<button role="switch" aria-checked="${on}" data-act="${action}">${name} ${value} ${on ? 'On' : 'Off'}</button>`,
  },
};
const document = {documentElement: {dataset: {}, style: {}}, querySelector: () => null};
const localStorage = {getItem: () => null, setItem: () => {}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {
  window, document, localStorage, navigator: {}, console, setTimeout, clearTimeout,
});
const context = {esc: (value) => String(value), C: {}, redraw: () => {}, toast: () => {}};
""" + body
    return subprocess.run(
        ["node", "-e", script, str(STATIC / "settings_mac_data.js")],
        capture_output=True, text=True, timeout=10,
    )


class TestThisMacDom(unittest.TestCase):
    def test_drawn_controls_live_in_this_mac(self):
        result = run_script(r"""
const html = sections.mac.render({
  this_mac: {open_at_login: true, ignored_apps: ['1password', 'keychain access'],
    pause_media: true, sounds: false},
  theme: 'system', updates: {version: '0.9.2', ready: null},
}, context);
for (const label of ['Open at login', 'Apps Flow ignores', 'Pause media', 'Sounds',
    'Look', 'Text size', 'Updates']) assert.match(html, new RegExp(label));
assert.match(html, /Light/);
assert.match(html, /Dark/);
assert.match(html, /Match the system/);
assert.match(html, /100%/);
assert.match(html, /200%/);
assert.match(html, /Check now/);
assert.equal((html.match(/role="switch"/g) || []).length, 3);
assert.equal(sections.mac.title, 'This Mac');
""")
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
