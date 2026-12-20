import queue
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from flow.keys_mac import Helper
from test_home import Pumped


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


def run_node(script, *args):
    return subprocess.run(["node", "-e", script, *map(str, args)],
                          capture_output=True, text=True, timeout=10)


class TestShortcutList(unittest.TestCase):
    def test_drawn_groups_and_per_style_unbound_defaults(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let definition;
const window = {FlowSettings: {esc: String, registerSection: (name, value) => {
  assert.equal(name, 'shortcuts'); definition = value;
}}, addEventListener: () => {}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {window, console});
const data = {
  shortcuts: {chord: {keys: 'ctrl+win'}, ask_chord: {keys: 'ctrl+alt+win'}, hotkeys: [
    {action: 'ask_once', shortcut: '', override: 'alt+shift+2', note: 'Not active. Try again.'},
    {action: 'paste_last', label: 'Paste last', shortcut: 'alt+shift+z'},
    {action: 'rewrite', label: 'Rewrite what landed', shortcut: 'alt+shift+x'},
    {action: 'open_notes', label: 'Open notes', shortcut: 'alt+shift+s'},
    {action: 'send', label: 'Send a held draft', shortcut: 'ctrl+alt+enter'},
  ]},
  writing: {styles: [{key: 'prompt', label: 'Prompt'}, {key: 'email', label: 'Email'},
    {key: 'chat', label: 'Chat message'}]},
  style_shortcuts: {prompt: 'alt+shift+1', email: 'alt+shift+2'},
};
const html = definition.render(data, {esc: (s) => String(s), icon: () => '', C: {}});
for (const text of ['Talking', 'One press', 'Rewrite as a style', 'Dictate', 'Ask',
  'Hold to talk, tap for hands-free', 'Hold to ask', 'Paste last', 'Rewrite what landed',
  'Open notes', 'Send a held draft', 'Prompt', 'Email', 'Chat message', 'No key', 'Set key'])
  assert.ok(html.includes(text), text);
assert.equal((html.match(/data-act="shortcut-record"/g) || []).length, 11);
assert.ok(html.includes('data-action="refine_once"'));
assert.ok(html.includes('data-action="ask_once"'));
assert.ok(html.includes('Not active. Try again.'));
assert.ok(html.includes('data-action="style:chat"'));
assert.ok(!html.includes('Rewrite as Chat message'));
"""
        result = run_node(script, STATIC / "settings_shortcuts.js")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_route_guard_option_key_code_normalization_and_250ms_poll(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const listeners = {}, intervals = [];
let definition, route = 'settings';
const window = {
  FlowSettings: {esc: String, registerSection: (_name, value) => { definition = value; }},
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
};
const validated = [];
const context = {
  esc: String, icon: () => '', C: {}, redraw: () => {}, current: () => route,
  run: async (fn) => { await fn(); },
  api: async (path, body) => {
    if (path === 'settings/recorder/validate') { validated.push(body.shortcut); return {accepted: true, binding: body.shortcut}; }
    if (path === 'settings/recorder') return {shortcuts: {chord: {}, ask_chord: {}, hotkeys: []}, writing: {styles: []}, recorder: {accepted: true, binding: body.shortcut}};
    return {recorder: {}};
  },
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {
  window, document: {}, console, navigator: {platform: 'MacIntel'},
  setInterval: (fn, ms) => { intervals.push(ms); return intervals.length; },
  clearInterval: () => {},
});
(async () => {
  await definition.actions['shortcut-record']({dataset: {action: 'paste_last'}}, context);
  assert.equal(intervals[0], 250, 'poll interval reduced from 50ms to 250ms');
  // Option+Z on macOS sends event.key='Ω' with event.code='KeyZ'
  listeners.keydown[0]({key: 'Ω', code: 'KeyZ', altKey: true, ctrlKey: false, shiftKey: false, metaKey: false, repeat: false,
    preventDefault() {}, stopImmediatePropagation() {}});
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(validated, ['alt+z']);
  // Guard stops recorder when route leaves settings
  await definition.actions['shortcut-record']({dataset: {action: 'paste_last'}}, context);
  assert.equal(definition.recording(), true);
  route = 'home';
  listeners.keydown[0]({key: 'x', code: 'KeyX', ctrlKey: true, repeat: false,
    preventDefault() {}, stopImmediatePropagation() {}});
  assert.equal(definition.recording(), false, 'capture clears recorder when outside settings');
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = run_node(script, STATIC / "settings_shortcuts.js")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_headset_uses_supplied_device_identity_and_generic_fallback(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const timers = [];
let definition;
const window = {FlowSettings: {esc: String, registerSection: (_name, value) => {
  definition = value;
}}, addEventListener: () => {}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {
  window, document: {addEventListener: () => {}}, console, navigator: {platform: 'MacIntel'},
  setInterval: (fn) => { timers.push(fn); return timers.length; }, clearInterval: () => {},
});
const data = {
  shortcuts: {chord: {keys: 'ctrl+win'}, ask_chord: {keys: 'ctrl+alt+win'}, hotkeys: []},
  writing: {styles: []}, recorder: {device_name: 'Jabra Evolve2'},
};
const context = {
  esc: String, icon: () => '', C: {}, redraw: () => {}, run: async (fn) => { await fn(); },
  api: async (route, body) => {
    if (route === 'settings') return data;
    if (route === 'settings/recorder/validate') return {accepted: true, binding: body.shortcut};
    if (route === 'settings/recorder') return {
      ...data,
      shortcuts: {...data.shortcuts, ask_chord: {keys: body.shortcut}},
      recorder: {...data.recorder, undo: 'token', accepted: true, binding: body.shortcut},
    };
    throw new Error(route);
  },
};
(async () => {
  await definition.actions['shortcut-record']({dataset: {action: 'ask'}}, context);
  data.recorder.event = 'headset_call';
  await timers.at(-1)();
  await new Promise((resolve) => setImmediate(resolve));
  let html = definition.render({
    ...data, shortcuts: {...data.shortcuts, ask_chord: {keys: 'headset_call'}},
  }, context);
  assert.match(html, /the call button on Jabra Evolve2/);
  assert.match(html, /Jabra Evolve2 · call button/);
  data.recorder.device_name = '';
  await definition.actions['shortcut-record']({dataset: {action: 'ask'}}, context);
  data.recorder.event = 'headset_call';
  await timers.at(-1)();
  await new Promise((resolve) => setImmediate(resolve));
  html = definition.render(data, context);
  assert.match(html, /Headset call button/);
  assert.doesNotMatch(html, /undefined/);
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = run_node(script, STATIC / "settings_shortcuts.js")
        self.assertEqual(result.returncode, 0, result.stderr)


class TestShortcutRecorderDom(unittest.TestCase):
    def test_keyboard_refusal_native_queue_success_and_undo(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const listeners = {}, timers = [];
let definition, redraws = 0, nativeReads = 0;
const document = {addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); }};
const window = {
  FlowSettings: {esc: String, registerSection: (_name, value) => { definition = value; }},
  addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); },
};
const context = {
  esc: (s) => String(s), icon: () => '', C: {}, redraw: () => { redraws++; },
  run: async (fn) => { await fn(); },
  api: async (route, body) => {
    if (route === 'settings') { nativeReads++; return {recorder: {event: nativeReads === 3 ? 'mouse2' : ''}}; }
    if (route === 'settings/recorder/validate') {
      if (body.shortcut === 'alt+shift+z') return {accepted: false, code: 'flow_key'};
      if (body.shortcut === 'ctrl+alt+x') return {accepted: false, code: 'voiceover', reason: 'VoiceOver'};
      if (body.shortcut === 'mouse2') return {accepted: false, code: 'mouse_right', reason: 'right'};
      return {accepted: true, binding: body.shortcut};
    }
    if (route === 'settings/recorder') {
      if (body.undo) return {shortcuts: {chord: {keys: 'ctrl+win'}, ask_chord: {}, hotkeys: []},
        writing: {styles: []}, recorder: {undo: null}};
      assert.equal(body.action, 'dictate');
      assert.equal('force' in body, false);
      assert.notEqual(body.shortcut, 'ctrl+alt+x');
      return {shortcuts: {chord: {keys: body.shortcut}, ask_chord: {}, hotkeys: []},
        writing: {styles: []}, recorder: {undo: 'token', accepted: true, binding: body.shortcut}};
    }
    throw new Error(route);
  },
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {
  window, document, console, setInterval: (fn) => { timers.push(fn); return timers.length; },
  clearInterval: () => {}, setImmediate, navigator: {platform: 'MacIntel'},
});
const base = {shortcuts: {chord: {keys: 'ctrl+win'}, ask_chord: {}, hotkeys: []},
  writing: {styles: []}, recorder: {undo: null}};
(async () => {
  await definition.actions['shortcut-record']({dataset: {action: 'dictate'}}, context);
  assert.match(definition.render(base, context), /Hold the keys you want for Dictate/);
  assert.match(definition.render(base, context), /class="recorder listening"/);
  assert.doesNotMatch(definition.render(base, context), /Mouse side, middle and headset call buttons work too/);
  const key = (key, mods = {}) => ({key, ...mods, repeat: false,
    preventDefault() { this.prevented = true; }, stopImmediatePropagation() { this.stopped = true; }});
  listeners.keydown.at(-1)(key('Control', {ctrlKey: true}));
  let partial = definition.render(base, context);
  assert.match(partial, /Holding/);
  assert.match(partial, /class="kbd lit">⌃ control/);
  listeners.keydown.at(-1)(key('z', {altKey: true, shiftKey: true}));
  await new Promise((resolve) => setImmediate(resolve));
  base.shortcuts.hotkeys = [{action: 'paste_last', shortcut: 'shift+alt+z'}];
  assert.match(definition.render(base, context), /Paste last already uses ⌥ ⇧ Z\./);
  await definition.actions['shortcut-retry']({dataset: {}}, context);
  listeners.keydown.at(-1)(key('x', {ctrlKey: true, altKey: true}));
  await new Promise((resolve) => setImmediate(resolve));
  let html = definition.render(base, context);
  assert.match(html, /VoiceOver uses/);
  assert.doesNotMatch(html, /Use anyway/);
  assert.doesNotMatch(html, /Try other keys/);
  assert.match(html, /Try again/);
  assert.equal('shortcut-use-anyway' in definition.actions, false);
  await definition.actions['shortcut-retry']({dataset: {}}, context);
  listeners.keydown.at(-1)(key('x', {ctrlKey: true, metaKey: true}));
  await new Promise((resolve) => setImmediate(resolve));
  html = definition.render(base, context);
  assert.match(html, /Dictate is now/);
  assert.match(html, /Undo/);
  const failing = {...context, api: async () => { throw new Error("save failed"); },
    run: async (fn) => { await assert.rejects(fn(), /save failed/); }};
  await definition.actions['shortcut-undo']({dataset: {}}, failing);
  assert.match(definition.render(base, context), /Undo/);
  await definition.actions['shortcut-undo']({dataset: {}}, context);
  assert.ok(!definition.render(base, context).includes('class="recorder'));

  await definition.actions['shortcut-record']({dataset: {action: 'dictate'}}, context);
  assert.equal(nativeReads, 2, 'opening the recorder drains its own native click');
  await timers.at(-1)();
  await new Promise((resolve) => setImmediate(resolve));
  html = definition.render(base, context);
  assert.match(html, /The right button opens menus/);
  assert.match(html, /Try again/);
  await definition.actions['shortcut-retry']({dataset: {}}, context);
  assert.match(definition.render(base, context), /Hold keys, or press a mouse or headset button/);
  listeners.keydown.at(-1)(key('Escape'));
  assert.ok(!definition.render(base, context).includes('class="recorder'));
  await definition.actions['shortcut-record']({dataset: {action: 'dictate'}}, context);
  await definition.actions['shortcut-retry']({dataset: {}}, context);
  assert.match(definition.render(base, context), /class="recorder listening"/);
  listeners.keydown.at(-1)(key('Escape'));
  assert.ok(!definition.render(base, context).includes('class="recorder'));
})().catch((error) => { console.error(error); process.exit(1); });
"""
        result = run_node(script, STATIC / "settings_shortcuts.js")
        self.assertEqual(result.returncode, 0, result.stderr)


class TestShortcutRecorderStyles(unittest.TestCase):
    def test_drawn_states_responsive_focus_and_reduced_motion(self):
        css = (STATIC / "settings_shortcuts.css").read_text(encoding="utf-8")
        for text in (".recorder.listening", ".recorder.warn", ".recorder.ok",
                     "var(--waiting-tint)", "var(--needs-you-tint)", "var(--hearing-tint)",
                     ":focus-visible", "@media (max-width: 800px)",
                     "@media (prefers-reduced-motion: reduce)", "min-height: 52px",
                     "padding: 12px 16px", "line-height: 18px"):
            self.assertIn(text, css)
        self.assertNotIn("body:has(.settings-shortcut-row) .settings-dialog", css)
        self.assertNotRegex(css, r"\.settings-shortcut-row[^{}]*\{[^}]*flex-wrap: wrap")
        self.assertIn(".recorder .keys { flex-wrap: wrap;", css)
        self.assertIn(".recorder .kbd.lit { white-space: nowrap;", css)


class TestNativeButtonRecorderQueue(unittest.TestCase):
    def test_settings_exposes_supplied_recorder_device_identity(self):
        h = Pumped(self)
        h.home.hotkeys = SimpleNamespace(recorder_events=queue.Queue(), recorder_device_name="Jabra Evolve2")
        status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(page["recorder"]["device_name"], "Jabra Evolve2")

    def test_primary_buttons_reach_validation_without_dom_keyboard_events(self):
        helper = Helper("/nonexistent", own_pid=999)
        helper.keys = "ready"
        helper._line("b mouse1 17\n")
        helper._line("b mouse2 17\n")
        self.assertEqual(helper.button_events.get_nowait(), ("b", "mouse1"))
        self.assertEqual(helper.button_events.get_nowait(), ("b", "mouse2"))
        self.assertEqual(helper.recorder_events.get_nowait(), ("b", "mouse1"))
        self.assertEqual(helper.recorder_events.get_nowait(), ("b", "mouse2"))

        source = (Path(__file__).resolve().parent.parent / "native" / "flow_keys.swift").read_text()
        self.assertIn('let name = type == .leftMouseDown ? "mouse1" : "mouse2"', source)
        self.assertIn('emit("b \\(name)', source)

    @unittest.skipUnless(sys.platform == "win32", "Windows native mouse messages")
    def test_windows_primary_buttons_reach_the_same_queue(self):
        from flow.hotkey import button_event

        self.assertEqual(button_event(0x0201), ("b", "mouse1"))
        self.assertEqual(button_event(0x0204), ("b", "mouse2"))


if __name__ == "__main__":
    unittest.main()
