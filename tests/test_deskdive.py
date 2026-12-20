"""Exercise the public client against a separate stdio peer. No desktop required."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest

from flow.deskdive import Binary, DeskDive, DeskDiveError, Display


@unittest.skipUnless(os.name == "posix", "macOS client")
class DeskDiveTests(unittest.IsolatedAsyncioTestCase):
    def peer(self, mode="ok"):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "deskdive"
        source = Path(__file__).with_name("fake_deskdive.py").read_text()
        path.write_text(f"#!{sys.executable}\nMODE = {mode!r}\n" + source)
        path.chmod(0o700)
        return Binary.approve(path)

    async def test_v4_observation_contract(self):
        self.assertEqual(await self.peer("v4").check(), "0.4.0")
        self.assertEqual(await self.peer("v41").check(), "0.4.1")

    async def test_check_requires_approved_bytes_and_clean_environment(self):
        binary = self.peer()
        self.assertEqual(await binary.check(), "0.3.0")
        binary.path.write_text("replaced")
        with self.assertRaises(DeskDiveError):
            await binary.check()

    async def test_one_share_scopes_the_image_and_never_grants_control(self):
        async with DeskDive(self.peer(), Display("1", -2, 0, 2, 2)) as client:
            image = await client.observe()
            self.assertEqual((image.width, image.height), (2, 2))
            self.assertTrue(image.png.startswith(b"\x89PNG"))
            with self.assertRaises(DeskDiveError):
                await client.act(image, {"text": "x"})
            await client.annotate(image, [{"circle": {"center": {"x": .5, "y": .5}, "radius_px": 8}}])
            await client.clear()
            with self.assertRaises(DeskDiveError):
                await client.observe()

    async def test_control_consumes_one_observation_per_action(self):
        async with DeskDive(self.peer(), Display("1", -2, 0, 2, 2), control=True) as client:
            first = await client.observe()
            current = await client.observe()
            with self.assertRaises(DeskDiveError):
                await client.act(first, {"text": "x"})
            result = await client.act(current, {"text": "x"})
            self.assertEqual((result.status, result.verdict), ("verified", "uncertain"))
            with self.assertRaises(DeskDiveError):
                await client.act(current, {"text": "x"})
            result = await client.semantic(await client.observe(), "focus_window", "Test", "focused")
            self.assertEqual(result.status, "reviewing")
            with self.assertRaises(DeskDiveError):
                await client.resume()

    async def test_rejects_changed_contract_and_invalid_transport(self):
        for mode in ("version", "schema", "wrong_id", "malformed", "oversized", "exit"):
            with self.subTest(mode=mode), self.assertRaises(DeskDiveError):
                await asyncio.wait_for(self.peer(mode).check(), 4)

    async def test_image_validation_fails_closed(self):
        for mode in ("wrong_monitor", "wrong_bounds", "huge", "corrupt", "foreign", "aspect"):
            async with DeskDive(self.peer(mode), Display("1", -2, 0, 2, 2)) as client:
                with self.subTest(mode=mode), self.assertRaises(DeskDiveError):
                    await client.observe()
                with self.assertRaises(DeskDiveError):
                    await client.observe()

    async def test_stop_preempts_wait_and_discards_late_success(self):
        async with DeskDive(self.peer("wait"), Display("1", -2, 0, 2, 2), control=True) as client:
            image = await client.observe()
            pending = asyncio.create_task(client.act(image, {"wait": {"secs": 4, "nanos": 0}}))
            await asyncio.sleep(.05)
            self.assertFalse(pending.done())
            await asyncio.wait_for(client.stop(), 2)
            with self.assertRaises(DeskDiveError):
                await pending

    async def test_editing_between_observation_and_dispatch_blocks_input(self):
        async with DeskDive(self.peer("editing"), Display("1", -2, 0, 2, 2), control=True) as client:
            image = await client.observe()
            with self.assertRaisesRegex(DeskDiveError, "suspended"):
                await client.act(image, {"text": "no"})
            with self.assertRaisesRegex(DeskDiveError, "fresh"):
                await client.act(image, {"text": "no"})

    async def test_only_control_can_resume_after_pause(self):
        async with DeskDive(self.peer("pause"), Display("1", -2, 0, 2, 2), control=True) as client:
            image = await client.observe()
            self.assertEqual(await client.status(), "paused")
            await client.resume()
            self.assertEqual(await client.status(), "running")
            with self.assertRaises(DeskDiveError):
                await client.act(image, {"text": "x"})

    async def test_hung_peer_is_reaped_on_cancel(self):
        async with DeskDive(self.peer("hang"), Display("1", -2, 0, 2, 2)) as client:
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(client.observe(), .1)
            with self.assertRaises(DeskDiveError):
                await client.status()

    async def test_recovery_only_removes_empty_abandoned_session_homes(self):
        with tempfile.TemporaryDirectory() as root:
            previous = tempfile.tempdir
            tempfile.tempdir = root
            try:
                stale = Path(root) / "flow-desktop-2147483647-dead1234"
                active = Path(root) / f"flow-desktop-{os.getpid()}-live1234"
                other = Path(root) / "flow-desktop-2147483647-data1234"
                for folder in (stale, active, other):
                    folder.mkdir(mode=0o700)
                (other / "unrelated").touch()
                await self.peer().check()
                self.assertFalse(stale.exists())
                self.assertTrue(active.exists())
                self.assertTrue((other / "unrelated").exists())
            finally:
                tempfile.tempdir = previous

    async def test_no_display_means_no_capture_and_paths_must_be_absolute(self):
        with self.assertRaises(DeskDiveError):
            Binary.approve(Path("deskdive"))
        async with DeskDive(self.peer()) as client:
            with self.assertRaises(DeskDiveError):
                await client.observe()

    async def test_invalid_action_does_not_reach_the_desktop(self):
        async with DeskDive(self.peer(), Display("1", -2, 0, 2, 2), control=True) as client:
            image = await client.observe()
            with self.assertRaises(DeskDiveError):
                await client.act(image, {"unknown": {}})
            with self.assertRaises(DeskDiveError):
                await client.act(image, {"click": {"target": {"point": {"x": 2, "y": .5}},
                                                   "button": "left", "count": 1}})

    async def test_rejects_ambiguous_input_and_unbounded_operations_before_rpc(self):
        async with DeskDive(self.peer(), Display("1", -2, 0, 2, 2), control=True) as client:
            image = await client.observe()
            for action in [{"circle": {"center": {"x": .5, "y": .5}, "radius_px": 8}},
                           {"text": "one\ntwo"}, {"wait": {"secs": 300, "nanos": 0}},
                           {"key": {"chord": ["Tab"], "extra": True}},
                           {"scroll": {"target": {"query": "x"}, "delta": 2**40}},
                           {"click": {"target": {"query": "x"}, "button": "left", "count": 255}}]:
                with self.subTest(action=action), self.assertRaises(DeskDiveError):
                    await client.act(image, action)
            for intent, target in [("unknown", "x"), ("open_url", "file:///tmp/test"),
                                   ("open_url", "https://a:b@example.com"), ("launch_app", "-a"),
                                   ("clipboard_paste", "text\r")]:
                with self.subTest(intent=intent), self.assertRaises(DeskDiveError):
                    await client.semantic(image, intent, target, "focus")
            self.assertEqual((await client.act(image, {"text": "valid"})).status, "verified")
