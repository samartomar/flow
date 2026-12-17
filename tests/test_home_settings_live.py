"""Mac Ask Live settings across Home's bridge and the Speech dialog."""
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from flow import audio
from flow.profile import Profile
from test_home import Pumped


class LiveSettings(unittest.TestCase):
    def setUp(self):
        self.home = Pumped(self)
        self.live = self.home.session.ask_live = mock.Mock(enabled=False)
        self.models = SimpleNamespace(
            packs=mock.Mock(return_value=[dict(id="qwen", title="Qwen", description="Voice",
                                               bytes=1693603219, state="available", progress=0, error="")]),
            change=mock.Mock(),
        )
        self.enterContext(mock.patch.dict(sys.modules, {"flow.live_models": self.models}))
        self.enterContext(mock.patch.object(audio, "input_devices", return_value=[]))
        self.enterContext(mock.patch.object(sys, "platform", "darwin"))

    def post(self, **body):
        return self.home.call("POST", "/api/settings/ask-live", body)

    def test_hands_free_uses_dictation_phrase_on_both_platforms(self):
        for mac in (True, False):
            with mock.patch("flow.home.services.settings_speech_agent._has_live", return_value=mac):
                self.home.profile.send_enter_word = "go tango"
                code, data = self.post(hands_free_excerpts=False)
                self.assertEqual(code, 200)
                self.assertEqual(data["hands_free_enter"], "go tango")
                self.assertIs(data["hands_free_excerpts"], False)
                self.assertEqual(self.post(hands_free_excerpts="false")[0], 400)
        self.live.toggle.assert_not_called()

    def test_enabling_does_not_download_or_start_capture(self):
        code, data = self.home.call("GET", "/api/settings")
        self.assertEqual(code, 200)
        self.assertFalse(data["ask_live"]["enabled"])
        self.assertEqual(data["ask_live"]["packs"][0]["size"], "1.6 GB")
        code, data = self.post(enabled=True)
        self.assertEqual(code, 200)
        self.assertTrue(data["ask_live"]["enabled"])
        self.assertTrue(Profile(self.home.profile.path).ask_live_enabled)
        self.models.change.assert_not_called()
        self.live.toggle.assert_not_called()
        self.assertEqual(self.post(enabled=False)[0], 200)
        self.live.stop.assert_called_once()
        self.assertFalse(Profile(self.home.profile.path).ask_live_enabled)

    def test_unsaved_preference_is_rolled_back(self):
        with mock.patch.object(self.home.profile, "save", return_value=False):
            self.assertEqual(self.post(enabled=True)[0], 400)
        self.assertFalse(self.home.profile.ask_live_enabled)
        self.models.change.assert_not_called()

    def test_download_cancel_and_remove_are_explicit_actions(self):
        for action in ("download", "cancel", "remove"):
            self.assertEqual(self.post(action=action, pack="qwen")[0], 200)
            self.models.change.assert_called_with("qwen", action)
        self.live.stop.assert_called_once()
        self.assertFalse(self.home.profile.ask_live_enabled)
        self.models.change.side_effect = ValueError("Already downloading")
        self.assertEqual(self.post(action="download", pack="qwen")[0], 409)
        self.assertEqual(self.post(action="other", pack="qwen")[0], 400)
        self.assertEqual(self.post(enabled="yes")[0], 400)
        self.assertEqual(self.post(action="remove", pack="other")[0], 400)

    def test_unavailable_outside_mac_app(self):
        with mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(self.post(enabled=True)[0], 404)
        self.home.session.ask_live = None
        self.assertNotIn("ask_live", self.home.call("GET", "/api/settings")[1])
        self.assertEqual(self.post(enabled=True)[0], 404)
        self.models.packs.assert_not_called()


class SpeechDialog(unittest.TestCase):
    def test_live_opt_in_and_optional_model_actions(self):
        script = r"""
const assert = require("node:assert/strict"), fs = require("node:fs"), vm = require("node:vm");
const timers = [], calls = [];
const document = {head: {appendChild() {}}, querySelector: () => null, addEventListener() {}};
let page;
const window = {FlowPages: {register: (_, p) => {page = p;}}};
const sandbox = {window, document, console, clearTimeout() {}, setTimeout(fn) {timers.push(fn);}};
for (const file of process.argv.slice(1)) vm.runInNewContext(fs.readFileSync(file, "utf8"), sandbox);
const ctx = {api: (path, body) => calls.push([path, body]), run: fn => fn(), current: () => 'settings'};
const settings = window.FlowSettings;
assert.doesNotMatch(settings.render("speech", {}, ctx), /Ask Live/);
const data = {hands_free_enter:'go tango', ask_live: {enabled: false, packs: [
  {id: 'qwen', title: 'Qwen', size: '1.6 GB', description: 'Voice', state: 'available'},
  {id: 'small', title: 'Small', size: '2.8 GB', state: 'downloading', progress: 44},
  {id: 'problem', title: 'Test', state: 'error', error: '<offline>'},
  {id: 'ready', title: 'Installed voice', state: 'installed'},
]}};
const html = settings.render('speech', data, ctx);
assert.match(html, /go tango/);
assert.doesNotMatch(html, /Ask Flow/);
assert.match(html, /aria-label="Ask Live"/);
assert.match(html, /1.6 GB/);
assert.match(html, /44%/);
assert.match(html, /&lt;offline&gt;/);
for (const name of ['Download','Cancel','Retry','Remove']) assert.match(html, new RegExp('>'+name+'<'));
assert.equal(calls.length, 0);
settings.action('speech', 'ask-live-toggle', {getAttribute: () => "false"}, ctx);
settings.action('speech', 'ask-live-model', {dataset: {pack:'qwen', action:'download'}}, ctx);
settings.action('speech', 'ask-live-model', {dataset: {pack:'ready', action:'remove', title:'Installed voice'}}, ctx);
assert.equal(calls.length, 2);
page.actions['settings-modal-confirm'](null, {redraw() {}});
timers[0]();
assert.equal(JSON.stringify(calls), JSON.stringify([
  ['settings/ask-live', {enabled: true}],
  ['settings/ask-live', {pack:'qwen',action:'download'}],
  ['settings/ask-live', {pack:'ready',action:'remove'}],
  ['settings', undefined],
]));
"""
        static = Path(__file__).resolve().parents[1] / "flow/home/static"
        result = subprocess.run(["node", "-e", script, static / "settings.js", static / "settings_speech_agent.js"],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
