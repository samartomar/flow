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
import re
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

#: How long the daemon may take to answer one request.
CALL_SEC = 5.0
_MAX_HANDSHAKE_BYTES = 8192
_MAX_FRAME_BYTES = 16 * 1024 * 1024
_MAX_LINE_BYTES = 16 * 1024 * 1024
OUTPUT_MAX_CHARS = 1_000_000


class DaemonError(Exception):
    """The daemon is not running, refused, or went away."""


def _codex() -> str | None:
    """The daemon's own codex, which speaks its protocol; the one on PATH otherwise."""
    from .refine import _which, trusted

    managed = Path.home() / ".codex" / "packages" / "app-server-daemon" / "current" / "bin"
    exe = managed / ("codex.exe" if os.name == "nt" else "codex")
    if exe.is_file():
        return trusted(str(exe))
    return trusted(_which("codex"))


def _read_exact(read, size: int) -> bytes | None:
    if size == 0:
        return b""
    buf = bytearray()
    while len(buf) < size:
        chunk = read(size - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


class Daemon:
    """One connection to the codex daemon. A context manager: closing it ends the proxy.

    `own=True` starts an app-server of Flow's own instead (`codex app-server`, JSON lines
    on stdio): the live voice runs there, so it needs no terminal open and its thread
    is never one of the person's sessions."""

    def __init__(self, exe: str | None = None, *, own: bool = False, cwd=None, env=None):
        exe = exe or _codex()
        if not exe:
            raise DaemonError("codex is not installed")
        if env is None:
            from . import refine
            cli = refine.named("codex")
            if cli is not None:
                env = refine._agent_env(cli)
        self._lines = own
        try:
            self.proc = subprocess.Popen(
                [exe, "app-server"] + ([] if own else ["proxy"]), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=cwd, env=env,
                start_new_session=os.name != "nt",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            raise DaemonError(f"codex would not start: {exc}") from exc
        self._next = 0
        self._inbox: queue.Queue = queue.Queue()
        self._replies: dict[int, dict] = {}
        self._write_lock = threading.Lock()
        #: Notifications that arrived while a reply was awaited, kept for `next_note`:
        #: the first words of an answer can beat `turn/start`'s own reply.
        self._notes: list[dict] = []
        try:
            if not own:
                self._handshake()
            threading.Thread(target=self._read, daemon=True, name="codex-daemon").start()
            self.call("initialize", {"clientInfo": {"name": "flow", "version": "0"},
                                     "capabilities": {"experimentalApi": True}})
            self._send({"jsonrpc": "2.0", "method": "initialized"})
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        proc = self.proc
        if proc.poll() is None:
            from .refine import _kill_tree
            _kill_tree(proc)
        for pipe in (proc.stdin, proc.stdout):
            if pipe is not None:
                try:
                    pipe.close()
                except (OSError, ValueError):
                    pass
        try:
            proc.wait(timeout=CALL_SEC)
        except subprocess.TimeoutExpired:
            pass

    # -- the WebSocket ---------------------------------------------------------------

    def _handshake(self) -> None:
        key = base64.b64encode(os.urandom(16)).decode()
        timed_out = threading.Event()
        timer = threading.Timer(CALL_SEC, lambda: (timed_out.set(), self.close()))
        timer.daemon = True
        timer.start()
        try:
            with self._write_lock:
                self.proc.stdin.write(
                    (f"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                     f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                     f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
                self.proc.stdin.flush()
            head = b""
            while b"\r\n\r\n" not in head:
                if len(head) >= _MAX_HANDSHAKE_BYTES:
                    raise DaemonError("the codex daemon refused the connection")
                byte = self.proc.stdout.read(1)
                if not byte:
                    raise DaemonError(
                        "the codex daemon did not answer in time" if timed_out.is_set()
                        else "the codex daemon is not running")
                head += byte
        except (OSError, ValueError) as exc:
            raise DaemonError(
                "the codex daemon did not answer in time" if timed_out.is_set()
                else "the codex daemon is not running") from exc
        finally:
            timer.cancel()
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise DaemonError("the codex daemon refused the connection")

    def _send_ws(self, opcode: int, data: bytes) -> None:
        n = len(data)
        first = 0x80 | (opcode & 0x0F)
        if n < 126:
            head = bytes([first, 0x80 | n])
        elif n < 65536:
            head = bytes([first, 0x80 | 126]) + struct.pack(">H", n)
        else:
            head = bytes([first, 0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        try:
            with self._write_lock:
                self.proc.stdin.write(head + mask + body)
                self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise DaemonError("the codex daemon went away") from exc

    def _send(self, msg: dict) -> None:
        data = json.dumps(msg).encode()
        if self._lines:
            try:
                with self._write_lock:
                    self.proc.stdin.write(data + b"\n")
                    self.proc.stdin.flush()
            except (OSError, ValueError) as exc:
                raise DaemonError("codex went away") from exc
            return
        self._send_ws(1, data)

    def _frame(self) -> tuple[bool, int, bytes] | None:
        read = self.proc.stdout.read
        head = _read_exact(read, 2)
        if head is None:
            return None
        fin = bool(head[0] & 0x80)
        op = head[0] & 0x0F
        masked = bool(head[1] & 0x80)
        n = head[1] & 0x7F
        try:
            if n == 126:
                ext = _read_exact(read, 2)
                if ext is None:
                    return None
                n = struct.unpack(">H", ext)[0]
            elif n == 127:
                ext = _read_exact(read, 8)
                if ext is None:
                    return None
                n = struct.unpack(">Q", ext)[0]
        except struct.error:
            return None
        if n > _MAX_FRAME_BYTES:
            return None
        mask = _read_exact(read, 4) if masked else b""
        if mask is None:
            return None
        payload = _read_exact(read, n)
        if payload is None:
            return None
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return fin, op, payload

    def _read(self) -> None:
        try:
            if self._lines:
                while True:
                    line = self.proc.stdout.readline(_MAX_LINE_BYTES + 1)
                    if not line:
                        break
                    if len(line) > _MAX_LINE_BYTES:
                        from .refine import _kill_tree
                        _kill_tree(self.proc)
                        break
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(msg, dict):
                        self._inbox.put(msg)
                return
            fragments: bytearray | None = None
            while True:
                frame = self._frame()
                if frame is None:
                    break
                fin, op, data = frame
                if op == 8:  # close
                    break
                if op == 9:  # ping -> pong
                    try:
                        self._send_ws(10, data[:125])
                    except DaemonError:
                        break
                    continue
                if op == 10:  # pong
                    continue
                if op == 1:  # text
                    if fin:
                        fragments = None
                        payload = data
                    else:
                        fragments = bytearray(data)
                        continue
                elif op == 0:  # continuation
                    if fragments is None:
                        continue
                    if len(fragments) + len(data) > _MAX_FRAME_BYTES:
                        break
                    fragments.extend(data)
                    if not fin:
                        continue
                    payload = bytes(fragments)
                    fragments = None
                else:
                    continue
                try:
                    msg = json.loads(payload)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    self._inbox.put(msg)
        except (OSError, ValueError, struct.error):
            pass
        finally:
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
        listed: list[dict] = []
        cursor = None
        seen_cursors: set[str] = set()
        for _ in range(50):
            params: dict = {"limit": 100}
            if cursor:
                params["cursor"] = cursor
            page = d.call("thread/list", params)
            batch = page.get("data") or []
            if isinstance(batch, list):
                listed.extend(t for t in batch if isinstance(t, dict))
            next_cursor = page.get("nextCursor") or page.get("cursor")
            if not next_cursor or not isinstance(next_cursor, str) or next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
            if len({t.get("id") for t in listed if t.get("id") in loaded}) >= len(loaded):
                break
        return [t for t in listed if t.get("id") in loaded]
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
    parts: list[str] = []
    total_len = 0
    sent_len = 0
    last_sent = ""
    end = time.monotonic() + timeout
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
            parts.clear()
            total_len = sent_len = 0
            last_sent = ""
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
                plan_text = item.get("text")
                if plan_text:
                    capped = str(plan_text)[:OUTPUT_MAX_CHARS]
                    parts = [capped]
                    total_len = len(capped)
        if method in ("item/agentMessage/delta", "item/plan/delta"):
            delta = str(params.get("delta", ""))
            if delta and total_len < OUTPUT_MAX_CHARS:
                delta = delta[:OUTPUT_MAX_CHARS - total_len]
                parts.append(delta)
                total_len += len(delta)
                if on_chunk is not None and (
                        not sent_len or total_len - sent_len >= 64
                        or "\n" in delta or re.search(r"[.!?](?:\s|$)", delta)):
                    chunk_text = "".join(parts).strip()
                    if chunk_text and chunk_text != last_sent:
                        sent_len = total_len
                        last_sent = chunk_text
                        try:
                            on_chunk(chunk_text)
                        except Exception:
                            pass
        elif method == "turn/completed":
            status = (params.get("turn") or {}).get("status")
            if (conversation or desktop) and status != "completed":
                return None, f"codex turn {status}"
            out = "".join(parts).strip()
            if out:
                if on_chunk is not None and out != last_sent:
                    try:
                        on_chunk(out)
                    except Exception:
                        pass
                return out, ""
            return None, f"codex answered nothing ({status})"


def ask_workspace(conversation, prompt, *, cwd, exe, env, model, effort, timeout, cancel, on_chunk, image):
    """Use Codex's own Plan Mode and saved thread, gating workspace features on trust."""
    if cancel and cancel.is_set():
        return None, "codex was cancelled"
    if not exe:
        return None, "codex is not installed"
    try:
        with Daemon(exe, own=True, cwd=cwd, env=env) as d:
            params = {"cwd": cwd} if cwd else {}
            if model:
                params["model"] = model
            if not conversation.implementing:
                params["sandbox"] = "read-only"
                params["approvalPolicy"] = "never"
            if not getattr(conversation, "trusted", False):
                params["config"] = {
                    "features.hooks": False,
                    "features.apps": False,
                    "project_doc_max_bytes": 0,
                }
            keep_history = getattr(conversation, "keep_history", True) is not False
            if not keep_history and not conversation.native_id:
                params["ephemeral"] = True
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
            if answer and keep_history:
                conversation.native_id = fid
            return answer, reason
    except (DaemonError, KeyError) as exc:
        return None, f"Codex session unavailable: {exc}"
