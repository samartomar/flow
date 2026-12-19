"""The codex sessions open in a terminal, and asking a copy of one (decisions.md
2026-12-04, "Companions").

codex's terminal sessions run on a shared local daemon (`codex app-server`, started by
the first `codex` in a terminal). `codex app-server proxy` connects stdio to its control
socket, which speaks the app-server's JSON-RPC over a WebSocket. Measured on 2026-12-04
with codex 0.172:

- **Which are open:** `thread/loaded/list` names the threads loaded in the daemon and
  `thread/list` gives each one's folder and status (`idle`, or `active` while it works),
  0.02 s for both. A thread that is loaded but not listed is an ephemeral fork - one of
  Flow's own copies - and is not anybody's session.
- **Asking without touching it:** `thread/fork` with `ephemeral` and a `read-only`
  sandbox gives a copy that knows the whole conversation, never appears in codex's
  session list, and cannot change a file; the question is a turn on the copy, read back
  from `item/agentMessage/delta`. Asked "what word did you reply with before?" the copy
  answered from the session's history; first words at 7.6 s.
- **Not live, on purpose.** A turn on the session itself would show in the terminal,
  but its read-only override applies to "this turn and subsequent turns" - it would leave
  the person's own session read-only afterwards.

Standard library only (R16): the WebSocket is the handful of bytes RFC 6455 needs for
text frames from a client.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import shutil
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

#: How long the daemon may take to answer one request.
CALL_SEC = 5.0


class DaemonError(Exception):
    """The daemon is not running, refused, or went away."""


def _codex() -> str | None:
    """The daemon's own codex, which speaks its protocol; the one on PATH otherwise."""
    managed = Path.home() / ".codex" / "packages" / "app-server-daemon" / "current" / "bin"
    exe = managed / ("codex.exe" if os.name == "nt" else "codex")
    return str(exe) if exe.is_file() else shutil.which("codex")


class Daemon:
    """One connection to the codex daemon. A context manager: closing it ends the proxy.

    `own=True` starts an app-server of Flow's own instead (`codex app-server`, JSON lines
    on stdio): the live voice runs there, so it needs no terminal open and its thread
    is never one of the person's sessions."""

    def __init__(self, exe: str | None = None, *, own: bool = False, cwd=None, env=None):
        exe = exe or _codex()
        if not exe:
            raise DaemonError("codex is not installed")
        self._lines = own
        try:
            self.proc = subprocess.Popen(
                [exe, "app-server"] + ([] if own else ["proxy"]), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=cwd, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            raise DaemonError(f"codex would not start: {exc}") from exc
        self._next = 0
        self._inbox: queue.Queue = queue.Queue()
        self._replies: dict[int, dict] = {}
        #: Notifications that arrived while a reply was awaited, kept for `next_note`:
        #: the first words of an answer can beat `turn/start`'s own reply.
        self._notes: list[dict] = []
        if not own:
            self._handshake()
        threading.Thread(target=self._read, daemon=True, name="codex-daemon").start()
        self.call("initialize", {"clientInfo": {"name": "flow", "version": "0"},
                                 "capabilities": {"experimentalApi": True}})
        self._send({"jsonrpc": "2.0", "method": "initialized"})

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        proc = self.proc
        if proc.poll() is None:
            proc.kill()
        for pipe in (proc.stdin, proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=CALL_SEC)
        except subprocess.TimeoutExpired:
            pass

    # -- the WebSocket ---------------------------------------------------------------

    def _handshake(self) -> None:
        key = base64.b64encode(os.urandom(16)).decode()
        try:
            self.proc.stdin.write(
                (f"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                 f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                 f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
            self.proc.stdin.flush()
            head = b""
            while b"\r\n\r\n" not in head:
                byte = self.proc.stdout.read(1)
                if not byte:
                    raise DaemonError("the codex daemon is not running")
                head += byte
        except OSError as exc:
            raise DaemonError("the codex daemon is not running") from exc
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise DaemonError("the codex daemon refused the connection")

    def _send(self, msg: dict) -> None:
        data = json.dumps(msg).encode()
        if self._lines:
            try:
                self.proc.stdin.write(data + b"\n")
                self.proc.stdin.flush()
            except (OSError, ValueError) as exc:
                raise DaemonError("codex went away") from exc
            return
        n = len(data)
        if n < 126:
            head = bytes([0x81, 0x80 | n])
        elif n < 65536:
            head = bytes([0x81, 0x80 | 126]) + struct.pack(">H", n)
        else:
            head = bytes([0x81, 0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        try:
            self.proc.stdin.write(head + mask + body)
            self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise DaemonError("the codex daemon went away") from exc

    def _frame(self) -> tuple[int, bytes] | None:
        read = self.proc.stdout.read
        head = read(2)
        if len(head) < 2:
            return None
        n = head[1] & 0x7F
        if n == 126:
            n = struct.unpack(">H", read(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", read(8))[0]
        return head[0] & 0x0F, read(n)

    def _read(self) -> None:
        if self._lines:
            try:
                for line in self.proc.stdout:
                    try:
                        self._inbox.put(json.loads(line))
                    except ValueError:
                        continue
            except (OSError, ValueError):
                pass
            self._inbox.put(None)
            return
        try:
            while True:
                frame = self._frame()
                if frame is None:
                    break
                op, data = frame
                if op == 8:  # close
                    break
                if op != 1:
                    continue
                try:
                    self._inbox.put(json.loads(data))
                except ValueError:
                    continue
        except (OSError, ValueError):
            pass
        self._inbox.put(None)

    # -- JSON-RPC --------------------------------------------------------------------

    def call(self, method: str, params: dict, timeout: float = CALL_SEC) -> dict:
        self._next += 1
        rid = self._next
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        end = time.monotonic() + timeout
        while rid not in self._replies:
            note = self._pump(end - time.monotonic())
            if note is not None:
                self._notes.append(note)
            if time.monotonic() >= end and rid not in self._replies:
                raise DaemonError(f"codex did not answer {method} in {timeout:.0f}s")
        msg = self._replies.pop(rid)
        if "error" in msg:
            err = msg["error"]
            raise DaemonError(f"codex: {err.get('message', err)}"[:200])
        return msg.get("result") or {}

    def _pump(self, wait: float) -> dict | None:
        """Take one message off the wire: file a reply, return a notification."""
        try:
            msg = self._inbox.get(timeout=max(0.0, wait))
        except queue.Empty:
            return None
        if msg is None:
            self._inbox.put(None)
            raise DaemonError("the codex daemon went away")
        if "id" in msg and "method" not in msg:
            self._replies[msg["id"]] = msg
            return None
        if "method" in msg and "id" in msg:
            handler = getattr(self, "tool_handler", None)
            if handler and msg["method"] == "item/tool/call":
                result = handler(msg.get("params") or {})
                self._send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
                return None
            # The daemon asking Flow something (an approval): a read-only copy never
            # needs one, so the answer is no.
            self._send({"jsonrpc": "2.0", "id": msg["id"],
                        "error": {"code": -32601, "message": "Flow does not offer that"}})
            return None
        return msg

    def next_note(self, wait: float) -> dict | None:
        if self._notes:
            return self._notes.pop(0)
        return self._pump(wait)


def open_threads(daemon: Daemon | None = None) -> list[dict]:
    """The codex sessions loaded in the daemon: ephemeral copies left out."""
    own = daemon is None
    d = daemon or Daemon()
    try:
        loaded = set(d.call("thread/loaded/list", {}).get("data") or [])
        if not loaded:
            return []
        listed = d.call("thread/list", {"limit": 100}).get("data") or []
        return [t for t in listed if isinstance(t, dict) and t.get("id") in loaded]
    finally:
        if own:
            d.close()


def ask_copy(thread_id: str, prompt: str, *, timeout: float,
             cancel: threading.Event | None = None,
             on_chunk: Callable[[str], None] | None = None,
             daemon_factory: Callable[[], Daemon] = Daemon,
             image: str | None = None) -> tuple[str | None, str]:
    """Ask a read-only, ephemeral copy of codex session `thread_id`.

    `image`, a PNG's path, goes with the question as codex's own `localImage` input.

    Returns `(answer, "")` or `(None, reason)`. The copy is unloaded afterwards, so it
    never looks like a session somebody has open."""
    try:
        with daemon_factory() as d:
            fork = d.call("thread/fork", {"threadId": thread_id, "ephemeral": True,
                                          "sandbox": "read-only", "approvalPolicy": "never",
                                          "excludeTurns": True}, timeout=30)
            fid = (fork.get("thread") or {}).get("id")
            if not fid:
                return None, "codex would not copy that session"
            try:
                return _turn(d, fid, prompt, image, timeout, cancel, on_chunk)
            finally:
                try:
                    d.call("thread/unsubscribe", {"threadId": fid})
                except DaemonError:
                    pass
    except DaemonError as exc:
        return None, str(exc)


def _interrupt(d: Daemon, fid: str, tid: str) -> None:
    try:
        d.call("turn/interrupt", {"threadId": fid, "turnId": tid})
    except DaemonError:
        pass

def _turn(d, fid, prompt, image, timeout, cancel, on_chunk, mode=None, conversation=None, *, desktop=None):
    given: list[dict] = [{"type": "text", "text": prompt}]
    if image:
        given.append({"type": "localImage", "path": image})
    if desktop:
        given.append({"type": "image", "url": desktop.input_image()})
    params = {"threadId": fid, "input": given}
    if mode:
        params["collaborationMode"] = mode
    turn = d.call("turn/start", params, timeout=30)
    tid = (turn.get("turn") or {}).get("id", "")
    if desktop:
        desktop.turn = tid
    text, end = "", time.monotonic() + timeout
    while True:
        if cancel is not None and cancel.is_set():
            _interrupt(d, fid, tid)
            return None, "codex was cancelled"
        if time.monotonic() >= end:
            _interrupt(d, fid, tid)
            return None, f"codex timed out after {timeout:.0f}s"
        note = d.next_note(0.1)
        if note is None:
            continue
        params = note.get("params") or {}
        if params.get("threadId") not in (fid, None):
            continue
        method = note.get("method")
        if desktop and method == "item/started" and params.get("item", {}).get("type") == "agentMessage":
            text = ""
        if conversation and method == "item/started":
            kind = params.get("item", {}).get("type")
            conversation.progress = {
                "commandExecution": "Checking project", "mcpToolCall": "Using tools",
                "webSearch": "Searching", "reasoning": "Thinking", "plan": "Planning",
            }.get(kind, "")
        if conversation and method == "item/completed":
            conversation.progress = ""
            item = params.get("item", {})
            if item.get("type") == "plan":
                conversation.plan_ready = True
                text = item.get("text") or text
        if method in ("item/agentMessage/delta", "item/plan/delta"):
            text += str(params.get("delta", ""))
            if on_chunk is not None:
                try:
                    on_chunk(text.strip())
                except Exception:
                    pass
        elif method == "turn/completed":
            status = (params.get("turn") or {}).get("status")
            if (conversation or desktop) and status != "completed":
                return None, f"codex turn {status}"
            if text.strip():
                return text.strip(), ""
            return None, f"codex answered nothing ({status})"


def ask_workspace(conversation, prompt, *, cwd, exe, env, model, effort, timeout, cancel, on_chunk, image):
    """Use Codex's own Plan Mode and saved thread, including workspace configuration."""
    if cancel and cancel.is_set():
        return None, "codex was cancelled"
    try:
        with Daemon(exe, own=True, cwd=cwd, env=env) as d:
            params = {"cwd": cwd} if cwd else {}
            if model:
                params["model"] = model
            if conversation.native_id:
                params["threadId"] = conversation.native_id
                session = d.call("thread/resume", params, timeout=30)
            else:
                session = d.call("thread/start", params, timeout=30)
            fid = session["thread"]["id"]
            settings = {"model": session["model"]}
            if effort and effort != "default":
                settings["reasoning_effort"] = effort
            mode = {"mode": "default" if conversation.implementing else "plan", "settings": settings}
            answer, reason = _turn(d, fid, prompt, image, timeout, cancel, on_chunk, mode, conversation)
            if answer:
                conversation.native_id = fid
            return answer, reason
    except (DaemonError, KeyError) as exc:
        return None, f"Codex session unavailable: {exc}"
