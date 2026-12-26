import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_home import Pumped


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


def run_script(body: str) -> subprocess.CompletedProcess:
    script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const sections = {};
const modalCalls = [], confirmCalls = [], clipboardWrites = [];
const window = {
  FlowSettings: {
    esc: (value) => String(value ?? '').replace(/[&<>"']/g, (character) =>
      ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[character]),
    registerSection: (name, definition) => { sections[name] = definition; },
    valueRow: ({name, value, detail = '', action = '', actionValue = ''}) =>
      `<div class="settings-value-row"><span>${name}</span><span>${value}${detail}</span>` +
      `${action ? `<button data-act="${action}" data-value="${actionValue}">Change</button>` : ''}</div>`,
    switchRow: ({name, value, on, action}) =>
      `<button role="switch" aria-checked="${on}" data-act="${action}">${name} ${value} ${on ? 'On' : 'Off'}</button>`,
    modal: (options) => { modalCalls.push(options); },
    confirm: (options) => { confirmCalls.push(options); },
    toast: () => {},
  },
};
const listeners = {};
const bodyClasses = new Set();
const document = {documentElement: {dataset: {}, style: {}}, body: {style: {}, classList: {
  toggle: (name, force) => { if (force) bodyClasses.add(name); else bodyClasses.delete(name); },
  contains: (name) => bodyClasses.has(name),
}}, querySelector: () => null,
  addEventListener: (name, handler) => { (listeners[name] ||= []).push(handler); }};
const stored = {};
const localStorage = {getItem: (key) => stored[key] ?? null, setItem: (key, value) => { stored[key] = value; }};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {
  window, document, localStorage, console, setTimeout, clearTimeout,
  navigator: {clipboard: {writeText: async (text) => { clipboardWrites.push(text); }}},
});
const context = {profile: {state: {}, refresh: async () => {}, identity: () => "", syncLabel: () => "Not synced yet"},
  esc: (value) => String(value), C: {}, redraw: () => {}, toast: () => {}};
""" + body
    return subprocess.run(
        ["node", "-e", script, str(STATIC / "settings_mac_data.js")],
        capture_output=True, text=True, timeout=10,
    )


class TestThisMacDom(unittest.TestCase):
    def test_drawn_controls_live_in_this_mac(self):
        result = run_script(r"""
const html = sections.mac.render({
  this_mac: {open_at_login: true, ignored_apps: ['1password', 'keychain access'],
    pause_media: true, sounds: false},
  theme: 'system', updates: {version: '0.9.2', ready: null},
}, context);
for (const label of ['Open at login', 'Apps Flow ignores', 'Pause media', 'Sounds',
    'Look', 'Text size', 'Updates']) assert.match(html, new RegExp(label));
assert.match(html, /1Password, Keychain Access/);
assert.match(html, /Light/);
assert.match(html, /Dark/);
assert.match(html, /Match the system/);
assert.match(html, /100%/);
assert.match(html, /data-act="mac-text-size-open"/);
assert.doesNotMatch(html, /data-act="mac-text-size" data-value="200"/);
assert.match(html, /Check now/);
assert.equal((html.match(/role="switch"/g) || []).length, 3);
for (const HERE of ['this Mac', 'this PC']) {
  const html = sections.data.render({}, {...context, HERE});
  assert.ok(html.includes('What leaves ' + HERE));
}
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_theme_applies_now_persists_and_rolls_back_a_failed_save(self):
        result = run_script(r"""
(async () => {
  const events = [];
  let theme = 'light';
  window.flowTheme = {current: () => theme, apply: (value) => { theme = value; events.push(`apply:${value}`); }};
  context.run = (operation) => operation();
  context.current = () => 'settings';
  context.fetchPage = () => { events.push('refresh'); };
  context.api = async (path, body) => { events.push(`api:${path}:${body.theme}`); };
  await sections.mac.actions['mac-theme']({dataset: {value: 'dark'}}, context);
  assert.deepEqual(events, ['apply:dark', 'api:settings/theme:dark', 'refresh']);
  context.api = async () => { throw new Error('offline'); };
  await assert.rejects(sections.mac.actions['mac-theme']({dataset: {value: 'system'}}, context), /offline/);
  assert.equal(theme, 'dark', 'the last saved theme is restored');
})().catch((error) => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_switches_and_ignored_apps_save_through_the_api(self):
        result = run_script(r"""
(async () => {
  const calls = [];
  context.run = (operation) => operation();
  context.api = async (path, body) => { calls.push({path, body}); return {saved: true}; };
  const off = {getAttribute: (name) => name === 'aria-checked' ? 'false' : null};
  await sections.mac.actions['mac-login'](off, context);
  await sections.mac.actions['mac-pause-media'](off, context);
  await sections.mac.actions['mac-sounds'](off, context);
  let focused = false;
  const input = {value: '1Password, Keychain Access', focus: () => { focused = true; }};
  document.querySelector = (selector) => selector === '#mac-ignored-apps' ? input : null;
  sections.mac.actions['mac-ignored-apps']({dataset: {value: '1password'}}, context);
  assert.equal(modalCalls.length, 1);
  assert.match(modalCalls[0].body, /1password/);
  await Promise.resolve();
  assert.equal(focused, true);
  listeners.input[0]({target: {id: 'mac-ignored-apps', value: input.value}});
  document.querySelector = () => null;
  await modalCalls[0].onConfirm();
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [
    {path: 'settings/this-mac', body: {open_at_login: true}},
    {path: 'settings/this-mac', body: {pause_media: true}},
    {path: 'settings/this-mac', body: {sounds: true}},
    {path: 'settings/this-mac', body: {ignored_apps: ['1Password', 'Keychain Access']}},
  ]);
})().catch((error) => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_report_is_fully_previewed_before_copy_and_start_over_confirms(self):
        result = run_script(r"""
(async () => {
  const calls = [];
  const report = 'Flow setup report\n<full> & complete';
  context.run = (operation) => operation();
  context.api = async (path, body) => {
    calls.push({path, body});
    return path === 'settings/report-preview' ? {text: report} : {ok: true};
  };
  await sections.data.actions['data-report-preview']({}, context);
  assert.deepEqual(clipboardWrites, []);
  assert.equal(modalCalls.length, 1);
  assert.equal(modalCalls[0].confirmLabel, 'Copy');
  assert.match(modalCalls[0].body, /&lt;full&gt; &amp; complete/);
  await modalCalls[0].onConfirm();
  assert.deepEqual(clipboardWrites, [report]);
  sections.data.actions['data-start-over']({}, context);
  assert.equal(confirmCalls.length, 1);
  assert.equal(calls.filter((call) => call.body.start_over).length, 0);
  await confirmCalls[0].onConfirm();
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1))), {path: 'settings/this-mac',
    body: {start_over: true, confirmation: 'START OVER'}});
})().catch((error) => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_history_and_egress_use_real_receipt_and_confirm_deletion(self):
        result = run_script(r"""
(async () => {
  const calls = [];
  context.run = (operation) => operation();
  context.current = () => 'settings';
  context.fetchPage = () => { calls.push({path: 'refresh'}); return {settings: true}; };
  context.api = async (path, body) => {
    calls.push({path, body});
    if (path === 'home/receipt') return {sentence: 'Your audio never left this Mac. 1 text went to Claude Code.',
      items: [{agent: 'Claude Code', text: '<private>'}]};
    return {ok: true};
  };
  await sections.data.actions['data-egress']({}, context);
  assert.match(modalCalls[0].body, /1 text went to Claude Code/);
  assert.match(modalCalls[0].body, /&lt;private&gt;/);
  sections.data.actions['data-history']({dataset: {value: 'keep:30'}}, context);
  document.querySelector = (selector) => selector === '#data-history-choice' ? {value: 'off', focus: () => {}} : null;
  listeners.change[0]({target: {id: 'data-history-choice', value: 'off'}});
  document.querySelector = () => null;
  await modalCalls[1].onConfirm();
  assert.equal(confirmCalls.length, 1);
  assert.equal(calls.filter((call) => call.path === 'history/choice').length, 0);
  await confirmCalls[0].onConfirm();
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-2))), {path: 'history/choice', body: {choice: 'off'}});
  assert.deepEqual(calls.at(-1), {path: 'refresh'});
})().catch((error) => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_update_available_and_check_now_drive_honest_update_actions(self):
        result = run_script(r"""
(async () => {
  const ready = sections.mac.render({this_mac: {}, updates: {version: '0.9.2', ready: '0.9.3'}}, context);
  assert.match(ready, /Flow 0.9.3 is available/);
  assert.doesNotMatch(ready, /Restart to update/);
  assert.doesNotMatch(ready, /Restarting waits/);
  assert.match(ready, /Download and install the update to use it\./);
  assert.equal('mac-restart-update' in sections.mac.actions, false);
  const calls = [];
  context.run = (operation) => operation();
  context.current = () => 'settings';
  context.fetchPage = () => { calls.push({path: 'refresh'}); return {settings: true}; };
  context.api = async (path, body) => {
    calls.push({path, body});
    if (body.download) return {line: 'Opened the Flow 0.9.3 download page', ran: true};
    return path === 'update' ? {line: 'Flow 0.9.2 is the newest release', ran: true} : {ok: true};
  };
  document.querySelector = () => null;
  await sections.mac.actions['mac-check-update']({}, context);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), {path: 'update', body: {}});
  assert.match(sections.mac.render({this_mac: {}, updates: {version: '0.9.2'}}, context),
    /Flow 0.9.2 is the newest release/);
  await sections.mac.actions['mac-download-update']({}, context);
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-2))), {path: 'update', body: {download: true}});
  assert.match(sections.mac.render({this_mac: {}, updates: {version: '0.9.2', ready: '0.9.3'}}, context),
    /Opened the Flow 0.9.3 download page/);
})().catch((error) => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_text_size_uses_csp_safe_stylesheet_classes(self):
        result = run_script(r"""
sections.mac.actions['mac-text-size']({dataset: {value: '200'}}, context);
assert.equal(document.body.classList.contains('flow-text-size-200'), true);
assert.equal(document.body.style.zoom, undefined);
sections.mac.actions['mac-text-size']({dataset: {value: '100'}}, context);
assert.equal(document.body.classList.contains('flow-text-size-200'), false);
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_text_size_is_100_or_200_and_survives_reload(self):
        result = run_script(r"""
(async () => {
  assert.equal(document.body.classList.contains('flow-text-size-200'), false);
  document.querySelector = () => ({focus: () => {}});
  sections.mac.actions['mac-text-size-open']({}, context);
  assert.match(modalCalls[0].body, /100%/);
  assert.match(modalCalls[0].body, /200%/);
  listeners.change[0]({target: {id: 'mac-text-size-choice', value: '200'}});
  document.querySelector = () => null;
  await modalCalls[0].onConfirm();
  assert.equal(document.body.classList.contains('flow-text-size-200'), true);
  assert.equal(stored['flow-text-size'], '200');
  const html = sections.mac.render({this_mac: {}, updates: {}}, context);
  assert.match(html, /200%/);
  assert.match(html, /data-act="mac-text-size-open"/);
  assert.throws(() => sections.mac.actions['mac-text-size']({dataset: {value: '150'}}, context), /100 or 200/);
  assert.equal(document.body.classList.contains('flow-text-size-200'), true);
})().catch((error) => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result.returncode, 0, result.stderr)


class TestMacDataLayout(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("playwright") and importlib.util.find_spec("PIL"),
                         "Browser tests need Playwright and Pillow")
    def test_theme_changes_recolour_settings_and_recorder_without_reload(self):
        from playwright.sync_api import sync_playwright

        from flow.home import demo
        from scripts.home_reel import _channel

        home, _session = demo.build()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=_channel(), headless=True)
                page = browser.new_page(color_scheme="dark")
                page.goto(home.url("settings"))
                page.locator('[data-settings-nav="mac"]').click()

                def verify(selector):
                    stroke, expected = page.locator(selector).first.evaluate("""el => {
                        const probe = document.createElement('span');
                        probe.style.color = 'var(--ink-3)';
                        document.body.append(probe);
                        const color = getComputedStyle(probe).color;
                        probe.remove();
                        return [getComputedStyle(el).stroke, color];
                    }""")
                    self.assertEqual(stroke, expected)
                    return stroke

                close = '[data-act="settings-close"] svg'
                colours = {}
                for theme in ("light", "dark", "system"):
                    button = f'[data-act="mac-theme"][data-value="{theme}"]'
                    page.locator(button).click()
                    page.locator(button + '[aria-pressed="true"]').wait_for()
                    colours[theme] = verify(close)
                    verify('[data-settings-nav="shortcuts"] svg')
                self.assertNotEqual(colours["light"], colours["dark"])
                self.assertEqual(colours["dark"], colours["system"])

                page.locator('[data-settings-nav="shortcuts"]').click()
                page.locator('[data-shortcut-row="dictate"] button').click()
                verify('.settings-recorder-icon svg')
                page.emulate_media(color_scheme="light")
                page.wait_for_function("() => matchMedia('(prefers-color-scheme: light)').matches")
                page.evaluate("new Promise(resolve => requestAnimationFrame(() => resolve()))")
                self.assertEqual(verify(close), colours["light"])
                verify('.settings-recorder-icon svg')
                browser.close()
        finally:
            home.close()

    def test_zoomed_dialog_uses_the_available_viewport(self):
        css = (STATIC / "settings.css").read_text(encoding="utf-8")
        zoomed = css.split('html[data-flow-text-size="200"] .settings-dialog {', 1)[1].split("}", 1)[0]
        self.assertIn("width: 100%", zoomed)
        self.assertIn("height: 100%", zoomed)
        self.assertIn("max-width: 100%", zoomed)
        self.assertIn("max-height: 100%", zoomed)

    def test_compact_zoom_rows_keep_values_and_controls_readable(self):
        css = (STATIC / "settings.css").read_text(encoding="utf-8")
        compact = css.split("@media (max-width: 1100px)", 1)[1]
        self.assertIn('html[data-flow-text-size="200"] .settings-dialog', compact)
        self.assertIn('html[data-flow-text-size="200"] .settings-value-row', compact)
        self.assertIn("grid-template-columns: minmax(104px, .8fr) minmax(0, 1.2fr)", compact)
        self.assertIn("grid-column: 2", compact)

    def test_theme_has_one_home_and_long_dialog_content_is_scrollable(self):
        css = (STATIC / "settings_mac_data.css").read_text(encoding="utf-8")
        self.assertIn(".appearance { display: none; }", css)
        self.assertIn(".settings-report-preview", css)
        self.assertIn("overflow: auto", css)
        self.assertIn(".settings-egress-list", css)
        self.assertIn(".settings-modal .btn-danger", css)
        self.assertIn("@media (max-width: 700px)", css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)


class TestThisMacApi(unittest.TestCase):
    def test_open_at_login_uses_a_persistent_launch_agent(self):
        h = Pumped(self)
        completed = subprocess.CompletedProcess([], 0, "", "")
        mac = SimpleNamespace(platform="darwin", executable=sys.executable)
        with mock.patch("flow.home.services.settings_mac_data.sys", mac), \
                mock.patch("flow.home.services.settings_mac_data.os.getuid", return_value=501, create=True), \
                mock.patch("flow.home.services.settings_mac_data.Path.home",
                        return_value=Path(h.folder)), \
                mock.patch("flow.mic_volume.get_input_volume", return_value=None), \
                mock.patch("flow.home.services.settings_mac_data.subprocess.run",
                           return_value=completed) as run:
            status, page = h.call("POST", "/api/settings/this-mac", {"open_at_login": True})
            self.assertEqual(status, 200)
            self.assertTrue(page["this_mac"]["open_at_login"])
            agent = Path(h.folder) / "Library" / "LaunchAgents" / "com.samartomar.flow.plist"
            self.assertTrue(agent.is_file())
            self.assertEqual(run.call_args.args[0][:2], ["/bin/launchctl", "bootstrap"])
            status, page = h.call("POST", "/api/settings/this-mac", {"open_at_login": False})
            self.assertEqual(status, 200)
            self.assertFalse(page["this_mac"]["open_at_login"])
            self.assertFalse(agent.exists())
            self.assertEqual(run.call_args.args[0][:2], ["/bin/launchctl", "bootout"])
            status, error = h.call("POST", "/api/settings/this-mac", {"open_at_login": "yes"})
            self.assertEqual(status, 400)
            self.assertIn("true or false", error["error"])

    def test_disable_open_at_login_unlinks_plist_when_launchctl_says_not_loaded(self):
        h = Pumped(self)
        mac = SimpleNamespace(platform="darwin", executable=sys.executable)
        not_loaded = subprocess.CompletedProcess([], 5, "", "Boot-out failed: 5: Input/output error")
        with mock.patch("flow.home.services.settings_mac_data.sys", mac), \
                mock.patch("flow.home.services.settings_mac_data.os.getuid", return_value=501, create=True), \
                mock.patch("flow.home.services.settings_mac_data.Path.home", return_value=Path(h.folder)), \
                mock.patch("flow.home.services.settings_mac_data.subprocess.run", return_value=not_loaded):
            agent = Path(h.folder) / "Library" / "LaunchAgents" / "com.samartomar.flow.plist"
            agent.parent.mkdir(parents=True, exist_ok=True)
            agent.write_text("plist", encoding="utf-8")
            status, page = h.call("POST", "/api/settings/this-mac", {"open_at_login": False})
            self.assertEqual(status, 200)
            self.assertFalse(page["this_mac"]["open_at_login"])
            self.assertFalse(agent.exists())

    def test_windows_command_prefers_pythonw_when_unfrozen(self):
        from flow.home.services import settings_mac_data as mac_data

        exe = r"C:\venv\Scripts\python.exe" if sys.platform == "win32" else "/venv/Scripts/python.exe"
        fake_sys = SimpleNamespace(frozen=False, executable=exe)
        with mock.patch.object(mac_data, "sys", fake_sys), \
                mock.patch("flow.home.services.settings_mac_data.Path.is_file", return_value=True):
            cmd = mac_data._windows_command()
        self.assertIn("pythonw.exe", cmd)

    def test_windows_open_at_login_uses_the_per_user_run_key(self):
        h = Pumped(self)
        values = {}

        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        def query(_key, name):
            if name not in values:
                raise FileNotFoundError(name)
            return values[name], 1

        def delete(_key, name):
            if name not in values:
                raise FileNotFoundError(name)
            del values[name]

        winreg = SimpleNamespace(
            HKEY_CURRENT_USER=object(), REG_SZ=1,
            OpenKey=mock.Mock(return_value=Key()), CreateKey=mock.Mock(return_value=Key()),
            QueryValueEx=mock.Mock(side_effect=query),
            SetValueEx=mock.Mock(side_effect=lambda _key, name, _reserved, _kind, value:
                                 values.__setitem__(name, value)),
            DeleteValue=mock.Mock(side_effect=delete),
        )
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"winreg": winreg}), \
                mock.patch("flow.home.services.settings._api.available", return_value=[]):
            status, page = h.call("POST", "/api/settings/this-mac", {"open_at_login": True})
            self.assertEqual(status, 200)
            self.assertTrue(page["this_mac"]["open_at_login"])
            exe = Path(sys.executable)
            pythonw = exe.with_name("pythonw.exe")
            expected_exe = (str(pythonw)
                            if exe.name.lower() == "python.exe" and pythonw.is_file()
                            else sys.executable)
            expected = subprocess.list2cmdline([expected_exe, "-m", "flow"])
            self.assertEqual(values, {"com.samartomar.flow": expected})
            winreg.CreateKey.assert_called_with(
                winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run")
            status, page = h.call("POST", "/api/settings/this-mac", {"open_at_login": False})
            self.assertEqual(status, 200)
            self.assertFalse(page["this_mac"]["open_at_login"])
            self.assertEqual(values, {})

    def test_legacy_update_restart_preserves_held_key_safety_without_faking_an_install(self):
        h = Pumped(self)
        h.home.update_ready = "1.2.3"
        with mock.patch("flow.ui.modifiers_held", return_value=True) as held, \
                mock.patch.object(h.home.api, "failure_fix", return_value={"ok": True}) as restart:
            status, error = h.call("POST", "/api/settings/this-mac", {"restart_update": True})
            self.assertEqual(status, 409)
            self.assertIn("let go", error["error"])
            restart.assert_not_called()
            held.assert_called_once_with(h.home.hotkeys)
            held.return_value = False
            status, error = h.call("POST", "/api/settings/this-mac", {"restart_update": True})
            self.assertEqual(status, 409)
            self.assertIn("Download", error["error"])
            restart.assert_not_called()

    def test_download_opens_the_real_update_destination_without_restart(self):
        h = Pumped(self)
        h.home.update_ready = "1.2.3"
        with mock.patch("flow.version.where_to_update",
                        return_value="https://github.com/samartomar/flow/releases"), \
                mock.patch("webbrowser.open", return_value=True) as opened, \
                mock.patch.object(h.home.api, "failure_fix") as restart:
            status, result = h.call("POST", "/api/update", {"download": True})
            self.assertEqual(status, 200)
            self.assertIn("download page", result["line"])
            opened.assert_called_once_with("https://github.com/samartomar/flow/releases")
            restart.assert_not_called()

    def test_download_uses_the_version_services_ready_state_and_checkout_instructions(self):
        h = Pumped(self)
        with mock.patch("flow.home.services.settings._update_ready", return_value="1.2.3"), \
                mock.patch("flow.version.where_to_update",
                           return_value="on a Mac, update the checkout: git pull, then uv sync"), \
                mock.patch("webbrowser.open") as opened:
            status, result = h.call("POST", "/api/update", {"download": True})
            self.assertEqual(status, 200)
            self.assertEqual(result["line"], "on a Mac, update the checkout: git pull, then uv sync")
            opened.assert_not_called()

    def test_start_over_requires_confirmation_and_forgets_only_personal_learning(self):
        h = Pumped(self)
        h.profile.history = "keep"
        h.session.history.add("dictated", "private words")
        h.session.history.flush()
        from flow import snippets
        h.home.lexicon_path.write_text("cue -> queue\n", encoding="utf-8")
        snippets.change(h.home.lexicon_path, {"action":"add", "phrase":"my name", "text":"Alex"})
        h.profile.record_calibration(-60.0, -30.0, 0.8)
        h.profile.pairs["cue -> queue"] = 2
        h.session.recent.append(("dictated", "private words"))
        h.session.egress = [{"text": "private words"}]
        status, _error = h.call("POST", "/api/settings/this-mac", {"start_over": True})
        self.assertEqual(status, 400)
        self.assertTrue(h.home.lexicon_path.exists())
        self.assertTrue(snippets.path_for(h.home.lexicon_path).exists())
        status, page = h.call("POST", "/api/settings/this-mac", {
            "start_over": True, "confirmation": "START OVER"})
        self.assertEqual(status, 200)
        self.assertEqual(page["history"]["choice"], "off")
        self.assertFalse(h.home.lexicon_path.exists())
        self.assertFalse(snippets.path_for(h.home.lexicon_path).exists())
        self.assertFalse(h.profile.calibrated)
        self.assertFalse(h.profile.pairs)
        self.assertFalse(h.session.recent)
        self.assertFalse(h.session.egress)
        self.assertEqual(h.profile.theme, "light")
        h.profile.load()
        self.assertEqual(h.profile.history, "off")
        self.assertFalse(h.profile.calibrated)

    def test_sec23_start_over_wipes_sync_baselines_and_imports_safely(self):
        h = Pumped(self)
        sync_dir = h.folder / "sync"
        sync_dir.mkdir(parents=True, exist_ok=True)
        offline_imp = sync_dir / "offline.import.json"
        acct_imp = sync_dir / ("a" * 64 + ".import.json")
        baseline = sync_dir / ("b" * 64 + ".json")
        unrelated = sync_dir / "keep-me.txt"
        for p in (offline_imp, acct_imp, baseline, unrelated):
            p.write_text("x", encoding="utf-8")
        status, _ = h.call("POST", "/api/settings/this-mac", {
            "start_over": True, "confirmation": "START OVER"})
        self.assertEqual(status, 200)
        self.assertFalse(offline_imp.exists())
        self.assertFalse(acct_imp.exists())
        self.assertFalse(baseline.exists())
        self.assertTrue(unrelated.exists())

    def test_sec27_open_at_login_error_does_not_leak_stderr(self):
        h = Pumped(self)
        mac = SimpleNamespace(platform="darwin", executable=sys.executable)
        failed = subprocess.CompletedProcess([], 2, "", "/Users/alice/secret/launchctl-detail")
        with mock.patch("flow.home.services.settings_mac_data.sys", mac), \
                mock.patch("flow.home.services.settings_mac_data.os.getuid", return_value=501, create=True), \
                mock.patch("flow.home.services.settings_mac_data.Path.home", return_value=Path(h.folder)), \
                mock.patch("flow.home.services.settings_mac_data.subprocess.run", return_value=failed):
            status, body = h.call("POST", "/api/settings/this-mac", {"open_at_login": True})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "could not change Open at login")


if __name__ == "__main__":
    unittest.main()
