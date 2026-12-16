import subprocess
import unittest
from pathlib import Path
from unittest import mock

from test_home import Pumped


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


def run_node(source, *args):
    return subprocess.run(["node", "-e", source, *map(str, args)],
                          capture_output=True, text=True, timeout=10)


class TestEveryDaySettings(unittest.TestCase):
    def test_drawn_rows_and_switches_render_from_the_settings_payload(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const document = {
  head: {appendChild: (el) => el.onload?.()}, querySelector: () => null,
  createElement: (kind) => ({kind, dataset: {}}), addEventListener: () => {},
};
let page;
const window = {FlowPages: {register: (_name, value) => { page = value; }}};
const sandbox = {window, document, console, setTimeout, clearTimeout};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const data = {
  mic: {current: 'MacBook Pro Microphone', devices: [{name: 'MacBook Pro Microphone', level_db: -90}], order: ['AirPods Pro']},
  languages: {selected: ['en', 'es'], unsupported: 'Hindi and Hinglish speech isn’t supported. English with an Indian accent is.'},
  send: {word: 'boom', enter_word: 'enter boom'},
  this_mac: {sounds: true, pause_media: false}, pill: {shown: true},
};
const html = window.FlowSettings.render('everyday', data, {esc: (v) => String(v), icon: () => '', C: {}});
for (const copy of ['Listening', 'Microphone', 'Languages', 'Sending and sounds', 'Send word',
  'Say “boom” to send a held draft', '“enter boom” also presses Enter', 'Sounds',
  'Pause media', 'Show the pill', 'English, Español', 'Prefers AirPods Pro when connected']) {
  assert.ok(html.includes(copy), copy);
}
assert.equal((html.match(/>Change</g) || []).length, 3);
assert.equal((html.match(/role="switch"/g) || []).length, 3);
assert.ok(html.includes('data-act="listening-pill"'));
assert.ok(html.includes('<span>On</span>'));
assert.ok(html.includes('<span>Off</span>'));
assert.ok(html.includes('data-meter'));
const heights = [...html.matchAll(/<i style="height:(\d+)px"><\/i>/g)].map((match) => Number(match[1]));
assert.ok(new Set(heights).size > 1, 'Every day microphone uses variable-height bars');
"""
        result = run_node(script, STATIC / "settings.js", STATIC / "settings_listening.js")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_everyday_actions_call_the_registered_settings_api(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const listeners = {};
const document = {
  head: {appendChild: (el) => el.onload?.()}, querySelector: () => null,
  createElement: (kind) => ({kind, dataset: {}}),
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
};
let page;
const window = {FlowPages: {register: (_name, value) => { page = value; }}, addEventListener: () => {}};
const sandbox = {window, document, console, setTimeout, clearTimeout};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const calls = [];
const data = {
  mic: {current: 'Built in', devices: [], order: []},
  languages: {selected: ['en'], choices: []},
  send: {word: 'boom', enter_word: 'enter boom', presets: ['boom', 'tango']},
  this_mac: {sounds: true, pause_media: false}, pill: {shown: true},
};
const context = {
  esc: (v) => String(v), icon: () => '', C: {}, redraw: () => page.render(data, context),
  api: async (path, body) => { calls.push([path, body]); return data; },
  run: (fn) => fn(), toast: () => {}, current: () => 'settings',
};
page.render(data, context);
page.actions['listening-sounds']({}, context);
page.actions['listening-pause-media']({}, context);
page.actions['listening-pill']({}, context);
page.actions['listening-send']({}, context);
assert.match(page.render(data, context), /role="alertdialog"/);
const select = {dataset: {settingsChange: 'listening-send-word'}, value: 'tango'};
listeners.change[0]({target: {closest: () => select}, preventDefault: () => {}});
page.actions['settings-modal-confirm']({}, context);
setTimeout(() => {
  assert.equal(JSON.stringify(calls), JSON.stringify([
    ['settings/this-mac', {sounds: false}],
    ['settings/this-mac', {pause_media: true}],
    ['settings/this-mac', {pill_shown: false}],
    ['settings/send', {word: 'tango'}],
  ]));
}, 0);
"""
        result = run_node(script, STATIC / "settings.js", STATIC / "settings_listening.js")
        self.assertEqual(result.returncode, 0, result.stderr)


class TestMicrophoneSettings(unittest.TestCase):
    def test_popover_levels_devices_preference_and_dismissal(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const documentListeners = {}, windowListeners = {};
const focused = [];
const focusTarget = {focus: () => focused.push('restored')};
const document = {
  head: {appendChild: (el) => el.onload?.()}, activeElement: null,
  querySelector: (selector) => selector.includes('listening-mic-open') ? focusTarget : null,
  createElement: (kind) => ({kind, dataset: {}}),
  addEventListener: (name, fn) => { (documentListeners[name] ||= []).push(fn); },
};
let page;
const window = {
  FlowPages: {register: (_name, value) => { page = value; }},
  addEventListener: (name, fn) => { (windowListeners[name] ||= []).push(fn); },
};
const sandbox = {window, document, console, setTimeout, clearTimeout};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const data = {
  mic: {current: 'MacBook Pro Microphone', order: ['AirPods Pro'], devices: [
    {name: 'AirPods Pro', connected: true},
    {name: 'MacBook Pro Microphone', default: true, listening: true, level_db: -24},
    {name: 'Studio USB Mic', busy: true},
  ]},
  languages: {selected: ['en']}, send: {word: 'boom'}, this_mac: {}, pill: {shown: true},
};
const calls = [];
const context = {
  esc: (v) => String(v), icon: () => '', C: {}, current: () => 'settings',
  redraw: () => page.render(data, context), run: (fn) => fn(), toast: () => {},
  api: async (path, body) => { calls.push([path, body]); return data; },
};
(async () => {
  page.render(data, context);
  page.actions['listening-mic-open']({}, context);
  await Promise.resolve();
  const html = window.FlowSettings.render('everyday', data, context);
  assert.ok(html.includes('Speak to test your microphone'));
  assert.ok(html.includes('data-listening-popover'));
  assert.ok(html.includes('data-meter'));
  assert.ok(html.includes('In use by another app'));
  assert.ok(html.includes('Prefer AirPods when connected'));
  assert.ok(html.indexOf('data-name="MacBook Pro Microphone"') < html.indexOf('data-name="AirPods Pro"'));
  assert.ok(html.includes('Studio USB Mic'));
  assert.match(html, /class="tag needs-you"[^>]*> Busy</);
  assert.match(html, /data-name="Studio USB Mic"[^>]*disabled/);
  await page.actions['listening-mic-select']({dataset: {name: 'AirPods Pro'}}, context);
  await page.actions['listening-mic-prefer']({}, context);
  const escape = {key: 'Escape', prevented: false, stopped: false,
    preventDefault() { this.prevented = true; }, stopImmediatePropagation() { this.stopped = true; }};
  windowListeners.keydown[0](escape);
  await Promise.resolve();
  assert.equal(escape.prevented, true);
  assert.equal(escape.stopped, true);
  assert.equal(window.FlowSettings.render('everyday', data, context).includes('data-listening-popover'), false);
  assert.deepEqual(focused, ['restored']);
  page.actions['listening-mic-open']({}, context);
  const overlay = {target: {matches: (selector) => selector === '[data-listening-overlay]'},
    prevented: false, stopped: false,
    preventDefault() { this.prevented = true; }, stopImmediatePropagation() { this.stopped = true; }};
  windowListeners.click[0](overlay);
  assert.equal(overlay.stopped, true);
  await new Promise((resolve) => setTimeout(resolve, 2));
  assert.equal(JSON.stringify(calls), JSON.stringify([
    ['start/listen', {action: 'start'}],
    ['settings/mic', {name: 'AirPods Pro'}],
    ['start/listen', {action: 'stop'}],
    ['start/listen', {action: 'start'}],
    ['settings/mic-order', {names: ['MacBook Pro Microphone', 'Studio USB Mic', 'AirPods Pro']}],
    ['start/listen', {action: 'stop'}],
    ['start/listen', {action: 'start'}],
    ['start/listen', {action: 'stop'}],
  ]));
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = run_node(script, STATIC / "settings.js", STATIC / "settings_listening.js")
        self.assertEqual(result.returncode, 0, result.stderr)


class TestLanguageSettings(unittest.TestCase):
    def test_search_expansion_selection_and_honest_record_only_notice(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const listeners = {};
const document = {
  head: {appendChild: (el) => el.onload?.()}, querySelector: () => null,
  createElement: (kind) => ({kind, dataset: {}}),
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
};
let page;
const window = {FlowPages: {register: (_name, value) => { page = value; }}, addEventListener: () => {}};
const sandbox = {window, document, console, setTimeout, clearTimeout};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);
const pairs = [
  ['bg', 'Български'], ['hr', 'Hrvatski'], ['cs', 'Čeština'], ['da', 'Dansk'],
  ['nl', 'Nederlands'], ['en', 'English'], ['et', 'Eesti'], ['fi', 'Suomi'],
  ['fr', 'Français'], ['de', 'Deutsch'], ['el', 'Ελληνικά'], ['hu', 'Magyar'],
  ['it', 'Italiano'], ['lv', 'Latviešu'], ['lt', 'Lietuvių'], ['mt', 'Malti'],
  ['pl', 'Polski'], ['pt', 'Português'], ['ro', 'Română'], ['sk', 'Slovenčina'],
  ['sl', 'Slovenščina'], ['es', 'Español'], ['sv', 'Svenska'], ['uk', 'Українська'], ['ru', 'Русский'],
];
const data = {languages: {
  choices: pairs.map(([code, name]) => ({code, name, selected: code === 'en' || code === 'es'})),
  selected: ['en', 'es'], narrows_detection: false,
  note: "Your answer is saved, but it doesn't narrow detection yet.",
  unsupported: "Hindi and Hinglish speech isn't supported. English with an Indian accent is.",
}};
const calls = [];
const context = {
  esc: (v) => String(v), icon: () => '', C: {}, redraw: () => page.render(data, context),
  run: (fn) => fn(), toast: () => {}, current: () => 'settings', show: () => {},
  api: async (path, body) => { calls.push([path, body]); return data; },
};
(async () => {
  page.render(data, context);
  page.actions['settings-section']({dataset: {value: 'languages'}}, context);
  let html = page.render(data, context);
  assert.equal((html.match(/class="listening-language[ "]/g) || []).length, 12);
  assert.ok(html.includes('Show 13 more'));
  assert.ok(html.includes('Use these 2'));
  assert.ok(html.includes("narrow detection yet"));
  assert.ok(html.includes('Hindi and Hinglish'));
  listeners.input[0]({target: {matches: () => true, value: 'espan'}});
  html = window.FlowSettings.render('languages', data, context);
  assert.ok(html.includes('Español'));
  assert.ok(!html.includes('Deutsch'));
  listeners.input[0]({target: {matches: () => true, value: ''}});
  page.actions['listening-languages-more']({}, context);
  html = window.FlowSettings.render('languages', data, context);
  assert.equal((html.match(/class="listening-language[ "]/g) || []).length, 25);
  const checkbox = {dataset: {settingsChange: 'listening-language'}, value: 'fr', checked: true};
  listeners.change[0]({target: {closest: () => checkbox}, preventDefault: () => {}});
  await page.actions['listening-languages-use']({}, context);
  await page.actions['listening-languages-all']({}, context);
  assert.equal(JSON.stringify(calls), JSON.stringify([
    ['settings/languages', {selected: ['en', 'fr', 'es']}],
    ['settings/languages', {selected: pairs.map(([code]) => code)}],
  ]));
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = run_node(script, STATIC / "settings.js", STATIC / "settings_listening.js")
        self.assertEqual(result.returncode, 0, result.stderr)


class TestListeningGeometry(unittest.TestCase):
    def test_popover_picker_and_compact_text_rules_exist(self):
        css = (STATIC / "settings_listening.css").read_text(encoding="utf-8")
        for rule in ("width: 340px", "grid-template-columns: 1fr 1fr",
                     "@media (max-width: 1100px)", "@media (max-width: 700px)",
                     ":focus-visible", "prefers-reduced-motion", "var(--raised)",
                     "var(--on-primary)", "top: 16px", "left: 220px",
                     ".settings-body:has(.listening-back)"):
            self.assertIn(rule, css)
        self.assertNotIn("top: calc(50% - 304px)", css)
        self.assertNotIn(".listening-back { position: static", css)


class TestListeningApi(unittest.TestCase):
    def test_show_pill_uses_the_existing_surface_operation(self):
        h = Pumped(self)
        surface = mock.Mock(pill_wanted=True, _hidden=False, menu_bar=True)
        h.home.surface = surface
        status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(page["pill"], {"shown": True})
        status, page = h.call("POST", "/api/settings/this-mac", {"pill_shown": False})
        self.assertEqual(status, 200)
        from flow.profile import Profile
        self.assertFalse(Profile(h.profile.path).pill_shown)
        surface.hide_pill.assert_called_once_with()
        self.assertEqual(page["pill"], {"shown": False})
        surface._hidden = True
        status, page = h.call("POST", "/api/settings/this-mac", {"pill_shown": True})
        self.assertEqual(status, 200)
        surface.show_from_tray.assert_called_once_with()
        self.assertTrue(surface.pill_wanted)


if __name__ == "__main__":
    unittest.main()
