"""Flow.app on a Mac (docs/mac-app-plan.md, Phases 1-2): the core's end of the pipe,
the build script's bundle, and the one place Flow asks for permissions."""

import io
import plistlib
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from flow import mac_app  # noqa: E402
import build_mac_app  # noqa: E402


class FakeSurface:
    def __init__(self):
        self.session = mock.Mock(
            mode="dictate", last_handed="", failures=[], level_db=-90.0,
            provider="claude", capturing=False, talking=False, asking=False,
            activity=None, draft=mock.Mock(text=""),
            mic=mock.Mock(device_name="MacBook Pro Microphone"),
            asr=mock.Mock(loaded=True, loading=False, progress=1.0,
                          variant="v2-int8", engine="parakeet"),
        )
        self.menu_bar = False
        self.pill_wanted = False
        self.calls = []
        self.scheduled = []

    def after(self, ms, fn):
        self.scheduled.append((ms, fn))

    def _open_home(self, page="home"):
        self.calls.append("home" if page == "home" else ("home", page))

    def _paste_last(self):
        self.calls.append("paste")

    def _reopen(self):
        self.calls.append("show")

    def hide_pill(self):
        self.calls.append("hide")

    def _toggle_pin(self):
        self.calls.append("pin")

    def _pick_mode(self, mode):
        self.calls.append(("mode", mode))

    def _open_notes(self):
        self.calls.append("notes")

    def _toggle_landing(self):
        self.calls.append("draft")

    def _hide_for_hour(self):
        self.calls.append("hour")

    def _holds_here(self):
        return getattr(self, "holds_draft", False)

    def quit_app(self):
        self.calls.append("quit")


def link():
    out = io.StringIO()
    return mac_app.Link(stdin=io.StringIO(""), stdout=out), out


class OnlyUnderFlowApp(unittest.TestCase):
    """A terminal `uv run flow` is exactly what it was, and Windows never sees this."""

    def test_a_mac_started_by_flow_app(self):
        self.assertTrue(mac_app.active({"FLOW_APP": "1"}, "darwin"))

    def test_a_mac_terminal(self):
        self.assertFalse(mac_app.active({}, "darwin"))

    def test_never_on_windows(self):
        self.assertFalse(mac_app.active({"FLOW_APP": "1"}, "win32"))

    def test_startup_wires_it_only_when_active(self):
        source = (ROOT / "flow" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("app_link = mac_app.Link() if mac_app.active() else None", source)
        self.assertIn("if app_link is not None:\n            app_link.attach(surface)",
                      source)


class OpenedWhileATerminalFlowRuns(unittest.TestCase):
    """The terminal Flow keeps the lock; Flow.app must say why it closed."""

    def test_an_alert_says_what_to_do(self):
        run = mock.Mock()
        self.assertTrue(mac_app.say_already_running(run))
        argv = run.call_args.args[0]
        self.assertEqual(argv[:2], ["/usr/bin/osascript", "-e"])
        self.assertIn("Quit Flow", argv[2])
        self.assertNotIn('"', mac_app.ALREADY_RUNNING)

    def test_only_under_flow_app(self):
        source = (ROOT / "flow" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("if mac_app.active():\n                        "
                      "mac_app.say_already_running()", source)


class TheMenuBarDoesWhatThePillMenuDoes(unittest.TestCase):

    def setUp(self):
        self.link, self.out = link()
        self.surface = FakeSurface()
        self.link.attach(self.surface)

    def test_each_command_is_the_pill_menus_own(self):
        for line in ("open-home", "paste-last", "show-pill", "hide-pill", "pin",
                     "mode refine", "quit"):
            self.assertTrue(self.link.dispatch(line), line)
        self.assertEqual(self.surface.calls,
                         ["home", "paste", "show", "hide", "pin", ("mode", "refine"), "quit"])

    def test_drawn_menu_actions_use_the_existing_surface_behavior(self):
        for line in ("open-notes", "toggle-draft", "hide-hour",
                     "open-home settings"):
            self.assertTrue(self.link.dispatch(line), line)
        self.assertEqual(self.surface.calls,
                         ["notes", "draft", "hour", ("home", "settings")])

    def test_the_surface_is_told_the_menu_bar_stands_in_for_it(self):
        self.assertTrue(self.surface.menu_bar)

    def test_an_unknown_command_or_mode_does_nothing(self):
        self.assertFalse(self.link.dispatch("format-disk"))
        self.assertFalse(self.link.dispatch("mode shout"))
        self.assertEqual(self.surface.calls, [])

    def test_a_failing_command_never_takes_the_core_down(self):
        self.surface._open_home = mock.Mock(side_effect=RuntimeError("tk gone"))
        self.assertFalse(self.link.dispatch("open-home"))

    def test_the_queue_is_drained_on_the_tk_loop_and_polled_again(self):
        self.link.commands.put("show-pill")
        self.link.poll(self.surface)
        self.assertEqual(self.surface.calls, ["show"])
        self.assertEqual(len(self.surface.scheduled), 2)  # attach, then this poll

    def test_a_replaced_surface_stops_polling(self):
        old = self.surface
        self.link.attach(FakeSurface())
        before = len(old.scheduled)
        self.link.commands.put("show-pill")
        self.link.poll(old)
        self.assertEqual(old.calls, [])
        self.assertEqual(len(old.scheduled), before)

    def test_the_reader_feeds_the_queue(self):
        lk = mac_app.Link(stdin=io.StringIO("show-pill\n\nmode ask\n"), stdout=io.StringIO())
        lk._read()
        self.assertEqual([lk.commands.get_nowait(), lk.commands.get_nowait()],
                         ["show-pill", "mode ask"])

    def test_every_command_with_a_request_id_gets_ok_or_fail(self):
        self.assertTrue(self.link.dispatch("open-home#req-7"))
        self.assertEqual(self.out.getvalue().splitlines()[-1], "@flow-app ok req-7")
        self.assertFalse(self.link.dispatch("format-disk#req-8"))
        self.assertEqual(self.out.getvalue().splitlines()[-1],
                         "@flow-app fail req-8 unknown_command")
        self.surface._open_home = mock.Mock(side_effect=RuntimeError("tk gone"))
        self.assertFalse(self.link.dispatch("open-home#req-9"))
        self.assertEqual(self.out.getvalue().splitlines()[-1],
                         "@flow-app fail req-9 command_failed")

    def test_legacy_commands_without_ids_stay_fire_and_forget(self):
        self.assertTrue(self.link.dispatch("show-pill"))
        self.assertNotIn("@flow-app ok", self.out.getvalue())

    def test_a_notification_fix_can_open_the_models_page(self):
        self.assertTrue(self.link.dispatch("open-home models#fix-1"))
        self.assertEqual(self.surface.calls[-1], ("home", "models"))
        self.assertEqual(self.out.getvalue().splitlines()[-1], "@flow-app ok fix-1")


class WhatTheMenuShows(unittest.TestCase):

    def test_ready_then_mode_and_last_once_each(self):
        lk, out = link()
        s = FakeSurface()
        lk.attach(s)
        lk.report()
        lk.report()
        lines = [line for line in out.getvalue().splitlines()
                 if not line.startswith("@flow-app failure-info ")]
        import base64
        status = base64.b64encode(b"MacBook Pro Microphone \xc2\xb7 Claude Code").decode()
        self.assertEqual(lines,
                         ["@flow-app ready", "@flow-app mode dictate", "@flow-app last 0",
                          "@flow-app last-text ", "@flow-app fn 0", "@flow-app state idle",
                          "@flow-app pill 0", "@flow-app pin -", "@flow-app target -",
                          "@flow-app status " + status, "@flow-app draft 0",
                          "@flow-app health ready"])
        s.session.mode = "converse"
        s.session.last_handed = "hello"
        lk.report()
        self.assertEqual(out.getvalue().splitlines()[-3:],
                         ["@flow-app mode converse", "@flow-app last 1",
                          "@flow-app last-text aGVsbG8="])

    def test_the_icon_follows_the_mic_and_the_speaker(self):
        lk, out = link()
        s = FakeSurface()
        s.session.capturing = False
        s.session.talking = False
        lk.attach(s)
        lk.report()
        s.session.capturing = True
        lk.report()
        s.session.talking = True
        lk.report()
        s.session.capturing = s.session.talking = False
        s.pill_wanted = True
        lk.report()
        states = [l for l in out.getvalue().splitlines()
                  if l.startswith("@flow-app state") or l.startswith("@flow-app pill")]
        self.assertEqual(states, ["@flow-app state idle", "@flow-app pill 0",
                                  "@flow-app state listening", "@flow-app state speaking",
                                  "@flow-app state idle", "@flow-app pill 1"])

    def test_the_complete_menu_gets_status_last_text_and_draft_state(self):
        import base64

        lk, out = link()
        s = FakeSurface()
        s.session.last_handed = "Look at why the export job stopped"
        s.holds_draft = True
        lk.attach(s)
        with mock.patch.object(mac_app, "target_name", return_value="Terminal"):
            lk.report()
        lines = out.getvalue().splitlines()
        encoded = lambda text: base64.b64encode(text.encode()).decode()
        self.assertIn("@flow-app status " + encoded(
            "MacBook Pro Microphone · Claude Code"), lines)
        self.assertIn("@flow-app last-text " + encoded(s.session.last_handed), lines)
        self.assertIn("@flow-app draft 1", lines)

    def test_live_microphone_shows_up_in_the_menu_even_when_the_pill_is_idle(self):
        lk, out = link()
        s = FakeSurface()
        live = s.session.ask_live = mock.Mock(enabled=True, speaking=False)
        lk.attach(s)
        lk.report()
        self.assertIn("@flow-app health listening", out.getvalue().splitlines())
        self.assertEqual(mac_app.state_of(s.session), "listening")
        live.speaking = True
        lk.report()
        self.assertIn("@flow-app health working", out.getvalue().splitlines())
        self.assertEqual(mac_app.state_of(s.session), "speaking")
        live.enabled = False
        lk.report()
        self.assertIn("@flow-app health ready", out.getvalue().splitlines())

    def test_health_and_named_failures_come_from_the_shared_snapshot(self):
        lk, out = link()
        s = FakeSurface()
        s.session.failures = [{"code": "permission_off"}]
        lk.attach(s)
        lk.report()
        lines = out.getvalue().splitlines()
        self.assertIn("@flow-app health needs_you", lines)
        self.assertIn("@flow-app failure permission_off", lines)
        self.assertNotIn("@flow-app failure cli_missing", lines)
        s.session.failures = []
        s.session.capturing = True
        lk.report()
        self.assertIn("@flow-app health listening", out.getvalue().splitlines())
        self.assertIn("@flow-app fixed permission_off", out.getvalue().splitlines())

    def test_ladder_records_reach_the_native_surface_over_the_existing_pipe(self):
        import base64

        from flow.failure import CODES, ladder

        lk, out = link()
        lk.attach(FakeSurface())
        lines = out.getvalue().splitlines()
        for code in CODES:
            expected = ladder(code, True)
            prefix = f"@flow-app failure-info {code} "
            row = next(line for line in lines if line.startswith(prefix))
            parts = row.split(" ")
            sentence, label, action = parts[3], parts[4], parts[5]
            self.assertEqual(base64.b64decode(sentence).decode(), expected["sentence"])
            self.assertEqual(base64.b64decode(label).decode(), expected["fix"]["label"])
            self.assertEqual(action, expected["fix"]["action"])
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        self.assertIn("failureRecords", swift)
        self.assertIn('case "failure-info":', swift)
        self.assertNotIn('func failureInfo(_ code: String) -> (sentence: String, label: String, action: String) {\n        switch code', swift)

    def test_a_missing_agent_never_emits_a_red_health_state(self):
        lk, out = link()
        s = FakeSurface()
        s.session.provider = ""
        s.session.failures = [{"code": "cli_missing", "agent_used": True}]
        lk.attach(s)
        lk.report()
        self.assertIn("@flow-app health ready", out.getvalue().splitlines())
        self.assertIn("@flow-app failure cli_missing", out.getvalue().splitlines())

    def test_the_pin_is_reported_by_name(self):
        s = FakeSurface()
        self.assertEqual(mac_app.pinned_name(s), "-")
        s.pinned, s.pinned_name = 1508, "Google  Chrome"
        self.assertEqual(mac_app.pinned_name(s), "Google Chrome")
        s.pinned_name = ""
        self.assertEqual(mac_app.pinned_name(s), "that window")

    def test_the_launcher_offers_pin_and_unpin(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        for bit in ('"Unpin \\(pinned)"', '"Pin to \\(target.isEmpty', 'core.request("pin")',
                    'case "pin":', 'case "target":'):
            self.assertIn(bit, swift)

    def test_the_target_is_named_as_a_mac_shows_it(self):
        wm = mock.Mock()
        wm.window_pid.return_value = 42
        wm.app_names.return_value = ("Code", "com.microsoft.VSCode", "Visual Studio Code")
        import flow
        with mock.patch.object(flow, "windows_mac", wm, create=True):
            self.assertEqual(mac_app.target_name(mock.Mock(paste_target=7)),
                             "Visual Studio Code")
            wm.app_names.return_value = ("", "", "")
            self.assertEqual(mac_app.target_name(mock.Mock(paste_target=7)), "-")

    def test_a_raise_while_reporting_never_stops_the_link(self):
        lk, _out = link()
        s = FakeSurface()
        lk.attach(s)
        before = len(s.scheduled)
        with mock.patch.object(lk, "report", side_effect=RuntimeError("boom")):
            lk.poll(s)
        self.assertEqual(len(s.scheduled), before + 1)

    def test_only_a_real_true_lights_the_icon(self):
        self.assertEqual(mac_app.state_of(mock.Mock()), "idle")
        self.assertEqual(mac_app.state_of(None), "idle")

    def test_the_launcher_draws_each_state_and_offers_show_or_hide(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        for bit in ("func healthIcon(_ state: String)", "image.isTemplate = true",
                    'pillShown ? "Hide the pill" : "Show the pill"',
                    'core.request(pillShown ? "hide-pill" : "show-pill")'):
            self.assertIn(bit, swift)
        self.assertNotIn("NSImage(systemSymbolName:", swift)
        self.assertIn('item?.button?.title = ""', swift)

    def test_opening_flow_again_opens_home_not_the_pill(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        reopen = swift.split("func applicationShouldHandleReopen", 1)[1].split("func applicationWillTerminate", 1)[0]
        self.assertIn("home.bringForward()", reopen)
        self.assertIn('core.request("open-home")', reopen)
        self.assertNotIn("show-pill", reopen)

    def test_fn_is_reported_only_when_chosen(self):
        self.assertFalse(mac_app.fn_talks(None))
        self.assertFalse(mac_app.fn_talks(mock.Mock(chord=mock.Mock(mods=frozenset({"ctrl", "win"})),
                                                    fn_chord=None)))
        self.assertTrue(mac_app.fn_talks(mock.Mock(chord=mock.Mock(mods=frozenset({"fn"})),
                                                   fn_chord=None)))

    def test_the_launcher_parses_the_same_prefix(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        self.assertIn('"@flow-app "', swift)
        self.assertEqual(mac_app.PREFIX, "@flow-app ")

    def test_the_native_surface_has_five_health_states_and_the_new_pipe_lines(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        for state in ("ready", "listening", "working", "needs_you", "stopped"):
            self.assertIn(f'"{state}"', swift)
        for word in ("Ready", "Listening", "Working", "Needs you", "Stopped"):
            self.assertIn(f'"{word}"', swift)
        for line in ('case "health":', 'case "failure":', 'case "fixed":',
                     'case "ok":', 'case "fail":'):
            self.assertIn(line, swift)
        self.assertIn("NSStatusItem.variableLength", swift)
        self.assertIn("Restart dictation", swift)
        self.assertIn("Report the crash…", swift)

    def test_native_notifications_dedupe_withdraw_and_crash_supervises_at_the_decided_times(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        for bit in ("UNUserNotificationCenter", "removeDeliveredNotifications",
                    "removePendingNotificationRequests", "activeFailures",
                    "notificationCategories", "core_crashed", "CrashPolicy", "crashDates"):
            self.assertIn(bit, swift)
        legacy_state = swift.split('case "state":', 1)[1].split('case "health":', 1)[0]
        self.assertNotIn("showState", legacy_state)

    def test_an_open_home_reaches_the_supervisor_for_restart_and_report(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        self.assertIn("flow-action", swift)
        self.assertIn("coreStopped", swift)
        js = (ROOT / "flow" / "home" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("window.flowCoreStopped", js)
        self.assertIn("flow-action://restart", js)
        self.assertIn("flow-action://report", js)


class TheBundle(unittest.TestCase):

    def test_a_menu_bar_app_named_flow_that_says_why_it_wants_the_mic(self):
        info = build_mac_app.info_plist("0.8.4")
        self.assertEqual(info["CFBundleIdentifier"], "dev.samartomar.flow")
        self.assertEqual(info["CFBundleName"], "Flow")
        self.assertIs(info["LSUIElement"], True)
        self.assertIn("on this Mac", info["NSMicrophoneUsageDescription"])
        plistlib.dumps(info)

    def test_a_flow_release_does_not_cost_the_grants(self):
        # The rebuild is decided on a plist with a fixed version, so only the launcher's
        # own source or its keys change the code hash macOS knows Flow by.
        source = (ROOT / "scripts" / "build_mac_app.py").read_text(encoding="utf-8")
        self.assertIn('plistlib.dumps(info_plist("0"))', source)

    def test_the_icon_is_flows_own(self):
        png = build_mac_app.png_256(build_mac_app.ICON.read_bytes())
        self.assertIsNotNone(png)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")

    def test_packaging_syncs_cpu_support_into_the_launchers_environment(self):
        with mock.patch.object(build_mac_app.sys, "platform", "darwin"), \
                mock.patch.object(build_mac_app.subprocess, "run") as run, \
                mock.patch.object(build_mac_app, "build"):
            run.return_value.returncode = 1
            self.assertEqual(build_mac_app.main([]), 0)

        args, kwargs = run.call_args
        self.assertIn("--locked", args[0])
        self.assertIn("--inexact", args[0])  # keep installed Live and voice extras
        self.assertNotIn("--extra", args[0])  # CPU recognition is a Mac requirement
        self.assertEqual(kwargs["cwd"], ROOT)
        self.assertEqual(kwargs["env"]["UV_PROJECT_ENVIRONMENT"], str(ROOT / ".venv"))
        self.assertTrue(kwargs["check"])

    def test_it_says_so_off_a_mac(self):
        with mock.patch.object(build_mac_app.sys, "platform", "win32"), \
                mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(build_mac_app.main([]), 1)


class TheGrantsSurviveARebuild(unittest.TestCase):
    """2026-12-08: an ad-hoc rebuild left the old switch on in System Settings, doing
    nothing, and the only way out was removing Flow and adding it back."""

    def test_signed_with_flows_own_certificate_when_there_is_one(self):
        with mock.patch.object(build_mac_app, "_keychain",
                               return_value=(Path("/k.keychain-db"), "pw")), \
                mock.patch.object(build_mac_app.subprocess, "run",
                                  return_value=mock.Mock(returncode=0)):
            self.assertEqual(build_mac_app.sign_args(),
                             ["--sign", "Flow Local Signing", "--keychain",
                              str(Path("/k.keychain-db"))])

    def test_ad_hoc_only_when_it_cannot_be_made_and_says_so(self):
        err = io.StringIO()
        with mock.patch.object(build_mac_app, "_keychain", return_value=None), \
                mock.patch("sys.stderr", err):
            self.assertEqual(build_mac_app.sign_args(), ["--sign", "-"])
        self.assertIn("ask for its permissions again", err.getvalue())

    def test_the_certificate_is_for_code_signing_only(self):
        self.assertIn("extendedKeyUsage = critical, codeSigning", build_mac_app.CERT_CONFIG)
        self.assertIn("CA:false", build_mac_app.CERT_CONFIG)

    def test_the_build_signs_through_sign_args(self):
        source = (ROOT / "scripts" / "build_mac_app.py").read_text(encoding="utf-8")
        self.assertIn('["codesign", "--force", *sign_args(),', source)
        self.assertNotIn('"--sign", "-", "--identifier"', source)

    def test_a_new_build_missing_a_permission_clears_only_flows_own_entry(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        body = swift.split("func clearStaleGrants()", 1)[1].split("\nfinal class Core", 1)[0]
        self.assertIn('"/usr/bin/tccutil"', body)
        self.assertIn('["reset", service, Bundle.main.bundleIdentifier', body)
        self.assertIn("guard known != build", body)
        self.assertIn('defaults.set(false, forKey: "asked")', body)
        # Only what the last build had and this one lost: a permission the person
        # switched off stays off (review, 2026-12-09).
        self.assertIn('let lost = before.filter { !now.contains($0) }', body)
        self.assertIn('defaults.stringArray(forKey: "granted")', body)

    def test_what_is_on_is_noted_at_launch_and_at_each_menu_open(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        self.assertIn("defer { noteGranted() }", swift)
        self.assertIn("menu.removeAllItems()\n        notePermissions()", swift)

    def test_the_setup_no_longer_names_fn(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        self.assertIn("so holding Control+Command talks", swift)
        self.assertNotIn("holding Fn or", swift)

    def test_it_runs_before_deciding_whether_to_ask(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        self.assertIn("clearStaleGrants()\n        if needsAsking()", swift)


class OnlyFlowAppAsks(unittest.TestCase):
    """The request calls live in Flow.app's launcher and nowhere else, so a terminal run
    or a test never raises a dialog (`tests/test_keys_mac.TheHelperSource`)."""

    def test_the_launcher_asks_for_all_three(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        for call in ("AVCaptureDevice.requestAccess(for: .audio)",
                     "CGRequestListenEventAccess()",
                     "AXIsProcessTrustedWithOptions(options)"):
            self.assertIn(call, swift)

    def test_the_key_helper_still_only_preflights(self):
        keys = (ROOT / "native" / "flow_keys.swift").read_text(encoding="utf-8")
        code = "\n".join(line for line in keys.splitlines()
                         if not line.lstrip().startswith("//"))
        self.assertNotIn("CGRequestListenEventAccess(", code)
        self.assertNotIn("kAXTrustedCheckOptionPrompt", code)


class Split9MacAppAndBuildFixes(unittest.TestCase):
    def test_early_open_home_is_buffered_until_attach(self):
        lk, out = link()
        self.assertTrue(lk.dispatch("open-home#req-1"))
        self.assertNotIn("no_surface", out.getvalue())
        s = FakeSurface()
        lk.attach(s)
        lk.poll(s)
        self.assertEqual(s.calls, ["home"])
        self.assertIn("@flow-app ok req-1", out.getvalue().splitlines())

    def test_eof_in_read_enqueues_quit_when_active(self):
        lk = mac_app.Link(stdin=io.StringIO("show-pill\n"), stdout=io.StringIO())
        with mock.patch.object(mac_app, "active", return_value=True):
            lk._read()
        self.assertEqual([lk.commands.get_nowait(), lk.commands.get_nowait()],
                         ["show-pill", "quit"])

    def test_report_caches_target_name_and_skips_unchanged_idle_snapshots(self):
        lk, _out = link()
        s = FakeSurface()
        s.paste_target = 101
        lk.attach(s)
        with mock.patch.object(mac_app, "target_name", return_value="Terminal") as tn, \
                mock.patch("flow.snapshot.build_snapshot",
                           wraps=__import__("flow.snapshot", fromlist=["build_snapshot"]).build_snapshot) as bs:
            lk.report()
            lk.report()
            lk.report()
            self.assertEqual(tn.call_count, 1)
            self.assertEqual(bs.call_count, 1)
            s.paste_target = 202
            lk.report()
            self.assertEqual(tn.call_count, 2)
            self.assertEqual(bs.call_count, 1)
            s.session.failures = [{"code": "mic_gone"}]
            lk.report()
            self.assertEqual(bs.call_count, 2)

    def test_fingerprint_includes_icon_bytes(self):
        import tempfile

        plist = plistlib.dumps(build_mac_app.info_plist("0"))
        with tempfile.TemporaryDirectory() as tmp:
            icon = Path(tmp) / "flow.ico"
            icon.write_bytes(b"icon-a")
            with mock.patch.object(build_mac_app, "ICON", icon):
                fp1 = build_mac_app.fingerprint(plist)
                icon.write_bytes(b"icon-b")
                fp2 = build_mac_app.fingerprint(plist)
        self.assertNotEqual(fp1, fp2)

    def test_build_signs_flow_keys_writes_digests_and_respects_custom_dest(self):
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dest = tmp_path / "Custom" / "Flow.app"
            dest.parent.mkdir(parents=True)
            # Broken symlink at dest must be replaced cleanly.
            dest.symlink_to(tmp_path / "nonexistent-target")
            cfg = tmp_path / "flow-app.json"
            signed_targets = []

            def fake_run(argv, **_kw):
                if argv[0] == "xcrun" and argv[1] == "swiftc":
                    out = Path(argv[argv.index("-o") + 1])
                    out.write_bytes(b"macho-" + out.name.encode())
                    os.chmod(out, 0o755)
                elif argv[0] == "codesign":
                    ident = argv[argv.index("--identifier") + 1]
                    signed_targets.append((ident, Path(argv[-1]).name))
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(build_mac_app, "CONFIG", cfg), \
                    mock.patch.object(build_mac_app, "sign_args", return_value=["--sign", "Id"]), \
                    mock.patch.object(build_mac_app, "make_icns", return_value=None), \
                    mock.patch.object(build_mac_app.subprocess, "run", side_effect=fake_run):
                self.assertTrue(build_mac_app.build(dest, force=True))
            self.assertFalse(cfg.exists())
            self.assertFalse(dest.is_symlink())
            self.assertEqual(signed_targets, [
                ("dev.samartomar.flow.keys", "flow-keys"),
                ("dev.samartomar.flow", "Flow.app"),
            ])
            self.assertTrue((dest / "Contents" / "Resources" / "flow-keys.sha256").is_file())
            self.assertTrue((dest / "Contents" / "Resources" / "flow-keys-bin.sha256").is_file())

    def test_keychain_uses_private_permissions_and_atomic_password_write(self):
        import os
        import stat
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            signing = Path(tmp) / "signing"
            calls = []

            def fake_run(argv, **kw):
                calls.append((argv, kw))
                return mock.Mock(returncode=0)

            with mock.patch.object(build_mac_app, "SIGNING", signing), \
                    mock.patch.object(build_mac_app.subprocess, "run", side_effect=fake_run):
                got = build_mac_app._keychain()
            self.assertIsNotNone(got)
            secret = signing / "keychain-password"
            self.assertTrue(secret.is_file())
            password = secret.read_text(encoding="utf-8").strip()
            self.assertTrue(password)
            # Keychain password and PKCS#12 passphrase must never appear in argv.
            for argv, _kw in calls:
                self.assertNotIn(password, argv)
                self.assertNotIn("pass:x", argv)
                self.assertNotIn("-P", argv)
            pkcs12_calls = [c for c in calls if "pkcs12" in c[0]]
            self.assertEqual(len(pkcs12_calls), 1)
            self.assertIn("-passout", pkcs12_calls[0][0])
            self.assertIn("stdin", pkcs12_calls[0][0])
            self.assertTrue(pkcs12_calls[0][1].get("input", "").strip())
            sec_calls = [c for c in calls if c[0] == ["/usr/bin/security", "-i"]]
            self.assertEqual(len(sec_calls), 2)
            self.assertIn("create-keychain", sec_calls[0][1]["input"])
            self.assertIn("set-key-partition-list", sec_calls[1][1]["input"])
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(signing.stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(secret.stat().st_mode), 0o600)

    def test_flow_app_swift_hardening_fixes_present(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        for needle in (
            "signal(SIGPIPE, SIG_IGN)",
            "pending.removeAll()",
            "h.readabilityHandler = nil",
            "try? log?.close()",
            "await MainActor.run",
            "ProcessInfo.processInfo.systemUptime",
            "WeakScriptMessageHandler",
            "expectedOrigin",
            "isExternalWebURL",
            "action.targetFrame?.isMainFrame == true",
            "updateAccessTimer()",
            'let current = firstPart.isEmpty ? "Microphone" : firstPart',
        ):
            self.assertIn(needle, swift)

    def test_link_emit_uses_flow_app_nonce_when_set_and_backward_compatible_when_unset(self):
        plain_out = io.StringIO()
        plain = mac_app.Link(io.StringIO(), plain_out, nonce="")
        plain.emit("ready")
        self.assertEqual(plain_out.getvalue(), "@flow-app ready\n")

        nonce_out = io.StringIO()
        authed = mac_app.Link(io.StringIO(), nonce_out, nonce="0123456789abcdef0123456789abcdef")
        authed.emit("health", "ready")
        self.assertEqual(nonce_out.getvalue(), "@flow-app 0123456789abcdef0123456789abcdef health ready\n")

    def test_flow_app_swift_nonce_and_origin_lock_present(self):
        swift = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")
        for needle in (
            "SecRandomCopyBytes",
            "FLOW_APP_NONCE",
            "ipcNonce",
            "resetOrigin",
            'scheme == "http"',
            "expected.port == port",
        ):
            self.assertIn(needle, swift)


if __name__ == "__main__":
    unittest.main()
