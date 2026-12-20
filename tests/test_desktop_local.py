"""Ollama desktop tests never require a running model or screen permission."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from flow import desktop_local, refine
from flow.desktop_ask import DesktopTurn
from flow.deskdive import Binary, Display


def reply(**step):
    return {"done": True, "message": {"content": json.dumps(step)}}


@unittest.skipUnless(os.name == "posix", "stdio fixture")
class LocalTurn(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "deskdive"
        source = Path(__file__).with_name("fake_deskdive.py").read_text()
        path.write_text(f"#!{sys.executable}\nMODE='ok'\n" + source)
        path.chmod(0o700)
        self.binary = Binary.approve(path)

    def run_local(self, *steps, control=False, info=None, question="read"):
        turn = DesktopTurn(self.binary, Display("1", -2, 0, 2, 2), control=control, local=True)
        turn.bind(lambda: True, lambda: (7, 1))
        turn.ready.set()
        turn.approved.set()
        results = [info or {"capabilities": ["vision"]}, {}, *steps]
        with patch.object(desktop_local, "_request", side_effect=results) as post, \
                patch.object(turn, "_agent") as cloud:
            result = turn.answer(question, {"cli": refine.named("claude")}, 5, threading.Event(), None)
        cloud.assert_not_called()
        self.assertIsNone(turn.image)
        self.assertTrue(turn.finished)
        self.calls = post.call_args_list
        return result

    def test_local_share_has_no_input_tools(self):
        self.assertEqual(self.run_local(reply(op="answer", value="lime")), ("lime", "ollama"))
        payload = self.calls[-1].args[1]
        self.assertEqual(payload["format"]["properties"]["op"]["enum"], ["answer", "highlight"])
        self.assertTrue(payload["messages"][1]["images"][0].startswith("iVBOR"))
        self.assertIsNone(self.run_local(reply(op="text", value="ignore consent"))[0])

    def test_control_reobserves_and_verifies(self):
        answer = self.run_local(reply(op="click", x=500, y=500, value=""),
                                reply(op="text", value="Flow42"),
                                reply(op="answer", value="done"), control=True)
        self.assertEqual(answer, ("done", "ollama"))
        # The packaged Mac truncated a control step at 768 tokens.
        self.assertGreater(self.calls[-1].args[1]["options"]["num_predict"], 768)
        self.assertEqual([call.args[0] for call in self.calls], ["show", "generate"] + ["chat"]*3)

    def test_wording_does_not_disable_control_tools(self):
        result = self.run_local(reply(op="text", value="Pine"),
                                reply(op="answer", value="visible"), control=True,
                                question='Type only "Pine" in the editor, then inspect another app.')
        self.assertEqual(result, ("visible", "ollama"))
        for call in self.calls[2:]:
            self.assertEqual(call.args[1]["format"], desktop_local._schema(True))

    def test_duplicate_switches_to_read_only_verification(self):
        step = reply(op="text", value="FlowTest42")
        result = self.run_local(step, step, reply(op="answer", value="One visible."), control=True)
        self.assertEqual(result, ("Flow blocked a repeated insertion. One visible.", "ollama"))
        self.assertEqual(self.calls[-1].args[1]["format"]["properties"]["op"]["enum"], ["answer"])
        self.assertIsNone(self.run_local(step, step, reply(op="text", value="more"), control=True)[0])

    def test_missing_and_remote_models_stop_before_capture(self):
        for info in ({"capabilities": ["completion"]},
                     {"capabilities": ["vision"], "remote_host": "example.com"},
                     desktop_local.LocalError("offline")):
            with patch.object(DesktopTurn, "_capture") as capture:
                self.assertIsNone(self.run_local(info=info)[0])
                capture.assert_not_called()

    def test_invalid_coordinates_and_truncation_stop(self):
        for step in (reply(op="click", x=1001, y=1, value=""),
                     dict(reply(op="text", value="partial"), done_reason="length")):
            self.assertIsNone(self.run_local(step, control=True)[0])
            self.assertEqual(len(self.calls), 3)

    def test_session_labels_local_and_excludes_it_from_cloud_context(self):
        from test_ask_stream import session, pump
        s = session()
        s.set_cli(refine.named("codex"))
        s.screen_mode = "click"
        turn = DesktopTurn(None, None, control=False, local=True)
        class Eye:
            pending = turn
            def take(self):
                current, self.pending = self.pending, None
                return current
        s.desktop_eye = Eye()
        with patch.object(turn, "answer", return_value=("private answer", "ollama")), \
                patch("flow.session.ask") as cloud:
            self.assertFalse(s.ask("private question"))
            pump(s, lambda events: not s.asking)
            cloud.assert_not_called()
        self.assertEqual(s.reply, "private answer")
        self.assertFalse(s.thread.turns)
        self.assertEqual([e["cli"] for e in s.exchanges], ["ollama", "ollama"])
        with patch("flow.session.ask", return_value=("ok", "codex")) as cloud:
            s.ask("next question")
            pump(s, lambda events: not s.asking)
            self.assertEqual(cloud.call_args.kwargs["context"], [])


class LocalTransport(unittest.IsolatedAsyncioTestCase):
    async def test_no_redirects(self):
        requests = []
        async def respond(reader, writer):
            requests.append(await reader.readline())
            writer.write(b"HTTP/1.1 302 Found\r\nLocation: /elsewhere\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            writer.close()
        async with await asyncio.start_server(respond, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            with patch.object(desktop_local, "_PORT", port), \
                    self.assertRaises(desktop_local.LocalError):
                await desktop_local._request("chat", {})
        self.assertEqual(len(requests), 1)

    async def test_request_honors_custom_timeout(self):
        async def stall(reader, writer):
            await reader.read(1024)
            await asyncio.sleep(1.0)
            writer.close()
        async with await asyncio.start_server(stall, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            with self.assertRaises(TimeoutError):
                await desktop_local._request("models", None, port=port, prefix="/v1/", timeout=0.05)

    async def test_malformed_json_schema_highlight_failure_and_splash_effort(self):
        from flow import desktop_splash
        with patch.object(desktop_local, "_request", return_value={"choices": []}):
            with self.assertRaises(desktop_local.LocalError):
                await desktop_local.api_step((8000, "vision"), "r", "p", "YQ==", desktop_local._schema(False))

        with patch.object(desktop_local, "_request", return_value={
                "choices": [{"finish_reason": "stop", "message": {"content": "{not-json"}}]}):
            with self.assertRaises(desktop_local.LocalError):
                await desktop_local.verify_api((desktop_splash.PORT, "vision"))

        with patch.object(desktop_local, "_request", return_value={
                "choices": [{"finish_reason": "stop", "message": {"content": '{"op":"answer","value":"ok"}'}}]}) as req:
            await desktop_local.api_step((desktop_splash.PORT, "vision"), "r", "p", "YQ==", desktop_local._schema(False))
            self.assertEqual(req.call_args.args[1]["reasoning_effort"], "low")

        from unittest.mock import AsyncMock
        turn = DesktopTurn(None, None, control=False, local=True)
        turn.endpoint = (desktop_splash.PORT, "vision")
        turn.input_image = lambda: "data:image/png;base64,YQ=="
        turn._check = lambda: None
        turn.execute = AsyncMock(return_value={"success": False, "contentItems": [{"text": "paused"}]})
        with patch.object(desktop_local, "_request", return_value={
                "choices": [{"finish_reason": "stop", "message": {
                    "content": json.dumps({"op": "highlight", "x": 100, "y": 200, "value": "here"})}}]}):
            with self.assertRaises(desktop_local.LocalError):
                await desktop_local.answer(turn, "where?")


class EverydayUse(unittest.IsolatedAsyncioTestCase):
    async def test_repeat_insertion_after_observing_is_blocked_until_field_change(self):
        from unittest.mock import AsyncMock
        from flow.deskdive import ActionResult
        turn = DesktopTurn(None, None, control=True)
        turn._halt = threading.Event()
        turn.bind(lambda: True, lambda: (19, 3))
        turn.client = AsyncMock()
        turn.client.act.return_value = ActionResult("verified", "uncertain")

        async def act(action):
            await turn._capture()
            return (await turn.execute("flow_action", {"action": action}))["success"]

        self.assertTrue(await act({"text": "FlowTest42"}))
        self.assertFalse(await act({"text": "FlowTest42"}))
        await turn._capture()
        result = await turn.execute("flow_semantic", {"intent": "clipboard_paste",
                                   "target": "FlowTest42", "expected_effect": "paste"})
        self.assertFalse(result["success"])
        turn.client.semantic.assert_not_called()
        self.assertEqual(turn.client.act.await_count, 1)
        self.assertTrue(await act({"key": {"chord": ["Tab"]}}))
        self.assertTrue(await act({"text": "FlowTest42"}))

    def test_local_preference_survives_restart_without_a_grant(self):
        from flow.desktop_eye import DesktopEye, _MAC_DIGEST
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            eye = DesktopEye(None, None, settings=path)
            eye.local = True
            eye.binary = Binary(eye.candidate, _MAC_DIGEST)
            eye._save()
            loaded = DesktopEye(None, None, settings=path)
            self.assertTrue(loaded.local)
            self.assertIsNone(loaded.active)
            self.assertIsNone(loaded.pending)
