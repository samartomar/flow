import http.client
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

from flow.desktop_eye import DesktopEye, _MAC_DIGEST
from flow.desktop_voice import FlowVoice
from flow.deskdive import Binary


def clip(rate=16000):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", ""))
        f.writeframes(b"\x00\x40" * 1600)
    return (b'--xyz\r\nContent-Disposition: form-data; name="model"\r\n\r\nwhisper-1\r\n'
            b'--xyz\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
            b'Content-Type: audio/wav\r\n\r\n' + stream.getvalue() + b"\r\n--xyz--\r\n")


class Voice(unittest.TestCase):
    def setUp(self):
        self.session = Mock(screen_mode="click")
        self.session.post.side_effect = lambda cb: cb()
        self.session.speaker.speaking = False
        from flow.session import DecodeWorker
        self.session.asr.desktop_text.return_value = "hello"
        self.session.worker = DecodeWorker(self.session.asr)
        self.addCleanup(self.session.worker.close)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "prefs"
        self.eye = DesktopEye(self.session, None, settings=self.path)
        self.eye.binary = Binary(Path(folder.name) / "DeskDive", _MAC_DIGEST)
        self.eye.candidate = self.eye.binary.path
        self.eye.native_enabled = self.eye.ready = True
        self.eye.flow_voice = self.eye.talkback = True

    def post(self, data, path=None):
        conn = http.client.HTTPConnection(*self.voice.server_address, timeout=2)
        try:
            conn.request("POST", path or self.voice.route, data,
                         {"Content-Type": "multipart/form-data; boundary=xyz"})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_cpu_route_forwards_even_during_playback(self):
        self.voice = FlowVoice(self.session)
        self.addCleanup(self.voice.close)
        self.assertEqual(self.post(clip(), "/v1/audio/transcriptions")[0], 403)
        self.assertEqual(self.post(clip(8000))[0], 400)
        self.assertEqual(self.post(b"bad")[0], 400)
        self.assertEqual(json.loads(self.post(clip())[1]), {"text": "hello"})
        samples, = self.session.asr.desktop_text.call_args.args
        self.assertEqual(len(samples), 1600)
        self.assertEqual(samples[0], 0.5)
        self.session.speaker.speaking = True
        self.assertEqual(json.loads(self.post(clip())[1]), {"text": "hello"})
        self.assertEqual(self.session.asr.desktop_text.call_count, 2)
        self.assertEqual(self.session.worker.results(), [])

    def test_saved_choice_and_shutdown(self):
        self.eye._save()
        restored = DesktopEye(self.session, None, settings=self.path)
        self.assertTrue(restored.flow_voice and restored.talkback)
        self.assertIsNone(restored.speech_port)
        with patch("flow.desktop_eye.verified_binary"), patch("flow.desktop_voice.FlowVoice") as start, \
                patch.object(self.eye.native, "launch") as launch:
            self.eye.open_desktop(Mock())
            self.assertEqual(launch.call_args.args[2], start.return_value.endpoint)
            launch.call_args.kwargs["warning"]("error")
            self.session.speaker.say.assert_not_called()
            launch.call_args.args[3]("answer")
            self.session.speaker.say.assert_called_once_with("answer")
            launch.call_args.args[4](0)
            start.return_value.close.assert_called_once()

    def test_launch_error_closes_voice(self):
        with patch("flow.desktop_eye.verified_binary"), patch("flow.desktop_voice.FlowVoice") as start, \
                patch.object(self.eye.native, "launch", side_effect=OSError):
            self.eye.open_desktop(Mock())
            start.return_value.close.assert_called_once()

    def test_exit_interrupts_only_the_current_desktop_reply(self):
        self.eye.flow_voice = False
        with patch("flow.desktop_eye.verified_binary"), patch.object(self.eye.native, "launch") as launch:
            self.eye.open_desktop(Mock())
            reply, finish = launch.call_args.args[3:]
            reply("long answer")
            finish(0)
            self.session.speaker.stop.assert_called_once()
            self.eye.open_desktop(Mock())
            reply, finish = launch.call_args.args[3:]
            reply("another answer")
            self.session.speaker.playback_id = object()  # Ask replaced the reply
            finish(0)
            self.session.speaker.stop.assert_called_once()

    def test_hud_stop_interrupts_before_exit_and_discards_late_text(self):
        self.eye.flow_voice = False
        with patch("flow.desktop_eye.verified_binary"), patch.object(self.eye.native, "launch") as launch:
            self.eye.open_desktop(Mock())
            reply, finish = launch.call_args.args[3:]
            reply("long answer")
            launch.call_args.kwargs["interrupt"](True)
            self.session.speaker.stop.assert_called_once()
            reply("buffered tail")
            finish(0)
            self.session.speaker.stop.assert_called_once()
            self.session.speaker.say.assert_called_once_with("long answer")

    def test_pause_interrupts_talkback_and_next_turn_can_speak(self):
        self.eye.flow_voice = False
        with patch("flow.desktop_eye.verified_binary"), patch.object(self.eye.native, "launch") as launch:
            self.eye.open_desktop(Mock())
            reply, finish = launch.call_args.args[3:]
            reply("long answer")
            launch.call_args.kwargs["interrupt"](False)
            self.session.speaker.stop.assert_called_once()
            reply("next turn")
            self.session.speaker.say.assert_called_with("next turn")
            finish(0)

    def test_exit_drops_queued_and_late_speech(self):
        queue = []
        self.session.post.side_effect = queue.append
        self.eye.flow_voice = False
        with patch("flow.desktop_eye.verified_binary"), patch.object(self.eye.native, "launch") as launch:
            self.eye.open_desktop(Mock())
            reply, finish = launch.call_args.args[3:]
            reply("queued")
            finish(0)
            reply("late")
            for callback in queue:
                callback()
            self.session.speaker.say.assert_not_called()

    def test_failed_clip_keeps_listener_alive_for_the_next_request(self):
        self.voice = FlowVoice(self.session)
        self.addCleanup(self.voice.close)
        self.voice.notice = Mock()
        self.session.asr.desktop_text.side_effect = [RuntimeError("private"), "second question"]
        status, body = self.post(clip())
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"text": ""})
        self.voice.notice.assert_called_once()
        self.assertNotIn("private", str(self.voice.notice.call_args))
        self.assertEqual(json.loads(self.post(clip())[1]), {"text": "second question"})

    def test_speaker_acknowledges_completion_and_respects_replacement(self):
        import threading
        done = threading.Event()
        self.eye.flow_voice = False
        self.session.speaker.speaking = True
        with patch("flow.desktop_eye.verified_binary"), patch.object(self.eye.native, "launch") as launch:
            self.eye.open_desktop(Mock())
            self.assertTrue(launch.call_args.kwargs["talkback"])
            reply, finish = launch.call_args.args[3:]
            reply("one reply", done.set)
            self.assertFalse(done.wait(0.1))
            self.session.speaker.playback_id = object()
            self.assertTrue(done.wait(2))
            finish(0)
            self.session.speaker.stop.assert_not_called()

    def test_native_reply_frames_preserve_multiline_text(self):
        from flow.desktop_native import _playback_events
        payload = {"say": 'first\n{"stop":7}\nlast', "id": 7}
        data = json.dumps(payload).encode() + b'\nnot json\n{"id":"x","say":"bad"}\n{"stop":7}\n'
        self.assertEqual(list(_playback_events(io.BytesIO(data))), [payload, {"stop": 7}])

    def test_rejects_non_loopback_host_header(self):
        self.voice = FlowVoice(self.session)
        self.addCleanup(self.voice.close)
        conn = http.client.HTTPConnection(*self.voice.server_address, timeout=2)
        try:
            conn.request("POST", self.voice.route, clip(),
                         {"Host": "evil.example.com:80",
                          "Content-Type": "multipart/form-data; boundary=xyz"})
            self.assertEqual(conn.getresponse().status, 403)
        finally:
            conn.close()

    def test_desktop_local_rejects_privileged_port_and_checks_custom_ollama_metadata(self):
        import asyncio
        from flow import desktop_local

        async def run():
            for bad_port in (80, 1023, True, "11434"):
                with self.assertRaises(desktop_local.LocalError):
                    await desktop_local._request("models", None, port=bad_port)

            calls = []

            async def fake_req(path, payload, *, port=None, prefix="/api/", timeout=120):
                calls.append((path, port, prefix))
                if path == "models":
                    return {"data": [{"id": "qwen3-vl:30b", "owned_by": "library"},
                                     {"id": "text-only", "owned_by": "library"}]}
                if path == "show":
                    caps = ["vision"] if payload["model"] == "qwen3-vl:30b" else []
                    return {"capabilities": caps}
                return {"choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}

            with patch.object(desktop_local, "_request", side_effect=fake_req):
                found = await desktop_local.discover(11435)
                self.assertEqual(found, ["qwen3-vl:30b"])
                await desktop_local.api_step((11435, "qwen3-vl:30b"), "r", "p", "YQ==", desktop_local._schema(False))
            self.assertIn(("show", 11435, "/api/"), calls)

        asyncio.run(run())
