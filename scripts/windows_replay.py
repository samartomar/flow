"""Windows CI only. Drive the frozen app through the chord handlers.

The keyboard and mic are simulated. The gate, model, paste and separate Win32
editor are real. No replay code or recorded audio goes into Setup.
"""
import ctypes
import hashlib
import importlib.util
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from flow import __main__ as app, parakeet, profile, sync, tray, ui_compact
from flow.audio import PREROLL_BLOCKS
from flow.session import Session
from flow.home import Home
from flow.home.models import BY_VARIANT

# The "agent" child runs under Flow's scrubbed agent env, which strips RUNNER_TEMP.
if len(sys.argv) > 1 and sys.argv[1] == "agent":
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    assert sys.frozen and Path(app.__file__).is_relative_to(sys._MEIPASS)
    prompt = sys.stdin.read()
    if "shorten this" in prompt and "Please revise this sentence." in prompt:
        print("Revised.")
    elif "Is this a test?" in prompt:
        print("Yes.")
    else:
        raise ValueError("Expected test prompt")
    raise SystemExit(0)

# Only the test helpers are copied here. Never add the checkout to sys.path.
ROOT = Path(os.environ["RUNNER_TEMP"])
sys.path.append(str(ROOT / "helpers"))
from check_audio import check_edge
import selfdrive
import send_check
from windows_prompts import SHORT, SPANISH, TECHNICAL

FRESH = sys.argv[1] == "fresh"


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("Network attempted during offline replay")


def pump(pill, ready, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pill.update()
        if ready():
            return
        time.sleep(.005)
    raise RuntimeError(f"Timed out: {pill.session.engine_switch()}")


def settings(pill, key=None):
    path = "/api/models"
    if key:
        path += "/build/cancel" if key == "cancel" else "/build"
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(pill.session.home.api.handle, "POST" if key else "GET",
                           path, {"build": key} if key else {})
        pump(pill, task.done, 30)
        status, data = task.result()
    assert status == 200, data.get("error")
    return data["speech"]["builds"]


def interrupt(pill, key):
    session = pill.session
    # Settings clears the request before cancellation finishes. Wait for the worker too.
    name = BY_VARIANT[key].name
    pump(pill, lambda: name in session.home.models.downloads.jobs(), 30)
    job = session.home.models.downloads.jobs()[name]
    pump(pill, lambda: job.done > 0 or job.finished.is_set())
    print("Interrupt at", job.done, "of", job.total, job.error)
    assert 0 < job.done < job.total
    settings(pill, "cancel")
    pump(pill, job.finished.is_set)
    assert job.state == "cancelled" and not parakeet.model_present(key)
    assert profile.Profile().speech_build != key
    print("Cancelled without activation. Retrying", key)
    settings(pill, key)


def wait_for_build(pill, key):
    session = pill.session
    if FRESH:
        name = BY_VARIANT[key].name
        for attempt in range(3):
            pump(pill, lambda: name in session.home.models.downloads.jobs(), 30)
            job = session.home.models.downloads.jobs()[name]
            pump(pill, job.finished.is_set)
            print(key, job.state, job.done, job.total, job.error, flush=True)
            if job.state == "done":
                break
            if attempt == 2 or "download failed" not in job.error.lower():
                raise RuntimeError(f"{key} download {job.state}: {job.error}")
            time.sleep(2 ** attempt)
            settings(pill, key)

    def active():
        state = session.engine_switch() or {}
        if state.get("state") == "failed":
            raise RuntimeError(f"{key} activation failed: {state}")
        return (session.engine_variant == key and session.asr.loaded
                and session.profile.speech_build == key and not session._switching_engine)

    pump(pill, active, 30)


def spanish_control(asr, audio):
    """Reproduce #83's always-armed silence -> Spanish sequence."""
    control = Session(asr=asr, mic=selfdrive.ScriptedMic(), profile=None)
    try:
        control.start()
        for blocks in (np.zeros((32000 // selfdrive.BLOCK, selfdrive.BLOCK), np.float32), audio):
            assert control.talk_start()
            control.mic._queue.extend(blocks)
            while not control.mic.empty:
                control.tick()
            control.talk_end()
            assert control.wait_idle(10)
        pcm = control._last_audio
        print("Armed Spanish", len(pcm), hashlib.sha256(pcm).hexdigest(), control.draft.text)
        print("Direct decoder without pre-roll", audio.size, hashlib.sha256(audio).hexdigest(),
              asr.text(audio.ravel(), final=True))
        return pcm
    finally:
        control.close()


def replay(pill, key, hwnd):
    session = pill.session
    print(session.asr.identity(), session.asr.device)
    assert isinstance(session.asr, parakeet.ParakeetTranscriber)
    for file in parakeet.VARIANTS[key].files:
        with (parakeet.variant_dir(key) / file.name).open("rb") as src:
            digest = hashlib.file_digest(src, "sha256").hexdigest()
        print(key, file.name, digest)
        assert digest == file.sha256
    cases = {"technical": TECHNICAL}
    if key == "v2-int8":
        cases["short"] = SHORT
    else:
        cases.update(silence="", spanish=SPANISH)
    cases.update(silence="", quiet="")
    for name, expected in cases.items():
        assert send_check.bring_to_front(hwnd, pill)
        empty = ctypes.create_unicode_buffer("")
        send_check._u.SendMessageW(hwnd, 0x000C, 0, ctypes.cast(empty, ctypes.c_void_p))
        assert not send_check.edit_text(hwnd)
        if expected:
            audio = np.load(ROOT / "clips" / f"{name}.npy", allow_pickle=False)
        else:
            noise = np.random.default_rng(76).normal(0, .0003 if name == "quiet" else 0,
                                                    (32000 // selfdrive.BLOCK, selfdrive.BLOCK))
            audio = noise.astype(np.float32)
        if name == "spanish":
            reference = spanish_control(session.asr, audio)
            # A released hold clears the gate. Supply the same available pre-roll
            # as the always-armed control, entirely within this new hold.
            audio = np.pad(audio, ((PREROLL_BLOCKS, 0), (0, 0)))
        pill._talk_start()
        assert pill.armed
        session.mic._queue.extend(audio)
        while not session.mic.empty:
            session.tick()
        released = time.perf_counter()
        pill._talk_end(send=True)
        elapsed = None
        deadline = released + (10 if expected else 2)
        while time.perf_counter() < deadline:
            pill.update()
            actual = send_check.edit_text(hwnd)
            if actual and elapsed is None:
                elapsed = round((time.perf_counter() - released) * 1000)
                deadline = time.perf_counter() + 1  # catch duplicate sends
            time.sleep(.005)
        print(f"{key} {name} expected={expected!r} actual={actual!r} "
              f"release_to_landing_ms={elapsed} draft={session.draft.text!r}", flush=True)
        if name == "spanish":
            pcm = session._last_audio
            print("Chord Spanish", len(pcm), hashlib.sha256(pcm).hexdigest())
            assert np.array_equal(pcm, reference)
        assert re.findall(r"\w+", actual.casefold()) == re.findall(r"\w+", expected.casefold())
        assert bool(expected) == (elapsed is not None)
        assert not session.worker.busy and not session.draft.text


class WindowsMic(selfdrive.ScriptedMic):
    """Frozen Windows opens capture asynchronously. The WAV is already available."""
    opening = False

    def start_in_background(self):
        self.start()

    def finish_start(self):
        return True


class ReplayPill(ui_compact.CompactPill):
    def __init__(self, session, **kwargs):
        session.mic = WindowsMic()
        super().__init__(session, **kwargs)

    def mainloop(self):
        session = self.session
        initial, other = ("v2-int8", "int8") if FRESH else ("int8", "v2-int8")
        assert session.home.default_build == initial
        hwnd = send_check.window_titled(send_check.EDIT_TITLE)
        assert hwnd and send_check.bring_to_front(hwnd, self)
        if FRESH:
            interrupt(self, initial)
        for key in (initial, other):
            if key != initial:
                print("Settings request", key, settings(self, key)["requested"])
            wait_for_build(self, key)
            builds = settings(self)
            print("Settings", builds)
            assert builds["active"] == key and builds["backend"] == "cpu"
            assert profile.Profile().speech_build == key
            if key == initial and FRESH:
                assert not parakeet.model_present(other)
            replay(self, key, hwnd)


def check_assistant():
    """Drive both prompt paths through an offline, deterministic child process."""
    from flow.refine import Cli, ask, refine

    agent = Cli("fixture", (sys.executable, "agent"), stdin_ok=True)
    got_refine = refine("Please revise this sentence.", "shorten this", cli=agent)
    assert got_refine == ("Revised.", "fixture"), got_refine
    got_ask = ask("Is this a test?", cli=agent)
    assert got_ask == ("Yes.", "fixture"), got_ask
    print("Refine and Ask passed with local CLI fixture")


def main():
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    assert sys.frozen and Path(app.__file__).is_relative_to(sys._MEIPASS)
    if sys.argv[1] == "editor":
        send_check.run_target_window()
        return
    if FRESH:
        assert not profile.DEFAULT_PATH.exists() and not parakeet.model_present("v2-int8")
    else:
        assert profile.Profile().speech_build == "int8"
        sys.addaudithook(offline)
    for module in ("faster_whisper", "ctranslate2"):
        assert importlib.util.find_spec(module) is None, module
    check_edge()
    check_assistant()
    ui_compact.CompactPill = ReplayPill
    Home.open = tray.bind = sync.start = app._ask_about_updates = lambda *args, **kwargs: None
    editor = subprocess.Popen([sys.executable, "editor"], creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        status = app.main(["--no-hotkeys", "--no-lexicon", "--no-speak",
                           "--design", "compact"])
        assert status == 0
    finally:
        editor.kill()
        editor.wait()


if __name__ == "__main__":
    main()
