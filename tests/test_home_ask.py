import json
import subprocess
import time
import unittest
from pathlib import Path

from test_home import Pumped

from flow.profile import Profile


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class TestAskHomeApi(unittest.TestCase):
    def test_unsent_chat_is_reachable_from_home_until_explicitly_deleted(self):
        from flow.flow_notes import NoteStore
        from flow.flow_window import FlowWindow

        h = Pumped(self)
        w = h.home.flow_window = FlowWindow(h.session, NoteStore(h.folder / "notes"))
        original = w.open_conversation()
        w.composer_drafts[("conversation", original.id)] = "Check the deadline"
        w.new_library_item()
        current = w.current
        status, page = h.call("GET", "/api/ask")
        self.assertEqual(status, 200)
        self.assertEqual(page["conversations"]["drafts"], [
            {"conv": original.id, "draft": "Check the deadline"}])
        self.assertEqual(page["conversations"]["count"], 2)
        self.assertEqual(page["conversations"]["saved"], 0)
        self.assertEqual(page["past"], [])
        h.session.asking = True
        with self.assertRaisesRegex(ValueError, "current answer"):
            w.open("conversations", original.id)
        self.assertIs(w.current, current)
        h.session.asking = False
        w.open("conversations", original.id)
        self.assertEqual(w.current.id, original.id)
        _, page = h.call("GET", "/api/ask")
        self.assertEqual(page["conversations"]["current"]["draft"], "Check the deadline")
        self.assertFalse(page["conversations"]["drafts"])
        status, page = h.call("POST", "/api/ask/delete", {"conv": original.id, "confirmed": True})
        self.assertEqual(status, 200)
        self.assertFalse(page["conversations"]["drafts"])
        self.assertNotIn(("conversation", original.id), w.composer_drafts)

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
        self.assertEqual(page["perspectives"]["selected"], "none")
        self.assertIn("history", page)
        service = Path(__file__).resolve().parent.parent / "flow" / "home" / "services" / "ask.py"
        self.assertTrue(service.is_file())

    def test_project_and_perspective_requests_use_real_profile_storage(self):
        h = Pumped(self)
        project = str(h.folder / "billing")
        Path(project).mkdir()
        status, _ = h.call("POST", "/api/settings/workspace", {"path": project})
        self.assertEqual(status, 200)
        status, page = h.call("POST", "/api/settings/perspective", {"key": "business", "select": True})
        self.assertEqual(status, 200)
        status, _ = h.call("POST", "/api/settings/perspective/new", {
            "name": "Reviewer", "instructions": "What could break."})
        self.assertEqual(status, 200)
        status, page = h.call("GET", "/api/ask")
        self.assertEqual(status, 200)
        self.assertEqual(page["project"]["current"], project)
        self.assertEqual(page["perspectives"]["selected"], "business")
        perspectives = {perspective["key"]: perspective for perspective in page["perspectives"]["perspectives"]}
        from flow.flow_window_model import perspective_rows
        expected = [(row.key, row.label) for row in perspective_rows(h.profile)]
        self.assertEqual([(key, perspective["label"]) for key, perspective in perspectives.items()], expected)
        self.assertEqual(page["conversations"]["current"]["perspective"], "Business")
        self.assertIn("cost", perspectives["business"]["summary"])
        self.assertEqual(perspectives["my:reviewer"]["summary"], "What could break.")
        saved = Profile(h.profile.path)
        self.assertEqual(saved.perspective, "business")
        self.assertEqual(saved.workspaces, [project])
        self.assertEqual(saved.perspectives, [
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

    def test_sec28_ask_delete_requires_confirmation_and_editor_bounds_questions(self):
        from unittest import mock
        from flow.flow_notes import NoteStore
        from flow.flow_window import FlowWindow
        from flow.home.editor import editor_action

        h = Pumped(self)
        h.home.flow_window = w = FlowWindow(h.session, NoteStore(h.folder / "notes"))
        w.open_conversation()
        status, err = h.call("POST", "/api/ask/delete", {"conv": "other"})
        self.assertEqual(status, 400)
        self.assertIn("confirm", err["error"])

        w.in_home = True
        w.open("conversations")
        w.capture_mode = False
        w.view = mock.Mock()
        with self.assertRaisesRegex(ValueError, "Expected text"):
            editor_action(w, {"action": "edit", "id": w.current.id, "mode": "ask",
                              "capture": False, "base": "", "value": "bad\x00text"})
        w.view.capture_input.return_value = "a" * 20_001
        with self.assertRaisesRegex(ValueError, "20,000"):
            editor_action(w, {"action": "ask", "id": w.current.id, "mode": "ask", "capture": False})
        w.new_note("hello")
        w.open("notes")
        with self.assertRaisesRegex(ValueError, "20,000"):
            editor_action(w, {"action": "ask-note", "id": w.current.id, "mode": "notes",
                              "capture": False, "value": "q" * 20_001})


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
let focused = false;
const fields = {'perspective-new-name': {value: 'Reviewer'}, 'perspective-new-text': {value: 'What could break.'}};
const document = {
  querySelector: (selector) => selector === '[data-change="ws"]' ? {focus: () => { focused = true; }}
    : null,
  getElementById: (id) => fields[id] || null,
};
const runtime = {};
const path = require('node:path');
const runtimePath = path.join(path.dirname(process.argv[1]), 'runtime.js');
vm.runInNewContext(fs.readFileSync(runtimePath, 'utf8'), {window: runtime});
window.FlowPages.keycaps = runtime.FlowPages.keycaps;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document});
(async () => {
const fixture = {
  shortcuts: {ask: '⌃ ⌥ ⌘'}, cli: 'claude',
  project: {current: '/work/billing', recent: ['/work/billing']},
  conversations: {count: 11, current: {conv: 'retry', title: 'Retry: worker or scheduler?', when: '14:20', turns: 4, ws_leaf: 'billing', perspective: 'Architecture'}, past: [
    {conv: 'cache', title: 'Cache key and platform', when: 'Yesterday', turns: 2, ws_leaf: 'billing', perspective: 'No perspective'},
    {conv: 'job', title: 'Move retry into the scheduler', when: '11 Dec', detail: 'changed 3 files', ws_leaf: 'billing', job: 'done'},
    {conv: 'mora', title: 'What is a mora-timed accent?', when: '9 Dec', turns: 1, ws_leaf: '', perspective: 'No perspective'},
  ]},
  history: {choice: 'keep', keeping: true},
  perspectives: {selected: 'architecture', perspectives: [
    {key: 'architecture', label: 'Architecture', summary: 'How it fits together, and what it touches.'},
    {key: 'business', label: 'Business', summary: 'Weigh customer value, cost, timing and risk.'},
    {key: 'none', label: 'No perspective', summary: 'Answer without an added viewpoint.'},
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
assert.match(html, /Open conversation/);
assert.match(html, /Click Send to ask/);
assert.equal((html.match(/class="ask-conversation"/g) || []).length, 4);
assert.equal((html.match(/class="ask-perspective[ "]/g) || []).length, 3);
for (const id of ['retry', 'cache', 'job', 'mora']) assert.match(html, new RegExp(`data-conv="${id}"`));
assert.match(html, /11 saved in History/);
assert.match(html, /14:20 · 4 questions/);
assert.match(html, /11 Dec · changed 3 files/);
assert.match(html, /A job in billing · done/);
assert.match(html, /No project · No perspective/);
assert.match(html, />Change</);
assert.match(html, /New perspective/);
assert.match(html, /Answer styles/);
for (const id of ['retry', 'cache', 'job', 'mora']) {
  page.actions['flow-window-open']({dataset: {tab: 'conversations', conv: id}}, context);
}
assert.deepEqual(opened, [['conversations', 'retry'], ['conversations', 'cache'], ['conversations', 'job'], ['conversations', 'mora']]);
assert.equal(context.location.hash, '#/ask');
assert.equal(requests.length, 0);
page.actions['project-change']({dataset: {}}, context);
assert.equal(focused, true);
await page.actions['perspective-select']({dataset: {key: 'business'}}, context);
assert.equal(JSON.stringify(requests[0]), JSON.stringify(['settings/perspective', {key: 'business', select: true}]));
await page.actions['perspective-new']({dataset: {}}, context);
assert.equal(JSON.stringify(requests[1]), JSON.stringify(['settings/perspective/new', {name: 'Reviewer', instructions: 'What could break.'}]));
assert.equal(context.location.hash, '#/ask');
assert.match(html, /data-act="ask-delete"/);
let confirmDelete;
context.askConfirm = (message, yes) => { confirmDelete = yes; };
page.actions["ask-delete"]({dataset: {conv: "retry"}}, context);
assert.equal(requests.length, 2);
await confirmDelete();
assert.equal(JSON.stringify(requests.pop()), JSON.stringify(["ask/delete", {conv: "retry", confirmed: true}]));
const off = JSON.parse(JSON.stringify(fixture));
off.history = {choice: 'off', keeping: false};
const offHtml = page.render(off, context);
off.conversations.drafts = [{conv:"draft", draft:"Check the deadline"}];
const withDraft = page.render(off, context);
assert.match(withDraft, /Check the deadline/);
assert.match(withDraft, /Unsent draft/);
assert.match(withDraft, /data-act="ask-delete" data-conv="draft"/);
assert.match(offHtml, /11 in this session · History is off/);
assert.doesNotMatch(offHtml, /kept while History is on/);
assert.doesNotMatch(html, /id="ask-text"/);
console.log(JSON.stringify({opened, requests, conversations: 4, perspectives: 3}));
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "ask.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = json.loads(result.stdout)
        self.assertEqual(evidence["conversations"], 4)
        self.assertEqual(evidence["perspectives"], 3)


if __name__ == "__main__":
    unittest.main()
