from __future__ import annotations

import ctypes
import subprocess
import sys
import unittest
from unittest import mock

from flow import mic_volume
from test_history import Pumped


class MicVolumeMacTests(unittest.TestCase):
    def test_mac_get_volume_parses_and_clamps(self):
        done = subprocess.CompletedProcess([], 0, stdout="44\n", stderr="")
        with mock.patch("flow.mic_volume.subprocess.run", return_value=done) as run:
            self.assertEqual(mic_volume._mac_get_volume(), 44)
        self.assertEqual(run.call_args.args[0][0], "/usr/bin/osascript")

        over = subprocess.CompletedProcess([], 0, stdout="130\n", stderr="")
        with mock.patch("flow.mic_volume.subprocess.run", return_value=over):
            self.assertEqual(mic_volume._mac_get_volume(), 100)

        missing = subprocess.CompletedProcess([], 0, stdout="missing value\n", stderr="")
        with mock.patch("flow.mic_volume.subprocess.run", return_value=missing):
            self.assertIsNone(mic_volume._mac_get_volume())

        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="err")
        with mock.patch("flow.mic_volume.subprocess.run", return_value=failed):
            self.assertIsNone(mic_volume._mac_get_volume())

    def test_mac_set_volume_validates_and_handles_errors(self):
        with mock.patch(
            "flow.mic_volume.subprocess.run",
            side_effect=[
                subprocess.CompletedProcess([], 0, stdout="", stderr=""),
                subprocess.CompletedProcess([], 0, stdout="80\n", stderr=""),
            ],
        ) as run:
            ok, actual, err = mic_volume._mac_set_volume(80)
        self.assertEqual((ok, actual, err), (True, 80, ""))
        self.assertIn("80", run.call_args_list[0].args[0][2])

        with mock.patch(
            "flow.mic_volume.subprocess.run",
            side_effect=subprocess.TimeoutExpired("/usr/bin/osascript", 2.0),
        ):
            ok, actual, err = mic_volume._mac_set_volume(75)
        self.assertFalse(ok)
        self.assertIsNone(actual)
        self.assertIn("Timed out", err)

        with mock.patch(
            "flow.mic_volume.subprocess.run",
            return_value=subprocess.CompletedProcess([], 1, stdout="", stderr="denied"),
        ):
            ok, actual, err = mic_volume._mac_set_volume(75)
        self.assertEqual((ok, actual, err), (False, None, "denied"))


class MicVolumeWindowsTests(unittest.TestCase):
    def test_guid_binary_layout(self):
        self.assertEqual(ctypes.sizeof(mic_volume._GUID), 16)
        self.assertEqual(mic_volume._CLSID_MM_DEVICE_ENUMERATOR.Data1, 0xBCDE0395)
        self.assertEqual(mic_volume._CLSID_MM_DEVICE_ENUMERATOR.Data2, 0xE52F)
        self.assertEqual(mic_volume._CLSID_MM_DEVICE_ENUMERATOR.Data3, 0x467C)
        self.assertEqual(
            bytes(mic_volume._CLSID_MM_DEVICE_ENUMERATOR.Data4),
            bytes((0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E)),
        )
        self.assertEqual(mic_volume._IID_IMM_DEVICE_ENUMERATOR.Data1, 0xA95664D2)
        self.assertEqual(mic_volume._IID_IAUDIO_ENDPOINT_VOLUME.Data1, 0x5CDF2C82)

    def test_win_get_and_set_volume_with_mocked_endpoint(self):
        state = {"scalar": 0.44, "muted": 1}

        def fake_vtable_call(com_ptr, slot, restype, *argtypes):
            if slot == mic_volume._SLOT_ENDPOINT_GET_MASTER_SCALAR:
                def getter(_ptr, out_ptr):
                    out_ptr._obj.value = state["scalar"]
                    return 0
                return getter
            if slot == mic_volume._SLOT_ENDPOINT_SET_MASTER_SCALAR:
                def setter(_ptr, level, _ctx):
                    state["scalar"] = float(level.value)
                    return 0
                return setter
            if slot == mic_volume._SLOT_ENDPOINT_SET_MUTE:
                def set_mute(_ptr, muted, _ctx):
                    state["muted"] = int(muted)
                    return 0
                return set_mute
            raise AssertionError(f"unexpected slot {slot}")

        def fake_with_endpoint(fn):
            return fn(ctypes.c_void_p(1)), 0

        with (
            mock.patch("flow.mic_volume._with_win_endpoint", side_effect=fake_with_endpoint),
            mock.patch("flow.mic_volume._vtable_call", side_effect=fake_vtable_call),
        ):
            self.assertEqual(mic_volume._win_get_volume(), 44)
            ok, actual, err = mic_volume._win_set_volume(80)
            self.assertEqual((ok, actual, err), (True, 80, ""))
            self.assertAlmostEqual(state["scalar"], 0.80, places=3)
            self.assertEqual(state["muted"], 0)

    def test_win_get_volume_handles_missing_endpoint(self):
        with mock.patch("flow.mic_volume._with_win_endpoint", return_value=(None, -2147023728)):
            self.assertIsNone(mic_volume._win_get_volume())

    def test_win_set_volume_reports_com_error(self):
        with mock.patch("flow.mic_volume._with_win_endpoint", return_value=(None, -2147024891)):
            ok, actual, err = mic_volume._win_set_volume(80)
        self.assertFalse(ok)
        self.assertIsNone(actual)
        self.assertIn("0x80070005", err)

    def test_get_input_volume_smoke_never_raises(self):
        result = mic_volume.get_input_volume()
        if result is not None:
            self.assertIsInstance(result, int)
            self.assertTrue(0 <= result <= 100)


class MicVolumeApiTests(unittest.TestCase):
    def test_validation_rejects_bad_types(self):
        for bad in ("50", True, False, 50.5, None):
            ok, actual, _err = mic_volume.set_input_volume(bad)  # type: ignore[arg-type]
            self.assertFalse(ok)
            self.assertIsNone(actual)

    def test_settings_endpoint_exposes_and_updates_input_volume(self):
        app = Pumped(self)
        with mock.patch("flow.mic_volume.get_input_volume", return_value=44):
            status, body = app.call("/api/settings", method="GET")
        self.assertEqual(status, 200)
        self.assertEqual(body["mic"]["input_volume"], 44)

        for invalid in ("80", True, -1, 101, 50.5):
            status, body = app.call("/api/settings/mic-volume", {"volume": invalid})
            self.assertEqual(status, 400)
            self.assertIn("error", body)

        with mock.patch("flow.mic_volume.set_input_volume", return_value=(True, 80, "")) as setter:
            status, body = app.call("/api/settings/mic-volume", {"volume": 80})
        self.assertEqual(status, 200)
        self.assertEqual(body, {"volume": 80})
        setter.assert_called_once_with(80)

        with mock.patch("flow.mic_volume.set_input_volume", return_value=(False, None, "no mic")):
            status, body = app.call("/api/settings/mic-volume", {"volume": 80})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "no mic")

    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_unsupported_platform_returns_none(self):
        with mock.patch("flow.mic_volume.sys.platform", "linux"):
            self.assertIsNone(mic_volume.get_input_volume())
            self.assertFalse(mic_volume.set_input_volume(50)[0])


if __name__ == "__main__":
    unittest.main()
