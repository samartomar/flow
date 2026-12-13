import json
import subprocess
import unittest
from pathlib import Path

from flow.home.server import FILES
from test_home import TestTheServerAnswersOnlyItsOwnWindow


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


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


class TestRuntimeStaticFiles(TestTheServerAnswersOnlyItsOwnWindow):
    def test_bootstrap_and_bounded_surface_assets_are_served_safely(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertIn('<script src="/runtime.js" defer></script>', html)
        for name in ("runtime",):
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
