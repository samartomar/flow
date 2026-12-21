"""The compact primary capsules, their state rings and complete interaction lifecycle.

Everything here goes through `CompactPill._draw` and `_frame` on a fake canvas
and a fake session rather than through a real window, for the reason
`test_pill.py` does: a desktop is expensive and both methods are pure — given
a session state and a press, they write a fixed set of shapes and make a fixed
set of calls. The fixture idiom is test_pill's own: `__new__` plus class
defaults, never `__init__`.

Pinned: the glyph tint per mode, the ring colour per state, the capsule's
geometry against `design/compact/gen.py`, tap vs hold, the class-attribute
defaults `_draw` depends on, the pump's pull contract, Type's whole arc —
hold, release, draft, paste — and the gestures complete: the Workspace.dc.html
menu, the palette, the setup box, and the tray the canvas said no to.
"""

import contextlib
import tempfile
import textwrap
import time
import math
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # for test_menu's fakes

import flow.ui_compact as uc  # noqa: E402
from flow import kinds  # noqa: E402
from flow.session import CONVERSE, DICTATE, REFINE, Event, State  # noqa: E402
from test_menu import FakeMenu, FakeVar  # noqa: E402


class Canvas:
    """Records the primitives `CompactPill._draw` uses, with their geometry.

    The same shape test_pill's fake has — `polys`, `items` of ovals, rects,
    arcs, lines, and the `bindings` a `tag_bind` would make — so either pill
    can be drawn onto it. Arcs record their style and width, lines their
    width: the capsule body is pieslices and every ring is a 1 px stroke, and
    both facts are things these tests assert on.
    """

    def __init__(self) -> None:
        self.ovals: list[tuple[float, float, float, float, str]] = []
        self.rects: list[tuple[float, float, float, float, str, str]] = []
        self.lines: list[tuple] = []
        self.arcs: list[tuple] = []
        self.polys: list[tuple] = []
        self.texts: list[tuple] = []
        self.bindings: list[tuple] = []

    def delete(self, *a, **kw) -> None: ...

    def tag_bind(self, tag, sequence, callback) -> None:
        self.bindings.append((tag, sequence, callback))

    def create_oval(self, x1, y1, x2, y2, **kw) -> None:
        self.ovals.append((x1, y1, x2, y2, kw.get("fill", "")))

    def create_rectangle(self, x1, y1, x2, y2, **kw) -> None:
        self.rects.append(
            (x1, y1, x2, y2, kw.get("fill", ""), kw.get("outline", "")))

    def create_line(self, *a, **kw) -> None:
        self.lines.append((a, kw.get("fill", ""), kw.get("width", 1)))

    def create_arc(self, *a, **kw) -> None:
        self.arcs.append((a, kw.get("fill", ""), kw.get("outline", ""),
                          kw.get("style"), kw.get("width", 1),
                          kw.get("extent")))

    def create_polygon(self, *a, **kw) -> None:
        self.polys.append((a, kw.get("fill", ""), kw.get("outline", "")))

    def create_text(self, *a, **kw) -> None:
        self.texts.append((a, kw.get("text", ""), kw.get("fill", ""),
                           kw.get("font"), kw.get("anchor", "center"),
                           kw.get("width", 0)))


def session(mode=DICTATE, state=State.IDLE, hearing=True, busy=False,
            level_db=-120.0, draft_text="", capturing=False, loading=False):
    """A session Mock with real values for everything the pill reads.

    The values are set rather than left as auto-created Mocks for test_pill's
    reason: `not Mock()` is `False`, so a bare Mock would silently answer
    "yes, hearing" and no rest-state test here could ever fail. `events`
    returns a real list, because `_pump_events` iterates it. `workspace` is a
    real string, because the panel's strip prints it.
    """
    s = mock.Mock(mode=mode, state=state, hearing=hearing, busy=busy,
                  level_db=level_db, capturing=capturing)
    # Two more that a bare Mock would answer "yes" to, and both light the
    # ring: `capturing` is the microphone being open with nobody speaking,
    # and `asr.loading` is the models coming off disk. Left auto-created, the
    # pill would draw a lit ring in every test that never mentioned either.
    s.asr = mock.Mock(loading=loading)
    s.draft = mock.Mock(text=draft_text)
    s.events.return_value = []
    s.workspace = "~/dev/products/flow"
    return s


def pill(state=State.IDLE, *, armed=True, mode=DICTATE, **attrs):
    """A compact pill with a fake canvas and no Tk, built the way
    test_pill builds one: `__new__`, so every attribute `_draw` reads has to
    come from a class default or from here."""
    p = uc.CompactPill.__new__(uc.CompactPill)
    # `paint` is what `_draw` draws on, `canvas` what takes the events; on a
    # real pill those are a `GdiCanvas` and a `tk.Canvas`, and here one
    # recording fake stands in for both.
    p.paint = p.canvas = Canvas()
    p.armed = armed
    # A bare fixture has no window to resize, and `_say` resizes one to make
    # room for its strip — the same reason `panel_pill` mocks the Tk calls
    # `_sync_shell` makes. Tests that care about the strip use `panel_pill`.
    p._sync_shell = mock.Mock()
    # And no window to ask a monitor about: `_frame` re-asks every fourth
    # frame, through `winfo_screenwidth`, which on a `__new__`-built instance
    # recurses through `tk.Misc.__getattr__` rather than answering. Tests that
    # care about the monitor are in `test_compact_screen.py` and put the real
    # method back, the way `panel_pill` puts back `_sync_shell`.
    p._sync_monitor = mock.Mock()
    p.session = session(state=state, mode=mode,
                        capturing=attrs.pop("capturing", False),
                        loading=attrs.pop("loading", False))
    p.landing_probe = attrs.pop("landing_probe", lambda _target: None)
    # The panel flow, stated: most of this file pins what Refine and Ask did while
    # they raised a panel above the pill, which since 2026-11-22 is the setting
    # `Profile.panel_flows` and not the product. A test of the product passes
    # `panel_flows=False`, which is also what `CompactPill` itself defaults to.
    p.panel_flows = attrs.pop("panel_flows", True)
    for k, v in attrs.items():
        setattr(p, k, v)
    return p


def rings(p) -> list[str]:
    """The state ring's colour, or [] at rest: the only items that may wear a
    state hue are the ring's two cap arcs and two straight runs."""
    hues = (uc.HEARING, uc.WAITING, uc.ERROR, uc.RECOVER)
    colours = {outline for _a, _f, outline, *_r in p.canvas.arcs
               if outline in hues}
    colours |= {fill for _a, fill, _w in p.canvas.lines if fill in hues}
    return sorted(colours)


def ring_items(p) -> list:
    """Every arc and line wearing a state hue, for the 1 px assertions."""
    hues = (uc.HEARING, uc.WAITING, uc.ERROR, uc.RECOVER)
    items = [(outline, w) for _a, _f, outline, _s, w, *_r in p.canvas.arcs
             if outline in hues]
    items += [(fill, w) for _a, fill, w in p.canvas.lines if fill in hues]
    return items


def strokes(p, colour) -> list:
    """Capsule outlines: `(points, width)` per `create_line` drawn from a flat
    coordinate list. `_capsule_ring` passes one list, so the fake keeps a
    one-tuple — which is exactly what tells a traced capsule apart from the
    four-coordinate lines the glyph and the highlight draw."""
    return [([(a[0][i], a[0][i + 1]) for i in range(0, len(a[0]), 2)], w)
            for a, fill, w in p.canvas.lines
            if fill == colour and len(a) == 1]


def segments(p, colour) -> list:
    """The plain four-coordinate lines: the mic's stem and slash, the inset
    highlight, the panel's seams."""
    return [(a, w) for a, fill, w in p.canvas.lines
            if fill == colour and len(a) == 4]


def bodies(p, colour) -> list:
    """The filled capsule polygons — `(points, bbox)` each."""
    out = []
    for coords, fill, _outline in p.canvas.polys:
        if fill != colour:
            continue
        pts = coords[0] if len(coords) == 1 else coords
        xy = [(pts[i], pts[i + 1]) for i in range(0, len(pts), 2)]
        xs, ys = [q[0] for q in xy], [q[1] for q in xy]
        out.append((xy, (min(xs), min(ys), max(xs), max(ys))))
    return out


def off_stadium(pts, x1, y1, x2, y2) -> float:
    """How far the worst point strays from the true stadium through
    `(x1, y1, x2, y2)` — 0 for a capsule, and large for the rounded rectangle
    `_round_rect` yields at r = h/2."""
    r = (y2 - y1) / 2
    cy, lcx, rcx = y1 + r, x1 + r, x2 - r
    worst = 0.0
    for x, y in pts:
        if x < lcx:
            d = abs(math.hypot(x - lcx, y - cy) - r)
        elif x > rcx:
            d = abs(math.hypot(x - rcx, y - cy) - r)
        else:
            d = min(abs(y - y1), abs(y - y2))
        worst = max(worst, d)
    return worst


def mic_items(p, y0: int = 0) -> list:
    """Every item drawn inside the mic glyph's own 14×18 box, as
    `(kind, colour, filled)`.

    The box is the Dictate capsule's microphone frame. The capsule body, ring
    and highlight have different extents, so
    "what is in the box" is exactly "what the mic drew".
    """
    x1, y1 = 15, y0 + 8
    x2, y2 = x1 + uc.glyphs.MIC_UNIT_W, y1 + uc.glyphs.MIC_UNIT_H

    def inside(coords) -> bool:
        pts = coords[0] if len(coords) == 1 else coords
        xs, ys = list(pts)[0::2], list(pts)[1::2]
        return (xs and min(xs) >= x1 - 1 and max(xs) <= x2 + 1
                and min(ys) >= y1 - 1 and max(ys) <= y2 + 1)

    out = []
    for a, fill, outline, _style, _w, *_r in p.canvas.arcs:
        if inside(a):
            out.append(("arc", outline, bool(fill)))
    for a, fill, _w in p.canvas.lines:
        if inside(a):
            out.append(("line", fill, False))
    for coords, fill, outline in p.canvas.polys:
        if inside(coords):
            out.append(("poly", outline or fill, bool(fill)))
    for x1o, y1o, x2o, y2o, fill in p.canvas.ovals:
        if inside((x1o, y1o, x2o, y2o)):
            out.append(("oval", fill, bool(fill)))
    return out


def glyph_stroke(p) -> str:
    """The mic's colour, read off the glyph's own box.

    It used to be "the pill's only *unfilled* polygon" — the body was a
    `_round_rect`, which on a Tk canvas is a smoothed polygon. The glyph
    language moved to `flow/glyphs.py`, whose rounded rectangle is arcs and
    straight runs (it has to render the same through `GdiCanvas` as through
    Tk), so there is no polygon left to find. The idea is unchanged and said
    about the box instead: everything the mic draws is stroked, none of it is
    filled, and it is all one colour.
    """
    items = mic_items(p)
    assert items, "the mic drew nothing"
    assert not any(filled for _kind, _colour, filled in items), items
    (colour,) = {colour for _kind, colour, _filled in items}
    return colour


class TestTheGlyphCarriesTheMode(unittest.TestCase):
    def test_type_is_white(self):
        p = pill(State.LISTENING, mode=DICTATE)
        p._draw()
        self.assertEqual(glyph_stroke(p), uc.MODE_TINT[DICTATE])
        # White, as the README's "white Type" says — ui.py's own near-white.
        self.assertEqual(uc.MODE_TINT[DICTATE], uc.TEXT)

    def test_ask_is_violet(self):
        p = pill(State.LISTENING, mode=CONVERSE)
        with mock.patch.object(uc.glyphs, "mode", wraps=uc.glyphs.mode) as mode:
            p._draw()
        self.assertEqual(mode.call_args_list[-1].args[3], uc.MODE_TINT[CONVERSE])
        self.assertEqual(uc.MODE_TINT[CONVERSE], "#B48EF5")

    def test_refines_gold_joined_the_map_with_the_mode(self):
        # Declared ahead of the session's third mode; it joined the map the
        # day REFINE landed, per the brief's rule.
        self.assertEqual(uc.REFINE_GOLD, "#E1B75C")
        self.assertEqual(uc.MODE_TINT[REFINE], uc.REFINE_GOLD)

    def test_refine_is_gold(self):
        p = pill(State.LISTENING, mode=REFINE)
        with mock.patch.object(uc.glyphs, "edit", wraps=uc.glyphs.edit) as pencil:
            p._draw()
        self.assertEqual(pencil.call_args.args[3], uc.REFINE_GOLD)


class TestTheRingCarriesTheState(unittest.TestCase):
    def test_hearing_is_green(self):
        p = pill(State.LISTENING)
        p._draw()
        self.assertEqual(rings(p), ["#3ECF8E"])

    def test_a_cli_out_is_blue(self):
        for state in (State.REFINING, State.ASKING):
            with self.subTest(state=state):
                p = pill(state)
                p._draw()
                self.assertEqual(rings(p), ["#7AA2F7"])

    def test_an_error_is_red_whatever_the_state(self):
        p = pill(State.LISTENING, _flash=uc.FLASH_FRAMES)
        p._draw()
        self.assertEqual(rings(p), ["#F2584A"])

    def test_the_ring_is_one_pixel_not_two(self):
        # `box-shadow: 0 0 0 1px <state>` — every item wearing the state hue,
        # cap arcs and straight runs alike.
        p = pill(State.LISTENING)
        p._draw()
        self.assertTrue(ring_items(p))
        self.assertTrue(all(w == 1 for _c, w in ring_items(p)))

    def test_needs_you_is_orange_on_the_active_capsule(self):
        p = pill(State.IDLE, armed=False, _recover=2)
        p._draw()
        self.assertEqual(rings(p), ["#F68C36"])
        self.assertEqual(len(strokes(p, uc.RECOVER)), 1)

    def test_rest_keeps_the_decided_primary_geometry(self):
        self.assertEqual((uc.PILL_W, uc.PILL_H), (192, 34))
        p = pill(State.IDLE, armed=False)
        p._draw()
        self.assertEqual(rings(p), [])
        self.assertEqual(len(bodies(p, uc.SHELL)), 3)

    def test_rest_is_no_ring(self):
        for state in (State.IDLE, State.DRAFT):
            with self.subTest(state=state):
                p = pill(state)
                p._draw()
                self.assertEqual(rings(p), [])

    def test_disarmed_is_rest_whatever_the_session_thinks(self):
        p = pill(State.LISTENING, armed=False)
        p._draw()
        self.assertEqual(rings(p), [])


class TestThePillSaysWhatItIsDoing(unittest.TestCase):
    """Three things a wordless pill could not say, and had to learn to.

    Every one of them came from the same report: "push to talk does not do
    anything, I cannot explain the failure to you". That is what a surface
    with no feedback produces — not a wrong description, but no description
    available at all. A colour that is missing is not a colour somebody can
    report.
    """

    def test_the_models_loading_shows_as_the_waiting_ring(self):
        # The first hold after launch used to do nothing visible for as long
        # as the models took to come off disk, with the pill exactly as it
        # looks at rest. `session.activity` has called this "loading the
        # model" for the shipped surface all along.
        p = pill(State.IDLE, armed=False, loading=True)
        p._draw()
        self.assertEqual(rings(p), [uc.WAITING])

    def test_loading_shows_even_before_anything_is_armed(self):
        # It is the application, not the capture: true whether or not a
        # microphone is open, and the answer to "why did my first hold do
        # nothing".
        p = pill(State.IDLE, armed=False, loading=True)
        self.assertEqual(p._ring_colour(), uc.WAITING)

    def test_an_open_mic_lights_the_ring_even_in_silence(self):
        # `LISTENING` means speech was *detected*, so a mic held open over a
        # silent room reports IDLE — correctly. Without this the pill looked
        # identical whether it was holding the microphone open or doing
        # nothing at all, which is what made a muted mic impossible to tell
        # from a dead application.
        p = pill(State.IDLE, armed=True, capturing=True)
        p._draw()
        self.assertEqual(rings(p), [uc.HEARING])

    def test_a_detected_state_still_outranks_a_bare_open_mic(self):
        # One state, one colour: a CLI in flight is blue even though the
        # microphone is open behind it.
        p = pill(State.REFINING, armed=True, capturing=True)
        self.assertEqual(p._ring_colour(), uc.WAITING)

    def test_a_disarmed_pill_is_still_at_rest(self):
        p = pill(State.LISTENING, armed=False, capturing=True)
        self.assertEqual(p._ring_colour(), "")


class TestEveryHoldPumpsTheSession(unittest.TestCase):
    """`_frame` reads the microphone only while `armed` — `session.tick()` is
    what pulls the audio — so anything that opens the device and leaves
    `armed` false opens it into a loop that never reads it.

    That was the chord, which is the documented push-to-talk gesture: it went
    through `_talk_start` while `armed = True` lived in `_pump_press`, the
    *mouse* path. `capturing` true, ring green, and not one sample pumped for
    the whole hold — which then read as a microphone delivering nothing.
    """

    def test_the_chord_arms(self):
        p = pill(armed=False)
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["talk"]
        p._drain_hotkeys()
        self.assertTrue(p.armed)
        p.session.talk_start.assert_called_once_with()

    def test_the_mouse_hold_arms(self):
        p = pill(armed=False)
        p._press_at = time.perf_counter() - uc.PILL_HOLD_SEC - 0.01
        p._pump_press()
        self.assertTrue(p.armed)

    def test_arming_is_the_one_seam_both_go_through(self):
        # Whichever gesture starts the hold, the same call arms it — so a
        # third one cannot arrive and quietly skip the pump.
        p = pill(armed=False)
        p._talk_start()
        self.assertTrue(p.armed)

    def test_a_refused_capture_does_not_claim_to_be_armed(self):
        p = pill(armed=False)
        p.session.talk_start.side_effect = OSError("device is busy")
        p._talk_start()
        self.assertFalse(p.armed)
        self.assertTrue(p._mic_gone)

    def test_an_armed_frame_actually_ticks_the_session(self):
        p = pill(armed=True)
        p._frame()
        p.session.tick.assert_called_once_with()

    def test_an_unarmed_frame_collects_but_does_not_tick(self):
        p = pill(armed=False)
        p._frame()
        p.session.tick.assert_not_called()
        p.session.pump_results.assert_called_once_with()


class TestTheNoticeCarriesAnySentence(unittest.TestCase):
    def test_say_sets_the_text_and_the_countdown(self):
        p = panel_pill()
        p._say("something worth reading")
        self.assertEqual(p._notice_text, "something worth reading")
        self.assertEqual(p._notice, uc.COPIED_FRAMES)

    def test_the_strip_draws_whatever_it_was_given(self):
        p = panel_pill(x=100, y=400, _notice=2,
                       _notice_text="a sentence of its own",
                       _shell_h=uc.PILL_H + uc.NOTICE_H)
        p._draw()
        said = [t for t in p.canvas.texts if t[1] == "a sentence of its own"]
        self.assertEqual(len(said), 1)
        # Never in an error colour: a muted mic is a thing to fix, not a
        # failure of Flow's — the same rule Lite's "copied" line follows.
        self.assertEqual(said[0][2], uc.NOTICE_TEXT)


class TestTheCapsuleIsFilled(unittest.TestCase):
    """The body is drawn, not just the furniture on it.

    `scripts/compact_shots.py` caught the version without it: `-transparentcolor`
    keys the canvas background out, and on Windows a keyed pixel is click-through —
    the pill was a glyph and some bars floating over the desktop, and the
    right-click meant for the menu fell through to whatever was behind.
    """

    def test_the_shell_covers_all_three_capsules(self):
        p = pill(State.IDLE, armed=False)
        p._draw()
        self.assertEqual([bbox for _pts, bbox in bodies(p, uc.SHELL)], [
            (0, 0, 44, 34), (50, 0, 118, 34), (124, 0, 192, 34)])


class TestRefineKeepsItsSplitControl(unittest.TestCase):
    def test_refine_chevron_has_a_dark_segment_and_divider_outside_hover(self):
        for state, mode, armed in ((State.IDLE, DICTATE, False),
                                   (State.LISTENING, DICTATE, True),
                                   (State.REFINING, REFINE, True)):
            with self.subTest(state=state):
                p = pill(state, mode=mode, armed=armed)
                p._draw()
                self.assertIn((94, 3, 118, 31),
                              [bbox for _pts, bbox in bodies(p, uc.BG)])
                self.assertIn(((94, 5, 94, 29), 1), segments(p, uc.SEAM))


class TestTheCapsuleMatchesTheCanvas(unittest.TestCase):
    """Item 2's pixel contract with `design/compact/gen.py` — the authority
    when the canvas and memory disagree. The photographs in `.shots/` are the
    visual gate; these pin the geometry headless."""

    def test_each_primary_body_is_a_true_stadium(self):
        p = pill(State.IDLE, armed=False)
        p._draw()
        drawn = bodies(p, uc.SHELL)
        for (pts, _bbox), (x1, y1, x2, y2) in zip(drawn, uc.SPLIT_RECTS and [
                (0, 0, 44, 34), (50, 0, 118, 34), (124, 0, 192, 34)]):
            self.assertLess(off_stadium(pts, x1, y1, x2, y2), 0.01)
            left = min(pts)
            self.assertEqual(left[0], x1)
            self.assertAlmostEqual(left[1], uc.PILL_H / 2)

    def test_the_state_ring_traces_the_active_capsule(self):
        p = pill(State.LISTENING)
        p._draw()
        (ring, width), = strokes(p, uc.HEARING)
        self.assertEqual(width, 1)
        self.assertLess(off_stadium(ring, 0.5, 0.5, 43.5, 33.5), 0.01)
        self.assertEqual(ring[0], ring[-1])

    def test_each_capsule_has_border_highlight_and_only_active_has_state_ring(self):
        p = pill(State.LISTENING)
        p._draw()
        outer = strokes(p, uc.RING_OUTER)
        self.assertEqual(len(outer), 3)
        self.assertTrue(all(width == 1 for _points, width in outer))
        self.assertLess(off_stadium(outer[0][0], 1.5, 1.5, 42.5, 32.5), 0.01)
        # `inset 0 1px 0 RING_TOP` is a straight line, not a curve: an arc
        # over the pill's own bbox is an ellipse 120 px wide, and it
        # photographed as a bulge sweeping across the capsule
        # (`.shots/01-compact-rest.png`, before this was a line).
        highlights = [a for a, _w in segments(p, uc.RING_TOP)]
        self.assertEqual(highlights, [
            (19, 2, 25, 2), (68, 1, 100, 1), (142, 1, 174, 1)])
        # It steps in with the border when a ring takes the edge, and spans
        # the flat run between the cap centres — the only part of a stadium a
        # horizontal inset line can sit on.
        self.assertEqual(len(strokes(p, uc.HEARING)), 1)


    def test_the_rest_chrome_sits_on_each_capsules_outermost_pixel(self):
        p = pill(State.IDLE, armed=False)
        p._draw()
        highlights = [a for a, _w in segments(p, uc.RING_TOP)]
        self.assertEqual(highlights, [
            (18, 1, 26, 1), (68, 1, 100, 1), (142, 1, 174, 1)])

    def test_the_mic_is_stroked_not_filled(self):
        # gen.py's `mic()`: an outlined capsule body, an arc cradle, a stem —
        # and no filled anything anywhere.
        #
        # The capsule was a `_round_rect` and is `glyphs.mic`'s arcs and
        # straight runs now (the shared glyph builds a rounded rectangle from
        # arcs so it renders the same through `GdiCanvas` as through Tk), so
        # the count is by kind rather than by primitive: two caps and a cradle
        # are the arcs, two sides and the stem are the lines.
        p = pill(State.LISTENING)
        p._draw()
        self.assertEqual(p.canvas.ovals, [])
        tint = uc.MODE_TINT[DICTATE]
        self.assertEqual(glyph_stroke(p), tint)
        kinds = [kind for kind, _c, _filled in mic_items(p)]
        self.assertEqual(sorted(kinds), ["arc", "arc", "arc",
                                         "line", "line", "line"])


class TestTapAndHoldShareOneButton(unittest.TestCase):
    def test_a_tap_cycles_the_mode(self):
        p = pill()
        p._on_press()
        p._on_release()
        p.session.toggle_mode.assert_called_once_with()
        p.session.talk_start.assert_not_called()
        p.session.talk_end.assert_not_called()

    def test_a_hold_talks(self):
        p = pill()
        with mock.patch.object(uc.time, "perf_counter", return_value=100.0):
            p._on_press()
        # Past the threshold, the next frame turns the press into an
        # utterance — the frame is the only clock, not an `after` timer.
        with mock.patch.object(
                uc.time, "perf_counter",
                return_value=100.0 + uc.PILL_HOLD_SEC + 0.01):
            p._pump_press()
        p.session.talk_start.assert_called_once_with()
        p._on_release()
        p.session.talk_end.assert_called_once_with()
        p.session.toggle_mode.assert_not_called()

    def test_a_short_press_the_frame_never_saw_is_a_tap(self):
        p = pill()
        p._on_press()
        p._pump_press()  # inside the threshold: nothing happens
        p.session.talk_start.assert_not_called()
        p._on_release()
        p.session.toggle_mode.assert_called_once_with()

    def test_a_drag_is_neither(self):
        p = pill()
        p._move_window = mock.Mock()
        p._on_press(mock.Mock(x_root=0, y_root=0, x=0, y=0))
        p._on_motion(mock.Mock(x_root=uc.PILL_DRAG_SLOP + 1, y_root=0,
                               x=0, y=0))
        with mock.patch.object(
                uc.time, "perf_counter",
                return_value=time.perf_counter() + uc.PILL_HOLD_SEC + 0.01):
            p._pump_press()
        p.session.talk_start.assert_not_called()
        p._on_release()
        p.session.toggle_mode.assert_not_called()


class TestQuittingIsQuiet(unittest.TestCase):
    def test_a_frame_that_outlives_the_window_says_nothing(self):
        # `quit_app` destroys the window while a frame begun before it is
        # still running, and `_present` is the first line of that frame to ask
        # Tk for anything. Un-caught it printed a whole traceback at somebody
        # who had just pressed quit and made them think they had broken it.
        p = pill()
        p.paint = mock.Mock()
        p.paint.present.side_effect = uc.tk.TclError(
            "can't invoke \"winfo\" command: application has been destroyed")
        p._present()
        self.assertFalse(p._alive)


class TestTheDragMovesIt(unittest.TestCase):
    """"Drag it anywhere" (Main.dc.html). It was the one gesture on the canvas
    with nothing behind it: `_on_motion` recorded that the press had travelled
    — which made the slop work — and never moved the window."""

    def press(self, p, x=0, y=0):
        p._on_press(mock.Mock(x_root=x, y_root=y, x=6, y=6))

    def test_past_the_slop_the_window_follows_the_pointer(self):
        p = pill()
        p._move_window = mock.Mock()
        self.press(p, 100, 100)
        p._on_motion(mock.Mock(x_root=140, y_root=180, x=6, y=6))
        # Moved by the pointer's travel, not snapped: the grab point inside
        # the window is subtracted, so the pill keeps the place under the
        # thumb it was picked up by.
        p._move_window.assert_called_once_with(134, 174)

    def test_inside_the_slop_nothing_moves(self):
        p = pill()
        p._move_window = mock.Mock()
        self.press(p)
        p._on_motion(mock.Mock(x_root=uc.PILL_DRAG_SLOP, y_root=0, x=6, y=6))
        p._move_window.assert_not_called()

    def test_a_hold_in_flight_is_never_dragged(self):
        # ui.py:2712's rule, kept: somebody talking into a held pill may well
        # move the mouse, and moving the window out from under them would be
        # the gesture betraying them.
        p = pill()
        p._move_window = mock.Mock()
        self.press(p)
        p._press_talking = True
        p._on_motion(mock.Mock(x_root=500, y_root=500, x=6, y=6))
        p._move_window.assert_not_called()
        self.assertFalse(p._press_moved)

    def test_the_move_is_clamped_to_the_screen(self):
        p = pill()
        p.geometry = mock.Mock()
        p.winfo_screenwidth = lambda: 1920
        p.winfo_screenheight = lambda: 1080
        p._shell_w, p._shell_h = uc.PILL_W, uc.PILL_H
        p._move_window(-50, 5000)
        p.geometry.assert_called_once_with(
            f"{uc.PILL_W}x{uc.PILL_H}+0+{1080 - uc.PILL_H}")


class TestTheClassDefaultsADrawNeeds(unittest.TestCase):
    """Every attribute `_draw` reads must exist on the class, so a fixture
    built with `__new__` draws instead of recursing through `tk.Misc.__getattr__`
    into `self.tk` — the RecursionError flow/ui.py:2345 cites."""

    def test_a_bare_instance_draws_the_primary_resting_pill(self):
        p = uc.CompactPill.__new__(uc.CompactPill)
        p.paint = p.canvas = Canvas()
        p.session = session()
        p._draw()
        self.assertEqual(rings(p), [])
        self.assertEqual(len(bodies(p, uc.SHELL)), 3)

    def test_every_drawn_attribute_is_a_class_attribute(self):
        for name in ("armed", "_flash", "_meter_level", "_eased_level",
                     "lite", "hotkeys", "on_send", "_press_at", "_press_xy",
                     "_press_moved", "_press_talking", "_menu", "_alive",
                     "no_activate"):
            with self.subTest(name=name):
                # On the class, not only assigned in `__init__` — an
                # instance-only attribute is exactly the RecursionError case.
                self.assertTrue(hasattr(uc.CompactPill, name), name)


class TestThePumpPulls(unittest.TestCase):
    def test_armed_ticks_disarmed_collects_and_both_drain(self):
        p = pill(State.LISTENING, armed=True)
        p._frame()
        p.session.tick.assert_called_once_with()
        p.session.pump_results.assert_not_called()
        p.session.events.assert_called_once_with()

        p2 = pill(State.IDLE, armed=False)
        p2._frame()
        p2.session.pump_results.assert_called_once_with()
        p2.session.tick.assert_not_called()
        p2.session.events.assert_called_once_with()

    def test_an_error_event_flashes_the_ring_red(self):
        s = session(state=State.IDLE)
        from flow.session import Event
        s.events.return_value = [Event("error", "no microphone")]
        p = pill(armed=False)
        p.session = s
        p._frame()
        self.assertEqual(p._flash, uc.FLASH_FRAMES - 1)  # one frame counted down
        self.assertEqual(p._ring_colour(), "#F2584A")

    def test_a_disarm_event_stops_the_pill_claiming_armed(self):
        from flow.session import Event
        s = session(state=State.IDLE)
        s.events.return_value = [Event("disarm", "")]
        p = pill(armed=False)
        p.session = s
        p.armed = True
        p._frame()
        self.assertFalse(p.armed)

    def test_the_hotkey_queue_is_drained_like_the_full_pills(self):
        p = pill()
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["warm", "talk", "talk-end", "mode"]
        self.assertTrue(p._drain_hotkeys())
        p.session.warm.assert_called_once_with()
        p.session.talk_start.assert_called_once_with()
        p.session.talk_end.assert_called_once_with()
        p.session.toggle_mode.assert_called_once_with()

    def test_no_hotkeys_is_a_fine_answer(self):
        p = pill()
        self.assertIsNone(p.hotkeys)
        self.assertTrue(p._drain_hotkeys())


class TestTypeSendsEndToEnd(unittest.TestCase):
    """Item 1's acceptance: hold, speak, release — and the words leave.

    The contract mirrored from `Pill` (flow/ui.py:2760-2834, 3756-3770): the
    release *arms* the send, the `draft` event that brings the decoded words
    *fires* it, and `_send` is the one place every route to a send goes
    through — which is what stops a release and the hotkey pasting the same
    words twice. The session is the fake from `session()` with `talk_end`,
    `send` and `events` configured, the same style as the rest of this file.
    """

    def sending_pill(self, s, sent, problem=""):
        """A pill whose `on_send` records what it was asked to paste."""
        p = pill(on_send=lambda text, target=None: sent.append(text) or problem)
        p.session = s
        return p

    def test_a_hold_a_release_and_a_draft_calls_on_send(self):
        from flow.session import Event
        s = session(state=State.LISTENING)
        s.talk_end.return_value = True  # words are in flight
        s.send.return_value = "the plan for Tuesday"
        sent = []
        p = self.sending_pill(s, sent)
        with mock.patch.object(uc.time, "perf_counter", return_value=100.0):
            p._on_press()
        # Past the threshold, the frame turns the press into an utterance.
        with mock.patch.object(
                uc.time, "perf_counter",
                return_value=100.0 + uc.PILL_HOLD_SEC + 0.01):
            p._pump_press()
        p._on_release()
        # Armed, not fired: the decode is still in flight, and nothing has
        # been sent or handed back yet.
        self.assertEqual(sent, [])
        s.send.assert_not_called()
        s.events.return_value = [Event("draft", "the plan for Tuesday")]
        s.draft.text = "the plan for Tuesday"
        p._pump_events()
        # The frame's own order: the drain lands the words, `_pump_send` finds
        # the decoder finished with them and fires.
        p._pump_send()
        s.send.assert_called_once_with()
        self.assertEqual(sent, ["the plan for Tuesday"])

    def test_a_returned_problem_flashes_rather_than_being_swallowed(self):
        s = session(state=State.IDLE)
        s.send.return_value = "the words"
        sent = []
        p = self.sending_pill(s, sent, problem="no window would take it")
        p._send()
        self.assertEqual(sent, ["the words"])
        self.assertEqual(p._flash, uc.FLASH_FRAMES)
        self.assertEqual(p._ring_colour(), "#F2584A")

    def test_a_draft_with_no_release_behind_it_sends_nothing(self):
        from flow.session import Event
        s = session(state=State.LISTENING)
        s.events.return_value = [Event("draft", "just dictation settling")]
        sent = []
        p = self.sending_pill(s, sent)
        p._pump_events()
        # The text is remembered — it is what a later send hands over, and
        # what item 3's panel will read — but nothing fires on its own.
        self.assertEqual(p._last_draft, "just dictation settling")
        s.send.assert_not_called()
        self.assertEqual(sent, [])

    def test_a_draft_mid_hold_does_not_fire_a_stale_send(self):
        from flow.session import Event
        s = session(state=State.LISTENING)
        s.talk_end.return_value = True
        s.send.return_value = "everything, cumulatively"
        sent = []
        p = self.sending_pill(s, sent)
        p.hotkeys = mock.Mock()
        # A release arms the send, and before the decode lands a new hold
        # begins: the first draft event arrives mid-utterance and must not
        # paste words the user is still adding to.
        p.hotkeys.drain.return_value = ["talk-end"]
        p._drain_hotkeys()
        self.assertTrue(p._send_pending)
        p.hotkeys.drain.return_value = ["talk"]
        p._drain_hotkeys()
        # The new hold supersedes the wait outright, which is what makes a
        # segment final inside it harmless: there is nothing left armed.
        self.assertFalse(p._send_pending)
        s.events.return_value = [Event("draft", "the first segment")]
        s.draft.text = "the first segment"
        p._pump_events()
        p._pump_send()
        s.send.assert_not_called()
        self.assertEqual(sent, [])
        # The words are cumulative in the draft; the next release sends them
        # all.
        p.hotkeys.drain.return_value = ["talk-end"]
        p._drain_hotkeys()
        s.events.return_value = [Event("draft", "everything, cumulatively")]
        s.draft.text = "everything, cumulatively"
        p._pump_events()
        p._pump_send()
        self.assertEqual(sent, ["everything, cumulatively"])

    def test_the_send_hotkey_sends_and_cancel_is_a_documented_no_op(self):
        s = session(state=State.DRAFT)
        s.send.return_value = "the words"
        sent = []
        p = self.sending_pill(s, sent)
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["send", "cancel"]
        self.assertTrue(p._drain_hotkeys())
        s.send.assert_called_once_with()
        self.assertEqual(sent, ["the words"])

    def test_talk_break_commits_without_arming_the_send(self):
        s = session(state=State.LISTENING)
        s.talk_end.return_value = True
        p = pill(State.LISTENING)
        p.session = s
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["talk-break"]
        p._drain_hotkeys()
        s.talk_end.assert_called_once_with()
        self.assertFalse(p._send_pending)

    def test_asks_release_does_not_arm_the_send(self):
        # Type only: in converse a release is the panel's "say more" (item 3),
        # and session.send() would ask the CLI — never this path.
        s = session(state=State.LISTENING, mode=CONVERSE)
        s.talk_end.return_value = True
        p = pill(State.LISTENING)
        p.session = s
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["talk-end"]
        p._drain_hotkeys()
        self.assertFalse(p._send_pending)

    def test_a_mode_switch_drops_a_pending_send(self):
        s = session(state=State.LISTENING)
        s.talk_end.return_value = True
        p = pill(State.LISTENING)
        p.session = s
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["talk-end"]
        p._drain_hotkeys()
        self.assertTrue(p._send_pending)
        p.hotkeys.drain.return_value = ["mode"]
        p._drain_hotkeys()
        # The words stay in the draft; the wait armed in the old mode is gone.
        self.assertFalse(p._send_pending)
        s.send.assert_not_called()

    def test_a_partial_is_discarded_until_the_panel_lands(self):
        from flow.session import Event
        s = session(state=State.LISTENING)
        s.events.return_value = [Event("partial", "hel")]
        p = pill(State.LISTENING)
        p.session = s
        p._pump_events()  # a decision, not a fall-through: nothing happens
        self.assertEqual(p._last_draft, "")
        self.assertFalse(p._send_pending)

    def test_the_send_paths_attributes_are_class_attributes(self):
        # The same RecursionError guard as the drawn attributes above: a bare
        # fixture driving `_frame` or `_pump_events` reads these, and only a
        # class attribute never reaches `tk.Misc.__getattr__`.
        for name in ("_last_draft", "_send_pending", "paste_target",
                     "_panel_open", "_panel_mode", "_panel_heard",
                     "_panel_heard_final", "_panel_result", "_ask_pending",
                     "_shell_w", "_shell_h", "_outside_was_down",
                     "_mic_gone", "_recover", "_notice", "_panel_failed",
                     "_capsule_off", "_mode_var"):
            with self.subTest(name=name):
                self.assertTrue(hasattr(uc.CompactPill, name), name)


def panel_pill(state=State.IDLE, *, mode=CONVERSE, x=100, y=400, **attrs):
    """A fixture with the Tk calls `_sync_shell` and the frame poll touch
    replaced by Mocks — a bare fixture has no real window to measure, and the
    outside-click poll would otherwise read the *test runner's* mouse."""
    p = pill(state, mode=mode, **attrs)
    # The real one back: `pill` mocks it because a bare fixture has no window,
    # and this fixture's whole job is to give it one worth measuring.
    p._sync_shell = uc.CompactPill._sync_shell.__get__(p)
    p.geometry = mock.Mock()
    # The anchor is *stated*, not faked through `winfo_*`. That is the real
    # contract now: `_sync_shell` tracks where it put the window rather than
    # reading it back, because `winfo_*` lags a `geometry` call and a sync
    # that re-anchored off a stale read walked the window down the screen by
    # the panel's height every time it ran.
    p._shell_xy = (x, y)
    p._capsule_y = y
    p.winfo_rootx = mock.Mock(return_value=x)
    p.winfo_rooty = mock.Mock(return_value=y)
    p.winfo_screenwidth = mock.Mock(return_value=1920)
    p._outside_click_now = mock.Mock(return_value=False)
    return p


class TestThePanelOpensForAskAndNeverForType(unittest.TestCase):
    """The mode → panel map: a hold in a panel mode raises the band, a hold
    in Type changes nothing (README: "Type never opens a panel")."""

    def test_a_hold_in_ask_opens_the_panel_and_arms_the_fresh_start(self):
        p = panel_pill(mode=CONVERSE)
        # On screen, which is the whole condition: an exchange somebody is
        # looking at survives the press. Over a *closed* band the hold starts
        # clean (test_compact_events.py, "a hold over a closed band").
        p._panel_open = True
        p._panel_heard, p._panel_result = "an old question", "an old answer"
        p._talk_start()
        p.session.talk_start.assert_called_once_with()
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_mode, CONVERSE)
        # "The next hold starts fresh" (Ask.dc.html) is about the thread, not
        # about wiping a visible answer before a word has arrived — so the
        # hold *arms* the clear and the first partial does it
        # (test_compact_events.py pins both halves).
        self.assertTrue(p._hold_fresh)
        self.assertEqual(p._panel_result, "an old answer")

    def test_a_hold_in_type_opens_nothing(self):
        p = panel_pill(mode=DICTATE)
        p._talk_start()
        self.assertFalse(p._panel_open)

    def test_the_map_is_the_only_place_a_mode_joins_the_panel(self):
        # Type is never here (README); the two panel modes are the whole map, with
        # the held draft's, hand-off job's and ladder failure's cards beside them
        # (none is a session mode).
        self.assertEqual(set(uc.PANEL_SPEC),
                         {REFINE, CONVERSE, uc.DRAFTING, uc.JOB, uc.FAILURE})
        self.assertNotIn(DICTATE, uc.PANEL_SPEC)


class TestTheRefinesWholeArc(unittest.TestCase):
    """Refine as a mode: hold, raw dictation heard, shaped text back, Send
    pastes. The session side is pinned in test_refine_mode.py; this is the
    panel's half — the mode landed as one `PANEL_SPEC` entry and the
    mechanism already worked."""

    def test_a_hold_in_refine_opens_the_panel(self):
        p = panel_pill(mode=REFINE)
        p._talk_start()
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_mode, REFINE)

    def test_the_release_arms_the_ask_path_not_the_paste(self):
        # `_talk_end`'s gate, revisited: PANEL_SPEC covers REFINE, and the
        # paste rule stays Type-only.
        p = panel_pill(State.LISTENING, mode=REFINE)
        p.session.talk_end.return_value = True
        p._talk_end(send=True)
        self.assertTrue(p._ask_pending)
        self.assertFalse(p._send_pending)

    def test_the_shaped_text_lands_in_the_result_block(self):
        from flow.session import Event
        p = panel_pill(State.REFINING, mode=REFINE)
        p._panel_open = True
        p.session.events.return_value = [Event("reply", "the shaped prompt")]
        p._pump_events()
        self.assertEqual(p._panel_result, "the shaped prompt")

    def test_the_send_chip_pastes_the_result_and_closes(self):
        sent = []
        p = panel_pill(mode=REFINE,
                       on_send=lambda text, target=None: sent.append((text, target)) or "")
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_result = "the shaped prompt"
        p.paste_target = 0xBEEF
        # Off the layout, not the module constant: the footer travels with the
        # band's bottom edge and the band travels with its text.
        send_rect = p._panel_layout().send
        p._panel_click(mock.Mock(x=send_rect[0] + 4, y=send_rect[1] + 4))
        self.assertEqual(sent, [("the shaped prompt", 0xBEEF)])
        self.assertFalse(p._panel_open)

    def test_the_refine_panel_draws_the_gold_tag_and_send(self):
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_heard = "the raw dictation"
        p._panel_heard_final = True
        p._panel_result = "the shaped prompt"
        p._draw()
        texts = [t[1] for t in p.canvas.texts]
        self.assertIn("heard", texts)
        # The tag names the kind the result was written as (flow/kinds.py). It
        # read "refined for this repo" over every result until 2026-11-22,
        # including an email and one written with no workspace at all.
        self.assertIn("refined as a prompt", texts)
        self.assertNotIn("refined for this repo", texts)
        self.assertIn("hold the mic to say more", texts)
        self.assertIn("Send", texts)
        # The tag carries the hue — Refine's result has no accent bar
        # (Refine.dc.html; the bar is Ask's card).
        gold = [t[1] for t in p.canvas.texts if t[2] == uc.REFINE_GOLD]
        self.assertEqual(gold, ["refined as a prompt"])
        self.assertEqual([r for r in p.canvas.rects if r[4] == uc.REFINE_GOLD],
                         [])
        heard = [t for t in p.canvas.texts if t[1] == "the raw dictation"]
        self.assertEqual(heard[0][2], uc.PLACEHOLDER)

    def test_the_tap_cycles_three_ways_for_free(self):
        # The tap calls the session's cycle with no opinion of its own — the
        # three-way order is toggle_mode's (test_refine_mode.py pins it), so
        # Type → Refine → Ask cost the pill nothing.
        p = pill(mode=REFINE)
        p._on_press()
        p._on_release()
        p.session.toggle_mode.assert_called_once_with()


class TestTheAsksWholeArc(unittest.TestCase):
    """Hold, partials, release, draft, reply — the panel's question and answer."""

    def test_a_partial_is_the_heard_blocks_live_text(self):
        from flow.session import Event
        p = panel_pill(State.LISTENING, mode=CONVERSE)
        p._talk_start()
        p.session.events.return_value = [Event("partial", "where does the")]
        p._pump_events()
        self.assertEqual(p._panel_heard, "where does the")
        self.assertFalse(p._panel_heard_final)  # italic until the draft lands

    def test_a_partial_with_no_panel_is_still_nothing(self):
        from flow.session import Event
        p = panel_pill(State.LISTENING, mode=CONVERSE)
        p.session.events.return_value = [Event("partial", "where does the")]
        p._pump_events()
        self.assertEqual(p._panel_heard, "")

    def test_the_release_arms_the_ask_and_the_pump_fires_it(self):
        from flow.session import Event
        p = panel_pill(State.LISTENING, mode=CONVERSE)
        p._talk_start()
        p.session.talk_end.return_value = True  # words are in flight
        p._talk_end(send=True)
        self.assertTrue(p._ask_pending)
        p.session.send.assert_not_called()
        p.session.events.return_value = [Event("draft", "where does the pill decide?")]
        p.session.draft.text = "where does the pill decide?"
        p._pump_events()
        p._pump_send()
        # The question goes to the CLI — session.send() in converse asks —
        # and is never pasted: on_send is Type's path, not this one's.
        p.session.send.assert_called_once_with()
        self.assertFalse(p._ask_pending)
        self.assertEqual(p._panel_heard, "where does the pill decide?")
        self.assertTrue(p._panel_heard_final)
        self.assertEqual(p._panel_result, "")  # cleared for the coming answer

    def test_the_reply_lands_in_the_result_block(self):
        from flow.session import Event
        p = panel_pill(State.ASKING, mode=CONVERSE)
        p._panel_open = True
        p.session.events.return_value = [Event("reply", "PILL_HOLD_SEC, 0.30 s.")]
        p._pump_events()
        self.assertEqual(p._panel_result, "PILL_HOLD_SEC, 0.30 s.")

    def test_a_reply_reopens_a_closed_panel_rather_than_landing_nowhere(self):
        from flow.session import Event
        p = panel_pill(State.ASKING, mode=CONVERSE)
        p.session.events.return_value = [Event("reply", "the answer")]
        p._pump_events()
        # P2: Esc was "not looking right now", not "never tell me".
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_result, "the answer")


class TestThePanelCloses(unittest.TestCase):
    def test_the_cancel_hotkey_is_the_panels_esc(self):
        p = panel_pill(mode=CONVERSE)
        p._talk_start()
        self.assertTrue(p._panel_open)
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["cancel"]
        p._drain_hotkeys()
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_mode, uc.CANCELLED)
        self.assertEqual(p._card_actions()[-1][1], "recover_cancelled")

    def test_a_mode_switch_closes_the_band_it_does_not_belong_to(self):
        from flow.session import Event
        p = panel_pill(mode=CONVERSE)
        p._talk_start()
        p.session.events.return_value = [Event("mode", DICTATE)]
        p._pump_events()
        self.assertFalse(p._panel_open)

    def test_a_click_outside_closes_via_the_frame_poll(self):
        p = panel_pill(mode=CONVERSE)
        p._talk_start()
        p._outside_click_now.return_value = True
        p._frame()
        self.assertFalse(p._panel_open)

    def test_closing_drops_an_armed_ask(self):
        p = panel_pill(State.LISTENING, mode=CONVERSE)
        p._talk_start()
        p.session.talk_end.return_value = True
        p._talk_end(send=True)
        self.assertTrue(p._ask_pending)
        p._close_panel()
        self.assertFalse(p._ask_pending)

    def test_the_close_chip_closes_and_only_the_band_hit_tested(self):
        p = panel_pill(mode=CONVERSE)
        p._talk_start()
        close = p._panel_layout().close
        x = (close[0] + close[2]) // 2
        p._on_press(mock.Mock(x=x, y=(close[1] + close[3]) // 2,
                              x_root=0, y_root=0))
        self.assertFalse(p._panel_open)
        # The close never moves whatever the band does: it is in the strip,
        # which is the band's top row.
        self.assertEqual(close, uc.CLOSE_RECT)
        # And a band click that hits no chip is not a hold either — the foot
        # is the holdable part, the band is buttons and text.
        p._open_panel()
        p._on_press(mock.Mock(x=200, y=100, x_root=0, y_root=0))
        self.assertIsNone(p._press_at)


class TestTheFootStaysHoldable(unittest.TestCase):
    """"The pill never hides and never moves" — a press in the foot band is a
    hold, which in Ask is the reply path."""

    def test_a_press_in_the_primary_capsules_is_a_hold_not_a_chip(self):
        p = panel_pill(State.IDLE, mode=CONVERSE)
        p._talk_start()
        p._talk_end(send=False)
        # Below the band, whatever height the band came out at.
        capsule = p._panel_layout().band_h + 17
        p._on_press(mock.Mock(x=60, y=capsule, x_root=0, y_root=0))
        self.assertIsNotNone(p._press_at)

    def test_a_hold_while_the_panel_is_up_asks_a_reply(self):
        from flow.session import Event
        p = panel_pill(State.IDLE, mode=CONVERSE)
        # The first exchange is on screen.
        p._talk_start()
        p.session.talk_end.return_value = True
        p._talk_end(send=True)
        p._ask()
        p._panel_result = "the first answer"
        # The foot hold starts fresh — "hold the mic to reply" — and the
        # clearing waits for the words, so the answer is still readable until
        # the reply's own first partial lands.
        p._talk_start()
        self.assertEqual(p._panel_result, "the first answer")
        p.session.events.return_value = [Event("partial", "and what about")]
        p._pump_events()
        self.assertEqual(p._panel_result, "")
        p.session.talk_end.return_value = True
        p._talk_end(send=True)
        self.assertTrue(p._ask_pending)
        # And it is the ask that is armed, never the paste.
        self.assertFalse(p._send_pending)


class TestTheWindowGrowsAndReturns(unittest.TestCase):
    def test_the_geometry_is_400_wide_with_the_band_192_without(self):
        p = panel_pill(mode=CONVERSE, x=100, y=400)
        p._open_panel()
        # Nothing has been said, so the band is at its floor — `PANEL_H`, the
        # resting proportions the artboards drew. The primary pill's bottom edge
        # anchors: 400 + 34 - 234 = 200.
        self.assertEqual(p._panel_h(), uc.PANEL_H)
        p.geometry.assert_called_once_with("400x234+0+200")
        self.assertEqual((p._shell_w, p._shell_h), (uc.PANEL_W, 234))
        # Closing returns to 192×34 on the same capsule top — which needs no
        # help from the test, because the anchor never moved.
        p._close_panel()
        p.geometry.assert_called_with("192x34+100+400")

    def test_the_band_grows_left_rather_than_off_the_right_edge(self):
        p = panel_pill(mode=CONVERSE, x=1800, y=400)
        p._open_panel()
        p.geometry.assert_called_once_with("400x234+1520+200")

    def test_the_shell_sync_no_ops_when_nothing_changed(self):
        p = panel_pill()
        p._sync_shell()
        p.geometry.assert_not_called()


class TestThePanelsChips(unittest.TestCase):
    def test_copy_puts_the_result_on_the_clipboard_and_leaves_the_panel_up(self):
        p = panel_pill(mode=CONVERSE)
        p._panel_open = True
        p._panel_result = "the answer"
        copy_rect = p._panel_layout().copy
        with mock.patch.object(uc, "_copy_to_clipboard",
                               return_value="") as copy:
            p._panel_click(mock.Mock(x=copy_rect[0] + 4, y=copy_rect[1] + 4))
        copy.assert_called_once_with(p, "the answer")
        self.assertTrue(p._panel_open)  # "Copy leaves the panel up"

    def test_copy_falls_back_to_the_heard_question(self):
        p = panel_pill(mode=CONVERSE)
        p._panel_heard = "the question"
        with mock.patch.object(uc, "_copy_to_clipboard",
                               return_value="") as copy:
            p._copy_result()
        copy.assert_called_once_with(p, "the question")

    def test_a_copy_problem_is_a_red_flash(self):
        p = panel_pill(mode=CONVERSE)
        p._panel_result = "the answer"
        with mock.patch.object(uc, "_copy_to_clipboard",
                               return_value="could not copy: busy"):
            p._copy_result()
        self.assertEqual(p._flash, uc.FLASH_FRAMES)

    def test_asks_footer_has_no_send_to_click(self):
        # Ask's spec never sets "send", so a press where Send would be never
        # pastes. Since Flow Home that slot is Continue in Flow's, so the press
        # carries the conversation to the page instead (the canvas's Pill).
        p = panel_pill(mode=CONVERSE)
        p._panel_open = True
        p._panel_result = "the answer"
        send_rect = p._panel_layout().send
        with mock.patch.object(p, "_panel_send") as send, \
                mock.patch.object(p, "_continue_in_flow") as carry:
            p._panel_click(mock.Mock(x=send_rect[0] + 4, y=send_rect[1] + 4))
        send.assert_not_called()
        carry.assert_called_once_with()
        self.assertFalse(uc.PANEL_SPEC[CONVERSE]["send"])

    def test_the_send_mechanism_pastes_the_result_and_closes(self):
        # Item 4's Refine flow, wired ahead of it: the result goes where the
        # user was, through item 1's on_send contract, target included.
        sent = []
        p = panel_pill(mode=CONVERSE,
                       on_send=lambda text, target=None: sent.append((text, target)) or "")
        p._panel_open = True
        p._panel_result = "the refined text"
        p.paste_target = 0xBEEF
        p._panel_send()
        self.assertEqual(sent, [("the refined text", 0xBEEF)])
        self.assertFalse(p._panel_open)


class TestThePanelDraws(unittest.TestCase):
    """The band and primary capsules against the recording fake."""

    def open(self, **attrs):
        p = panel_pill(mode=CONVERSE, **attrs)
        p._panel_open = True
        p._panel_mode = CONVERSE
        return p

    def test_the_band_the_seam_and_the_strip(self):
        p = self.open()
        p._draw()
        # The band is SHELL with the RING_OUTER border; the strip is its own
        # darker fill — both polygons, both present.
        fills = {(fill, outline) for _a, fill, outline in p.canvas.polys}
        self.assertIn((uc.SHELL, uc.RING_OUTER), fills)
        self.assertIn((uc.STRIP, ""), fills)
        # The panel seam, strip divider, and Refine's persistent split divider.
        seams = [fill for _a, fill, _w in p.canvas.lines if fill == uc.SEAM]
        self.assertEqual(len(seams), 3)

    def test_the_strip_names_the_workspace(self):
        p = self.open()
        p._draw()
        texts = [t[1] for t in p.canvas.texts]
        self.assertIn("~/dev/products/flow", texts)
        self.assertIn("grounded", texts)

    def test_the_strip_says_when_there_is_no_workspace(self):
        p = self.open()
        p.session.workspace = ""
        p._draw()
        texts = [t[1] for t in p.canvas.texts]
        self.assertIn("no workspace", texts)
        self.assertIn("plain talk", texts)

    def test_the_heard_block_is_italic_until_final(self):
        p = self.open()
        p._panel_heard = "where does the"
        p._panel_heard_final = False
        p._draw()
        heard = [t for t in p.canvas.texts if t[1] == "where does the"]
        self.assertEqual(len(heard), 1)
        self.assertIn("italic", heard[0][3])
        p._panel_heard_final = True
        p._draw()
        heard = [t for t in p.canvas.texts if t[1] == "where does the"]
        self.assertNotIn("italic", heard[0][3] if len(heard[0][3]) > 3 else ())

    def test_the_result_block_carries_the_modes_accent(self):
        p = self.open()
        p._panel_result = "the answer"
        p._draw()
        self.assertIn("the answer", [t[1] for t in p.canvas.texts])
        bars = [r for r in p.canvas.rects if r[4] == uc.CARD_ACCENT]
        self.assertEqual(len(bars), 1)

    def test_asks_footer_is_copy_and_the_hint_no_send(self):
        p = self.open()
        p._draw()
        texts = [t[1] for t in p.canvas.texts]
        self.assertIn("Copy", texts)
        self.assertIn("hold to reply", texts)
        self.assertNotIn("Send", texts)
        # decisions.md 2026-11-24: Insert, between Copy and the hint.
        self.assertEqual(texts[texts.index("Copy") + 1], "Insert")

    def test_insert_lands_the_answer_where_a_refine_would(self):
        p = self.open()
        p._panel_result = "Use ALTER TABLE."
        p._deliver = mock.Mock()
        p._say = mock.Mock()
        p._insert_answer()
        p._deliver.assert_called_once_with("Use ALTER TABLE.")
        p._say.assert_called_once_with("answer inserted")

    def test_insert_label_tracks_target_pin_and_missing_destination(self):
        p = pill()
        p._text_width = lambda label, font: len(label) * 5
        p.paste_target = 17
        p.lite = False
        p.session.target_app = "Outlook.EXE"
        self.assertEqual(p._insert_label(), "Insert → Outlook")
        p.pinned, p.pinned_name = 17, "Outlook"
        self.assertEqual(p._insert_label(), "Insert → Outlook (pinned)")
        p.pinned_name = "Long application name for a narrow answer card"
        self.assertIn("… (pinned)", p._insert_label())
        self.assertLess(p._insert_bounds(0)[2], uc._continue_rect(0)[0])
        p.paste_target = 0
        self.assertEqual(p._insert_label(), "Insert")

    def test_insert_before_the_answer_says_so(self):
        p = self.open()
        p._panel_result = ""
        p._deliver = mock.Mock()
        p._say = mock.Mock()
        p._insert_answer()
        p._deliver.assert_not_called()
        p._say.assert_called_once_with("nothing to insert yet - the answer has not come back")

    def test_primary_capsules_dock_below_the_panel(self):
        p = self.open()
        p._draw()
        band = p._panel_layout().band_h
        capsule_bodies = [b for b in bodies(p, uc.SHELL) if b[1][1] == band]
        self.assertEqual([bbox for _pts, bbox in capsule_bodies], [
            (100, band, 144, band + 34),
            (150, band, 218, band + 34),
            (224, band, 292, band + 34),
        ])
        for pts, (x1, y1, x2, y2) in capsule_bodies:
            self.assertLess(off_stadium(pts, x1, y1, x2, y2), 0.01)

    def test_the_state_ring_wraps_only_the_active_primary_capsule(self):
        p = self.open(state=State.LISTENING)
        p._draw()
        band = p._panel_layout().band_h
        (ring, width), = strokes(p, uc.HEARING)
        self.assertEqual(width, 1)
        self.assertEqual(ring[0], ring[-1])
        self.assertTrue(all(y >= band for _x, y in ring))
        self.assertLess(off_stadium(ring, 224.5, band + 0.5, 291.5, band + 33.5), 0.01)
        capsule_borders = [st for st in strokes(p, uc.RING_OUTER)
                           if st[0][0][1] >= band]
        self.assertEqual(len(capsule_borders), 3)


class TestTheMenuIsWorkspaceDcHtml(unittest.TestCase):
    """The right-click menu: three modes with the check on the current one,
    the hints as disabled entries (Tk has no sub-line row), Switch workspace
    with the path beneath it, and Open Flow with its hint — the one door to
    everything the pill does not do (decisions.md 2026-09-22). Workbench setup
    and Design moved into Flow Home, which both surfaces can reach."""

    def build(self, mode=DICTATE, workspace="~/dev/products/flow",
              design="compact"):
        p = pill(mode=mode)
        p.session.workspace = workspace
        p.session.profile = mock.Mock(design=design)
        m = FakeMenu()
        # A machine with a tray, which is the artboard's machine: the Mac's extra
        # Quit row is its own test below.
        with mock.patch.object(uc.tk, "StringVar", FakeVar), \
                mock.patch.object(uc, "_dark_menu", FakeMenu), \
                mock.patch.object(uc.tray, "available", return_value=True):
            p._populate_menu(m)
        return p, m

    def test_with_no_tray_the_menu_carries_quit(self):
        # A Mac: no tray icon to hold Quit, no `quit` hotkey registered. The row the
        # tray would have carried comes back, last, and it is the real quit.
        p = pill()
        p.session.workspace = "~/dev/products/flow"
        p.session.profile = mock.Mock(design="compact")
        m = FakeMenu()
        with mock.patch.object(uc.tk, "StringVar", FakeVar), \
                mock.patch.object(uc, "_dark_menu", FakeMenu), \
                mock.patch.object(uc.tray, "available", return_value=False):
            p._populate_menu(m)
        self.assertEqual(m.order[-1], "Quit Flow")
        p.quit_app = mock.Mock()
        p.after_idle = mock.Mock()
        m.commands["Quit Flow"]()
        # Once the menu's own loop has returned (2026-12-08: a quit from inside it
        # raised a TclError on a Mac), and then it is the real quit.
        p.quit_app.assert_not_called()
        p.after_idle.assert_called_once_with(p.quit_app)

    def test_the_structure_in_order(self):
        _p, m = self.build()
        self.assertEqual(
            m.order,
            ["Paste last", "Pin to this app", "Hold drafts in this app",
             "Flow in this app…", "Microphone", "Hide the pill for an hour",
             "Transforms…", "Open Flow", "Open notes", "Hide the pill", "Quit Flow"])
        self.assertIsNotNone(m.commands["Open notes"])

    def test_open_flow_opens_home(self):
        p, m = self.build()
        p.session.home = mock.Mock()
        p.session.home.open.return_value = ""
        m.commands["Open Flow"]()
        p.session.home.open.assert_called_once_with("home")

    def test_a_home_that_cannot_open_says_why_on_the_strip(self):
        # A menu row that does nothing and says nothing is the failure Flow
        # Home exists to end — so the reason reaches the one line this pill has.
        p, m = self.build()
        p.session.home = mock.Mock()
        p.session.home.open.return_value = "could not open a window"
        p._say = mock.Mock()
        m.commands["Open Flow"]()
        p._say.assert_called_once_with("could not open a window")

    def test_there_is_no_design_cascade_any_more(self):
        # The design switch lives on Flow Home's Settings page, which both
        # surfaces reach — so the 2026-09-04 exception has nothing to protect.
        _p, m = self.build()
        self.assertNotIn("Design", m.order)
        self.assertEqual(m.cascades, {})

    def test_the_menu_ends_where_the_artboard_ends(self):
        # The redesign adds Hide the pill beside the hour hide; the tray remains
        # the escape hatch, and Quit Flow is still the final row.
        _p, m = self.build()
        self.assertEqual(m.order[-1], "Quit Flow")
        for gone in ("Hide to tray", "Quit", "Design", "Workbench setup"):
            self.assertNotIn(gone, m.order)

    def test_a_style_is_selected_from_the_menu(self):
        # decisions.md 2026-11-24: the same setting as Flow Home's Styles page.
        p, m = self.build()
        p.session.profile.style_shortcuts = {"prompt": "⌥⇧1"}
        with mock.patch.object(uc.tk, "StringVar", FakeVar):
            p._add_style_rows(m)
        self.assertEqual(m.options["Prompt"]["accelerator"], "⌥⇧1")
        self.assertNotIn("Prompt · ⌥⇧1", m.commands)
        m.commands["Email"]()
        p.session.select_style.assert_called_once_with("email")
        p.session.home = mock.Mock()
        p.session.home.open.return_value = ""
        m.commands["Edit writing styles…"]()
        p.session.home.open.assert_called_once_with("styles")

    def test_refine_menu_names_the_drawn_draft_choice(self):
        p, m = self.build()
        p.session.target_app = "Terminal"
        p.session.profile.landing = {}
        with mock.patch.object(uc.tk, "BooleanVar", FakeVar):
            p._add_landing_row(m)
        self.assertIn("Hold drafts in Terminal", m.commands)

    def test_a_perspective_is_selected_from_the_menu(self):
        # decisions.md 2026-11-24: the Styles rows' twin for Ask.
        from flow.profile import Profile
        import tempfile
        from pathlib import Path as _P
        p = pill(mode=DICTATE)
        p.session.workspace = ""
        p.session.profile = Profile(_P(tempfile.mkdtemp()) / "profile.json")
        m = FakeMenu()
        with mock.patch.object(uc.tk, "StringVar", FakeVar),                 mock.patch.object(uc, "_dark_menu", FakeMenu):
            p._add_perspective_rows(m)
        at = m.order.index("Perspectives")
        self.assertEqual(m.order[at + 1:at + 5],
                         ["No perspective", "Architecture", "Business", "Edit perspectives…"])
        m.commands["Business"]()
        p.session.select_perspective.assert_called_once_with("business")

    def test_the_modes_are_named_for_the_job_not_the_mechanism(self):
        self.assertEqual(uc.MODE_NAME,
                         {DICTATE: "Dictate", REFINE: "Refine", CONVERSE: "Ask"})

    def test_the_menu_is_rebuilt_on_open(self):
        # The check and the path are the values of now: switching modes and
        # re-opening must move the tick, not leave it where the menu was made.
        p = pill(mode=DICTATE)
        p.session.workspace = "~/dev/products/flow"
        m = FakeMenu()
        m.delete = mock.Mock()
        p._menu = m
        p.session.profile = mock.Mock(design="compact")
        with mock.patch.object(uc.tk, "StringVar", FakeVar),                 mock.patch.object(uc, "_dark_menu", FakeMenu):
            p._on_menu(mock.Mock(x_root=10, y_root=10))
        m.delete.assert_called_once_with(0, "end")
        self.assertIn("Pin to this app", m.commands)


class TestThePalette(unittest.TestCase):
    """The palette's logic, driven headless: the filter, the pinned row, the
    choice. The window and the keys are thin triggers beside it."""

    WORKSPACES = ("~/dev/products/flow", "~/dev/products/flow-lite-notes",
                  "~/work/riverflow")

    def palette(self, query=""):
        pal = uc._Palette(self.WORKSPACES)
        pal.query = query
        return pal

    def test_the_filter_is_a_case_insensitive_substring_in_profile_order(self):
        rows = self.palette("FLO").rows()
        # The profile's own order is the ranking — the filter never re-sorts.
        self.assertEqual([label for label, _n in rows],
                         ["~/dev/products/flow", "~/dev/products/flow-lite-notes",
                          "~/work/riverflow", uc._Palette.NONE])

    def test_the_filter_narrows(self):
        rows = self.palette("lite").rows()
        self.assertEqual([label for label, _n in rows],
                         ["~/dev/products/flow-lite-notes", uc._Palette.NONE])

    def test_no_workspace_is_always_last_and_never_filtered_out(self):
        rows = self.palette("zzz-no-such-folder").rows()
        self.assertEqual(rows, [(uc._Palette.NONE, True)])

    def test_choosing_the_pinned_row_clears_the_workspace(self):
        pal = self.palette("lite")
        self.assertIsNone(pal.choose(1))
        self.assertEqual(pal.choose(0), "~/dev/products/flow-lite-notes")

    def test_typing_and_backspace_edit_the_query(self):
        pal = uc._Palette(self.WORKSPACES)
        for ch in "flo":
            pal.type(ch)
        self.assertEqual(pal.query, "flo")
        pal.backspace()
        self.assertEqual(pal.query, "fl")

    def test_the_recents_come_from_the_profile_record(self):
        p = pill()
        p.session.profile.workspaces = ["~/a", "~/b"]
        self.assertEqual(p._workspace_recents(), ["~/a", "~/b"])


class TestThePaletteWindow(unittest.TestCase):
    """The thin triggers: keys and clicks on the box reach the palette's
    logic and the session, and every way out closes."""

    def open(self):
        p = panel_pill(mode=CONVERSE)
        p._palette = uc._Palette(["~/dev/products/flow", "~/work/riverflow"])
        p._box_kind = "palette"
        p._sync_box = mock.Mock()
        p._close_box = mock.Mock(wraps=lambda: setattr(p, "_palette", None))
        return p

    def key(self, p, keysym, char=""):
        p._on_box_key(mock.Mock(keysym=keysym, char=char))

    def test_letters_and_backspace_drive_the_query(self):
        p = self.open()
        self.key(p, "f", "f")
        self.key(p, "l", "l")
        self.key(p, "BackSpace")
        self.assertEqual(p._palette.query, "f")
        self.assertEqual(p._sync_box.call_count, 3)

    def test_enter_sets_the_top_hit_and_closes(self):
        p = self.open()
        for ch in "river":
            self.key(p, ch, ch)
        self.key(p, "Return")
        p.session.set_workspace.assert_called_once_with("~/work/riverflow")
        p._close_box.assert_called_once()

    def test_enter_on_the_pinned_row_clears_the_workspace(self):
        p = self.open()
        self.key(p, "z", "z")  # narrows to the pinned row alone
        self.key(p, "Return")
        p.session.set_workspace.assert_called_once_with(None)

    def test_esc_leaves_it_without_touching_the_workspace(self):
        p = self.open()
        self.key(p, "Escape")
        p.session.set_workspace.assert_not_called()
        p._close_box.assert_called_once()

    def test_a_row_click_is_the_same_choice(self):
        p = self.open()
        y = uc.PALETTE_FIELD_H + uc.PALETTE_ROW_H + 5  # the second row
        p._on_box_click(mock.Mock(y=y))
        p.session.set_workspace.assert_called_once_with("~/work/riverflow")
        p._close_box.assert_called_once()


class TestThePaletteDraws(unittest.TestCase):
    def test_the_palette_draws_the_top_hit_lit_and_the_pinned_row_grey(self):
        p = panel_pill(mode=CONVERSE)
        p._palette = uc._Palette(["~/dev/products/flow", "~/work/riverflow"])
        p._palette.query = "flo"
        p._box_kind = "palette"
        c = Canvas()
        p._draw_palette(c)
        # The top row carries the highlight (CHIP), the caret is the green
        # line, the pinned row reads grey, and the footer says the keys.
        self.assertTrue(any(r[4] == uc.CHIP for r in c.rects))
        self.assertTrue(any(fill == uc.HEARING for _a, fill, _w in c.lines))
        labels = {t[1]: t[2] for t in c.texts}
        self.assertEqual(labels[uc._Palette.NONE], uc.PLACEHOLDER)
        self.assertEqual(labels["~/dev/products/flow"], uc.CODE)
        self.assertIn("↵ set    esc leave it", labels)


class TestTheTrayStays(unittest.TestCase):
    """Kept against the canvas (decided 2026-09-03): the escape hatch if the
    pill is ever dragged somewhere unreachable."""

    def tray_pill(self):
        p = panel_pill()
        p.withdraw = mock.Mock()
        p.deiconify = mock.Mock()
        p.lift = mock.Mock()
        return p

    def test_hide_to_tray_starts_the_icon_and_withdraws(self):
        p = self.tray_pill()
        icon = mock.Mock()
        icon.start.return_value = True
        with mock.patch.object(uc.tray, "available", return_value=True), \
                mock.patch.object(uc.tray, "Tray", return_value=icon):
            self.assertTrue(p.hide_to_tray())
        icon.start.assert_called_once_with()
        p.withdraw.assert_called_once_with()
        self.assertTrue(p._hidden)
        self.assertEqual(p._home, (100, 400))

    def test_no_notification_area_means_no_hiding(self):
        # Invariant 4 in a new place: a withdrawn window with no icon behind
        # it is a Flow only Task Manager can reach.
        p = self.tray_pill()
        with mock.patch.object(uc.tray, "available", return_value=False):
            self.assertFalse(p.hide_to_tray())
        p.withdraw.assert_not_called()
        self.assertFalse(p._hidden)

    def test_the_icon_is_the_way_back(self):
        p = self.tray_pill()
        p._hidden = True
        p._home = (100, 400)
        p.show_from_tray()
        p.geometry.assert_called_with("+100+400")
        p.deiconify.assert_called_once_with()
        self.assertFalse(p._hidden)

    def test_the_tray_queue_is_drained_on_the_frame(self):
        import queue as q
        p = self.tray_pill()
        p._tray = mock.Mock()
        p._tray_events = q.Queue()
        p._tray_events.put(uc.tray.SHOW)
        p._hidden = True
        p._drain_tray()
        p.deiconify.assert_called_once_with()

    def test_quit_stops_the_tray_before_the_window_goes(self):
        p = self.tray_pill()
        p._tray = mock.Mock()
        p.destroy = mock.Mock()
        p.quit_app()
        p._tray.stop.assert_called_once_with()
        p.session.close.assert_called_once_with()



class TestTheMenuBarStandsInForThePill(unittest.TestCase):
    """Mac launches with a pill. Explicitly hiding it still allows temporary panels."""

    def menu_pill(self):
        p = TestTheTrayStays.tray_pill(None)
        p.menu_bar = True
        p._panel_open = False
        return p

    def test_pill_shown_on_launch_until_explicitly_hidden(self):
        p = self.menu_pill()
        p._sync_menu_bar()
        p.withdraw.assert_not_called()
        self.assertTrue(p.pill_wanted)
        p.hide_pill()
        self.assertTrue(p._hidden)

    def test_off_screen_with_nothing_to_show(self):
        p = self.menu_pill()
        p.pill_wanted = False
        p._sync_menu_bar()
        p.withdraw.assert_called_once_with()
        self.assertTrue(p._hidden)

    def test_no_tray_is_needed_to_hide(self):
        p = self.menu_pill()
        p.pill_wanted = False
        with mock.patch.object(uc.tray, "available", return_value=False):
            p._sync_menu_bar()
        self.assertTrue(p._hidden)

    def test_a_panel_brings_it_up_and_its_close_takes_it_away(self):
        p = self.menu_pill()
        p.pill_wanted = False
        p._sync_menu_bar()
        p._panel_open = True
        p._sync_menu_bar()
        p.deiconify.assert_called_once_with()
        self.assertFalse(p._hidden)
        p._panel_open = False
        p._sync_menu_bar()
        self.assertTrue(p._hidden)

    def test_show_the_pill_keeps_it_until_hide(self):
        p = self.menu_pill()
        p.pill_wanted = False
        p._sync_menu_bar()
        p._reopen()
        self.assertTrue(p.pill_wanted)
        p._sync_menu_bar()
        self.assertFalse(p._hidden)
        p.hide_pill()
        self.assertFalse(p.pill_wanted)
        self.assertTrue(p._hidden)

    def test_never_outside_flow_app(self):
        p = TestTheTrayStays.tray_pill(None)
        p._sync_menu_bar()
        p.withdraw.assert_not_called()
        self.assertFalse(p._hidden)

    def test_the_frame_keeps_it_in_step(self):
        import inspect
        self.assertIn("self._sync_menu_bar()", inspect.getsource(uc.CompactPill._frame))

class TestNoCliMeansTypeOnly(unittest.TestCase):
    """States.dc.html, first case: with no agent CLI on PATH, Refine and Ask
    are simply not offered — grey, not red. Type never depends on the CLI."""

    def test_a_tap_with_no_cli_does_not_cycle(self):
        p = pill(mode=DICTATE)
        p.session.provider = ""
        p._on_press()
        p._on_release()
        p.session.toggle_mode.assert_not_called()
        self.assertEqual(p._flash, 0)  # grey, not red: nothing happened

    def test_a_tap_with_a_cli_cycles(self):
        p = pill(mode=DICTATE)
        p._on_press()
        p._on_release()
        p.session.toggle_mode.assert_called_once_with()

    def test_the_mode_chord_follows_the_same_rule(self):
        p = pill(mode=DICTATE)
        p.session.provider = ""
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["mode"]
        p._drain_hotkeys()
        p.session.toggle_mode.assert_not_called()

    def test_already_off_type_the_cycle_is_the_way_back(self):
        # The CLI vanished mid-session: Type is the one mode left to offer.
        p = pill(mode=REFINE)
        p.session.provider = ""
        p._on_press()
        p._on_release()
        p.session.toggle_mode.assert_called_once_with(to=DICTATE)

    def test_capsule_modes_that_need_an_agent_are_refused_without_one(self):
        for mode in (REFINE, CONVERSE):
            with self.subTest(mode=mode):
                p = pill(mode=DICTATE)
                p.session.provider = ""
                p._activate_capsule(mode)
                p.session.toggle_mode.assert_not_called()
                p.session.talk_start.assert_not_called()
                self.assertEqual(p._notice_text, uc.NO_CLI_LINE)


class TestTheMicIsGone(unittest.TestCase):
    """States.dc.html, second case: slashed glyph, red ring, and the one
    gesture the pill refuses outright."""

    def test_a_hold_into_a_dead_mic_sets_the_slash_and_the_ring(self):
        p = pill(State.IDLE, armed=False)
        p.session.talk_start.side_effect = OSError("device held exclusively")
        p._talk_start()
        self.assertTrue(p._mic_gone)
        self.assertFalse(p._press_talking)
        self.assertEqual(p._ring_colour(), "#F2584A")
        self.assertEqual(p._glyph_tint(), "#F2584A")

    def test_the_refusal_is_persistent_not_a_flash(self):
        p = pill(State.IDLE, armed=False)
        p.session.talk_start.side_effect = OSError("gone")
        p._talk_start()
        p._flash = 0  # the flash can end; the answer cannot
        self.assertEqual(p._ring_colour(), "#F2584A")

    def test_a_capture_that_answers_clears_the_slash(self):
        p = pill(State.IDLE, armed=False)
        p._mic_gone = True
        p._talk_start()
        self.assertFalse(p._mic_gone)

    def test_the_slashed_glyph_is_drawn(self):
        p = pill(State.IDLE, armed=False, _mic_gone=True)
        p._draw()
        # gen.py's slash: one diagonal across the glyph, in the ring's red —
        # the only red line that moves on both axes (the ring's runs are
        # horizontal, the stem vertical).
        slashes = [a for a, _w in segments(p, "#F2584A")
                   if a[0] != a[2] and a[1] != a[3]]
        coords, = slashes
        x0, y0 = coords[0] - 15, coords[1] - 8
        x1, y1 = coords[2] - 15, coords[3] - 8
        self.assertEqual((round(x0, 1), round(y0, 1),
                          round(x1, 1), round(y1, 1)),
                         (1.6, 1.8, 12.4, 16.4))

    def test_a_disarm_that_is_not_a_release_means_the_device_died(self):
        from flow.session import Event
        p = pill(State.LISTENING)
        p.session.events.return_value = [Event("disarm", "device lost")]
        p._pump_events()
        self.assertTrue(p._mic_gone)
        self.assertFalse(p.armed)

    def test_a_release_disarm_is_ordinary(self):
        from flow.session import Event
        p = pill(State.IDLE)
        p.session.events.return_value = [Event("disarm", "push-to-talk")]
        p._pump_events()
        self.assertFalse(p._mic_gone)

    def test_the_pump_lets_a_dead_hold_become_nothing_not_a_tap(self):
        p = pill(armed=False)
        p.session.talk_start.side_effect = OSError("gone")
        with mock.patch.object(uc.time, "perf_counter", return_value=100.0):
            p._on_press()
        with mock.patch.object(
                uc.time, "perf_counter",
                return_value=100.0 + uc.PILL_HOLD_SEC + 0.01):
            p._pump_press()
        self.assertFalse(p.armed)
        self.assertIsNone(p._press_at)  # over: no tap, no cycle, no ring claim


class TestHeldNothingSaid(unittest.TestCase):
    """States.dc.html, third case: straight back to grey. No panel, no toast."""

    def test_a_silent_hold_in_a_panel_mode_closes_the_band_it_raised(self):
        p = panel_pill(State.LISTENING, mode=CONVERSE)
        p._talk_start()
        self.assertTrue(p._panel_open)
        p.session.talk_end.return_value = False  # nothing was said
        p._talk_end(send=True)
        self.assertFalse(p._panel_open)
        self.assertFalse(p._ask_pending)

    def test_a_silent_hold_leaves_an_exchange_on_screen(self):
        # The band has something to show — silence beside it changes nothing.
        p = panel_pill(State.LISTENING, mode=CONVERSE)
        p._panel_open = True
        p._panel_result = "the answer from before"
        p.session.talk_end.return_value = False
        p._talk_end(send=True)
        self.assertTrue(p._panel_open)

    def test_a_silent_hold_in_type_was_already_nothing(self):
        p = pill(State.IDLE, armed=False)
        p.session.talk_end.return_value = False
        p._talk_end(send=True)
        self.assertFalse(p._send_pending)
        self.assertFalse(p._panel_open)
        self.assertEqual(p._flash, 0)


class TestRefineFailed(unittest.TestCase):
    """States.dc.html, fourth case: the panel holds the raw dictation, the
    CLI's own last line is the message, and Send still works."""

    def failed(self):
        from flow.session import Event
        p = panel_pill(State.REFINING, mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_heard = "make the pill not show any controls"
        p.session.events.return_value = [
            Event("error", "refine failed (timed out) — draft unchanged")]
        p._pump_events()
        return p

    def test_the_clis_last_line_is_the_result_block(self):
        p = self.failed()
        self.assertTrue(p._panel_failed)
        self.assertEqual(p._panel_result,
                         "refine failed (timed out) — draft unchanged")
        self.assertEqual(p._flash, uc.FLASH_FRAMES)

    def test_send_still_works_and_sends_the_raw_text(self):
        sent = []
        p = self.failed()
        p.on_send = lambda text, target=None: sent.append(text) or ""
        p._panel_send()
        # Unrefined text beats no text.
        self.assertEqual(sent, ["make the pill not show any controls"])
        self.assertFalse(p._panel_open)

    def test_the_failure_draws_without_the_gold_tag(self):
        # The suppression is the layout's now (`result_tag_y` is None on a
        # failure), so the block starts where the tag would have been rather
        # than leaving a gap that claims a refinement that did not happen.
        p = self.failed()
        layout = p._panel_layout()
        self.assertIsNone(layout.result_tag_y)
        p._draw()
        texts = [t[1] for t in p.canvas.texts]
        self.assertNotIn("refined as a prompt", texts)
        # Nor the line that says work is under way: the call has ended.
        self.assertEqual([t for t in texts if t.startswith("shaping that")], [])
        self.assertIn("refine failed (timed out) — draft unchanged", texts)

    def test_copy_on_a_failure_copies_the_raw_text_too(self):
        p = self.failed()
        with mock.patch.object(uc, "_copy_to_clipboard",
                               return_value="") as copy:
            p._copy_result()
        copy.assert_called_once_with(p, "make the pill not show any controls")

    def test_a_later_reply_clears_the_failure(self):
        from flow.session import Event
        p = self.failed()
        p.session.events.return_value = [Event("reply", "the shaped prompt")]
        p._pump_events()
        self.assertFalse(p._panel_failed)
        self.assertEqual(p._panel_result, "the shaped prompt")

    def test_an_error_that_is_not_the_clis_leaves_the_panel_alone(self):
        from flow.session import Event
        p = panel_pill(State.IDLE, mode=REFINE)
        p._panel_open = True
        p._panel_result = "the shaped prompt"
        p.session.events.return_value = [Event("error", "model failed to load: x")]
        p._pump_events()
        self.assertFalse(p._panel_failed)
        self.assertEqual(p._panel_result, "the shaped prompt")


class TestTheWorkspaceIsGone(unittest.TestCase):
    """States.dc.html, fifth case: needs-you orange once, then no workspace."""

    def test_a_stored_path_that_is_gone_arms_the_needs_you_notice(self):
        p = pill()
        p.session.profile.workspace = "~/work/definitely-not-here-7e3f9a"
        p._check_workspace_gone()
        self.assertEqual(p._recover, uc.RECOVER_FRAMES)

    def test_a_path_that_exists_is_not_a_notice(self):
        p = pill()
        p.session.profile.workspace = "."
        p._check_workspace_gone()
        self.assertEqual(p._recover, 0)

    def test_the_needs_you_ring_shows_once_and_counts_down(self):
        p = pill(State.IDLE, armed=False, _recover=2)
        self.assertEqual(p._ring_colour(), "#F68C36")
        p._frame()
        self.assertEqual(p._recover, 1)
        p._frame()
        self.assertEqual(p._recover, 0)
        self.assertEqual(p._ring_colour(), "")  # then grey, as if nothing was

    def test_a_hold_ends_the_notice_early(self):
        p = pill(State.IDLE, armed=False, _recover=200)
        p._talk_start()
        self.assertEqual(p._recover, 0)


class TestLiteCopiesAndSaysSo(unittest.TestCase):
    """States.dc.html, last case: the clipboard, plus `copied — press Ctrl+V`
    above the pill. Not an error state."""

    def test_a_send_with_no_handler_copies_and_shows_the_line(self):
        s = session(state=State.DRAFT)
        s.send.return_value = "the words"
        p = panel_pill(x=100, y=400)
        p.session = s
        p.on_send = None
        with mock.patch.object(uc, "_copy_to_clipboard",
                               return_value="") as copy:
            p._send()
        copy.assert_called_once_with(p, "the words")
        self.assertEqual(p._flash, 0)  # not an error state
        self.assertEqual(p._notice, uc.COPIED_FRAMES)
        # The window grew a strip and gap above the capsule — which did not move —
        # and out to fit the sentence, because a strip that kept the capsule's
        # 120 px simply cut its own message in half.
        geom = p.geometry.call_args.args[0]
        size, x, y = geom.split("+")
        w, h = (int(v) for v in size.split("x"))
        self.assertEqual((h, int(x) + p.dev(p._row_x()), y),
                         (uc.PILL_H + uc.NOTICE_H + uc.CARD_GAP, 100,
                          str(400 - uc.NOTICE_H - uc.CARD_GAP)))
        self.assertGreaterEqual(w, uc.PILL_W)
        self.assertEqual(w, p._notice_w)

    def test_a_send_with_a_handler_pastes_instead(self):
        sent = []
        p = panel_pill(on_send=lambda text, target=None: sent.append(text) or "")
        p.session.send.return_value = "the words"
        with mock.patch.object(uc, "_copy_to_clipboard") as copy:
            p._send()
        copy.assert_not_called()
        self.assertEqual(sent, ["the words"])
        self.assertEqual(p._notice, 0)

    def test_the_panel_send_follows_the_same_path(self):
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_result = "the shaped prompt"
        p.on_send = None
        with mock.patch.object(uc, "_copy_to_clipboard",
                               return_value="") as copy:
            p._panel_send()
        copy.assert_called_once_with(p, "the shaped prompt")
        self.assertEqual(p._notice, uc.COPIED_FRAMES)
        self.assertFalse(p._panel_open)

    def test_the_notice_draws_the_line_and_counts_down_to_the_primary_width(self):
        p = panel_pill(x=100, y=400, _notice=2, _shell_h=uc.PILL_H + uc.NOTICE_H)
        p._draw()
        lines = [t for t in p.canvas.texts if t[1] == uc.COPIED_TEXT]
        self.assertEqual(len(lines), 1)
        # Quiet, and never an error colour. `NOTICE_TEXT` rather than `DIM`
        # since 2026-11-22: the strip carries failures now, and has to be read.
        self.assertEqual(lines[0][2], uc.NOTICE_TEXT)
        self.assertNotEqual(lines[0][2], uc.ERROR)
        p._frame()
        self.assertEqual(p._notice, 1)
        p._frame()
        self.assertEqual(p._notice, 0)
        p.geometry.assert_called_with("192x34+100+400")



def pin_items(p) -> list:
    """Every item drawn inside the primary Dictate capsule's pin box."""
    x1, y1 = 26, 9
    x2, y2 = x1 + 16, y1 + 16

    def inside(coords) -> bool:
        pts = coords[0] if len(coords) == 1 else coords
        xs, ys = list(pts)[0::2], list(pts)[1::2]
        return (xs and min(xs) >= x1 - 1 and max(xs) <= x2 + 1
                and min(ys) >= y1 - 1 and max(ys) <= y2 + 1)

    out = [("arc", outline, bool(fill))
           for a, fill, outline, _style, _w, *_r in p.canvas.arcs if inside(a)]
    out += [("line", fill, False) for a, fill, _w in p.canvas.lines if inside(a)]
    out += [("poly", outline or fill, bool(fill))
            for coords, fill, outline in p.canvas.polys if inside(coords)]
    return out


class Desk:
    """The foreground as the pin sees it: which window is in front, and what
    `bring_forward` did to it. `refuse` is a Windows that will not switch."""

    def __init__(self, front: int, refuse: bool = False) -> None:
        self.front = front
        self.refuse = refuse
        self.forward: list[int] = []

    def bring_forward(self, hwnd, *_a) -> bool:
        self.forward.append(hwnd)
        if self.refuse:
            return False
        self.front = hwnd
        return True

    def classify(self, hwnd):
        # What `inject.classify` would name it, and never the taskbar. Faked
        # rather than asked: a Mac has no `flow.inject` to ask (CI on #15).
        return mock.Mock(process={NOTEPAD: "Notepad.exe", BROWSER: "msedge.exe"}.get(hwnd, ""),
                         is_shell=False)

    def patches(self, alive=True):
        return (mock.patch.object(uc, "foreground_hwnd", side_effect=lambda: self.front),
                mock.patch.object(uc, "classify", side_effect=self.classify),
                mock.patch.object(uc, "bring_forward", side_effect=self.bring_forward),
                mock.patch.object(uc, "window_alive", return_value=alive),
                mock.patch.object(uc, "window_pid", return_value=7),
                mock.patch.object(uc, "owned_by_flow", return_value=False),
                # Replacing time.sleep globally makes other threads spin and
                # append calls to the same list while assertions traverse it.
                mock.patch.object(uc, "time", wraps=time, sleep=mock.Mock()))


NOTEPAD, BROWSER = 0x42, 0x99
TASKBAR, MAIL = 0x10, 0x77


@unittest.skipUnless(sys.platform == "win32", "flow.hotkey is RegisterHotKey: Win32 at import")
class TestOnePressIsTheGesture(unittest.TestCase):
    """The shipped gesture, asserted where it is decided rather than only in `hold.py`.

    `Hold` has answered with `LATCH` for a single tap since it was written. What changed
    is that the chord now asks for it: `on_latch` instead of `on_double_tap`, and
    `LATCH` mapped to the toggle. These tests exist because that mapping lives in
    `hotkey.py` and nothing in `hold.py`'s own suite could see it — a machine built with
    the other callback produces every effect `Hold` defines and none of them arrive.
    """

    def test_latch_is_what_flips_hands_free(self):
        from flow.hold import LATCH
        from flow.hotkey import Chord

        self.assertEqual(Chord._EFFECTS[LATCH], "toggle_action")

    def test_and_the_chord_registers_the_single_tap_callback(self):
        from flow.hold import Hold
        from flow.hotkey import Chord

        # By construction rather than by reading the source: `Chord` builds its own
        # `Hold`, and the callback it passes is the switch `Hold` reads.
        built = Chord.__new__(Chord)
        built.mods = frozenset({"ctrl", "win"})
        built.gesture = "hold"
        built._hold = Hold(built.mods, gesture=built.gesture,
                           on_latch=lambda: None)
        built._sync()

        self.assertIsNotNone(built._hold.on_latch)

    def test_a_long_press_is_still_a_sentence_and_not_a_tap(self):
        # The half that makes a single press safe rather than a trap. The two gestures
        # are told apart by duration, so the boundary has to hold.
        from flow.hold import Hold, MOD_DOWN, MOD_UP, START, STOP

        latched = []
        m = Hold(mods=frozenset({"ctrl", "win"}), on_latch=lambda: latched.append(1))
        for event, name, at in ((MOD_DOWN, "ctrl", 0.0), (MOD_DOWN, "win", 0.0),
                                (MOD_UP, "win", 2.0), (MOD_UP, "ctrl", 2.0)):
            m.feed(event, name, at)

        self.assertEqual(latched, [])
        self.assertFalse(m.armed)

    def test_a_short_press_latches(self):
        from flow.hold import Hold, MOD_DOWN, MOD_UP

        latched = []
        m = Hold(mods=frozenset({"ctrl", "win"}), on_latch=lambda: latched.append(1))
        for event, name, at in ((MOD_DOWN, "ctrl", 0.0), (MOD_DOWN, "win", 0.0),
                                (MOD_UP, "win", 0.1), (MOD_UP, "ctrl", 0.1)):
            m.feed(event, name, at)

        self.assertEqual(latched, [1])

    def test_and_nothing_anywhere_still_calls_it_a_double_tap(self):
        # The words a person reads. Four files said "double-tap" and every one of them
        # would have taught a gesture the product no longer has — which is worse than a
        # stale number, because a wrong instruction is acted on.
        root = Path(__file__).resolve().parent.parent
        for name in ("flow/__main__.py", "flow/help.py"):
            with self.subTest(name=name):
                body = (root / name).read_text(encoding="utf-8")
                live = [ln for ln in body.splitlines()
                        if "double-tap" in ln and not ln.lstrip().startswith("#")]
                self.assertEqual(live, [], f"{name} still tells the user to double-tap")

    def test_and_the_help_row_describes_duration_not_count(self):
        from flow.help import _ACTIONS

        row = _ACTIONS["talk"]
        self.assertIn("tap", row)
        self.assertNotIn("double", row)
        # The first half is the one that stops people hunting for a second shortcut to
        # find, so a rewrite of the tap half must not take it with it. This caught exactly
        # that: a first pass shortened the row to "tap to start hands-free, hold to talk"
        # and dropped the sentence entirely.
        self.assertIn("release to send", row)


class TestTheHandEditorLivesOnTheCompactPanel(unittest.TestCase):
    """one-surface.md step 3: the hand editor, ported off the shipped surface.

    The port is small because the logic was never the hard part — `Session.begin_edit` /
    `commit_edit` / `cancel_edit` already do the work and the P4 learning. What is new is
    a box on a panel that had none, so these tests are about *where the chip is* and
    *which modes get one*, which is where a port like this actually goes wrong.
    """

    def test_refine_offers_it_and_ask_does_not(self):
        # Ask's panel holds a conversation, not one prompt. An editor over it would be a
        # way to correct somebody else's turn, which is not what the mode is for.
        refine = panel_pill(mode=REFINE)
        refine._panel_open = True
        refine._panel_mode = REFINE
        ask = panel_pill(mode=CONVERSE)
        ask._panel_open = True
        ask._panel_mode = CONVERSE

        self.assertTrue(refine._can_edit())
        self.assertFalse(ask._can_edit())

    def test_and_it_follows_the_panel_not_the_live_mode(self):
        # `_spec` is keyed on `_panel_mode` because a mode switch closes the band and an
        # answer arriving after one still draws as the Ask it is. An Edit chip that asked
        # `session.mode` instead would appear on a panel that is really a conversation.
        p = panel_pill(mode=CONVERSE)
        p._panel_open = True
        p._panel_mode = REFINE
        p.session.mode = CONVERSE

        self.assertTrue(p._can_edit())

    def test_the_chip_sits_between_copy_and_send(self):
        # Copy . Edit . Send, left to right: read the result, change it, commit it. Send
        # stays alone at the right edge where the irreversible one has always been.
        copy, send = uc._chip_rects(160)
        edit = uc._edit_rect(160)

        self.assertGreater(edit[0], copy[2], "Edit must be right of Copy")
        self.assertLess(edit[2], send[0], "Edit must be left of Send")
        self.assertEqual((edit[1], edit[3]), (160, 186), "and on the same row as them")

    def test_the_footer_is_three_chips_and_they_do_not_overlap(self):
        copy, send = uc._chip_rects(160)
        edit = uc._edit_rect(160)
        rects = [copy, edit, send]

        for a, b in zip(rects, rects[1:]):
            self.assertLessEqual(a[2], b[0], "chips overlap")
        for x1, _y1, x2, _y2 in rects:
            self.assertGreater(x2, x1)

    def test_a_press_on_it_opens_the_editor(self):
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_result = "the refined prompt"
        edit = p._panel_layout().edit

        with mock.patch.object(p, "_open_editor") as open_editor:
            p._panel_click(mock.Mock(x=edit[0] + 4, y=edit[1] + 4))

        open_editor.assert_called_once_with()

    def test_and_ask_has_nothing_to_press(self):
        # The rect exists on Ask's layout — the footer travels with the band, so its
        # geometry is known before the mode is asked. What must not happen is a press
        # there doing something, so the click path is asserted rather than the rect.
        p = panel_pill(mode=CONVERSE)
        p._panel_open = True
        p._panel_result = "the answer"
        edit = p._panel_layout().edit

        with mock.patch.object(p, "_open_editor") as open_editor, \
                mock.patch.object(p, "_copy_result") as copy_result:
            p._panel_click(mock.Mock(x=edit[0] + 4, y=edit[1] + 4))

        open_editor.assert_not_called()
        copy_result.assert_not_called()

    def opened(self, k=1.0, draft="the refined prompt", result="", y=400):
        """`_open_editor`'s own body, run, with only the windows it builds replaced.

        The two press tests above mock `_open_editor` out, and until this ran the body
        nothing did — so nothing saw it raise on its first widget, *after* `begin_edit`
        had put the session in `editing`: the chip left a deaf microphone and no box.
        The widgets are fakes because a Toplevel needs a desktop. `bring_forward` and
        `toplevel_hwnd` are autospecced rather than bare Mocks, so a call with the
        wrong arguments fails here the way it does against the real ones.
        """
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p.k = k
        p._panel_result = result
        p._shell_xy = (100, y)
        p.session.begin_edit.side_effect = lambda *, initial=draft: initial
        with mock.patch.multiple(uc.tk, Toplevel=mock.DEFAULT, Text=mock.DEFAULT,
                                 Frame=mock.DEFAULT, Label=mock.DEFAULT,
                                 Button=mock.DEFAULT) as tk, \
                mock.patch.object(uc, "toplevel_hwnd", autospec=True,
                                  return_value=0x5150) as hwnd, \
                mock.patch.object(uc, "bring_forward", autospec=True,
                                  return_value=True) as forward:
            p._open_editor()
        return p, tk, hwnd, forward

    def test_a_press_puts_the_box_on_screen_with_the_text_in_it(self):
        p, tk, _hwnd, _forward = self.opened()

        p.session.begin_edit.assert_called_once_with()
        self.assertIs(p._editor_win, tk["Toplevel"].return_value)
        self.assertIs(p._editor, tk["Text"].return_value)
        p._editor.insert.assert_called_once_with("1.0", "the refined prompt")
        p.session.cancel_edit.assert_not_called()

    def test_mac_editor_uses_the_visible_result_and_avoids_the_expanded_panel(self):
        with mock.patch.object(uc.sys, "platform", "darwin"):
            p, tk, *_ = self.opened(draft="", result="Visible prompt", y=20)
        p.session.begin_edit.assert_called_once_with(initial="Visible prompt")
        p._editor.insert.assert_called_once_with("1.0", "Visible prompt")
        geometry = p._editor_win.geometry.call_args.args[0]
        x = int(geometry.split("+")[1])
        self.assertGreaterEqual(x, p._shell_xy[0] + p.dev(p._shell_w))
        for button in tk["Button"].call_args_list:
            self.assertNotIn("fg", button.kwargs)

    def test_mac_editor_has_explicit_usable_geometry_and_focus(self):
        with mock.patch.object(uc.sys, "platform", "darwin"):
            p, tk, _hwnd, _forward = self.opened()
        shell = tk["Toplevel"].return_value
        shell.geometry.assert_called_once()
        geometry = shell.geometry.call_args.args[0]
        w, h = map(int, geometry.split("+")[0].split("x"))
        self.assertGreaterEqual(w, 480)
        self.assertGreaterEqual(h, 232)
        shell.deiconify.assert_called_once()
        p._editor.focus_force.assert_called_once()

    def test_done_changes_what_copy_and_send_use_including_a_cleared_result(self):
        for text in ("Corrected prompt", ""):
            with self.subTest(text=text):
                p, *_ = self.opened()
                p._panel_result = "before"
                p._panel_heard = "source"
                p._editor.get.return_value = text
                p._close_editor(commit=True)
                self.assertEqual(p._panel_text(), text)

    def test_and_the_box_is_the_window_brought_forward(self):
        # The editor's own toplevel, which is the one that has to take the keyboard —
        # and asked for after `update_idletasks`, because Tk creates that toplevel
        # lazily and `toplevel_hwnd` answers 0 until it exists (ui.toplevel_hwnd).
        p, tk, hwnd, forward = self.opened()
        shell = tk["Toplevel"].return_value

        shell.update_idletasks.assert_called_with()
        hwnd.assert_called_once_with(shell)
        forward.assert_called_once_with(0x5150)

    def test_its_pixels_scale_and_its_character_cells_do_not(self):
        # Padding and the ring are pixels, so they are device pixels on a scaled display,
        # the way every other length in this module is. `width` and `height` on a
        # tk.Text are counted in characters and lines *of its own font*, and the font is
        # what carries the scale (`scaled_font`): multiplied as well, the box would grow
        # by the square of the factor — the reason `paint.scale_font` leaves a point
        # size alone.
        p, tk, _hwnd, _forward = self.opened(k=2.0)
        box = tk["Text"].call_args.kwargs

        self.assertEqual((box["highlightthickness"], box["padx"], box["pady"]),
                         (2, 16, 16))
        self.assertEqual((box["width"], box["height"]), (44, 9))
        row = tk["Frame"].return_value.pack.call_args.kwargs
        self.assertEqual((row["padx"], row["pady"]), (16, (0, 16)))

    def test_every_way_out_of_the_box_reaches_the_session(self):
        # Cancel and Escape discard, Done and Ctrl+Enter keep. Each is a lambda bound in
        # the body above, so only a test that runs the body can press them.
        for way, commit in (("Cancel", False), ("Done", True),
                            ("<Escape>", False), ("<Control-Return>", True)):
            with self.subTest(way=way):
                p, tk, _hwnd, _forward = self.opened()
                p._editor.get.return_value = "the corrected prompt"
                if way.startswith("<"):
                    press = dict(c.args for c in p._editor.bind.call_args_list)[way]
                    press(mock.Mock())
                else:
                    buttons = {c.kwargs["text"]: c.kwargs["command"]
                               for c in tk["Button"].call_args_list}
                    buttons[way]()

                if commit:
                    p.session.commit_edit.assert_called_once_with("the corrected prompt")
                    p.session.cancel_edit.assert_not_called()
                else:
                    p.session.cancel_edit.assert_called_once_with()
                    p.session.commit_edit.assert_not_called()

    def test_it_is_its_own_window_rather_than_a_widget_on_the_composited_one(self):
        # The forced part. This window is layered and GDI+-composited: it shows the
        # bitmap Windows was handed, so a tk.Text inside it would not be on screen at
        # all. Asserted on the source rather than by running a window, because the reason
        # is architectural and a test that built a Toplevel would test only tkinter.
        source = (Path(__file__).resolve().parent.parent / "flow" / "ui_compact.py"
                  ).read_text(encoding="utf-8")

        self.assertIn("self._editor_win = tk.Toplevel(self)", source)
        self.assertIn("self._editor = tk.Text(", source)

    def test_commit_and_cancel_both_reach_the_session_seam(self):
        # Whichever way the box closes, the session has to be told — a discarded edit
        # that never calls `cancel_edit` leaves `editing` True, and the next hold is then
        # routed as a follow-up to a draft nobody is looking at.
        for commit in (True, False):
            with self.subTest(commit=commit):
                p = panel_pill(mode=REFINE)
                p._editor = mock.Mock()
                p._editor.get.return_value = "the corrected text"
                p._editor_win = mock.Mock()

                p._close_editor(commit=commit)

                if commit:
                    p.session.commit_edit.assert_called_once_with("the corrected text")
                    p.session.cancel_edit.assert_not_called()
                else:
                    p.session.cancel_edit.assert_called_once_with()
                    p.session.commit_edit.assert_not_called()

    def test_the_window_goes_before_the_session_is_told(self):
        # `commit_edit` emits a note, which repaints the panel. Doing that with the box
        # still up means a repaint under a window that is about to vanish — harmless
        # visually, and the reason this asserts on *order* rather than on both happening.
        p = panel_pill(mode=REFINE)
        order = []
        p._editor = mock.Mock()
        p._editor.get.return_value = "x"
        p._editor_win = mock.Mock()
        p._editor_win.destroy.side_effect = lambda: order.append("destroy")
        p.session.commit_edit.side_effect = lambda _t: order.append("commit")

        p._close_editor(commit=True)

        self.assertEqual(order, ["destroy", "commit"])

    def test_a_close_with_no_box_open_is_not_a_crash(self):
        # The key binding outlives the window it was bound to — a panel redraw, a mode
        # switch, a surface swap. A `_close_editor` reaching for attributes that were
        # never set raises out of a lambda inside a Tk callback, where the traceback
        # goes nowhere visible.
        p = panel_pill(mode=REFINE)
        p._editor = p._editor_win = None

        p._close_editor(commit=False)

        p.session.cancel_edit.assert_called_once_with()

    def test_the_chips_it_landed_beside_still_work(self):
        # The retirement condition, stated as a test. A port that broke the chips it was
        # inserted between would pass every test above in this class.
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_result = "the refined prompt"
        send = p._panel_layout().send

        with mock.patch.object(p, "_panel_send") as do_send:
            p._panel_click(mock.Mock(x=send[0] + 4, y=send[1] + 4))
        do_send.assert_called_once_with()

        copy = p._panel_layout().copy
        with mock.patch.object(p, "_copy_result") as do_copy:
            p._panel_click(mock.Mock(x=copy[0] + 4, y=copy[1] + 4))
        do_copy.assert_called_once_with()
    """The pin at the capsule's right end (2026-09-24): tap it and every paste
    goes to the window you were in, wherever you are, with the foreground
    handed back after — so notes can go into Notepad while you read a site."""

    def run_with(self, desk, alive=True):
        stack = contextlib.ExitStack()
        for patch in desk.patches(alive):
            stack.enter_context(patch)
        self.addCleanup(stack.close)

    def tap(self, p, x, y=uc.PILL_H // 2):
        p._on_press(mock.Mock(x_root=x, y_root=y, x=x, y=y))
        p._on_release()

    def pinned_pill(self, **attrs):
        p = pill(**attrs)
        p._say = mock.Mock()
        p.paste_target = NOTEPAD
        p.session.target_app = "Notepad.exe"
        p._hover_part = DICTATE
        return p

    # -- the drawing ---------------------------------------------------------

    @staticmethod
    def kinds(items) -> list:
        return sorted(kind for kind, _c, _f in items)

    def test_unpinned_the_pin_is_grey_and_slashed(self):
        # Samar's pair (2026-09-24): a solid pushpin, and the same pin slashed
        # for "not pinned" — cut into two pieces around its slash.
        p = pill(_hover_part=DICTATE)
        p._draw()
        items = pin_items(p)
        self.assertEqual({colour for _k, colour, _f in items}, {uc.MUTED})
        self.assertEqual(self.kinds(items), ["line", "line", "poly", "poly"])

    def test_pinned_it_is_whole_and_wears_the_mics_tint(self):
        for mode, tint in ((DICTATE, uc.TEXT), (REFINE, uc.REFINE_GOLD),
                           (CONVERSE, uc.CARD_ACCENT)):
            with self.subTest(mode=mode):
                p = pill(mode=mode, pinned=NOTEPAD)
                p._draw()
                items = pin_items(p)
                self.assertEqual({c for _k, c, _f in items}, {tint})
                # One solid body and its needle: no slash, and filled.
                self.assertEqual(self.kinds(items), ["line", "poly"])
                self.assertTrue(any(filled for _k, _c, filled in items))

    def test_the_primary_pin_mark_stays_inside_the_dictate_capsule(self):
        p = pill(_hover_part=DICTATE)
        rect = p._primary_mark_rect()
        self.assertEqual(rect, (24, 0, 44, 34))
        self.assertGreaterEqual(28 - 5 - uc.glyphs.MIC_UNIT_W, 4)
        self.assertLessEqual(rect[2], uc.SPLIT_RECTS[0][1][2])

    def test_lite_draws_no_pin_and_its_mark_area_is_still_dictate(self):
        p = pill(lite=True, _hover_part=DICTATE)
        p._draw()
        self.assertEqual(pin_items(p), [])
        event = mock.Mock(x=34, y=17)
        self.assertEqual(p._split_hit(event), DICTATE)

    # -- the strip ------------------------------------------------------------

    def test_pinned_the_line_stays_under_the_pill(self):
        # Asked for 2026-09-24: the strip's three seconds were too short for
        # "where are my words going", which the pill cannot say by colour.
        self.run_with(Desk(BROWSER))
        p = panel_pill(mode=DICTATE, pinned=NOTEPAD, pinned_name="Notepad",
                       _notice=1, _notice_text="pinned to Notepad - words go there "
                                               "wherever you are")
        for _ in range(uc.COPIED_FRAMES * 2):
            p._frame()
        self.assertTrue(p._notice)
        self.assertEqual(p._notice_text,
                         "pinned to Notepad - words go there wherever you are")

    def test_and_comes_back_after_any_other_line_has_had_its_turn(self):
        self.run_with(Desk(BROWSER))
        p = panel_pill(mode=DICTATE, pinned=NOTEPAD, pinned_name="Notepad")
        p._say("not pasted: the target window changed before Send")
        for _ in range(uc.COPIED_FRAMES):
            p._frame()
        self.assertEqual(p._notice_text,
                         "pinned to Notepad - words go there wherever you are")

    def test_unpinned_the_strip_goes_as_it_always_did(self):
        self.run_with(Desk(BROWSER))
        p = panel_pill(mode=DICTATE, pinned=NOTEPAD, pinned_name="Notepad")
        p._unpin("unpinned - words go where you are again")
        for _ in range(uc.COPIED_FRAMES):
            p._frame()
        self.assertEqual(p._notice, 0)
        self.assertEqual((p._shell_w, p._shell_h), (uc.PILL_W, uc.PILL_H))

    def test_pinning_repaints_the_pill(self):
        # A frame redraws only when `_draw_key` moves, so the pin's colour has to
        # be in it: photographed without it, a pinned Type pill stayed grey.
        p = pill()
        before = p._draw_key()
        p.pinned = NOTEPAD
        self.assertNotEqual(p._draw_key(), before)

    # -- the tap -------------------------------------------------------------

    def test_a_tap_on_the_pin_pins_the_window_you_were_in(self):
        self.run_with(Desk(NOTEPAD))
        p = self.pinned_pill()
        self.tap(p, 34)
        self.assertEqual((p.pinned, p.pinned_pid, p.pinned_name), (NOTEPAD, 7, "Notepad"))
        self.assertEqual(p._last_front, NOTEPAD)  # not a window from an older pin
        p.session.toggle_mode.assert_not_called()
        p._say.assert_called_once_with(
            "pinned to Notepad - words go there wherever you are")

    def test_a_second_tap_lets_it_go(self):
        self.run_with(Desk(NOTEPAD))
        p = self.pinned_pill()
        self.tap(p, 34)
        self.tap(p, 34)
        self.assertEqual((p.pinned, p.pinned_pid, p.pinned_name), (0, 0, ""))
        p._say.assert_called_with("unpinned - words go where you are again")

    def test_a_tap_on_the_dictate_glyph_starts_dictation_not_the_pin(self):
        self.run_with(Desk(NOTEPAD))
        p = self.pinned_pill()
        self.tap(p, 10)
        p.session.start.assert_called_once_with()
        p.session.toggle_mode.assert_not_called()
        self.assertEqual(p.pinned, 0)

    def test_with_no_window_yet_it_says_what_to_do(self):
        self.run_with(Desk(0), alive=False)
        p = self.pinned_pill()
        p.paste_target = None
        self.tap(p, 34)
        self.assertEqual(p.pinned, 0)
        p._say.assert_called_once_with("click the window to pin first, then the pin")

    def test_the_pin_is_hit_tested_in_design_pixels(self):
        # At 200 % the pointer reports twice the design coordinates.
        self.run_with(Desk(NOTEPAD))
        p = self.pinned_pill(k=2.0)
        self.tap(p, 2 * 34)
        self.assertEqual(p.pinned, NOTEPAD)

    # -- where the words go --------------------------------------------------

    def test_while_pinned_the_target_stays_put_whatever_is_in_front(self):
        self.run_with(Desk(BROWSER))
        p = self.pinned_pill(pinned=NOTEPAD, pinned_name="Notepad")
        p._track_target()
        self.assertEqual(p.paste_target, NOTEPAD)
        self.assertEqual(p.session.target_app, "Notepad.exe")

    def test_a_pinned_window_that_closed_lets_the_pin_go(self):
        self.run_with(Desk(BROWSER), alive=False)
        p = self.pinned_pill(pinned=NOTEPAD, pinned_name="Notepad")
        with mock.patch.object(uc, "classify",
                               return_value=mock.Mock(process="msedge.exe", is_shell=False)):
            p._track_target()
        self.assertEqual(p.pinned, 0)
        self.assertEqual(p.paste_target, BROWSER)  # back to following you
        p._say.assert_called_once_with("unpinned - Notepad closed")

    def test_a_pinned_paste_goes_there_and_hands_the_foreground_back(self):
        desk = Desk(BROWSER)
        self.run_with(desk)
        seen = []
        p = self.pinned_pill(pinned=NOTEPAD, pinned_name="Notepad",
                             on_send=lambda text, target=None, **kw:
                             seen.append((text, target, desk.front)) or "")
        self.assertEqual(p._hand("feedback on the pricing page", NOTEPAD), "")
        # Pasted while Notepad was in front, which is what `inject.paste` asks.
        self.assertEqual(seen, [("feedback on the pricing page", NOTEPAD, NOTEPAD)])
        self.assertEqual(desk.forward, [NOTEPAD, BROWSER])
        self.assertEqual(desk.front, BROWSER)

    def test_and_waits_for_the_keys_to_land_before_it_leaves(self):
        desk = Desk(BROWSER)
        self.run_with(desk)
        scheduled = []
        p = self.pinned_pill(pinned=NOTEPAD, pinned_name="Notepad",
                             on_send=lambda *_a, **_k: "")
        p.after = lambda delay, fn: scheduled.append((delay, fn))
        p._hand("words", NOTEPAD)
        self.assertIsNot(uc.time, time)
        uc.time.sleep.assert_not_called()
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0][0], round(uc.PIN_SETTLE_SEC * 1000))
        # Not handed back until the settle callback fires.
        self.assertEqual(desk.front, NOTEPAD)
        scheduled[0][1]()
        self.assertEqual(desk.front, BROWSER)

    def test_when_windows_will_not_switch_nothing_is_pasted(self):
        desk = Desk(BROWSER, refuse=True)
        self.run_with(desk)
        on_send = mock.Mock(return_value="")
        p = self.pinned_pill(pinned=NOTEPAD, pinned_name="Notepad", on_send=on_send)
        problem = p._hand("words", NOTEPAD)
        on_send.assert_not_called()
        self.assertEqual(problem, f"not pasted: {uc._OS} would not switch to Notepad"
                                  " - click it, then Paste last")
        self.assertEqual(
            p._hand("", NOTEPAD, remove="old"),
            f"not changed: {uc._OS} would not switch to Notepad")

    def test_already_in_the_pinned_window_it_is_an_ordinary_paste(self):
        desk = Desk(NOTEPAD)
        self.run_with(desk)
        on_send = mock.Mock(return_value="")
        p = self.pinned_pill(pinned=NOTEPAD, on_send=on_send)
        p._hand("words", NOTEPAD)
        on_send.assert_called_once_with("words", NOTEPAD)
        self.assertEqual(desk.forward, [])

    def test_unpinned_nothing_about_a_paste_changes(self):
        desk = Desk(BROWSER)
        self.run_with(desk)
        on_send = mock.Mock(return_value="")
        p = self.pinned_pill(on_send=on_send)
        p._hand("words", BROWSER, submit=True)
        on_send.assert_called_once_with("words", BROWSER, submit=True)
        self.assertEqual(desk.forward, [])

    def test_a_pinned_window_gone_since_the_last_frame_gets_nothing(self):
        # Codex on #15: between two frames the window can close and its handle
        # go to another one, so the pid is asked again at the paste itself.
        desk = Desk(BROWSER)
        self.run_with(desk, alive=False)
        on_send = mock.Mock(return_value="")
        p = self.pinned_pill(pinned=NOTEPAD, pinned_pid=7, pinned_name="Notepad",
                             on_send=on_send)
        self.assertEqual(p._hand("words", NOTEPAD),
                         "not pasted: Notepad closed - the pin let it go")
        uc.window_alive.assert_called_once_with(NOTEPAD, 7)
        on_send.assert_not_called()
        self.assertEqual(desk.forward, [])
        self.assertEqual(p.pinned, 0)
        p.pinned, p.pinned_name = NOTEPAD, "Notepad"
        self.assertEqual(p._hand("", NOTEPAD, remove="old"),
                         "not changed: Notepad closed - the pin let it go")

    def test_a_window_you_picked_while_the_keys_landed_stays_in_front(self):
        # Codex on #15: the hand-back waits PIN_SETTLE_SEC via `after`, and a window
        # chosen in that time is newer than the one the paste started from.
        desk = Desk(BROWSER)
        self.run_with(desk)
        scheduled = []
        p = self.pinned_pill(pinned=NOTEPAD, pinned_name="Notepad",
                             on_send=lambda *_a, **_k: "")
        p.after = lambda delay, fn: scheduled.append((delay, fn))
        p._hand("words", NOTEPAD)
        desk.front = MAIL
        self.assertEqual(len(scheduled), 1)
        scheduled[0][1]()
        self.assertEqual(desk.forward, [NOTEPAD])
        self.assertEqual(desk.front, MAIL)

    # -- the tray's Paste last -------------------------------------------------

    def test_while_pinned_the_window_you_are_in_is_kept_apart(self):
        desk = Desk(BROWSER)
        self.run_with(desk)
        p = self.pinned_pill(pinned=NOTEPAD, pinned_name="Notepad")
        p._track_target()
        self.assertEqual((p.paste_target, p._last_front), (NOTEPAD, BROWSER))
        desk.front = TASKBAR  # a tray click holds it
        with mock.patch.object(uc, "classify",
                               return_value=mock.Mock(process="explorer.exe", is_shell=True)):
            p._track_target()
        self.assertEqual(p._last_front, BROWSER)
        desk.front = NOTEPAD
        p._track_target()
        self.assertEqual(p._last_front, NOTEPAD)

    def test_the_trays_paste_last_hands_back_the_window_you_were_reading(self):
        # Codex on #15: the tray's restore gave the foreground to `paste_target`,
        # which pinned is the pinned window, so `_hand` saw nowhere to go back to
        # and left Notepad in front of the site you were reading.
        desk = Desk(BROWSER)
        self.run_with(desk)
        seen = []
        p = self.pinned_pill(pinned=NOTEPAD, pinned_name="Notepad",
                             on_send=lambda text, target=None, **kw:
                             seen.append((text, target, desk.front)) or "")
        p.session.last_handed = "the last words"
        p._track_target()
        desk.front = TASKBAR  # the tray's menu has just had it
        with mock.patch.object(uc, "modifiers_held", return_value=False), \
                mock.patch.object(uc, "_user32") as user32:
            user32.SetForegroundWindow.side_effect = lambda hwnd: setattr(desk, "front", hwnd)
            p._paste_last(restore=True)
            p._pump_paste_last()
            user32.SetForegroundWindow.assert_called_once_with(BROWSER)
            p._pump_paste_last()
        self.assertEqual(seen, [("the last words", NOTEPAD, NOTEPAD)])
        self.assertEqual(desk.forward, [NOTEPAD, BROWSER])
        self.assertEqual(desk.front, BROWSER)

    # -- what a spoken correction can still change ----------------------------

    def watched(self, front, touched):
        self.run_with(Desk(front))
        p = self.pinned_pill(pinned=NOTEPAD, pinned_name="Notepad")
        p.session.paste_run = mock.Mock(window=NOTEPAD)
        p.hotkeys = mock.Mock(hook=mock.Mock(touched=touched))
        p._clicked_off_pill = mock.Mock(return_value=True)
        if touched:
            # A key seen long enough ago to be believed (`TOUCH_GRACE_SEC`).
            p._touched_at = time.perf_counter() - uc.TOUCH_GRACE_SEC
        p._watch_paste_run()
        return p

    def test_typing_and_clicking_elsewhere_leave_a_pinned_paste_changeable(self):
        # Reading a site: the keys and the clicks went to the browser, and
        # Notepad's caret is still right after Flow's words.
        p = self.watched(BROWSER, touched=True)
        p.session.end_paste_run.assert_not_called()

    def test_but_back_in_that_window_the_usual_rules_apply(self):
        p = self.watched(NOTEPAD, touched=True)
        p.session.end_paste_run.assert_called_once_with("you typed after it was pasted")

    def test_the_pins_state_is_on_the_class(self):
        # The RecursionError guard the other drawn attributes have: `_draw`
        # reads `pinned` on a `__new__`-built fixture every frame.
        for name in ("pinned", "pinned_pid", "pinned_name", "_last_front"):
            with self.subTest(name=name):
                self.assertTrue(hasattr(uc.CompactPill, name), name)


class TestTheNotesLoopHasAHomeOnTheStrip(unittest.TestCase):
    """one-surface.md step 4: "keep note" and "wrap up" work, and now say so.

    Both verbs already worked — they are session commands. What was missing is the
    surface acknowledging them: on a strip with no panel behind it, a note filed into a
    file the user cannot see was an act with no feedback at all.
    """

    def kept_line(self, kind, text=""):
        """The strip text a `kept` event produces, or None if the surface ignores it."""
        from flow.session import Event

        p = pill()
        out = []
        p._say = lambda s, frames=0: out.append(s)
        p.session.events.return_value = [Event(kind, text)]
        p._pump_events()
        return out[0] if out else None

    def test_keeping_a_note_says_kept(self):
        self.assertEqual(self.kept_line("kept"), "kept")

    def test_wrapping_to_a_file_says_the_files_name(self):
        # The leaf, not the path. The strip is 400 px and a full path is a sentence
        # nobody can read at a glance; the leaf is what they recognise when they go
        # looking for the file they asked for.
        self.assertEqual(self.kept_line("kept", "notes-2026-10-02.md"),
                         "kept notes-2026-10-02.md")

    def test_and_the_session_sends_the_leaf_rather_than_the_whole_path(self):
        # Asserted on the session, because this is where the truncation happens — a
        # surface that trimmed it would be two surfaces trimming it.
        source = (Path(__file__).resolve().parent.parent / "flow" / "session.py"
                  ).read_text(encoding="utf-8")

        self.assertIn('self._emit("kept", path.name)', source)

    def test_a_shipped_surface_ignores_it_because_it_already_said_more(self):
        # Two notices about one act would sit in that surface's card stack together.
        # Asserted as source because what is pinned here is a decision *not* to draw.
        source = (Path(__file__).resolve().parent.parent / "flow" / "ui.py"
                  ).read_text(encoding="utf-8")

        self.assertIn('elif ev.kind == "kept":', source)

    def test_the_long_note_is_not_strip_material_either(self):
        # Nothing was taken away: the strip is the short form, not the only form. A note
        # carrying a full Windows path is the same sentence-length problem the `kept`
        # event was added to solve, so it stays off the strip.
        self.assertIsNone(self.kept_line("note", "3 notes written to C:\\p\\notes.md"))


class TestSayMoreMeansSayMore(unittest.TestCase):
    """one-surface.md step 5: the foot says "hold the mic to say more".

    It did not. `send()` cleared the draft on the way into a Refine, so the second hold
    refined its own words with no memory of the first — the hint was describing a gesture
    that did not exist. Two halves, and they have to agree: the session has to give the
    CLI the previous result as context, and the surface has to keep that result on screen
    while the next one runs. Either alone is a lie in the other direction.
    """

    def refine_following_up(self, *, result="the refined prompt", failed=False):
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_result = result
        p._panel_failed = failed
        p._hold_fresh = True
        # The session's own answer (`Session.can_say_more`), which is what the surface
        # reads. It read `following_up` until 2026-11-22; that flag also means "follow
        # up" and "bring back my last prompt", and is set here as well to show that it
        # is no longer the one that decides.
        p.session.can_say_more = True
        p.session.following_up = True
        p.session.events.return_value = [Event("partial", "make it shorter")]
        return p

    def test_a_second_hold_appends_to_what_was_already_said(self):
        # The result stays on screen *and* the heard block grows — both halves of the
        # same hold, which is why this uses a real result rather than an empty one.
        p = self.refine_following_up()
        p._panel_heard = "write me a function that"
        p._pump_events()

        self.assertEqual(p._panel_heard, "write me a function that. make it shorter")

    def test_and_the_first_result_stays_on_screen_while_the_next_one_runs(self):
        # Wiping it would leave the user holding the mic to add a sentence to something
        # they can no longer see — the opposite of a continuation.
        p = self.refine_following_up()
        p._pump_events()

        self.assertEqual(p._panel_result, "the refined prompt")

    def test_the_first_hold_of_a_session_is_unchanged_by_all_of_this(self):
        # No result means nothing to extend. The very first Refine of a session must
        # behave exactly as it did before the feature, or this is a regression wearing a
        # feature's clothes.
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_result = ""
        p._hold_fresh = True
        p.session.can_say_more = False
        p.session.events.return_value = [Event("partial", "write me a function")]
        p._pump_events()

        self.assertEqual(p._panel_heard, "write me a function")

    def test_a_result_the_session_will_not_extend_is_not_appended_to(self):
        # The surface and the session ask one question. `following_up` alone - armed by
        # "follow up" or a recalled prompt - is not it: the session would send the new
        # words on their own, so the heard block must not show them joined.
        p = self.refine_following_up()
        p.session.can_say_more = False
        p._panel_heard = "write me a function that"
        p._pump_events()

        self.assertEqual(p._panel_heard, "make it shorter")
        self.assertEqual(p._panel_result, "")

    def test_a_failed_refine_is_not_extended(self):
        # The CLI's last line stands in the same slot a result does, so the slot cannot
        # tell them apart — and there is nothing there worth extending. Send is already
        # falling back to the raw dictation while it stands.
        p = self.refine_following_up(result="refine failed (timed out)", failed=True)
        p._pump_events()

        self.assertEqual(p._panel_result, "")

    def test_ask_still_replies_rather_than_continuing_a_refine(self):
        p = panel_pill(mode=CONVERSE)
        p._panel_open = True
        p._panel_mode = CONVERSE
        p._panel_result = "the answer"
        p._hold_fresh = True
        p.session.following_up = True
        p.session.events.return_value = [Event("partial", "and then?")]
        p._pump_events()

        self.assertEqual(p._panel_result, "", "Ask's next hold is a new turn, not a follow-up")
        self.assertEqual(p._panel_heard, "and then?")

    def test_and_the_session_arms_the_flag_the_surface_reads(self):
        # The two halves are one mechanism. The session owns `following_up` because it
        # is what decides whether `context` reaches the CLI; the surface reads the same
        # flag rather than keeping a copy that could say "extending" while the CLI was
        # asked cold.
        source = (Path(__file__).resolve().parent.parent / "flow" / "session.py"
                  ).read_text(encoding="utf-8")

        self.assertIn('self._emit("reply", revised)', source)
        self.assertIn("self.following_up = True", source)
        # And the flag that means exactly "a result is there to say more about", armed
        # in that same place and nowhere else in the module.
        self.assertEqual(source.count("self._refine_open = True"), 1)



def chosen(p, kind=None, app="", provider="claude"):
    """Make `p`'s Mock session behave like one a mode can be chosen on: `toggle_mode`
    moves `mode` the way the real one does, and Refine has an answer for this window."""
    order = {DICTATE: REFINE, REFINE: CONVERSE, CONVERSE: DICTATE}

    def toggle(to=None):
        p.session.mode = to if to is not None else order[p.session.mode]
        return p.session.mode

    p.session.toggle_mode.side_effect = toggle
    p.session.provider = provider
    p.session.target_app = app
    p.session.kind_here.return_value = kind or kinds.PROMPT
    return p


class TestAChosenModeSaysItsName(unittest.TestCase):
    """decisions.md 2026-11-22. A mode was a hue and nothing else, and Refine now does
    one of four things depending on the window - which no hue says."""

    def test_a_tap_onto_refine_says_what_it_will_write_and_for_where(self):
        p = chosen(pill(mode=DICTATE), kinds.EMAIL, "OUTLOOK.EXE")
        p._on_press()
        p._on_release()
        self.assertEqual(
            p._notice_text,
            "Refine - writes an email for OUTLOOK, then you press Send")
        self.assertGreater(p._notice, 0)

    def test_the_sentence_is_the_sessions_own_answer_for_this_window(self):
        # One function decides the kind for the sentence and for the rewrite.
        p = chosen(pill(mode=DICTATE), kinds.MESSAGE, "slack.exe")
        p._cycle_mode()
        p.session.kind_here.assert_called()
        self.assertIn("writes a chat message for slack", p._notice_text)

    def test_ask_says_who_answers_and_about_what(self):
        p = chosen(pill(mode=REFINE))
        p._cycle_mode()
        self.assertEqual(p._notice_text, "Ask - claude answers, about flow")

    def test_ask_with_no_workspace_does_not_invent_one(self):
        p = chosen(pill(mode=REFINE))
        p.session.workspace = ""
        p._cycle_mode()
        self.assertEqual(p._notice_text, "Ask - claude answers")

    def test_type_says_it_pastes(self):
        p = chosen(pill(mode=CONVERSE))
        p._cycle_mode()
        self.assertEqual(p._notice_text, "Type - pastes what you say")

    def test_lite_says_it_copies(self):
        p = chosen(pill(mode=CONVERSE, lite=True))
        p._cycle_mode()
        self.assertEqual(p._notice_text, "Type - copies what you say")

    def test_the_menus_radios_say_it_too(self):
        p = chosen(pill(mode=DICTATE), kinds.TIDY, "notepad.exe")
        p._pick_mode(REFINE)
        self.assertIn("Refine - writes tidied text for notepad", p._notice_text)

    def test_a_mode_the_keys_change_for_one_hold_says_nothing(self):
        # The Ask keys switch to Ask and back on every use. That is the hand choosing,
        # and a sentence above the pill each time would be the noise the strip was
        # kept quiet to avoid.
        p = chosen(pill(mode=DICTATE))
        p._to_side(ask=True)
        self.assertEqual(p._notice, 0)
        p._to_side(ask=False)
        self.assertEqual(p._notice, 0)

    def test_the_line_survives_a_session_that_cannot_answer(self):
        # A fixture, or a session mid-teardown: every read is checked for its type.
        p = pill(mode=REFINE)
        p.session.kind_here = None
        p.session.target_app = None
        self.assertEqual(p._mode_line(), "Refine - writes a prompt, then you press Send")


class TestNoCliSaysWhyNothingHappened(unittest.TestCase):
    def test_a_tap_with_nothing_to_cycle_to_says_what_is_missing(self):
        # "Grey, not red" had become "no anything", which on a pill is the same as a
        # tap that was not registered.
        p = pill(mode=DICTATE)
        p.session.provider = ""
        p._on_press()
        p._on_release()
        self.assertEqual(p._notice_text, uc.NO_CLI_LINE)
        self.assertGreater(p._notice, 0)

    def test_it_is_still_grey_and_the_mode_still_does_not_move(self):
        p = pill(mode=DICTATE)
        p.session.provider = ""
        p._cycle_mode()
        self.assertEqual(p._flash, 0)
        p.session.toggle_mode.assert_not_called()

    def test_the_line_names_both_modes_and_where_to_go(self):
        for word in ("Writing tools", "Ask", "claude", "codex", "Open Flow"):
            self.assertIn(word, uc.NO_CLI_LINE)


class TestAFailureSaysWhy(unittest.TestCase):
    """An `error` was a red flash and nothing else unless a panel was open, so "model
    failed to load" and a refused paste were both a colour."""

    def errored(self, text, **attrs):
        p = pill(**attrs)
        p.session.events.return_value = [Event("error", text)]
        p._pump_events()
        return p

    def test_an_error_with_no_panel_is_said_under_the_flash(self):
        p = self.errored("model failed to load: out of memory")
        self.assertEqual(p._flash, uc.FLASH_FRAMES)
        self.assertEqual(p._notice_text,
                         "Flow could not finish that. Open Flow for details.")

    def test_it_stays_up_longer_than_an_ordinary_line(self):
        p = self.errored("model failed to load: out of memory")
        self.assertEqual(p._notice, uc.ERROR_FRAMES)
        self.assertGreater(uc.ERROR_FRAMES, uc.COPIED_FRAMES)

    def test_a_cli_failure_with_the_panel_closed_is_said_too(self):
        p = self.errored("ask failed (claude exited 1: Not logged in)")
        self.assertNotIn("Not logged in", p._notice_text)
        self.assertIn("Open Flow for details", p._notice_text)

    def test_a_cli_failure_the_panel_is_holding_is_not_said_twice(self):
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p.session.events.return_value = [
            Event("error", "refine failed (timed out) — draft unchanged")]
        p._pump_events()
        self.assertTrue(p._panel_failed)
        self.assertEqual(p._notice, 0)

    def test_a_paragraph_is_cut_to_a_line_the_strip_can_hold(self):
        p = self.errored("refine failed (" + "the CLI went on at length " * 20 + ")")
        self.assertLessEqual(len(p._notice_text), uc.SAY_MAX)
        self.assertNotIn("the CLI went on at length", p._notice_text)

    def test_a_multi_line_error_is_one_line(self):
        p = self.errored("first line\n  second line")
        self.assertEqual(p._notice_text,
                         "Flow could not finish that. Open Flow for details.")

    def test_a_cli_being_passed_over_is_one_of_the_notes_the_strip_says(self):
        p = pill()
        p.session.events.return_value = [
            Event("note", "skipping codex exited 1: no such model - Flow Home, "
                          "Models has the rest")]
        p._pump_events()
        self.assertEqual(p._notice_text,
                         "An agent did not answer. Trying the next one.")


class TestThePanelSaysWhatItIsWaitingOn(unittest.TestCase):
    """The blue ring and waiting strip name the outcome and elapsed seconds."""

    def waiting(self, state=State.REFINING, mode=REFINE, kind=None, waited=0.0):
        p = panel_pill(state, mode=mode)
        p._panel_open = True
        p._panel_mode = mode
        p._panel_heard = "the words as said"
        p._panel_heard_final = True
        p.session.provider = "claude"
        p.session.refine_kind = kind or kinds.PROMPT
        p.session.waited = waited
        return p

    def texts(self, p):
        p._draw()
        return [t[1] for t in p.canvas.texts]

    def test_refine_says_it_is_rewriting(self):
        p = self.waiting(kind=kinds.EMAIL)
        self.assertIn("Rewriting your words", self.texts(p))

    def test_ask_says_it_is_answering(self):
        p = self.waiting(State.ASKING, CONVERSE)
        self.assertIn("Answering", self.texts(p))

    def test_the_seconds_appear_once_there_are_some(self):
        p = self.waiting(kind=kinds.EMAIL, waited=1.4)
        self.assertEqual(p._waiting_line(), "Rewriting your words")
        p.session.waited = 7.9
        self.assertEqual(p._waiting_line(), "Rewriting your words · 7 s")

    def test_a_new_second_is_a_frame_worth_drawing(self):
        # The one thing on the panel that moves on its own.
        p = self.waiting(waited=3.0)
        before = p._draw_key()
        p.session.waited = 4.0
        self.assertNotEqual(before, p._draw_key())

    def test_it_is_drawn_in_the_waiting_colour_not_the_results(self):
        p = self.waiting(kind=kinds.EMAIL)
        p._draw()
        line = [t for t in p.canvas.texts if t[1].startswith("Rewriting")]
        self.assertEqual(line[0][2], uc.WAITING)

    def test_nothing_is_out_when_nothing_is_out(self):
        p = self.waiting(State.IDLE)
        self.assertEqual(p._waiting_line(), "")
        self.assertIsNone(p._panel_layout().result_tag_y)

    def test_a_closed_panel_has_no_line_to_keep_redrawing(self):
        p = self.waiting()
        p._panel_open = False
        self.assertEqual(p._waiting_line(), "")

    def test_a_release_leaves_the_words_and_the_line_and_nothing_else(self):
        # What the app actually shows mid-refine, driven through the release itself:
        # `_ask` takes the old result off, the session is refining, and the row under
        # the words says so. (An earlier version of this test put a result back by
        # hand, which is a state the app cannot reach.)
        p = self.waiting(State.IDLE, kind=kinds.EMAIL)
        p._panel_result = "Hi Priya,"
        p.session.draft.text = "and thank her"
        p.session.refine_heard = "tell priya it moved and thank her"

        def sent():
            p.session.state = State.REFINING

        p.session.send.side_effect = sent
        p._ask()
        texts = self.texts(p)
        self.assertNotIn("Hi Priya,", texts)
        self.assertIn("tell priya it moved and thank her", texts)
        self.assertIn("Rewriting your words", texts)
        self.assertNotIn("written as an email", texts)

    def test_a_session_that_cannot_answer_still_draws(self):
        p = self.waiting()
        p.session.provider = None
        p.session.waited = None
        p.session.refine_kind = None
        self.assertEqual(p._waiting_line(), "Rewriting your words")


class TestTheTagSaysWhatTheResultIs(unittest.TestCase):
    def drawn(self, kind):
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_heard = "tell priya the release moves"
        p._panel_heard_final = True
        p._panel_result = "Hi Priya,"
        p.session.refine_kind = kind
        p._draw()
        return [t[1] for t in p.canvas.texts if t[2] == uc.REFINE_GOLD]

    def test_each_kind_names_itself(self):
        self.assertEqual(self.drawn(kinds.EMAIL), ["written as an email"])
        self.assertEqual(self.drawn(kinds.MESSAGE), ["written as a chat message"])
        self.assertEqual(self.drawn(kinds.TIDY), ["tidied up"])
        self.assertEqual(self.drawn(kinds.PROMPT), ["refined as a prompt"])

    def test_a_new_kind_is_a_frame_worth_drawing(self):
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_result = "x"
        p.session.refine_kind = kinds.PROMPT
        before = p._draw_key()
        p.session.refine_kind = kinds.EMAIL
        self.assertNotEqual(before, p._draw_key())


class TestThePillSuppliesTheTitle(unittest.TestCase):
    def test_the_title_asked_for_is_the_paste_targets(self):
        # While a window is pinned the words go there, so that is the window whose
        # kind of writing matters - not whatever is in front.
        p = pill()
        p.paste_target = 0xBEEF
        with mock.patch.object(uc, "window_title", return_value="Inbox - Gmail") as read:
            self.assertEqual(p._front_title(), "Inbox - Gmail")
        read.assert_called_once_with(0xBEEF)



class TestThePanelAndTheSessionAgreeOnSayingMore(unittest.TestCase):
    """The session cannot see a panel, so the pill tells it when a result is gone -
    and shows, under "heard", what the CLI was actually given."""

    def test_a_hold_over_a_closed_panel_tells_the_session_the_result_is_gone(self):
        p = panel_pill(mode=REFINE)
        p._panel_open = False
        p._panel_result = "the old shaped prompt"
        p._talk_start()
        p.session.end_refine.assert_called_once_with()
        self.assertEqual(p._panel_result, "")

    def test_a_hold_over_a_result_still_on_screen_does_not(self):
        # That one may say more, and the session is left holding what it adds to.
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_result = "the shaped prompt"
        p._talk_start()
        p.session.end_refine.assert_not_called()
        self.assertEqual(p._panel_result, "the shaped prompt")

    def test_type_never_touches_it(self):
        p = pill(mode=DICTATE)
        p._talk_start()
        p.session.end_refine.assert_not_called()

    def test_the_heard_block_shows_what_the_cli_was_given(self):
        # On a second hold that is everything heard so far, not the last eight words.
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p.session.draft.text = "and cap it at three attempts"
        p.session.refine_heard = ("add retry logic to the upload client "
                                  "and cap it at three attempts")
        p._ask()
        p.session.send.assert_called_once_with()
        self.assertEqual(p._panel_heard, "add retry logic to the upload client "
                                         "and cap it at three attempts")

    def test_a_question_is_still_shown_as_asked(self):
        p = panel_pill(mode=CONVERSE)
        p._panel_open = True
        p._panel_mode = CONVERSE
        p.session.draft.text = "where is the timeout set"
        p.session.refine_heard = "something a Refine was made from earlier"
        p._ask()
        self.assertEqual(p._panel_heard, "where is the timeout set")

    def test_a_session_that_cannot_say_leaves_the_words_of_the_release(self):
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p.session.draft.text = "the words of this hold"
        p.session.refine_heard = None
        p._ask()
        self.assertEqual(p._panel_heard, "the words of this hold")

    def test_each_surface_says_whether_a_second_hold_may_say_more(self):
        # Set where the pill is built, because a design switch rebuilds the pill
        # around the same session - so a source check, as a fixture never runs
        # `__init__`.
        import ast

        def assigned(module: str) -> list:
            """Every value assigned to `session.refine_says_more` in `module`, as code
            and not as text - a comment saying so would satisfy a search."""
            tree = ast.parse(Path(uc.__file__).with_name(module).read_text(encoding="utf-8"))
            return [ast.unparse(node.value) for node in ast.walk(tree)
                    if isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Attribute) and t.attr == "refine_says_more"
                            and isinstance(t.value, ast.Name) and t.value.id == "session"
                            for t in node.targets)]

        # The compact pill extends only in the panel flow, where a result stays up to
        # say more about; landed text is changed the way any paste is. The shipped
        # surface never does.
        self.assertEqual(assigned("ui_compact.py"), ["self.panel_flows"])
        self.assertEqual(assigned("ui.py"), ["False"])



class TestClosingThePanelEndsTheResult(unittest.TestCase):
    """The independent review, 2026-11-22: the only place the session was told a result
    had gone was a hold over a closed band, so a Send that came by the `send` key or the
    spoken trigger was read as more of a result closed minutes earlier."""

    def open_refine(self):
        p = panel_pill(mode=REFINE)
        p._panel_open = True
        p._panel_mode = REFINE
        p._panel_result = "the shaped prompt"
        return p

    def test_every_way_of_closing_tells_the_session(self):
        # Esc, a click outside, a mode switch and Send all end in `_close_panel`.
        p = self.open_refine()
        p._close_panel()
        p.session.end_refine.assert_called_once_with()

    def test_closing_one_that_is_not_open_says_nothing(self):
        p = panel_pill(mode=REFINE)
        p._panel_open = False
        p._close_panel()
        p.session.end_refine.assert_not_called()

    def test_a_session_that_has_no_such_method_still_closes(self):
        p = self.open_refine()
        p.session.end_refine = None
        p._close_panel()
        self.assertFalse(p._panel_open)

    def test_a_send_by_the_key_shows_what_the_cli_was_given(self):
        # The same rewrite, reached by another door than the release.
        p = self.open_refine()
        p.session.send.return_value = ""
        p.session.refine_heard = "add retry logic and cap it at three attempts"
        p._send()
        self.assertEqual(p._panel_heard, "add retry logic and cap it at three attempts")

    def test_a_type_paste_by_the_key_touches_no_heard_block(self):
        p = pill(mode=DICTATE)
        p._deliver = mock.Mock()
        p._panel_heard = ""
        p.session.send.return_value = "some dictated words"
        p.session.refine_heard = "a refine from earlier"
        p._send()
        self.assertEqual(p._panel_heard, "")
        p._deliver.assert_called_once()

    def test_a_long_note_is_cut_to_a_line_and_a_short_one_is_not(self):
        p = pill()
        long = "skipping codex - see Flow Home, Models: " + "x" * 300
        p.session.events.return_value = [Event("note", long)]
        p._pump_events()
        self.assertLessEqual(len(p._notice_text), uc.SAY_MAX)
        self.assertEqual(p._notice_text,
                         "An agent did not answer. Trying the next one.")
        stopped = ("stopped after 5 min — the chord was still held. What you "
                   "said is here; press Send when you want it")
        p.session.events.return_value = [Event("note", stopped)]
        p._pump_events()
        self.assertEqual(p._panel_mode, uc.HOLD_CEILING)



def direct(state=State.IDLE, *, mode=DICTATE, **attrs):
    """A pill in the product's flow: nothing rises while you talk (`panel_flows` off),
    a window to land in, and a paste handler that records instead of typing."""
    p = panel_pill(state, mode=mode, panel_flows=False, **attrs)
    p.paste_target = 0xA11
    p.sent = []
    p.on_send = lambda text, target=None, **kw: p.sent.append((text, target)) or ""
    p.hotkeys = None
    return p


class TestARefineLandsWhereItWasSaid(unittest.TestCase):
    """decisions.md 2026-11-22, "The pill is an indicator". The panel that held a
    Refine, and the Send that released it, are what the owner called flaky; every
    comparable tool puts a rewrite where the cursor is."""

    SAID = "tell priya the release moves to tuesday"
    EMAIL = "Hi Priya,\n\nThe release moves to Tuesday.\n\nThanks,"

    def released(self, **attrs):
        """A Refine hold, released: the words are out with the CLI."""
        p = direct(mode=REFINE, **attrs)
        p.session.target_app = "OUTLOOK.EXE"
        p.session.draft.text = self.SAID
        p.session.refine_kind = kinds.EMAIL
        p._ask()
        return p

    def reply(self, p, text):
        p.session.events.return_value = [Event("reply", text)]
        p._pump_events()

    def test_a_hold_raises_nothing(self):
        p = direct(mode=REFINE)
        p._talk_start()
        self.assertFalse(p._panel_open)

    def test_the_release_sends_the_words_and_remembers_where_they_were_said(self):
        p = self.released()
        p.session.send.assert_called_once_with()
        self.assertEqual(p._landing, (0xA11, self.SAID))
        self.assertFalse(p._panel_open)

    def test_the_rewrite_is_pasted_into_that_window_with_no_second_action(self):
        p = self.released()
        self.reply(p, self.EMAIL)
        self.assertEqual(p.sent, [(self.EMAIL, 0xA11)])
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_mode, uc.REFINE_OUTCOME)
        self.assertIsNone(p._landing)

    def test_and_the_strip_says_what_it_was_written_as(self):
        p = self.released()
        self.reply(p, self.EMAIL)
        self.assertEqual(p._card_title, "Rewritten as an email")
        self.assertIn("Undo", [a[0] for a in p._card_actions()])
        self.assertEqual(p._flash, 0)

    def test_in_a_terminal_no_undo_is_promised(self):
        # Ctrl+Z in a shell suspends what is running.
        p = direct(mode=REFINE)
        p.session.target_app = "WindowsTerminal.exe"
        p.session.draft.text = self.SAID
        p.session.refine_kind = kinds.PROMPT
        p._ask()
        self.reply(p, "Do the thing.")
        self.assertEqual(p._card_title, "refined as a prompt")

    def test_the_session_is_told_it_was_handed_over(self):
        p = self.released()
        self.reply(p, self.EMAIL)
        p.session.delivered.assert_called_once()
        self.assertEqual(p.session.delivered.call_args.args[0], self.EMAIL)

    def test_when_the_cli_does_not_answer_the_words_go_in_as_said(self):
        # Words are never the price of a rewrite that did not happen.
        p = self.released()
        p.session.events.return_value = [
            Event("error", "refine failed (claude timed out after 20s) — draft unchanged")]
        p._pump_events()
        self.assertEqual(p.sent, [(self.SAID, 0xA11)])
        self.assertEqual(p._card_title, "Pasted as you said it")
        self.assertNotIn("claude timed out after 20s", p._panel_heard)
        self.assertEqual(p._flash, 0)
        self.assertEqual(p._recover, uc.RECOVER_FRAMES)

    def test_if_you_have_moved_nothing_is_pasted_anywhere(self):
        # A rewrite dropped into a window it was not written for is the paste
        # `inject.paste` exists to refuse.
        p = self.released()
        p.paste_target = 0xB22
        self.reply(p, self.EMAIL)
        self.assertEqual(p.sent, [])
        # Kept, as what Paste last pastes.
        args = p.session.delivered.call_args.args
        self.assertEqual(args[0], self.EMAIL)
        self.assertIn("not pasted", args[1])
        self.assertIn("Paste last puts it where you are", p._notice_text)

    def test_moved_and_failed_keeps_the_words_too(self):
        p = self.released()
        p.paste_target = 0xB22
        p.session.events.return_value = [Event("error", "refine failed (timed out)")]
        p._pump_events()
        self.assertEqual(p.sent, [])
        self.assertEqual(p.session.delivered.call_args.args[0], self.SAID)

    def test_in_lite_it_is_copied_and_lites_own_line_stays(self):
        p = self.released(lite=True)
        p.on_send = None
        with mock.patch.object(uc, "_copy_to_clipboard", return_value="") as copy:
            self.reply(p, self.EMAIL)
        copy.assert_called_once_with(p, self.EMAIL)
        self.assertEqual(p._notice_text, uc.COPIED_TEXT)

    def test_a_reply_nobody_is_waiting_to_land_is_not_pasted(self):
        # An answer to a question is not a Refine: it goes on the card.
        p = direct(mode=CONVERSE)
        self.reply(p, "the answer")
        self.assertEqual(p.sent, [])
        self.assertTrue(p._panel_open)

    def test_the_panel_flow_still_holds_it_for_send(self):
        p = panel_pill(mode=REFINE)
        p.on_send = mock.Mock(return_value="")
        p.session.draft.text = self.SAID
        p._ask()
        p.session.events.return_value = [Event("reply", self.EMAIL)]
        p._pump_events()
        p.on_send.assert_not_called()
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_result, self.EMAIL)


class TestTheWaitIsSaidUnderThePill(unittest.TestCase):
    def waiting(self, state=State.REFINING, waited=0.0, doing="writing that as an email"):
        p = direct(state)
        p.session.provider = "claude"
        p.session.refine_doing = doing
        p.session.waited = waited
        return p

    def test_while_a_rewrite_is_out_the_strip_names_the_outcome(self):
        p = self.waiting()
        p._pump_waiting()
        self.assertEqual(p._notice_text, "Rewriting your words")
        self.assertGreater(p._notice, 0)

    def test_and_how_long_once_there_is_something_to_count(self):
        p = self.waiting(waited=6.7)
        p._pump_waiting()
        self.assertEqual(p._notice_text, "Rewriting your words · 6 s")

    def test_an_instruction_uses_the_same_outcome_first_line(self):
        p = self.waiting(doing="rewriting that as asked")
        p._pump_waiting()
        self.assertEqual(p._notice_text, "Rewriting your words")

    def test_a_question_says_it_is_being_answered(self):
        p = self.waiting(State.ASKING, waited=14.2)
        p._pump_waiting()
        self.assertEqual(p._notice_text, "Answering · 14 s")

    def test_it_stays_for_as_long_as_the_call_is_out(self):
        p = self.waiting()
        for _ in range(40):
            p._pump_waiting()
            if p._notice:
                p._notice -= 1
        self.assertGreater(p._notice, 0)

    def test_and_goes_within_frames_of_the_call_ending(self):
        p = self.waiting()
        p._pump_waiting()
        p.session.state = State.IDLE
        for _ in range(4):
            p._pump_waiting()
            if p._notice:
                p._notice -= 1
        self.assertEqual(p._notice, 0)
        self.assertFalse(p._waiting_said)

    def test_what_was_said_when_the_call_ended_is_not_overwritten(self):
        p = self.waiting()
        p._pump_waiting()
        p.session.state = State.IDLE
        p._say("written as an email")
        p._pump_waiting()
        self.assertEqual(p._notice_text, "written as an email")

    def test_a_card_that_is_up_carries_the_wait_instead(self):
        p = self.waiting(State.ASKING)
        p._panel_open = True
        p._pump_waiting()
        self.assertEqual(p._notice, 0)

    def test_nothing_out_says_nothing(self):
        p = direct()
        p._pump_waiting()
        self.assertEqual(p._notice, 0)


class TestAnAnswerStaysUntilYouCloseIt(unittest.TestCase):
    """Ask in the product's flow: the pill while you talk, a line while it waits, and
    a card when the answer comes. The card is a real surface - it holds text somebody
    asked for - so it stays until it is closed, and it keeps the two things an answer
    is for: taking it with you, and carrying on."""

    def answered(self, text="PILL_HOLD_SEC in flow/ui.py, 0.30 s."):
        p = direct(mode=CONVERSE)
        p.session.draft.text = "where does the pill decide it was a hold"
        p._ask()
        p.session.events.return_value = [Event("reply", text)]
        p._pump_events()
        p.session.events.return_value = []
        return p

    def test_a_hold_raises_nothing(self):
        p = direct(mode=CONVERSE)
        p._talk_start()
        self.assertFalse(p._panel_open)

    def test_the_card_comes_up_when_the_answer_does(self):
        p = self.answered()
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_result, "PILL_HOLD_SEC in flow/ui.py, 0.30 s.")
        self.assertEqual(p._panel_heard, "where does the pill decide it was a hold")

    def test_it_keeps_copy_and_the_way_to_the_conversation(self):
        p = self.answered()
        p._draw()
        texts = [t[1] for t in p.canvas.texts]
        self.assertIn("Copy", texts)
        self.assertIn(uc.CONTINUE_LABEL, texts)
        # An answer is not something to send anywhere: that is Refine's, and Refine
        # no longer raises anything at all.
        self.assertNotIn("Send", texts)

    def test_a_click_somewhere_else_does_not_take_it_away(self):
        # Going back to your own work is exactly when you still want to glance at it.
        p = self.answered()
        p._outside_click_now = mock.Mock(return_value=True)
        p._frame()
        self.assertTrue(p._panel_open)
        p._outside_click_now.assert_not_called()

    def test_nor_does_time(self):
        # It went on its own after a reading time, once. Every comparable tool keeps
        # an answer up until it is dismissed, and a card that leaves while you are
        # half way down it is worse than one you have to close.
        p = self.answered("x" * 900)
        for _ in range(400):
            p._frame()
        self.assertTrue(p._panel_open)
        self.assertEqual(p._panel_result, "x" * 900)

    def test_copy_takes_the_answer_and_leaves_the_card(self):
        p = self.answered()
        x1, y1, x2, y2 = p._panel_layout().copy
        with mock.patch.object(uc, "_copy_to_clipboard", return_value=True) as copy:
            p._panel_click(mock.Mock(x=(x1 + x2) // 2, y=(y1 + y2) // 2))
        copy.assert_called_once_with(p, "PILL_HOLD_SEC in flow/ui.py, 0.30 s.")
        self.assertTrue(p._panel_open)

    def test_continue_carries_it_to_the_conversation(self):
        p = self.answered()
        p._open_home = mock.Mock()
        x1, y1, x2, y2 = uc._continue_rect(p._panel_layout().footer_y)
        p._panel_click(mock.Mock(x=(x1 + x2) // 2, y=(y1 + y2) // 2))
        p._open_home.assert_called_once_with("ask")
        self.assertFalse(p._panel_open)

    def test_a_click_on_the_answer_itself_does_nothing(self):
        # It opened Flow Home from anywhere on the card, once: a window arriving
        # because you clicked to select a word.
        p = self.answered()
        p._continue_in_flow = mock.Mock()
        p._panel_click(mock.Mock(x=40, y=p._panel_layout().result_y + 4))
        p._continue_in_flow.assert_not_called()
        self.assertTrue(p._panel_open)

    def test_the_close_mark_closes_it(self):
        p = self.answered()
        p._continue_in_flow = mock.Mock()
        x1, y1, x2, y2 = p._panel_layout().close
        p._panel_click(mock.Mock(x=(x1 + x2) // 2, y=(y1 + y2) // 2))
        self.assertFalse(p._panel_open)
        p._continue_in_flow.assert_not_called()

    def test_so_does_the_cancel_key(self):
        p = self.answered()
        p.hotkeys = mock.Mock()
        p.hotkeys.drain.return_value = ["cancel"]
        p._drain_hotkeys()
        self.assertFalse(p._panel_open)

    def test_the_next_hold_puts_it_away(self):
        p = self.answered()
        p._talk_start()
        self.assertFalse(p._panel_open)

    def test_a_failed_question_is_said_under_the_pill(self):
        p = direct(mode=CONVERSE)
        p.session.draft.text = "a question"
        p._ask()
        p.session.events.return_value = [
            Event("error", "ask failed (claude exited 1: Not logged in)")]
        p._pump_events()
        self.assertFalse(p._panel_open)
        self.assertNotIn("Not logged in", p._notice_text)
        self.assertIn("Open Flow for details", p._notice_text)


class TestATapDoesNotChangeTheMode(unittest.TestCase):
    """It cycled Type, Refine, Ask - so a click that missed the pin left the next
    dictation going to a cloud CLI instead of onto the page."""

    def keyed(self, mode=DICTATE):
        p = direct(mode=mode)
        p.session.provider = "claude"
        p.hotkeys = mock.Mock()
        p.hotkeys.chord.describe.return_value = "ctrl+win"
        p.hotkeys.ask_chord.describe.return_value = "ctrl+alt+win"
        return p

    def tap(self, p):
        p._on_press()
        p._on_release()

    def test_with_keys_to_hold_a_tap_leaves_the_mode_alone(self):
        p = self.keyed()
        self.tap(p)
        p.session.toggle_mode.assert_not_called()

    def test_the_keys_line_still_says_what_the_keys_are(self):
        # A tap no longer says it (decisions.md 2026-12-04: the tap switches the app
        # between paste and draft); the first-run notice and the menu still do.
        p = self.keyed()
        self.assertEqual(
            p._keys_line(),
            "hold ctrl+win to talk - ctrl+alt+win to ask - right-click for more")

    def test_a_macs_fn_is_named_first(self):
        # Fn held alone, beside the chord (decisions.md 2026-12-08).
        p = self.keyed()
        p.session.provider = ""
        p.hotkeys.fn_chord.describe.return_value = "fn"
        self.assertEqual(p._keys_line(),
                         "hold fn or ctrl+win to talk - right-click for more")

    def test_ask_is_not_offered_when_nothing_can_answer(self):
        p = self.keyed()
        p.session.provider = ""
        self.assertEqual(p._keys_line(), "hold ctrl+win to talk - right-click for more")

    def test_a_tap_switches_this_app_between_paste_and_draft(self):
        p = self.keyed()
        p.session.target_app = "WindowsTerminal.exe"
        p.session.profile = mock.Mock(landing={})
        self.tap(p)
        self.assertEqual(p.session.profile.landing, {"windowsterminal.exe": "draft"})
        self.assertIn("wait as a draft", p._notice_text)
        self.tap(p)
        self.assertEqual(p.session.profile.landing, {"windowsterminal.exe": "paste"})
        self.assertIn("go in at once", p._notice_text)

    def test_with_no_keys_the_pill_is_the_only_way_to_choose_and_still_cycles(self):
        # Lite, and `--no-hotkeys`.
        p = direct()
        p.session.provider = "claude"
        self.tap(p)
        p.session.toggle_mode.assert_called_once_with()

    def test_the_mode_key_still_chooses_on_purpose(self):
        p = self.keyed()
        p.hotkeys.drain.return_value = ["mode"]
        p._drain_hotkeys()
        p.session.toggle_mode.assert_called_once_with()

    def test_the_panel_flow_keeps_the_tap_it_had(self):
        p = self.keyed()
        p.panel_flows = True
        self.tap(p)
        p.session.toggle_mode.assert_called_once_with()

    def test_refine_chosen_on_purpose_says_it_pastes(self):
        p = self.keyed(mode=REFINE)
        p.session.kind_here.return_value = kinds.EMAIL
        p.session.target_app = "OUTLOOK.EXE"
        self.assertEqual(p._mode_line(),
                         "Refine - writes an email for OUTLOOK and pastes it")
        p.lite = True
        p.on_send = None
        self.assertEqual(p._mode_line(),
                         "Refine - writes an email for OUTLOOK and copies it")
        # A Mac: Lite, and still pasting through `inject_mac`, so it says so.
        p.on_send = mock.Mock()
        self.assertEqual(p._mode_line(),
                         "Refine - writes an email for OUTLOOK and pastes it")


class TestTheProductIsTheDirectFlow(unittest.TestCase):
    def test_a_pill_that_was_never_told_otherwise_raises_no_panel(self):
        self.assertFalse(uc.CompactPill.panel_flows)

    def test_it_is_read_from_the_profile_as_a_real_boolean(self):
        # `is True`, so a fixture's Mock profile - which answers every attribute with
        # something truthy - does not switch the earlier flow on.
        import ast
        import inspect

        source = inspect.getsource(uc.CompactPill.__init__)
        self.assertIn('"panel_flows", False) is True', source)
        ast.parse(textwrap.dedent(source))


class TestAReleaseNeverSwitchesOffTheHoldAfterIt(unittest.TestCase):
    """Found 2026-11-23 by driving the real app, after the owner reported that the Ask
    keys "do not respond, no error". Pressed in the order they sit - Ctrl, Win, Alt -
    Ctrl+Win forms first, Alt breaks it, and the break's release was read as the end
    of the Ask hold that began on the same keystroke. From a pill already on Ask every
    question after the first was heard by nobody."""

    def on_ask(self):
        p = direct(mode=CONVERSE)
        p._quicken = mock.Mock()
        p._cli_offered = lambda: True
        queued = []
        p.session.events.side_effect = lambda: [queued.pop(0) for _ in list(queued)]
        # The real session says a hold ended, as an event read on a later pump.
        p.session.talk_end.side_effect = (
            lambda: queued.append(Event("disarm", "push-to-talk")) or False)
        p.hotkeys = mock.Mock()
        return p

    def test_ctrl_win_then_alt_on_a_pill_already_on_ask_stays_armed(self):
        p = self.on_ask()
        p.hotkeys.drain.return_value = ["warm", "talk", "talk-break", "warm", "ask"]
        p._drain_hotkeys()
        p._pump_events()
        self.assertTrue(p._press_talking)
        self.assertTrue(p.armed, "the Ask hold was switched off by the break before it")

    def test_a_hold_that_is_down_is_not_ended_by_an_earlier_release(self):
        p = direct(mode=DICTATE)
        p._press_talking, p.armed = True, True
        p.session.events.return_value = [Event("disarm", "push-to-talk")]
        p._pump_events()
        self.assertTrue(p.armed)

    def test_nor_is_hands_free(self):
        p = direct(mode=DICTATE)
        p._handsfree, p.armed = True, True
        p.session.events.return_value = [Event("disarm", "push-to-talk")]
        p._pump_events()
        self.assertTrue(p.armed)

    def test_its_own_release_ends_it_even_in_a_room_louder_than_the_gate(self):
        # The guard used to be "the session is LISTENING", which a noisy room always
        # is. `armed` stayed up after the release and the frame went on reading a
        # microphone nobody was holding open.
        p = direct(State.LISTENING, mode=DICTATE)
        p._press_talking, p.armed = False, True
        p.session.events.return_value = [Event("disarm", "push-to-talk")]
        p._pump_events()
        self.assertFalse(p.armed)

    def test_a_microphone_on_loan_keeps_its_own_rule(self):
        p = direct(State.IDLE, mode=DICTATE)
        p.armed = True
        p.session.events.return_value = [Event("disarm", "lent")]
        p._pump_events()
        self.assertFalse(p.armed)


class TestAHoldAnswersWhileItIsDown(unittest.TestCase):
    """With the panel gone, a hold changed a ring a pixel and a half wide and nothing
    else. The line above the pill says it is listening, what letting go will do, and
    then the words as they are heard."""

    def held(self, mode=DICTATE, panel_flows=False):
        p = direct(mode=mode)
        p.panel_flows = panel_flows
        p._press_talking = True
        return p

    def test_type_says_what_letting_go_does(self):
        self.assertEqual(self.held()._listening_text(), "listening - let go to paste")

    def test_with_no_hands_it_copies(self):
        p = self.held()
        p.on_send = None
        self.assertEqual(p._listening_text(), "listening - let go to copy")

    def test_ask_names_the_project(self):
        p = self.held(CONVERSE)
        p.session.provider = "claude"
        self.assertEqual(p._listening_text(), "A question about flow")

    def test_refine_names_the_style_it_will_write_in(self):
        p = self.held(REFINE)
        p.session.kind_here.return_value = "email"
        self.assertEqual(p._listening_text(),
                         "listening - let go and it is written as an email")

    def test_then_the_words_as_they_are_heard(self):
        p = self.held()
        p.session.events.return_value = [Event("partial", "tell priya the release")]
        p._pump_events()
        self.assertEqual(p._listening_text(), "tell priya the release")

    def test_a_long_sentence_shows_its_newest_words(self):
        p = self.held()
        p._hold_words = "word " * 40 + "and the last one"
        text = p._listening_text()
        self.assertTrue(text.startswith("\u2026"))
        self.assertTrue(text.endswith("and the last one"))
        self.assertEqual(len(text), uc.HEARD_TAIL + 1)

    def test_nothing_between_holds(self):
        p = direct()
        p._hold_words = "left over"
        self.assertEqual(p._listening_text(), "")

    def test_words_heard_with_no_hold_down_are_not_kept_for_the_strip(self):
        p = direct()
        p.session.events.return_value = [Event("partial", "hands-free words")]
        p._pump_events()
        self.assertEqual(p._hold_words, "")

    def test_the_wait_takes_the_line_once_the_words_are_out(self):
        # A pause before letting go ends the utterance: the CLI can be working while
        # the keys are still down, and the two lines must not take turns.
        for state in (State.REFINING, State.ASKING):
            with self.subTest(state=state):
                p = self.held()
                p.session.state = state
                p._hold_words = "polish that"
                self.assertEqual(p._listening_text(), "")

    def test_the_earlier_panel_flow_has_its_own_heard_block(self):
        p = self.held(CONVERSE, panel_flows=True)
        self.assertEqual(p._listening_text(), "")

    def test_it_is_put_under_the_pill(self):
        p = self.held()
        p._pump_listening()
        self.assertEqual(p._notice_text, "listening - let go to paste")
        self.assertTrue(p._notice)

    def test_a_new_hold_starts_with_no_words(self):
        p = direct()
        p._quicken = mock.Mock()
        p._hold_words = "from the last hold"
        p._talk_start()
        self.assertEqual(p._hold_words, "")

    def test_and_the_release_clears_them(self):
        p = self.held()
        p._hold_words = "something"
        p.session.talk_end.return_value = False
        p._talk_end(send=True)
        self.assertEqual(p._hold_words, "")


class TestAHoldThatEndsInNothingSaysSo(unittest.TestCase):
    """"Does not respond back, no error." A muted microphone, one turned down, or a
    question the decoder made nothing of all ended in a pill that said nothing."""

    def setUp(self):
        # The mic these tests mean is a working one, whatever this machine's macOS
        # has granted; a withheld one is `test_mac_body.TestAMicMacOSWithholdsIsNamed`.
        patch = mock.patch("flow.audio.mac_mic_permission", return_value="authorized")
        patch.start()
        self.addCleanup(patch.stop)

    def released(self, secs, *, send=True, mode=DICTATE, pending=False,
                 panel_flows=False):
        p = direct(mode=mode)
        p.panel_flows = panel_flows
        p._quicken = mock.Mock()
        p._press_talking = True
        p._hold_since = time.perf_counter() - secs
        p._draft_at_hold = ""
        p.session.draft.text = ""
        p.session.talk_end.return_value = pending
        p._say = mock.Mock()
        p._talk_end(send=send)
        return p

    def test_a_real_hold_that_heard_nothing_is_told_where_to_look(self):
        for mode in (DICTATE, REFINE, CONVERSE):
            with self.subTest(mode=mode):
                p = self.released(2.0, mode=mode)
                p._say.assert_called_once_with(uc.HEARD_NOTHING, uc.ERROR_FRAMES)

    def test_silent_hold_strip_opens_microphone_settings_without_starting_a_hold(self):
        p = self.released(2.0)
        p._notice = uc.ERROR_FRAMES
        p._notice_text = uc.HEARD_NOTHING
        p._open_home = mock.Mock()
        p._press_at = None
        p._capsule_off = uc.NOTICE_H
        event = mock.Mock(x=0, y=p.dev(uc.NOTICE_H - 1))
        p._on_press(event)
        p._open_home.assert_called_once_with("settings")
        self.assertIsNone(p._press_at)

    def test_a_hold_taken_as_a_command_is_not_called_silence(self):
        # Found driving the real app, 2026-11-24: "done" ended a piece, the draft was
        # left as it was, and the strip said "heard nothing - check the microphone".
        p = direct(mode=REFINE)
        p.panel_flows = False
        p._quicken = mock.Mock()
        p._press_talking = True
        p._hold_since = time.perf_counter() - 2.0
        p._hold_words = "Done."
        p._draft_at_hold = p.session.draft.text = ""
        p.session.talk_end.return_value = False
        p._say = mock.Mock()
        p._talk_end(send=True)
        self.assertNotIn(mock.call(uc.HEARD_NOTHING, uc.ERROR_FRAMES), p._say.mock_calls)

    def test_it_is_said_over_the_holds_own_listening_line(self):
        # As it happens at a desk: the listening line is still above the pill when the
        # keys come up. It is the hold talking, not an answer to it - and treating it
        # as one is how the first cut of this said nothing in the real app.
        p = direct(mode=CONVERSE)
        p._quicken = mock.Mock()
        p._press_talking = True
        p._pump_listening()
        self.assertTrue(p._notice)
        p._hold_since = time.perf_counter() - 2.0
        p._draft_at_hold = p.session.draft.text = ""
        p.session.talk_end.return_value = False
        p._talk_end(send=True)
        self.assertEqual(p._notice_text, uc.HEARD_NOTHING)

    def test_and_so_is_sound_that_came_to_no_words(self):
        p = direct(mode=CONVERSE)
        p._press_talking = True
        p._pump_listening()
        p._press_talking = False
        p._ask_pending = True
        p.session.busy = False
        p.session.draft.text = ""
        p._pump_send()
        self.assertEqual(p._notice_text, uc.NO_WORDS)

    def test_a_tap_is_not(self):
        self.released(0.2)._say.assert_not_called()

    def test_a_hold_broken_by_a_third_key_is_not(self):
        self.released(2.0, send=False)._say.assert_not_called()

    def test_one_with_words_on_the_way_is_not(self):
        self.released(2.0, pending=True)._say.assert_not_called()

    def test_the_earlier_panel_flow_keeps_its_own_silence(self):
        self.released(2.0, panel_flows=True)._say.assert_not_called()

    def test_sound_that_came_to_no_words_is_said_too(self):
        p = direct(mode=CONVERSE)
        p._ask_pending = True
        p.session.busy = False
        p.session.draft.text = ""
        p._pump_send()
        self.assertEqual(p._notice_text, uc.NO_WORDS)

    def test_but_not_over_the_sessions_own_reason(self):
        p = direct(mode=CONVERSE)
        p._say("I did not catch a word - that was not speech")
        p._ask_pending = True
        p.session.busy = False
        p.session.draft.text = ""
        p._pump_send()
        self.assertEqual(p._notice_text, "I did not catch a word - that was not speech")

    def test_every_hold_leaves_a_line_in_the_trace(self):
        p = direct(mode=CONVERSE)
        p._quicken = mock.Mock()
        p.trace = mock.Mock()
        p._press_talking = True
        p._hold_since = time.perf_counter() - 1.5
        p._draft_at_hold = p.session.draft.text = ""
        p.session.talk_end.return_value = False
        p._talk_end(send=True)
        (kind,), fields = p.trace.call_args
        self.assertEqual(kind, "hold")
        self.assertEqual(fields["mode"], CONVERSE)
        self.assertIs(fields["ok"], False)
        self.assertEqual(fields["reason"], "silence")
        self.assertGreaterEqual(fields["ms"], 1500)

    def test_the_trace_fields_are_ones_the_trace_accepts(self):
        from flow.diag import FIELDS

        self.assertLessEqual({"ms", "mode", "ok", "reason"}, FIELDS)

    def test_a_frame_loop_that_stopped_leaves_a_line_too(self):
        # Everything goes through this loop: the keys, the paste, Flow Home's buttons.
        # When it does not run nothing answers and nothing says so.
        p = direct()
        p.trace = mock.Mock()
        p._frame_at = time.perf_counter() - 2.5
        p._frame()
        kinds_written = [c.args[0] for c in p.trace.call_args_list]
        self.assertIn("stall", kinds_written)
        stall = next(c for c in p.trace.call_args_list if c.args[0] == "stall")
        self.assertGreaterEqual(stall.kwargs["ms"], 2500)

    def test_an_ordinary_frame_does_not(self):
        p = direct()
        p.trace = mock.Mock()
        p._frame()
        p._frame()
        p.trace.assert_not_called()


class TestCompactPillAuditRegressions(unittest.TestCase):
    def test_unkey_is_shared_and_pin_tooltip_centers_over_mark_rect(self):
        self.assertIs(uc._unkey, uc.paint.unkey)
        p = pill(state=State.LISTENING, mode=DICTATE, capturing=True,
                 _hover_part="pin", _press_talking=True)
        p._capture_workspace = mock.Mock(return_value=True)
        eye = SimpleNamespace(ready=True, enabled=True, available=True, binary=True, native_enabled=True)
        p._desktop_surface = mock.Mock(return_value=eye)
        p._row_offset = 10
        mark = p._primary_mark_rect()
        left = p._tooltip_left(40)
        self.assertEqual(left, (mark[0] + mark[2]) / 2 - 20)

    def test_landing_gen_guards_stale_reply_and_identical_repeat_is_not_silence(self):
        p = pill(State.REFINING, mode=REFINE, panel_flows=False)
        p.on_send = mock.Mock(return_value="")
        req_id = p._arm_landing(0xA1, "first words")
        p._cancel()
        self.assertIsNone(p._landing)
        p._land("stale reply", request_id=req_id)
        p.on_send.assert_not_called()

        p2 = pill(State.IDLE, mode=DICTATE)
        p2.session.draft = SimpleNamespace(text="repeat", revision=4)
        p2._talk_start()
        p2.session.draft.revision = 5
        p2._talk_end(send=True)
        self.assertTrue(p2._send_pending)

    def test_on_press_handsfree_and_disarm_reset_ephemeral_targets(self):
        p = pill(State.IDLE)
        p._split_press = REFINE
        p._press_at = 123.0
        p._on_press(mock.Mock(x=-999, y=-999, x_root=-999, y_root=-999))
        self.assertEqual(p._split_press, "")

        p._dictation_target = (0xA1, "notes")
        p._handsfree = True
        p._handsfree_off("stopped")
        self.assertIsNone(p._dictation_target)

        p._dictation_target = (0xA1, "notes")
        p.session.events.return_value = [Event("disarm", "device-lost")]
        p._pump_events()
        self.assertIsNone(p._dictation_target)

    def test_hand_windows_checks_foreground_and_landing_and_propagates_copied(self):
        desk = Desk(BROWSER)
        p = pill(pinned=NOTEPAD, pinned_name="Notepad", paste_target=NOTEPAD,
                 on_send=mock.Mock(return_value=""))
        p.lite = False
        p.landing_probe = mock.Mock(return_value=False)
        p.session.delivered = mock.Mock()
        p.session.paste_run = None
        with contextlib.ExitStack() as stack:
            for patch in desk.patches(alive=True):
                stack.enter_context(patch)
            stack.enter_context(mock.patch.object(uc.sys, "platform", "win32"))
            stack.enter_context(mock.patch.object(uc, "_copy_to_clipboard", return_value=""))
            p._deliver("hello", typed=True)
        # landing_probe runs ONLY AFTER bring_forward(NOTEPAD), not before in _deliver.
        p.landing_probe.assert_called_once_with(NOTEPAD)
        self.assertEqual(desk.forward, [NOTEPAD])  # no restore when no keys sent
        self.assertTrue(p.session.delivered.call_args.args[2])

    def test_borrowed_foreground_is_restored_only_if_pill_still_active_and_no_surface_opened(self):
        p = pill()
        p.no_activate = True
        with mock.patch.object(uc, "foreground_hwnd", return_value=0xDEAD), \
                mock.patch.object(uc, "toplevel_hwnd", return_value=0x1111), \
                mock.patch.object(uc, "_user32") as user32:
            seq = p._surface_focus_seq
            p._release_borrowed_foreground(0xBEEF, seq)
            user32.SetForegroundWindow.assert_not_called()
        with mock.patch.object(uc, "foreground_hwnd", return_value=0x1111), \
                mock.patch.object(uc, "toplevel_hwnd", return_value=0x1111), \
                mock.patch.object(uc, "_user32") as user32:
            seq = p._surface_focus_seq
            p._surface_focus_seq += 1
            p._release_borrowed_foreground(0xBEEF, seq)
            user32.SetForegroundWindow.assert_not_called()

    def test_restart_dictation_handles_symlink_and_oserror_safely(self):
        with tempfile.TemporaryDirectory() as folder:
            req = Path(folder) / "restart.request"
            target = Path(folder) / "other"
            target.write_text("keep")
            req.symlink_to(target)
            p = pill()
            p.quit_app = mock.Mock()
            p.session.profile = SimpleNamespace(path=Path(folder) / "profile.json")
            p._restart_dictation()
            self.assertEqual(target.read_text(), "keep")
            p.quit_app.assert_called_once_with()

    def test_perf_snapshot_throttle_sync_monitor_and_mac_give_back_suspend(self):
        p = pill()
        with mock.patch.object(uc, "build_snapshot",
                               return_value={"failures": [], "health": "ok"}) as snap:
            p._frame()
            p._frame()
            p._frame()
        self.assertEqual(snap.call_count, 1)

        p2 = pill()
        p2.paint = uc.paint.ScaledCanvas(Canvas(), 1.0)
        p2.after = mock.Mock()
        p2._hidden = True
        p2._gave_back = True
        p2._mac_give_back()
        p2.after.assert_not_called()
        self.assertFalse(p2._mac_give_back_pending)

        p2.mac_last_front = 4242
        p2.mac_last_front_app = ("OldApp", "com.old")
        with mock.patch.object(p2, "_mac_front_identity", return_value=("NewApp", "com.new")):
            self.assertEqual(p2._verified_mac_last_front(), 0)
            self.assertEqual(p2.mac_last_front, 0)

        # Dead PID (_mac_front_identity -> ("", "")) also clears stale mac_last_front.
        p2.mac_last_front = 4242
        p2.mac_last_front_app = ("OldApp", "com.old")
        with mock.patch.object(p2, "_mac_front_identity", return_value=("", "")):
            self.assertEqual(p2._verified_mac_last_front(), 0)
            self.assertEqual(p2.mac_last_front, 0)

        # deliver_to passes copied=True on refusal and skips pinned landing.check on Win32 too.
        p_del = pill()
        p_del.on_send = mock.Mock()
        p_del._handed_over = mock.Mock()
        p_del._remember_landing_failure = mock.Mock()
        p_del._clear_landing_failures = mock.Mock()
        p_del.pinned = 123
        with mock.patch.object(uc.sys, "platform", "win32"), \
                mock.patch.object(uc.landing, "check", return_value="not_pasted") as lcheck:
            p_del.deliver_to("hello", 123)
            lcheck.assert_not_called()
            p_del._handed_over.reset_mock()
            p_del.pinned = 0
            with mock.patch.object(uc, "_copy_to_clipboard"):
                problem = p_del.deliver_to("hello", 456)
            self.assertIn("not pasted", problem)
            self.assertTrue(p_del._handed_over.call_args.kwargs.get("copied"))

        # _diff_rows terminates even when a 2-char "x…" token exceeds narrow width.
        p_diff = pill()
        p_diff._panel_w = lambda: 60  # right - 26 = 8
        p_diff._diff_cache = None
        p_diff._refine_outcome = {"heard": "abcdef", "landed": "ghijkl"}
        p_diff._text_width = lambda text, _font: len(text) * 20
        rows = p_diff._diff_rows(3)
        self.assertTrue(rows)

        # Off-frame profile save on tk-backed pill.
        p3 = pill()
        p3.tk = object()
        p3._profile_save_lock = uc.threading.Lock()
        prof = mock.Mock(split_hint_seen=False)
        prof.save.side_effect = lambda: None
        p3.session.profile = prof
        with mock.patch.object(uc.threading, "Thread") as thread:
            p3._on_enter()
        thread.assert_called_once()
        prof.save.assert_not_called()

        # ScaledCanvas scale sync in _sync_monitor.
        p4 = pill(k=1.0)
        p4.paint = uc.paint.ScaledCanvas(Canvas(), 1.0)
        p4.winfo_screenwidth = lambda: 1920
        p4.winfo_screenheight = lambda: 1080
        with mock.patch.object(uc.paint, "scale_for", return_value=2.0):
            uc.CompactPill._sync_monitor(p4)
        self.assertEqual(p4.k, 2.0)
        self.assertEqual(p4.paint._k, 2.0)


if __name__ == "__main__":
    unittest.main()
