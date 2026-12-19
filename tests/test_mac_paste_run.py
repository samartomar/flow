"""Mac parity, slice 1: a paste stays changeable on a Mac, as it does on Windows.

The paste run (decisions.md 2026-09-23, "Correcting a Type paste") needs three things
from the platform: to know a key was typed since the paste, to know a click happened
off the pill, and to take characters back with Backspace. On Windows those are the
keyboard hook's `touched`, `GetAsyncKeyState` and `SendInput`. On a Mac they are the
helper's `k`, its `c <window>`, and its `paste ... <back> <window> <v>`, and the take-back
is counted by the same rule (`flow.takeback`). Nothing here starts the helper; the
protocol is strings and the helper is a fake, as in `test_keys_mac.py`.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

import flow.inject_mac as inject_mac
import flow.keys_mac as keys_mac
from flow import takeback
from flow.keys_mac import Helper, MacHook, MacHotkeys, MacShortcuts

SWIFT = Path(__file__).resolve().parent.parent / "native" / "flow_keys.swift"


class TheClickLine(unittest.TestCase):
    """`c <window>`: a mouse press, and the window under it, never where or which."""

    def heard(self, *lines):
        h = Helper("/nonexistent", own_pid=999)
        got = []
        h.listeners.append(lambda kind, value: got.append((kind, value)))
        for line in lines:
            h._line(line + "\n")
        return got

    def test_a_press_carries_its_window_number(self):
        self.assertEqual(self.heard("c 4242"), [("c", 4242)])

    def test_a_press_the_window_server_could_not_place_still_counts(self):
        self.assertEqual(self.heard("c 0", "c", "c nonsense"),
                         [("c", 0), ("c", 0), ("c", 0)])


class TheHook(unittest.TestCase):
    """`MacHook` keeps `hotkey.Chord`'s two attributes and adds the click."""

    def test_a_key_is_typing(self):
        hook = MacHook()
        self.assertFalse(hook.touched)
        hook.feed("k", None)
        self.assertTrue(hook.touched)

    def test_flows_own_shortcut_is_not_typing_until_something_comes_up(self):
        hook = MacHook()
        hook.own_key = True
        hook.feed("k", None)
        self.assertFalse(hook.touched)
        hook.feed("K", None)
        self.assertFalse(hook.own_key)
        hook.feed("k", None)
        self.assertTrue(hook.touched)

    def test_a_late_toggle_cannot_reclaim_a_released_key(self):
        hook = MacHook()
        hook.feed("k", None)
        hook.feed("K", None)
        hook.feed("h", "toggle")
        self.assertTrue(hook.touched)

    def test_a_modifier_coming_up_also_ends_the_shortcut(self):
        hook = MacHook()
        hook.own_key = True
        hook.feed("u", "ctrl")
        self.assertFalse(hook.own_key)

    def test_modifiers_going_down_are_not_typing(self):
        hook = MacHook()
        hook.feed("d", "ctrl")
        hook.feed("d", "win")
        self.assertFalse(hook.touched)

    def test_a_click_is_kept_until_a_paste_resets_the_hook(self):
        hook = MacHook()
        hook.feed("c", 77)
        self.assertEqual(hook.clicked, 77)
        hook.touched = False
        self.assertIsNone(hook.clicked)


class TheHotkeys(unittest.TestCase):
    def test_hands_free_does_not_break_contiguous_pastes(self):
        helper = Helper("/nonexistent", own_pid=999)
        hotkeys = MacHotkeys(helper)
        helper._line("keys ready\n")
        hotkeys.shortcuts = MacShortcuts(helper, hotkeys.presses)
        hotkeys.shortcuts._ids = {7: "toggle", 8: "notes"}
        for prior, shortcut, touched in [
            ([], 7, False), (["k", "K"], 7, True), (["k"], 7, True),
            ([], 8, True), ([], 99, True),
        ]:
            with self.subTest(prior=prior, shortcut=shortcut):
                hotkeys.hook.touched = False
                for event in ["c 77", *prior, "k", f"h {shortcut}", "K"]:
                    helper._line(event + "\n")
                self.assertEqual(hotkeys.hook.touched, touched)
                self.assertEqual(hotkeys.hook.clicked, 77)
                helper._line("k\n")
                self.assertTrue(hotkeys.hook.touched)

    def test_there_is_a_hook_only_while_the_tap_runs(self):
        helper = Helper("/nonexistent", own_pid=999)
        hotkeys = MacHotkeys(helper)
        self.assertIsNone(hotkeys.hook)
        helper._line("keys ready\n")
        self.assertIsInstance(hotkeys.hook, MacHook)
        helper._line("k\n")
        self.assertTrue(hotkeys.hook.touched)

    def test_a_click_never_reaches_a_chord(self):
        helper = Helper("/nonexistent", own_pid=999)
        hotkeys = MacHotkeys(helper)
        chord = mock.Mock()
        hotkeys.chord = chord
        helper._line("c 5\n")
        chord.feed.assert_not_called()
        helper._line("k\n")
        chord.feed.assert_called_once_with("k", None)


class Pipe:
    """Enough of a helper process for `Helper.paste` to write a line and be answered."""

    def __init__(self, helper, answer="ok"):
        self.helper, self.answer, self.written = helper, answer, []

    def write(self, text):
        self.written.append(text)
        ident = text.split()[1]
        line = f"ok {ident}" if self.answer == "ok" else f"no {ident} {self.answer}"
        self.helper._line(line + "\n")
        return len(text)

    def flush(self):
        pass


def wired(answer="ok"):
    helper = Helper("/nonexistent", own_pid=999)
    pipe = Pipe(helper, answer)
    helper.proc = mock.Mock(stdin=pipe, poll=mock.Mock(return_value=None))
    return helper, pipe


class TheLongForm(unittest.TestCase):
    def test_an_ordinary_paste_keeps_the_short_line(self):
        helper, pipe = wired()
        self.assertIsNone(helper.paste(42, submit=True))
        self.assertEqual(pipe.written, ["paste 1 42 1\n"])

    def test_a_targeted_paste_also_verifies_the_window_without_deleting(self):
        helper, pipe = wired()
        self.assertIsNone(helper.paste(42, window=9001))
        self.assertEqual(pipe.written, ["paste 1 42 0 0 9001 1\n"])

    def test_a_take_back_names_its_count_and_its_window(self):
        helper, pipe = wired()
        self.assertIsNone(helper.paste(42, back=16, window=9001))
        self.assertEqual(pipe.written, ["paste 1 42 0 16 9001 1\n"])

    def test_a_take_back_with_nothing_after_it(self):
        helper, pipe = wired()
        self.assertIsNone(helper.paste(42, back=3, window=7, v=False))
        self.assertEqual(pipe.written, ["paste 1 42 0 3 7 0\n"])

    def test_the_window_refusal_has_a_sentence(self):
        self.assertIn("window", keys_mac.PASTE_REASONS)
        self.assertTrue(keys_mac.PASTE_REASONS["window"])


class TheHelperSource(unittest.TestCase):
    """What only a real Mac can run, held in place by reading the Swift."""

    def test_command_is_released_on_the_paste_key_up(self):
        post = self.src.split("func post(", 1)[1].split("down.post(", 1)[0]
        self.assertIn("down.flags = command ? .maskCommand : []", post)
        self.assertIn("up.flags = []", post)

    def setUp(self):
        self.src = SWIFT.read_text(encoding="utf-8")

    def test_the_tap_listens_to_mouse_presses_and_says_only_the_window(self):
        for event in ("leftMouseDown", "rightMouseDown", "otherMouseDown"):
            self.assertIn(event, self.src)
        self.assertIn('emit("c \\(event.getIntegerValueField(.mouseEventWindowUnderMousePointer))")',
                      self.src)

    def test_no_backspace_is_posted_before_the_window_is_checked(self):
        check = self.src.index("frontWindow() == window")
        delete = self.src.index("post(KEY_DELETE")
        self.assertLess(check, delete)

    def test_the_take_back_ceiling_is_the_same_on_both_sides(self):
        self.assertIn(f"let BACK_MAX = {takeback.TAKE_BACK_MAX}", self.src)


class FakeHelper:
    def __init__(self, answer=None):
        self.alive, self.front, self.answer, self.calls = True, (1, "", ""), answer, []

    def paste(self, pid, submit=False, timeout=None, **kw):
        self.calls.append((pid, submit, kw))
        return self.answer

    def clipboard(self, verb, *args):
        return None


class TakingBack(unittest.TestCase):
    """`inject_mac.paste(remove=...)`, the Mac's half of a spoken correction."""

    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)
        self.addCleanup(inject_mac.use_helper, None)

    def run_it(self, text, remove, helper=None, hwnd=9001, aimed=(42, "com.apple.TextEdit",
                                                                  "TextEdit")):
        helper = helper or FakeHelper()
        inject_mac.use_helper(helper)
        with mock.patch.object(inject_mac, "_aimed_at", return_value=aimed), \
                mock.patch.object(inject_mac, "_write", return_value=True) as write, \
                mock.patch.object(inject_mac, "_borrow", return_value="old"), \
                mock.patch.object(inject_mac, "_restore_later"), \
                mock.patch.object(inject_mac, "_release"):
            ok = inject_mac.paste(text, hwnd=hwnd, remove=remove)
        return ok, helper, write, inject_mac.take_warnings()

    def test_a_correction_takes_back_then_pastes_in_one_helper_command(self):
        ok, helper, write, warnings = self.run_it("Wednesday.", "Tuesday.")
        self.assertTrue(ok, warnings)
        self.assertEqual(helper.calls, [(42, False, {"back": 8, "window": 9001})])
        write.assert_not_called()  # the helper's pasteboard carries it now

    def test_a_take_back_alone_touches_no_clipboard(self):
        ok, helper, write, warnings = self.run_it("", "that")
        self.assertTrue(ok, warnings)
        self.assertEqual(helper.calls,
                         [(42, False, {"back": 4, "window": 9001, "v": False})])
        write.assert_not_called()

    def test_what_cannot_be_counted_is_not_taken_back(self):
        ok, helper, _write, warnings = self.run_it("", "ok \U0001F44D")
        self.assertFalse(ok)
        self.assertEqual(helper.calls, [])
        self.assertTrue(warnings[0].startswith("not changed:"))

    def test_with_no_window_nothing_is_deleted(self):
        ok, helper, _write, warnings = self.run_it("", "that", aimed=None)
        self.assertFalse(ok)
        self.assertEqual(helper.calls, [])
        self.assertTrue(warnings[0].startswith("not changed:"))

    def test_another_window_in_front_is_said_as_not_changed(self):
        ok, _helper, _write, warnings = self.run_it("x", "y", helper=FakeHelper("window"))
        self.assertFalse(ok)
        self.assertTrue(warnings[0].startswith("not changed: that window is not in front"),
                        warnings)

    def test_too_much_is_not_taken_back(self):
        ok, helper, _write, _w = self.run_it("", "x" * (takeback.TAKE_BACK_MAX + 1))
        self.assertFalse(ok)
        self.assertEqual(helper.calls, [])


@unittest.skipUnless(sys.platform == "darwin", "the pill's Mac branch")
class TheClickOffThePill(unittest.TestCase):
    """`CompactPill._clicked_off_pill` reads the hook's click on a Mac."""

    def ask(self, clicked, flows=False):
        from flow import ui_compact

        hook = MacHook()
        hook.clicked = clicked
        pill = mock.Mock(lite=False)
        pill._key_hook.return_value = hook
        with mock.patch.object(ui_compact, "owned_by_flow", return_value=flows):
            return ui_compact.CompactPill._clicked_off_pill(pill), hook

    def test_no_click_is_no_click(self):
        self.assertFalse(self.ask(None)[0])

    def test_a_click_elsewhere_ends_the_run(self):
        self.assertTrue(self.ask(77)[0])

    def test_a_click_on_flow_is_the_pills_and_is_forgotten(self):
        clicked, hook = self.ask(77, flows=True)
        self.assertFalse(clicked)
        self.assertIsNone(hook.clicked)

    def test_a_click_no_window_was_named_for_still_counts(self):
        self.assertTrue(self.ask(0)[0])


class TheCountIsShared(unittest.TestCase):
    def test_windows_rule_counts_here_too(self):
        self.assertEqual(takeback.backspaces("Meet on Tuesday."), 16)
        self.assertEqual(takeback.backspaces("a\r\nb"), 3)
        self.assertIsNone(takeback.backspaces("é"))

    @unittest.skipUnless(sys.platform == "win32", "inject binds user32")
    def test_inject_still_exports_the_same_function(self):
        from flow import inject

        self.assertIs(inject.backspaces, takeback.backspaces)
        self.assertEqual(inject.TAKE_BACK_MAX, takeback.TAKE_BACK_MAX)


if __name__ == "__main__":
    unittest.main()
