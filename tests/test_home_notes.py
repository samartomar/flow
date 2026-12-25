"""The Notes index, its persistent store, and native Flow-window routing."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from flow.flow_notes import ASK_LINE, NoteStore, YOU_TYPED
from flow.flow_window import FlowWindow
from test_home import Pumped


class TestNotesApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = NoteStore(Path(self.tmp.name) / "notes")
        self.pumped = Pumped(self)
        self.pumped.home.note_store = self.store

    def test_index_reads_real_notes_with_history_off_without_changing_content(self):
        self.pumped.profile.history = "off"
        original = [
            "# Audit logging prompt\n\nAdd audit logging to every write path.",
            "# Standup\n\nDone: retry moved into the scheduler.",
            "# Release note, 0.9\n\nFlow now hears 25 languages.",
            "# Kept: retry in the scheduler\n\nPut it in the scheduler.",
        ]
        notes = [self.store.create(text, ASK_LINE if i == 3 else YOU_TYPED)
                 for i, text in enumerate(original)]

        status, payload = self.pumped.call("GET", "/api/notes")

        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 4)
        self.assertEqual([row["title"] for row in payload["notes"]], [
            "Audit logging prompt", "Standup", "Release note, 0.9",
            "Kept: retry in the scheduler",
        ])
        self.assertEqual(payload["notes"][0]["id"], notes[0].id)
        self.assertEqual(payload["notes"][0]["excerpt"],
                         "Add audit logging to every write path.")
        self.assertEqual(payload["notes"][3]["label"], "From Ask")
        self.assertEqual([NoteStore(self.store.folder).get(note.id).text
                          for note in notes], original)

    def test_delete_requires_confirmation_and_valid_note(self):
        note = self.store.create("Sample")
        url = "/api/notes/delete"
        self.assertEqual(self.pumped.call("POST", url, {"id": note.id})[0], 400)
        self.assertTrue(note.path.exists())
        status, page = self.pumped.call("POST", url, {"id": note.id, "confirmed": True})
        self.assertEqual(status, 200)
        self.assertEqual(page["notes"], [])

    def test_open_notes_only_advertises_the_registered_shortcut(self):
        self.pumped.home.hotkeys = mock.Mock(chosen={})
        self.assertEqual(self.pumped.call("GET", "/api/notes")[1]["shortcut"], "")
        self.pumped.home.hotkeys.chosen["open_notes"] = "ctrl+shift+n"
        self.assertEqual(self.pumped.call("GET", "/api/notes")[1]["shortcut"], "ctrl+shift+n")

    def test_live_badge_follows_the_persistent_note_count(self):
        self.assertEqual(self.pumped.call("GET", "/api/state")[1]["badges"]["notes"], 0)
        self.store.create("# One")
        self.store.create("# Two")
        with mock.patch.object(self.store, "list", side_effect=AssertionError("must not read every note")):
            self.assertEqual(self.pumped.call("GET", "/api/state")[1]["badges"]["notes"], 2)

    def test_notes_page_handles_empty_versions(self):
        note = self.store.create("# Draft")
        empty_note = type(note)(note.id, note.title, note.text, note.path, ())
        with mock.patch.object(self.store, "list", return_value=[empty_note]):
            status, payload = self.pumped.call("GET", "/api/notes")
        self.assertEqual(status, 200)
        self.assertEqual(payload["notes"][0]["label"], "Not sent")

    def test_new_note_is_created_once_in_the_same_store_the_native_window_opens(self):
        status, payload = self.pumped.call("POST", "/api/notes/new")

        self.assertEqual(status, 200)
        self.assertEqual(payload["tab"], "notes")
        created = self.store.get(payload["item"])
        self.assertEqual(created.text, "")
        self.assertEqual(created.title, "Untitled note")
        self.assertEqual(self.pumped.call("GET", "/api/notes")[1]["count"], 1)

    def test_windows_inline_note_uses_the_same_store_for_read_and_edit(self):
        note = self.store.create("Original")
        window = FlowWindow(self.pumped.session, self.store)
        window.view = mock.Mock()
        self.pumped.home.flow_window = window
        with mock.patch("sys.platform", "win32"):
            status, opened = self.pumped.call("POST", "/api/flow-window/open", {
                "tab": "notes", "item": note.id, "inline": True})
            self.assertEqual(status, 200)
            self.assertEqual(opened["editor"], "notes")
            status, draft = self.pumped.call("POST", "/api/flow-window/editor", {"action": "read"})
            self.assertEqual(status, 200)
            self.assertEqual(draft["text"], "Original")
            status, updated = self.pumped.call("POST", "/api/flow-window/editor", {
                "action": "edit", "mode": "notes", "id": note.id, "capture": draft["capture"],
                "base": draft["text"], "value": "Edited"})
            self.assertEqual(status, 200)
            self.assertEqual(updated["text"], "Edited")
            self.assertEqual(self.store.get(note.id).text, "Edited")

    def test_corrupt_sidecar_keeps_markdown_and_missing_note_opens_no_editor(self):
        note = self.store.create("# Still here\n\nExact Markdown <&> content")
        note.path.with_suffix(".versions.json").write_text("{broken", encoding="utf-8")
        window = FlowWindow(self.pumped.session, self.store)
        self.pumped.home.flow_window = window

        status, payload = self.pumped.call("GET", "/api/notes")
        self.assertEqual(status, 200)
        self.assertEqual(payload["notes"][0]["title"], "Still here")
        self.assertEqual(payload["notes"][0]["excerpt"], "Exact Markdown <&> content")
        self.assertEqual(note.path.read_text(encoding="utf-8"),
                         "# Still here\n\nExact Markdown <&> content")

        status, _payload = self.pumped.call(
            "POST", "/api/flow-window/open", {"tab": "notes", "item": note.id})
        self.assertEqual(status, 200)
        self.assertEqual(len(window.tabs), 1)
        self.assertEqual(window.current.id, note.id)
        with mock.patch("traceback.print_exc"):
            status, _payload = self.pumped.call(
                "POST", "/api/flow-window/open", {"tab": "notes", "item": "f" * 24})
        self.assertEqual(status, 500)
        self.assertEqual(len(window.tabs), 1)
        self.assertEqual(window.current.id, note.id)

    def test_notes_page_exposes_settings_and_refine_kind_persists(self):
        status, payload = self.pumped.call("GET", "/api/notes")
        self.assertEqual(status, 200)
        self.assertIn("cleanup_level", payload)
        self.assertIn("refine_kind", payload)
        self.assertIn("styles", payload)
        self.assertIn("send", payload)
        self.assertIn("agent", payload)
        self.assertIn("word", payload["send"])
        self.assertIn("enter_word", payload["send"])

        status, _res = self.pumped.call("POST", "/api/settings/writing", {"refine_kind": "email"})
        self.assertEqual(status, 200)
        self.assertEqual(self.pumped.profile.refine_kind, "email")
        status, after = self.pumped.call("GET", "/api/notes")
        self.assertEqual(status, 200)
        self.assertEqual(after["refine_kind"], "email")


class TestNotesPresentation(unittest.TestCase):
    def test_styles_use_drawn_geometry_tokens_responsive_columns_and_scalable_text(self):
        root = Path(__file__).resolve().parent.parent
        css = (root / "flow/home/static/notes.css").read_text(encoding="utf-8")
        self.assertIn("grid-template-columns: minmax(0, 1fr)", css)
        self.assertIn("min-height: 77px", css)
        self.assertIn("text-overflow: ellipsis", css)
        self.assertIn("box-shadow: var(--focus-ring)", css)
        self.assertIn("font-size: 14px", css)
        self.assertIn(".notecard strong { font-size: 14px", css)
        self.assertIn(".notes-empty { width: 100%; }", css)
        self.assertIn("background: var(--sheet)", css)
        self.assertIn("color: var(--ink-2)", css)
        self.assertNotRegex(css, r"#[0-9a-fA-F]{6}")


class TestNotesModule(unittest.TestCase):
    def test_four_cards_empty_state_and_native_new_note_requests(self):
        root = Path(__file__).resolve().parent.parent
        script = r"""
(async () => {
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const window = {FlowPages: {register: (name, value) => {
  assert.equal(name, 'notes'); page = value;
}}};
const runtime = {};
const path = require('node:path');
const runtimePath = path.join(path.dirname(process.argv[1]), 'runtime.js');
vm.runInNewContext(fs.readFileSync(runtimePath, 'utf8'), {window: runtime});
window.FlowPages.keycaps = runtime.FlowPages.keycaps;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window});
const populated = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const empty = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const requests = [];
const location = {hash: '#/notes'};
const context = {
  esc: (value) => String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;'),
  icon: () => '<svg aria-hidden="true"></svg>', C: {text: 'ink'}, HERE: 'this Mac',
  api: async (name) => {
    requests.push(name);
    if (name === 'notes/new') return {tab: 'notes', item: 'new-note-id'};
    return empty;
  },
  run: (fn) => fn(),
  openFlowWindow: async (tab, item) => requests.push(`open:${tab}:${item}`),
  location,
};
assert.equal(page.load, 'notes');
const html = page.render(populated, context);
assert.equal((html.match(/class="notecard"/g) || []).length, 4);
assert.match(html, /<h1>Notes<\/h1>/);
assert.match(html, /Type or dictate. Changes save automatically/);
assert.equal((html.match(/data-act="note-new"/g) || []).length, 1);
assert.match(html, /Start new note/);
assert.match(html, /data-act="note-refresh"/);
assert.match(html, /href="#\/settings\/shortcuts"/);
assert.equal((html.match(/data-act="note-delete"/g) || []).length, 4);
let confirmDelete;
context.askConfirm = (message, yes) => { confirmDelete = yes; };
page.actions["note-delete"]({dataset: {item: "first"}}, context);
assert.equal(requests.length, 0);
confirmDelete();
assert.equal(requests.pop(), "notes/delete");
assert.match(html, /data-act="flow-window-open" data-tab="notes" data-item="111111111111111111111111"/);
assert.match(html, /Sent to Terminal · 09:40/);
assert.match(html, /From Ask · 11 Dec/);
assert.doesNotMatch(html, /ask-text|conversation-row|renderAsk/);
const themedHtml = page.render({theme: 'dark'}, context);
assert.equal((themedHtml.match(/class="notecard"/g) || []).length, 4);
const emptyHtml = page.render(empty, context);
assert.match(emptyHtml, /No notes yet/);
assert.equal((emptyHtml.match(/data-act="note-new"/g) || []).length, 1);
assert.match(emptyHtml, /Open Notes/);
assert.doesNotMatch(emptyHtml, /title="New note/);
const unbound = page.render({...empty, shortcut: ''}, context);
assert.doesNotMatch(unbound, /class="kbd"/);
assert.match(unbound, /Set shortcut/);
const custom = page.render({...empty, shortcut: 'ctrl+shift+n'}, {...context, HERE: 'this PC'});
assert.match(custom, />Ctrl<.*>Shift<.*>N</);
assert.equal((emptyHtml.match(/class="kbd"/g) || []).length, 3);
assert.doesNotMatch(emptyHtml, /class="count"/);
const unsafe = page.render({notes: [{id: 'a&quot;onmouseover=&quot;x', title: '<img src=x>',
  excerpt: '<script>bad()<\/script>', label: 'Not sent', edited: 'now'}]}, context);
assert.doesNotMatch(unsafe, /<img src=x|<script>bad/);
await page.actions['note-refresh']({}, context);
assert.deepEqual(requests.splice(0), ['notes']);
await page.actions['note-new']({}, context);
assert.deepEqual(requests, ['notes/new', 'open:notes:new-note-id', 'notes']);
assert.equal(location.hash, '#/notes');
console.log('notes module ok');
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run([
            "node", "-e", script,
            str(root / "flow/home/static/notes.js"),
            str(root / "tests/fixtures/notes_index.json"),
            str(root / "tests/fixtures/notes_empty.json"),
        ], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
