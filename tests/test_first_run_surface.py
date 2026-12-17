import importlib.util
import json
import subprocess
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class TestFirstRunSurface(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is not installed")
    def test_enlarged_first_run_step_visibility_and_keyboard_focus(self):
        from playwright.sync_api import sync_playwright

        from flow.home import demo
        from scripts.home_reel import _channel

        home, _session = demo.build()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=_channel(), headless=True)
                try:
                    page = browser.new_page(viewport={"width": 1440, "height": 900})
                    page.add_init_script("localStorage.setItem('flow-text-size', '200')")
                    page.goto(home.url("start"))
                    page.wait_for_selector(".fr-body")
                    self.assertEqual(page.locator("html").get_attribute("data-flow-text-size"), "200")
                    page.evaluate("window.flowFirstRunCapture('14-history')")
                    self.assertTrue(page.locator(".frtop .brand svg").is_visible())
                    with self.subTest("progress labels are never cut off"):
                        step = page.locator('.steps [aria-current="step"]')
                        self.assertEqual(step.inner_text(), "History")
                        self.assertTrue(step.evaluate("""el => {
                            const nav = el.parentElement.getBoundingClientRect();
                            return el.offsetWidth > 0 && [...el.parentElement.children].every(item => {
                                if (!item.offsetWidth) return true;
                                const box = item.getBoundingClientRect();
                                return box.left >= nav.left && box.right <= nav.right;
                            });
                        }"""))
                finally:
                    browser.close()
        finally:
            home.close()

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
                    primary = page.locator(".frfoot .btn-primary")
                    self.assertEqual(primary.evaluate("el => getComputedStyle(el).backgroundColor"),
                                     "rgb(36, 33, 28)")
                    page.evaluate("window.flowFirstRunCapture('5-keys-waiting')")
                    self.assertLess(page.locator("[data-act='fr-other-keys']").evaluate(
                        "el => el.getBoundingClientRect().width"), 200)
                    page.evaluate("window.flowFirstRunCapture('14-history')")
                    self.assertEqual(page.locator(".choice").evaluate(
                        "el => getComputedStyle(el).borderTopWidth"), "0px")
                    self.assertEqual(page.locator(".choice .c[aria-pressed='true']").count(), 0)
                    self.assertEqual(page.locator(".choice .c[aria-pressed='false']").count(), 2)
                    self.assertEqual(page.locator(".frfoot .btn-primary").count(), 0)
                    page.locator("[data-act='fr-history'][data-value='off']").click()
                    self.assertEqual(page.locator(".frfoot .btn-primary").inner_text(), "Don’t keep")
                    page.evaluate("window.flowFirstRunCapture('7-mic-heard')")
                    self.assertEqual(page.locator(".bigmeter .meter i").evaluate_all(
                        "els => els.slice(0, 2).map(el => getComputedStyle(el).height)"),
                        ["8px", "14px"])
                    session.asr = demo.FakeTranscriber()
                    page.evaluate("window.flowFirstRunCapture('11-practice-empty')")
                    page.locator("#fr-practice").click()
                    page.get_by_text("It landed.", exact=False).wait_for(timeout=10000)
                finally:
                    browser.close()
        finally:
            home.close()

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is not installed")
    def test_drawn_geometry_matches_reference(self):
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
                    production = browser.new_page(viewport={"width": 1440, "height": 900})
                    reference = browser.new_page(viewport={"width": 1440, "height": 900})
                    # The reference captures Mac-specific permission prompts and keycaps.
                    production.add_init_script("Object.defineProperty(navigator, 'platform', {value: 'MacIntel'})")
                    production.goto(home.url("start"), wait_until="load")
                    production.wait_for_selector(".fr-body")
                    for state in ("1-welcome", "2-permissions-asking", "3-permissions-not-in-list",
                                  "4-permissions-done", "5-keys-waiting", "6-keys-lit", "7-mic-heard",
                                  "8-mic-busy", "9-mic-silent", "10b-style",
                                  "11-practice-empty", "12-practice-landed", "13-practice-refined", "14-history",
                                  "15-done"):
                        reference.goto((STATIC.parent.parent.parent / "design" / "redesign" /
                                        "screens" / "firstrun" / f"{state}.html").as_uri(),
                                       wait_until="load")
                        production.evaluate("state => window.flowFirstRunCapture(state)", state)
                        production.wait_for_timeout(1200 if state == "10b-style" else 200)
                        for scale in (100, 200):
                            for page in (production, reference):
                                page.evaluate("scale => { document.body.style.zoom = `${scale}%`; }", scale)
                            production.wait_for_selector(".frcard", state="visible")
                            selectors = (".frcard, .fr-name .input, .modes, .modes .mode, .perm, .frcard > .banner, "
                                         ".frcard > .fr-help, .bigkeys, .frcard > .lede, .answer, .mics .opt, "
                                         ".bigmeter, .frcard > .ok, .bad, .langs, .frcard > .t-caption, "
                                         ".choice, .choice .c, .practice, .frcard > .hint, "
                                         ".frfoot, .frfoot .btn")
                            actual = production.locator(selectors).evaluate_all(
                                "els => els.map(el => { const r = el.getBoundingClientRect(); "
                                "return [r.x, r.y, r.width, r.height]; })")
                            expected = reference.locator(selectors).evaluate_all(
                                "els => els.map(el => { const r = el.getBoundingClientRect(); "
                                "return [r.x, r.y, r.width, r.height]; })")
                            # At 200% the drawing centres against its overflowing progress
                            # bar. Keep the same in-card geometry but centre in the viewport.
                            card_left = (1440 - expected[0][2]) / 2
                            offset = card_left - expected[0][0]
                            for box in expected:
                                box[0] += offset
                            self.assertEqual(actual, expected, f"{state} at {scale}%")
                            if "practice" in state:
                                # The caret follows the text, whose width varies by font.
                                caret = production.locator(".practice .c").bounding_box()
                                terminal = production.locator(".practice").bounding_box()
                                self.assertEqual(caret["width"], 8 * scale / 100)
                                self.assertEqual(caret["height"], 16 * scale / 100)
                                for axis, size in (("x", "width"), ("y", "height")):
                                    self.assertGreaterEqual(caret[axis], terminal[axis])
                                    self.assertLessEqual(caret[axis] + caret[size], terminal[axis] + terminal[size])
                                background = "() => getComputedStyle(document.querySelector('.practice')).backgroundColor"
                                self.assertEqual(production.evaluate(background),
                                                 reference.evaluate(background),
                                                 f"{state} terminal at {scale}%")
                    production.close()
                    reference.close()
                finally:
                    browser.close()
        finally:
            home.close()

    def test_all_fifteen_drawn_states_render_through_the_start_page(self):
        states = [
            "1-welcome", "2-permissions-asking", "3-permissions-not-in-list",
            "4-permissions-done", "5-keys-waiting", "6-keys-lit", "7-mic-heard",
            "8-mic-busy", "9-mic-silent", "10b-style",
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
  writing: {sample: 'sample', styles: [{key: 'prompt', label: 'Prompt', result: 'result'}]},
  target_app: 'Terminal', practice: {state: 'idle', fixed: '', error: ''},
  history: {choice: null, days: 30}, model: {partial: {name: 'base', installed: true},
    final: {name: 'large', installed: true}, single: false, ready: true}, send: {word: 'boom'}, lite: false,
};
const states = JSON.parse(process.argv[2]), output = {};
const liveView = (current, fields) => {
  vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
  return page.render({...data, first_run: {current}, ...fields}, context);
};
output['keys-lite'] = liveView('keys', {keys: {}, lite: true, send: {word: 'goose'}});
output['mic-off'] = liveView('permissions', {mac_access: {mic: 'off', listen: 'on', ax: 'on'}});
output['practice-offline'] = liveView('practice', {model: {single: true, ready: false,
  final: {name: 'English'}, switch: {state: 'failed', reason: 'offline'}}});
output['practice-live'] = liveView('practice', {practice: {state: 'done', fixed: 'My draft'}});
for (const state of states) {
  window.flowFirstRunCapture(state);
  output[state] = page.render(data, context);
}
data.model.ready = false;
output['model-pending'] = page.render(data, context);
data.model.single = true;
data.model.switch = {state: 'failed', reason: 'offline'};
output['model-failed'] = page.render(data, context);
window.flowFirstRunCapture('14-history');
page.render(data, context);
page.actions['fr-history']({dataset: {value: 'off'}}, context);
output['history-explicit'] = page.render(data, context);
console.log(JSON.stringify(output));
"""
        # The suite’s first Node process can take over ten seconds on Windows CI.
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "start.js"), json.dumps(states)],
            check=False, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        views = json.loads(result.stdout)
        self.assertEqual(set(views), {*states, "keys-lite", "model-failed", "model-pending", "history-explicit", "mic-off", "practice-live", "practice-offline"})
        self.assertIn("Talk, and Flow writes it", views["1-welcome"])
        self.assertIn(">Notes</b>", views["1-welcome"])
        self.assertIn("Type or dictate a draft. Click Send", views["1-welcome"])
        self.assertNotIn(">Refine</b>", views["1-welcome"])
        self.assertIn("Dictate, Notes or Ask", views["15-done"])
        self.assertIn('data-act="fr-access" data-value="mic"', views["mic-off"])
        self.assertIn('data-act="fr-refine">Rewrite</button>', views["practice-live"])
        self.assertIn("Open Input Monitoring", views["2-permissions-asking"])
        self.assertNotIn("fr-access-help", views["2-permissions-asking"])
        self.assertIn("Flow isn’t in the list?", views["3-permissions-not-in-list"])
        self.assertIn("Open Accessibility", views["3-permissions-not-in-list"])
        self.assertIn("Continue", views["4-permissions-done"])
        self.assertNotIn("fr-access-help", views["4-permissions-done"])
        self.assertNotIn('data-act="fr-next"', views["5-keys-waiting"])
        self.assertIn('data-act="fr-next"', views["6-keys-lit"])
        self.assertIn("Hold both keys", views["5-keys-waiting"])
        self.assertIn("Tap the same keys for hands-free", views["5-keys-waiting"])
        self.assertIn("Say “boom” to paste", views["5-keys-waiting"])
        self.assertIn("Tap the pill for hands-free", views["keys-lite"])
        self.assertIn("Say “goose” to paste", views["keys-lite"])
        self.assertIn("Flow can hear you.", views["7-mic-heard"])
        self.assertIn("AirPods are busy.", views["8-mic-busy"])
        self.assertIn("Nothing heard from this mic.", views["9-mic-silent"])
        self.assertIn("Writing styles", views["10b-style"])
        self.assertIn("Use Prompt in Terminal", views["10b-style"])
        self.assertIn("can you let the team know</div>", views["10b-style"])
        self.assertNotIn("anyone can pair", views["10b-style"])
        self.assertIn("Skip practice", views["11-practice-empty"])
        self.assertIn("It landed.", views["12-practice-landed"])
        self.assertIn("speak your prompt, then pause", views["11-practice-empty"])
        self.assertIn("Rewrite", views["12-practice-landed"])
        self.assertNotIn("polish that", views["12-practice-landed"])
        self.assertIn("Rewritten in your selected style", views["13-practice-refined"])
        self.assertIn("Keep 30 days", views["14-history"])
        self.assertEqual(views["14-history"].count('aria-pressed="false"'), 2)
        self.assertNotIn('aria-pressed="true"', views["14-history"])
        self.assertNotIn('data-act="fr-next"', views["14-history"])
        self.assertIn('aria-pressed="true"', views["history-explicit"])
        self.assertIn("Don’t keep</button>", views["history-explicit"])
        self.assertIn("Start using Flow", views["15-done"])
        self.assertNotIn("Your speech model", views["15-done"])
        self.assertIn("Your speech model", views["model-pending"])
        self.assertIn("draws the live preview", views["model-pending"])
        self.assertIn("writes the words that get pasted", views["model-pending"])
        self.assertIn("Retry", views["practice-offline"])
        self.assertIn("offline", views["model-failed"])
        self.assertIn("Retry", views["model-failed"])
        self.assertNotIn("You’re set", views["model-failed"])

    def test_first_style_click_after_mic_is_not_lost_during_refresh(self):
        script = r"""
const fs = require('fs'), vm = require('vm');
let page, click;
const window = {FlowPages: {register(_name, value) { page = value; }}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window,
  document: {addEventListener() {}}, navigator: {platform: 'MacIntel'}});
const data = {first_run: {current: 'mic'}, keys: {},
  mic: {current: 'Mic', devices: [{name: 'Mic'}], listen: {heard: true}},
  practice: {}, writing: {styles: [{key: "prompt", label: "Prompt"}]}};
const saved = [];
function draw() {
  const view = page.render(data, context);
  if (!click && view.includes('Choose a writing style')) {
    click = new Promise(resolve => setImmediate(() => resolve(page.actions['fr-next']())));
  }
}
const context = {esc: String, icon: () => '', toast: message => { throw Error(message); },
  async api(path, body) {
    if (body.step === 'style') saved.push(body.key);
    if (body.step) data.first_run.last = {step: body.step, outcome: 'passed'};
    return data;
  },
  async run(fn) { await fn(); draw(); },
  async show() { await new Promise(resolve => setImmediate(resolve)); draw(); },
  redraw: draw};
draw();
page.actions['fr-next']().then(async () => {
  await click;
  console.log(JSON.stringify(saved));
});
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "start.js")],
                                check=True, capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(json.loads(result.stdout), ["prompt"])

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
  writing: {}, practice: {}, history: {}, model: {}};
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
                                check=False, capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        busy, silent, none = json.loads(result.stdout)
        self.assertIn("Use the system default mic", busy)
        self.assertNotIn("Zoom", busy)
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
