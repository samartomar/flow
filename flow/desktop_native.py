"""Run DeskDive's native HUD. No Ask session, CLI prompt or Flow control loop."""
import json
from pathlib import Path
import selectors
import signal
import os
import re
import subprocess
import tempfile
import threading

from . import desktop_local, desktop_splash

_ENV_KEYS = ("HOME", "TMPDIR", "PATH", "USER", "LANG")


def _toml_string(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Expected string for TOML.")
    escapes = {
        '"': '\\"',
        "\\": "\\\\",
        "\b": "\\b",
        "\f": "\\f",
        "\n": "\\n",
        "\r": "\\r",
        "\t": "\\t",
    }
    out = ['"']
    for ch in value:
        if ch in escapes:
            out.append(escapes[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _scrubbed_env(*extra):
    env = {k: os.environ[k] for k in (*_ENV_KEYS, *extra) if k in os.environ}
    env.setdefault("PATH", "/usr/bin:/bin")
    env["NO_PROXY"] = "127.0.0.1,localhost"
    return env


def _terminate_child(child):
    try:
        child.terminate()
    except OSError:
        pass
    try:
        child.wait(timeout=1.5)
        return
    except subprocess.TimeoutExpired:
        pass
    pid = getattr(child, "pid", None)
    if isinstance(pid, int) and os.name == "posix":
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            try:
                child.kill()
            except OSError:
                pass
    else:
        try:
            child.kill()
        except OSError:
            pass
    try:
        child.wait(timeout=1.5)
    except (subprocess.TimeoutExpired, OSError):
        pass


_FLOW_VOICE_RE = re.compile(r"^([1-9][0-9]{3,4})/([0-9a-f]{32,64})$")


def profile(endpoint=None, speech=None):
    port, model = endpoint or (11434, desktop_local.MODEL)
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Invalid local port.")
    ollama = port == 11434
    base = f"http://127.0.0.1:{port}" + ("" if ollama else "/v1")
    routes = [
        "[routing]", 'speech = "voice"' if speech else 'speech = "disabled"',
        'brain = "local"', 'motor = "direct"', 'verify = "os"', "",
        "[profiles.local]", 'adapter = "ollama"' if ollama else 'adapter = "openai-compat"',
        "model = " + _toml_string(model), "endpoint = " + _toml_string(base),
    ]
    if port in (18869, 18870, desktop_splash.PORT):
        routes.append('reasoning_effort = "high"')
    if speech is not None and speech != "":
        if type(speech) is int and 1024 <= speech <= 65535:
            speech_url = f"http://127.0.0.1:{speech}/v1"
        elif isinstance(speech, str):
            match = _FLOW_VOICE_RE.fullmatch(speech)
            if not match or not 1024 <= int(match.group(1)) <= 65535:
                raise ValueError("Invalid local speech port.")
            speech_url = f"http://127.0.0.1:{match.group(1)}/{match.group(2)}/v1"
        else:
            raise ValueError("Invalid local speech port.")
        routes += ["", "[profiles.voice]", 'adapter = "openai-transcribe"',
                   'model = "whisper-1"', "endpoint = " + _toml_string(speech_url)]
    return "\n".join(routes) + "\n"


class NativeSession:
    def __init__(self):
        self.process = None
        self._folder = None
        self._lock = threading.Lock()
        self._stop_lock = threading.Lock()

    def running(self):
        return self.process is not None and self.process.poll() is None

    def _cleanup_folder(self, folder):
        if folder is None:
            return
        with self._lock:
            if self._folder is folder:
                self._folder = None
            try:
                folder.cleanup()
            except OSError:
                pass

    def stop(self):
        with self._stop_lock:
            child = self.process
            folder = self._folder
            if child is None or child.poll() is not None:
                self._cleanup_folder(folder)
                return
            try:
                try:
                    child.stdin.write(b"quit\n")
                    child.stdin.flush()
                except (OSError, ValueError):
                    pass
                try:
                    child.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    _terminate_child(child)
            finally:
                self._cleanup_folder(folder)

    def launch(self, binary, endpoint, speech, reply, finished, *, warning=None, interrupt=None, talkback=False):
        if os.name != "posix" or self.running():
            return False
        folder = tempfile.TemporaryDirectory(prefix="flow-deskdive-")
        try:
            config = Path(folder.name) / "local.toml"
            config.write_text(profile(endpoint, speech), encoding="utf-8")
            # DeskDive checks is_terminal(stdin). With a pipe even a recoverable
            # provider error exits the HUD. Keep its interactive console alive.
            from .desktop_release import TALKBACK_BUILDS
            bridge = talkback and binary.sha256 in TALKBACK_BUILDS
            env = _scrubbed_env()
            if bridge:
                env["DESKDIVE_TALKBACK"] = "json-v1"
            master, slave = os.openpty()
            child = None
            stdin = None
            try:
                try:
                    child = subprocess.Popen(
                        [str(binary.path), "run", "--config", str(config)],
                        stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        start_new_session=True, env=env)
                finally:
                    os.close(slave)
                stdin = os.fdopen(master, "wb", buffering=0)
                master = None
                child.stdin = stdin
            except BaseException:
                if stdin is not None:
                    try:
                        stdin.close()
                    except OSError:
                        pass
                elif master is not None:
                    try:
                        os.close(master)
                    except OSError:
                        pass
                if child is not None:
                    _terminate_child(child)
                raise
        except BaseException:
            folder.cleanup()
            raise
        self.process = child
        self._folder = folder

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
                try:
                    child.stdin.close()
                except OSError:
                    pass
                status = child.wait()
                with self._lock:
                    if self.process is child:
                        self.process = None
                self._cleanup_folder(folder)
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
