"""Temporary #83 Windows runner check. No recordings leave the runner."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

from flow import inject, parakeet
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from flow import profile, __main__ as app
from scripts import selfdrive, send_check
from scripts.parakeet_bench import verify_shipped_weights

ROOT = Path(os.environ["RUNNER_TEMP"]) / "english-replay"
selfdrive.CACHE = ROOT / "clips"
parakeet.MODELS_DIR = ROOT / "models"
profile.DEFAULT_PATH = ROOT / "profile.json"
FRESH = sys.argv[1] == "fresh"
CASES = {
    "short": "Please send the report tomorrow.",
    "name": "Please schedule a meeting with Priya on Friday.",
    "technical": "Run the Python script in Docker.",
    "silence": "",
}


def prepare():
    for name, text in CASES.items():
        if text:
            selfdrive.synth(text, name)
    selfdrive.synth("Delete the last two words.", "command")
    # Only use a locally installed Spanish voice.
    result = subprocess.run(["powershell", "-NoProfile", "-Command",
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Culture.Name }"],
        capture_output=True, text=True, check=True)
    print("Local SAPI locales", result.stdout.splitlines())
    if any(line.startswith("es-") for line in result.stdout.splitlines()):
        path = selfdrive.CACHE / "spanish.wav"
        subprocess.run(["powershell", "-NoProfile", "-Command",
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.SelectVoice(($s.GetInstalledVoices() | Where-Object "
            "{$_.VoiceInfo.Culture.Name -like 'es-*'} | Select-Object -First 1).VoiceInfo.Name); "
            "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo("
            "16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, "
            "[System.Speech.AudioFormat.AudioChannel]::Mono); "
            f"$s.SetOutputToWaveFile('{path}', $f); "
            "$s.Speak('Buenos días, ¿cómo estás?'); $s.Dispose()"], check=True)


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("Unexpected network access in offline replay")


def deliver(hwnd, text):
    user = send_check._u
    if not text:
        return "no paste"
    if user.GetForegroundWindow() == hwnd and inject.paste(text, hwnd=hwnd):
        for _ in range(100):
            if send_check.edit_text(hwnd):
                return "Flow paste"
            time.sleep(.01)
    # Hosted runners may lack an interactive input desktop. Make this distinction
    # explicit in the log and still measure the real Dictate output in an editor.
    if not inject.set_clipboard_text(text):
        raise RuntimeError("Could not set the test clipboard")
    user.SendMessageW(hwnd, 0x0302, 0, None)  # WM_PASTE
    return "direct WM_PASTE (no SendInput evidence)"


def replay(session, key, hwnd):
    verify_shipped_weights(key)
    mic = session.mic
    print(session.asr.identity(), session.asr.device)
    cases = dict(CASES)
    if key == "int8" and (selfdrive.CACHE / "spanish.wav").exists():
        cases["spanish"] = "Buenos días, ¿cómo estás?"
    passed = True
    for name, expected in cases.items():
        empty = ctypes.create_unicode_buffer("")
        send_check._u.SendMessageW(hwnd, 0x000C, 0, ctypes.cast(empty, ctypes.c_void_p))
        if send_check.edit_text(hwnd):
            raise RuntimeError("Editor failed to clear")
        session.draft.clear()
        if not session.talk_start():
            raise RuntimeError("Dictate failed to start")
        if expected:
            audio = selfdrive.blocks(selfdrive.CACHE / f"{name}.wav", 120, 120)
        else:
            audio = [np.zeros(selfdrive.BLOCK, dtype=np.float32)
                     for _ in range(32000 // selfdrive.BLOCK)]
        mic._queue.extend(audio)
        while not mic.empty:
            session.tick()
        released = time.perf_counter()
        session.talk_end()
        while time.perf_counter() - released < (10 if expected else 2):
            session.tick()
            if session.draft.text and not session.worker.busy:
                break
            time.sleep(.005)
        draft = session.draft.text
        route = deliver(hwnd, draft)
        actual = send_check.edit_text(hwnd)
        print(json.dumps(dict(build=key, clip=name, expected=expected, draft=draft,
                              actual=actual, route=route,
                              elapsed_ms=round((time.perf_counter() - released) * 1000))))
        passed &= bool(expected) == bool(actual) and draft == actual and not session.worker.busy

    session.draft.clear()
    session.draft.append("One two three four")
    driver = selfdrive.Driver.__new__(selfdrive.Driver)
    driver.session, driver.mic = session, mic
    driver.speak("", "command", timeout=15)
    print("Delete the last two words. Expected One two. Actual", repr(session.draft.text))
    session.draft.clear()
    if not passed:
        raise RuntimeError("Missing speech, unexpected silence text or editor mismatch")


def pump(session, ready, timeout=300):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        session.tick()
        if ready():
            return
        time.sleep(.01)
    raise RuntimeError(f"Timed out: {session.engine_switch()}")


def settings(session, key=None):
    args = ("POST", "/api/models/build", {"build": key}) if key else ("GET", "/api/models", {})
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(session.home.api.handle, *args)
        pump(session, task.done, 30)
        status, data = task.result()
    print("Settings HTTP result", args[0], key, status)
    if status == 503 and key:
        # The posted action can still complete. Do not issue it twice. Check
        # activation, persistence and the Settings GET before reporting success.
        print("::warning::Settings POST timed out:", data.get("error"))
        return {"requested": session.home.requested_build}
    if status != 200:
        raise RuntimeError(data.get("error"))
    return data["speech"]["builds"]


class ReplaySurface:
    def __init__(self, session, **kwargs):
        self.session = session
        session.mic = selfdrive.ScriptedMic()

    def after(self, *args):
        pass

    def mainloop(self):
        session = self.session
        initial, other = ("v2-int8", "int8") if FRESH else ("int8", "v2-int8")
        print("Startup selection", session.home.default_build)
        assert session.home.default_build == initial
        for key in (initial, other):
            if key != initial:
                print("Settings request", key, settings(session, key)["requested"])
            pump(session, lambda: session.engine_variant == key and session.asr.loaded
                 and session.profile.speech_build == key and not session._switching_engine)
            builds = settings(session)
            print("Settings", builds)
            assert builds["active"] == key and builds["backend"] == "cpu"
            assert profile.Profile().speech_build == key
            if key == initial:
                if FRESH:
                    assert not parakeet.model_present(other)
                session.start()
            replay(session, key, self.hwnd)


def main():
    if FRESH:
        assert not profile.DEFAULT_PATH.exists()
        prepare()
    else:
        sys.addaudithook(offline)
        assert profile.Profile().speech_build == "int8"
    editor = subprocess.Popen([sys.executable, "-m", "scripts.send_check", "--target"],
                              creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        hwnd = send_check.window_titled(send_check.EDIT_TITLE)
        if not hwnd:
            raise RuntimeError("Missing test editor")
        print("Foreground available", send_check.bring_to_front(hwnd))
        ReplaySurface.hwnd = hwnd
        with patch("flow.ui_compact.CompactPill", ReplaySurface), patch("flow.tray.bind"), \
                patch("flow.sync.start"), patch.object(app, "_ask_about_updates"):
            assert app.main(["--no-hotkeys", "--no-lexicon", "--no-speak",
                             "--decode-device", "cpu", "--design", "compact"]) == 0
    finally:
        send_check._kill_tree(editor.pid)


if __name__ == "__main__":
    main()
