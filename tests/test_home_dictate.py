import json
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from test_home import Pumped

from flow import edits
from flow.home.demo import ReadingMic


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class DictateServiceTest(unittest.TestCase):
    def test_learned_pair_keeps_its_source_and_usage_when_declared(self):
        h = Pumped(self)
        h.profile.learned = {"cloud code": {"claude code": 2}}
        (h.folder / "lexicon.txt").write_text(
            "Cloud code -> Claude Code\nKubernetis -> Kubernetes\n", encoding="utf-8")
        h.profile.pairs["Cloud code -> Claude Code"] = 22

        status, page = h.call("GET", "/api/dictate")

        self.assertEqual(status, 200)
        self.assertEqual(page["corrections"]["pairs"], [
            {"wrong": "Cloud code", "right": "Claude Code", "used": 22,
             "source": "From your fixes"},
            {"wrong": "Kubernetis", "right": "Kubernetes", "used": 0,
             "source": "You added it"},
        ])
        self.assertEqual(page["corrections"]["cap"], 64)

    def test_offer_names_the_workspace(self):
        h = Pumped(self)
        h.session.workspace = "/work/billing"
        h.profile.pairs["retry budget -> retry_budget"] = 2
        page = h.call("GET", "/api/dictate")[1]
        self.assertEqual(page["corrections"]["project"], "billing")

    def test_learned_offer_accept_and_reject_return_to_dictate(self):
        h = Pumped(self)
        h.profile.pairs["retry budget -> retry_budget"] = 2
        offers = h.call("GET", "/api/dictate")[1]["corrections"]["learned"]
        self.assertEqual(offers, [{"wrong": "retry budget", "right": "retry_budget",
                                   "times": 2, "status": "offer"}])

        status, page = h.call("POST", "/api/voice/learned", {
            "wrong": "retry budget", "right": "retry_budget", "action": "fix",
            "page": "dictate"})
        self.assertEqual(status, 200)
        self.assertIn("corrections", page)
        self.assertEqual(page["corrections"]["learned"][0]["status"], "fixed")
        self.assertEqual(page["corrections"]["pairs"][0]["source"], "From your fixes")

        h.profile.pairs["a c p -> ACP"] = 2
        status, page = h.call("POST", "/api/voice/learned", {
            "wrong": "a c p", "right": "ACP", "action": "never", "page": "dictate"})
        self.assertEqual(status, 200)
        self.assertEqual(next(row for row in page["corrections"]["learned"]
                              if row["right"] == "ACP")["status"], "declined")
        self.assertNotIn("a c p -> ACP", (h.folder / "lexicon.txt").read_text())

    def test_undo_removes_only_the_unchanged_added_pair(self):
        h = Pumped(self)
        path = h.folder / "lexicon.txt"
        path.write_bytes(b"# keep\r\nterm\r\n")
        pair = {"wrong": "a   c p", "right": "ACP"}
        self.assertEqual(h.call("POST", "/api/dictate/correction", pair)[0], 200)
        body = {"wrong": pair["wrong"], "expected_right": pair["right"]}
        remove = "/api/voice/correction/remove"
        self.assertEqual(h.call("POST", remove, body)[0], 200)
        self.assertEqual(path.read_bytes(), b"# keep\r\nterm\r\n")
        for line in (b"a c p -> A different value", b"a c p -> ACP # edited", b"a c p -> ACP\na c p -> ACP"):
            path.write_bytes(line)
            self.assertEqual(h.call("POST", remove, body)[0], 400)
            self.assertEqual(path.read_bytes(), line)

    def test_shared_64_line_cap_refuses_an_extra_pair(self):
        h = Pumped(self)
        (h.folder / "lexicon.txt").write_text(
            "".join(f"wrong{i} -> right{i}\n" for i in range(64)), encoding="utf-8")
        status, page = h.call("POST", "/api/dictate/correction",
                              {"wrong": "overflow", "right": "refused"})
        self.assertEqual(status, 400)
        self.assertIn("full at 64", page["error"])
        self.assertEqual(len(h.call("GET", "/api/dictate")[1]["corrections"]["pairs"]), 64)

    def test_drawn_command_grammar_and_record_only_languages(self):
        h = Pumped(self)
        h.profile.languages = ["en", "es"]
        page = h.call("GET", "/api/dictate")[1]
        self.assertEqual(page["commands"], [
            {"say": "scratch that", "does": "Removes what you just said"},
            {"say": "change Tuesday to Thursday", "does": "Fixes a word in what landed"},
            {"say": "polish that", "does": "Refines what just landed"},
            {"say": "make it shorter", "does": "Refines it shorter"},
            {"say": "new line · new paragraph", "does": "Breaks the line"},
            {"say": "boom", "does": "Sends a held draft"},
            {"say": "enter boom", "does": "Sends and presses Enter"},
            {"say": "done", "does": "Ends one piece of writing"},
        ])
        for phrase, kind in (("scratch that", "undo"),
                             ("change Tuesday to Thursday", "local"),
                             ("polish that", "semantic"), ("make it shorter", "semantic"),
                             ("new line", "local"), ("new paragraph", "local"),
                             ("boom", "send_trigger"), ("enter boom", "send_trigger")):
            with self.subTest(phrase=phrase):
                self.assertEqual(edits.plan(phrase, "Meeting on Tuesday").kind, kind)
        languages = page["voice"]["languages"]
        self.assertEqual(languages["selected"], ["en", "es"])
        self.assertFalse(languages["narrows_detection"])
        self.assertIn("doesn't narrow detection yet", languages["note"])
        self.assertIn("Hindi and Hinglish", languages["unsupported"])

    def test_legacy_measure_response_also_draws_dictate(self):
        h = Pumped(self)
        status, page = h.call("POST", "/api/voice/check", {"action": "start"})
        self.assertEqual(status, 200)
        self.assertIn("dictionary", page)
        self.assertIn("corrections", page)
        h.call("POST", "/api/voice/check", {"action": "cancel"})

    def test_whole_chain_microphone_hearing_corrections_and_landing(self):
        h = Pumped(self)
        h.home.mic_factory = lambda: ReadingMic(rate=20.0)
        h.home.surface = mock.Mock()
        (h.folder / "lexicon.txt").write_text(
            "please we view -> please review\n", encoding="utf-8")
        status, page = h.call("POST", "/api/dictate/chain", {"action": "start"})
        self.assertEqual(status, 200)
        deadline = time.time() + 10
        while page["chain"]["state"] not in ("done", "failed") and time.time() < deadline:
            time.sleep(0.02)
            page = h.call("GET", "/api/dictate")[1]
        self.assertEqual(page["chain"]["state"], "done", page["chain"]["error"])
        self.assertEqual([step["name"] for step in page["chain"]["steps"]],
                         ["Microphone", "Hearing", "Corrections", "Landing"])
        self.assertTrue(all(step["state"] == "done" for step in page["chain"]["steps"]))
        landed = h.home.surface._paste_last.call_args.kwargs["text"]
        self.assertIn("please review", landed.lower())
        self.assertNotIn("we view", landed.lower())


class DictateDomTest(unittest.TestCase):
    def test_tabs_pairs_modal_voice_rows_and_actions(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const window = {FlowPages: {register: (name, value) => { assert.equal(name, 'dictate'); page = value; }}};
const focused = [];
const fields = {'dictate-fix-wrong': {value: 'Kubernetis', focus: () => focused.push('dictate-fix-wrong')},
                'dictate-fix-right': {value: 'Kubernetes', focus: () => focused.push('dictate-fix-right')}};
const document = {getElementById: (id) => fields[id] || null, addEventListener: () => {}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document});
const calls = [];
const state = {};
const context = {
  esc: String, icon: () => '', C: {}, HERE: 'this Mac', state,
  redraw: () => calls.push(['redraw']),
  toast: (_text, _bad, options) => { context.notice = options; },
  run: async (fn) => { const value = await fn(); calls.push(['run', value]); },
  api: async (name, body) => { calls.push([name, body]); return {ok: true}; },
  current: () => "dictate", fetchPage: async () => ({fresh: true}), location: {hash: '#/dictate'}, show: async () => {},
};
const data = {
  corrections: {pairs: [
    {wrong: 'Cloud code', right: 'Claude Code', used: 22, source: 'From your fixes'},
    {wrong: 'a c p', right: 'ACP', used: 0, source: 'You added it'},
  ], learned: [{wrong: 'retry budget', right: 'retry_budget', times: 2, status: 'offer'}], cap: 64, legacy_lines: 0},
  commands: [{say: 'scratch that', does: 'Removes what you just said'}],
  voice: {accuracy: {percent: 94, previous_percent: 91, trend: 'up', measured_at: 1762166400},
          history: [{at: 1762166400, errors_per_hundred: 9}, {at: 1762252800, errors_per_hundred: 6}],
          tune: {state: 'idle', last: {device: 'MacBook Pro Microphone', at: '03 Nov 2026', seconds: 45}},
          check: {state: 'idle'}, languages: {selected: ['en', 'es'],
          choices: [{code: 'en', name: 'English'}, {code: 'es', name: 'Español'}],
          note: "Your answer is saved, but it doesn't narrow detection yet.",
          unsupported: "Hindi and Hinglish speech isn't supported. English with an Indian accent is."}},
  chain: {state: 'idle', steps: []}, shortcuts: {dictate: 'ctrl+win'},
};
(async () => {
  let html = page.render(data, context);
  assert.match(html, /2 of 64 corrections/);
  assert.match(html, /<h1>Dictionary/);
  assert.match(html, /Voice commands/);
  assert.match(html, /From your fixes/);
  assert.match(html, /22 times/);
  assert.match(html, /Not yet/);
  assert.match(html, /retry_budget/);
  assert.match(html, /Skip/);
  assert.doesNotMatch(html, /role="dialog"/);
  page.actions['languages-change']({}, context);
  assert.equal(context.location.hash, '#/settings/languages');
  context.location.hash = '#/dictate';
  page.actions['correction-open']({}, context);
  assert.deepEqual(focused, ['dictate-fix-wrong']);
  html = page.render(data, context);
  assert.match(html, /role="dialog" aria-modal="true"/);
  assert.match(html, /Enter the spelling you saw and the one you want next time\./);
  await page.actions['correction-add']({}, context);
  assert.equal(calls[calls.length - 2][0], 'dictate/correction');
  assert.equal(JSON.stringify(calls[calls.length - 2][1]), JSON.stringify({wrong: 'Kubernetis', right: 'Kubernetes'}));
  assert.equal(context.notice.title, 'Correction added');
  assert.equal(context.notice.label, 'Undo');
  await context.notice.action();
  assert.equal(calls[calls.length - 2][0], 'voice/correction/remove');
  assert.equal(calls[calls.length - 2][1].expected_right, 'Kubernetes');
  page.actions['dictate-tab']({dataset: {value: 'say'}}, context);
  html = page.render(data, context);
  assert.match(html, /“scratch that”/);
  page.actions['dictate-tab']({dataset: {value: 'voice'}}, context);
  html = page.render(data, context);
  assert.match(html, /94% of your words right the first time/);
  assert.match(html, /Up from 91%/);
  assert.match(html, /MacBook Pro Microphone, this room/);
  assert.match(html, /English, Español/);
  assert.match(html, /Hindi and Hinglish/);
  assert.doesNotMatch(html, /doesn't narrow detection yet/);
  assert.match(html, /Tune again/);
  assert.match(html, /Change/);
  data.voice.check = {state: 'ready', sentence: 'Read this sentence.', index: 0, total: 5};
  html = page.render(data, context);
  assert.match(html, /Record sentence/);
  assert.match(html, /Read this sentence\./);
  assert.match(html, /check-cancel/);
  await page.actions['check-cancel']({}, context);
  assert.equal(calls[calls.length - 2][1].action, 'cancel');
  await page.actions['check-record']({}, context);
  assert.equal(calls[calls.length - 2][0], 'voice/check');
  assert.equal(JSON.stringify(calls[calls.length - 2][1]), JSON.stringify({action: 'record', page: 'dictate'}));
  data.voice.tune = {state: 'listening', enough: true, last: null};
  html = page.render(data, context);
  assert.match(html, /Finish tuning/);
  console.log('dictate module ok');
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "dictate.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout.strip().splitlines()[-1])
                         if result.stdout.startswith("{") else "dictate module ok",
                         "dictate module ok")
