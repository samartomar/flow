import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

from test_home import Pumped


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class RefinePageTest(unittest.TestCase):
    def run_page(self, script):
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "refine.js")],
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    @mock.patch("sys.platform", "win32")
    def test_windows_only_offers_style_when_no_app_matches(self):
        h = Pumped(self)
        h.profile.refine_fallback = "clipboard"
        status, page = h.call("GET", "/api/refine")
        self.assertEqual(status, 200)
        self.assertNotIn("delivery", page)
        self.assertEqual(page["selected"], h.profile.refine_kind)

    def test_same_utterance_has_four_drawn_results_and_default(self):
        self.run_page(r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const window = {FlowPages: {register: (name, value) => { assert.equal(name, 'refine'); page = value; }}};
const runtime = {};
const path = require('node:path');
const runtimePath = path.join(path.dirname(process.argv[1]), 'runtime.js');
vm.runInNewContext(fs.readFileSync(runtimePath, 'utf8'), {window: runtime});
window.FlowPages.keycaps = runtime.FlowPages.keycaps;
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
const local_styles = [{key: "clean", label: "Clean"}, {key: "verbatim", label: "Verbatim"}];
const mac = page.render({sample, styles, local_styles, selected: "clean", kinds: [...local_styles, ...styles], apps: []}, context);
assert.match(mac, /stylecard on" data-style="clean"/);
assert.match(mac, /data-key="verbatim"/);
assert.match(mac, /On device/);
assert.doesNotMatch(mac, /refine-fallback|Change destination|Refine styles/);
assert.match(html, /Example dictation/);
assert.match(html, />Alt<.*>Shift<.*>1</);
for (const style of styles) {
  assert.ok(html.includes(style.label));
  assert.ok(html.includes(style.result));
}
assert.match(html, /Default/);
assert.match(html, /Add shortcut/);
assert.match(html, /New style/);
assert.match(html, /Style for each app/);
assert.doesNotMatch(html, />Change key</);
assert.doesNotMatch(html, />Add a key</);
assert.doesNotMatch(html, />Edit</);
console.log('refine module ok');
""")

    def test_try_refreshes_the_visible_result_without_a_manual_reload(self):
        self.run_page(r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
(async () => {
  let page;
  const window = {FlowPages: {register: (_name, value) => { page = value; }}};
  const fields = {'style-text': {value: 'Write a terse prompt.', focus: () => {}}};
  const document = {
    addEventListener: () => {},
    getElementById: (id) => fields[id] || null,
  };
  const timers = [];
  vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'),
    {window, document, setTimeout: (fn) => timers.push(fn)});
  const style = {key: 'prompt', label: 'Prompt', builtin: true,
    instructions: 'Original prompt.', result: '', shortcut: null,
    tune: {keep: true, shorter: false, separate: true}};
  const pending = {sample: 'said once', styles: [style], selected: 'email',
    kinds: [style], apps: [], preview_pending: ['prompt'], preview_errors: {}};
  const completed = {...pending, preview_pending: [],
    styles: [{...style, result: 'A result returned by the agent'}]};
  let refreshes = 0;
  let drawn = pending;
  const context = {
    esc: String, icon: () => '', C: {}, state: {},
    api: async () => pending,
    fetchPage: async (name) => {
      assert.equal(name, 'refine');
      refreshes += 1;
      return refreshes === 1 ? pending : completed;
    },
    run: async (fn) => { drawn = await fn(); },
    redraw: () => {}, toast: () => {},
  };
  page.render(pending, context);
  page.actions['style-open']({dataset: {key: 'prompt'}}, context);
  await page.actions['style-try']({dataset: {key: 'prompt'}}, context);
  assert.match(page.render(drawn, context), /Trying this style…/);
  assert.equal(timers.length, 1);
  await timers.shift()();
  assert.match(page.render(drawn, context), /Trying this style…/);
  assert.equal(timers.length, 1);
  await timers.shift()();
  assert.equal(refreshes, 2);
  const html = page.render(drawn, context);
  assert.match(html, /A result returned by the agent/);
  assert.doesNotMatch(html, /Trying this style…/);
  assert.equal(drawn.selected, 'email');
  assert.equal(style.instructions, 'Original prompt.');
})();
""")

    def test_try_refresh_failure_clears_the_visible_pending_state(self):
        self.run_page(r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
(async () => {
  let page;
  const window = {FlowPages: {register: (_name, value) => { page = value; }}};
  const fields = {'style-text': {value: 'Write a terse prompt.', focus: () => {}}};
  const document = {addEventListener: () => {}, getElementById: (id) => fields[id] || null};
  const timers = [];
  vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'),
    {window, document, setTimeout: (fn) => timers.push(fn)});
  const style = {key: 'prompt', label: 'Prompt', builtin: true,
    instructions: 'Original prompt.', result: '', shortcut: null, tune: {}};
  const pending = {sample: 'said once', styles: [style], selected: 'email',
    kinds: [style], apps: [], preview_pending: ['prompt'], preview_errors: {}};
  let drawn = pending;
  const toasts = [];
  const context = {
    esc: String, icon: () => '', C: {}, state: {},
    api: async () => pending,
    fetchPage: async () => { throw new Error('Preview refresh failed'); },
    run: async (fn) => { drawn = await fn(); },
    redraw: () => {}, toast: (message) => toasts.push(message),
  };
  page.render(pending, context);
  page.actions['style-open']({dataset: {key: 'prompt'}}, context);
  await page.actions['style-try']({dataset: {key: 'prompt'}}, context);
  await timers.shift()();
  const html = page.render(drawn, context);
  assert.match(html, /Preview refresh failed/);
  assert.doesNotMatch(html, /Trying this style…/);
  assert.deepEqual(drawn.preview_pending, []);
  assert.equal(timers.length, 0);
  assert.deepEqual(toasts, ['Preview refresh failed']);
})();
""")

    def test_editor_composers_and_control_actions(self):
        self.run_page(r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
(async () => {
let page;
const window = {FlowPages: {register: (_name, value) => { page = value; }}};
const fields = {
  'style-text': {value: 'Write a clear prompt.', focus() { this.focused = true; }},
  'style-new-name': {id: 'style-new-name', value: '', focus() { this.focused = true; }},
  'style-new-text': {id: 'style-new-text', value: '', focus() { this.focused = true; }},
  'refine-key-message': {value: 'alt+shift+9', focus() { this.focused = true; }},
  'app-exe': {value: 'Slack.exe', focus() { this.focused = true; }},
  'app-kind': {value: 'message', focus() { this.focused = true; }},
};
const listeners = {};
const document = {
  addEventListener: (name, listener) => { listeners[name] = listener; },
  getElementById: (id) => fields[id] || null,
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document, setTimeout: () => {}});
const style = {key: 'prompt', label: 'Prompt', builtin: true, edited: false,
  instructions: 'Original prompt.', result: 'Result', shortcut: null,
  tune: {keep: true, shorter: false, separate: true}};
const other = {key: 'message', label: 'Chat message', builtin: false, edited: false,
  instructions: 'Chat.', result: 'Chat result', shortcut: null,
  tune: {keep: false, shorter: false, separate: false}};
const data = {sample: 'said once', styles: [style, other], selected: 'prompt',
  kinds: [style, other], apps: [{exe: 'slack.exe', kind: 'message'}],
  preview_pending: [], preview_errors: {}};
const calls = [];
const context = {
  esc: String, icon: () => '', C: {}, state: {},
  api: async (path, body) => { calls.push([path, body]); return data; },
  run: async (fn) => await fn(), fetchPage: async () => data,
  redraw: () => { calls.push(['redraw']); }, toast: () => {},
};
let html = page.render(data, context);
assert.match(html, /Example dictation/);
assert.doesNotMatch(html, /Original prompt\./);
page.actions['style-open']({dataset: {key: 'prompt'}}, context);
html = page.render(data, context);
for (const label of ['Keep my wording where it already works', 'Shorter',
                     'Put each request or point on its own line']) assert.ok(html.includes(label));
assert.doesNotMatch(html, /Write like me/);
assert.equal((html.match(/role="switch"/g) || []).length, 3);
assert.match(html, /Original prompt\./);
assert.match(html, /Back to the original/);
assert.match(html, /Preview example/);
assert.match(html, />Save</);
page.actions['tune-toggle']({dataset: {switch: 'shorter'}}, context);
assert.equal(context.state.refine.tune.shorter, true);
await page.actions['style-save']({dataset: {key: 'prompt'}}, context);
const save = calls.find(([path]) => path === 'settings/style');
assert.ok(save[1].instructions.startsWith('Write a clear prompt.'));
assert.ok(save[1].instructions.includes('Make it shorter without dropping any facts or requests.'));
assert.equal(save[1].tune, undefined);

page.actions['style-new-focus']({}, context);
html = page.render(data, context);
assert.match(html, /A style of your own/);
assert.equal(fields['style-new-name'].focused, true);
await page.actions['style-new']({}, context);
assert.equal(calls.filter(([path]) => path === 'settings/style/new').length, 0);
assert.match(page.render(data, context), /Give the style a name/);
fields['style-new-name'].value = 'Daily dispatch';
fields['style-new-text'].value = 'Three bullets.';
listeners.input({target: fields['style-new-name']});
assert.doesNotMatch(page.render(data, context), /Give the style a name/);
await page.actions['style-new']({}, context);
assert.equal(JSON.stringify(calls.find(([path]) => path === 'settings/style/new')[1]),
  JSON.stringify({name: 'Daily dispatch', instructions: 'Three bullets.'}));

page.actions['app-add-focus']({}, context);
await page.actions['app-add']({}, context);
assert.equal(JSON.stringify(calls.find(([path]) => path === 'settings/apps')[1]),
  JSON.stringify({exe: 'Slack.exe', kind: 'message'}));
fields['app-kind-slack.exe'] = {value: 'prompt'};
await page.actions['app-save']({dataset: {exe: 'slack.exe'}}, context);
assert.equal(calls.filter(([path]) => path === 'settings/apps').length, 2);
await page.actions['key-save']({dataset: {key: 'message'}}, context);
assert.equal(JSON.stringify(calls.find(([path]) => path === 'refine/key')[1]),
  JSON.stringify({key: 'message', shortcut: 'alt+shift+9'}));
fields['refine-key-message'].value = '';
await page.actions['key-save']({dataset: {key: 'message'}}, context);
assert.equal(calls.filter(([path]) => path === 'refine/key')[1][1].shortcut, '');
const keyInput = fields['refine-key-message'];
keyInput.value = 'alt+shift+9';
listeners.keydown({target: {closest: () => keyInput}, key: 'Backspace', preventDefault: () => {}});
assert.equal(keyInput.value, '');
listeners.keydown({target: {closest: () => keyInput}, key: '9', altKey: true, shiftKey: true, preventDefault: () => {}});
assert.equal(keyInput.value, 'alt+shift+9');
listeners.keydown({target: {closest: () => keyInput}, code: 'Digit1', key: '⁄', altKey: true, shiftKey: true, preventDefault: () => {}});
assert.equal(keyInput.value, 'alt+shift+1');
page.actions['style-open']({dataset: {key: 'prompt'}}, context);
await page.actions['style-try']({dataset: {key: 'prompt'}}, context);
const attempt = calls.find(([path]) => path === 'refine/run');
assert.equal(attempt[1].preview, true);
assert.ok(attempt[1].instructions.startsWith('Write a clear prompt.'));
assert.ok(attempt[1].instructions.includes('Put each request or point on its own line.'));
console.log('refine interactions ok');
})().catch((error) => { console.error(error); process.exit(1); });
""")


class RefineApiTest(unittest.TestCase):
    def test_default_selection_one_off_run_and_unbound_style_key(self):
        h = Pumped(self)
        status, page = h.call("GET", "/api/refine")
        self.assertEqual(status, 200)
        self.assertTrue(all(not style["result"] for style in page["styles"]))
        self.assertEqual(page["selected"], "clean" if sys.platform == "darwin" else "prompt")

        status, _ = h.call("POST", "/api/settings/writing", {"default": "email"})
        self.assertEqual(status, 200)
        status, _ = h.call("POST", "/api/refine/run", {"style": "message"})
        self.assertEqual(status, 200)
        self.assertEqual(h.session.one_off_styles[-1], "message")
        self.assertEqual(h.profile.dictate_default if sys.platform == "darwin" else h.profile.refine_kind, "email")
        self.assertEqual(h.call("GET", "/api/refine")[1]["selected"], "email")

        status, page = h.call("POST", "/api/refine/key", {
            "key": "message", "shortcut": "alt+shift+9"})
        self.assertEqual(status, 200)
        self.assertEqual(h.profile.style_shortcuts["message"], "alt+shift+9")
        self.assertEqual(h.call("POST", "/api/refine/key", {
            "key": "message", "shortcut": "alt+shift+9"})[0], 200)
        self.assertEqual(h.call("POST", "/api/refine/key", {
            "key": "tidy", "shortcut": "alt+shift+9"})[0], 400)
        self.assertEqual(next(s for s in page["styles"] if s["key"] == "tidy")["shortcut"], None)
        status, page = h.call("POST", "/api/refine/key", {"key": "message", "shortcut": ""})
        self.assertEqual(status, 200)
        self.assertNotIn("message", h.profile.style_shortcuts)
        self.assertEqual(next(s for s in page["styles"] if s["key"] == "message")["shortcut"], None)

    def test_app_mapping_custom_style_and_validation(self):
        h = Pumped(self)
        status, _ = h.call("POST", "/api/settings/apps", {"exe": "Code.exe", "kind": "message"})
        self.assertEqual(status, 200)
        self.assertEqual((h.profile.dictate_apps if sys.platform == "darwin" else h.profile.kinds)["code.exe"], "message")
        apps = h.call("GET", "/api/refine")[1]["apps"]
        self.assertEqual(next(app for app in apps if app["exe"] == "code.exe")["kind"], "message")

        status, _ = h.call("POST", "/api/settings/style/new", {
            "name": "Standup update", "instructions": "Three short bullets: done, next, blocked."})
        self.assertEqual(status, 200)
        page = h.call("GET", "/api/refine")[1]
        custom = next(style for style in page["styles"] if style["label"] == "Standup update")
        self.assertEqual(custom["result"], "")
        self.assertFalse(custom["builtin"])
        status, error = h.call("POST", "/api/settings/style/new", {"name": "", "instructions": ""})
        self.assertEqual(status, 400)
        self.assertIn("name", error["error"])

    def test_tune_instructions_save_and_reset(self):
        h = Pumped(self)
        instructions = "\n".join((
            "Write clearly.",
            "Keep my wording where it already works.",
            "Make it shorter without dropping any facts or requests.",
        ))
        status, _ = h.call("POST", "/api/settings/style", {
            "key": "prompt", "instructions": instructions})
        self.assertEqual(status, 200)
        text = h.profile.style_edits["prompt"]
        self.assertIn("Keep my wording where it already works.", text)
        self.assertIn("Make it shorter without dropping any facts or requests.", text)
        self.assertNotIn("Put each request or point on its own line.", text)

        status, _ = h.call("POST", "/api/settings/style", {"key": "prompt", "reset": True})
        self.assertEqual(status, 200)
        self.assertNotIn("prompt", h.profile.style_edits)
        prompt = next(s for s in h.call("GET", "/api/refine")[1]["styles"] if s["key"] == "prompt")
        self.assertEqual(prompt["tune"], {
            "keep": True, "shorter": False, "separate": True})
        status, _ = h.call("POST", "/api/refine/run", {
            "style": "prompt", "preview": True,
            "instructions": "Write clearly.", "tune": {"like": True}})
        self.assertEqual(status, 400)

    def test_try_calls_the_real_refiner_without_saving_or_changing_default(self):
        h = Pumped(self)
        answered = threading.Event()
        release = threading.Event()

        def answer(text, instruction, **kwargs):
            self.assertEqual(text, "Tell the team the release moved to Thursday and ask who can help test on Wednesday.")
            self.assertTrue(kwargs["polish"])
            self.assertEqual(kwargs["kind"], "prompt")
            self.assertEqual(kwargs["instructions"], "Write a terse prompt.")
            release.wait(2)
            answered.set()
            return "A result returned by the agent", ""

        with mock.patch("flow.refine.refine", side_effect=answer) as refine:
            status, page = h.call("POST", "/api/refine/run", {
                "style": "prompt", "preview": True, "instructions": "Write a terse prompt."})
            self.assertEqual(status, 200)
            self.assertIn("prompt", page["preview_pending"])
            release.set()
            self.assertTrue(answered.wait(2))
            deadline = threading.Event()
            deadline.wait(0.02)
            page = h.call("GET", "/api/refine")[1]
        refine.assert_called_once()
        prompt = next(style for style in page["styles"] if style["key"] == "prompt")
        self.assertEqual(prompt["result"], "A result returned by the agent")
        self.assertEqual(page["preview_pending"], [])
        self.assertNotIn("prompt", h.profile.style_edits)
        self.assertEqual(h.profile.refine_kind, "prompt")


if __name__ == "__main__":
    unittest.main()


class MacAppStyles(unittest.TestCase):
    @mock.patch("sys.platform", "darwin")
    def test_mac_names_match_real_processes(self):
        from flow import kinds
        h = Pumped(self)
        for name in ("Mail.app", "Google Chrome", "Editor, Beta"):
            status, _ = h.call("POST", "/api/settings/apps", {"exe": name, "kind": "email"})
            self.assertEqual(status, 200)
            self.assertEqual(kinds.dictate_style(h.profile, name.removesuffix(".app")), "email")
        for name in ("", " ", ".app", "../Mail.app", "C:\\Mail", "A\nB", 123):
            status, _ = h.call("POST", "/api/settings/apps", {"exe": name, "kind": "email"})
            self.assertEqual(status, 400)

    @mock.patch("sys.platform", "darwin")
    @mock.patch("flow.home.mac_apps.applications", return_value={
        "Example URL Handler": "example", "Example": "Example", "Visual Studio Code": "Code"})
    def test_suggest_one_label_per_process_and_save_its_real_name(self, _apps):
        h = Pumped(self)
        page = h.call("GET", "/api/refine")[1]
        self.assertEqual(set(page["mac_apps"]), {"Example", "Visual Studio Code"})
        status, _ = h.call("POST", "/api/settings/apps", {
            "exe": "Visual Studio Code", "app_name": True, "kind": "prompt"})
        self.assertEqual(status, 200)
        self.assertEqual(h.profile.dictate_apps, {"code": "prompt"})

    def test_invalid_delivery_rejected_without_mutating_the_default(self):
        h = Pumped(self)
        old = h.profile.refine_kind
        status, _ = h.call("POST", "/api/settings/writing", {"fallback": "oops", "default": "email"})
        self.assertEqual(status, 400)
        self.assertEqual(h.profile.refine_kind, old)
