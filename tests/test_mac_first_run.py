"""Mac parity slice 4: Home's first run asks for the Mac's permissions, and Home opens
in Flow.app's own window rather than a browser."""

from __future__ import annotations

import io
import unittest
from pathlib import Path
from unittest import mock

from flow import mac_app

ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / "flow" / "home" / "static" / "start.js").read_text(encoding="utf-8")
APP = (ROOT / "native" / "flow_app.swift").read_text(encoding="utf-8")


class TheAccessLine(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, mac_app, "current", None)

    def test_it_is_kept_by_the_link_and_not_handed_to_the_pill(self):
        link = mac_app.Link(stdin=io.StringIO("access on off ask\nopen-home\n"),
                            stdout=io.StringIO())
        link._read()
        self.assertEqual(link.access, {"mic": "on", "listen": "off", "ax": "ask"})
        self.assertEqual(link.commands.get_nowait(), "open-home")
        self.assertTrue(link.commands.empty())

    def test_a_malformed_one_changes_nothing(self):
        link = mac_app.Link(stdin=io.StringIO(), stdout=io.StringIO())
        for line in ("access on", "access on on maybe", "access on on on on"):
            with self.subTest(line=line):
                self.assertFalse(link.heard_access(line))
        self.assertIsNone(link.access)

    def test_start_makes_it_the_current_link(self):
        link = mac_app.Link(stdin=io.StringIO(), stdout=io.StringIO())
        link.start()
        self.assertIs(mac_app.current, link)

    def test_flow_app_sends_it_and_answers_asks(self):
        self.assertIn('"access \\(word(micAccess())) \\(word(listenAccess())) \\(word(axAccess()))"', APP)
        for verb in ('case "home":', 'case "home-close":', 'case "ask":', 'case "relaunch":'):
            self.assertIn(verb, APP)


class HomeInFlowApp(unittest.TestCase):
    def make(self):
        from flow.home import Home

        home = Home.__new__(Home)
        home._opened_window = False
        home._navigate = None
        server = mock.Mock(origin="http://127.0.0.1:5", token="t", window_query="w=1",
                           window_title="Flow Home", issue_auth_code=mock.Mock(return_value="c"))
        home.server = lambda: server
        return home

    def test_it_opens_in_the_apps_window_not_a_browser(self):
        home = self.make()
        out = io.StringIO()
        link = mac_app.Link(stdin=io.StringIO(), stdout=out)
        from flow.home import window

        with mock.patch.object(mac_app, "current", link), \
                mock.patch.object(window, "launch") as launch:
            self.assertEqual(home.open("settings"), "")
            self.assertEqual(home.open("history"), "")
        launch.assert_not_called()
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "@flow-app home http://127.0.0.1:5/?w=1#code=c&page=settings")
        self.assertEqual(len(lines), 2)
        self.assertEqual(home.take_navigate(), "history")

    def test_elsewhere_it_is_the_browser_as_before(self):
        home = self.make()
        from flow.home import window

        with mock.patch.object(mac_app, "current", None), \
                mock.patch.object(window, "launch", return_value=window.ISOLATED) as launch:
            home.open()
        launch.assert_called_once()


class TheFirstRunStep(unittest.TestCase):
    def test_permissions_follow_welcome_in_the_seven_step_order(self):
        self.assertIn("const views = [welcome, permissions, keys, mic, style, practice, history, done];", JS)
        self.assertIn('elif step == "permissions" and action == "verify"',
                      (ROOT / "flow" / "home" / "services" / "onboarding.py").read_text(encoding="utf-8"))

    def test_the_microphone_test_starts_and_stops_with_the_mic_step(self):
        transition = JS.split("async function goStep", 1)[1].split("async function advance", 1)[0]
        publish = transition.index("state.step = target")
        for condition, action in (("state.step === 3 && target !== 3", "stop"),
                                  ("target === 3", "start")):
            self.assertIn(f'if ({condition}) await state.context.api("start/listen", '
                          f'{{action: "{action}"}})', transition[:publish])

    def test_the_api_asks_flow_app_and_refuses_elsewhere(self):
        from flow.home.api import Api, ApiError

        api = Api.__new__(Api)
        with mock.patch.object(mac_app, "current", None), \
                mock.patch("sys.platform", "darwin"):
            with self.assertRaises(ApiError):
                api.start_access({"which": "mic"})
        out = io.StringIO()
        link = mac_app.Link(stdin=io.StringIO(), stdout=out)
        with mock.patch.object(mac_app, "current", link), \
                mock.patch("sys.platform", "darwin"), \
                mock.patch.object(Api, "start_page", return_value={"page": 1}):
            self.assertEqual(api.start_access({"which": "listen"}), {"page": 1})
            api.start_access({"which": "relaunch"})
            with self.assertRaises(ApiError):
                api.start_access({"which": "camera"})
        self.assertEqual(out.getvalue().splitlines(),
                         ["@flow-app ask listen", "@flow-app relaunch"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
