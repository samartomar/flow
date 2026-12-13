import importlib.util
import json
import subprocess
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class TestFirstRunSurface(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is not installed")
    def test_start_route_serves_and_renders_the_registered_surface(self):
        from playwright.sync_api import sync_playwright

        from flow.home import demo
        from scripts.home_reel import _channel

        home, session = demo.build()
        try:
            session.asr = demo.FakeParakeet("gpu")
            home.gpu_auto = "use"
            home.hotkeys.chord = demo.FakeChord("ctrl+cmd")
            home.hotkeys.ask_chord = demo.FakeChord("ctrl+opt+cmd")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=_channel(), headless=True)
                try:
                    page = browser.new_page()
                    responses = {}
                    page.on("response", lambda response: responses.update(
                        {response.url.rsplit("/", 1)[-1]: response.status})
                        if response.url.endswith(("/start.js", "/start.css")) else None)
                    page.goto(home.url("start"), wait_until="load")
                    page.wait_for_selector(".fr-body")
                    self.assertEqual(responses, {"start.js": 200, "start.css": 200})
                    self.assertEqual(page.locator(".frtop").count(), 1)
                    self.assertEqual(page.locator(".fr-head").count(), 0)
                finally:
                    browser.close()
        finally:
            home.close()

    def test_all_sixteen_drawn_states_render_through_the_start_page(self):
        states = [
            "1-welcome", "2-permissions-asking", "3-permissions-not-in-list",
            "4-permissions-done", "5-keys-waiting", "6-keys-lit", "7-mic-heard",
            "8-mic-busy", "9-mic-silent", "10-languages", "10b-style",
            "11-practice-empty", "12-practice-landed", "13-practice-refined",
            "14-history", "15-done",
        ]
        script = r"""
const fs = require('fs'), vm = require('vm');
let page, redraws = 0;
const document = {addEventListener() {}, querySelector() { return null; }};
const window = {FlowPages: {register(name, value) { if (name === 'start') page = value; }}};
const sandbox = {window, document, navigator: {platform: 'MacIntel'}, console,
  setTimeout, clearTimeout, CSS: {escape: String}};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const context = {esc, icon: (name) => `<i>${name}</i>`, C: {}, HERE: 'this Mac',
  redraw() { redraws += 1; }, toast() {}, location: {hash: ''}};
const data = {
  first_run: {current: 'welcome', last: null}, keys: {dictate: 'ctrl+cmd'},
  mac_access: null, mic: {current: 'MacBook Pro Microphone', chosen: '', devices: [],
    listen: {state: 'idle', heard: false, error: '', level_db: -90}},
  languages: {selected: ['en'], choices: Array.from({length: 25}, (_, i) => ({code: i === 0 ? 'en' : i === 1 ? 'es' : `l${i}`, name: i === 0 ? 'English' : i === 1 ? 'Español' : `Language ${i}`})),
    note: 'Your answer is saved, but it doesn’t narrow detection yet.', unsupported: 'Hindi and Hinglish speech isn’t supported. English with an Indian accent is.'},
  writing: {sample: 'sample', styles: [{key: 'prompt', label: 'Prompt', result: 'result'}]},
  target_app: 'Terminal', practice: {state: 'idle', fixed: '', error: ''},
  history: {choice: null, days: 30}, model: {partial: {name: 'base', installed: true},
    final: {name: 'large', installed: true}, single: false, ready: true}, send: {word: 'boom'}, lite: false,
};
const states = JSON.parse(process.argv[2]), output = {};
for (const state of states) {
  window.flowFirstRunCapture(state);
  output[state] = page.render(data, context);
}
console.log(JSON.stringify(output));
"""
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "start.js"), json.dumps(states)],
            check=False, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        views = json.loads(result.stdout)
        self.assertEqual(set(views), set(states))
        self.assertIn("Talk, and Flow writes it", views["1-welcome"])
        self.assertIn("Open Input Monitoring", views["2-permissions-asking"])
        self.assertIn("Flow isn’t in the list?", views["3-permissions-not-in-list"])
        self.assertIn("Open Accessibility", views["3-permissions-not-in-list"])
        self.assertIn("Continue", views["4-permissions-done"])
        self.assertNotIn('data-act="fr-next"', views["5-keys-waiting"])
        self.assertIn('data-act="fr-next"', views["6-keys-lit"])
        self.assertIn("Flow can hear you.", views["7-mic-heard"])
        self.assertIn("AirPods are busy.", views["8-mic-busy"])
        self.assertIn("Nothing heard from this mic.", views["9-mic-silent"])
        self.assertIn("Show all 25", views["10-languages"])
        self.assertIn("doesn’t narrow detection yet", views["10-languages"])
        self.assertIn("Use Prompt in Terminal", views["10b-style"])
        self.assertIn("Skip practice", views["11-practice-empty"])
        self.assertIn("It landed.", views["12-practice-landed"])
        self.assertIn("Rewritten as a prompt", views["13-practice-refined"])
        self.assertIn("Keep 30 days", views["14-history"])
        self.assertIn("Start using Flow", views["15-done"])
        self.assertIn("Your speech model", views["15-done"])

    def test_live_mic_failures_offer_the_drawn_recovery_action(self):
        script = r"""
const fs = require('fs'), vm = require('vm');
let page;
const window = {FlowPages: {register(_name, value) { page = value; }}};
const document = {addEventListener() {}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document,
  navigator: {platform: 'MacIntel'}, setTimeout, clearTimeout});
const context = {esc: String, icon: () => '', C: {}, HERE: 'this Mac', redraw() {}, toast() {}};
const data = {first_run: {current: 'mic', last: null}, keys: {},
  mic: {current: 'AirPods Pro', chosen: 'AirPods Pro', devices: [{name: 'AirPods Pro'}],
    listen: {state: 'failed', heard: false, error: 'busy in another app', level_db: -90}},
  languages: {}, writing: {}, practice: {}, history: {}, model: {}};
const output = [];
output.push(page.render(data, context));
data.first_run.last = {step: 'mic', outcome: 'failed', failure: 'mic_silent'};
data.mic.listen.error = '';
output.push(page.render(data, context));
data.first_run.last = {step: 'mic', outcome: 'failed', failure: 'mic_gone'};
data.mic.current = '';
data.mic.devices = [];
output.push(page.render(data, context));
console.log(JSON.stringify(output));
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "start.js")],
                                check=False, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        busy, silent, none = json.loads(result.stdout)
        self.assertIn("Continue with the built-in mic", busy)
        self.assertIn('data-act="fr-listen"', silent)
        self.assertIn("Try again", silent)
        self.assertIn('data-act="fr-listen"', none)
        self.assertIn("Try again", none)
        self.assertIn("No microphone found", none)

    def test_surface_is_a_real_route_module_with_scoped_responsive_styles(self):
        source = (STATIC / "start.js").read_text(encoding="utf-8")
        styles = (STATIC / "start.css").read_text(encoding="utf-8")
        self.assertIn('FlowPages.register("start"', source)
        self.assertIn('load: "start"', source)
        self.assertIn("window.flowFirstRunCapture", source)
        self.assertIn("@media", styles)
        self.assertIn("prefers-reduced-motion", styles)
        self.assertNotIn("app.js", source)


if __name__ == "__main__":
    unittest.main()
