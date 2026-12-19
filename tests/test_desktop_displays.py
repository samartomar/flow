"""Qualify Ask display selection with simulated Quartz and DeskDive responses."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from flow.desktop_eye import DesktopEye
from flow.desktop_mac import Rect, displays, layout
from flow.deskdive import DeskDive, DeskDiveError, Display


class SimulatedQuartz:
    def __init__(self):
        # ID 9 mirrors ID 1. It has no independent mode or bounds.
        self.active = [1, 2, 9]
        self.bounds = {1: Rect(0, 0, 2, 2), 2: Rect(-2, -1, 2, 2)}
        self.mode_widths = {1: 2, 2: 4}

    def CGGetActiveDisplayList(self, capacity, ids, count):
        for i, display in enumerate(self.active[:capacity]):
            ids[i] = display
        count._obj.value = min(capacity, len(self.active))
        return 0

    def CGDisplayIsMain(self, display):
        return display == 1

    def CGDisplayMirrorsDisplay(self, display):
        return 1 if display == 9 else 0

    def CGDisplayBounds(self, display):
        return self.bounds[display]

    def CGDisplayCopyDisplayMode(self, display):
        return display if display in self.mode_widths else None

    def CGDisplayModeGetWidth(self, mode):
        return 2

    def CGDisplayModeGetPixelWidth(self, mode):
        return self.mode_widths[mode]

    def CGDisplayModeRelease(self, mode):
        pass


class DisplayLayoutTests(unittest.TestCase):
    def test_mixed_scales_keep_left_and_upper_displays_at_negative_origins(self):
        displays = layout([
            ("4", False, Rect(1440, 0, 1920, 1080), 1),
            ("2", False, Rect(-1440, 0, 1440, 900), 2),
            ("1", True, Rect(0, 0, 1440, 900), 2),
            ("3", False, Rect(0, -900, 1440, 900), 1),
        ])
        self.assertCountEqual(displays, [
            Display("1", 0, 0, 2880, 1800),
            Display("2", -2880, 0, 2880, 1800),
            Display("3", 0, -900, 1440, 900),
            Display("4", 2880, 0, 1920, 1080),
        ])

    def test_half_pixels_round_away_from_zero_as_in_deskdive(self):
        displays = layout([
            ("1", True, Rect(0, 0, 1001, 901), 1.5),
            ("2", False, Rect(-1001, 0, 1001, 901), 1.5),
            ("3", False, Rect(0, -900.5, 1001, 900.5), 1),
        ])
        self.assertCountEqual(displays, [
            Display("1", 0, 0, 1502, 1352),
            Display("2", -1502, 0, 1502, 1352),
            Display("3", 0, -901, 1001, 901),
        ])

    def test_a_scale_below_one_keeps_the_following_origin_as_in_deskdive(self):
        self.assertEqual(layout([
            ("1", True, Rect(0, 0, 100, 100), .75),
            ("2", False, Rect(100, 0, 100, 100), 1),
        ]), [Display("1", 0, 0, 75, 75), Display("2", 100, 0, 100, 100)])

    def test_enumeration_skips_mirrors_and_rejects_a_partial_layout(self):
        quartz = SimulatedQuartz()
        with patch("flow.desktop_mac._graphics", return_value=quartz):
            self.assertEqual(displays(), [Display("1", 0, 0, 2, 2), Display("2", -4, -1, 4, 4)])
            del quartz.mode_widths[2]
            with self.assertRaisesRegex(DeskDiveError, "Display disconnected"):
                displays()
            quartz.active.remove(2)
            self.assertEqual(displays(), [Display("1", 0, 0, 2, 2)])


class DisplayTargetTests(unittest.IsolatedAsyncioTestCase):
    async def test_ask_uses_selected_display_and_stops_dispatch_after_unplug(self):
        quartz = SimulatedQuartz()
        with TemporaryDirectory() as root:
            path = Path(root) / "deskdive"
            session = Mock(asking=False, screen_mode="click")
            eye = DesktopEye(session, Mock(winfo_children=Mock(return_value=[])),
                             settings=path.with_suffix(".json"), candidate=path)
        eye.binary = Mock()
        eye.local = True
        bar = Mock(winfo_screenwidth=Mock(return_value=1920),
                   winfo_screenheight=Mock(return_value=1080))
        with (patch("flow.desktop_mac._graphics", return_value=quartz),
              patch("flow.desktop_mac.focus", return_value=(700, 10))):
            selected = next(d for d in displays() if d.id == "2")
            with (patch("flow.desktop_eye.tk.Toplevel", return_value=bar),
                  patch("flow.desktop_eye.ttk.Label"), patch("flow.desktop_eye.ttk.Button")):
                eye.arm(selected, control=True)
            turn = eye.take()
            self.addCleanup(eye.stop)
            turn._halt = Event()
            turn.client = DeskDive(eye.binary, turn.display, control=True)
            turn.client._session = "test-session"
            turn.client.version = "0.4.0"

            envelope = dict(session_id="test-session", generation_id=1, command_id="left-screen",
                            observation_id=1, scene_revision=0, seq=1)
            bounds = dict(x=-4, y=-1, width=4, height=4)
            primary = dict(x=0, y=0, width=2, height=2)
            meta = dict(bounds=bounds, width=2, height=2, envelope=envelope, observation_id=1,
                        monitors=[dict(id="1", bounds=primary), dict(id="2", bounds=bounds)])
            image = dict(type="image", mimeType="image/png", data=(
                "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAC0lEQVR4nGNgQAcAABIAAXfx+gAAAAAASUVORK5CYII="))
            observation = dict(content=[dict(type="text", text=json.dumps(meta)), image])
            state = dict(structuredContent=dict(state="ready", session_id="test-session", scene_revision=0))
            clicked = dict(structuredContent=dict(status="executed"))
            rpc = AsyncMock(side_effect=[observation, state, clicked, observation])
            action = {"click": {"target": {"point": {"x": .75, "y": .25}}, "button": "left", "count": 1}}
            with patch.object(turn.client, "_rpc", rpc):
                self.assertTrue((await turn.execute("flow_observe", {}))["success"])
                quartz.active.reverse()
                self.assertTrue((await turn.execute("flow_action", {"action": action}))["success"])
                self.assertTrue((await turn.execute("flow_observe", {}))["success"])
                quartz.active.remove(2)
                with self.assertRaisesRegex(DeskDiveError, "sharing stopped"):
                    await turn.execute("flow_action", {"action": action})
            observe = call("tools/call", dict(name="desktop_observe",
                           arguments=dict(monitor_id="2", max_size=[1600, 1600])), 10)
            self.assertEqual(rpc.await_args_list, [
                observe,
                call("tools/call", dict(name="session_status", arguments={}), 2),
                call("tools/call", dict(name="desktop_act", arguments=dict(envelope=envelope, action=action)), 30),
                observe,
            ])
            self.assertTrue(turn.cancelled.is_set())
