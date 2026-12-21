import subprocess
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_home import Pumped

from flow import audio
from flow.home import models as models_mod
from flow.home.models import BY_VARIANT, Download


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class TestSpeechSettings(unittest.TestCase):
    def test_installed_local_build_has_privacy_and_open_dictate(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const document = {head: {appendChild() {}}, querySelector: () => null, addEventListener() {}};
const window = {FlowPages: {register() {}}};
const sandbox = {window, document, console, setTimeout, clearTimeout};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const context = {esc: (value) => String(value), icon: () => '', C: {}, HERE: 'this Mac'};
const html = window.FlowSettings.render('speech', {speech_model: {
  active: 'int8', engine: 'parakeet', state: 'ready', size_text: '640 MB', choices: [], show_selector: false,
}}, context);
assert.match(html, /On this Mac\. Your voice never leaves it\./);
assert.match(html, /Parakeet/);
assert.match(html, /Voice &amp; languages/);
assert.equal((html.match(/settings-speech-build/g) || []).length, 1);
assert.doesNotMatch(html, /<select/);
"""
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "settings.js"), str(STATIC / "settings_speech_agent.js")],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_downloading_build_shows_bytes_progress_and_working_controls(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const document = {head: {appendChild() {}}, querySelector: () => null, addEventListener() {}};
const window = {FlowPages: {register() {}}};
const sandbox = {window, document, console, setTimeout, clearTimeout};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const calls = [];
const context = {
  esc: (value) => String(value), icon: () => '', C: {},
  api: async (path, body) => { calls.push([path, body]); return {}; },
  run: async (fn) => await fn(), location: {hash: '#/settings'}, toast() {}, redraw() {},
};
const data = {speech_model: {
  active: 'fp32', requested: 'int8', state: 'downloading', choices: ['int8', 'fp32'], show_selector: true,
  dictation_available: true,
  download: {build: 'int8', done: 419430400, total: 671088640,
    done_text: '400 MB', total_text: '640 MB'},
}};
const html = window.FlowSettings.render('speech', data, context);
assert.match(html, /Downloading, 400 MB of 640 MB\. You can dictate meanwhile\./);
assert.match(html, /<progress[^>]*value="419430400"[^>]*max="671088640"/);
assert.match(html, />Pause</);
assert.match(html, />Cancel</);
assert.equal((html.match(/settings-speech-build/g) || []).length, 1);
(async () => {
  window.FlowSettings.action('speech', 'speech-download',
    {dataset: {action: 'pause', build: 'int8'}}, context);
  await new Promise((resolve) => setTimeout(resolve, 1));
  assert.equal(JSON.stringify(calls), JSON.stringify([['settings/build', {action: 'pause', build: 'int8'}]]));
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "settings.js"), str(STATIC / "settings_speech_agent.js")],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_download_poll_never_refreshes_another_route(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const timers = [];
const document = {head: {appendChild() {}}, querySelector: () => null, addEventListener() {}};
const window = {FlowPages: {register() {}}};
const sandbox = {window, document, console,
  setTimeout: (fn) => { timers.push(fn); return timers.length; }, clearTimeout() {}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const calls = [];
const context = {
  esc: (value) => String(value), icon: () => '', C: {}, current: () => 'home',
  api: async (path) => { calls.push(path); return {}; },
  run: async (fn) => await fn(),
};
const data = {speech_model: {state: 'downloading', download: {done: 1, total: 2}}};
window.FlowSettings.render('speech', data, context);
assert.equal(timers.length, 1);
timers[0]();
assert.deepEqual(calls, []);
context.current = () => 'settings';
window.FlowSettings.render('speech', data, context);
timers[1]();
setTimeout(() => {
  try { assert.deepEqual(calls, ['settings']); }
  catch (error) { console.error(error); process.exit(1); }
}, 1);
"""
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "settings.js"), str(STATIC / "settings_speech_agent.js")],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class TestAgentProjectSettings(unittest.TestCase):
    def test_agent_read_aloud_projects_and_folder_actions_use_real_apis(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const listeners = {};
const rows = ['billing', 'export-service', 'notes-site', 'No project'].map((name) => ({
  dataset: {projectName: name.toLowerCase()}, hidden: false,
}));
const empty = {hidden: true};
const document = {
  head: {appendChild() {}},
  querySelector: (selector) => selector === '[data-project-empty]' ? empty : null,
  querySelectorAll: (selector) => selector === '[data-project-name]' ? rows : [],
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
};
let page;
const window = {FlowPages: {register: (_name, value) => { page = value; }}};
const sandbox = {window, document, console, setTimeout, clearTimeout};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const calls = [];
const context = {
  esc: (value) => String(value), icon: () => '', C: {}, location: {hash: '#/settings'},
  api: async (path, body) => { calls.push(body === undefined ? [path] : [path, body]); return {}; },
  run: async (fn) => await fn(), show() {}, toast() {}, redraw() {},
};
const data = {
  agent: {current: 'claude', label: 'Claude Code', choices: ['auto', 'claude', 'codex', 'kiro-cli', 'agy']},
  ask: {read_answers: false, speaks: true},
  projects: {current: '/work/billing', recent: ['/work/billing', '/work/export-service', '/work/notes-site'], trusted: ['/work/billing']},
};
let html = window.FlowSettings.render('agent', data, context);
const desktop = {enabled:true, release:"0.4.0", managed:true, models:[]};
const renderDesktop = () => window.FlowSettings.render('agent', {...data, desktop}, {...context, MAC:true});
assert.doesNotMatch(window.FlowSettings.render("agent", {...data, desktop}, context), /DeskDive/);
assert.match(renderDesktop(), /Install DeskDive 0.4.0/);
desktop.version="0.4.0";
desktop.found=true;
desktop.latest="0.4.2";
desktop.release="0.4.1";
desktop.supported=["0.4.1","0.4.0","0.3.0"];
assert.match(renderDesktop(), /data-version="0.3.0"/);
assert.doesNotMatch(renderDesktop(), /Install DeskDive 0.4.2/);
desktop.latest=desktop.release;
assert.match(renderDesktop(), /Install DeskDive 0.4.1/);
desktop.patched=true;
assert.doesNotMatch(renderDesktop(), /Install DeskDive/);
assert.match(renderDesktop(), /custom DeskDive build/);
assert.doesNotMatch(renderDesktop(), /Other supported versions/);
desktop.patched=false;
desktop.version=desktop.release;
assert.doesNotMatch(renderDesktop(), /data-command="install-splash"/);
desktop.missing=true;
assert.match(renderDesktop(), /Install Homebrew/);
assert.doesNotMatch(renderDesktop(), /data-command="(?:install|start)-splash"/);
desktop.brew=true;
assert.match(renderDesktop(), /data-command="install-splash"/);
assert.doesNotMatch(renderDesktop(), /data-command="start-splash"/);
desktop.splash=true;
assert.match(renderDesktop(), /data-command="start-splash"/);
assert.doesNotMatch(renderDesktop(), /data-command="install-splash"/);
desktop.missing=false;
desktop.models=["<model>"];
assert.match(renderDesktop(), /Find Splash models/);
assert.match(renderDesktop(), /&lt;model&gt;/);
assert.match(renderDesktop(), /Test and use model/);
desktop.enabled=false;
assert.doesNotMatch(renderDesktop(), /Find Splash models/);
assert.match(html, /Default · Automatic/);
assert.match(html, /Read answers aloud/);
assert.match(html, /role="switch" aria-checked="false"/);
assert.match(html, /Add a folder/);
assert.equal((html.match(/settings-project-row/g) || []).length, 4);
const longPath = '/Users/tester/dev/products/flow-visual-fix-notes/settings-zoom/B10-B11/B10/profile/billing';
const compactHtml = window.FlowSettings.render('agent', {...data,
  projects: {current: longPath, recent: [longPath]}}, context);
assert.match(compactHtml, /settings-project-path-compact/);
assert.match(compactHtml, /…\/B10\/profile\/billing/);
assert.match(compactHtml, /title="\/Users\/tester\/dev\/products\/flow-visual-fix-notes/);
page.actions['settings-section']({dataset: {value: 'agent'}}, context);
page.render(data, context);
window.FlowSettings.action('agent', 'agent-pin', {dataset:{name:'codex'}}, context);
html = window.FlowSettings.render('agent', data, context);
for (const label of ['Automatic', 'Claude Code', 'Codex', 'Kiro CLI', 'Antigravity']) assert.match(html, new RegExp(label));
window.FlowSettings.action('agent', 'read-answers', {getAttribute: () => 'false'}, context);
window.FlowSettings.action('agent', 'project-select', {dataset: {path: '/work/export-service'}, getAttribute: () => 'false'}, context);
assert.match(html, /Trusted · hooks &amp; tools allowed/);
assert.match(html, /Trust hooks &amp; tools/);
window.FlowSettings.action('agent', 'project-trust', {dataset: {path: '/work/export-service', trusted: 'false'}}, context);
window.FlowSettings.action('agent', 'project-add', {}, context);
const search = {value: 'bil', matches: (selector) => selector === '[data-project-search]'};
listeners.input[0]({target: search});
assert.equal(rows[0].hidden, false);
assert.equal(rows[1].hidden, true);
assert.equal(rows[2].hidden, true);
assert.equal(rows[3].hidden, true);
assert.equal(empty.hidden, true);
setTimeout(() => {
  try {
    assert.equal(JSON.stringify(calls), JSON.stringify([
      ['agents/preferences', {cli: 'codex'}],
      ['settings/read_answers', {on: true}],
      ['settings/workspace', {path: '/work/export-service'}],
      ['settings/workspace', {trust: '/work/export-service', trusted: true}],
      ['settings/workspace/add', {}], ['settings'], ['agents/catalog', {}],
    ]));
  } catch (error) { console.error(error); process.exit(1); }
}, 20);
"""
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "settings.js"), str(STATIC / "settings_speech_agent.js")],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class TestSpeechModelApi(unittest.TestCase):
    def test_cached_switch_can_outlast_a_normal_frame_request(self):
        import time
        from flow import parakeet
        from flow.home.bridge import CALL_TIMEOUT_SEC

        h = Pumped(self)
        h.home.build_choices = ("v2-int8", "int8")
        # A native model load can keep the session from pumping for several
        # seconds on Windows. One POST should suffice, even across this gap.
        h.session.post(lambda: time.sleep(CALL_TIMEOUT_SEC + 0.25))
        with mock.patch.object(parakeet, "model_present", return_value=True), \
                mock.patch.object(parakeet, "missing_runtime", return_value=""), \
                mock.patch.object(audio, "input_devices", return_value=[]):
            status, page = h.call("POST", "/api/settings/build", {"build": "v2-int8"})
        self.assertEqual(status, 200, page)
        self.assertEqual(page["speech_model"]["active"], "v2-int8")

    def test_switch_waits_for_speech_and_restores_the_cached_model_offline(self):
        from concurrent.futures import ThreadPoolExecutor
        import numpy as np
        from test_engine_switch import FakeEngine, FakeMic, pump, reloaded
        from flow import parakeet
        from flow.home import Home
        from flow.session import Session

        h = Pumped(self)
        h.profile.speech_build = "v2-int8"
        h.profile.save()

        class SpeechEngine(FakeEngine):
            def text(self, audio, **kwargs):
                super().text(audio, **kwargs)  # Reject a decode on an unloaded engine.
                return "Buenos días." if self.variant == "int8" else "Good morning."

        english = SpeechEngine("parakeet", variant="v2-int8")
        english.load()
        session = Session(asr=english, mic=FakeMic(), profile=h.profile)
        self.addCleanup(session.close)
        session.engine_factory = lambda engine, variant: SpeechEngine(engine, variant=variant)
        home = session.home = Home(session, profile=h.profile)
        self.addCleanup(home.close)
        home.build_choices = ("v2-int8", "int8")

        def settings(**body):
            method, path = ("POST", "/api/settings/build") if body else ("GET", "/api/settings")
            result = pool.submit(home.api.handle, method, path, body)
            self.assertTrue(pump(session, result.done))
            status, page = result.result()
            self.assertEqual(status, 200, page)
            return page["speech_model"]

        with ThreadPoolExecutor() as pool, \
                mock.patch.object(parakeet, "model_present", return_value=True), \
                mock.patch.object(parakeet, "missing_runtime", return_value=""), \
                mock.patch.object(parakeet, "fetch", side_effect=AssertionError("offline")), \
                mock.patch.object(audio, "input_devices", return_value=[]):
            with mock.patch.object(session, "engine_factory", None):
                card = settings(build="int8")
                self.assertEqual((card["active"], card["state"]), ("v2-int8", "failed"))
                self.assertIn("cannot switch", card["reason"])
                self.assertEqual(reloaded(h.profile.path).speech_build, "v2-int8")
                settings(action="cancel")
            with mock.patch.object(FakeEngine, "load", side_effect=RuntimeError("invalid weights")):
                settings(build="int8")
                card = settings()
                self.assertEqual((card["active"], card["state"]), ("v2-int8", "failed"))
                self.assertIn("invalid weights", card["reason"])
                self.assertEqual(reloaded(h.profile.path).speech_build, "v2-int8")
                settings(action="cancel")
            session._holding = True
            card = settings(build="int8")
            self.assertEqual((card["active"], card["state"]), ("v2-int8", "waiting"))
            self.assertEqual(reloaded(h.profile.path).speech_build, "v2-int8")
            self.assertEqual(settings(action="cancel")["state"], "ready")
            session._holding = False
            self.assertEqual(settings()["active"], "v2-int8")
            cached = {"v2-int8"}

            def download(key, **kwargs):
                if not online:
                    raise parakeet.NotAvailable("offline")
                cached.add(key)

            with mock.patch.object(parakeet, "model_present", side_effect=lambda key: key in cached), \
                    mock.patch.object(parakeet, "fetch", side_effect=download):
                online = False
                settings(build="int8")
                card = settings()
                self.assertEqual((card["active"], card["state"]), ("v2-int8", "failed"))
                self.assertIn("offline", card["reason"])
                self.assertEqual(reloaded(h.profile.path).speech_build, "v2-int8")
                online = True
                settings(build="int8")
                self.assertTrue(pump(session, lambda: session.engine_variant == "int8"))

            for key, expected in (("v2-int8", "Good morning."), ("int8", "Buenos días."),
                                  ("v2-int8", "Good morning.")):
                settings(build=key)
                self.assertTrue(pump(session, lambda: session.engine_variant == key))
                self.assertEqual(settings()["active"], key)
                self.assertEqual(reloaded(h.profile.path).speech_build, key)
                session.worker.submit_final(np.zeros(1600, dtype=np.float32))
                self.assertTrue(pump(session, lambda: bool(session.draft.text)))
                self.assertEqual(session.send(dictate=True), expected)

    def test_download_bytes_pause_and_resume_cross_the_public_settings_api(self):
        h = Pumped(self)
        h.home.build_choices = ("int8", "fp32")
        h.home.requested_build = "int8"
        h.session.asr = SimpleNamespace(engine="parakeet", variant="int8", loaded=True,
                                       loading=False, names=())
        name = BY_VARIANT["int8"].name
        h.home.models.downloads._jobs[name] = Download(
            name, done=400 * 1024 * 1024, total=640 * 1024 * 1024,
            cancel=threading.Event(),
        )
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, page = h.call("GET", "/api/settings")
            self.assertEqual(status, 200)
            card = page["speech_model"]
            self.assertEqual(card["state"], "downloading")
            self.assertEqual(card["download"]["done"], 400 * 1024 * 1024)
            self.assertEqual(card["download"]["total"], 640 * 1024 * 1024)
            self.assertTrue(card["dictation_available"])
            self.assertEqual(card["choices"], ["int8", "fp32"])
            status, page = h.call("POST", "/api/settings/build", {"action": "pause"})
            self.assertEqual(status, 200)
            self.assertEqual(page["speech_model"]["state"], "paused")
            with mock.patch.object(models_mod.threading, "Thread") as thread:
                status, page = h.call("POST", "/api/settings/build", {"action": "resume"})
                thread.return_value.start.assert_called_once_with()
            self.assertEqual(status, 200)
            self.assertEqual(page["speech_model"]["state"], "downloading")
            self.assertEqual(page["speech_model"]["download"]["done"], 400 * 1024 * 1024)

    def test_requested_build_is_selected_while_previous_model_is_active(self):
        h = Pumped(self)
        h.home.build_choices = ("int8", "fp32")
        h.home.requested_build = "fp32"
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(page["speech_model"]["requested"], "fp32")

    def test_selector_requires_two_distinct_validated_builds(self):
        h = Pumped(self)
        h.home.build_choices = ("int8", "not-a-build", "int8")
        with mock.patch.object(audio, "input_devices", return_value=[]):
            status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(page["speech_model"]["choices"], [])
        self.assertFalse(page["speech_model"]["show_selector"])

    def test_workspace_trust_api_and_forget_workspace(self):
        import os
        import tempfile
        from flow import portable

        h = Pumped(self)
        with tempfile.TemporaryDirectory() as ws:
            real_ws = os.path.realpath(ws)
            h.profile.note_workspace(ws)
            h.profile.save()
            status, page = h.call("POST", "/api/settings/workspace", {"trust": ws, "trusted": True})
            self.assertEqual(status, 200)
            self.assertIn(real_ws, page["projects"]["trusted"])
            self.assertIn(real_ws, page["workspaces"]["trusted"])

            exported = portable.export(h.profile, h.home.lexicon_path, ["preferences"])
            self.assertNotIn("trusted_workspaces", exported["preferences"])

            status, page = h.call("POST", "/api/settings/workspace/forget", {"path": ws})
            self.assertEqual(status, 200)
            self.assertEqual(page["projects"]["trusted"], [])
            self.assertEqual(h.profile.trusted_workspaces, [])


if __name__ == "__main__":
    unittest.main()
