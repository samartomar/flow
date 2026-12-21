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
                                   ("clipboard_paste", "text\r"),
                                   ("open_url", "https://127.0.0.1/"),
                                   ("open_url", "https://[::1]/"),
                                   ("open_url", "https://[::ffff:127.0.0.1]/"),
                                   ("open_url", "https://169.254.169.254/latest/meta-data"),
                                   ("open_url", "https://10.0.0.1/"),
                                   ("open_url", "https://192.168.1.1/"),
                                   ("open_url", "https://0.0.0.0/"),
                                   ("open_url", "https://localhost/admin"),
                                   ("open_url", "https://myhost.local/"),
                                   ("open_url", "https://example.com/" + "a" * 500)]:
                with self.subTest(intent=intent, target=target), self.assertRaises(DeskDiveError):
                    await client.semantic(image, intent, target, "focus")
            self.assertEqual((await client.act(image, {"text": "valid"})).status, "verified")
            with unittest.mock.patch.object(client, "_submit", return_value=unittest.mock.Mock(status="reviewing")) as submit:
                res = await client.semantic(image, "open_url", "https://example.com/docs", "opened")
            self.assertEqual(res.status, "reviewing")
            submit.assert_awaited_once()

    async def test_decode_preserves_jpeg_bytes_and_ignores_notifications(self):
        import base64
        import json
        from unittest.mock import patch
        from flow.deskdive import _decode

        # Minimal valid 2x2 SOF0 JPEG header/EOI frame
        sof0 = bytes([0xFF, 0xC0, 0x00, 0x0B, 8, 0, 2, 0, 2, 1, 1, 0x11, 0])
        jpeg = b"\xff\xd8" + sof0 + b"\xff\xd9"
        envelope = dict(session_id="s1", generation_id=1, command_id="c1",
                        observation_id=1, scene_revision=0, seq=1)
        bounds = dict(x=-2, y=0, width=2, height=2)
        meta = dict(bounds=bounds, width=2, height=2, observation_id=1, envelope=envelope,
                    monitors=[dict(id="1", bounds=bounds)])
        result = dict(content=[dict(type="text", text=json.dumps(meta)),
                               dict(type="image", mimeType="image/jpeg",
                                    data=base64.b64encode(jpeg).decode())])
        with patch("flow.desktop_mac.jpeg_png") as transcode:
            obs, _ = _decode(result, Display("1", -2, 0, 2, 2), "s1", "0.4.1")
            transcode.assert_not_called()
            self.assertEqual((obs.mime, obs.data), ("image/jpeg", jpeg))
            transcode.return_value = b"\x89PNG-lazy"
            self.assertEqual(obs.png, b"\x89PNG-lazy")
            transcode.assert_called_once_with(jpeg, 2, 2)

        client = DeskDive(self.peer("ok"), Display("1", -2, 0, 2, 2))
        lines = [
            b'{"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n',
            b'{"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n',
            b"",
        ]
        class FakeStdout:
            async def readline(self):
                return lines.pop(0)
            async def read(self, _n):
                return b""
        class FakeProc:
            pid = 999999
            stdout = FakeStdout()
        client._proc = FakeProc()
        fut = asyncio.get_running_loop().create_future()
        client._pending[1] = fut
        client._closed = True
        await client._read()
        self.assertEqual(fut.result(), {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}})

    async def test_binary_approve_rejects_symlinks_and_writable_permissions(self):
        binary = self.peer()
        link = binary.path.with_name("deskdive-link")
        link.symlink_to(binary.path)
        with self.assertRaises(DeskDiveError):
            Binary.approve(link)
        binary.path.chmod(0o722)
        with self.assertRaises(DeskDiveError):
            Binary.approve(binary.path)
        binary.path.chmod(0o700)
        # Tampering after approval fails DeskDive._open() ownership/hash check.
        binary.path.write_text("#!/bin/sh\n")
        binary.path.chmod(0o700)
        with self.assertRaises(DeskDiveError):
            await DeskDive(binary, Display("1", -2, 0, 2, 2))._open()
