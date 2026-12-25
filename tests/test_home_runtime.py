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
const renderStats = (stats) => page.render({
  stats, accuracy: {}, receipt: {}, setup: [], history: {choice: 'keep'},
  recent: [], running: true, agent_available: true, day_one: false,
}, context);
const hoursHtml = renderStats({all_words: 9908, all_saved_minutes: 158, today_words: 1174, saved_minutes: 18, typing_wpm: 40});
assert.match(hoursHtml, /<strong class="today-total-saved">2\.6<\/strong> hrs saved total/);
assert.match(hoursHtml, /<strong class="today-saved">18<\/strong> min saved today/);
const minsHtml = renderStats({all_words: 2400, all_saved_minutes: 45, today_words: 200, saved_minutes: 3});
assert.match(minsHtml, /<strong class="today-total-saved">45<\/strong> min saved total/);
assert.match(minsHtml, /<strong class="today-saved">3<\/strong> min saved today/);
const noneHtml = renderStats({all_words: null, all_saved_minutes: 100, today_words: 0, saved_minutes: 0});
assert.doesNotMatch(noneHtml, /today-total/);
assert.doesNotMatch(noneHtml, /today-total-saved/);
assert.match(noneHtml, /0<\/strong> min saved today/);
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


class TestFrontendAuditRegressionContracts(unittest.TestCase):
    def test_runtime_failed_load_recovery_unified_disclosure_and_hooks(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const added = [];
const listeners = {};
const rowMenu = {open: true, contains: () => false, matches: (sel) => /row-more/.test(sel)};
const historyMenu = {open: true, contains: (t) => t === menuItem, matches: (sel) => /history-more/.test(sel)};
const menuItem = {closest: (sel) => sel === '[role=menuitem]' ? menuItem : sel.includes('history-more') ? historyMenu : null};
const document = {
  head: {appendChild: (el) => { added.push(el); }},
  querySelector: () => null,
  querySelectorAll: (sel) => sel.includes('row-more') ? [rowMenu, historyMenu] : [],
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
  createElement: (kind) => ({kind, dataset: {}, removed: false, remove() { this.removed = true; }}),
};
const window = {document};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document});
(async () => {
  const first = window.FlowPages.ensure('today');
  const scriptEl = added.find((el) => el.kind === 'script');
  scriptEl.onerror();
  await assert.rejects(first, /Could not load today/);
  assert.equal(scriptEl.removed, true, 'broken script tag removed on error');
  const retry = window.FlowPages.ensure('today');
  const retryEl = added.filter((el) => el.kind === 'script').at(-1);
  assert.notEqual(retryEl, scriptEl, 'failed loads[name] deleted so retry creates a new script');
  retryEl.onload();
  await retry;

  let unmounted = false;
  window.FlowPages.register('today', {
    render: () => 'ok',
    loading: () => 'skel',
    status: () => 'stat',
    unmount: () => { unmounted = true; },
    busy: () => true,
  });
  assert.equal(window.FlowPages.loading('today', {}), 'skel');
  assert.equal(window.FlowPages.status('today', {}, {}), 'stat');
  assert.equal(window.FlowPages.busy('today'), true);
  window.FlowPages.unmount('today', {});
  assert.equal(unmounted, true);

  // Outside click closes row-more and menuitem click closes history-more
  listeners.click[0]({target: {closest: () => null}});
  assert.equal(rowMenu.open, false);
  listeners.click[0]({target: menuItem});
  assert.equal(historyMenu.open, false);
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "runtime.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_today_guards_missing_fix_and_model_and_omits_article_tabindex(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const window = {FlowPages: {register: (_name, value) => { page = value; }, keycaps: () => ''}};
const localStorage = {getItem: () => '', setItem: () => {}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, localStorage});
const context = {
  esc: (v) => String(v ?? ''), icon: () => '', C: {}, HERE: 'this Mac',
  state: {expandedRows: new Set(), heardView: null, receiptItems: null, dismissedTip: ''},
  renderHeard: () => '', redraw: () => {}, api: async () => ({}),
  run: () => {}, show: async () => {}, current: () => 'home', location: {hash: '#/home'},
};
const html = page.render({
  health: 'needs_you', running: true, agent_available: true, day_one: true,
  failures: [{code: 'unknown', level: 3, sentence: 'Oops', fix: null}],
  setup: [{id: 'model', title: 'Model', detail: 'Loading', done: false}],
  model: null, stats: {}, accuracy: {}, receipt: {}, history: {choice: 'keep'},
  recent: [{id: '1', text: 'hello', outcome: 'dictated'}],
}, context);
assert.match(html, /class="today-row " data-act="row-focus"/);
assert.doesNotMatch(html, /<article[^>]*tabindex="0"/);
assert.match(page.loading(context), /today-loading/);
assert.match(page.status({health: 'ready', agent_available: true, setup: []}, context), /Ready/);
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "today.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        today_src = (STATIC / "today.js").read_text(encoding="utf-8")
        self.assertNotIn("MutationObserver", today_src)

    def test_start_module_busy_guards_code_normalization_and_unmount(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const listeners = {};
const window = {
  FlowPages: {register: (_name, value) => { page = value; }},
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
};
const document = {
  body: {classList: {contains: () => true}},
  getElementById: () => null,
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {
  window, document, navigator: {platform: 'MacIntel'},
});
const calls = [];
const context = {
  esc: (v) => String(v ?? ''), icon: () => '', C: {}, HERE: 'this Mac',
  location: {hash: '#/start'}, current: () => 'start',
  redraw: () => {}, show: async () => {}, run: async (fn) => await fn(), toast: () => {},
  api: async (path, body) => {
    calls.push([path, body]);
    if (path === 'start/step') return {first_run: {last: {outcome: 'passed'}}, mic: {listen: {}}, writing: {styles: []}, model: {final: {}}, practice: {}, history: {}};
    return {first_run: {current: 'keys'}, keys: {dictate: 'alt+z'}, mic: {listen: {}, devices: []}, writing: {styles: []}, model: {final: {}}, practice: {}, history: {}};
  },
};
(async () => {
  page.render({first_run: {current: 'keys'}, keys: {dictate: 'alt+z'}, mic: {listen: {}, devices: []}, writing: {styles: []}, model: {final: {}}, practice: {}, history: {}}, context);
  // Option+Z on macOS sends event.key='Ω' with event.code='KeyZ'
  let prevented = false;
  listeners.keydown[0]({key: 'Ω', code: 'KeyZ', altKey: true, ctrlKey: false, shiftKey: false, metaKey: false, preventDefault() { prevented = true; }});
  assert.equal(prevented, true, 'Option+Z matched via event.code KeyZ');
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(calls.some(([p, b]) => p === 'start/step' && b.shortcut === 'alt+z'), true);
  // Skipping from mic step stops start/listen and resets step on unmount
  page.render({first_run: {current: 'mic'}, keys: {dictate: 'alt+z'}, mic: {listen: {}, devices: []}, writing: {styles: []}, model: {final: {}}, practice: {}, history: {}}, context);
  await page.actions['fr-next']({}, context); // advances to mic or style; unmount resets step
  page.unmount();
  const reentered = page.render({first_run: {current: 'welcome'}, keys: {}, mic: {listen: {}, devices: []}, writing: {styles: []}, model: {final: {}}, practice: {}, history: {}}, context);
  assert.match(reentered, /Talk, and Flow writes it/);
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "start.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_frontend_security_and_structure_contracts(self):
        app_js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn('/^https?:\\/\\//i.test(pk.piper.samples', app_js)
        self.assertIn('Uint8Array.fromBase64', app_js)
        self.assertNotIn('Uint8Array.from(atob', app_js)
        self.assertNotIn('tryText', app_js)
        self.assertIn('goneShown', app_js)
        self.assertIn('pendingConfirm = null;\n      correctionConfirm = null;', app_js)
        self.assertIn('data.conversations?.current', app_js)
        self.assertIn('window.FlowEditor?.unmount()', app_js)

        editor_css = (STATIC / "editor.css").read_text(encoding="utf-8")
        self.assertIn('z-index: 20000', editor_css)
        mac_css = (STATIC / "settings_mac_data.css").read_text(encoding="utf-8")
        self.assertNotIn('body.flow-text-size-200', mac_css)

        agent_js = (STATIC / "settings_speech_agent.js").read_text(encoding="utf-8")
        self.assertIn('statuses.unknown', agent_js)

        shortcuts_js = (STATIC / "settings_shortcuts.js").read_text(encoding="utf-8")
        self.assertIn('setInterval(poll, 250)', shortcuts_js)
        self.assertNotIn('setInterval(poll, 50)', shortcuts_js)

        tx_js = (STATIC / "transforms.js").read_text(encoding="utf-8")
        self.assertIn('if(apply)apply.disabled=true', tx_js)
        self.assertIn('role="listbox"', tx_js)
        self.assertIn('role="option"', tx_js)
        self.assertIn('aria-activedescendant', tx_js)

        editor_js = (STATIC / "editor.js").read_text(encoding="utf-8")
        self.assertIn('icon("plus"', editor_js)
        self.assertIn('icon("sidebar"', editor_js)
        self.assertIn('state.messages.at(-1)?.text', editor_js)
        self.assertIn('queue = queue.then(save)', editor_js)

        fmt_js = (STATIC / "note_format.js").read_text(encoding="utf-8")
        self.assertIn('execCommand?.("delete"', fmt_js)
        self.assertIn('syncTypography', fmt_js)

        history_js = (STATIC / "history.js").read_text(encoding="utf-8")
        self.assertNotIn('tabindex="0"', history_js)
        self.assertIn("failureSignature = JSON.stringify(live.failures);", app_js)
        self.assertIn("recoveryMode = false;\n        failureSignature = \"\";", app_js)
