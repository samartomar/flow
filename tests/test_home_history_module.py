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
assert.ok(loadingHtml.includes('0 things you said in the last 30 days'));
assert.ok(!loadingHtml.includes('Loading your kept words'));
assert.ok(!loadingHtml.includes('>—</span>'));
const row = {id: 'one', kind: 'refined', outcome: 'refined', style: 'Prompt', text: 'the cache key drains', day: 'Today', time: '16:42', app: 'Terminal'};
const html = page.render({choice: 'keep', days: 30, total_count: 2, match_count: 1, counts: {all: 1, dictated: 0, refined: 1, asked: 0, set_aside: 0}, entries: [row], groups: [{day: 'Today', count: 1, entries: [row]}], query: 'cache key', kind: 'all', today: {}}, context);
for (const expected of ['Pause history', 'Asked', 'Set aside', 'Today · 1 match', '<mark>cache key</mark>', 'Copy', 'Paste again', 'More actions', 'What Flow heard']) assert.ok(html.includes(expected), expected);
const heard = {id: 'one', heard: 'the cue drains', corrected: 'the queue drains', landed: 'the queue drains', words: [{word: 'cue', score: -0.544727, scale: 'token', unsure: true}], lexicon: true};
page.actions['history-heard']({dataset: {id: 'one'}}, {...context, api: async () => heard});
setTimeout(() => {
  const expanded = page.render({choice: 'keep', days: 30, total_count: 1, match_count: 1, counts: {all: 1}, entries: [row], groups: [{day: 'Today', count: 1, entries: [row]}], query: '', kind: 'all', today: {}}, context);
  assert.ok(expanded.includes('Not sure: 58%'));
  assert.ok(expanded.includes('<span class="history-unsure-score">58%</span>'));
  assert.ok(expanded.includes('What Flow heard'));
  assert.ok(expanded.includes('Flow fixed'));
  assert.ok(expanded.includes('cue <span aria-hidden="true">→</span> queue'));
  assert.ok(expanded.includes('Refine wrote'));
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
        self.assertNotIn("style=", (STATIC / "history.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
