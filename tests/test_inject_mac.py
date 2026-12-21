"""`flow.inject_mac`: the paste path that made Flow useful on a Mac.

Off Windows Flow ran in Lite, where Send copies the draft and stops — and the owner's
verdict on that was the reason this module exists: "it seems on mac there is no actual
send it copies in clipboard that is making this no useful on mac". Every window fault had
been fixed by then and the thing they all led to still handed you a clipboard.

No `osascript` runs here. What is asserted is the shape of what would be run, the order
things happen in, and what the user is told when the OS says no — which is the part that
cannot be tested on the machine this was written on and is the part most likely to be
wrong.
"""

import base64
import subprocess
import sys
import time
import unittest
from unittest import mock

import flow.inject_mac as inject_mac


def is_query(script: str) -> bool:
    """The frontmost query, as opposed to the keystroke script.

    Not "mentions frontmost" any more: since v0.8.1 the keystroke script asks the same
    question itself, as the guard against the window changing before the Cmd-V.
    """
    return "frontmost" in script and "keystroke" not in script


def is_native_clipboard(argv) -> bool:
    return "org.nspasteboard.ConcealedType" in " ".join(argv)


def is_native_restore(argv) -> bool:
    joined = " ".join(argv)
    return ("org.nspasteboard.TransientType" in joined
            and "org.nspasteboard.ConcealedType" not in joined)


class Ran:
    """Records the child processes `paste` would start, and answers for them."""

    def __init__(self, front="TextEdit", clipboard="old text", fail=None, reason="",
                 bundle="com.apple.TextEdit", typed=None):
        self.calls: list[tuple[list[str], str | None]] = []
        self.front, self.clipboard, self.bundle = front, clipboard, bundle
        self.fail, self.reason = fail, reason
        #: stderr for the keystroke script alone, so the query still answers.
        self.typed = typed

    def __call__(self, argv, stdin=None):
        self.calls.append((argv, stdin))
        tool = argv[0]
        if self.fail is not None and self.fail in " ".join(argv):
            return False, self.reason
        if self.typed is not None and tool == "/usr/bin/osascript" and "keystroke" in argv[-1]:
            return False, self.typed
        if tool == "pbpaste":
            return True, self.clipboard
        if tool == "/usr/bin/osascript" and is_query(argv[-1]):
            return True, f"{self.front}|{self.bundle}"
        return True, ""

    @property
    def tools(self) -> list[str]:
        return [argv[0] for argv, _stdin in self.calls]

    def script(self) -> str:
        """The keystroke script, which is the last osascript that is not the query."""
        for argv, _stdin in reversed(self.calls):
            if argv[0] == "/usr/bin/osascript" and "-l" not in argv \
                    and not is_query(argv[-1]) and not is_native_clipboard(argv):
                return argv[-1]
        return ""

    def copied(self) -> list[str]:
        return [base64.b64decode(argv[-1]).decode("utf-8") if is_native_clipboard(argv)
                else stdin for argv, stdin in self.calls
                if argv[0] == "pbcopy" or is_native_clipboard(argv)]


class Paste(unittest.TestCase):
    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)

    def run_paste(self, ran=None, **kw):
        ran = ran or Ran()
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later"):
            ok = inject_mac.paste("hello", **kw)
        return ok, ran

    def test_it_copies_then_sends_command_v(self):
        ok, ran = self.run_paste()
        self.assertTrue(ok)
        self.assertEqual(ran.copied(), ["hello"])
        self.assertIn('keystroke "v" using command down', ran.script())

    def test_the_clipboard_is_written_before_the_keystroke_is_attempted(self):
        """The order is the decision, and `inject.py` made the same one.

        A keystroke can be refused; a clipboard write mostly cannot. Doing the fragile
        half second means a refusal still leaves the words somewhere the user can reach
        with their own Cmd-V, which is exactly what the permission note promises them.
        """
        _ok, ran = self.run_paste()
        # Against the keystroke script specifically, not against the first `osascript`:
        # the frontmost query is one too, and it runs first on purpose so a refusal
        # costs no clipboard at all.
        copied = next(i for i, (argv, _s) in enumerate(ran.calls)
                      if is_native_clipboard(argv))
        typed = next(i for i, (argv, _s) in enumerate(ran.calls)
                     if argv[0] == "/usr/bin/osascript" and "-l" not in argv
                     and not is_query(argv[-1]) and not is_native_clipboard(argv))
        self.assertLess(copied, typed)

    def test_submit_presses_return_by_key_code_and_not_as_a_character(self):
        # `keystroke return` sends the character, and an app that tells them apart gets a
        # newline in the box instead of a send.
        _ok, ran = self.run_paste(submit=True)
        self.assertIn("key code 36", ran.script())
        self.assertNotIn("keystroke return", ran.script())

    def test_the_paste_and_the_return_travel_in_one_script(self):
        # Each `osascript` is a process launch, and the gap between them is where another
        # window could come forward and take the Return.
        _ok, ran = self.run_paste(submit=True)
        self.assertEqual(len([a for a, _s in ran.calls if a[0] == "/usr/bin/osascript"
                              and "keystroke" in a[-1]]), 1)
        self.assertIn('keystroke "v"', ran.script())
        self.assertIn("key code 36", ran.script())

    def test_no_submit_presses_nothing(self):
        _ok, ran = self.run_paste()
        self.assertNotIn("key code", ran.script())

    def test_it_refuses_to_paste_into_flow_itself(self):
        # The one outcome that would destroy the text being sent. `ui._bare_window` is
        # what should make it impossible; this is the belt to those braces.
        ok, ran = self.run_paste(Ran(front="Python"))
        self.assertFalse(ok)
        self.assertEqual(ran.copied(), [])
        self.assertIn("had the focus", inject_mac.take_warnings()[0])

    @mock.patch("flow.audio.mac_host_app", return_value="")
    def test_a_refused_keystroke_names_the_permission_and_the_terminal(self, _host):
        """The only message most people will ever see from this module.

        Accessibility is granted to the *responsible* process — the terminal — so a note
        naming Flow or Python sends the reader to a list Flow is not in.
        """
        ok, _ran = self.run_paste(Ran(fail="System Events", reason="(-1719)"))
        self.assertFalse(ok)
        note = inject_mac.take_warnings()[0]
        self.assertIn("Accessibility", note)
        self.assertIn("terminal", note)
        self.assertIn("Cmd-V", note)

    def test_every_refusal_code_is_recognised(self):
        for code in inject_mac.DENIED_CODES:
            with self.subTest(code=code):
                self.assertTrue(inject_mac.denied(f"System Events got an error ({code})"))
        self.assertFalse(inject_mac.denied("some other failure"))

    def test_a_failure_that_is_not_the_permission_says_what_it_was(self):
        # Invariant 4: a send that did nothing must never do it quietly.
        ok, _ran = self.run_paste(Ran(fail="System Events", reason="osascript exploded"))
        self.assertFalse(ok)
        self.assertIn("osascript exploded", inject_mac.take_warnings()[0])

    def test_a_clipboard_that_refuses_stops_before_the_keystroke(self):
        # Sending Cmd-V after a failed copy pastes whatever was there before, which is
        # somebody else's text going into the window they were working in.
        ok, ran = self.run_paste(Ran(fail="ConcealedType", reason="no pasteboard"))
        self.assertFalse(ok)
        self.assertEqual(ran.script(), "")
        self.assertIn("clipboard", inject_mac.take_warnings()[0])

    def test_empty_text_does_nothing_at_all(self):
        with mock.patch.object(inject_mac, "_run") as ran:
            self.assertFalse(inject_mac.paste(""))
        ran.assert_not_called()

    def test_the_old_clipboard_is_read_and_scheduled_to_go_back(self):
        ran = Ran(clipboard="something the user had")
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later") as later:
            inject_mac.paste("hello")
        later.assert_called_once_with("something the user had")

    def test_restore_can_be_turned_off_and_then_nothing_is_read(self):
        ran = Ran()
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later") as later:
            inject_mac.paste("hello", restore_clipboard=False)
        self.assertNotIn("pbpaste", ran.tools)
        later.assert_not_called()

    def test_hwnd_is_accepted_and_ignored(self):
        # It exists for the signature `__main__.on_send` is written against. macOS has no
        # window handle to aim at and does not need one: Flow's windows never take focus.
        ok, _ran = self.run_paste(hwnd=0x22)
        self.assertTrue(ok)


class Running(unittest.TestCase):
    """`_run` itself, which must turn every way a child can fail into a sentence."""

    def test_a_missing_tool_is_a_reason_and_not_an_exception(self):
        with mock.patch.object(subprocess, "run", side_effect=OSError("no such file")):
            ok, why = inject_mac._run(["osascript", "-e", "x"])
        self.assertFalse(ok)
        self.assertIn("osascript", why)

    def test_a_wedged_child_is_given_up_on(self):
        # Finite by construction: a hung System Events must not hang the send.
        with mock.patch.object(subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("osascript", 10)):
            ok, why = inject_mac._run(["osascript", "-e", "x"])
        self.assertFalse(ok)
        self.assertIn("did not answer", why)

    def test_a_nonzero_exit_carries_the_stderr(self):
        done = mock.Mock(returncode=1, stderr="it went wrong", stdout="")
        with mock.patch.object(subprocess, "run", return_value=done):
            ok, why = inject_mac._run(["osascript", "-e", "x"])
        self.assertFalse(ok)
        self.assertEqual(why, "it went wrong")

    def test_a_nonzero_exit_with_nothing_to_say_still_says_something(self):
        done = mock.Mock(returncode=1, stderr="", stdout="")
        with mock.patch.object(subprocess, "run", return_value=done):
            ok, why = inject_mac._run(["osascript", "-e", "x"])
        self.assertFalse(ok)
        self.assertTrue(why)


class Warnings(unittest.TestCase):
    def test_taking_them_clears_them(self):
        # `inject.py`'s rule: a warning read twice is a failure reported twice, and one
        # never read is the silence invariant 4 forbids.
        inject_mac.take_warnings()
        inject_mac._warn("something")
        self.assertEqual(inject_mac.take_warnings(), ["something"])
        self.assertEqual(inject_mac.take_warnings(), [])


class TheStartupLine(unittest.TestCase):
    def test_it_is_ascii_like_every_other_startup_line(self):
        # `__main__.say` documents why: a redirected stdout on a legacy console code page
        # cannot encode an en-dash, so a line carrying one crashes instead of printing.
        for line in (inject_mac.permission_note(),):
            line.encode("ascii")
            line.encode("cp437")



class TestATerminalNeverRunsWhatWasDictated(unittest.TestCase):
    """The guard `inject.py` has had since 2026-08-03, on the platform that had none.

    A draft ending in a newline does not paste into a shell — it *runs*. Windows resolves
    its target and strips that newline; `inject_mac` aimed at whatever was frontmost and
    pasted it verbatim, so somebody dictating into a Mac terminal could have their words
    execute. It was live for as long as the paste path was.
    """

    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)

    def test_a_trailing_newline_is_stripped_for_a_terminal(self):
        payload, _why = inject_mac.prepare("ls -la\n", "Terminal", "com.apple.Terminal")
        self.assertEqual(payload, "ls -la")

    def test_and_kept_everywhere_else(self):
        # Stripping it in an editor would be Flow editing a draft to fit a guess.
        payload, _why = inject_mac.prepare("hello\n", "Notes", "com.apple.Notes")
        self.assertEqual(payload, "hello\n")

    def test_every_shipped_identifier_is_recognised(self):
        for bundle in inject_mac.TERMINAL_IDS:
            with self.subTest(bundle=bundle):
                self.assertTrue(inject_mac.is_terminal("", bundle))

    def test_a_terminal_not_on_the_list_is_still_caught_by_name(self):
        """The fallback, and the asymmetry that earns it: a list too eager costs a
        trailing newline somebody has to press Return for, and one too shy costs a line
        that runs."""
        self.assertTrue(inject_mac.is_terminal("Some New Term", "com.unknown.thing"))
        self.assertFalse(inject_mac.is_terminal("Notes", "com.apple.Notes"))

    def test_multiple_lines_into_a_terminal_are_reported(self):
        # The sentence `paste` refuses with. Still "may": nothing here has measured which
        # macOS terminals bracket pastes, so it does not claim which one this is.
        # A terminal Flow does not know brackets pastes (`BRACKETED_IDS`).
        _payload, why = inject_mac.prepare("a\nb\n", "OldTerm", "com.example.oldterm")
        self.assertIn("OldTerm", why)
        self.assertIn("each line", why)

    def test_one_line_into_a_terminal_says_nothing(self):
        _payload, why = inject_mac.prepare("ls\n", "Terminal", "com.apple.Terminal")
        self.assertEqual(why, "")

    def test_the_paste_uses_the_stripped_payload(self):
        ran = Ran(front="Terminal", bundle="com.apple.Terminal")
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later"):
            self.assertTrue(inject_mac.paste("ls -la\n"))
        self.assertEqual(ran.copied(), ["ls -la"])

    def test_and_the_hazard_reaches_the_user(self):
        ran = Ran(front="OldTerm", bundle="com.example.oldterm")
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later"):
            inject_mac.paste("one\ntwo\n")
        self.assertTrue([w for w in inject_mac.take_warnings() if "each line" in w])

    def test_a_draft_that_was_only_a_newline_is_not_pasted(self):
        # Stripped to nothing is nothing to send, and an empty clipboard write followed
        # by a Cmd-V would paste whatever was there before.
        ran = Ran(front="Terminal", bundle="com.apple.Terminal")
        with mock.patch.object(inject_mac, "_run", ran):
            self.assertFalse(inject_mac.paste("\n"))
        self.assertEqual(ran.copied(), [])
        self.assertIn("nothing left to paste", inject_mac.take_warnings()[0])


class TestAMultiLineDraftIntoATerminalIsRefused(unittest.TestCase):
    """The Mac half of DESKTOP-01, found the same way the Windows half was.

    `prepare` named the hazard and `paste` warned and then sent Cmd-V anyway, so in a
    terminal that does not bracket pastes the first line ran before the bubble painted
    the warning about it. Refused now, after the clipboard write, which is the recovery.
    """

    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)

    def _paste(self, text, **kw):
        # Not Terminal.app any more: it brackets pastes (Mac parity slice 3).
        ran = Ran(front="OldTerm", bundle="com.example.oldterm")
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later") as later:
            ok = inject_mac.paste(text, **kw)
        return ok, ran, later, inject_mac.take_warnings()

    def test_no_keystroke_script_runs(self):
        ok, ran, _later, _warnings = self._paste("a\nb")
        self.assertFalse(ok)
        self.assertEqual(ran.script(), "")

    def test_the_text_is_left_on_the_clipboard(self):
        _ok, ran, later, warnings = self._paste("a\nb")
        self.assertEqual(ran.copied(), ["a\nb"])
        later.assert_not_called()  # a restore would take away what the hand needs
        self.assertIn("not pasted", warnings[0])
        self.assertIn("each line", warnings[0])
        self.assertIn("Cmd-V", warnings[0])

    def test_submit_does_not_change_that(self):
        ok, ran, _later, _warnings = self._paste("a\nb\n", submit=True)
        self.assertFalse(ok)
        self.assertEqual(ran.script(), "")

    def test_one_line_still_pastes(self):
        ok, ran, _later, warnings = self._paste("ls\n")
        self.assertTrue(ok)
        self.assertIn('keystroke "v"', ran.script())
        self.assertEqual(warnings, [])

    def test_an_editor_keeps_its_lines_and_its_paste(self):
        ran = Ran(front="TextEdit", bundle="com.apple.TextEdit")
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later"):
            self.assertTrue(inject_mac.paste("a\nb\n"))
        self.assertEqual(ran.copied(), ["a\nb\n"])


class TestTheTargetIsAskedAgainInsideTheKeystrokeScript(unittest.TestCase):
    """The front app was asked two process launches before the Cmd-V.

    `pbpaste` and `pbcopy` sit between the question and the keystroke, and the answer
    decided the payload. So the keystroke script asks again itself, where nothing else
    can come between the check and the key.
    """

    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)

    def _paste(self, ran, **kw):
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later") as later:
            ok = inject_mac.paste("hello", **kw)
        return ok, later, inject_mac.take_warnings()

    def test_the_guard_names_the_classified_app_before_the_keystroke(self):
        ran = Ran()
        self._paste(ran)
        script = ran.script()
        guard = 'if bundle identifier of p is not "com.apple.TextEdit" then error number 9001'
        self.assertIn(guard, script)
        self.assertLess(script.index(guard), script.index('keystroke "v"'))

    def test_the_return_is_guarded_too(self):
        ran = Ran()
        self._paste(ran, submit=True)
        script = ran.script()
        self.assertIn("error number 9002", script)
        self.assertLess(script.index("9002"), script.index("key code 36"))

    def test_a_changed_window_is_a_refusal(self):
        ran = Ran(typed="execution error: An error of type 9001 has occurred. (9001)")
        ok, later, warnings = self._paste(ran)
        self.assertFalse(ok)
        self.assertEqual(len(warnings), 1)
        self.assertIn("not pasted: the target window changed before Send", warnings[0])
        later.assert_not_called()

    def test_a_window_changed_after_the_paste_only_loses_the_return(self):
        ran = Ran(typed="execution error: An error of type 9002 has occurred. (9002)")
        ok, _later, warnings = self._paste(ran, submit=True)
        self.assertTrue(ok, "the text did land; only the Return was declined")
        self.assertIn("not submitted", warnings[0])

    def test_an_identifier_that_could_escape_the_literal_is_refused(self):
        ran = Ran(bundle='com.evil" then beep\nkeystroke "x')
        ok, _later, warnings = self._paste(ran)
        self.assertFalse(ok)
        self.assertEqual(ran.copied(), [])
        self.assertEqual(ran.script(), "")
        self.assertIn("not pasted", warnings[0])

    def test_only_reverse_dns_characters_pass(self):
        self.assertTrue(inject_mac._safe_bundle("com.apple.Terminal"))
        self.assertTrue(inject_mac._safe_bundle("dev.warp.Warp-Stable"))
        self.assertTrue(inject_mac._safe_bundle("com.example.my_app"))
        for bad in ("", "com.x\"y", "com.x\\y", "a b", "com.x\ny", "missing value"):
            with self.subTest(bad=bad):
                self.assertFalse(inject_mac._safe_bundle(bad))

    def test_no_identifier_means_no_guard_so_the_permission_note_survives(self):
        # A failed query is almost always the Accessibility refusal, and the keystroke
        # script is what reports it with the path through System Settings.
        ok, _later, warnings = self._paste(Ran(fail="System Events", reason="(-1719)"))
        self.assertFalse(ok)
        self.assertIn("Accessibility", warnings[0])


class TestTheFrontmostQuery(unittest.TestCase):
    def test_it_asks_once_for_both_facts(self):
        # Each osascript is a process launch and this one is on the path of every send.
        ran = Ran()
        with mock.patch.object(inject_mac, "_run", ran):
            self.assertEqual(inject_mac.frontmost(),
                             ("TextEdit", "com.apple.TextEdit"))
        self.assertEqual(len([c for c, _s in ran.calls if c[0] == "/usr/bin/osascript"]), 1)

    def test_the_separator_is_not_a_line_break(self):
        """AppleScript string literals cannot contain a raw line break, so joining the
        two facts with one is a script that does not compile."""
        ran = Ran()
        with mock.patch.object(inject_mac, "_run", ran):
            inject_mac.frontmost()
        self.assertIn(chr(38) + ' "|" ' + chr(38), ran.calls[0][0][-1])

    def test_a_refusal_answers_with_two_empty_strings(self):
        ran = Ran(fail="frontmost", reason="(-1719)")
        with mock.patch.object(inject_mac, "_run", ran):
            self.assertEqual(inject_mac.frontmost(), ("", ""))


class FakeHelper:
    """`keys_mac.Helper` as `inject_mac` sees it: alive, a remembered front app, and a
    `paste` that answers with one word (None for done)."""

    def __init__(self, front=(4242, "com.apple.TextEdit", "TextEdit"), answer=None,
                 alive=True):
        self.front, self.answer, self.alive = front, answer, alive
        self.pastes: list[tuple[int, bool]] = []
        #: The helper's NSPasteboard commands, as `(verb, *args)` (Mac parity slice 3).
        self.clips: list[tuple] = []

    def paste(self, pid, submit=False, *, window=0):
        self.window = window
        self.pastes.append((pid, submit))
        return self.answer

    def clipboard(self, verb, *args):
        self.clips.append((verb, *args))
        return None

    def copied(self) -> list[str]:
        import base64

        return [base64.b64decode(c[2]).decode("utf-8") for c in self.clips
                if c[0] == "clip"]

    def verbs(self) -> list[str]:
        return [c[0] for c in self.clips]


class TestTheHelperRoute(unittest.TestCase):
    """Cmd-V from `flow-keys` into the app that was in front before Flow.

    The reason this route exists is the click: a Tk window can make Python the frontmost
    app, and "paste into whatever is frontmost" then means Flow, which the `osascript`
    route can only refuse. The helper remembers the last app that was not Flow and
    brings it back first.
    """

    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)
        self.addCleanup(inject_mac.use_helper, None)

    def run_paste(self, helper, ran=None, text="hello", **kw):
        ran = ran or Ran()
        inject_mac.use_helper(helper)
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later") as later:
            ok = inject_mac.paste(text, **kw)
        return ok, ran, later, inject_mac.take_warnings()

    def test_it_pastes_into_the_remembered_app_without_asking_system_events(self):
        helper = FakeHelper()
        ok, ran, later, warnings = self.run_paste(helper)
        self.assertTrue(ok)
        self.assertEqual(helper.pastes, [(4242, False)])
        self.assertNotIn("/usr/bin/osascript", ran.tools)
        # The pasteboard is the helper's now: nothing goes through pbcopy, what was
        # there is kept whole (`clip ... 1`), and given back after the paste.
        self.assertEqual(ran.copied(), [])
        self.assertEqual(helper.copied(), ["hello"])
        self.assertEqual(helper.verbs(), ["clip", "restore"])
        self.assertEqual(helper.clips[0][1], 1)
        later.assert_not_called()
        self.assertEqual(warnings, [])

    def test_even_when_flow_is_frontmost(self):
        # The front app as System Events would see it is Flow; the helper's answer is the
        # app before it, so the click on the pill costs nothing.
        helper = FakeHelper()
        ok, _ran, _later, _w = self.run_paste(helper, Ran(front="Python"))
        self.assertTrue(ok)
        self.assertEqual(helper.pastes[0][0], 4242)

    def test_the_clipboard_is_written_before_the_keys(self):
        order = []
        helper = FakeHelper()
        helper.paste = lambda pid, submit=False: order.append("keys")
        helper.clipboard = lambda verb, *args: order.append(verb)
        self.run_paste(helper)
        self.assertEqual(order[:2], ["clip", "keys"])

    def test_submit_is_passed_through(self):
        helper = FakeHelper()
        self.run_paste(helper, submit=True)
        self.assertEqual(helper.pastes, [(4242, True)])

    def test_the_terminal_guard_still_refuses_lines_that_would_run(self):
        helper = FakeHelper(front=(7, "com.example.oldterm", "OldTerm"))
        ok, _ran, _later, warnings = self.run_paste(helper, text="a\nb")
        self.assertFalse(ok)
        self.assertEqual(helper.pastes, [])
        self.assertEqual(helper.copied(), ["a\nb"])
        # Kept on the clipboard for the hand's Cmd-V: forgotten, never restored.
        self.assertEqual(helper.verbs(), ["clip", "forget"])
        self.assertIn("each line", warnings[0])

    def test_and_strips_the_trailing_newline_for_one(self):
        helper = FakeHelper(front=(7, "com.apple.Terminal", "Terminal"))
        _ok, _ran, _later, _w = self.run_paste(helper, text="ls -la\n")
        self.assertEqual(helper.copied(), ["ls -la"])

    def test_no_accessibility_is_the_permission_note(self):
        helper = FakeHelper(answer="access")
        ok, _ran, _later, warnings = self.run_paste(helper)
        self.assertFalse(ok)
        self.assertNotIn("restore", helper.verbs())
        self.assertEqual(warnings, [inject_mac.permission_note()])

    def test_each_refusal_is_a_sentence_with_the_clipboard_in_it(self):
        for why in ("gone", "front", "held", "timeout", "exited", "something new"):
            with self.subTest(why=why):
                helper = FakeHelper(answer=why)
                ok, _ran, _later, warnings = self.run_paste(helper)
                self.assertFalse(ok)
                self.assertEqual(helper.verbs(), ["clip", "forget"])
                self.assertTrue(warnings[0].startswith("not pasted: "))
                self.assertIn("Cmd-V puts it in", warnings[0])
                warnings[0].encode("ascii")
        _ok, _ran, _later, warnings = self.run_paste(FakeHelper(answer="gone"))
        self.assertIn("TextEdit quit", warnings[0])

    def test_a_declined_return_still_counts_as_pasted(self):
        helper = FakeHelper(answer="submit")
        ok, _ran, _later, warnings = self.run_paste(helper, submit=True)
        self.assertTrue(ok)
        self.assertIn("restore", helper.verbs())
        self.assertIn("not submitted", warnings[0])

    def test_with_no_remembered_app_it_falls_back_to_system_events(self):
        helper = FakeHelper(front=None)
        ok, ran, _later, _w = self.run_paste(helper)
        self.assertTrue(ok)
        self.assertEqual(helper.pastes, [])
        self.assertIn('keystroke "v"', ran.script())

    def test_and_so_does_a_helper_that_has_died(self):
        helper = FakeHelper(alive=False)
        ok, ran, _later, _w = self.run_paste(helper)
        self.assertTrue(ok)
        self.assertEqual(helper.pastes, [])
        self.assertIn('keystroke "v"', ran.script())


class TestAPasteGoesToTheWindowItIsAimedAt(TestTheHelperRoute):
    """2026-12-09: `hwnd` is a window number now (`flow.windows_mac`), so a pinned paste
    goes to the pinned window's app and not to the last app that was in front."""

    def aimed(self, pid=777, flow=False, names=("Notes", "com.apple.Notes", "Notes")):
        wm = mock.Mock()
        wm.window_pid.return_value = pid
        wm.owned_by_flow.return_value = flow
        wm.app_names.return_value = names
        import flow  # noqa: PLC0415

        return mock.patch.object(flow, "windows_mac", wm, create=True), wm

    def test_the_owner_of_the_window_gets_the_paste(self):
        patch, _wm = self.aimed()
        helper = FakeHelper()
        with patch:
            ok, *_rest = self.run_paste(helper, hwnd=55)
        self.assertTrue(ok)
        self.assertEqual(helper.pastes, [(777, False)])
        self.assertEqual(helper.window, 55)

    def test_a_refusal_in_a_different_window_of_the_same_app_does_not_retry(self):
        patch, _wm = self.aimed(names=("ChatGPT", "com.openai.codex", "ChatGPT"))
        helper = FakeHelper(answer="window")
        with patch:
            ok, *_rest = self.run_paste(helper, hwnd=55)
        self.assertFalse(ok)
        self.assertEqual(helper.window, 55)
        self.assertEqual(helper.pastes, [(777, False)])

    def test_a_gone_or_flow_window_refuses_instead_of_falling_back_to_the_last_app(self):
        for pid, flow in ((0, False), (777, True)):
            with self.subTest(pid=pid, flow=flow):
                patch, _wm = self.aimed(pid=pid, flow=flow)
                helper = FakeHelper()
                with patch:
                    ok, _ran, _later, warnings = self.run_paste(helper, hwnd=55)
                self.assertFalse(ok)
                self.assertEqual(helper.pastes, [])
                if flow:
                    self.assertEqual(helper.copied(), [])
                    self.assertIn("Flow had the focus", warnings[0])
                else:
                    self.assertEqual(helper.copied(), ["hello"])
                    self.assertIn("not pasted:", warnings[0])
                    self.assertIn("Cmd-V", warnings[0])

    def test_aimed_needs_no_remembered_front(self):
        patch, _wm = self.aimed()
        helper = FakeHelper(front=None)
        with patch:
            ok, *_rest = self.run_paste(helper, hwnd=55)
        self.assertTrue(ok)
        self.assertEqual(helper.pastes, [(777, False)])


class TestACorrectionIsRefusedRatherThanCrashing(unittest.TestCase):
    """`on_send` passes `remove` for a correction after a Type paste. Windows takes the
    characters back with Backspace; a Mac has no take-back, and a TypeError out of
    `paste` would have been the bubble's only account of it."""

    def test_remove_is_a_sentence(self):
        inject_mac.take_warnings()
        with mock.patch.object(inject_mac, "_run") as ran:
            self.assertFalse(inject_mac.paste("new", remove="old"))
        ran.assert_not_called()
        self.assertIn("not changed", inject_mac.take_warnings()[0])


class TestAutomationIsNotAccessibility(unittest.TestCase):
    """-1743: the terminal may not send Apple Events to System Events at all.

    A separate switch, under Automation rather than Accessibility, asked for by its own
    prompt the first time. The Accessibility note sent people to the wrong list."""

    def test_it_gets_its_own_note(self):
        inject_mac.take_warnings()
        ran = Ran(fail="System Events",
                  reason="execution error: Not authorized to send Apple events to "
                         "System Events. (-1743)")
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later"):
            self.assertFalse(inject_mac.paste("hello"))
        note = inject_mac.take_warnings()[0]
        self.assertIn("Automation", note)
        self.assertIn("System Events", note)
        self.assertNotIn("Accessibility", note)
        note.encode("ascii")

    def test_and_is_not_mistaken_for_the_accessibility_codes(self):
        self.assertFalse(inject_mac.denied("(-1743)"))
        self.assertTrue(inject_mac.automation_denied("(-1743)"))


class TestClipboardHistoryExclusion(unittest.TestCase):
    def test_fallback_uses_a_concealed_native_item_but_restore_is_unmarked(self):
        with mock.patch.object(inject_mac, "_run", return_value=(True, "")) as run:
            self.assertTrue(inject_mac.set_clipboard_text("dictated words"))
        argv = run.call_args.args[0]
        self.assertIn("org.nspasteboard.ConcealedType", " ".join(argv))
        self.assertNotIn("pbcopy", argv)
        self.assertEqual(base64.b64decode(argv[-1]).decode("utf-8"), "dictated words")

        with mock.patch.object(inject_mac, "_run", return_value=(True, "")) as run:
            self.assertTrue(inject_mac.set_clipboard_text("the user's text",
                                                          exclude_history=False))
        self.assertEqual(run.call_args.args[0], ["pbcopy"])
        self.assertEqual(run.call_args.kwargs["stdin"], "the user's text")


class TestTheBorrowedClipboard(unittest.TestCase):
    """`inject.py`'s two clipboard faults, which this file still had.

    A second send inside the 8 s delay read Flow's own first payload as "what the user
    had" and restored that; and a copy made during the delay was overwritten. Driven
    through a fake pasteboard and a zero delay, so the restore worker really runs.
    """

    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)
        self.board = ["the user's text"]
        self.addCleanup(inject_mac._release)

        def run(argv, stdin=None):
            if argv[0] == "pbpaste":
                return True, self.board[0]
            if argv[0] == "pbcopy":
                self.board[0] = stdin
                return True, ""
            if is_native_clipboard(argv) or is_native_restore(argv):
                self.board[0] = base64.b64decode(argv[-1]).decode("utf-8")
                return True, ""
            if argv[0] == "/usr/bin/osascript" and is_query(argv[-1]):
                return True, "TextEdit|com.apple.TextEdit"
            return True, ""

        self.run = run

    def settle(self):
        worker = inject_mac._BORROWED.worker
        if worker is not None:
            worker.join(2.0)

    def test_two_quick_sends_give_back_what_the_user_had(self):
        with mock.patch.object(inject_mac, "_run", self.run), \
                mock.patch.object(inject_mac, "RESTORE_DELAY_SEC", 0.05):
            inject_mac.paste("first")
            inject_mac.paste("second")
            self.settle()
        self.assertEqual(self.board[0], "the user's text")

    def test_a_copy_made_meanwhile_is_kept(self):
        with mock.patch.object(inject_mac, "_run", self.run), \
                mock.patch.object(inject_mac, "RESTORE_DELAY_SEC", 0.1):
            inject_mac.paste("dictated")
            self.board[0] = "copied after the paste"
            self.settle()
        self.assertEqual(self.board[0], "copied after the paste")
        self.assertIn("kept what you copied", inject_mac.take_warnings()[0])

    def test_an_empty_clipboard_is_not_written_back_over_the_draft(self):
        # `pbpaste` says "" for an empty board and for an image alike; writing "" back
        # would take the dictated text away and give nothing.
        self.board[0] = ""
        with mock.patch.object(inject_mac, "_run", self.run), \
                mock.patch.object(inject_mac, "RESTORE_DELAY_SEC", 0.01):
            inject_mac.paste("dictated")
            self.settle()
        self.assertEqual(self.board[0], "dictated")

    def test_a_refusal_cancels_a_restore_that_was_pending(self):
        # Told to press Cmd-V by hand, the user must find the text there — an earlier
        # send's restore landing afterwards would take it away.
        with mock.patch.object(inject_mac, "_run", self.run), \
                mock.patch.object(inject_mac, "RESTORE_DELAY_SEC", 0.1):
            inject_mac.paste("first")
            with mock.patch.object(inject_mac, "frontmost",
                                   return_value=("OldTerm", "com.example.oldterm")):
                self.assertFalse(inject_mac.paste("a\nb"))
            self.settle()
        self.assertEqual(self.board[0], "a\nb")

    def test_a_restore_due_mid_paste_waits_for_that_paste(self):
        # Review 2026-12-06: the second send inherited the debt but only pushed the
        # deadline after its keystroke returned, so a restore due meanwhile put the
        # user's clipboard back under the Cmd-V and that is what got pasted.
        pasted = []

        def slow(argv, stdin=None):
            if argv[0] == "/usr/bin/osascript" and "keystroke" in argv[-1]:
                time.sleep(0.2)
                pasted.append(self.board[0])
                return True, ""
            return self.run(argv, stdin)

        with mock.patch.object(inject_mac, "_run", slow), \
                mock.patch.object(inject_mac, "RESTORE_DELAY_SEC", 0.3):
            inject_mac.paste("first")
            time.sleep(0.15)
            inject_mac.paste("second")
            self.settle()
        self.assertEqual(pasted, ["first", "second"])
        self.assertEqual(self.board[0], "the user's text")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class TestTheOsascriptRouteGivesTheFrontBack(unittest.TestCase):
    """A click on the pill puts Flow in front; without the helper, the pill's record of
    the app before it is what lets the paste still land there."""

    def setUp(self):
        from flow import inject_mac
        self.m = inject_mac
        self.addCleanup(setattr, inject_mac, "last_front", inject_mac.last_front)

    def test_no_record_means_no_activation(self):
        self.m.last_front = None
        self.assertFalse(self.m._give_back())

    def test_a_recorded_pid_is_activated_and_the_caller_asks_again(self):
        self.m.last_front = lambda: 4242
        with mock.patch("flow.ui.mac_activate", return_value=True) as act, \
                mock.patch.object(self.m.time, "sleep"):
            self.assertTrue(self.m._give_back())
        act.assert_called_once_with(4242)

    def test_a_refused_activation_leaves_the_refusal_in_place(self):
        self.m.last_front = lambda: 4242
        with mock.patch("flow.ui.mac_activate", return_value=False):
            self.assertFalse(self.m._give_back())


class TestTerminalsAndEditorsByBundle(unittest.TestCase):
    """Mac parity slice 3: Windows' `BRACKETED_PASTE` and `EDITOR_HOSTS`, by bundle id."""

    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)
        self.addCleanup(inject_mac.use_helper, None)

    def test_a_terminal_that_brackets_pastes_takes_lines(self):
        for bundle in inject_mac.BRACKETED_IDS:
            with self.subTest(bundle=bundle):
                payload, why = inject_mac.prepare("a\nb\n", "Term", bundle)
                self.assertEqual((payload, why), ("a\nb", ""))

    def test_every_bracketing_terminal_is_a_terminal(self):
        self.assertLessEqual(inject_mac.BRACKETED_IDS, inject_mac.TERMINAL_IDS)

    def test_an_editor_that_hosts_a_terminal_loses_only_the_trailing_newline(self):
        for bundle in ("com.microsoft.VSCode", "com.jetbrains.pycharm",
                       "com.todesktop.230313mzl4w4u92"):
            with self.subTest(bundle=bundle):
                self.assertEqual(inject_mac.prepare("a\nb\n", "Code", bundle),
                                 ("a\nb", ""))

    def test_and_a_multi_line_paste_there_is_never_followed_by_return(self):
        helper = FakeHelper(front=(9, "com.microsoft.VSCode", "Code"))
        inject_mac.use_helper(helper)
        self.assertTrue(inject_mac.paste("a\nb", submit=True))
        self.assertEqual(helper.pastes, [(9, False)])
        self.assertIn("not submitted", inject_mac.take_warnings()[0])

    def test_one_line_there_still_submits(self):
        helper = FakeHelper(front=(9, "com.microsoft.VSCode", "Code"))
        inject_mac.use_helper(helper)
        self.assertTrue(inject_mac.paste("make test", submit=True))
        self.assertEqual(helper.pastes, [(9, True)])


class TestTheHelpersPasteboard(unittest.TestCase):
    """The clipboard is NSPasteboard in the helper: every type kept, change-counted."""

    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)
        self.addCleanup(inject_mac.use_helper, None)

    def test_no_restore_asked_for_keeps_nothing(self):
        helper = FakeHelper()
        inject_mac.use_helper(helper)
        inject_mac.paste("hello", restore_clipboard=False)
        self.assertEqual(helper.clips[0][1], 0)
        self.assertNotIn("restore", helper.verbs())

    def test_the_restore_is_soon_after_the_paste(self):
        helper = FakeHelper()
        inject_mac.use_helper(helper)
        inject_mac.paste("hello")
        self.assertEqual(helper.clips[-1], ("restore", inject_mac.HELPER_RESTORE_MS))
        self.assertLessEqual(inject_mac.HELPER_RESTORE_MS, 1000)

    def test_a_clipboard_the_helper_could_not_take_pastes_nothing(self):
        helper = FakeHelper()
        helper.clipboard = lambda verb, *args: "usage"
        inject_mac.use_helper(helper)
        self.assertFalse(inject_mac.paste("hello"))
        self.assertEqual(helper.pastes, [])
        self.assertIn("could not take the clipboard", inject_mac.take_warnings()[0])

    def test_a_copy_kept_by_the_helper_is_said(self):
        from flow.keys_mac import Helper

        helper = Helper("/nonexistent", own_pid=1)
        inject_mac.use_helper(helper)
        helper._line("kept\n")
        self.assertIn("kept what you copied", inject_mac.take_warnings()[0])

    def test_the_helper_source_keeps_every_type_and_counts_changes(self):
        from pathlib import Path

        src = (Path(__file__).resolve().parent.parent / "native"
               / "flow_keys.swift").read_text(encoding="utf-8")
        self.assertIn("pasteboardItems", src)
        self.assertIn("changeCount == ourChange", src)


class TestClipboardAndConcurrencyFixes(unittest.TestCase):
    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)
        self.addCleanup(inject_mac.use_helper, None)
        self.addCleanup(inject_mac._release)

    def test_jxa_false_stdout_is_treated_as_clipboard_failure(self):
        with mock.patch.object(inject_mac, "_run", return_value=(True, "false\n")):
            self.assertFalse(inject_mac.set_clipboard_text("hello"))
        self.assertIn("could not reach the clipboard", inject_mac.take_warnings()[0])

    def test_dictation_and_restore_include_transient_type(self):
        self.assertIn("org.nspasteboard.TransientType", inject_mac._CLIPBOARD_JXA)
        self.assertIn("org.nspasteboard.TransientType", inject_mac._RESTORE_CLIPBOARD_JXA)
        self.assertNotIn("org.nspasteboard.ConcealedType", inject_mac._RESTORE_CLIPBOARD_JXA)

    def test_helper_route_warns_when_prepare_strips_all_characters(self):
        helper = FakeHelper(front=(7, "com.apple.Terminal", "Terminal"))
        inject_mac.use_helper(helper)
        self.assertFalse(inject_mac.paste("\n"))
        self.assertEqual(helper.clips, [])
        self.assertIn("nothing left to paste", inject_mac.take_warnings()[0])

    def test_restore_worker_releases_lock_during_pbpaste_and_rechecks_pending(self):
        import threading

        pbpaste_entered = threading.Event()
        allow_pbpaste = threading.Event()
        pbcopy_calls = []

        def run(argv, stdin=None):
            if argv[0] == "pbpaste":
                pbpaste_entered.set()
                allow_pbpaste.wait(2.0)
                return True, "first"
            if is_native_restore(argv) or argv[0] == "pbcopy":
                pbcopy_calls.append(argv)
                return True, ""
            return True, ""

        with mock.patch.object(inject_mac, "_run", run), \
                mock.patch.object(inject_mac, "RESTORE_DELAY_SEC", 0.01):
            with inject_mac._BORROWED.lock:
                inject_mac._BORROWED.written = "first"
            inject_mac._restore_later("owed")
            self.assertTrue(pbpaste_entered.wait(2.0))
            # Must not deadlock/block _borrow while pbpaste is in flight.
            borrowed = []
            t = threading.Thread(target=lambda: borrowed.append(inject_mac._borrow(True)))
            t.start()
            t.join(1.0)
            self.assertFalse(t.is_alive(), "_borrow blocked on _BORROWED.lock during pbpaste")
            self.assertEqual(borrowed, ["owed"])
            # Cancel pending while pbpaste is still blocked, then unblock.
            inject_mac._release()
            allow_pbpaste.set()
            worker = inject_mac._BORROWED.worker
            if worker is not None:
                worker.join(2.0)
        self.assertEqual(pbcopy_calls, [])

    def test_helper_route_serializes_clip_paste_restore_across_threads(self):
        import threading

        events = []
        first_in_paste = threading.Event()
        release_paste = threading.Event()

        class ConcurrentHelper:
            alive = True
            front = (42, "com.apple.TextEdit", "TextEdit")

            def __init__(self):
                self._paste_lock = threading.RLock()

            def clipboard(self, verb, *args):
                label = base64.b64decode(args[1]).decode() if verb == "clip" else verb
                events.append((verb, label))
                return None

            def paste(self, pid, submit=False, **kw):
                events.append(("paste", len(events)))
                if not first_in_paste.is_set():
                    first_in_paste.set()
                    release_paste.wait(2.0)
                return None

        helper = ConcurrentHelper()
        inject_mac.use_helper(helper)
        t1 = threading.Thread(target=inject_mac.paste, args=("one",))
        t2 = threading.Thread(target=inject_mac.paste, args=("two",))
        t1.start()
        self.assertTrue(first_in_paste.wait(2.0))
        t2.start()
        time.sleep(0.05)
        release_paste.set()
        t1.join(2.0)
        t2.join(2.0)
        self.assertEqual([e[0] for e in events],
                         ["clip", "paste", "restore", "clip", "paste", "restore"])


class TestGroup2MacSecurityHardening(unittest.TestCase):
    def setUp(self):
        inject_mac.take_warnings()
        self.addCleanup(inject_mac.take_warnings)
        self.addCleanup(inject_mac.use_helper, None)
        self.addCleanup(inject_mac._release)

    def test_strip_controls_bare_cr_and_synced_ids(self):
        self.assertIn("com.raphaelamorim.rio", inject_mac.TERMINAL_IDS)
        self.assertIn("dev.kiro.desktop", inject_mac.EDITOR_HOST_IDS)
        self.assertIn("com.kiro.desktop", inject_mac.EDITOR_HOST_IDS)

        payload, why = inject_mac.prepare(
            "ls \x1b[201~x\x1b]52;c;YQ==\x9b\x00\n",
            "Terminal",
            "com.apple.Terminal",
        )
        self.assertEqual((payload, why), ("ls [201~x]52;c;YQ==", ""))

        # Bare CR triggers terminal refusal for unbracketed terminals
        payload, why = inject_mac.prepare("a\rb", "OldTerm", "com.example.oldterm")
        self.assertEqual(payload, "a\rb")
        self.assertIn("each line", why)

        # Bare CR suppresses submit in editor hosts
        helper = FakeHelper(front=(9, "com.microsoft.VSCode", "Code"))
        inject_mac.use_helper(helper)
        self.assertTrue(inject_mac.paste("a\rb", submit=True))
        self.assertEqual(helper.pastes, [(9, False)])
        self.assertIn("not submitted", inject_mac.take_warnings()[0])

    def test_unbracketed_shell_title_disables_brackets_paste_and_browser_web_terminals(self):
        for bundle in ("com.apple.Terminal", "com.googlecode.iterm2"):
            self.assertTrue(inject_mac.brackets_paste(bundle, title="samar — -zsh — 80×24"))
            self.assertTrue(inject_mac.brackets_paste(bundle, title="fish"))
            for title in ("samar — -bash — 80×24", "python3", "python3.12", "sqlite3", "psql", "node", "sh"):
                with self.subTest(bundle=bundle, title=title):
                    self.assertFalse(inject_mac.brackets_paste(bundle, title=title))
                    _p, why = inject_mac.prepare("a\nb", "Terminal", bundle, title=title)
                    self.assertIn("each line", why)

        for browser in ("com.apple.Safari", "com.google.Chrome", "com.microsoft.edgemac",
                        "org.mozilla.firefox", "company.thebrowser.Browser", "com.brave.Browser",
                        "com.operasoftware.Opera", "com.vivaldi.Vivaldi"):
            self.assertTrue(inject_mac.hosts_terminal(browser, title="GitHub Codespaces - Chrome"))
            self.assertFalse(inject_mac.hosts_terminal(browser, title="Inbox - Gmail"))
            self.assertEqual(
                inject_mac.prepare("ls\n", "Chrome", browser, title="JupyterLab - Chrome"),
                ("ls", ""),
            )

        helper = FakeHelper(front=(9, "com.google.Chrome", "Google Chrome"))
        inject_mac.use_helper(helper)
        with mock.patch.object(inject_mac, "_window_title", return_value="ttyd - Google Chrome"):
            self.assertTrue(inject_mac.paste("echo 1\necho 2", hwnd=0, submit=True))
        # hwnd=0 -> window=0 so title not fetched; with hwnd=55 via _paste_with_helper:
        helper2 = FakeHelper(front=(9, "com.google.Chrome", "Google Chrome"))
        wm = mock.Mock()
        wm.window_pid.return_value = 9
        wm.owned_by_flow.return_value = False
        wm.app_names.return_value = ("Google Chrome", "com.google.Chrome", "Google Chrome")
        wm.window_title.return_value = "xterm.js console - Google Chrome"
        import flow  # noqa: PLC0415

        inject_mac.use_helper(helper2)
        with mock.patch.object(flow, "windows_mac", wm, create=True), \
                mock.patch.object(inject_mac, "windows_mac", wm):
            self.assertTrue(inject_mac.paste("echo 1\necho 2", hwnd=55, submit=True))
        self.assertEqual(helper2.pastes, [(9, False)])
        self.assertIn("not submitted", inject_mac.take_warnings()[-1])

    def test_failed_or_empty_frontmost_copies_concealed_and_never_sends_keystrokes(self):
        for ran in (
            Ran(front="", bundle=""),
            Ran(fail="System Events", reason="(-1719)"),
            Ran(fail="System Events", reason="(-1743)"),
            Ran(fail="System Events", reason="unexpected failure"),
        ):
            with self.subTest(reason=ran.reason):
                inject_mac.take_warnings()
                with mock.patch.object(inject_mac, "_run", ran), \
                        mock.patch.object(inject_mac, "_restore_later") as later:
                    ok = inject_mac.paste("secret\x1b[201~ words", submit=True)
                self.assertFalse(ok)
                self.assertEqual(ran.script(), "")
                self.assertEqual(ran.copied(), ["secret[201~ words"])
                later.assert_not_called()
                self.assertTrue(inject_mac.take_warnings())

    def test_unbundled_app_name_guard_and_rejection(self):
        ran = Ran(front="MyCLI Tool-1.0", bundle="")
        with mock.patch.object(inject_mac, "_run", ran), \
                mock.patch.object(inject_mac, "_restore_later"):
            ok = inject_mac.paste("hello", submit=True)
        self.assertTrue(ok)
        script = ran.script()
        self.assertIn('if name of p is not "MyCLI Tool-1.0" then error number 9001', script)
        self.assertIn('if name of p is not "MyCLI Tool-1.0" then error number 9002', script)

        bad_ran = Ran(front='Bad"App', bundle="")
        with mock.patch.object(inject_mac, "_run", bad_ran):
            ok = inject_mac.paste("hello")
        self.assertFalse(ok)
        self.assertEqual(bad_ran.copied(), [])
        self.assertEqual(bad_ran.script(), "")
        self.assertIn("not pasted", inject_mac.take_warnings()[0])

    def test_autogenerated_type_and_concealed_restore_preservation(self):
        self.assertIn("org.nspasteboard.AutoGeneratedType", inject_mac._CLIPBOARD_JXA)

        board = ["password123"]
        calls = []

        def run(argv, stdin=None):
            calls.append((argv, stdin))
            if argv[0] == "pbpaste":
                return True, board[0]
            if argv[0] == "/usr/bin/osascript" and "-l" in argv and "board.types" in argv[-1]:
                return True, "public.utf8-plain-text\norg.nspasteboard.ConcealedType"
            if is_native_clipboard(argv) or is_native_restore(argv):
                board[0] = base64.b64decode(argv[-1]).decode("utf-8")
                return True, ""
            if argv[0] == "/usr/bin/osascript" and is_query(argv[-1]):
                return True, "TextEdit|com.apple.TextEdit"
            return True, ""

        with mock.patch.object(inject_mac, "_run", run), \
                mock.patch.object(inject_mac, "RESTORE_DELAY_SEC", 0.01):
            self.assertTrue(inject_mac.paste("dictated"))
            worker = inject_mac._BORROWED.worker
            if worker is not None:
                worker.join(2.0)
        self.assertEqual(board[0], "password123")
        restore_writes = [argv for argv, _s in calls if is_native_clipboard(argv)]
        self.assertEqual(len(restore_writes), 2)

    def test_set_clipboard_text_uses_live_helper_when_running(self):
        helper = FakeHelper()
        inject_mac.use_helper(helper)
        self.assertTrue(inject_mac.set_clipboard_text("copied via helper"))
        self.assertEqual(helper.copied(), ["copied via helper"])
        self.assertEqual(helper.clips[0][:2], ("clip", 0))

    def test_target_problem_returns_secure_input_for_secure_input_and_password_field(self):
        from flow import landing

        with mock.patch.object(inject_mac.windows_mac, "is_secure_input", return_value=True), \
                mock.patch.object(inject_mac.windows_mac, "is_password_field", return_value=False):
            self.assertEqual(inject_mac.target_problem(1), landing.SECURE_INPUT)

        with mock.patch.object(inject_mac.windows_mac, "is_secure_input", return_value=False), \
                mock.patch.object(inject_mac.windows_mac, "is_password_field", return_value=True):
            self.assertEqual(inject_mac.target_problem(1), landing.SECURE_INPUT)
