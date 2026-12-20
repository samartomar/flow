"""Run DeskDive's native HUD. No Ask session, CLI prompt or Flow control loop."""
import json
from pathlib import Path
import selectors
import os
import subprocess
import tempfile
import threading

from . import desktop_local


def profile(endpoint=None, speech=None):
    port, model = endpoint or (11434, desktop_local.MODEL)
    ollama = port == 11434
    base = f"http://127.0.0.1:{port}" + ("" if ollama else "/v1")
    routes = [
        "[routing]", 'speech = "voice"' if speech else 'speech = "disabled"',
        'brain = "local"', 'motor = "direct"', 'verify = "os"', "",
        "[profiles.local]", 'adapter = "ollama"' if ollama else 'adapter = "openai-compat"',
        "model = " + json.dumps(model, ensure_ascii=False), f'endpoint = "{base}"',
    ]
    if port in (18869, 18870):
        routes.append('reasoning_effort = "high"')
    if speech:
        routes += ["", "[profiles.voice]", 'adapter = "openai-transcribe"',
                   'model = "whisper-1"', f'endpoint = "http://127.0.0.1:{speech}/v1"']
    return "\n".join(routes) + "\n"


class NativeSession:
    def __init__(self):
        self.process = None

    def running(self):
        return self.process is not None and self.process.poll() is None

    def stop(self):
        if self.running():
            try:
                self.process.stdin.write(b"quit\n")
                self.process.stdin.flush()
            except (OSError, ValueError):
                pass

    def launch(self, binary, endpoint, speech, reply, finished, *, warning=None, interrupt=None, talkback=False):
        if self.running():
            return False
        folder = tempfile.TemporaryDirectory(prefix="flow-deskdive-")
        try:
            config = Path(folder.name) / "local.toml"
            config.write_text(profile(endpoint, speech), encoding="utf-8")
            # DeskDive checks is_terminal(stdin). With a pipe even a recoverable
            # provider error exits the HUD. Keep its interactive console alive.
            from .desktop_release import TALKBACK_BUILDS
            bridge = talkback and binary.sha256 in TALKBACK_BUILDS
            env = os.environ.copy()
            env.pop("DESKDIVE_TALKBACK", None)
            if bridge:
                env["DESKDIVE_TALKBACK"] = "json-v1"
            master, slave = os.openpty()
            try:
                child = subprocess.Popen(
                    [str(binary.path), "run", "--config", str(config)],
                    stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    start_new_session=True, env=env)
            except BaseException:
                os.close(master)
                raise
            finally:
                os.close(slave)
            child.stdin = os.fdopen(master, "wb", buffering=0)
        except Exception:
            folder.cleanup()
            raise
        self.process = child

        def report_errors():
            # Never forward raw tool arguments or provider diagnostics.
            with child.stderr:
                for line in child.stderr:
                    if self.process is not child:
                        continue
                    if line.strip() == b"Stopped" or line.startswith(b"Paused"):
                        stopped = line.strip() == b"Stopped"
                        if interrupt:
                            interrupt(stopped)
                        if not stopped and warning:
                            warning("DeskDive paused. Click Resume in its HUD to keep talking.")
                    elif warning and speech and (b"Voice input stopped" in line
                                                or b"Microphone stopped" in line):
                        warning("DeskDive mic stopped. Stop and reopen the third pill.")
                    elif b"Invalid model response" in line:
                        (warning or reply)("DeskDive rejected a model response. Check the HUD.")

        threading.Thread(target=report_errors, name="deskdive-status", daemon=True).start()

        def acknowledge(number):
            if self.process is child and child.poll() is None:
                try:
                    child.stdin.write(f"/talkback-done {number}\n".encode())
                except (OSError, ValueError):
                    pass

        def reap():
            try:
                with child.stdout:
                    if bridge:
                        for message in _playback_events(child.stdout):
                            if self.process is not child:
                                break
                            if "stop" in message:
                                if interrupt:
                                    interrupt(False)
                            else:
                                reply(message["say"], lambda n=message["id"]: acknowledge(n))
                    else:
                        for text in _responses(child.stdout):
                            if self.process is child:
                                reply(text)
            finally:
                child.stdin.close()
                status = child.wait()
                folder.cleanup()
                finished(status)

        threading.Thread(target=reap, name="deskdive-native", daemon=True).start()
        return True


def _playback_events(stream):
    """Only the native renderer protocol can carry playback acknowledgements."""
    for line in stream:
        try:
            record = json.loads(line)
        except (UnicodeError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        if type(record.get("stop")) is int:
            yield record
        elif type(record.get("id")) is int and isinstance(record.get("say"), str):
            yield record


def _responses(stream):
    """Keep multi-line answers together so each line doesn't interrupt speech."""
    pending = bytearray()
    with selectors.DefaultSelector() as poll:
        poll.register(stream, selectors.EVENT_READ)
        while True:
            if poll.select(0.45 if pending.endswith(b"\n") else None):
                chunk = os.read(stream.fileno(), 65536)
                if not chunk:
                    break
                pending.extend(chunk)
                if len(pending) < 1024 * 1024:
                    continue
            text = pending.decode("utf-8", "replace").strip()
            pending.clear()
            if text:
                yield text
    if pending.strip():
        yield pending.decode("utf-8", "replace").strip()
