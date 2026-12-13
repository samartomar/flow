import subprocess
import unittest
from pathlib import Path


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class RefinePageTest(unittest.TestCase):
    def run_page(self, script):
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "refine.js")],
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_same_utterance_has_four_drawn_results_and_default(self):
        self.run_page(r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const window = {FlowPages: {register: (name, value) => { assert.equal(name, 'refine'); page = value; }}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window});
const context = {esc: String, icon: () => '', C: {}, keys: String, state: {}};
const sample = 'so the release is slipping to thursday because uh the decode bug isn’t fixed yet, can you let the team know and ask if anyone can pair on it tomorrow';
const styles = [
  {key: 'prompt', label: 'Prompt', result: 'Tell the team the release moves to Thursday: the decode bug isn’t fixed yet.\nAsk who can pair on it tomorrow.', shortcut: 'alt+shift+1'},
  {key: 'email', label: 'Email', result: 'Hi team,\n\nThe release is moving to Thursday, because the decode bug isn’t fixed yet. Could someone pair with me on it tomorrow?\n\nThanks', shortcut: 'alt+shift+2'},
  {key: 'message', label: 'Chat message', result: 'heads up: release slips to Thursday, decode bug isn’t fixed yet. anyone free to pair tomorrow?', shortcut: null},
  {key: 'tidy', label: 'Tidy up', result: 'The release is slipping to Thursday because the decode bug isn’t fixed yet. Can you tell the team and ask who can pair on it tomorrow?', shortcut: null},
];
const html = page.render({sample, styles, selected: 'prompt', kinds: styles, apps: []}, context);
assert.match(html, /You said, once/);
for (const style of styles) {
  assert.ok(html.includes(style.label));
  assert.ok(html.includes(style.result));
}
assert.match(html, /Default/);
assert.match(html, /no key/);
assert.match(html, /New style/);
assert.match(html, /Style for each app/);
console.log('refine module ok');
""")


if __name__ == "__main__":
    unittest.main()
