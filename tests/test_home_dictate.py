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
        self.assertNotIn("cap", page["corrections"])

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

    def test_correction_65_survives_restart_and_applies_in_dictate(self):
        from test_session import FakeMic
        from flow.lexicon import Lexicon
        from flow.parakeet import ParakeetTranscriber
        from flow.session import Session

        h = Pumped(self)
        path = h.folder / "lexicon.txt"
        original = "Grafana\n" + "".join(f"wrong{i} -> right{i}\n" for i in range(64))
        path.write_text(original, encoding="utf-8")
        status, page = h.call("POST", "/api/dictate/correction",
                              {"wrong": "cube cuttle", "right": "kubectl"})
        self.assertEqual(status, 200)
        self.assertEqual(len(page["corrections"]["pairs"]), 65)
        self.assertEqual(path.read_text(encoding="utf-8"), original + "cube cuttle -> kubectl\n")

        asr = ParakeetTranscriber(lexicon=Lexicon(path))
        mic = FakeMic()
        mic.utterance()
        with mock.patch.object(asr, "load"), mock.patch.object(
                asr, "_recognise", return_value=("Run wrong0 and cube cuttle.", None, None)):
            session = Session(asr=asr, mic=mic)
            try:
                session.start()
                session.wait_idle(timeout=5)
                self.assertEqual(session.draft.text, "Run right0 and kubectl.")
            finally:
                session.close()

    def test_drawn_command_grammar_and_active_language(self):
        h = Pumped(self)
        page = h.call("GET", "/api/dictate")[1]
        self.assertEqual(page["commands"], [
            {"say": "scratch that", "does": "Removes what you just said"},
            {"say": "change Tuesday to Thursday", "does": "Fixes a word in what landed"},
            {"say": "polish that", "does": "Refines what just landed"},
            {"say": "make it shorter", "does": "Refines it shorter"},
            {"say": "new line · new paragraph", "does": "Breaks the line"},
            {"say": "boom", "does": "Sends a held draft"},
            {"say": "go boom", "does": "Sends and presses Enter"},
            {"say": "done", "does": "Ends one piece of writing"},
        ])
        for phrase, kind in (("scratch that", "undo"),
                             ("change Tuesday to Thursday", "local"),
                             ("polish that", "semantic"), ("make it shorter", "semantic"),
                             ("new line", "local"), ("new paragraph", "local"),
                             ("boom", "send_trigger"), ("go boom", "send_trigger")):
            with self.subTest(phrase=phrase):
                self.assertEqual(edits.plan(phrase, "Meeting on Tuesday").kind, kind)
        self.assertEqual(page["voice"]["language"], h.call("GET", "/api/settings")[1]["speech_model"]["label"])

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
  ], learned: [{wrong: 'retry budget', right: 'retry_budget', times: 2, status: 'offer'}]},
  commands: [{say: 'scratch that', does: 'Removes what you just said'}],
  voice: {accuracy: {percent: 94, previous_percent: 91, trend: 'up', measured_at: 1762166400},
          history: [{at: 1762166400, errors_per_hundred: 9}, {at: 1762252800, errors_per_hundred: 6}],
          tune: {state: 'idle', last: {device: 'MacBook Pro Microphone', at: '03 Nov 2026', seconds: 45}},
          check: {state: 'idle'}, language: 'English only'},
  chain: {state: 'idle', steps: []}, shortcuts: {dictate: 'ctrl+win'},
};
(async () => {
  let html = page.render(data, context);
  assert.match(html, /2 corrections/);
  assert.doesNotMatch(html, /Vocabulary|Add word|Whisper/);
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
  assert.match(html, /English only/);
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
  data.voice.tune = {state: 'listening', enough: true, elapsed: 18, seconds: 45, passage: 'The quick brown fox reads clearly.', last: null};
  html = page.render(data, context);
  assert.match(html, /Finish tuning/);
  assert.match(html, /The quick brown fox reads clearly\./);
  assert.match(html, /18 s of 45 s/);
  assert.match(html, /data-w="40"/);
  assert.match(html, /data-meter="14"/);
  assert.match(html, /data-act="tune-cancel"/);
  await page.actions['tune-cancel']({}, context);
  assert.equal(calls[calls.length - 2][0], 'voice/tune');
  assert.equal(JSON.stringify(calls[calls.length - 2][1]), JSON.stringify({action: 'cancel', page: 'dictate'}));
  data.voice.tune = {state: 'failed', error: 'Not enough quiet pauses.'};
  html = page.render(data, context);
  assert.match(html, /Not enough quiet pauses\./);
  data.voice.tune = {state: 'done', result: {floor_db: -58, speech_db: -26, gap_db: 32}};
  html = page.render(data, context);
  assert.match(html, /Saved\. Flow is now tuned/);
  assert.match(html, /-58 dB/);
  assert.match(html, /-26 dB/);
  assert.match(html, /32 dB/);
  data.voice.check = {state: 'recording', sentence: 'Speak this clearly.', index: 1, total: 5, scores: []};
  html = page.render(data, context);
  assert.match(html, /Speak this clearly\./);
  assert.match(html, /Stop recording/);
  assert.match(html, /data-meter="14"/);
  assert.match(html, /data-act="check-cancel"/);
  data.voice.check = {
    state: 'done', per_hundred: 4, offers: ['Kubernetes'],
    scores: [{steps: [{op: 'sub', said: 'Kubernetes', heard: 'Kubernetis'}]}],
  };
  html = page.render(data, context);
  assert.match(html, /96% right/);
  assert.match(html, /<del>Kubernetes<\/del> <ins>Kubernetis<\/ins>/);
  assert.match(html, /data-act="offer-correction" data-term="Kubernetes"/);
  page.actions['offer-correction']({dataset: {term: 'Kubernetes'}}, context);
  assert.equal(fields['dictate-fix-right'].value, 'Kubernetes');
  console.log('dictate module ok');
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "dictate.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout.strip().splitlines()[-1])
                         if result.stdout.startswith("{") else "dictate module ok",
                         "dictate module ok")

    def test_tabpanel_arrow_navigation_search_preservation_and_modal_inert(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let page;
const listeners = {};
const sidebar = {inert: false}, header = {inert: false};
const rows = [{dataset: {row: '0'}, hidden: false}, {dataset: {row: '1'}, hidden: false}];
const noEntries = {hidden: true};
const focusedTabs = [];
const tabBtn = (val) => ({dataset: {value: val}, focus: () => focusedTabs.push(val)});
const document = {
  getElementById: (id) => id === 'sidebar' ? sidebar : id === 'app-header' ? header : id === 'no-entries' ? noEntries : null,
  querySelector: (sel) => {
    const m = sel.match(/data-value="([^"]+)"/);
    return m ? tabBtn(m[1]) : null;
  },
  querySelectorAll: (sel) => sel === '.dictionary-entry' ? rows : [],
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
};
const window = {FlowPages: {register: (_name, value) => { page = value; }}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document});
const state = {};
const context = {
  esc: (v) => String(v ?? ''), icon: () => '', C: {}, HERE: 'this Mac', state,
  redraw: () => page.render(data, context), current: () => 'dictate', toast: () => {}, run: async (fn) => await fn(), api: async () => ({}),
};
const data = {
  corrections: {pairs: [], learned: []},
  snippets: [{phrase: 'sign off', text: 'Best'}, {phrase: 'greeting', text: 'Hello'}],
  commands: [], voice: {accuracy: {}, tune: {state: 'idle'}, check: {state: 'idle'}, language: 'English'},
  shortcuts: {},
};
let html = page.render(data, context);
assert.match(html, /role="tabpanel"/);
assert.match(html, /aria-labelledby="dictate-tab-corrections"/);
// ArrowRight switches tab from corrections to snippets
listeners.keydown[0]({key: 'ArrowRight', target: {closest: () => ({dataset: {value: 'corrections'}})}, preventDefault() {}});
assert.equal(state.dictate.tab, 'snippets');
assert.deepEqual(focusedTabs, ['snippets']);
// #entry-search filter survives redraw
listeners.input[0]({target: {id: 'entry-search', value: 'sign'}});
assert.equal(rows[0].hidden, false);
assert.equal(rows[1].hidden, true);
html = page.render(data, context);
assert.match(html, /value="sign"/);
assert.match(html, /data-row="1" hidden/);
// Opening modal marks chrome inert and unmount clears it
state.dictate.adding = true;
page.render(data, context);
assert.equal(sidebar.inert, true);
assert.equal(header.inert, true);
page.unmount();
assert.equal(sidebar.inert, false);
assert.equal(header.inert, false);
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "dictate.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
