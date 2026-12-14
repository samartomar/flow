import json
import subprocess
import unittest
from pathlib import Path

from flow.home.server import FILES
from test_home import TestTheServerAnswersOnlyItsOwnWindow


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class TestGeneratedHomeIcons(unittest.TestCase):
    def test_icon_api_uses_the_generated_drawings_and_legacy_names(self):
        import importlib.util

        source = (STATIC / "app.js").read_text(encoding="utf-8")
        icons_path = STATIC.parents[2] / "design" / "redesign" / "system" / "icons.py"
        spec = importlib.util.spec_from_file_location("home_generated_icons", icons_path)
        icons = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(icons)
        self.assertNotIn("const PATHS = {", source)
        for name, (body, _use) in icons.ICONS.items():
            with self.subTest(icon=name):
                key = f'"{name}"' if "-" in name else name
                self.assertIn(f'{key}: \'{body}\'', source)
        for legacy, drawn in {
            "wave": "voice", "chat": "ask", "layers": "models", "sliders": "settings",
            "system": "app", "chip": "app", "lock": "shield", "warn": "warning",
            "circle": "info", "circlecheck": "success", "refresh": "retry",
            "arrow": "send", "pencil": "refine", "bookmark": "keep", "aside": "warning",
            "x": "close",
        }.items():
            with self.subTest(legacy=legacy):
                self.assertIn(f'{legacy}: "{drawn}"', source)
        self.assertIn('viewBox="0 0 16 16"', source)
        self.assertIn("sw = STROKE", source)
        self.assertIn("GENERATED_PATHS[ICON_ALIASES[name] || name]", source)


class TestHomeShellComposition(unittest.TestCase):
    def setUp(self):
        self.source = (STATIC / "app.js").read_text(encoding="utf-8")

    def test_rail_uses_drawn_names_real_badges_and_compact_hooks(self):
        for drawn in ('icon: "note"', 'icon: "dictionary"', 'icon: "refine"',
                      'icon: "ask"', 'icon: "settings"'):
            self.assertIn(drawn, self.source)
        self.assertIn("live?.badges?.[n.id]", self.source)
        self.assertIn('class="count"', self.source)
        self.assertIn('data-route="${n.id}"', self.source)
        poll = self.source[self.source.index("async function poll()"):]
        self.assertIn("renderNav();", poll)

    def test_status_names_health_microphone_engine_and_agent_without_a_mode_action(self):
        status = self.source[self.source.index("function renderStatus()"):]
        status = status[:status.index("\n  }\n")]
        for content in ('class="row health health-', 'class="row line"', '"mic-off"', 'icon("models"',
                        'icon("terminal"', "live.agent", "live.model"):
            self.assertIn(content, status)
        self.assertNotIn('class="mode ', status)
        self.assertNotIn("MODE_WORD", status)
        self.assertNotIn("glyph(", status)

    def test_native_open_is_shared_and_ask_rows_do_not_enter_legacy_ask(self):
        self.assertIn("function openFlowWindow(tab, item = \"\")", self.source)
        self.assertIn('api("flow-window/open", {tab, item, inline: true})', self.source)
        context = self.source[self.source.index("function pageContext()"):]
        context = context[:context.index("\n  }\n")]
        self.assertIn("openFlowWindow", context)
        ask = self.source[self.source.index("function renderAskHome(d)"):]
        ask = ask[:ask.index("\n  }\n")]
        self.assertIn('data-act="flow-window-open" data-tab="conversations"', ask)
        self.assertNotIn('data-act="conv-open"', ask)
        self.assertIn('el.dataset.conv || el.dataset.item || ""', self.source)


class TestPageRuntime(unittest.TestCase):
    def test_register_ensure_render_and_action_delegate_with_shared_context(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const added = [];
const document = {
  head: {appendChild: (el) => { added.push(el); if (el.onload) el.onload(); }},
  querySelector: (selector) => added.find((el) => el.kind === 'link' && `link[data-page="${el.dataset.page}"]` === selector) || null,
  createElement: (kind) => ({kind, dataset: {}}),
};
const window = {};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document});
(async () => {
  assert.equal(window.FlowPages.render('missing', {}, {}), undefined);
  await window.FlowPages.ensure('today');
  assert.deepEqual(added.map((el) => el.src || el.href), ['/today.js', '/today.css']);
  window.FlowPages.register('today', {
    render: (data, context) => `${data.title}:${context.token}`,
    actions: {save: (el, context) => context.saved.push(el.dataset.id)},
  });
  assert.equal(window.FlowPages.render('today', {title: 'Today'}, {token: 'shared'}), 'Today:shared');
  const context = {saved: []};
  assert.equal(window.FlowPages.action('today', 'save', {dataset: {id: '42'}}, context), true);
  assert.deepEqual(context.saved, ['42']);
  assert.equal(window.FlowPages.action('today', 'unknown', {}, context), false);
  assert.equal(await window.FlowPages.ensure('https://evil.example/x.js'), undefined);
  assert.equal(added.length, 2);
  console.log(JSON.stringify({assets: added.map((el) => el.src || el.href)}));
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "runtime.js")],
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        assets = json.loads(result.stdout)["assets"]
        self.assertEqual(assets, ["/today.js", "/today.css"])


class TestTodayModule(unittest.TestCase):
    def test_today_registers_its_renderer_and_home_actions_with_injected_dependencies(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const window = {FlowPages: {register: (name, value) => { assert.equal(name, 'home'); page = value; }}};
const stored = [];
const localStorage = {getItem: () => '', setItem: (key, value) => stored.push([key, value])};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, localStorage});
const context = {
  esc: (value) => String(value), icon: () => '', C: {}, HERE: 'this Mac',
  todayRow: (row) => row.text,
  state: {expandedRows: new Set(), heardView: null, receiptItems: null, dismissedTip: ''},
  renderHeard: () => '', redraw: () => stored.push(['redraw', '']),
  api: async () => ({items: []}), run: () => {}, show: () => Promise.resolve(),
  current: () => 'home', location: {hash: '#/home'},
};
const html = page.render({
  stats: {today_words: 3}, accuracy: {}, receipt: {}, setup: [], history: {choice: 'keep'},
  recent: [{id: '1', text: 'hello world', outcome: 'dictated'}], running: true,
  agent_available: true, day_one: false, tips: [{id: 'tip', title: 'Tip', text: 'Words'}],
}, context);
assert.match(html, /<h1>Welcome back!<\/h1>/);
assert.match(html, /hello world/);
assert.match(html, /class="today-words">3</);
assert.match(html, /class="note today-count"[^>]*>1 today/);
page.actions['tip-dismiss']({dataset: {id: 'tip'}}, context);
assert.deepEqual(stored, [['flow-tip-dismissed', 'tip'], ['redraw', '']]);
assert.equal(context.state.dismissedTip, 'tip');
console.log('today module ok');
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "today.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        source = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("function renderHome(", source)


class TestRuntimeStaticFiles(TestTheServerAnswersOnlyItsOwnWindow):
    def test_bootstrap_and_bounded_surface_assets_are_served_safely(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertIn('<script src="/runtime.js" defer></script>', html)
        for name in ("runtime", "today"):
            with self.subTest(name=name):
                status, headers, body = self.request(f"/{name}.js")
                self.assertEqual(status, 200)
                self.assertTrue(body)
                self.assertEqual(headers["Content-Type"], "text/javascript; charset=utf-8")
                self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        for path in ("/unknown.js", "/runtime.css", "/%2e%2e/runtime.js"):
            status, _headers, _body = self.request(path)
            self.assertEqual(status, 404)
        self.assertNotIn("/unknown.js", FILES)
