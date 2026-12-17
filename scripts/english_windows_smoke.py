"""Temporary #80 Windows runner check. No recordings leave the runner."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

from flow import inject, parakeet
from flow.session import Session
from scripts import selfdrive, send_check
from scripts.parakeet_bench import verify_shipped_weights

ROOT = Path(os.environ["RUNNER_TEMP"]) / "english-replay"
selfdrive.CACHE = ROOT / "clips"
parakeet.MODELS_DIR = ROOT / "models"
BUILDS = ("v2-int8", "int8")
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
    for key in BUILDS:
        for attempt in range(3):
            try:
                parakeet.fetch(key, repair=True)
                break
            except (OSError, parakeet.NotAvailable):
                if attempt == 2:
                    raise
                time.sleep(5)
        verify_shipped_weights(key)
        print(key, parakeet.VARIANTS[key].bytes, "bytes verified")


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


def replay(key, hwnd):
    verify_shipped_weights(key)
    asr = parakeet.make_transcriber(key)
    mic = selfdrive.ScriptedMic()
    session = Session(asr=asr, mic=mic, profile=None)
    passed = True
    try:
        started = time.perf_counter()
        asr.load()
        print(asr.identity(), asr.device, "load seconds", time.perf_counter() - started)
        session.start()
        for name, expected in CASES.items():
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
        return passed
    finally:
        session.close()
        asr.unload()


def main():
    if sys.argv[1] == "prepare":
        return prepare()
    sys.addaudithook(offline)
    editor = subprocess.Popen([sys.executable, "-m", "scripts.send_check", "--target"],
                              creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        hwnd = send_check.window_titled(send_check.EDIT_TITLE)
        if not hwnd:
            raise RuntimeError("Missing test editor")
        print("Foreground available", send_check.bring_to_front(hwnd))
        results = [replay(key, hwnd) for key in BUILDS]
        if not all(results):
            raise RuntimeError("Missing speech, unexpected silence text or editor mismatch")
    finally:
        send_check._kill_tree(editor.pid)


if __name__ == "__main__":
    main()
