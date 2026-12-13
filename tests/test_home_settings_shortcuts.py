import subprocess
import unittest
from pathlib import Path


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


def run_node(script, *args):
    return subprocess.run(["node", "-e", script, *map(str, args)],
                          capture_output=True, text=True, timeout=10)


class TestShortcutList(unittest.TestCase):
    def test_drawn_groups_and_per_style_unbound_defaults(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let definition;
const window = {FlowSettings: {registerSection: (name, value) => {
  assert.equal(name, 'shortcuts'); definition = value;
}}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, console});
const data = {
  shortcuts: {chord: {keys: 'ctrl+win'}, ask_chord: {keys: 'ctrl+alt+win'}, hotkeys: [
    {action: 'paste_last', label: 'Paste last', shortcut: 'alt+shift+z'},
    {action: 'rewrite', label: 'Refine what landed', shortcut: 'alt+shift+x'},
    {action: 'open_notes', label: 'Open notes', shortcut: 'alt+shift+s'},
    {action: 'send', label: 'Send a held draft', shortcut: 'ctrl+alt+enter'},
  ]},
  writing: {styles: [{key: 'prompt', label: 'Prompt'}, {key: 'email', label: 'Email'},
    {key: 'chat', label: 'Chat message'}]},
  style_shortcuts: {prompt: 'alt+shift+1', email: 'alt+shift+2'},
};
const html = definition.render(data, {esc: (s) => String(s), icon: () => '', C: {}});
for (const text of ['Talking', 'One press', 'Refine as a style', 'Dictate', 'Ask',
  'Hold to talk, tap for hands-free', 'Hold to ask', 'Paste last', 'Refine what landed',
  'Open notes', 'Send a held draft', 'Prompt', 'Email', 'Chat message', 'No key', 'Set key'])
  assert.ok(html.includes(text), text);
assert.equal((html.match(/data-act="shortcut-record"/g) || []).length, 9);
assert.ok(html.includes('data-action="style:chat"'));
assert.ok(!html.includes('Refine as Chat message'));
"""
        result = run_node(script, STATIC / "settings_shortcuts.js")
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
