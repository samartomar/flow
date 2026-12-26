"""The redesign's split pill, exercised through its draw and frame seams."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flow.ui_compact as uc  # noqa: E402
from flow.profile import Profile  # noqa: E402
from flow.session import CONVERSE, DICTATE, Event, REFINE, Session, State  # noqa: E402
from test_ui_compact import bodies, panel_pill, pill  # noqa: E402
from test_job_card import card_pill as job_card_pill, news as job_news, waiting_job  # noqa: E402
from test_busy_card import busy as busy_news, card_pill as busy_card_pill  # noqa: E402
from test_menu import FakeMenu, FakeVar  # noqa: E402


@mock.patch("flow.ui_compact.sys.platform", "win32")
class TestWindowsWorkspacePill(unittest.TestCase):
    def test_pin_returns_to_bar_without_losing_target(self):
        for platform in ("darwin", "win32"):
            with mock.patch.object(uc.sys, "platform", platform):
                p = panel_pill(mode=DICTATE, armed=False, pinned=123, pinned_name="Editor")
                p.session.flow_window = mock.Mock()
                p._say(p._pin_line())
                self.assertTrue(p._idle_bar())
                self.assertFalse(p._notice_visible())
                p._hovering = True
                self.assertFalse(p._idle_bar())
                self.assertEqual(p.pinned, 123)
                p._hovering = False
                p._say("not pasted: editor closed")
                self.assertFalse(p._idle_bar())

    def test_hover_expands_the_idle_bar_at_the_same_scaled_centre(self):
        for scale in (1, 1.25, 1.5, 2, 3):
            with self.subTest(scale=scale):
                p = panel_pill(mode=DICTATE, armed=False, x=500, y=400, k=scale)
                p.session.flow_window = mock.Mock()
                p._draw()
                self.assertEqual((p._shell_w, p._shell_h), (40, 8))
                rest = p._shell_xy
                p.tk = mock.Mock()
                p.winfo_rootx = lambda: p._shell_xy[0]
                p.winfo_rooty = lambda: p._shell_xy[1]
                p.winfo_pointerxy = lambda: (500 + p.dev(91), 400 + p.dev(17))
                p._pump_split()
                self.assertEqual(p._shell_xy, (500, 400))
                p._set_split(True)
                self.assertEqual(p._split_tooltip()[0], "Dictate into Notes")
                p.winfo_pointerxy = lambda: (500 + p.dev(144), 400 + p.dev(17))
                p._pump_split()
                self.assertEqual(p._split_tooltip()[0], "Ask")
                p.winfo_pointerxy = lambda: (0, 0)
                p._pump_split()
                with mock.patch.object(uc.time, "perf_counter", return_value=p._split_close_at + .01):
                    p._pump_split()
                self.assertEqual(p._shell_xy, rest)

    def test_click_restores_the_editor_only_if_tk_activated_the_pill(self):
        p = panel_pill(mode=DICTATE, armed=False, x=500, y=400)
        p.session.flow_window = mock.Mock()
        p.no_activate = True
        p.tk = mock.Mock()
        p.winfo_pointerxy = lambda: (510, 417)
        editor = mock.Mock()
        for focused in (p, None):
            with self.subTest(pill_activated=focused is p):
                editor.reset_mock()
                p.focus_get = mock.Mock(side_effect=[editor, focused])
                p._pump_split()
                p._on_press(SimpleNamespace(x=10, y=17))
                self.assertEqual(editor.focus_set.call_count, int(focused is p))

    def test_recording_expands_without_hover_and_stop_stays_clickable(self):
        p = panel_pill(mode=DICTATE, armed=True, capturing=True, _handsfree=True, k=3)
        p.session.flow_window = mock.Mock()
        p._draw()
        self.assertEqual((p._shell_w, p._shell_h), (112, 30))
        p._handsfree_off = mock.Mock()
        p._on_press(SimpleNamespace(x=p.dev(97), y=p.dev(15)))
        p._on_release()
        p._handsfree_off.assert_called_once_with()


class TestPrimaryPill(unittest.TestCase):
    @mock.patch("flow.ui_compact.sys.platform", "darwin")
    def test_mac_idle_bar_expands_on_hover_and_returns_to_the_same_centre(self):
        p = panel_pill(mode=DICTATE, armed=False, x=500, y=800)
        p.session.flow_window = mock.Mock()
        for _ in range(3):
            p._draw()
            self.assertEqual(p._mac_pieces(), [(0, 0, 40, 8, 4, "all")])
            self.assertEqual(p._shell_xy, (576, 813))
            idle_colors = [line[1] for line in p.paint.lines[-4:]]
            self.assertEqual(idle_colors.count("#bb94ff"), 1)
            self.assertEqual(idle_colors.count("#efeff4"), 3)
            p._on_enter(SimpleNamespace(x=8, y=4))
            p._draw()
            self.assertEqual(p._shell_xy, (500, 800))
            self.assertEqual(len(p._mac_pieces()), 2)
            p._on_leave()
            self.assertFalse(p._idle_bar())
            with mock.patch.object(uc.time, "perf_counter", return_value=p._split_close_at + .01):
                p._pump_split()

    @mock.patch("flow.ui_compact.sys.platform", "darwin")
    def test_mac_capture_and_notice_expand_without_hover(self):
        p = panel_pill(mode=DICTATE, armed=False)
        p.session.flow_window = mock.Mock()
        p._draw()
        self.assertTrue(p._idle_bar())
        p.armed = p._handsfree = p.session.capturing = True
        p._draw()
        self.assertEqual((p._shell_w, p._shell_h), (112, 30))
        self.assertEqual(p._mac_pieces(), [(0, 0, 112, 30, 15, "all")])
        p.armed = p._handsfree = p.session.capturing = False
        p._say("Ready")
        self.assertFalse(p._idle_bar())

    @mock.patch("flow.ui_compact.sys.platform", "darwin")
    def test_mac_hover_recovers_missed_enter_and_moves_the_tooltip_mask(self):
        p = panel_pill(mode=DICTATE, armed=False, x=500, y=800)
        p.session.flow_window = mock.Mock()
        p._mac_reshape = mock.Mock()
        p._hidden = True
        p._draw()
        self.assertEqual(p._home, (576, 813))
        p._hidden = False
        p.tk = mock.Mock()
        p.winfo_rootx = lambda: p._shell_xy[0]
        p.winfo_rooty = lambda: p._shell_xy[1]
        p.winfo_pointerxy = lambda: (510, 817)
        p._pump_split()
        self.assertFalse(p._hovering)
        p.winfo_pointerxy = lambda: (581, 817)
        p._pump_split()
        self.assertTrue(p._hovering)
        p._text_width = lambda *_: 82
        p._split_hint = False
        p._set_split(True)
        p._mac_reshape.reset_mock()
        p.winfo_pointerxy = lambda: (644, 817)
        p._pump_split()
        self.assertEqual(p._hover_part, "notes")
        p._mac_reshape.assert_called_once()

    @mock.patch("flow.ui_compact.sys.platform", "darwin")
    def test_mac_hover_ignores_stale_motion_and_bridges_gaps(self):
        p = panel_pill(mode=DICTATE, armed=False, x=500, y=800)
        p.session.flow_window = mock.Mock()
        p._text_width = lambda *_: 82
        p._mac_reshape = mock.Mock()
        p._draw()
        p.tk = mock.Mock()
        p.winfo_rootx = lambda: p._shell_xy[0]
        p.winfo_rooty = lambda: p._shell_xy[1]
        p.winfo_pointerxy = lambda: (581, 817)
        p._pump_split()
        p._set_split(True)
        self.assertEqual(p._hover_part, CONVERSE)
        height = p._shell_h
        for x, part in [(574, CONVERSE), (533, DICTATE), (574, DICTATE),
                        (581, CONVERSE), (620, f"{CONVERSE}-menu"), (654, "notes")]:
            p.winfo_pointerxy = lambda: (x, 817)
            p._pump_split()
            self.assertEqual(p._shell_h, height)
            self.assertEqual(p._hover_part, part)
            if x == 574:
                gap = SimpleNamespace(x=x-500, y=p._capsule_off+17)
                self.assertFalse(p._split_hit(gap))
        p._canvas_hover(SimpleNamespace(type=uc.tk.EventType.Motion, x=144, y=17))
        p._canvas_hover(SimpleNamespace(type=uc.tk.EventType.Leave))
        self.assertEqual(p._shell_h, height)
        self.assertEqual(p._hover_part, "notes")
        p.winfo_pointerxy = lambda: (720, 817)
        p._pump_split()
        self.assertFalse(p._hovering)
        self.assertFalse(p._split_tooltip())

    @mock.patch("flow.ui_compact.sys.platform", "darwin")
    def test_mac_meter_replaces_the_normal_strip_and_keeps_stop_and_pin(self):
        p = panel_pill(State.LISTENING, mode=DICTATE, capturing=True, _handsfree=True)
        p.session.flow_window = mock.Mock()
        p.session.asr.loading = False
        p.session.hearing = True
        p._meter_level = .74
        p._pump_listening()
        p._draw()
        self.assertFalse(p._notice_visible())
        self.assertFalse(p.paint.texts)
        bars = [coords for coords, colour, width in p.paint.lines if width == 1.25 and colour == uc.HEARING]
        self.assertEqual(len(bars), 13)
        self.assertGreater(bars[6][3] - bars[6][1], bars[0][3] - bars[0][1])
        self.assertEqual(p._split_hit(SimpleNamespace(x=14, y=15)), "pin")
        p._handsfree_off = mock.Mock()
        p._on_press(SimpleNamespace(x=97, y=15, x_root=237, y_root=417))
        p._on_release()
        p._handsfree_off.assert_called_once_with()
        p.session.failures = [{"code": "mic_silent"}]
        p._pump_listening()
        self.assertIn("Hearing nothing", p._notice_text)
        self.assertEqual(p._mac_pieces()[0][2:4], (112, 30))

    @mock.patch("flow.ui_compact.sys.platform", "darwin")
    def test_mac_handsfree_previews_without_pasting_partial_words(self):
        p = panel_pill(State.LISTENING, mode=DICTATE, capturing=True, _handsfree=True,
                       panel_flows=False)
        p.session.flow_window = mock.Mock()
        p.session.asr.loading = False
        p.session.events.return_value = [Event("partial", "First words")]
        p._pump_events()
        self.assertEqual(p._listening_text(), "First words")
        p.session.send.assert_not_called()
        p.session.events.return_value = [Event("draft", "")]
        p._pump_events()
        self.assertEqual(p._listening_text(), "")

    @mock.patch("flow.ui_compact.sys.platform", "darwin")
    def test_mac_finishing_keeps_the_meter_size_until_the_result_lands(self):
        p = panel_pill(mode=DICTATE, armed=False, _send_pending=True)
        p.session.flow_window = mock.Mock()
        p.session.busy = True
        p._pump_listening()
        p._draw()
        self.assertEqual((p._shell_w, p._shell_h), (112, 30))
        self.assertFalse(p._notice_visible())
        self.assertEqual(p._split_hit(SimpleNamespace(x=49, y=15)), "recording")
        p.session.busy = p._send_pending = False
        p._draw()
        self.assertEqual((p._shell_w, p._shell_h), (40, 8))

    @mock.patch("flow.ui_compact.sys.platform", "darwin")
    def test_mac_meter_uses_the_destination_colour_even_in_dictate_mode(self):
        for target, tint in (("notes", uc.NOTES_TINT), ("ask", uc.MODE_TINT[CONVERSE])):
            with self.subTest(target=target):
                p = panel_pill(State.LISTENING, mode=DICTATE, capturing=True, _handsfree=True)
                p.session.flow_window = p._click_window = SimpleNamespace(capture_mode=target)
                p._draw()
                bars = [line for line, colour, width in p.paint.lines
                        if width == 1.25 and colour == tint]
                self.assertEqual(len(bars), 13)

    @mock.patch("flow.ui_compact.sys.platform", "darwin")
    def test_only_mac_handsfree_finishes_a_phrase_after_five_quiet_blocks(self):
        from test_snappy import FakeMic, TriggerAsr, QUIET, LOUD
        for handsfree in (True, False):
            with self.subTest(handsfree=handsfree):
                mic = FakeMic()
                session = Session(asr=TriggerAsr(partial="hello"), mic=mic)
                self.addCleanup(session.close)
                session.start()
                p = panel_pill(State.LISTENING, mode=DICTATE, capturing=True,
                               _handsfree=handsfree, _press_talking=not handsfree)
                p.session.flow_window = mock.Mock()
                p.session.tick = session.tick
                p._handsfree_heard_at = uc.time.monotonic()
                mic._blocks = [LOUD] * 6 + [QUIET] * 4 + [LOUD] * 4 + [QUIET] * 4
                p._frame()
                self.assertTrue(session.gate.speaking)
                self.assertEqual(len(session._sent), 0)
                mic._blocks = [QUIET]
                p._frame()
                self.assertEqual(len(session._sent), 1 if handsfree else 0)
                self.assertTrue(session.capturing)

    def test_aqua_drops_hover_when_a_resized_window_misses_leave(self):
        p = pill(State.IDLE, _hovering=True, _hover_part="pin",
                 _split=True, _split_tooltip_visible=True)
        p.tk = mock.Mock()
        p._sync_shell = mock.Mock()
        p.winfo_pointerxy = lambda: (740, 495)
        p.winfo_rootx = lambda: 477
        p.winfo_rooty = lambda: 624
        with mock.patch.object(uc.sys, "platform", "darwin"):
            p._pump_split()
        self.assertFalse(p._hovering)
        self.assertFalse(p._split_tooltip())

    def test_open_panel_reserves_no_space_for_hover_tooltips(self):
        p = panel_pill(State.IDLE, mode=REFINE)
        p._panel_open = True
        p._hover_part = REFINE
        p._split_tooltip_visible = True
        self.assertEqual(p._split_tooltip(), ())
        self.assertEqual(p._split_tooltip_size(), (0, 0))

    def test_live_meter_changes_with_sound_for_hold_and_handsfree(self):
        for handsfree in (True, False):
            p = pill(State.LISTENING, capturing=True, _handsfree=handsfree,
                     _press_talking=not handsfree)
            p.session.hearing = True
            quiet = p._draw_key()
            p._meter_level = 0.85
            self.assertNotEqual(quiet, p._draw_key())
            p._draw()
            bars = [r for r in p.paint.rects if r[4] == uc.HEARING]
            self.assertEqual(len(bars), 15)
            self.assertTrue(all(not bar[5] for bar in bars))
            p.session.capturing = False
            idle = p._draw_key()
            p._meter_level = 0
            self.assertEqual(idle, p._draw_key())

    def test_notice_panel_and_tooltip_keep_pin_under_pointer_even_near_an_edge(self):
        for left in (0, 650, 1728):
            p = panel_pill(mode=DICTATE, x=left, y=800)
            p._hover_part = "pin"
            p._split_tooltip_visible = True
            p.session.target_app = "A sufficiently long application name"
            for change in (p._sync_shell, lambda: p._say("a much wider notice " * 3),
                           p._open_panel, p._close_panel):
                change()
                sx, sy = p._shell_xy
                event = SimpleNamespace(x=left + 34 - sx, y=817 - sy)
                self.assertEqual(p._split_hit(event), "pin")
                self.assertEqual(sx + p._primary_mark_rect()[0], left + 24)

    def test_live_row_replaces_idle_modes_and_pin_does_not_end_hold(self):
        p = panel_pill(State.LISTENING, mode=DICTATE, capturing=True, _press_talking=True)
        p._toggle_pin = mock.Mock()
        p._draw()
        self.assertEqual(len(bodies(p, uc.SHELL)), 1)
        self.assertEqual(p._mac_pieces(), [(0, 0, 192, 34, 17, "all")])
        p._on_press(SimpleNamespace(x=34, y=17, x_root=134, y_root=417))
        p._on_release()
        p._toggle_pin.assert_called_once_with()
        self.assertTrue(p._press_talking)
        self.assertNotEqual(p._split_hit(SimpleNamespace(x=106, y=17)), "refine-menu")

    def test_click_recording_finishes_from_the_visible_stop_button(self):
        for mode in (REFINE, CONVERSE):
            p = panel_pill(State.LISTENING, mode=mode, capturing=True,
                           _press_talking=True, _click_utterance=True)
            p._draw()
            p._talk_end = mock.Mock()
            p._on_press(SimpleNamespace(x=126, y=17, x_root=226, y_root=417))
            p._on_release()
            p._talk_end.assert_called_once_with(send=True)

    def test_rest_is_the_three_capsule_control_without_hover(self):
        p = pill(State.IDLE, armed=False)
        p._draw()
        self.assertEqual((uc.PILL_W, uc.PILL_H), (192, 34))
        self.assertTrue(p._split)
        self.assertEqual(p._capsule_off, 0)
        self.assertEqual(
            [bbox for _points, bbox in bodies(p, uc.SHELL)],
            [(0, 0, 44, 34), (50, 0, 118, 34), (124, 0, 192, 34)],
        )
        self.assertEqual(p._mac_pieces(), [
            (0, 0, 44, 34, 17, "all"),
            (50, 0, 68, 34, 17, "all"),
            (124, 0, 68, 34, 17, "all"),
        ])

    def test_capture_compatibility_cannot_unmount_the_primary_capsules(self):
        p = pill(State.IDLE, armed=False)
        p._set_split(False)
        self.assertTrue(p._split)
        self.assertFalse(p._split_tooltip_visible)
        p._hover_part = REFINE
        p._set_split(True)
        self.assertTrue(p._split)
        self.assertTrue(p._split_tooltip_visible)


class TestPrimaryPillStates(unittest.TestCase):
    def test_opening_listening_and_waiting_keep_the_same_three_capsules(self):
        p = panel_pill(State.IDLE, armed=True, panel_flows=False)
        p._press_talking = True
        p.session.opening_mic = True
        p._pump_listening()
        p._draw()
        self.assertTrue(p._split)
        self.assertEqual(p._notice_text, "Opening the microphone…")
        self.assertEqual(len(bodies(p, uc.SHELL)), 4)
        self.assertEqual(p._ring_colour(), "")

        p.session.opening_mic = False
        p.session.state = State.LISTENING
        p._draw()
        self.assertTrue(p._split)
        self.assertIn(uc.HEARING, [line[1] for line in p.canvas.lines])
        ox = p._row_x()
        self.assertEqual([bbox for _points, bbox in bodies(p, uc.SHELL)
         if bbox[3] - bbox[1] == uc.PILL_H][-3:], [
            (ox, uc.NOTICE_H + uc.CARD_GAP, ox + 44, uc.NOTICE_H + uc.CARD_GAP + 34),
            (ox + 50, uc.NOTICE_H + uc.CARD_GAP, ox + 118, uc.NOTICE_H + uc.CARD_GAP + 34),
            (ox + 124, uc.NOTICE_H + uc.CARD_GAP, ox + 192, uc.NOTICE_H + uc.CARD_GAP + 34),
        ])

        p._notice = 0
        p.session.state = State.REFINING
        p.session.mode = REFINE
        p.session.waited = 4.0
        p._pump_waiting()
        p._draw()
        self.assertTrue(p._split)
        self.assertEqual(p._notice_text, "Rewriting your words · 4 s")
        self.assertIn(uc.WAITING, [line[1] for line in p.canvas.lines])
        ox = p._row_x()
        self.assertEqual([bbox for _points, bbox in bodies(p, uc.SHELL)
         if bbox[3] - bbox[1] == uc.PILL_H][-3:], [
            (ox, uc.NOTICE_H + uc.CARD_GAP, ox + 44, uc.NOTICE_H + uc.CARD_GAP + 34),
            (ox + 50, uc.NOTICE_H + uc.CARD_GAP, ox + 118, uc.NOTICE_H + uc.CARD_GAP + 34),
            (ox + 124, uc.NOTICE_H + uc.CARD_GAP, ox + 192, uc.NOTICE_H + uc.CARD_GAP + 34),
        ])

    def test_outcome_card_docks_to_capsules_instead_of_a_legacy_foot(self):
        p = panel_pill(State.IDLE, mode=REFINE, panel_flows=False)
        p.on_send = mock.Mock(return_value="")
        p._landing = (1, "The release is gonna move.")
        p.paste_target = 1
        p._land("The release will move.")
        p._draw()
        self.assertTrue(p._split)
        self.assertTrue(p._panel_open)
        self.assertEqual(p._capsule_off - p._panel_h(), 8)
        self.assertEqual(p._mac_pieces()[0][-1], "all")
        capsule_boxes = [bbox for _points, bbox in bodies(p, uc.SHELL)]
        self.assertEqual(capsule_boxes[-3:], [
            ((p._shell_w - 192) / 2, p._capsule_off,
             (p._shell_w - 192) / 2 + 44, p._capsule_off + 34),
            ((p._shell_w - 192) / 2 + 50, p._capsule_off,
             (p._shell_w - 192) / 2 + 118, p._capsule_off + 34),
            ((p._shell_w - 192) / 2 + 124, p._capsule_off,
             (p._shell_w - 192) / 2 + 192, p._capsule_off + 34),
        ])


class TestTheSplitIsOneWindowOfThreeCapsules(unittest.TestCase):
    def test_three_icon_capsules_have_six_pixel_keyed_gaps(self):
        p = pill(State.IDLE, armed=False, _split=True, _shell_w=192)
        p._draw()
        self.assertEqual(
            [bbox for _points, bbox in bodies(p, uc.SHELL)],
            [(0, 0, 44, 34), (50, 0, 118, 34), (124, 0, 192, 34)],
        )
        self.assertEqual(p._mac_pieces(), [
            (0, 0, 44, 34, 17, "all"),
            (50, 0, 68, 34, 17, "all"),
            (124, 0, 68, 34, 17, "all"),
        ])

    def test_capsules_use_mic_pen_and_bubble_in_their_mode_tints(self):
        p = pill(State.IDLE, armed=False, _split=True, _shell_w=192)
        with mock.patch.object(uc.glyphs, "mic", wraps=uc.glyphs.mic) as mic, \
                mock.patch.object(uc.glyphs, "edit", wraps=uc.glyphs.edit) as pen, \
                mock.patch.object(uc.glyphs, "mode", wraps=uc.glyphs.mode) as mode:
            p._draw()
        self.assertEqual(mic.call_args.args[3], uc.MODE_TINT[DICTATE])
        self.assertEqual(pen.call_args.args[3], uc.MODE_TINT[REFINE])
        self.assertEqual(mode.call_args.args[3:5], (uc.MODE_TINT[CONVERSE], CONVERSE))

    def test_primary_capsules_stay_up_while_tooltip_uses_150_and_300ms(self):
        p = pill(State.IDLE, armed=False, _hover_part=REFINE)
        with mock.patch.object(uc.time, "perf_counter", return_value=10.0):
            p._on_enter()
            p._frame()
        self.assertTrue(p._split)
        self.assertFalse(p._split_tooltip_visible)
        with mock.patch.object(uc.time, "perf_counter", return_value=10.149):
            p._frame()
        self.assertFalse(p._split_tooltip_visible)
        with mock.patch.object(uc.time, "perf_counter", return_value=10.150):
            p._frame()
        self.assertTrue(p._split)
        self.assertTrue(p._split_tooltip_visible)
        with mock.patch.object(uc.time, "perf_counter", return_value=11.0):
            p._on_leave()
            p._frame()
        with mock.patch.object(uc.time, "perf_counter", return_value=11.299):
            p._frame()
        self.assertTrue(p._split_tooltip_visible)
        with mock.patch.object(uc.time, "perf_counter", return_value=11.300):
            p._frame()
        self.assertTrue(p._split)
        self.assertFalse(p._split_tooltip_visible)

    def test_tooltip_names_the_mode_and_its_current_keys(self):
        p = pill(State.IDLE, armed=False, _split=True, _shell_w=192,
                 _hover_part="refine", _split_hint=True,
                 _split_tooltip_visible=True)
        p.hotkeys = SimpleNamespace(
            chord=SimpleNamespace(describe=lambda: "⌃⌘"),
            ask_chord=SimpleNamespace(describe=lambda: "⌃⌥⌘"),
            rewrite_chord=SimpleNamespace(describe=lambda: "⌥⇧X"),
        )
        p._draw()
        said = [item[1] for item in p.canvas.texts]
        self.assertIn("Refine ⌥⇧X", said)
        self.assertIn("Drag to move", said)
        self.assertNotIn("Refine ⌥⇧X\nDrag to move", said)

    def test_draft_and_pin_marks_live_on_the_primary_dictate_capsule(self):
        for attrs, expected in (
                ({"_drafting": 1}, "Terminal holds a draft until you send it"),
                ({"pinned": 1, "pinned_name": "Terminal"},
                 "Pinned: everything lands in Terminal")):
            with self.subTest(expected=expected):
                p = panel_pill(State.IDLE, armed=False, **attrs)
                p.session.target_app = "Terminal"
                p._hovering = True
                p._split_tooltip_visible = True
                p._on_hover(mock.Mock(x=p.dev(34), y=p.dev(17)))
                self.assertEqual(p._split_tooltip(), (expected,))
                self.assertTrue(p._split)
                p._draw()
                self.assertIn(expected, [item[1] for item in p.canvas.texts])

    def test_pin_hover_replaces_only_the_redundant_strip(self):
        p = panel_pill(State.IDLE, armed=False, pinned=1, pinned_name="Terminal",
                       _hover_part="pin", _split_tooltip_visible=True)
        p._say(p._pin_line())
        p._draw()
        lines = [text for _, text, *_ in p.canvas.texts]
        self.assertIn("Pinned: everything lands in Terminal", lines)
        self.assertNotIn(p._pin_line(), lines)
        self.assertEqual(p._capsule_off, p._split_tooltip_size()[1] + 8)
        p._say("Cancelled", action="recover", action_label="Recover")
        p._draw()
        self.assertIn("Recover", [item[1] for item in p.canvas.texts])
        p._set_split(False)
        p._say(p._pin_line())
        p._draw()
        self.assertIn(p._pin_line(), [item[1] for item in p.canvas.texts])

    def test_drag_hint_is_only_for_the_first_hover(self):
        p = pill(State.IDLE, armed=False)
        p.session.profile = mock.Mock(split_hint_seen=False)
        p._on_enter()
        self.assertTrue(p._split_hint)
        self.assertTrue(p.session.profile.split_hint_seen)
        p.session.profile.save.assert_called_once_with()
        p._on_leave()
        p._on_enter()
        self.assertFalse(p._split_hint)

    def test_first_hover_seen_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "profile.json"
            p = pill(State.IDLE, armed=False)
            p.session.profile = Profile(path)
            p._on_enter()
            later = pill(State.IDLE, armed=False)
            later.session.profile = Profile(path)
            later._on_enter()
            self.assertFalse(later._split_hint)


class TestCapsuleClickRecording(unittest.TestCase):
    def started(self, mode=REFINE):
        p = pill(State.LISTENING, mode=DICTATE, panel_flows=False,
                 _split=True, _shell_w=192)
        p.session.toggle_mode.side_effect = lambda to=None: setattr(
            p.session, "mode", to or DICTATE)
        p._activate_capsule(mode)
        return p

    def test_refine_borrows_the_mode_and_second_click_restores_it(self):
        p = self.started()
        self.assertTrue(p._click_utterance)
        self.assertEqual(p.session.mode, REFINE)
        p.session.talk_start.assert_called_once_with()
        p._tap()
        p.session.talk_end.assert_called_once_with()
        self.assertEqual(p.session.mode, REFINE, "restore after the words go to Refine")
        p.session.draft.text = "make this concise"
        p._pump_send()
        self.assertEqual(p.session.mode, DICTATE)
        self.assertFalse(p._click_utterance)

    def test_handsfree_pauses_keep_both_phrases_until_explicit_stop(self):
        for mode in (REFINE, CONVERSE):
            with self.subTest(mode=mode):
                p = self.started(mode)
                p.session.busy = p.session.talk_end.return_value = False
                for draft in ("what changed", "what changed since Friday"):
                    p._hold_words = p.session.draft.text = draft
                    p.session.state = State.DRAFT
                    for _ in range(5):
                        p._pump_click_utterance()
                        p._pump_send()
                    p.session.talk_end.assert_not_called()
                    p.session.send.assert_not_called()
                    self.assertTrue(p._press_talking)
                    self.assertTrue(p.armed)
                p._activate_capsule(mode)
                p._pump_send()
                p._pump_send()
                p.session.talk_end.assert_called_once_with()
                p.session.send.assert_called_once_with()
                self.assertFalse(p._click_utterance)

    def test_escape_cancels_and_keeps_a_recoverable_copy(self):
        p = self.started()
        p._hold_words = "words not to lose"
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["cancel"]
        p._drain_hotkeys()
        p.session.pause.assert_called_once_with()
        p.session.talk_end.assert_not_called()
        self.assertEqual(p._cancelled_words, "words not to lose")
        self.assertEqual(p.session.mode, DICTATE)
        self.assertEqual(p._notice_action_label, "Recover")
        self.assertFalse(p._click_utterance)
        p.session.delivered.assert_called_once_with(
            "words not to lose", "cancelled", False)

    def test_pointer_press_on_refine_starts_but_its_chevron_does_not(self):
        p = pill(State.IDLE, mode=DICTATE, panel_flows=False,
                 _split=True, _shell_w=192)
        p.session.toggle_mode.side_effect = lambda to=None: setattr(
            p.session, "mode", to or DICTATE)
        p._open_capsule_menu = mock.Mock()
        p._on_press(mock.Mock(x=65, y=17, x_root=65, y_root=17))
        p._on_release()
        self.assertEqual(p.session.mode, REFINE)
        p._open_capsule_menu.assert_not_called()
        p._hover_part = ""
        p._on_press(mock.Mock(x=105, y=17, x_root=105, y_root=17))
        p._on_release()
        p._open_capsule_menu.assert_called_once_with(REFINE)

    def test_chevron_menu_leading_edge_is_its_centre_and_clamps(self):
        p = pill(State.IDLE, armed=False, _split=True, _shell_w=192)
        p._shell_xy = (500, 600)
        p._capsule_y = 600
        p.work = (100, 0, 1000, 800)
        self.assertEqual(p._capsule_menu_origin(REFINE, 252, 200),
                         (606, 388))
        p._shell_xy = (900, 600)
        self.assertEqual(p._capsule_menu_origin(REFINE, 252, 200),
                         (748, 388))

    def test_ask_menu_has_perspective_project_conversation_and_edit_actions(self):
        p = pill(State.IDLE, armed=False, _split=True, _shell_w=192)
        p.session.workspace = "~/work/billing"
        p.session.profile = Profile(Path(tempfile.mkdtemp()) / "profile.json")
        p._open_palette = mock.Mock()
        p._hover_part = f"{CONVERSE}-menu"
        p._split_tooltip_visible = True
        with mock.patch.object(uc, "_dark_menu", FakeMenu), \
                mock.patch.object(uc.tk, "StringVar", FakeVar):
            p._open_capsule_menu(CONVERSE)
        self.assertFalse(p._split_tooltip())
        menu = p._capsule_menu
        self.assertIn("Perspectives", menu.order)
        self.assertIn("Project: billing", menu.commands)
        self.assertIn("New conversation", menu.commands)
        self.assertIn("Edit perspectives…", menu.commands)
        self.assertEqual(menu.order[-1], "Edit perspectives…")
        self.assertNotIn("Switch workspace", menu.commands)
        menu.commands["Project: billing"]()
        p._open_palette.assert_called_once_with()
        menu.commands["New conversation"]()
        p.session.new_conversation.assert_called_once_with()


class TestTheStripStaysPlainAndUseful(unittest.TestCase):
    def test_hold_names_the_actual_target_even_after_words_arrive(self):
        p = panel_pill(State.LISTENING, mode=DICTATE, panel_flows=False)
        p._press_talking = True
        p.on_send = mock.Mock(return_value="")
        p._hold_words = "words arriving"
        p.session.target_app = "Terminal"
        self.assertEqual(p._listening_text(), "Into Terminal")
        p.pinned = 1
        p.pinned_name = "Editor"
        self.assertEqual(p._listening_text(), "Into Editor")

    def test_refine_and_ask_name_style_and_project_while_hearing(self):
        p = panel_pill(State.LISTENING, mode=REFINE, panel_flows=False)
        p._press_talking = True
        p.on_send = mock.Mock(return_value="")
        p.session.target_app = "Terminal"
        p.session.kind_here = lambda: "prompt"
        self.assertEqual(p._listening_text(), "Into Terminal, as a prompt")
        p.session.mode = CONVERSE
        p.session.workspace = "~/work/billing"
        self.assertEqual(p._listening_text(), "A question about billing")

    def test_opening_and_starting_have_words_but_no_ring(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p._press_talking = True
        p.armed = True
        p.session.opening_mic = True
        self.assertEqual(p._listening_text(), "Opening the microphone…")
        self.assertEqual(p._ring_colour(), "")
        p.session.opening_mic = False
        p.session.asr.loading = True
        self.assertEqual(p._listening_text(), "Starting up. Listening in a moment.")
        self.assertEqual(p._ring_colour(), "")

    def test_finishing_is_green_with_a_low_meter(self):
        p = panel_pill(State.LISTENING, panel_flows=False, armed=True)
        p.session.busy = True
        p.session.capturing = True
        p._send_pending = True
        self.assertEqual(p._listening_text(), "Finishing what you said")
        self.assertEqual(p._ring_colour(), uc.HEARING)
        p._frame()
        self.assertLessEqual(p._meter_level, 0.08)

    def test_hearing_ring_is_green_on_the_active_capsule_in_every_mode(self):
        from test_ui_compact import rings, strokes
        for mode in (DICTATE, REFINE, CONVERSE):
            with self.subTest(mode=mode):
                p = pill(State.LISTENING, mode=mode, armed=True,
                         _meter_level=0.8)
                p._draw()
                self.assertEqual(rings(p), [uc.HEARING])
                self.assertEqual(len(strokes(p, uc.HEARING)), 1)

    def test_waiting_ring_is_one_blue_capsule_without_a_spinner(self):
        from test_ui_compact import rings, strokes
        p = pill(State.REFINING, mode=REFINE, armed=True)
        with mock.patch.object(uc.time, "perf_counter", return_value=4.0):
            p._draw()
        self.assertEqual(rings(p), [uc.WAITING])
        self.assertEqual(len(strokes(p, uc.WAITING)), 1)

    def test_waiting_lines_name_the_outcome_and_elapsed_seconds(self):
        p = panel_pill(State.REFINING, mode=REFINE, panel_flows=False)
        p.session.waited = 4.0
        self.assertEqual(p._waiting_text(), "Rewriting your words · 4 s")
        p.session.state = State.ASKING
        p.session.mode = CONVERSE
        p.session.waited = 9.0
        self.assertEqual(p._waiting_text(), "Answering · 9 s")

    def test_silence_names_the_mic_and_uses_needs_you_orange(self):
        p = panel_pill(State.LISTENING, panel_flows=False, armed=True)
        p._press_talking = True
        p.session.failures = [{"code": "mic_silent", "holding": True}]
        p.session.mic = SimpleNamespace(device_name="AirPods Pro")
        p._sync_failures()
        self.assertEqual(p._listening_text(), "Hearing nothing from AirPods Pro")
        self.assertEqual(p._ring_colour(), uc.RECOVER)

    def test_ignored_app_refuses_capture_without_a_mic_failure(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.target_app = "1Password"
        p.session.talk_start.side_effect = RuntimeError(
            "Flow ignores 1Password; change it in Settings › This Mac")
        p._talk_start()
        self.assertFalse(p.armed)
        self.assertFalse(p._mic_gone)
        self.assertEqual(p._flash, 0)
        self.assertEqual(p._notice_text, "Flow doesn’t listen in 1Password")

    def test_strip_sits_above_the_anchored_capsule(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p._capsule_y = 600
        p._say("Opening the microphone…")
        self.assertEqual(p._capsule_off, uc.NOTICE_H + uc.CARD_GAP)
        self.assertEqual(p._capsule_y, 600)
        p._draw()
        self.assertEqual(p._notice_button_rect(), (0, 0, 0, 0))
        body = [bbox for _points, bbox in bodies(p, uc.SHELL)]
        self.assertIn((0, 0, p._shell_w, uc.NOTICE_H), body)
        self.assertEqual(body[-4:-1], [
            (0, uc.NOTICE_H + uc.CARD_GAP, 44, uc.NOTICE_H + uc.CARD_GAP + uc.PILL_H),
            (50, uc.NOTICE_H + uc.CARD_GAP, 118, uc.NOTICE_H + uc.CARD_GAP + uc.PILL_H),
            (124, uc.NOTICE_H + uc.CARD_GAP, 192, uc.NOTICE_H + uc.CARD_GAP + uc.PILL_H),
        ])

    def test_strip_is_ui_face_and_under_75_characters(self):
        p = panel_pill(_notice=2, _shell_h=uc.PILL_H + uc.NOTICE_H)
        p._say("x" * 100)
        self.assertLess(len(p._notice_text), 75)
        p._draw()
        notice = next(item for item in p.canvas.texts if item[1] == p._notice_text)
        self.assertEqual(notice[3], uc.FONT_CHIP)
        self.assertNotEqual(notice[3][0], uc.FONT_MONO)

    def test_handsfree_stop_is_a_real_strip_button(self):
        p = panel_pill(State.LISTENING, panel_flows=False, armed=True)
        p._handsfree = True
        p._pump_listening()
        self.assertEqual(p._notice_text, "Hands-free")
        self.assertEqual(p._notice_action_label, "Stop")
        p._draw()
        rect = p._notice_button_rect()
        p._on_press(mock.Mock(x=p.dev((rect[0] + rect[2]) // 2),
                              y=p.dev((rect[1] + rect[3]) // 2)))
        p.session.pause.assert_called_once_with(finish=True)
        self.assertFalse(p._handsfree)

    def test_lite_copied_strip_uses_sentence_case_and_paste_keys(self):
        self.assertEqual(uc.COPIED_TEXT, f"Copied. Press {uc.PASTE_KEYS} to paste.")

    def test_raw_agent_failure_never_reaches_the_strip(self):
        p = panel_pill()
        p.session.events.return_value = [Event(
            "error", "codex exited 1: Traceback (most recent call last): secret path")]
        p._pump_events()
        self.assertNotIn("Traceback", p._notice_text)
        self.assertNotIn("secret path", p._notice_text)
        self.assertLess(len(p._notice_text), 75)

    def test_held_draft_has_a_mark_without_a_new_ring_meaning(self):
        p = pill(State.IDLE, armed=False, _drafting=1)
        with mock.patch.object(uc.glyphs, "draft", wraps=uc.glyphs.draft) as draft:
            p._draw()
        draft.assert_called_once()
        self.assertEqual(draft.call_args.args[1:3], (27, 9))
        self.assertEqual(p._ring_colour(), "")


class TestRefineOutcomes(unittest.TestCase):
    def landed(self, text="The release will move to Tuesday."):
        p = panel_pill(State.IDLE, mode=REFINE, panel_flows=False)
        p.on_send = mock.Mock(return_value="")
        p._landing = (1, "The release is gonna move to Tuesday.")
        p.paste_target = 1
        p.session.refine_kind = "email"
        p._land(text)
        return p

    def test_landed_refine_offers_changes_and_undo(self):
        p = self.landed()
        self.assertEqual(p._panel_mode, uc.REFINE_OUTCOME)
        p._draw()
        said = [item[1] for item in p.canvas.texts]
        self.assertIn("See changes", said)
        self.assertIn("Undo", said)
        self.assertNotIn("Again as", said)
        self.assertNotIn("Dismiss", said)
        self.assertIn("2 changes.", said)
        p._run_card_action("see_changes")
        self.assertTrue(p._changes_open)
        self.assertEqual([a[0] for a in p._card_actions()], ["Undo", "Done"])
        p._draw()
        said = [item[1] for item in p.canvas.texts]
        self.assertIn("Removed words are struck through.", said)
        self.assertNotIn("Before: The release is gonna move to Tuesday.", said)
        removed = [item for item in p.canvas.texts if "gonna" in item[1]]
        added = [item for item in p.canvas.texts if "will" in item[1]]
        self.assertTrue(any("overstrike" in item[3] for item in removed))
        self.assertTrue(any("bold" in item[3] and item[2] == uc.TEXT
                            for item in added))
        p._run_card_action("my_words_back")
        p.session.restore_refine.assert_called_once_with()

    def test_long_diff_stays_inside_the_inset_and_above_actions(self):
        p = self.landed("Invoice " + ("f" * 400) + (" tomorrow morning" * 100))
        p._run_card_action("see_changes")
        layout = p._panel_layout()
        rows = p._diff_rows(uc._lines(layout.result))
        self.assertEqual(rows[-1][-1][1], "…")
        self.assertTrue(all(x + width <= p._panel_w() - 26
                            for row in rows for x, _, _, _, width in row))
        bottom = layout.result_y + len(rows) * layout.line_h + 16
        self.assertLess(bottom, layout.footer_y)

    def test_landed_card_hugs_its_summary_and_actions(self):
        layout = self.landed()._panel_layout()
        summary_bottom = layout.heard_y + layout.line_h
        self.assertEqual(layout.footer_y - summary_bottom, uc.FOOT_PAD)
        self.assertEqual(layout.band_h, summary_bottom + 2 * uc.FOOT_PAD + uc.CHIP_H)
        self.assertLess(layout.band_h, uc.PANEL_H)

    def test_landed_card_leaves_after_eight_seconds_but_changes_stay(self):
        with mock.patch.object(uc.time, "monotonic", return_value=100.0):
            p = self.landed()
        with mock.patch.object(uc.time, "monotonic", return_value=107.999):
            p._pump_outcome()
        self.assertTrue(p._panel_open)
        with mock.patch.object(uc.time, "monotonic", return_value=108.0):
            p._pump_outcome()
        self.assertFalse(p._panel_open)
        with mock.patch.object(uc.time, "monotonic", return_value=100.0):
            p = self.landed()
        p._run_card_action("see_changes")
        with mock.patch.object(uc.time, "monotonic", return_value=1000.0):
            p._pump_outcome()
        self.assertTrue(p._panel_open)

    def test_noop_says_already_reads_well_without_repasting(self):
        p = panel_pill(State.IDLE, mode=REFINE, panel_flows=False)
        p.on_send = mock.Mock(return_value="")
        p._landing = (1, "Already clear.")
        p.paste_target = 1
        p._land("Already clear.")
        p.on_send.assert_not_called()
        self.assertEqual(p._notice_text, "Already reads well")

    def test_failure_lands_original_words_and_offers_try_again(self):
        p = panel_pill(State.IDLE, mode=REFINE, panel_flows=False)
        p.on_send = mock.Mock(return_value="")
        p._landing = (1, "Words as said.")
        p.paste_target = 1
        p._land("", failed="refine failed (timed out) — draft unchanged")
        p.on_send.assert_called_once_with("Words as said.", 1)
        self.assertEqual(p._panel_mode, uc.REFINE_OUTCOME)
        self.assertEqual(p._panel_heard, "Refine didn’t finish in time.")
        self.assertNotIn("timed out", " ".join(
            [p._panel_heard, p._panel_result]))
        self.assertEqual(p._card_actions()[-1][0], "Try again")

    def test_piece_card_can_start_fresh(self):
        p = panel_pill(State.IDLE, mode=REFINE, panel_flows=False)
        p.session.refine_kind = "email"
        p._show_piece()
        self.assertEqual(p._card_title, "Still writing this email")
        p._run_card_action("start_fresh")
        p.session.end_piece.assert_called_once_with()
        self.assertFalse(p._panel_open)

    def test_restore_refine_emits_a_landing_change_to_the_heard_words(self):
        s = Session.__new__(Session)
        top = SimpleNamespace(heard="words as said", text="rewritten words")
        run = SimpleNamespace(top=top, pastes=[top])
        s._paste_run = run
        s._emit = mock.Mock()
        with mock.patch.object(Session, "paste_run",
                               new=mock.PropertyMock(return_value=run)):
            self.assertTrue(s.restore_refine())
        fix = s.take_paste_fix()
        self.assertEqual(fix.after, "words as said")
        self.assertEqual(fix.kind, "change")


class TestRecoveryCards(unittest.TestCase):
    def test_every_card_mode_has_a_shared_behaviour_specification(self):
        self.assertEqual(set(uc.CARD_ACTION_SPECS), set(uc.CARD_MODES))
        self.assertEqual(uc.CARD_ON_CLOSE, {uc.FAILURE: "_dismiss_failure"})
        self.assertEqual(uc.CARD_PRIMARY[uc.DRAFTING], "_send_draft")

    def test_not_pasted_names_the_target_and_paste_last_action(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.target_app = "Terminal"
        p.session.failures = [{"code": "not_pasted"}]
        p._paste_last = mock.Mock()
        p._sync_failures()
        self.assertEqual(p._card_title, "Not pasted")
        self.assertEqual(p._panel_heard,
                         "Terminal blocked typing. Your words are on the clipboard.")
        self.assertEqual(p._card_actions()[-1][1], "paste_last")
        p._run_card_action("paste_last")
        p._paste_last.assert_called_once_with()

    def test_secure_input_offers_help_and_paste_again(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.target_app = "Terminal"
        p.session.failures = [{"code": "secure_input"}]
        p._sync_failures()
        self.assertEqual(p._card_title, "Terminal is blocking typing")
        self.assertEqual(p._panel_heard, "Secure Keyboard Entry is on there.")
        self.assertEqual([(a[0], a[1]) for a in p._card_actions()],
                         [("How to turn it off", "secure_input_help"),
                          ("Paste again", "paste_last")])
        self.assertEqual(p._panel_w(), 300)
        with mock.patch.object(uc.webbrowser, "open") as opened:
            p._run_card_action("secure_input_help")
        opened.assert_called_once_with(
            "https://support.apple.com/guide/mac-help/secure-keyboard-entry-mchlp1031/mac")

    def test_mic_gone_keeps_words_and_can_hold_a_draft(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.failures = [{"code": "mic_gone", "holding": True}]
        p.session.draft.text = "twelve words"
        p.session.mic = SimpleNamespace(device_name="AirPods")
        p._sync_failures()
        self.assertEqual(p._card_title, "AirPods disconnected")
        self.assertEqual(p._panel_heard, "Your 2 words are kept.")
        self.assertEqual(p._ring_colour(), uc.RECOVER)
        self.assertTrue(p._mic_gone)
        self.assertEqual(p._glyph_tint(), uc.RECOVER)
        builtin = "Use MacBook mic" if sys.platform == "darwin" else "Use built-in mic"
        self.assertIn(builtin, [a[0] for a in p._card_actions()])
        self.assertIn("Paste them", [a[0] for a in p._card_actions()])
        layout = p._panel_layout()
        rects = p._card_action_rects(layout.footer_y)
        self.assertTrue(all(rect[0] >= 0 for rect in rects.values()))
        self.assertEqual(p._card_action_rows(), 1)
        p._run_card_action("use_builtin_mic")
        p.session.set_microphone.assert_called_once_with(None)

    def test_permission_card_names_input_monitoring_and_the_click_fallback(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        card = {"code": "permission_off", "sentence": "permission off",
                "fix": {"label": "Open privacy settings", "action": "open_permissions"}}
        p._show_failure_details(card)
        self.assertEqual(p._card_title, "Your shortcut can’t reach Flow")
        self.assertEqual(p._panel_heard,
                         "Input Monitoring is off. Clicking the pill still works.")
        self.assertEqual(p._card_actions(),
                         [("Open Input Monitoring", "open_permissions", True)])
        self.assertEqual(p._ring_colour(), uc.RECOVER)
        from flow import mac_app
        link = SimpleNamespace(access={"listen": "off"}, emit=mock.Mock())
        with mock.patch.object(mac_app, "current", link), \
                mock.patch.object(p, "_open_home") as home:
            p._run_card_action("open_permissions")
        link.emit.assert_called_once_with("ask", "listen")
        home.assert_not_called()

    def test_no_microphone_is_red_and_offers_a_choice(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.failures = [{"code": "mic_gone", "holding": False}]
        p._sync_failures()
        card = p._snapshot["failures"][0]
        p._show_failure_details(card)
        self.assertEqual(p._card_title, "No microphone")
        self.assertEqual(p._panel_heard, "Plug one in, or pick another.")
        self.assertEqual(p._card_actions(),
                         [("Choose microphone", "choose_microphone", True)])
        self.assertEqual(p._ring_colour(), uc.ERROR)
        self.assertTrue(p._mic_gone)
        with mock.patch.object(p, "_open_home") as home:
            p._run_card_action("choose_microphone")
            home.assert_called_once_with("settings/microphone")

    def test_real_key_helper_exit_produces_the_standing_failure(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.hotkeys = SimpleNamespace(helper=SimpleNamespace(proc=object(), alive=False))
        p._sync_failures()
        self.assertIn("key_helper_exited", {
            failure["code"] for failure in p._snapshot["failures"]})

    def test_level_three_failure_is_not_an_automatic_card_but_details_can_open(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.failures = [{"code": "key_helper_exited"}]
        p._sync_failures()
        self.assertFalse(p._panel_open)
        menu = FakeMenu()
        with mock.patch.object(uc.tk, "BooleanVar", FakeVar):
            p._populate_menu(menu)
        menu.commands["Your shortcut stopped working…"]()
        self.assertTrue(p._panel_open)
        p._sync_failures()
        self.assertTrue(p._panel_open, "the next frame must keep requested details visible")
        self.assertLess(p._panel_h(), uc.PANEL_H)
        self.assertEqual(p._card_title, "Your shortcut stopped working")
        self.assertEqual(p._panel_heard, "Restart to use it again.")
        self.assertEqual(p._card_actions(), [("Restart", "restart_dictation", True)])
        self.assertEqual(p._ring_colour(), uc.ERROR)

        p.session.failures = []
        p._sync_failures()
        self.assertFalse(p._panel_open)

    def test_escape_recover_restores_the_cancelled_words_as_a_draft(self):
        p = panel_pill(State.LISTENING, mode=REFINE, panel_flows=False)
        p._press_talking = True
        p._hold_words = "recover these words"
        p._cancel()
        self.assertFalse(p._panel_open)
        self.assertEqual(p._notice_text, "Cancelled")
        self.assertEqual(p._notice_action_label, "Recover")
        rect = p._notice_button_rect()
        p._on_press(mock.Mock(x=p.dev((rect[0] + rect[2]) // 2),
                              y=p.dev((rect[1] + rect[3]) // 2)))
        p.session.draft.set.assert_called_with("recover these words")
        self.assertEqual(p._panel_mode, uc.DRAFTING)

    def test_broken_hold_and_ceiling_keep_words_with_discard_and_paste(self):
        for kind in (uc.BROKEN_HOLD, uc.HOLD_CEILING):
            with self.subTest(kind=kind):
                p = panel_pill(State.IDLE, panel_flows=False)
                p.on_send = mock.Mock(return_value="")
                p.session.draft.text = "kept words"
                p._show_hold_recovery(kind)
                expected = ("Stopped after 2 minutes" if kind == uc.HOLD_CEILING
                            else "Your 2 words are kept")
                self.assertEqual(p._card_title, expected)
                self.assertEqual(p._ring_colour(), uc.RECOVER)
                self.assertEqual([a[1] for a in p._card_actions()],
                                 ["discard_recovery", "paste_recovery"])
                p._run_card_action("paste_recovery")
                p.session.delivered.assert_called_once_with("kept words", "", False)

    def test_correction_offer_requires_yes_and_can_be_dismissed(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.profile = mock.Mock()
        p._offer_correction("kubernete", "Kubernetes")
        self.assertEqual(p._panel_mode, uc.CORRECTION)
        self.assertEqual(p._card_title, "Always write “Kubernetes”?")
        self.assertEqual(p._panel_heard, "You fixed it twice today.")
        p.session.profile.learn_pair.assert_not_called()
        p._run_card_action("dismiss_correction")
        p.session.profile.dismiss_pair.assert_called_once_with(
            "kubernete", "Kubernetes")
        with mock.patch.object(uc, "append_pair", return_value="") as append:
            p._offer_correction("kubernete", "Kubernetes")
            p._run_card_action("accept_correction")
        append.assert_called_once_with(p.settings_path, "kubernete", "Kubernetes")

    def test_hand_edit_can_raise_the_existing_profile_offer(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.profile = mock.Mock()
        p.session.profile.offered_pairs.return_value = [("kubernete", "Kubernetes")]
        p._editor = p._editor_win = None
        p._close_editor(commit=True)
        self.assertEqual(p._correction_pair, ("kubernete", "Kubernetes"))
        self.assertEqual(p._panel_mode, uc.CORRECTION)

    def test_flow_in_this_app_uses_existing_profile_and_pin_paths(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.target_app = "Terminal"
        p._show_app_settings()
        self.assertEqual(p._panel_mode, uc.APP_SETTINGS)
        self.assertIn("How Flow works in Terminal", p._card_title)
        p._draw()
        said = [item[1] for item in p.canvas.texts]
        for text in ("Writing style", "A prompt", "Hold a draft",
                     "No, paste at once", "Pinned", "No", "Pin"):
            self.assertIn(text, said)
        self.assertEqual(said.count("Change"), 2)
        self.assertNotIn("Change style", said)
        p._toggle_landing = mock.Mock()
        p._toggle_pin = mock.Mock()
        p._run_card_action("toggle_landing")
        p._run_card_action("toggle_pin")
        p._toggle_landing.assert_called_once_with()
        p._toggle_pin.assert_called_once_with()

    def test_flow_in_this_app_changes_the_apps_style_not_the_default(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.target_app = "Terminal"
        p.session.profile = mock.Mock(kinds={}, landing={})
        p._select_app_style("email")
        self.assertEqual(p.session.profile.kinds, {"terminal": "email"})
        p.session.profile.save.assert_called_once_with()
        p.session.select_style.assert_not_called()

    def test_job_card_offers_plan_and_go_ahead(self):
        p = job_card_pill(waiting_job())
        job_news(p)
        p._draw()
        self.assertEqual(p._panel_w(), 300)
        self.assertEqual([(a[0], a[1]) for a in p._card_actions()],
                         [("See the plan", "job_plan"), ("Go ahead", "job_go")])
        p._run_card_action("job_go")
        p.session.answer_job.assert_called_once_with(1, "exit-plan-default")

    def test_busy_card_only_offers_to_stop_the_wait(self):
        p = busy_card_pill()
        busy_news(p)
        p._draw()
        self.assertEqual(p._panel_w(), 300)
        self.assertEqual(p._card_title, "Still answering your last question")
        self.assertIn(uc.WAITING, [line[1] for line in p.canvas.lines])
        self.assertEqual(p._panel_heard, "Ask again when it’s done, or stop it now.")
        self.assertEqual([(a[0], a[1]) for a in p._card_actions()],
                         [("Stop it", "busy_stop")])
        p._run_card_action("busy_stop")
        p.session.stop_ask.assert_called_once_with()


class TestThePillMenuAndHourHide(unittest.TestCase):
    def test_native_menu_names_only_the_installed_keys(self):
        from flow.pill_menu import key_hint

        p = panel_pill(State.IDLE, panel_flows=False)
        p.hotkeys = SimpleNamespace(chosen={"paste_last": "opt+shift+V"})
        p.session.profile = None
        menu = FakeMenu()
        p._populate_menu(menu)
        self.assertEqual(key_hint(menu.options["Paste last"]["accelerator"]), "⌥⇧V")
        self.assertEqual(menu.options["Open notes"]["accelerator"], "")
        self.assertEqual(key_hint("ctrl+opt+Q"), "⌃⌥Q")

    def test_right_click_has_the_decided_pill_and_app_choices(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.session.profile = mock.Mock(landing={})
        p.session.target_app = "Terminal"
        menu = FakeMenu()
        with mock.patch.object(uc.tk, "BooleanVar", FakeVar), \
                mock.patch.object(uc.tk, "StringVar", FakeVar):
            p._populate_menu(menu)
        for label in ("Paste last", "Pin to Terminal", "Hold drafts in Terminal",
                      "Flow in this app…", "Microphone", "Hide the pill for an hour",
                      "Open Flow", "Open notes", "Quit Flow"):
            with self.subTest(label=label):
                self.assertTrue(label in menu.commands or label in menu.cascades)
        menu.commands["Flow in this app…"]()
        self.assertEqual(p._panel_mode, uc.APP_SETTINGS)

    def test_hour_hide_leaves_hotkeys_alive_and_returns_at_the_deadline(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p.withdraw = mock.Mock()
        p.deiconify = mock.Mock()
        p.lift = mock.Mock()
        p.geometry = mock.Mock()
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["talk"]
        with mock.patch.object(uc.time, "monotonic", return_value=100.0):
            p._hide_for_hour()
        self.assertTrue(p._hidden)
        self.assertFalse(p._snapshot["pill"]["shown"])
        p._drain_hotkeys()
        p.session.talk_start.assert_called_once_with()
        p.session.pause.assert_not_called()
        with mock.patch.object(uc.time, "monotonic", return_value=3699.9):
            p._sync_hour_hide()
        self.assertTrue(p._hidden)
        p.armed = False
        p._press_talking = False
        with mock.patch.object(uc.time, "monotonic", return_value=3700.0):
            p._sync_hour_hide()
        self.assertFalse(p._hidden)
        p.deiconify.assert_called_once_with()


class TestSharedLandingChecks(unittest.TestCase):
    def test_successful_dictate_landing_says_where_it_pasted(self):
        p = panel_pill(State.IDLE, mode=DICTATE, panel_flows=False)
        p.session.target_app = "Slack"
        p.on_send = mock.Mock(return_value="")
        p._deliver("landed words")
        self.assertEqual(p._notice_text, "Pasted in Slack")

    def test_delivery_probes_before_pasting_and_opens_the_ladder_card(self):
        from flow import landing

        p = panel_pill(State.IDLE, panel_flows=False)
        p.landing_probe = mock.Mock(return_value=landing.NOT_PASTED)
        p.on_send = mock.Mock(return_value="")
        with mock.patch.object(uc, "_copy_to_clipboard", return_value="") as copy:
            p._deliver("words to keep")
        p.on_send.assert_not_called()
        copy.assert_called_once_with(p, "words to keep")
        p.session.delivered.assert_called_once()
        self.assertIn("not pasted", p.session.delivered.call_args.args[1])
        self.assertEqual(landing.check(p.landing_probe, 1), landing.NOT_PASTED)
        p._sync_failures()
        self.assertEqual(p._failure_card["code"], "not_pasted")

    def test_secure_input_is_distinct_and_unknown_is_not_a_refusal(self):
        from flow import landing

        self.assertEqual(landing.check(lambda _target: landing.SECURE_INPUT, 1),
                         landing.SECURE_INPUT)
        self.assertEqual(landing.check(lambda _target: None, 1), "")
        self.assertEqual(landing.check(lambda _target: True, 1), "")
        self.assertEqual(landing.check(None, 1), "")

    def test_mac_focus_role_distinguishes_non_editable_and_unknown(self):
        from flow import windows_mac

        cf = mock.Mock()
        ax = mock.Mock()
        ax.AXIsProcessTrusted.return_value = True
        ax.AXUIElementCreateSystemWide.return_value = 1
        with mock.patch.object(windows_mac, "_lib", return_value=(cf, None, ax)), \
                mock.patch.object(windows_mac, "_ax_copy",
                                  side_effect=lambda _el, attr: 2 if attr == "AXFocusedUIElement" else 3), \
                mock.patch.object(windows_mac, "_string", return_value="AXStaticText"):
            self.assertFalse(windows_mac.focused_editable())
        with mock.patch.object(windows_mac, "_lib", return_value=(cf, None, ax)), \
                mock.patch.object(windows_mac, "_ax_copy",
                                  side_effect=lambda _el, attr: 2 if attr == "AXFocusedUIElement" else 3), \
                mock.patch.object(windows_mac, "_string", return_value="AXTextArea"):
            self.assertTrue(windows_mac.focused_editable())

    def test_mac_no_focused_editable_element_is_not_pasted(self):
        from flow import inject_mac

        with mock.patch.object(inject_mac.windows_mac, "focused_editable",
                               return_value=False):
            self.assertEqual(inject_mac.target_problem(1), "not_pasted")
        with mock.patch.object(inject_mac.windows_mac, "focused_editable",
                               return_value=None):
            self.assertEqual(inject_mac.target_problem(1), "")


class RedesignAuditRegressions(unittest.TestCase):
    def test_capsule_push_to_talk_hold_and_release_dictate_refine_and_converse(self):
        for cap_mode in (DICTATE, REFINE, CONVERSE):
            with self.subTest(mode=cap_mode):
                p = panel_pill(State.IDLE, mode=DICTATE, panel_flows=False)
                p._capture_workspace = mock.Mock(return_value=False)
                p._cli_offered = mock.Mock(return_value=True)
                p._talk_start = mock.Mock(side_effect=lambda: setattr(p, "_press_talking", True))
                p._talk_end = mock.Mock()
                p._split_press = cap_mode
                p._press_at = 100.0
                with mock.patch.object(uc.time, "perf_counter",
                                       return_value=100.0 + uc.PILL_HOLD_SEC + 0.05):
                    p._pump_press()
                self.assertEqual(p._split_press, "")
                p._talk_start.assert_called_once_with()
                p._on_release()
                p._talk_end.assert_called_once_with(send=True)

    def test_non_outcome_card_resets_diff_state_and_job_plan_syncs_shell(self):
        p = panel_pill(State.IDLE, mode=REFINE, panel_flows=False)
        p._refine_outcome = {"heard": "a", "landed": "b", "failed": ""}
        p._changes_open = True
        p._panel_mode = uc.FAILURE
        p._panel_open = True
        p._panel_result = "details"
        # Diff rendering is gated strictly on REFINE_OUTCOME.
        with mock.patch.object(p, "_draw_diff") as draw_diff:
            p._draw()
        draw_diff.assert_not_called()
        p._show_cancelled()
        self.assertFalse(p._changes_open)
        self.assertIsNone(p._refine_outcome)
        # job_plan syncs shell and _diff_rows clamps zero cap cleanly.
        p.session.jobs = [SimpleNamespace(num=1, agent="codex", title="T", state="waiting",
                                         question=SimpleNamespace(title="Q", detail="Step 1"),
                                         doing="", text="", reason="")]
        p._job = 1
        p._sync_shell = mock.Mock()
        p._run_card_action("job_plan")
        p._sync_shell.assert_called_once_with()
        p._refine_outcome = {"heard": "longword" * 10, "landed": "different" * 10, "failed": ""}
        rows = p._diff_rows(0)
        self.assertEqual(len(rows), 1)
        self.assertIs(p._diff_rows(0), rows)

    def test_draw_key_includes_layout_and_app_settings_and_skips_double_sync(self):
        p = panel_pill(State.IDLE, panel_flows=False)
        p._panel_mode = uc.APP_SETTINGS
        p.session.target_app = "Mail.exe"
        k1 = p._draw_key()
        p._row_offset = 12
        self.assertNotEqual(p._draw_key(), k1)
        p._panel_open = True
        k2 = p._draw_key()
        p.session.target_app = "Notes.exe"
        self.assertNotEqual(p._draw_key(), k2)
        p._sync_shell = mock.Mock()
        p._draw()
        self.assertEqual(p._sync_shell.call_count, 1)

    def test_long_workspace_and_app_setting_values_are_middle_truncated(self):
        p = panel_pill(mode=CONVERSE)
        p._panel_open = True
        p._panel_mode = CONVERSE
        long_ws = "/Users/example/work/" + ("very-long-repo-segment-" * 4) + "/app"
        p.session.workspace = long_ws
        p._draw()
        shown_ws = [t[1] for t in p.canvas.texts if "…" in t[1] and t[1].endswith("/app")]
        self.assertTrue(shown_ws)
        self.assertLess(len(shown_ws[0]), len(long_ws))

        p2 = panel_pill(mode=REFINE, panel_flows=False)
        p2._panel_open = True
        p2._panel_mode = uc.APP_SETTINGS
        long_style = "Custom Long Writing Style Name That Overflows Row"
        with mock.patch("flow.kinds.get", return_value=SimpleNamespace(noun=long_style)):
            p2._draw()
        shown_val = [t[1] for t in p2.canvas.texts if "…" in t[1]]
        self.assertTrue(shown_val)


class TestFastHideAndWaveAnimation(unittest.TestCase):
    def test_landed_notice_hides_faster_and_collapses_to_idle_bar(self):
        p = panel_pill(State.IDLE, mode=DICTATE, armed=False, panel_flows=False)
        p.session.target_app = "Slack"
        p.on_send = mock.Mock(return_value="")
        p._deliver("landed words")
        self.assertEqual(p._notice_text, "Pasted in Slack")
        self.assertEqual(p._notice, uc.LANDED_FRAMES)
        self.assertLess(uc.LANDED_FRAMES, uc.COPIED_FRAMES)
        with mock.patch.object(p, "_capture_workspace", return_value=True):
            self.assertFalse(p._idle_bar())
            for _ in range(uc.LANDED_FRAMES):
                p._frame()
            self.assertEqual(p._notice, 0)
            self.assertTrue(p._idle_bar())

    def test_clicking_notice_strip_dismisses_immediately(self):
        p = panel_pill(State.IDLE, mode=DICTATE, panel_flows=False)
        p._say("Pasted in Slack", uc.LANDED_FRAMES)
        p._sync_shell()
        y = p._notice_top() + 5
        p._on_press(SimpleNamespace(x=20, y=y, x_root=120, y_root=400))
        self.assertEqual(p._notice, 0)

    def test_idle_bar_wave_animates_continuously_across_frames(self):
        p = panel_pill(State.IDLE, mode=DICTATE, armed=False, panel_flows=False)
        with mock.patch.object(p, "_capture_workspace", return_value=True):
            self.assertTrue(p._idle_bar())
            initial = p._idle_wave_heights()
            p._draw()
            colors_start = [line[1] for line in p.paint.lines[-4:]]
            self.assertEqual(colors_start.count("#bb94ff"), 1)
            seen_crests = {colors_start.index("#bb94ff")}
            for _ in range(36):
                p._frame()
                p._draw()
                colors = [line[1] for line in p.paint.lines[-4:]]
                self.assertEqual(colors.count("#bb94ff"), 1)
                seen_crests.add(colors.index("#bb94ff"))
            later = p._idle_wave_heights()
            self.assertNotEqual(initial, later)
            self.assertGreater(len(seen_crests), 1)
            self.assertEqual(len(later), 4)
            self.assertTrue(all(2.0 <= h <= 6.0 for h in later))

    def test_recording_wave_animates_across_frames_and_scales_with_level(self):
        p = pill(State.LISTENING, capturing=True, _press_talking=True)
        p.session.hearing = True
        p._meter_level = 0.8
        first = p._live_meter()
        p._frame()
        p._frame()
        p._meter_level = 0.8
        second = p._live_meter()
        self.assertEqual(len(first), 15)
        self.assertEqual(len(second), 15)
        self.assertNotEqual(first, second)
        self.assertLess(uc.COMPACT_BOTTOM_OFFSET, uc.PANEL_BOTTOM_OFFSET)


if __name__ == "__main__":
    unittest.main()
