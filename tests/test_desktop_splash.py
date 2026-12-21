import io
import os
from pathlib import Path
import threading
import tomllib
import unittest
from unittest.mock import Mock, patch

from flow.desktop_native import NativeSession
from flow.desktop_eye import DesktopEye
from flow.parakeet import ParakeetGpuTranscriber


class DirectLaunch(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "Mac desktop transport")
    def test_native_process_gets_both_servers_directly(self):
        done = threading.Event()
        reader, writer = os.pipe()
        child = Mock(stdout=os.fdopen(reader, "rb"), stderr=io.BytesIO())
        with patch("flow.desktop_native.subprocess.Popen", return_value=child) as popen:
            try:
                NativeSession().launch(Mock(path="deskdive"), (18870, "Qwen"), 54001,
                                       Mock(), lambda status: done.set())
                config = Path(popen.call_args.args[0][-1])
                profiles = tomllib.loads(config.read_text())["profiles"]
                self.assertEqual(profiles["local"]["endpoint"], "http://127.0.0.1:18870/v1")
                self.assertEqual(profiles["voice"]["endpoint"], "http://127.0.0.1:54001/v1")
            finally:
                os.close(writer)
                self.assertTrue(done.wait(3))

    def test_live_parakeet_port_is_resolved_on_each_launch(self):
        asr = Mock(spec=ParakeetGpuTranscriber)
        asr.transcription_port.side_effect = [51001, 52002]
        eye = DesktopEye(Mock(screen_mode="click", asr=asr), None, settings=Path("/missing"))
        eye.flow_voice = eye.native_enabled = eye.ready = True
        eye.binary = Mock()
        with patch("flow.desktop_eye.verified_binary"), patch.object(eye.native, "launch") as launch:
            for port in (51001, 52002):
                eye.open_desktop(Mock())
                self.assertEqual(launch.call_args.args[2], port)

    def test_profile_sets_reasoning_effort_for_splash_port_8000(self):
        from flow import desktop_native, desktop_splash

        parsed = tomllib.loads(desktop_native.profile((desktop_splash.PORT, desktop_splash.MODEL)))
        self.assertEqual(parsed["profiles"]["local"]["reasoning_effort"], "high")
