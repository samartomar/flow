"""Mouse-side, middle and headset holds through the native key-helper seams."""

import queue
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow.buttons import ButtonHold, button_hold  # noqa: E402
from flow.keys_mac import Helper, MacHotkeys  # noqa: E402


class TestButtonHolds(unittest.TestCase):
    def drain(self, presses):
        out = []
        while not presses.empty():
            out.append(presses.get_nowait())
        return out

    def test_mouse_and_headset_buttons_hold_dictate_or_ask(self):
        for button, action, end in (("mouse4", "talk", "talk-end"),
                                    ("headset_call", "ask", "ask-end")):
            with self.subTest(button=button):
                presses = queue.Queue()
                hold = ButtonHold(presses, button, action=action, end_action=end)
                hold.start()
                hold.feed("b", "unbound")
                hold.feed("b", button)
                hold.feed("b", button)
                self.assertEqual(self.drain(presses), ["warm", action])
                hold.feed("B", button)
                self.assertEqual(self.drain(presses), [end])
                hold.feed("B", button)
                self.assertEqual(self.drain(presses), [])

    def test_one_factory_constructs_dictate_and_ask_holds_without_a_dead_break_hook(self):
        for button, ask, action, end in (("mouse4", False, "talk", "talk-end"),
                                         ("headset_call", True, "ask", "ask-end")):
            with self.subTest(button=button):
                presses = queue.Queue()
                hold = button_hold(presses, button, ask=ask)
                hold.start()
                hold.feed("b", button)
                self.assertEqual(self.drain(presses), ["warm", action])
                hold.feed("B", button)
                self.assertEqual(self.drain(presses), [end])
                self.assertFalse(hasattr(hold, "break_action"))

    def test_feed_ignores_events_until_started_and_after_stop_emits_end_when_held(self):
        presses = queue.Queue()
        hold = button_hold(presses, "mouse4")
        hold.feed("b", "mouse4")
        self.assertEqual(self.drain(presses), [])
        self.assertTrue(hold.start())
        hold.feed("b", "mouse4")
        self.assertEqual(self.drain(presses), ["warm", "talk"])
        hold.stop()
        self.assertFalse(hold.installed)
        self.assertEqual(self.drain(presses), ["talk-end"])
        hold.feed("b", "mouse4")
        self.assertEqual(self.drain(presses), [])

    def test_toggle_gesture_and_diag_trace(self):
        import tempfile
        from flow.diag import REFUSED, Diag

        presses = queue.Queue()
        hold = button_hold(presses, "mouse4", gesture="toggle")
        hold.start()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "diag.jsonl"
            diag = Diag(path=path, background=False)
            hold.trace = diag.write
            hold.feed("b", "mouse4")
            self.assertEqual(self.drain(presses), [])
            hold.feed("B", "mouse4")
            self.assertEqual(self.drain(presses), ["toggle"])
            diag.close()
            self.assertEqual(diag.rejected, 0)
            written = path.read_text(encoding="utf-8")
            self.assertNotIn(REFUSED, written)
            self.assertIn("latch", written)

    def test_mac_protocol_carries_only_allowed_button_identity(self):
        helper = Helper("/nonexistent", own_pid=999)
        helper.keys = "ready"
        hotkeys = MacHotkeys(helper)
        hotkeys.chord = ButtonHold(hotkeys.presses, "mouse4")
        hotkeys.chord.start()
        hotkeys.ask_chord = ButtonHold(hotkeys.presses, "headset_call", action="ask",
                                       end_action="ask-end")
        hotkeys.ask_chord.start()
        helper._line("b mouse4 17\n")
        self.assertEqual(hotkeys.drain(), ["warm", "talk"])
        helper._line("B mouse4\n")
        self.assertEqual(hotkeys.drain(), ["talk-end"])
        self.assertEqual(helper.button_events.get_nowait(), ("b", "mouse4"))
        self.assertEqual(helper.button_events.get_nowait(), ("B", "mouse4"))
        helper._line("b headset_call 17\n")
        self.assertEqual(hotkeys.drain(), ["warm", "ask"])
        self.assertEqual(helper.button_events.get_nowait(), ("b", "headset_call"))
        helper._line("B headset_call\n")
        self.assertEqual(hotkeys.drain(), ["ask-end"])
        self.assertEqual(helper.button_events.get_nowait(), ("B", "headset_call"))
        helper._line("b mouse9 23\n")
        self.assertEqual(hotkeys.drain(), [])
        helper._line("c 23\n")
        self.assertEqual(hotkeys.hook.clicked, 23)

    def test_mac_startup_registers_saved_button_holds(self):
        from flow import keys_mac

        profile = SimpleNamespace(chord="mouse4", ask_chord="headset_call",
                                  gesture="hold", hotkeys={}, faults=())
        helper = mock.Mock()
        helper.start.return_value = "ready"
        helper.keys = "ready"
        helper.voiceover = False
        helper.ask.return_value = None
        hotkeys, _helper = keys_mac.start(
            profile, lambda _line: None,
            helper_factory=mock.Mock(return_value=helper),
            builder=lambda on_compile=None: Path("/bin/flow-keys"))
        self.assertIsInstance(hotkeys.chord, ButtonHold)
        self.assertIsInstance(hotkeys.ask_chord, ButtonHold)
        self.assertEqual(hotkeys.chord.describe(), "mouse4")
        self.assertEqual(hotkeys.ask_chord.describe(), "headset_call")

    def test_style_shortcuts_join_native_registration_and_dispatch(self):
        from flow import shortcuts
        from flow.keys_mac import MacShortcuts

        bindings = shortcuts.with_style_keys(shortcuts.DEFAULT_BINDINGS,
                                             {"email": "alt+shift+e"})
        self.assertEqual(bindings["style:email"], [(shortcuts.MOD_ALT | shortcuts.MOD_SHIFT,
                                                    shortcuts.KEYS["e"])])
        table = MacShortcuts(mock.Mock(voiceover=False, ask=mock.Mock(return_value=None)),
                             queue.Queue(), bindings=bindings)
        table.register()
        self.assertIn("style:email", table.chosen)
        ident = next(key for key, action in table._ids.items() if action == "style:email")
        table.pressed(ident)
        self.assertEqual(table.presses.get_nowait(), "style:email")

    def test_style_key_is_named_in_the_refine_menu_and_landed_strip(self):
        from flow.ui_compact import CompactPill

        profile = SimpleNamespace(refine_kind="email", style_shortcuts={"email": "alt+shift+E"})
        pill = CompactPill.__new__(CompactPill)
        pill.session = SimpleNamespace(profile=profile, refine_kind="email", select_style=lambda _key: None)
        menu = mock.Mock()
        with mock.patch("flow.ui_compact.tk.StringVar", return_value=object()):
            pill._add_style_rows(menu)
        labels = [call.kwargs["label"] for call in menu.add_radiobutton.call_args_list]
        self.assertIn("Email", labels)
        shortcuts = [call.kwargs["accelerator"] for call in menu.add_radiobutton.call_args_list]
        self.assertIn("alt+shift+E", shortcuts)

        pill._refine_outcome = None
        pill._changes_open = False
        pill._panel_mode = ""
        pill._panel_heard_final = False
        pill._panel_result = ""
        pill._panel_failed = False
        pill._open_panel = mock.Mock()
        pill._show_refine_outcome("before", "after")
        self.assertIn("alt+shift+E", pill._card_title)

    def test_swift_emits_button_identity_and_releases_without_naming_other_clicks(self):
        source = (Path(__file__).resolve().parent.parent / "native" / "flow_keys.swift"
                  ).read_text(encoding="utf-8")
        self.assertIn("mouseEventButtonNumber", source)
        self.assertIn('emit("b \\(name)', source)
        self.assertIn('emit("B \\(name)")', source)
        self.assertIn(".otherMouseUp", source)
        self.assertIn("leftMouseDown, .rightMouseDown", source)
        self.assertIn("SYSTEM_DEFINED", source)
        self.assertIn("NX_KEYTYPE_PLAY", source)
        self.assertIn('emit("b headset_call")', source)
        self.assertIn('emit("B headset_call")', source)


if __name__ == "__main__":
    unittest.main()
