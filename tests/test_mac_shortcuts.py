"""Mac parity, slice 2: the shortcuts, the Ask chord's tap, and VoiceOver.

Windows takes its eight shortcuts with `RegisterHotKey`; a Mac takes the same table, in
the same order, as Carbon hot keys through the helper (`keys_mac.MacShortcuts`,
decisions.md 2026-12-09). The table and its parser live in `flow.shortcuts` so both
platforms read one list. Nothing here starts the helper: it is a fake that answers.
"""

import plistlib
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import flow.keys_mac as keys_mac
from flow import shortcuts
from flow.keys_mac import Helper, MacHotkeys, MacShortcuts, system_clashes

SWIFT = Path(__file__).resolve().parent.parent / "native" / "flow_keys.swift"


class FakeHelper:
    """`Helper.ask` and `voiceover`, recorded. `taken` lists combos already owned."""

    def __init__(self, taken=(), voiceover=False):
        self.taken = {(mods, keys_mac._key_name(vk)) for mods, vk in taken}
        self.voiceover = voiceover
        self.calls: list[tuple] = []
        self.listeners: list = []
        self.keys = "ready"

    def ask(self, verb, ident, *args, timeout=None):
        self.calls.append((verb, ident, *args))
        if verb == "hotkey" and (args[0], args[1]) in self.taken:
            return "taken"
        return None


class TheTable(unittest.TestCase):
    def test_a_mac_may_write_the_mac_names(self):
        self.assertEqual(shortcuts.parse("ctrl+opt+m"), shortcuts.parse("ctrl+alt+m"))
        self.assertEqual(shortcuts.parse("cmd+shift+z"), shortcuts.parse("win+shift+z"))
        self.assertEqual(shortcuts.parse("Option+Shift+X"), shortcuts.parse("alt+shift+x"))

    def test_a_mac_names_the_same_keys_its_own_way(self):
        binding = shortcuts.DEFAULT_BINDINGS["toggle"][0]
        self.assertEqual(shortcuts.describe(*binding), "ctrl+alt+space")
        self.assertEqual(shortcuts.describe(*binding, mac=True), "ctrl+opt+space")

    @unittest.skipUnless(sys.platform == "win32", "hotkey binds user32")
    def test_hotkey_still_exports_the_table(self):
        from flow import hotkey

        self.assertIs(hotkey.DEFAULT_BINDINGS, shortcuts.DEFAULT_BINDINGS)
        self.assertIs(hotkey.parse, shortcuts.parse)


class Registering(unittest.TestCase):
    def table(self, helper, overrides=None):
        return MacShortcuts(helper, queue.Queue(), overrides)

    def test_every_action_gets_its_first_alternative(self):
        helper = FakeHelper()
        t = self.table(helper)
        t.register()
        self.assertEqual(list(t.chosen), list(shortcuts.DEFAULT_BINDINGS))
        self.assertEqual(t.chosen["toggle"], "ctrl+opt+space")
        self.assertEqual(t.chosen["paste_last"], "opt+shift+Z")
        self.assertEqual(t.chosen["rewrite"], "opt+shift+X")
        self.assertEqual(t.failed, [])
        self.assertEqual(helper.calls[0], ("hotkey", "s1", 3, "space"))

    def test_a_taken_combo_falls_to_the_next_as_on_windows(self):
        first = shortcuts.DEFAULT_BINDINGS["paste_last"][0]
        t = self.table(FakeHelper(taken={first}))
        t.register()
        self.assertEqual(t.chosen["paste_last"], "opt+shift+V")

    def test_every_alternative_taken_is_named(self):
        t = self.table(FakeHelper(taken=set(shortcuts.DEFAULT_BINDINGS["mode"])))
        t.register()
        self.assertNotIn("mode", t.chosen)
        self.assertEqual(t.failed, ["mode"])
        self.assertTrue(any("unavailable" in line for line in t.lines()))

    def test_the_profile_goes_first(self):
        t = self.table(FakeHelper(), {"quit": "ctrl+opt+shift+q"})
        t.register()
        self.assertEqual(t.chosen["quit"], "ctrl+opt+shift+Q")

    def test_a_press_is_the_action_word(self):
        t = self.table(FakeHelper())
        t.register()
        n = next(n for n, a in t._ids.items() if a == "paste_last")
        t.pressed(n)
        t.pressed(999)
        self.assertEqual(t.presses.get_nowait(), "paste_last")
        self.assertTrue(t.presses.empty())


class VoiceOver(unittest.TestCase):
    """The one drop: while VoiceOver runs, Flow's ctrl+opt shortcuts are given up."""

    def test_its_keys_are_given_up_and_the_rest_kept(self):
        t = MacShortcuts(FakeHelper(voiceover=True), queue.Queue())
        t.register()
        self.assertEqual(t.voiceover, ["toggle", "send", "cancel", "mode", "quit"])
        self.assertEqual(sorted(t.chosen), ["open_notes", "paste_last", "rewrite"])
        self.assertTrue(any("VoiceOver" in line for line in t.lines()))

    def test_they_come_back_when_it_stops(self):
        helper = FakeHelper(voiceover=True)
        t = MacShortcuts(helper, queue.Queue())
        t.register()
        helper.calls.clear()
        t.register(voiceover=False)
        self.assertEqual(len(t.chosen), len(shortcuts.DEFAULT_BINDINGS))
        self.assertEqual(t.voiceover, [])
        given_back = [c for c in helper.calls if c[0] == "unhotkey"]
        self.assertEqual(len(given_back), 3)

    def test_the_helper_saying_so_re_registers_off_the_reader_thread(self):
        helper = Helper("/nonexistent", own_pid=999)
        hotkeys = MacHotkeys(helper)
        fake = FakeHelper()
        hotkeys.shortcuts = MacShortcuts(fake, hotkeys.presses)
        hotkeys.shortcuts.register(voiceover=False)
        reader = threading.current_thread()
        seen = []
        real = hotkeys.shortcuts.register

        def register(on):
            seen.append((on, threading.current_thread() is reader))
            real(on)

        hotkeys.shortcuts.register = register
        helper._line("vo 1\n")
        for _ in range(100):
            if seen:
                break
            time.sleep(0.01)
        self.assertEqual(seen, [(True, False)])
        self.assertTrue(helper.voiceover)


class TheLines(unittest.TestCase):
    def test_h_and_vo_reach_listeners(self):
        h = Helper("/nonexistent", own_pid=999)
        got = []
        h.listeners.append(lambda kind, value: got.append((kind, value)))
        h._line("h 3\n")
        h._line("h nope\n")
        h._line("vo 1\n")
        h._line("vo 0\n")
        self.assertEqual(got, [("h", 3), ("vo", True), ("vo", False)])

    def test_a_press_reaches_the_queue_not_the_hook(self):
        helper = Helper("/nonexistent", own_pid=999)
        helper._line("keys ready\n")
        hotkeys = MacHotkeys(helper)
        hotkeys.shortcuts = MacShortcuts(FakeHelper(), hotkeys.presses)
        hotkeys.shortcuts.register(voiceover=False)
        n = next(n for n, a in hotkeys.shortcuts._ids.items() if a == "send")
        helper._line(f"h {n}\n")
        self.assertEqual(hotkeys.drain(), ["send"])
        self.assertFalse(hotkeys.hook.touched)

    def test_ask_writes_one_line_and_waits_for_its_answer(self):
        helper = Helper("/nonexistent", own_pid=999)
        written = []

        class Pipe:
            def write(self, text):
                written.append(text)
                helper._line("no s4 taken\n")

            def flush(self):
                pass

        helper.proc = mock.Mock(stdin=Pipe(), poll=mock.Mock(return_value=None))
        self.assertEqual(helper.ask("hotkey", "s4", 3, "m"), "taken")
        self.assertEqual(written, ["hotkey s4 3 m\n"])


class Clashes(unittest.TestCase):
    """macOS's Input Sources shortcuts, which a Flow shortcut may share keys with."""

    def plist(self, enabled):
        d = tempfile.mkdtemp()
        path = Path(d) / "symbolic.plist"
        with open(path, "wb") as f:
            plistlib.dump({"AppleSymbolicHotKeys": {
                "61": {"enabled": enabled,
                       "value": {"type": "standard", "parameters": [32, 49, 786432]}}}}, f)
        return path

    def test_hands_free_and_next_input_source_are_the_same_keys(self):
        chosen = {"toggle": shortcuts.DEFAULT_BINDINGS["toggle"][0]}
        got = system_clashes(chosen, self.plist(True))
        self.assertIn("toggle", got)
        self.assertIn("Input Sources", got["toggle"])

    def test_switched_off_is_no_clash(self):
        chosen = {"toggle": shortcuts.DEFAULT_BINDINGS["toggle"][0]}
        self.assertEqual(system_clashes(chosen, self.plist(False)), {})

    def test_no_file_is_no_clash(self):
        self.assertEqual(system_clashes({"toggle": (3, 32)}, Path("/nonexistent")), {})


class TheStartup(unittest.TestCase):
    class Profile:
        chord = "ctrl+win"
        ask_chord = "ctrl+alt+win"
        gesture = "hold"
        hotkeys = {}
        faults = ()

    def start(self, status="ready"):
        said = []
        helper = mock.Mock()
        helper.start.return_value = status
        helper.voiceover = False
        helper.ask.return_value = None
        helper.keys = status
        with mock.patch("flow.audio.mac_host_app", return_value=""), \
                mock.patch.object(keys_mac, "system_clashes", return_value={}):
            hotkeys, _helper = keys_mac.start(
                self.Profile(), said.append, helper_factory=mock.Mock(return_value=helper),
                builder=lambda on_compile=None: Path("/bin/flow-keys"))
        return hotkeys, said

    def test_the_hotkey_block_is_said_in_windows_shape(self):
        hotkeys, said = self.start()
        self.assertIn("hotkey  toggle   ctrl+opt+space", said)
        self.assertIn("hotkey  quit     ctrl+opt+Q", said)
        self.assertEqual(hotkeys.chosen["paste_last"], "opt+shift+Z")

    def test_shortcuts_need_no_input_monitoring(self):
        hotkeys, said = self.start("denied")
        self.assertIsNotNone(hotkeys)
        self.assertIsNone(hotkeys.chord)
        self.assertIsNone(hotkeys.hook)
        self.assertIn("quit", hotkeys.chosen)
        self.assertTrue(any("Input Monitoring" in line for line in said))


class TheHelperSource(unittest.TestCase):
    def setUp(self):
        self.src = SWIFT.read_text(encoding="utf-8")

    def test_shortcuts_are_carbon_hot_keys_on_an_application_loop(self):
        self.assertIn("RegisterEventHotKey", self.src)
        self.assertIn("app.run()", self.src)
        self.assertIn(".prohibited", self.src)

    def test_the_tap_stays_listen_only(self):
        self.assertIn("options: .listenOnly", self.src)
        self.assertNotIn("options: .defaultTap", self.src)

    def test_it_says_when_voiceover_changes(self):
        self.assertIn("isVoiceOverEnabled", self.src)
        self.assertIn('emit("vo ', self.src)


class TheBundledHelper(unittest.TestCase):
    """Mac parity slice 3: Flow.app carries the helper, trusted only under Flow.app by
    source and binary hashes."""

    def make(self, matches=True, bin_matches=None):
        import hashlib
        import os

        root = Path(tempfile.mkdtemp())
        (root / "MacOS").mkdir()
        (root / "Resources").mkdir()
        binary = root / "MacOS" / "flow-keys"
        binary.write_text("#!/bin/sh\n")
        os.chmod(binary, 0o755)
        source = root / "flow_keys.swift"
        source.write_text("// helper\n")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        (root / "Resources" / "flow-keys.sha256").write_text(
            (digest if matches else "0" * 64) + "\n")
        if bin_matches is not None:
            bin_digest = hashlib.sha256(binary.read_bytes()).hexdigest()
            (root / "Resources" / "flow-keys-bin.sha256").write_text(
                (bin_digest if bin_matches else "f" * 64) + "\n")
        return binary, source

    def test_the_apps_copy_is_used_when_it_matches(self):
        binary, source = self.make(bin_matches=True)
        with mock.patch.dict("os.environ", {"FLOW_KEYS": str(binary), "FLOW_APP": "1"}), \
                mock.patch("flow.mac_app.sys.platform", "darwin"):
            self.assertEqual(keys_mac.bundled(source), binary)

    def test_source_hash_only_bundle_stays_compatible(self):
        binary, source = self.make(bin_matches=None)
        with mock.patch.dict("os.environ", {"FLOW_KEYS": str(binary), "FLOW_APP": "1"}), \
                mock.patch("flow.mac_app.sys.platform", "darwin"):
            self.assertEqual(keys_mac.bundled(source), binary)

    def test_a_tampered_binary_digest_is_rejected(self):
        binary, source = self.make(matches=True, bin_matches=False)
        with mock.patch.dict("os.environ", {"FLOW_KEYS": str(binary), "FLOW_APP": "1"}), \
                mock.patch("flow.mac_app.sys.platform", "darwin"):
            self.assertIsNone(keys_mac.bundled(source))

    def test_a_stale_copy_is_not(self):
        binary, source = self.make(matches=False)
        with mock.patch.dict("os.environ", {"FLOW_KEYS": str(binary), "FLOW_APP": "1"}), \
                mock.patch("flow.mac_app.sys.platform", "darwin"):
            self.assertIsNone(keys_mac.bundled(source))

    def test_ignored_when_not_started_by_flow_app(self):
        binary, source = self.make(bin_matches=True)
        with mock.patch.dict("os.environ", {"FLOW_KEYS": str(binary)}, clear=True):
            self.assertIsNone(keys_mac.bundled(source))

    def test_outside_flow_app_there_is_none(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(keys_mac.bundled())


class OnePressCapture(unittest.TestCase):
    def test_mac_capture_keys_fall_back_when_already_taken(self):
        helper = FakeHelper(taken=[(shortcuts.MOD_CONTROL, ord("1"))])
        table = MacShortcuts(helper, queue.Queue(), bindings=shortcuts.mac_bindings({}))
        table.register()
        self.assertEqual(table.chosen["refine_once"], "ctrl+shift+1")
        self.assertEqual(table.chosen["ask_once"], "ctrl+2")
        self.assertNotIn("ask_once", shortcuts.DEFAULT_BINDINGS)

    def test_recorder_reserves_capture_keys_on_mac(self):
        from flow.recorder import validate
        self.assertEqual(validate("ctrl+2", platform="darwin")["code"], "flow_key")

    def test_capture_keys_borrow_the_capsule_and_stop_on_second_press(self):
        from flow.session import REFINE, CONVERSE, DICTATE, State
        from test_ui_compact import pill
        for action, mode in [("refine_once", REFINE), ("ask_once", CONVERSE)]:
            p = pill(State.LISTENING, mode=DICTATE, panel_flows=False)
            p.session.toggle_mode.side_effect = lambda to=None: setattr(p.session, "mode", to)
            p.hotkeys = mock.Mock()
            p.hotkeys.drain.return_value = [action]
            p._drain_hotkeys()
            self.assertEqual(p.session.mode, mode)
            p.session.talk_start.assert_called_once()
            p._drain_hotkeys()
            p.session.talk_end.assert_called_once()


if __name__ == "__main__":
    unittest.main()
