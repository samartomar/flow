"""The redesigned Dictate, Refine, Ask and Settings surfaces over Home's public API."""

import json
import queue
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_home import Pumped  # noqa: E402


class TestRecognitionLanguages(unittest.TestCase):
    def test_only_a_loaded_model_is_active_even_when_a_preference_is_saved(self):
        h = Pumped(self)
        h.home.build_choices = ("v2-int8", "int8")
        h.profile.speech_build = "int8"
        h.session.asr = SimpleNamespace(engine="parakeet", variant="v2-int8",
                                        loaded=False, device="CPU")
        status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertNotIn("languages", page)
        self.assertFalse(page["speech_model"]["active"])
        h.session.asr.loaded = True
        status, page = h.call("GET", "/api/settings")
        card = page["speech_model"]
        self.assertEqual(card["active"], "v2-int8")
        self.assertEqual(card["backend"], "CPU")
        self.assertEqual(card["label"], "English only")
        self.assertEqual([row["label"] for row in card["options"]],
                         ["English only", "Multilingual"])


class TestNativeButtonRecording(unittest.TestCase):
    def test_state_offers_a_native_headset_press_once_to_the_open_recorder(self):
        h = Pumped(self)
        events = queue.Queue()
        h.home.hotkeys = SimpleNamespace(button_events=events)
        events.put(("b", "headset_call"))
        status, page = h.call("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(page["button_event"], "headset_call")
        _status, page = h.call("GET", "/api/state")
        self.assertEqual(page["button_event"], "")
        source = (Path(__file__).resolve().parent.parent / "flow" / "home" / "static" / "app.js"
                  ).read_text(encoding="utf-8")
        self.assertIn("recordShortcut(live.button_event)", source)


class TestEverySupportedAgentChoice(unittest.TestCase):
    def test_settings_uses_the_same_supported_agent_list_as_the_models_page(self):
        h = Pumped(self)
        supported = [SimpleNamespace(name=name) for name in
                     ("claude", "codex", "kimi", "opencode", "copilot", "kiro-cli")]
        with mock.patch("flow.home.api.available", return_value=supported):
            status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(page["agent"]["choices"],
                         ["auto", "claude", "codex", "kimi", "opencode", "copilot", "kiro-cli"])
        source = (Path(__file__).resolve().parent.parent / "flow" / "home" / "static" / "app.js"
                  ).read_text(encoding="utf-8")
        self.assertIn("d.agent.choices.map", source)
        self.assertNotIn('["auto", "claude", "codex", "kimi"]', source)


class TestDictateIsPairsCommandsAndVoice(unittest.TestCase):
    def test_whole_chain_runs_from_mic_through_corrections_to_landing(self):
        import time
        from flow.home.demo import ReadingMic

        h = Pumped(self)
        h.home.mic_factory = lambda: ReadingMic(rate=20.0)
        h.home.surface = mock.Mock()
        (h.folder / "lexicon.txt").write_text("please we view -> please review\n",
                                              encoding="utf-8")
        status, page = h.call("POST", "/api/dictate/chain", {"action": "start"})
        self.assertEqual(status, 200)
        deadline = time.time() + 10
        while page["chain"]["state"] not in ("done", "failed") and time.time() < deadline:
            time.sleep(0.02)
            page = h.call("GET", "/api/dictate")[1]
        self.assertEqual(page["chain"]["state"], "done", page["chain"]["error"])
        self.assertTrue(all(step["state"] == "done" for step in page["chain"]["steps"]))
        landed = h.home.surface._paste_last.call_args.kwargs["text"]
        self.assertIn("please review", landed.lower())
        self.assertNotIn("we view", landed.lower())
        deadline = time.time() + 2
        while h.session.mic_on_loan and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(h.session.mic_on_loan, "")

    def test_the_page_has_pair_examples_usage_commands_and_accuracy_without_plain_words(self):
        h = Pumped(self)
        (h.folder / "lexicon.txt").write_text("cube control -> kubectl\nlegacyterm\n",
                                              encoding="utf-8")
        h.profile.pairs["cube control -> kubectl"] = 4
        h.profile.history = "keep"
        (h.folder / "accuracy.json").write_text(
            '[{"at": 100, "errors_per_hundred": 8},'
            ' {"at": 200, "errors_per_hundred": 5}]', encoding="utf-8")
        status, page = h.call("GET", "/api/dictate")
        self.assertEqual(status, 200)
        self.assertNotIn("terms", page["corrections"])
        self.assertNotIn("Words to listen for", str(page))
        self.assertNotIn("cap", page["corrections"])
        self.assertEqual(page["corrections"]["pairs"], [
            {"wrong": "cube control", "right": "kubectl", "used": 4, "source": "From your fixes"},
        ])
        self.assertEqual(page["corrections"]["used"], 1)
        self.assertNotIn("terms", page)
        status, page = h.call("POST", "/api/dictate/correction",
                              {"wrong": "session dot pie", "right": "session.py"})
        self.assertEqual(status, 200)
        self.assertEqual(page["corrections"]["pairs"][-1]["right"], "session.py")
        self.assertEqual(page["corrections"]["used"], 2)
        self.assertIn("scratch that", [row["say"] for row in page["commands"]])
        self.assertEqual([row["errors_per_hundred"] for row in page["voice"]["history"]], [8, 5])
        self.assertEqual(page["voice"]["accuracy"]["percent"], 95)
        self.assertEqual(page["chain"]["state"], "idle")
        self.assertEqual([step["name"] for step in page["chain"]["steps"]],
                         ["Microphone", "Hearing", "Corrections", "Landing"])


class TestRefineResultsAppsAndOneOffKeys(unittest.TestCase):
    def test_recording_a_style_key_reregisters_the_native_table_now(self):
        from flow.home.demo import FakeHotkeys

        h = Pumped(self)
        h.home.hotkeys = FakeHotkeys()
        h.home.hotkeys.shortcuts = SimpleNamespace(register=mock.Mock())
        status, _page = h.call("POST", "/api/refine/key",
                               {"key": "email", "shortcut": "alt+shift+e"})
        self.assertEqual(status, 200)
        h.home.hotkeys.shortcuts.register.assert_called_once_with()
        self.assertIn("style:email", h.home.hotkeys.shortcuts.bindings)

    def test_styles_show_results_and_a_style_key_runs_once_without_changing_the_default(self):
        h = Pumped(self)
        h.profile.refine_kind = h.profile.dictate_default = "prompt"
        h.home.refine_previews = {key: f"{key} preview" for key in h.profile.style_keys()}
        status, page = h.call("GET", "/api/refine")
        self.assertEqual(status, 200)
        self.assertTrue(page["sample"])
        self.assertTrue(all(row["result"] == f"{row['key']} preview" for row in page["styles"]))
        self.assertTrue(all(row["shortcut"] is None for row in page["styles"]))
        self.assertIn("apps", page)
        status, page = h.call("POST", "/api/refine/key",
                              {"key": "email", "shortcut": "alt+shift+e"})
        self.assertEqual(status, 200)
        email = next(row for row in page["styles"] if row["key"] == "email")
        self.assertEqual(email["shortcut"], "alt+shift+E")
        status, page = h.call("POST", "/api/refine/run", {"style": "email"})
        self.assertEqual(status, 200)
        self.assertEqual(h.session.one_off_styles, ["email"])
        self.assertEqual(h.profile.refine_kind, "prompt")
        self.assertEqual(page["selected"], "prompt")


class TestAskListsConversationsPerspectivesAndProjects(unittest.TestCase):
    def test_the_page_data_has_conversations_perspectives_and_project_choices(self):
        h = Pumped(self)
        h.profile.workspaces = [str(h.folder)]
        h.session.workspace = str(h.folder)
        status, page = h.call("GET", "/api/ask")
        self.assertEqual(status, 200)
        self.assertIn("current", page["conversations"])
        self.assertIn("past", page["conversations"])
        self.assertTrue(page["perspectives"]["perspectives"])
        self.assertEqual(page["project"]["current"], str(h.folder))
        self.assertEqual(page["project"]["recent"], [str(h.folder)])
        self.assertEqual(page["open_surface"], "flow-window")


class TestThisMacAndMicrophonePreferences(unittest.TestCase):
    def test_sounds_default_off_and_this_mac_choices_and_mic_order_are_saved(self):
        h = Pumped(self)
        page = h.call("GET", "/api/settings")[1]
        self.assertFalse(page["this_mac"]["sounds"])
        self.assertFalse(page["this_mac"]["pause_media"])
        self.assertEqual(page["this_mac"]["ignored_apps"], [])
        self.assertEqual(page["this_mac"]["sound_files"], ["start.wav", "stop.wav"])
        status, page = h.call("POST", "/api/settings/this-mac", {
            "sounds": True, "pause_media": True, "ignored_apps": ["Music.exe"]})
        self.assertEqual(status, 200)
        self.assertTrue(page["this_mac"]["sounds"])
        self.assertTrue(page["this_mac"]["pause_media"])
        self.assertEqual(page["this_mac"]["ignored_apps"], ["music.exe"])
        status, page = h.call("POST", "/api/settings/mic-order",
                              {"names": ["Desk Mic", "Yeti Nano"]})
        self.assertEqual(status, 200)
        self.assertEqual(page["mic"]["order"], ["Desk Mic", "Yeti Nano"])
        h.profile.load()
        self.assertEqual(h.profile.mic_order, ["Desk Mic", "Yeti Nano"])


class TestSettingsBuildAgentProjectsAndUpdate(unittest.TestCase):
    def test_build_choice_needs_two_validated_builds_and_agent_projects_update_are_rows(self):
        h = Pumped(self)
        page = h.call("GET", "/api/settings")[1]
        self.assertIn("active", page["speech_model"])
        self.assertFalse(page["speech_model"]["show_selector"])
        self.assertEqual(page["speech_model"]["choices"], [])
        self.assertEqual(page["agent"]["current"], "claude")
        self.assertIn("recent", page["projects"])
        self.assertEqual(page["updates"]["version"], page["version"])
        h.home.build_choices = ("int8", "fp32")
        h.home.update_ready = "1.2.3"
        page = h.call("GET", "/api/settings")[1]
        self.assertTrue(page["speech_model"]["show_selector"])
        self.assertEqual(page["speech_model"]["choices"], ["int8", "fp32"])
        self.assertEqual(page["updates"]["ready"], "1.2.3")


class TestSetupReportIsCompleteAndPrivacySafe(unittest.TestCase):
    def test_snapshot_failure_transitions_feed_the_report_without_content(self):
        h = Pumped(self)
        h.session.failures = [{"code": "mic_gone"}]
        h.call("GET", "/api/state")
        h.session.failures = []
        h.call("GET", "/api/state")
        h.session.failures = [{"code": "key_helper_exited"}]
        h.call("GET", "/api/state")
        text = h.call("POST", "/api/settings/report-preview")[1]["text"]
        self.assertIn("mic_gone", text)
        self.assertIn("key_helper_exited", text)
        self.assertLessEqual(len(h.session.failure_history), 20)

    def test_full_preview_has_required_facts_last_20_codes_and_no_private_content(self):
        h = Pumped(self)
        h.home.trace_path.write_text("\n".join(json.dumps({
            "t": index + 0.5, "kind": "failure", "reason": f"code-{index:02d}",
            "text": "dictated text must never leak",
        }) for index in range(25)) + "\n", encoding="utf-8")
        h.profile.history = "keep"
        h.session.history.add("dictated", "History must never leak")
        h.session.history.flush()
        h.session.mic.device_name = str(Path.home() / "private-mic")
        h.session.asr = SimpleNamespace(engine="parakeet", variant="fp32",
                                        loaded=True, loading=False, load_seconds=2.75)
        h.home.hotkeys = SimpleNamespace(helper_state="running")
        with mock.patch.object(h.home.api, "_mac_access", return_value={
                "mic": "on", "listen": "off", "ax": "on"}):
            status, page = h.call("POST", "/api/settings/report-preview")
        self.assertEqual(status, 200)
        self.assertTrue(page["previewed"])
        text = page["text"]
        for wanted in ("OS:", "Flow:", "Microphone permission: on",
                       "Input Monitoring permission: off", "Accessibility permission: on",
                       "Key helper: running", "Mic:", str(Path("~") / "private-mic"),
                       "Model build: fp32", "Model load time: 2.75 s",
                       "code-05", "code-24"):
            self.assertIn(wanted, text)
        self.assertNotIn("code-04", text)
        self.assertEqual(text.count("Failure code-"), 20)
        for forbidden in ("dictated text must never leak", "History must never leak",
                          str(Path.home())):
            self.assertNotIn(forbidden, text)
        self.assertNotIn("History", text)

        # Owner-identifying mic names and usernames are redacted case-insensitively.
        home_user = Path.home().name
        h.session.mic.device_name = f"Samar's AirPods ({home_user.upper()})"
        status, page = h.call("POST", "/api/settings/report-preview")
        self.assertEqual(status, 200)
        self.assertNotIn("Samar", page["text"])
        self.assertIn("AirPods", page["text"])
        if len(home_user) >= 2:
            self.assertNotIn(home_user.lower(), page["text"].lower())


class TestShortcutRecorderRefusalsAndUndo(unittest.TestCase):
    def test_every_refusal_has_a_stable_code_and_reason(self):
        h = Pumped(self)
        cases = [
            ("win32", "ctrl+alt+space", "flow_key"),
            ("win32", "ctrl+esc", "os_reserved"),
            ("win32", "ctrl+alt+x", "altgr"),
            ("darwin", "ctrl+opt+x", "voiceover"),
            ("darwin", "cmd+space", "os_reserved"),
            ("win32", "x", "no_modifier"),
            ("win32", "mouse1", "mouse_left"),
            ("darwin", "mouse2", "mouse_right"),
        ]
        for platform, shortcut, code in cases:
            with self.subTest(shortcut=shortcut, platform=platform):
                status, result = h.call("POST", "/api/settings/recorder/validate",
                                        {"shortcut": shortcut, "platform": platform})
                self.assertEqual(status, 200)
                self.assertFalse(result["accepted"])
                self.assertEqual(result["code"], code)
                self.assertTrue(result["reason"])
        for shortcut in ("mouse3", "mouse4", "mouse5", "headset_call"):
            for platform in ("win32", "darwin"):
                with self.subTest(shortcut=shortcut, platform=platform):
                    result = h.call("POST", "/api/settings/recorder/validate",
                                    {"shortcut": shortcut, "platform": platform})[1]
                    self.assertTrue(result["accepted"])

    @unittest.skipUnless(sys.platform == "win32", "Windows global hotkeys")
    def test_refused_capture_key_keeps_the_previous_shortcut(self):
        from flow.home.demo import FakeHotkeys

        h = Pumped(self)
        h.home.hotkeys = FakeHotkeys()
        h.home.hotkeys.rebind_capture = mock.Mock(return_value=False)
        h.profile.hotkeys["ask_once"] = "alt+shift+2"
        status, result = h.call("POST", "/api/settings/recorder",
                                {"action": "ask_once", "shortcut": "alt+shift+3"})
        self.assertEqual(status, 400)
        self.assertIn("Windows could not register", str(result))
        self.assertEqual(h.profile.hotkeys["ask_once"], "alt+shift+2")

    @unittest.skipUnless(sys.platform == "win32", "Windows global hotkeys")
    def test_undo_restores_a_hand_edited_capture_key(self):
        from flow.home.demo import FakeHotkeys

        h = Pumped(self)
        h.home.hotkeys = FakeHotkeys()
        h.home.hotkeys.rebind_capture = mock.Mock(return_value=True)
        h.profile.hotkeys[" ASK_ONCE "] = "alt+shift+2"
        status, page = h.call("POST", "/api/settings/recorder",
                              {"action": "ask_once", "shortcut": "alt+shift+3"})
        self.assertEqual(status, 200)
        status, _ = h.call("POST", "/api/settings/recorder", {"undo": page["recorder"]["undo"]})
        self.assertEqual(status, 200)
        self.assertEqual(h.profile.hotkeys["ask_once"], "alt+shift+2")
        h.home.hotkeys.rebind_capture.assert_called_with("ask_once", "alt+shift+2")

    def capture_settings(self):
        from flow.home.demo import FakeHotkeys

        h = Pumped(self)
        keys = h.home.hotkeys = FakeHotkeys()
        keys.failed = []
        def register(action, shortcut):
            if shortcut:
                keys.chosen[action] = shortcut
            else:
                keys.chosen.pop(action, None)
            if action in keys.failed:
                keys.failed.remove(action)
            return True

        keys.rebind_capture = register
        return h, keys

    def test_retry_inactive_capture_does_not_bypass_other_owners(self):
        h, keys = self.capture_settings()
        keys.failed.append("ask_once")
        keys.chosen.pop("ask_once", None)
        h.profile.hotkeys = {" ASK_ONCE ": "alt+shift+2", "ask_once": "invalid"}
        page = h.call("GET", "/api/settings")[1]
        row = next(r for r in page["shortcuts"]["hotkeys"] if r["action"] == "ask_once")
        self.assertIn("Not active", row["note"])
        self.assertEqual(row["override"], "alt+shift+2")
        body = {"action": "ask_once", "shortcut": "alt+shift+2", "platform": "win32"}
        validate = "/api/settings/recorder/validate"
        self.assertTrue(h.call("POST", validate, body)[1]["accepted"])
        other = {**body, "action": "refine_once"}
        self.assertFalse(h.call("POST", validate, other)[1]["accepted"])
        status, page = h.call("POST", "/api/settings/recorder", body)
        self.assertEqual(status, 200)
        self.assertTrue(page["recorder"]["accepted"])
        self.assertEqual(keys.chosen["ask_once"], body["shortcut"])
        self.assertFalse(keys.failed)

    def test_failed_save_restores_active_capture_and_undo_token(self):
        h, keys = self.capture_settings()
        h.profile.hotkeys = {"ask_once": "alt+shift+2", " ASK_ONCE ": "invalid"}
        keys.chosen["ask_once"] = "alt+shift+2"
        path = "/api/settings/recorder"
        body = {"action": "ask_once", "shortcut": "alt+shift+3"}
        with mock.patch.object(h.profile, "save", return_value=False):
            self.assertEqual(h.call("POST", path, body)[0], 400)
        self.assertEqual(keys.chosen["ask_once"], "alt+shift+2")
        self.assertEqual(h.profile.hotkeys, {"ask_once": "alt+shift+2", " ASK_ONCE ": "invalid"})
        page = h.call("POST", path, body)[1]
        token = {"undo": page["recorder"]["undo"]}
        with mock.patch.object(h.profile, "save", return_value=False):
            self.assertEqual(h.call("POST", path, token)[0], 400)
        self.assertEqual(keys.chosen["ask_once"], "alt+shift+3")
        self.assertEqual(h.profile.hotkeys, {"ask_once": "alt+shift+3"})
        self.assertEqual(h.call("POST", path, token)[0], 200)
        self.assertEqual(keys.chosen["ask_once"], "alt+shift+2")

    def test_settings_delivers_the_dedicated_native_recorder_queue_once(self):
        from flow.home.demo import FakeHotkeys

        h = Pumped(self)
        events = queue.Queue()
        h.home.hotkeys = FakeHotkeys()
        h.home.hotkeys.recorder_events = events
        events.put(("b", "mouse4"))
        status, page = h.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(page["recorder"]["event"], "mouse4")
        _status, page = h.call("GET", "/api/settings")
        self.assertEqual(page["recorder"]["event"], "")

    def test_buttons_are_holds_not_one_press_or_style_shortcuts(self):
        h = Pumped(self)
        for action in ("paste_last", "style:email"):
            with self.subTest(action=action):
                status, result = h.call("POST", "/api/settings/recorder/validate",
                                         {"action": action, "shortcut": "mouse4"})
                self.assertEqual(status, 200)
                self.assertFalse(result["accepted"])
                self.assertEqual(result["code"], "invalid")

    @unittest.skipUnless(sys.platform == "darwin", "VoiceOver is a macOS reservation")
    def test_voiceover_refusal_cannot_be_overridden(self):
        from flow.keys_mac import Helper, MacChord, MacHotkeys

        h = Pumped(self)
        helper = Helper("/nonexistent")
        helper.keys = "ready"
        h.home.hotkeys = MacHotkeys(helper)
        h.home.hotkeys.chord = MacChord(h.home.hotkeys.presses, frozenset({"ctrl", "win"}))
        status, refused = h.call("POST", "/api/settings/recorder",
                                  {"action": "dictate", "shortcut": "ctrl+alt"})
        self.assertEqual(status, 200)
        self.assertFalse(refused["recorder"]["accepted"])
        self.assertEqual(refused["recorder"]["code"], "voiceover")
        self.assertNotEqual(h.profile.chord, "ctrl+alt")
        status, overridden = h.call("POST", "/api/settings/recorder",
                                     {"action": "dictate", "shortcut": "ctrl+alt", "force": True})
        self.assertEqual(status, 200)
        self.assertFalse(overridden["recorder"]["accepted"])
        self.assertEqual(overridden["recorder"]["code"], "voiceover")
        self.assertNotEqual(h.profile.chord, "ctrl+alt")
        self.assertIsInstance(h.home.hotkeys.chord, MacChord)
        self.assertEqual(h.home.hotkeys.chord.mods, frozenset({"ctrl", "win"}))

    def test_a_recorded_hold_can_be_undone(self):
        from flow.buttons import ButtonHold
        from flow.keys_mac import Helper, MacChord, MacHotkeys

        h = Pumped(self)
        helper = Helper("/nonexistent")
        helper.keys = "ready"
        h.home.hotkeys = MacHotkeys(helper)
        h.home.hotkeys.chord = MacChord(h.home.hotkeys.presses, frozenset({"ctrl", "win"}))
        before = h.profile.chord
        status, page = h.call("POST", "/api/settings/recorder",
                              {"action": "dictate", "shortcut": "mouse4"})
        self.assertEqual(status, 200)
        self.assertEqual(h.profile.chord, "mouse4")
        self.assertIsInstance(h.home.hotkeys.chord, ButtonHold)
        undo = page["recorder"]["undo"]
        self.assertTrue(undo)
        status, page = h.call("POST", "/api/settings/recorder", {"undo": undo})
        self.assertEqual(status, 200)
        self.assertEqual(h.profile.chord, before)
        if sys.platform == "darwin":
            expected_chord = MacChord
        else:
            from flow.hotkey import Chord
            expected_chord = Chord
        self.assertIsInstance(h.home.hotkeys.chord, expected_chord)
        self.assertIsNone(page["recorder"]["undo"])


class TestThisMacCaptureGuards(unittest.TestCase):
    def test_windows_requests_pause_without_toggling_a_paused_player(self):
        import threading
        from flow import media

        started = threading.Event()
        resume = threading.Event()

        def wait_for_player(*args, **kwargs):
            started.set()
            resume.wait(2)

        with mock.patch.object(media.sys, "platform", "win32"), \
                mock.patch.object(media.subprocess, "run", side_effect=wait_for_player) as run:
            self.assertTrue(media.pause(SimpleNamespace(pause_media=True)))
            self.assertTrue(started.wait(1))
            try:
                self.assertIn("TryPauseAsync()", run.call_args.args[0][-1])
                media._pause_windows()
                run.assert_called_once()
            finally:
                resume.set()

    def test_ignored_app_refuses_capture_and_pause_media_runs_only_when_enabled(self):
        import threading
        from flow.session import Session

        session = Session.__new__(Session)
        session.profile = SimpleNamespace(ignored_apps=["music.exe"], pause_media=False)
        session.target_app = "Music.exe"
        session._closed = False
        session._lifecycle = threading.Lock()
        session._mic_on_loan = ""
        for platform, device in (("win32", "This PC"), ("darwin", "This Mac")):
            with mock.patch.object(sys, "platform", platform), \
                    self.assertRaisesRegex(RuntimeError, f"Flow ignores Music.exe.*Settings › {device}"):
                session.start()

        session.target_app = "Terminal.exe"
        session.profile.pause_media = True
        session._mic_open_until = 1.0
        with mock.patch("flow.media.pause", return_value=True) as pause:
            session.start()
        pause.assert_called_once_with(session.profile)


class TestRedesignedHomeSurface(unittest.TestCase):
    def test_pages_dialog_shortcut_and_inline_confirmations_are_wired(self):
        js = (Path(__file__).resolve().parent.parent / "flow" / "home" / "static" / "app.js"
              ).read_text(encoding="utf-8")
        self.assertNotIn("Words to listen for", js)
        self.assertNotIn("Which languages do you speak?", js)
        self.assertNotIn("confirm(", js)
        for text in ("renderDictatePage", "renderRefinePage", "renderAskHome",
                     "Things you can say", "Test the whole chain", "Style for each app",
                     "Speech model", "This Mac", "Your data",
                     "settingsDialog", "pendingConfirm", "report-preview",
                     "recorder/validate", "recorder-undo"):
            self.assertIn(text, js)
        self.assertIn('dictate: "dictate"', js)
        self.assertIn('refine: "refine"', js)
        self.assertIn('ev.key === "," && (ev.ctrlKey || ev.metaKey)', js)
        self.assertIn('ev.key === "Escape"', js)

    def test_privacy_names_clipboard_history_exclusion_on_both_oses(self):
        root = Path(__file__).resolve().parent.parent
        readme = (root / "README.md").read_text(encoding="utf-8")
        self.assertIn("excluded from OS clipboard history on Windows and macOS", readme)
        js = (root / "flow" / "home" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("marked out of OS clipboard history", js)

    def test_build_change_from_settings_returns_settings(self):
        h = Pumped(self)
        h.home.build_choices = ("int8", "fp32")
        h.home.default_build = "int8"
        with mock.patch.object(h.home, "stage_build") as stage:
            status, page = h.call("POST", "/api/settings/build", {"build": "fp32"})
        self.assertEqual(status, 200)
        stage.assert_called_once_with("fp32")
        self.assertIn("speech_model", page)


class TestRealSessionOneOffStyle(unittest.TestCase):
    def test_rewrite_last_uses_the_requested_style_without_touching_the_saved_default(self):
        from flow.session import Session, State

        session = Session.__new__(Session)
        session.state = State.IDLE
        session._paste_run = None
        session.profile = SimpleNamespace(refine_kind="prompt")
        session._restyle_paste = mock.Mock()
        session.rewrite_last("email")
        session._restyle_paste.assert_called_once_with(session._paste_run, "email")
        self.assertEqual(session.profile.refine_kind, "prompt")


if __name__ == "__main__":
    unittest.main()
