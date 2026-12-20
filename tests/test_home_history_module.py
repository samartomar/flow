import subprocess
import unittest
from pathlib import Path


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class HistoryModuleTest(unittest.TestCase):
    def test_renderer_uses_drawn_rows_filters_highlights_and_real_unsure_scores(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const window = {FlowPages: {register: (name, value) => { assert.equal(name, 'history'); page = value; }}};
const document = {addEventListener: () => {}, getElementById: () => null};
class MutationObserver { constructor() {} observe() {} }
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document, MutationObserver, navigator: {}, setTimeout, clearTimeout});
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const context = {esc, icon: () => '', C: {}, HERE: 'this Mac', redraw: () => {}, toast: () => {}, api: () => new Promise(() => {})};
page.load(context);
const loadingHtml = window.FlowHistory.loading();
assert.ok(loadingHtml.includes('0 entries · Last 30 days'));
assert.ok(!loadingHtml.includes('Loading your kept words'));
assert.ok(!loadingHtml.includes('>—</span>'));
const row = {id: 'one', kind: 'refined', outcome: 'refined', style: 'Prompt', text: 'the cache key drains', day: 'Today', time: '16:42', app: 'Terminal'};
const html = page.render({choice: 'keep', days: 30, total_count: 2, match_count: 1, counts: {all: 1, dictated: 0, refined: 1, asked: 0, set_aside: 0}, entries: [row], groups: [{day: 'Today', count: 1, entries: [row]}], query: 'cache key', kind: 'all', today: {}}, context);
for (const expected of ['Pause history', 'Asked', 'Unclear speech', 'Today · 1 match', '<mark>cache key</mark>', 'Copy', 'Paste again', 'More actions', 'What Flow heard']) assert.ok(html.includes(expected), expected);
const heard = {id: 'one', heard: 'the cue drains', corrected: 'the queue drains', landed: 'the queue drains', words: [{word: 'cue', score: -0.544727, scale: 'token', unsure: true}], lexicon: true};
page.actions['history-heard']({dataset: {id: 'one'}}, {...context, api: async () => heard});
setTimeout(() => {
  const expanded = page.render({choice: 'keep', days: 30, total_count: 1, match_count: 1, counts: {all: 1}, entries: [row], groups: [{day: 'Today', count: 1, entries: [row]}], query: '', kind: 'all', today: {}}, context);
  assert.ok(expanded.includes('Not sure: 58%'));
  assert.ok(expanded.includes('<span class="history-unsure-score">58%</span>'));
  assert.ok(expanded.includes('What Flow heard'));
  assert.ok(expanded.includes('Flow fixed'));
  assert.ok(expanded.includes('cue <span aria-hidden="true">→</span> queue'));
  assert.ok(expanded.includes('Rewritten text'));
  assert.ok(!expanded.includes('>Landed</span>'));
  assert.ok(expanded.includes('Always write “queue” for “cue”'));
  console.log('history module ok');
}, 0);
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "history.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_surface_assets_exist_and_use_only_token_roles(self):
        self.assertTrue((STATIC / "history.js").is_file())
        css = (STATIC / "history.css").read_text(encoding="utf-8")
        self.assertIn("-webkit-line-clamp: 3", css)
        self.assertIn(":focus-visible", css)
        self.assertIn("@media", css)
        js = (STATIC / "history.js").read_text(encoding="utf-8")
        self.assertNotIn("style=", js)
        self.assertNotIn("MutationObserver", js)

    def test_stale_load_guard_search_debounce_and_route_leave_cleanup(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const listeners = {};
let activeElement = null;
const window = {
  FlowPages: {register: (_name, value) => { page = value; }},
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
};
const document = {
  get activeElement() { return activeElement; },
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
  getElementById: () => null,
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {
  window, document, navigator: {}, setTimeout, clearTimeout,
});
const resolvers = [];
let route = 'history';
let redraws = 0;
const esc = (v) => String(v ?? '');
const context = {
  esc, icon: () => '', C: {}, HERE: 'this Mac',
  current: () => route,
  redraw: () => { redraws++; },
  toast: () => {},
  run: async (fn) => await fn(),
  api: (path) => {
    if (path === 'history/heard') {
      return Promise.resolve({id: 'one', heard: 'cue', corrected: 'queue', landed: 'queue', words: []});
    }
    return new Promise((resolve) => resolvers.push(resolve));
  },
};
(async () => {
  const first = page.load(context);
  const second = page.load(context);
  resolvers[1]({choice: 'keep', kind: 'all', query: 'second', counts: {}, entries: [], groups: []});
  resolvers[0]({choice: 'keep', kind: 'all', query: 'stale', counts: {}, entries: [], groups: []});
  assert.equal(await first, null, 'stale response must be discarded');
  assert.equal((await second).query, 'second');

  // Typing in #history-q marks history busy and preserves view.query against stale render()
  const searchField = {id: 'history-q', value: 'typing'};
  activeElement = searchField;
  listeners.input[0]({target: searchField});
  assert.equal(page.busy(), true);
  const html = page.render({choice: 'keep', kind: 'all', query: '', counts: {}, entries: [], groups: []}, context);
  assert.ok(html.includes('value="typing"'));

  // Keydown Escape is ignored outside history route
  await page.actions['history-heard']({dataset: {id: 'one'}}, context);
  const beforeEscape = redraws;
  route = 'home';
  listeners.keydown[0]({key: 'Escape', target: {}, preventDefault() {}});
  assert.equal(redraws, beforeEscape, 'keydown ignored on another route');

  // Unmount clears heard/correction state
  page.unmount();
  const afterLeave = page.render({choice: 'keep', kind: 'all', query: '', counts: {}, entries: [{id: 'one', text: 'queue', outcome: 'dictated'}], groups: [{day: 'Today', count: 1, entries: [{id: 'one', text: 'queue', outcome: 'dictated'}]}]}, context);
  assert.ok(!afterLeave.includes('class="history-heard"'));
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "history.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
