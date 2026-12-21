"""Screen context: a picture of one window, sent with one question (decisions.md
2026-12-03).

Three layers, tested apart. `flow.screen` takes and deletes the picture. `flow.refine`
hands it to the CLI that can take one, and only that one. The session arms it on a
press, spends it on the next question, and says so as it leaves.

No real CLI is started and no real window is pictured, except in the last class, which
pictures a window this test creates and runs only on Windows.
"""

import os
import struct
import sys
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

import flow.refine as refine_mod
from flow import screen
from flow.session import CONVERSE, Session


def shot(app: str = "chrome.exe") -> screen.Shot:
    """A real picture on disk, the shape `capture` returns."""
    rgb = bytes([255, 0, 0] * 4 + [0, 0, 255] * 4) * 2
    return screen.save(rgb, 8, 2, app)


# -- flow.screen ---------------------------------------------------------------


class TestPicture(unittest.TestCase):
    def test_the_png_decodes_to_the_pixels_given(self):
        rgb = bytes(range(2 * 3 * 3))  # 3 wide, 2 high
        data = screen.png(rgb, 3, 2)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", data[16:24])
        self.assertEqual((width, height), (3, 2))
        idat = data.index(b"IDAT")
        length = struct.unpack(">I", data[idat - 4:idat])[0]
        raw = zlib.decompress(data[idat + 4:idat + 4 + length])
        # Filter byte 0 in front of each row, then the row as given.
        self.assertEqual(raw, b"\x00" + rgb[:9] + b"\x00" + rgb[9:])

    def test_a_wrong_sized_buffer_is_refused(self):
        with self.assertRaises(ValueError):
            screen.png(b"\x00" * 10, 3, 2)

    def test_a_big_window_is_shrunk_with_its_shape_kept(self):
        self.assertEqual(screen.scaled(3840, 2160), (1600, 900))
        self.assertEqual(screen.scaled(1000, 3200), (500, 1600))

    def test_a_small_window_is_never_grown(self):
        self.assertEqual(screen.scaled(800, 600), (800, 600))

    def test_each_picture_gets_a_folder_holding_only_itself(self):
        # claude is granted the folder, and a grant covers everything in it.
        a, b = shot(), shot()
        try:
            self.assertNotEqual(a.folder, b.folder)
            self.assertEqual(os.listdir(a.folder), [screen.FILE_NAME])
            self.assertEqual(os.path.dirname(a.path), a.folder)
        finally:
            screen.discard(a)
            screen.discard(b)

    def test_discard_removes_the_folder_and_is_safe_twice(self):
        s = shot()
        screen.discard(s)
        self.assertFalse(os.path.exists(s.folder))
        screen.discard(s)
        screen.discard(None)

    def test_no_window_is_a_sentence_not_a_crash(self):
        got, why = screen.capture(None)
        self.assertIsNone(got)
        self.assertTrue(why)

    def test_off_windows_it_says_so_rather_than_picturing_the_whole_screen(self):
        # A Mac pictures through the helper now (Mac parity slice 6); Linux still has no
        # window to picture, and says so rather than taking the whole screen.
        with mock.patch.object(screen.sys, "platform", "linux"):
            got, why = screen.capture(1234)
        self.assertIsNone(got)
        self.assertIn("Windows", why)


# -- flow.refine ---------------------------------------------------------------


class TestCliTakesAnImage(unittest.TestCase):
    def cli(self, name):
        return refine_mod.named(name)

    def test_codex_and_claude_are_the_measured_ones(self):
        self.assertTrue(refine_mod.sees_images(self.cli("codex")))
        self.assertTrue(refine_mod.sees_images(self.cli("claude")))
        self.assertFalse(refine_mod.sees_images(self.cli("kiro-cli")))

    def test_codex_gets_the_file_before_its_stdin_dash(self):
        argv = refine_mod.shown(self.cli("codex"), r"C:\t\flow-screen-x\screen.png").argv
        i = argv.index("-i")
        self.assertEqual(argv[i + 1], r"C:\t\flow-screen-x\screen.png")
        self.assertEqual(argv[:2], ("codex", "exec"))
        self.assertEqual(argv[-1], "-")

    def test_claude_is_granted_the_pictures_own_folder_only(self):
        argv = refine_mod.shown(self.cli("claude"), os.path.join("T", "flow-screen-x",
                                                                  "screen.png")).argv
        i = argv.index("--add-dir")
        self.assertEqual(argv[i + 1], os.path.join("T", "flow-screen-x"))
        self.assertEqual(argv[-1], "-p")

    def test_the_value_is_followed_by_a_flag_even_when_tuned(self):
        # Both flags take a list in their CLI's parser: a positional after the value
        # would be read as a second image or folder.
        for name in ("codex", "claude"):
            c = refine_mod.tuned(self.cli(name), model="m", effort="low")
            argv = refine_mod.shown(c, os.path.join("T", "d", "screen.png")).argv
            flag = c.image_flag or c.image_dir_flag
            after = argv[argv.index(flag) + 2]
            self.assertTrue(after.startswith("-"), (name, argv))

    def test_a_cli_with_no_route_is_returned_unchanged(self):
        kiro = self.cli("kiro-cli")
        self.assertIs(refine_mod.shown(kiro, "x.png"), kiro)


class TestOnlyOneVendorSeesThePicture(unittest.TestCase):
    def test_a_failure_does_not_fall_back_to_another_cli(self):
        seen = []

        def record(cli, prompt, **kw):
            seen.append(cli.name)
            return None, f"{cli.name} timed out"

        clis = [refine_mod.named("codex"), refine_mod.named("claude")]
        with mock.patch.object(refine_mod, "available", return_value=clis), \
                mock.patch.object(refine_mod, "_invoke", side_effect=record):
            out, _reason, _who = refine_mod._invoke_any(None, "p", timeout=1.0,
                                                        image="x.png")
        self.assertIsNone(out)
        self.assertEqual(seen, ["codex"])

    def test_without_a_picture_the_fallback_is_unchanged(self):
        seen = []

        def record(cli, prompt, **kw):
            seen.append(cli.name)
            return None, "nope"

        clis = [refine_mod.named("codex"), refine_mod.named("claude")]
        with mock.patch.object(refine_mod, "available", return_value=clis), \
                mock.patch.object(refine_mod, "_invoke", side_effect=record):
            refine_mod._invoke_any(None, "p", timeout=1.0)
        self.assertEqual(seen, ["codex", "claude"])

    def test_a_cli_that_cannot_see_is_skipped_not_asked_blind(self):
        seen = []

        def record(cli, prompt, **kw):
            seen.append(cli.name)
            return "an answer", ""

        clis = [refine_mod.named("kiro-cli"), refine_mod.named("claude")]
        with mock.patch.object(refine_mod, "available", return_value=clis), \
                mock.patch.object(refine_mod, "_invoke", side_effect=record):
            out, _reason, who = refine_mod._invoke_any(None, "p", timeout=1.0,
                                                       image="x.png")
        self.assertEqual(seen, ["claude"])
        self.assertEqual(who.name, "claude")

    def test_none_that_can_see_means_nothing_is_sent(self):
        with mock.patch.object(refine_mod, "available",
                               return_value=[refine_mod.named("kiro-cli")]), \
                mock.patch.object(refine_mod, "_invoke") as spy:
            out, reason, _who = refine_mod._invoke_any(None, "p", timeout=1.0,
                                                       image="x.png")
        spy.assert_not_called()
        self.assertIsNone(out)
        self.assertIn("not sent", reason)

    def test_a_pinned_cli_that_cannot_see_is_refused(self):
        with mock.patch.object(refine_mod, "_invoke") as spy:
            out, reason, _who = refine_mod._invoke_any(refine_mod.named("kiro-cli"), "p",
                                                       timeout=1.0, image="x.png")
        spy.assert_not_called()
        self.assertIsNone(out)
        self.assertIn("kiro-cli", reason)


class TestThePrompt(unittest.TestCase):
    def sent(self, **kw):
        got = {}

        def capture(cli, prompt, **kwargs):
            got["prompt"], got["image"] = prompt, kwargs.get("image")
            return "fine", "", refine_mod.named("claude")

        with mock.patch.object(refine_mod, "_invoke_any", side_effect=capture):
            refine_mod.ask("what is this error", **kw)
        return got

    def test_the_path_and_app_follow_the_question(self):
        got = self.sent(image=r"C:\t\screen.png", image_app="Code.exe")
        prompt = got["prompt"]
        self.assertIn("SCREEN: a screenshot", prompt)
        self.assertIn(r"(file: C:\t\screen.png)", prompt)
        self.assertIn("(Code.exe)", prompt)
        self.assertGreater(prompt.index("SCREEN:"), prompt.index("what is this error"))
        self.assertEqual(got["image"], r"C:\t\screen.png")

    def test_the_picture_does_not_take_over_what_this_project_means(self):
        # Found by the owner, 2026-12-05: with a picture on every Ask, "tell me about
        # this project" was answered from the window (Flow) instead of the working
        # folder (another repository) - "you directly jump into the screen". The
        # line used to say the question "is about what it shows".
        prompt = self.sent(image=r"C:\t\screen.png")["prompt"]
        self.assertNotIn("the question is about what it shows", prompt)
        self.assertIn("working folder", prompt)
        self.assertIn("say which", prompt)

    def test_without_a_picture_the_prompt_says_nothing_about_a_screen(self):
        got = self.sent()
        self.assertNotIn("SCREEN", got["prompt"])
        self.assertIsNone(got["image"])


# -- the session ---------------------------------------------------------------


class FakeMic:
    level_db = -60.0

    def start(self) -> None: ...

    def stop(self) -> None: ...

    @property
    def active(self) -> bool:
        return True

    def restart(self) -> None: ...

    def drain(self):
        return []


class FakeAsr:
    def load(self, final=None) -> None: ...

    def text(self, audio, *, final=False, hotwords="") -> str:
        return ""


def session() -> Session:
    s = Session(asr=FakeAsr(), mic=FakeMic())
    s.window_probe = lambda: 4242
    s.target_app = "chrome.exe"
    return s


def settle(s: Session, done, limit: float = 2.0) -> None:
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        s.pump_results()
        if done():
            return
        time.sleep(0.01)


class TestArming(unittest.TestCase):
    def test_a_press_pictures_the_window_and_says_which_app(self):
        s = session()
        made = shot("chrome.exe")
        try:
            with mock.patch.object(screen, "capture", return_value=(made, "")) as cap:
                s.arm_screen()
                settle(s, lambda: s.screen_armed)
            cap.assert_called_once_with(4242, "chrome.exe")
            self.assertIs(s.screen_shot, made)
            notes = [e.text for e in s.events() if e.kind == "note"]
            self.assertTrue(any("chrome window goes with the next question" in n
                                for n in notes), notes)
        finally:
            screen.discard(made)

    def test_a_second_press_drops_it_and_deletes_the_file(self):
        s = session()
        made = shot()
        with mock.patch.object(screen, "capture", return_value=(made, "")):
            s.arm_screen()
            settle(s, lambda: s.screen_armed)
            s.arm_screen()
        self.assertFalse(s.screen_armed)
        self.assertFalse(os.path.exists(made.folder))

    def test_a_capture_that_lands_after_a_second_press_is_thrown_away(self):
        s = session()
        made = shot()
        with mock.patch.object(screen, "capture", return_value=(made, "")):
            s._screen_gen += 1
            s._screen_taken(s._screen_gen - 1, made, "")
        self.assertFalse(s.screen_armed)
        self.assertFalse(os.path.exists(made.folder))

    def test_a_refusal_is_said_and_nothing_is_armed(self):
        s = session()
        with mock.patch.object(screen, "capture",
                               return_value=(None, "that window is minimised")):
            s.arm_screen()
            settle(s, lambda: not s._screen_taking)
        self.assertFalse(s.screen_armed)
        self.assertIn("that window is minimised",
                      [e.text for e in s.events() if e.kind == "note"])

    def test_with_no_pill_there_is_nothing_to_picture(self):
        s = session()
        s.window_probe = None
        with mock.patch.object(screen, "capture") as cap:
            s.arm_screen()
        cap.assert_not_called()
        self.assertFalse(s.screen_armed)

    def test_quitting_deletes_an_unused_picture(self):
        s = session()
        made = shot()
        s.screen_shot = made
        s.close()
        self.assertFalse(os.path.exists(made.folder))


class TestSpentOnOneQuestion(unittest.TestCase):
    def ask_with(self, s: Session, fake):
        s.toggle_mode(to=CONVERSE)
        s.draft.set("what does this error mean")
        with mock.patch("flow.session.ask", side_effect=fake):
            s.send()
            settle(s, lambda: bool(s.reply))

    def test_the_next_question_carries_it_and_the_file_is_gone_after(self):
        s = session()
        made = shot("Code.exe")
        s.screen_shot = made
        got = {}

        def fake(question, **kw):
            got.update(kw)
            got["existed"] = os.path.exists(kw["image"])
            return "It means the port is taken.", "claude"

        self.ask_with(s, fake)
        self.assertEqual(got["image"], made.path)
        self.assertEqual(got["image_app"], "Code.exe")
        self.assertTrue(got["existed"])
        self.assertFalse(os.path.exists(made.folder))
        self.assertFalse(s.screen_armed)

    def test_the_note_names_the_app_as_it_leaves(self):
        s = session()
        s.screen_shot = shot("Code.exe")
        self.ask_with(s, lambda q, **kw: ("ok", "claude"))
        notes = [e.text for e in s.events() if e.kind == "note"]
        self.assertTrue(any(n.startswith("asking") and "screen: Code" in n
                            for n in notes), notes)

    def test_a_failed_answer_still_deletes_the_picture(self):
        s = session()
        made = shot()
        s.screen_shot = made

        def boom(question, **kw):
            raise RuntimeError("the CLI went away")

        s.toggle_mode(to=CONVERSE)
        s.draft.set("what is this")
        # The worker thread dies on purpose here; keep its traceback out of the run.
        with mock.patch("flow.session.ask", side_effect=boom), \
                mock.patch("threading.excepthook", lambda args: None):
            s.send()
            settle(s, lambda: not os.path.exists(made.folder))
        self.assertFalse(os.path.exists(made.folder))

    def test_the_question_after_goes_without_it(self):
        s = session()
        s.screen_shot = shot()
        self.ask_with(s, lambda q, **kw: ("first", "claude"))
        got = {}

        def second(question, **kw):
            got.update(kw)
            return "second", "claude"

        s.reply = ""
        self.ask_with(s, second)
        self.assertIsNone(got["image"])

    def test_a_pinned_agent_that_takes_no_picture_is_asked_without_it(self):
        # The owner, 2026-12-05: with the screen on "always" and kiro-cli pinned, every
        # Ask was refused; send the question, leave the picture.
        s = session()
        s._cli = refine_mod.named("kiro-cli")
        made = shot("Code.exe")
        s.screen_shot = made
        got = {}

        def fake(question, **kw):
            got.update(kw)
            return "It means the port is taken.", "kiro-cli"

        self.ask_with(s, fake)
        self.assertIsNone(got["image"])
        self.assertEqual(s.reply, "It means the port is taken.")
        self.assertFalse(os.path.exists(made.folder))
        notes = [e.text for e in s.events() if e.kind == "note"]
        self.assertIn("kiro-cli takes no picture - asking without it", notes)
        self.assertFalse(any("screen:" in n for n in notes), notes)
        self.assertFalse([e for e in s.exchanges if e.get("screen")])

    def test_a_pinned_agent_that_takes_one_still_gets_it(self):
        s = session()
        s._cli = refine_mod.named("claude")
        made = shot("Code.exe")
        s.screen_shot = made
        got = {}

        def fake(question, **kw):
            got.update(kw)
            return "ok", "claude"

        self.ask_with(s, fake)
        self.assertEqual(got["image"], made.path)

    def test_the_title_is_never_in_what_is_sent_or_kept(self):
        s = session()
        s.target_title = "Secret plans - Inbox"
        s.screen_shot = shot("chrome.exe")
        got = {}

        def fake(question, **kw):
            got["all"] = repr((question, kw))
            return "ok", "claude"

        self.ask_with(s, fake)
        self.assertNotIn("Secret plans", got["all"])
        asked = [e for e in s.exchanges if e.get("screen")]
        self.assertEqual(asked[0]["screen"], "chrome.exe")


# -- the setting, and a question that waits for its picture (2026-12-04) ---------


class TestTheSetting(unittest.TestCase):
    def test_the_default_is_the_eye(self):
        self.assertEqual(session().screen_mode, "click")

    def test_never_refuses_a_picture_and_says_where_to_turn_it_on(self):
        s = session()
        s.set_screen_mode("never")
        with mock.patch.object(screen, "capture") as cap:
            s.want_screen(True)
        cap.assert_not_called()
        self.assertFalse(s.screen_armed)
        notes = [e.text for e in s.events() if e.kind == "note"]
        self.assertTrue(any("Flow Home" in n for n in notes), notes)

    def test_turning_it_off_drops_a_waiting_picture(self):
        s = session()
        made = shot()
        s.screen_shot = made
        s.set_screen_mode("never")
        self.assertFalse(s.screen_armed)
        self.assertFalse(os.path.exists(made.folder))

    def test_an_unknown_mode_is_refused(self):
        with self.assertRaises(ValueError):
            session().set_screen_mode("sometimes")

    def test_it_survives_a_restart_and_a_bad_value_reads_as_the_default(self):
        import json
        import tempfile

        from flow.profile import Profile

        path = Path(tempfile.mkdtemp()) / "profile.json"
        p = Profile(path)
        s = Session(asr=FakeAsr(), mic=FakeMic(), profile=p)
        s.set_screen_mode("always")
        self.assertEqual(Profile(path).screen, "always")
        data = json.loads(path.read_text(encoding="utf-8"))
        data["screen"] = "sometimes"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(Profile(path).screen, "click")

    def hold(self, s: Session, mode: str):
        s.screen_mode = mode
        with mock.patch.object(s, "start"), mock.patch.object(s, "want_screen") as want:
            s.talk_start()
        return want

    def test_always_pictures_the_window_on_every_ask_hold(self):
        s = session()
        s.toggle_mode(to=CONVERSE)
        self.hold(s, "always").assert_called_once_with(True)

    def test_the_eye_and_never_take_no_picture_on_a_hold(self):
        s = session()
        s.toggle_mode(to=CONVERSE)
        self.hold(s, "click").assert_not_called()
        self.hold(s, "never").assert_not_called()

    def test_always_takes_no_picture_of_dictation(self):
        self.hold(session(), "always").assert_not_called()

    def test_asking_twice_for_the_picture_takes_one(self):
        s = session()
        made = shot()
        try:
            with mock.patch.object(screen, "capture", return_value=(made, "")) as cap:
                s.want_screen(True)
                s.want_screen(True)
                settle(s, lambda: s.screen_armed)
                s.want_screen(True)
            cap.assert_called_once()
        finally:
            screen.discard(made)


class TestAQuestionWaitsForItsPicture(unittest.TestCase):
    """The eye clicked a moment before the release: the picture is still being taken
    when the question is ready, and the question waits for it - never for long."""

    def send(self, s: Session, fake):
        s.toggle_mode(to=CONVERSE)
        s.draft.set("what is this")
        s.send()

    def test_it_goes_with_the_picture_once_the_picture_lands(self):
        s = session()
        made = shot("Code.exe")
        got = {}

        def fake(question, **kw):
            got.update(kw)
            return "ok", "claude"

        with mock.patch("flow.session.ask", side_effect=fake):
            s._screen_taking = True
            s._screen_gen += 1
            self.send(s, fake)
            self.assertFalse(s.asking)
            s._screen_taken(s._screen_gen, made, "")
            settle(s, lambda: bool(s.reply))
        self.assertEqual(got["image"], made.path)
        self.assertFalse(os.path.exists(made.folder))

    def test_leaving_it_out_while_it_waits_sends_the_question_without_it(self):
        s = session()
        got = {}

        def fake(question, **kw):
            got.update(kw)
            return "ok", "claude"

        with mock.patch("flow.session.ask", side_effect=fake):
            s._screen_taking = True
            self.send(s, fake)
            s.want_screen(False)
            settle(s, lambda: bool(s.reply))
        self.assertIsNone(got["image"])

    def test_a_window_that_never_answers_does_not_hold_the_question(self):
        s = session()
        got = {}

        def fake(question, **kw):
            got.update(kw)
            return "ok", "claude"

        with mock.patch("flow.session.ask", side_effect=fake), \
                mock.patch("flow.session.SCREEN_WAIT_SEC", 0.05):
            s._screen_taking = True
            self.send(s, fake)
            settle(s, lambda: bool(s.reply))
        self.assertIsNone(got["image"])
        notes = [e.text for e in s.events() if e.kind == "note"]
        self.assertTrue(any("in time" in n for n in notes), notes)

    def test_the_answer_remembers_which_window_it_saw(self):
        s = session()
        s.screen_shot = shot("Code.exe")
        with mock.patch("flow.session.ask", return_value=("ok", "claude")):
            self.send(s, None)
            settle(s, lambda: bool(s.reply))
        self.assertEqual(s.screen_seen, "Code")


# -- the outline and the eye ---------------------------------------------------


class TestTheOutline(unittest.TestCase):
    def test_four_bars_inside_the_window_edge(self):
        from flow.outline import bars

        top, bottom, left, right = bars((100, 50, 500, 350), t=3)
        self.assertEqual(top, (100, 50, 400, 3))
        self.assertEqual(bottom, (100, 347, 400, 3))
        self.assertEqual(left, (100, 53, 3, 294))
        self.assertEqual(right, (497, 53, 3, 294))

    def test_the_glow_is_strongest_at_the_edge_and_fades_outward(self):
        from flow.outline import glow

        pieces = glow((100, 100, 500, 400), screen=(0, 0, 1920, 1080), rings=3, width=2)
        self.assertEqual(len(pieces), 12, "four bars a ring")
        alphas = [a for *_r, a in pieces]
        self.assertEqual(alphas[0:4], [alphas[0]] * 4, "a ring is one opacity")
        self.assertGreater(alphas[0], alphas[4])
        self.assertGreater(alphas[4], alphas[8])
        self.assertGreater(alphas[8], 0)
        first_top, last_top = pieces[0], pieces[8]
        self.assertEqual(first_top[:4], (98, 98, 404, 2), "just outside the window")
        self.assertEqual(last_top[:4], (94, 94, 412, 2))

    def test_a_maximised_window_glows_inward(self):
        from flow.outline import glow

        pieces = glow((0, 0, 1920, 1080), screen=(0, 0, 1920, 1080), rings=3, width=2)
        for x, y, w, h, _a in pieces:
            self.assertTrue(x >= 0 and y >= 0 and x + w <= 1920 and y + h <= 1080,
                            "every bar is on the screen")
        self.assertEqual(pieces[0][:4], (0, 0, 1920, 2), "the strongest ring at the edge")
        self.assertEqual(pieces[8][:4], (4, 4, 1912, 2))

    def test_only_the_side_against_the_screen_turns_inward(self):
        from flow.outline import glow

        # Snapped to the left half: the left edge is the screen's, the rest are free.
        top = glow((0, 100, 960, 900), screen=(0, 0, 1920, 1080), rings=2, width=3)[0]
        self.assertEqual(top[:4], (0, 97, 963, 3))

    def test_no_window_means_no_frame(self):
        self.assertIsNone(screen.frame(None))
        self.assertIsNone(screen.frame(0))


class TestTheEye(unittest.TestCase):
    """Ask's eye on the compact pill: what it says, and what a click on it does."""

    def pill(self, **session_attrs):
        from test_ui_compact import panel_pill

        p = panel_pill(mode=CONVERSE)
        p._panel_open = True
        p._panel_mode = CONVERSE
        p.lite = False
        p.session.screen_mode = "click"
        p.session.screen_shot = None
        p.session.screen_taking = False
        p.session.screen_seen = ""
        p.session.target_app = "chrome.exe"
        for k, v in session_attrs.items():
            setattr(p.session, k, v)
        return p

    def test_it_offers_the_window_you_were_in(self):
        p = self.pill()
        self.assertEqual(p._eye(), ("off", "show chrome"))
        p._draw()
        self.assertIn("show chrome", [t[1] for t in p.canvas.texts])

    def test_it_says_what_is_going_and_what_was_seen(self):
        made = shot("Code.exe")
        try:
            self.assertEqual(self.pill(screen_shot=made)._eye(), ("on", "sending Code"))
        finally:
            screen.discard(made)
        self.assertEqual(self.pill(screen_taking=True)._eye()[0], "taking")
        p = self.pill(screen_seen="Code")
        p._panel_result = "the answer"
        self.assertEqual(p._eye(), ("seen", "saw Code"))

    def test_it_is_not_there_when_the_setting_says_never_or_in_lite(self):
        self.assertIsNone(self.pill(screen_mode="never")._eye())
        p = self.pill()
        p.lite = True
        self.assertIsNone(p._eye())

    def test_refine_keeps_its_grounding_note(self):
        from flow.session import REFINE

        p = self.pill()
        p._panel_mode = REFINE
        self.assertIsNone(p._eye())

    def click_eye(self, p):
        layout = p._panel_layout()
        x1, y1, x2, y2 = p._eye_rect(layout, p._eye()[1])
        p.design = lambda v: v
        p._panel_click(mock.Mock(x=(x1 + x2) // 2, y=(y1 + y2) // 2))

    def test_a_click_asks_for_the_picture_and_a_second_leaves_it_out(self):
        p = self.pill()
        self.click_eye(p)
        p.session.want_screen.assert_called_once_with(True)
        made = shot()
        try:
            p = self.pill(screen_shot=made)
            self.click_eye(p)
            p.session.want_screen.assert_called_once_with(False)
        finally:
            screen.discard(made)

    def test_the_outline_follows_the_picture(self):
        import flow.ui_compact as uc

        made = screen.Shot(path="x", folder="y", app="Code.exe", width=1, height=1,
                           hwnd=777)
        p = self.pill(screen_shot=made)
        outline = mock.Mock(shown=None)
        with mock.patch.object(uc.outline_mod, "Outline", return_value=outline), \
                mock.patch.object(uc.screen_mod, "frame",
                                  return_value=(1, 2, 300, 400)) as where:
            p._sync_outline()
            where.assert_called_once_with(777)
            outline.show.assert_called_once_with((1, 2, 300, 400))
            p.session.screen_shot = None
            p._sync_outline()
            outline.hide.assert_called_once_with()


# -- a real window -------------------------------------------------------------


@unittest.skipUnless(sys.platform == "win32", "pictures a real window")
class TestARealWindow(unittest.TestCase):
    def test_a_tk_window_comes_back_as_a_png_of_its_colour(self):
        import tkinter as tk

        root = tk.Tk()
        try:
            root.geometry("300x200+50+50")
            root.configure(bg="#ff0000")
            root.update()
            time.sleep(0.2)
            root.update()
            hwnd = int(root.wm_frame(), 16)
            got, why = screen.capture(hwnd, "python.exe")
        finally:
            root.destroy()
        self.assertEqual(why, "")
        try:
            self.assertEqual(os.listdir(got.folder), [screen.FILE_NAME])
            with open(got.path, "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
            self.assertGreaterEqual(got.width, 300)
        finally:
            screen.discard(got)


if __name__ == "__main__":
    unittest.main()


# -- say it (2026-12-04, "Say it") ------------------------------------------------


class TestWordsThatAskToSee(unittest.TestCase):
    def test_asking_to_be_shown(self):
        for words in ("what's on my screen", "What do you see now",
                      "can you see this", "what is in the current window", "take a look at my screen",
                      "explain the screenshot", "is the build green on the screen"):
            self.assertTrue(screen.asks_to_see(words), words)

    def test_merely_mentioning_seeing_is_not_asking(self):
        for words in ("do you see a problem with that approach", "see you tomorrow",
                      "how do I open a new window in Tk", "what is two plus two",
                      "screen the candidates first", "",
                      "is the build green on screen", "what is in this window",
                      "check that window", "tell me what you see",
                      "look at this error", "look at that"):
            self.assertFalse(screen.asks_to_see(words), words)


class TestSayingIt(unittest.TestCase):
    """In Ask, words that ask to be shown the screen picture the window you were in."""

    def ask_aloud(self, s: Session, words: str, made, fake=None):
        got = {}

        def answer(question, **kw):
            got.update(kw)
            return "It is a stack trace.", "claude"

        s.toggle_mode(to=CONVERSE)
        s.draft.set(words)
        with mock.patch.object(screen, "capture", return_value=(made, "")) as cap, \
                mock.patch("flow.session.ask", side_effect=fake or answer):
            s.send()
            settle(s, lambda: bool(s.reply))
        return got, cap

    def test_asking_what_is_on_screen_sends_the_window(self):
        s = session()
        made = shot("Code.exe")
        got, cap = self.ask_aloud(s, "what's on my screen", made)
        cap.assert_called_once_with(4242, "chrome.exe")
        self.assertEqual(got["image"], made.path)
        self.assertFalse(os.path.exists(made.folder), "deleted once answered")
        notes = [e.text for e in s.events() if e.kind == "note"]
        self.assertTrue(any(n.startswith("asking") and "screen: Code" in n for n in notes),
                        notes)

    def test_any_other_question_pictures_nothing(self):
        s = session()
        made = shot()
        try:
            got, cap = self.ask_aloud(s, "what does the session module do", made)
            cap.assert_not_called()
            self.assertIsNone(got["image"])
        finally:
            screen.discard(made)

    def test_never_means_never_even_when_asked(self):
        s = session()
        s.set_screen_mode("never")
        made = shot()
        try:
            got, cap = self.ask_aloud(s, "what's on my screen", made)
            cap.assert_not_called()
            self.assertIsNone(got["image"])
        finally:
            screen.discard(made)

    def test_a_question_typed_in_flow_home_is_not_pictured(self):
        # Typed there, the window in front is Flow Home itself.
        s = session()
        s.toggle_mode(to=CONVERSE)
        with mock.patch.object(screen, "capture") as cap, \
                mock.patch("flow.session.ask", return_value=("ok", "claude")):
            s.ask_typed("what is on my screen") if hasattr(s, "ask_typed") else \
                s._start_ask("what is on my screen", typed=True)
            settle(s, lambda: bool(s.reply))
        cap.assert_not_called()


class TestSayingItToTheLiveVoice(unittest.TestCase):
    """With the live voice on, Flow hears the words too, and the task the voice hands over
    a moment later carries the picture."""

    def setUp(self):
        self.s = session()
        self.s.toggle_mode(to=CONVERSE)
        self.s.live = mock.Mock(talking=False)
        self.addCleanup(self.s.close)

    def test_the_words_picture_the_window_before_the_task_arrives(self):
        made = shot("Code.exe")
        got = {}

        def answer(question, **kw):
            got.update(kw)
            return "A failing test.", "claude"

        with mock.patch.object(screen, "capture", return_value=(made, "")) as cap, \
                mock.patch("flow.session.ask", side_effect=answer):
            self.s._route("what do you see now")
            settle(self.s, lambda: self.s.screen_armed)
            cap.assert_called_once()
            # The voice's hand-off, in its own words.
            self.s._start_ask("Describe the error in the window", live_task=True)
            settle(self.s, lambda: "image" in got)
        self.assertEqual(got["image"], made.path)

    def test_model_delegation_text_alone_does_not_capture_the_screen(self):
        # SEC-34: model-authored delegation text must not authorize a screenshot
        # unless the user's own speech or screen_mode/eye click already requested it.
        made = shot("Code.exe")
        got = {}

        def answer(question, **kw):
            got.update(kw)
            return "No image was sent.", "claude"

        with mock.patch.object(screen, "capture", return_value=(made, "")) as cap, \
                mock.patch("flow.session.ask", side_effect=answer):
            self.s._start_ask("What is on the user's screen?", live_task=True)
            settle(self.s, lambda: "image" in got)
        cap.assert_not_called()
        self.assertIsNone(got["image"])

    def test_other_words_picture_nothing(self):
        with mock.patch.object(screen, "capture") as cap:
            self.s._route("how many files are in this folder")
        cap.assert_not_called()


class TestStaleCleanup(unittest.TestCase):
    def test_cleanup_stale_removes_old_dirs_and_keeps_active_ones(self):
        import tempfile
        stale = tempfile.mkdtemp(prefix="flow-screen-")
        active_shot = shot()
        try:
            old_t = time.time() - 7200
            os.utime(stale, (old_t, old_t))
            os.utime(active_shot.folder, (old_t, old_t))
            removed = screen.cleanup_stale(max_age_sec=3600)
            self.assertGreaterEqual(removed, 1)
            self.assertFalse(os.path.exists(stale))
            self.assertTrue(os.path.exists(active_shot.folder))
        finally:
            screen.discard(active_shot)
            if os.path.exists(stale):
                os.rmdir(stale)
