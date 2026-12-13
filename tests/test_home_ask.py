import json
import subprocess
import unittest
from pathlib import Path

from test_home import Pumped


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class TestAskHomeApi(unittest.TestCase):
    def test_handle_exposes_home_metadata_through_the_extracted_service(self):
        h = Pumped(self)
        h.session.exchanges = [
            {"id": "q1", "kind": "asked", "text": "Retry: worker or scheduler?", "at": 1},
            {"id": "a1", "kind": "answered", "text": "Scheduler.", "at": 2},
        ]
        status, page = h.call("GET", "/api/ask")
        self.assertEqual(status, 200)
        self.assertEqual(page["open_surface"], "flow-window")
        self.assertEqual(page["conversations"]["current"]["turns"], 1)
        self.assertEqual(page["conversations"]["count"], 1)
        self.assertEqual(page["lenses"]["selected"], "none")
        self.assertIn("history", page)
        service = Path(__file__).resolve().parent.parent / "flow" / "home" / "services" / "ask.py"
        self.assertTrue(service.is_file())


class TestAskHomeDom(unittest.TestCase):
    def test_drawing_fixture_rows_open_their_own_native_conversations(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const window = {FlowPages: {register: (name, value) => { assert.equal(name, 'ask'); page = value; }}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document: {querySelector: () => null}});
const fixture = {
  shortcuts: {ask: '⌃ ⌥ ⌘'}, cli: 'claude',
  project: {current: '/work/billing', recent: ['/work/billing']},
  conversations: {count: 11, current: {conv: 'retry', title: 'Retry: worker or scheduler?', when: '14:20', turns: 4, ws_leaf: 'billing', lens: 'Architect'}, past: [
    {conv: 'cache', title: 'Cache key and platform', when: 'Yesterday', turns: 2, ws_leaf: 'billing', lens: 'Plain'},
    {conv: 'job', title: 'Move retry into the scheduler', when: '11 Dec', detail: 'changed 3 files', ws_leaf: 'billing', job: 'done'},
    {conv: 'mora', title: 'What is a mora-timed accent?', when: '9 Dec', turns: 1, ws_leaf: '', lens: 'Plain'},
  ]},
  history: {choice: 'keep', keeping: true},
  lenses: {selected: 'architecture', lenses: [
    {key: 'architecture', label: 'Architect', summary: 'How it fits together, and what it touches.'},
    {key: 'business', label: 'Sceptic', summary: 'What could go wrong, and what was assumed.'},
    {key: 'none', label: 'Plain', summary: 'Short and direct.'},
  ]},
};
const opened = [], requests = [];
const context = {
  esc: (value) => String(value), icon: () => '', C: {}, state: {},
  openFlowWindow: (tab, item) => { opened.push([tab, item]); return Promise.resolve(); },
  run: (fn) => fn(), api: async (path, body) => { requests.push([path, body]); return {}; },
  fetchPage: async () => ({}), current: () => 'ask', redraw: () => {},
  location: {hash: '#/ask'}, toast: () => {},
};
const html = page.render(fixture, context);
assert.equal((html.match(/class="ask-conversation"/g) || []).length, 4);
assert.equal((html.match(/class="ask-lens[ "]/g) || []).length, 3);
for (const id of ['retry', 'cache', 'job', 'mora']) assert.match(html, new RegExp(`data-conv="${id}"`));
assert.match(html, /11, kept while History is on/);
assert.match(html, /14:20 · 4 turns/);
assert.match(html, /11 Dec · changed 3 files/);
assert.match(html, /A job in billing · done/);
assert.match(html, /No project · Plain/);
assert.match(html, />Change</);
assert.match(html, /New lens/);
for (const id of ['retry', 'cache', 'job', 'mora']) {
  page.actions['flow-window-open']({dataset: {tab: 'conversations', conv: id}}, context);
}
assert.deepEqual(opened, [['conversations', 'retry'], ['conversations', 'cache'], ['conversations', 'job'], ['conversations', 'mora']]);
assert.equal(context.location.hash, '#/ask');
assert.equal(requests.length, 0);
console.log(JSON.stringify({opened, conversations: 4, lenses: 3}));
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "ask.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = json.loads(result.stdout)
        self.assertEqual(evidence["conversations"], 4)
        self.assertEqual(evidence["lenses"], 3)


if __name__ == "__main__":
    unittest.main()
