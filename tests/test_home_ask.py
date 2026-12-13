import json
import subprocess
import time
import unittest
from pathlib import Path

from test_home import Pumped

from flow.profile import Profile


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class TestAskHomeApi(unittest.TestCase):
    def test_handle_exposes_home_metadata_through_the_extracted_service(self):
        h = Pumped(self)
        h.session.exchanges = [
            {"id": "q1", "kind": "asked", "text": "Retry: worker or scheduler?", "at": time.time() - 2},
            {"id": "a1", "kind": "answered", "text": "Scheduler.", "at": time.time() - 1},
        ]
        status, page = h.call("GET", "/api/ask")
        self.assertEqual(status, 200)
        self.assertEqual(page["open_surface"], "flow-window")
        self.assertEqual(page["conversations"]["current"]["turns"], 1)
        self.assertRegex(page["conversations"]["current"]["when"], r"^\d{2}:\d{2}$")
        self.assertEqual(page["conversations"]["count"], 1)
        self.assertEqual(page["lenses"]["selected"], "none")
        self.assertIn("history", page)
        service = Path(__file__).resolve().parent.parent / "flow" / "home" / "services" / "ask.py"
        self.assertTrue(service.is_file())

    def test_project_and_lens_requests_use_real_profile_storage(self):
        h = Pumped(self)
        project = str(h.folder / "billing")
        Path(project).mkdir()
        status, _ = h.call("POST", "/api/settings/workspace", {"path": project})
        self.assertEqual(status, 200)
        status, page = h.call("POST", "/api/settings/lens", {"key": "business", "select": True})
        self.assertEqual(status, 200)
        status, _ = h.call("POST", "/api/settings/lens/new", {
            "name": "Reviewer", "instructions": "What could break."})
        self.assertEqual(status, 200)
        status, page = h.call("GET", "/api/ask")
        self.assertEqual(status, 200)
        self.assertEqual(page["project"]["current"], project)
        self.assertEqual(page["lenses"]["selected"], "business")
        lenses = {lens["key"]: lens for lens in page["lenses"]["lenses"]}
        self.assertEqual(lenses["business"]["label"], "Sceptic")
        self.assertEqual(lenses["my:reviewer"]["summary"], "What could break.")
        saved = Profile(h.profile.path)
        self.assertEqual(saved.lens, "business")
        self.assertEqual(saved.workspaces, [project])
        self.assertEqual(saved.lenses, [
            {"key": "my:reviewer", "name": "Reviewer", "instructions": "What could break."}])

    def test_history_off_keeps_only_the_live_conversation_and_says_so(self):
        h = Pumped(self)
        status, _ = h.call("POST", "/api/history/choice", {"choice": "off"})
        self.assertEqual(status, 200)
        status, page = h.call("GET", "/api/ask")
        self.assertEqual(status, 200)
        self.assertEqual(page["history"]["choice"], "off")
        self.assertFalse(page["history"]["keeping"])
        self.assertEqual(page["conversations"]["past"], [])
        self.assertIn("current", page["conversations"])


class TestAskHomeDom(unittest.TestCase):
    def test_drawing_fixture_rows_open_their_own_native_conversations(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const window = {
  FlowPages: {register: (name, value) => { assert.equal(name, 'ask'); page = value; }},
  flowTheme: {choice: 'light', current() { return this.choice; }, apply(choice) { this.choice = choice; }},
};
let focused = false, themeClosed = false;
const themeToggle = {getAttribute: () => 'true', click: () => { themeClosed = true; }};
const fields = {'lens-new-name': {value: 'Reviewer'}, 'lens-new-text': {value: 'What could break.'}};
const document = {
  querySelector: (selector) => selector === '[data-change="ws"]' ? {focus: () => { focused = true; }}
    : selector === '[data-act="theme-menu"]' ? themeToggle : null,
  getElementById: (id) => fields[id] || null,
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document});
(async () => {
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
page.actions['project-change']({dataset: {}}, context);
assert.equal(focused, true);
await page.actions['lens-select']({dataset: {key: 'business'}}, context);
assert.equal(JSON.stringify(requests[0]), JSON.stringify(['settings/lens', {key: 'business', select: true}]));
await page.actions['lens-new']({dataset: {}}, context);
assert.equal(JSON.stringify(requests[1]), JSON.stringify(['settings/lens/new', {name: 'Reviewer', instructions: 'What could break.'}]));
await page.actions.theme({dataset: {value: 'dark'}}, context);
assert.equal(JSON.stringify(requests[2]), JSON.stringify(['settings/theme', {theme: 'dark'}]));
assert.equal(window.flowTheme.current(), 'dark');
assert.equal(themeClosed, true);
assert.equal(context.location.hash, '#/ask');
const off = JSON.parse(JSON.stringify(fixture));
off.history = {choice: 'off', keeping: false};
const offHtml = page.render(off, context);
assert.match(offHtml, /11, this session only while History is off/);
assert.doesNotMatch(offHtml, /kept while History is on/);
assert.doesNotMatch(html, /id="ask-text"/);
console.log(JSON.stringify({opened, requests, conversations: 4, lenses: 3}));
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "ask.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = json.loads(result.stdout)
        self.assertEqual(evidence["conversations"], 4)
        self.assertEqual(evidence["lenses"], 3)


if __name__ == "__main__":
    unittest.main()
