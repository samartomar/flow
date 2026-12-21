import importlib.util
import subprocess
import unittest
from pathlib import Path

from flow.home.server import FILES


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


class TestSettingsRegistry(unittest.TestCase):
    def test_bounded_assets_and_public_section_registration(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const added = [];
const document = {
  head: {appendChild: (el) => { added.push(el); el.onload?.(); }},
  querySelector: () => null,
  addEventListener: () => {},
  createElement: (kind) => ({kind, dataset: {}}),
};
let page;
const window = {FlowPages: {register: (name, value) => { assert.equal(name, 'settings'); page = value; }}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document, console, setTimeout, clearTimeout});
(async () => {
  assert.equal(window.FlowSettings.esc('<&>"\''), '&lt;&amp;&gt;&quot;&#39;');
  assert.equal(await window.FlowSettings.ensure('../secret'), false);
  assert.equal(await window.FlowSettings.ensure('https://evil.example/x.js'), false);
  assert.equal(added.length, 0);
  assert.throws(() => window.FlowSettings.registerSection('../secret', {render: () => ''}));
  await window.FlowSettings.ensure('everyday');
  await window.FlowSettings.ensure('languages');
  assert.deepEqual(added.map((el) => el.src || el.href), ['/settings_listening.js', '/settings_listening.css',
    '/settings_speech_agent.js', '/settings_speech_agent.css']);
  window.FlowSettings.registerSection('everyday', {
    title: 'Every day',
    render: (data, context) => `<p>${context.esc(data.mic.current)}</p>`,
    actions: {save: (el, context) => context.saved.push(el.dataset.id)},
  });
  const context = {esc: (value) => String(value), icon: () => '', C: {}, saved: []};
  const html = page.render({mic: {current: 'Studio mic'}}, context);
  assert.match(html, /role="dialog"/);
  assert.match(html, /aria-modal="true"/);
  assert.match(html, /Studio mic/);
  assert.equal((html.match(/data-settings-nav=/g) || []).length, 6);
  assert.equal(window.FlowSettings.action('everyday', 'save', {dataset: {id: '7'}}, context), true);
  assert.deepEqual(context.saved, ['7']);
  assert.equal(window.FlowSettings.action('everyday', 'missing', {}, context), false);
  assert.match(window.FlowSettings.valueRow({name: 'Microphone', value: 'Studio mic', action: 'mic'}), /Change/);
  assert.equal(window.FlowSettings.select('agent', null, false, false), true);
  const agentHtml = page.render({mic: {current: 'Studio mic'}, agent: {label: 'None'}, projects: {}}, context);
  assert.match(agentHtml, /Agents & Models/);
  assert.match(agentHtml, /data-settings-nav="agent" aria-current="page"/);
  assert.equal(window.FlowSettings.select('../secret', null, false, false), false);
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "settings.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_shell_assets_are_bounded_and_served(self):
        for path in ("/settings.js", "/settings.css"):
            self.assertIn(path, FILES)
        self.assertNotIn("/settings_extra.js", FILES)


class TestSettingsDialogKeyboard(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is not installed")
    def test_speech_deep_link_navigation_and_leaving_shortcut_capture(self):
        from playwright.sync_api import sync_playwright

        from flow.home import demo
        from scripts.home_reel import _channel

        home, _session = demo.build()
        self.addCleanup(home.close)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=_channel(), headless=True)
            try:
                page = browser.new_page(viewport={"width": 1120, "height": 740})
                page.goto(home.url("home"))
                page.evaluate("location.hash = '#/settings/speech'")
                page.locator('[data-act="speech-open-dictate"]').wait_for()
                page.locator('[data-settings-nav="shortcuts"]').click()
                page.locator('[data-action="dictate"][data-act="shortcut-record"]').click()
                page.locator('[data-act="shortcut-cancel"]').wait_for()
                page.locator('[data-settings-nav="everyday"]').click()
                page.locator('[data-act="listening-mic-open"]').wait_for()
                page.keyboard.press("Escape")
                page.locator(".settings-dialog").wait_for(state="detached")
                page.locator('[data-route="settings"]').click()
                page.locator('[data-settings-nav="speech"]').click()
                page.locator('[data-act="speech-open-dictate"]').click()
                page.locator(".dictate-voice").wait_for()
                self.assertEqual(page.get_by_role("tab", selected=True).inner_text(), "Voice & languages")
            finally:
                browser.close()

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is not installed")
    def test_enlarged_settings_focus_and_navigation(self):
        from playwright.sync_api import sync_playwright

        from flow.home import demo
        from scripts.home_reel import _channel

        home, _session = demo.build()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=_channel(), headless=True)
                try:
                    page = browser.new_page(viewport={"width": 1024, "height": 768})
                    page.add_init_script("localStorage.setItem('flow-text-size', '200')")
                    page.goto(home.url("home"))
                    page.locator('[data-route="settings"]').click()
                    page.locator(".settings-dialog").wait_for()
                    self.assertEqual(page.locator("html").get_attribute("data-flow-text-size"), "200")
                    with self.subTest("initial focus"):
                        self.assertEqual(page.evaluate("document.activeElement.dataset.act"), "settings-close")
                    agent = page.locator('[data-settings-nav="agent"]')
                    agent.click()
                    page.locator(".settings-project-list").wait_for()
                    with self.subTest("full navigation label"):
                        self.assertTrue(agent.evaluate("""row => {
                            const label = row.querySelector('span').getBoundingClientRect();
                            const bounds = row.getBoundingClientRect();
                            return label.right <= bounds.right && label.bottom <= bounds.bottom &&
                                   label.top >= bounds.top && row.scrollWidth <= row.clientWidth;
                        }"""))
                    page.locator('[data-act="project-select"][aria-pressed="true"]').click()
                    search = page.locator("#settings-project-search")
                    search.fill("demo")
                    self.assertTrue(search.evaluate("el => document.activeElement === el"))
                finally:
                    browser.close()
        finally:
            home.close()

    def test_escape_layers_tab_wrapping_scroll_and_focus_restoration(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const listeners = {};
const focus = (name) => ({name, isConnected: true, focus() { document.activeElement = this; }});
const opener = focus('opener'), closeButton = focus('close'), route = focus('route');
const first = focus('first'), last = focus('last'), nextNav = focus('shortcuts');
let body = Object.assign(focus('body'), {scrollTop: 0, closest: () => targets['.settings-dialog']});
const dialog = {contains: (el) => [first, last].includes(el), querySelectorAll: () => [first, last]};
const targets = {
  '[data-act="settings-close"]': closeButton,
  '[data-route="settings"]': route,
  '[data-settings-body]': body,
  '.settings-dialog': dialog,
  '[data-settings-modal]': dialog,
  '[data-settings-nav="shortcuts"]': nextNav,
};
const document = {
  activeElement: opener,
  body: {tagName: 'BODY', isConnected: true},
  head: {appendChild: (el) => el.onload?.()},
  querySelector: (selector) => targets[selector] || null,
  createElement: (kind) => ({kind, dataset: {}}),
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
};
let page;
const window = {FlowPages: {register: (_name, value) => { page = value; }}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document, console, setTimeout, clearTimeout});
const location = {hash: '#/settings'};
const context = {
  esc: (value) => String(value), icon: () => '', C: {}, location,
  current: () => 'settings', redraw: () => redraws++, show: () => { shown++; },
  toast: () => {}, api: async () => ({}),
};
let redraws = 0, shown = 0;
const data = {mic: {}, languages: {}, send: {}, this_mac: {}};
const key = (key, target = closeButton, shiftKey = false) => ({
  key, target, shiftKey, prevented: false, stopped: false,
  preventDefault() { this.prevented = true; }, stopImmediatePropagation() { this.stopped = true; },
});
const delay = () => new Promise((resolve) => setTimeout(resolve, 2));
(async () => {
  page.render(data, context);
  await delay();
  assert.equal(document.activeElement, opener);
  body.scrollTop = 120;
  page.render(data, context);
  body = Object.assign(focus('body'), {scrollTop: 0, closest: () => targets['.settings-dialog']});
  targets['[data-settings-body]'] = body;
  await delay();
  assert.equal(body.scrollTop, 120, 'a settings redraw preserves section scrolling');
  const tab = key('Tab');
  listeners.keydown[0](tab);
  assert.equal(document.activeElement, first);
  assert.equal(tab.prevented, true);
  const arrow = key('ArrowDown', {closest: () => ({dataset: {settingsNav: 'everyday'}})});
  listeners.keydown[0](arrow);
  assert.equal(shown, 1);
  assert.equal(arrow.stopped, true);
  page.render(data, context);
  await delay();
  assert.equal(document.activeElement, nextNav);
  window.FlowSettings.confirm({title: 'Erase?', body: 'Are you sure?'});
  const layered = page.render(data, context);
  assert.match(layered, /role="alertdialog"/);
  assert.equal((layered.match(/aria-modal="true"/g) || []).length, 1);
  assert.match(layered, /class="settings-dialog" inert/);
  assert.match(layered, /btn-destructive solid/);
  assert.match(layered, /aria-label="Close confirmation"/);
  listeners.keydown[0](key('Escape'));
  assert.equal(location.hash, '#/settings', 'Escape dismisses only the confirmation');
  assert.equal(page.render(data, context).includes('role="alertdialog"'), false);
  document.activeElement = {id: 'page', isConnected: true};
  listeners.keydown[0](key('Escape'));
  await delay();
  assert.equal(location.hash, '#/home');
  assert.equal(document.activeElement, opener);
  page.render(data, context);
  opener.isConnected = false;
  closeButton.isConnected = false;
  document.activeElement = document.body;
  listeners.click[0]({target: {matches: (selector) => selector === '[data-settings-overlay]'},
    preventDefault() {}, stopImmediatePropagation() {}});
  await delay();
  assert.equal(document.activeElement, route);
  page.render(data, context);
  listeners.keydown[0](key('Escape'));
  location.hash = '#/settings';
  page.render(data, context);
  document.activeElement = body;
  await delay();
  assert.equal(document.activeElement, body, 'an old close callback must not steal focus after reopening');
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "settings.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_drawn_geometry_and_scrolling_are_shared(self):
        css = (STATIC / "settings.css").read_text(encoding="utf-8")
        self.assertIn("width: 820px", css)
        self.assertIn("height: 640px", css)
        self.assertIn("width: 760px", css)
        self.assertIn("height: 600px", css)
        self.assertIn("overflow-y: auto", css)

    def test_unmount_hashchange_and_gone_close_teardown_section_and_inert_chrome(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const winListeners = {};
const sidebar = {inert: false}, header = {inert: false};
const document = {
  head: {appendChild() {}},
  activeElement: null,
  body: {tagName: 'BODY', isConnected: true},
  querySelector: () => null,
  getElementById: (id) => id === 'sidebar' ? sidebar : id === 'app-header' ? header : null,
  createElement: (kind) => ({kind, dataset: {}}),
  addEventListener() {},
};
let page;
const window = {
  FlowPages: {register: (_name, value) => { page = value; }},
  addEventListener: (name, fn) => { (winListeners[name] ||= []).push(fn); },
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document, console, setTimeout, clearTimeout});
let left = 0;
window.FlowSettings.registerSection('everyday', {render: () => 'ok', leave: () => { left++; }});
let route = 'settings';
const context = {
  esc: String, icon: () => '', C: {}, location: {hash: '#/settings'},
  current: () => route, redraw: () => {}, show: () => {}, toast: () => {}, api: async () => ({}),
};
page.render({}, context);
assert.equal(sidebar.inert, true);
assert.equal(header.inert, false);
window.FlowSettings.modal({title: 'Confirm'});
page.render({}, context);
assert.equal(header.inert, true, 'confirmation modal marks header inert');
route = 'home';
winListeners.hashchange[0]();
assert.equal(left, 1);
assert.equal(sidebar.inert, false);
assert.equal(header.inert, false);
// Reopen with modal layer and close via gone(null)
route = 'settings';
page.render({}, context);
window.FlowSettings.modal({title: 'Confirm'});
window.FlowSettings.close(null);
assert.equal(left, 2);
assert.equal(sidebar.inert, false);
assert.equal(header.inert, false);
"""
        result = subprocess.run(["node", "-e", script, str(STATIC / "settings.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_everyday_section_registers_leave_and_teardown_resets_after_close(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const sidebar = {inert: false}, header = {inert: false};
const document = {
  head: {appendChild() {}},
  activeElement: null,
  body: {tagName: 'BODY', isConnected: true},
  querySelector: () => null,
  getElementById: (id) => id === 'sidebar' ? sidebar : id === 'app-header' ? header : null,
  createElement: (kind) => ({kind, dataset: {}}),
  addEventListener() {},
};
let page;
const window = {
  FlowPages: {register: (_name, value) => { page = value; }},
  addEventListener() {},
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, document, console, setTimeout, clearTimeout});
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), {window, document, console});
const calls = [];
const context = {
  esc: String, icon: () => '', C: {}, location: {hash: '#/settings/everyday'},
  current: () => 'settings', redraw: () => {}, show: () => {}, toast: () => {},
  run: (fn) => fn(),
  api: async (path, body) => { calls.push([path, body]); return {}; },
};
page.render({mic: {current: 'Mic', devices: []}, send: {}, this_mac: {}, pill: {}}, context);
page.actions['listening-mic-open'](null, context);
assert.equal(sidebar.inert, true);
assert.equal(calls.some(([p, b]) => p === 'start/listen' && b.action === 'start'), true);
// Switching section from everyday leaves popover closed and stops listening.
window.FlowSettings.select('shortcuts', context, false, false);
assert.equal(sidebar.inert, false);
assert.equal(calls.some(([p, b]) => p === 'start/listen' && b.action === 'stop'), true);
// teardown() resets renderedSection even after close() already set open = false.
window.FlowSettings.select('everyday', context, false, false);
page.render({mic: {current: 'Mic', devices: []}, send: {}, this_mac: {}, pill: {}}, context);
window.FlowSettings.close(context);
window.FlowSettings.close(null);
"""
        result = subprocess.run(
            ["node", "-e", script, str(STATIC / "settings.js"), str(STATIC / "settings_listening.js")],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class TestHoldRebindAndGesture(unittest.TestCase):
    def test_rebind_ask_chord_and_undo_cleans_riders_and_preserves_mouse_toggle_gesture(self):
        from unittest import mock
        import flow.home.api as home_api
        import flow.home.services.settings as home_settings
        from flow.buttons import ButtonHold
        from test_home import Pumped
        from test_recorder import _mock_win32_modules

        with _mock_win32_modules() as (hotkey, _inject, _dlls):
            h = Pumped(self)
            h.profile.chord = "ctrl+win"
            h.profile.ask_chord = "ctrl+alt+win"
            h.profile.gesture = "toggle"
            h.profile.save()

            keys = hotkey.Hotkeys(hotkey.DEFAULT_BINDINGS)
            talk = hotkey.Chord(keys.presses, frozenset({"ctrl", "win"}), gesture="toggle")
            talk.installed = True
            keys.chord = talk
            initial_ask = hotkey.Chord(keys.presses, frozenset({"ctrl", "alt", "win"}),
                                       **hotkey.ASK_ACTIONS)
            keys.ask_chord = initial_ask
            h.home.hotkeys = keys
            self.assertEqual(talk.riders, [initial_ask])

            with mock.patch.object(home_settings.sys, "platform", "win32"), \
                    mock.patch.object(home_api, "available", return_value=[]), \
                    mock.patch.object(home_settings, "_open_at_login", return_value=False), \
                    mock.patch.object(hotkey.Chord, "start", return_value=True):
                # Rebind Ask from ctrl+alt+win -> alt+shift: old rider removed & stopped.
                status, page = h.call("POST", "/api/settings/recorder",
                                      {"action": "ask", "shortcut": "alt+shift"})
                self.assertEqual(status, 200)
                self.assertEqual(len(talk.riders), 1)
                self.assertIs(talk.riders[0], keys.ask_chord)
                self.assertTrue(initial_ask._stopped)
                self.assertNotIn(initial_ask, talk.riders)
                # Feeding ctrl+alt+win to talk+riders no longer emits "ask".
                for msg, vk in ((hotkey.WM_KEYDOWN, hotkey.VK_LCONTROL),
                                (hotkey.WM_KEYDOWN, hotkey.VK_LMENU),
                                (hotkey.WM_KEYDOWN, hotkey.VK_LWIN)):
                    talk._feed(msg, vk)
                    for r in list(talk.riders):
                        r._feed(msg, vk)
                self.assertNotIn("ask", keys.drain())

                # Rebind Ask -> mouse5: alt+shift rider removed & stopped.
                prev_ask = keys.ask_chord
                status, page2 = h.call("POST", "/api/settings/recorder",
                                       {"action": "ask", "shortcut": "mouse5"})
                self.assertEqual(status, 200)
                self.assertIsInstance(keys.ask_chord, ButtonHold)
                self.assertEqual(talk.riders, [])
                self.assertTrue(prev_ask._stopped)

                # Undo back to "" when previous was "" cleanly detaches & stops rider.
                h.profile.ask_chord = ""
                h.profile.save()
                status, page3 = h.call("POST", "/api/settings/recorder",
                                       {"action": "ask", "shortcut": "alt+shift"})
                self.assertEqual(status, 200)
                undo_token = page3["recorder"]["undo"]
                self.assertTrue(undo_token)
                alt_ask = keys.ask_chord
                self.assertEqual(talk.riders, [alt_ask])
                status, page4 = h.call("POST", "/api/settings/recorder", {"undo": undo_token})
                self.assertEqual(status, 200)
                self.assertIsNone(keys.ask_chord)
                self.assertEqual(talk.riders, [])
                self.assertTrue(alt_ask._stopped)

                # Rebind Dictate -> mouse4 when profile.gesture == "toggle": ButtonHold keeps toggle!
                status, _ = h.call("POST", "/api/settings/recorder",
                                   {"action": "dictate", "shortcut": "mouse4"})
                self.assertEqual(status, 200)
                self.assertIsInstance(keys.chord, ButtonHold)
                self.assertEqual(keys.chord.gesture, "toggle")
