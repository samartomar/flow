"""Optional ChatGPT/Codex subscription backend for NOCA (pure stdlib).

Zero new dependencies and zero `urllib` imports. Routes NOCA multimodal turns
through the user's already-authenticated local `codex` CLI:
- `CodexSession` keeps a warm persistent `codex app-server` JSON-RPC daemon
  (`flow.codex_daemon.Daemon(own=True)`) across turns to eliminate cold CLI
  startup latency, falling back transparently to `chat_once(...)` if needed.
- `chat_once(...)` runs a one-shot read-only `codex exec -i ...` turn with
  shell tool and web search disabled.
- `CodexOpenAIBridge` exposes a loopback-only authenticated OpenAI-compatible
  bridge so `noca-agent` can also use Codex without API keys.
"""

from __future__ import annotations

import atexit
import base64
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

from . import codex_daemon

CODEX_ENDPOINT = "codex://local"
_CODEX_MODELS: tuple[tuple[str, str], ...] = (
    ("codex-default", "ChatGPT (Codex default)"),
    ("gpt-5.4", "GPT-5.4 (Codex)"),
    ("gpt-5.3-codex", "GPT-5.3 Codex"),
)
_CANDIDATE_PATHS: tuple[str, ...] = (
    "/opt/homebrew/bin/codex",
    "/usr/local/bin/codex",
    "/Applications/Codex.app/Contents/Resources/codex",
)
_DATA_URL_RE = re.compile(r"^data:image/(?P<ext>[a-z0-9+.-]+);base64,(?P<data>.+)$", re.I | re.S)
_SESSION_IDLE_SEC = 300.0
_DEFAULT_SESSION_LOCK = threading.Lock()
_DEFAULT_SESSION: CodexSession | None = None


def resolve_codex_binary() -> str | None:
    """Return an absolute executable path to `codex`, or None if unavailable."""
    home = Path.home()
    candidates = [
        *[Path(p) for p in _CANDIDATE_PATHS],
        home / ".local" / "bin" / "codex",
        home / ".codex" / "packages" / "standalone" / "current" / "bin" / "codex",
    ]
    for path in candidates:
        try:
            if path.is_file() and os.access(path, os.X_OK):
                return str(path.resolve())
        except OSError:
            continue
    found = shutil.which("codex")
    if found:
        try:
            p = Path(found).resolve()
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
        except OSError:
            return found
    return None


def codex_models() -> list[dict]:
    """Return available Codex subscription model descriptors when `codex` is installed."""
    if not resolve_codex_binary():
        return []
    return [
        {
            "id": mid,
            "label": label,
            "base_url": CODEX_ENDPOINT,
            "source": "codex",
            "vision": True,
            "free": False,
            "remote": False,
        }
        for mid, label in _CODEX_MODELS
    ]


_ATEXIT_REGISTERED = False


def _extract_prompt_and_images_bytes(messages: list[dict]) -> tuple[str, list[tuple[str, str, bytes]]]:
    """Flatten OpenAI chat messages with escaped XML role fencing and extract images."""
    sections: list[str] = []
    images: list[tuple[str, str, bytes]] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        raw_role = str(msg.get("role") or "user").strip().lower()
        role = re.sub(r"[^a-z0-9_-]", "", raw_role) or "user"
        content = msg.get("content")
        text_parts: list[str] = []
        if isinstance(content, str):
            if content.strip():
                text_parts.append(html.escape(content.strip(), quote=False))
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                ptype = str(part.get("type") or "")
                if ptype == "text":
                    t = str(part.get("text") or "").strip()
                    if t:
                        text_parts.append(html.escape(t, quote=False))
                elif ptype == "image_url":
                    img_obj = part.get("image_url") or {}
                    url = str(img_obj.get("url") if isinstance(img_obj, dict) else img_obj or "").strip()
                    m = _DATA_URL_RE.match(url)
                    if not m:
                        continue
                    ext_raw = m.group("ext").lower()
                    ext = "jpg" if ext_raw in ("jpeg", "jpg") else ("png" if ext_raw == "png" else "webp")
                    try:
                        raw_bytes = base64.b64decode(m.group("data"))
                    except (ValueError, TypeError):
                        continue
                    images.append((url, ext, raw_bytes))
                    text_parts.append(f"[Attached image {len(images)}]")
        if text_parts:
            body = "\n".join(text_parts)
            sections.append(f'<message role="{role}">\n{body}\n</message>')
    return "\n\n".join(sections), images


def _extract_prompt_and_images(messages: list[dict], tmp_dir: Path) -> tuple[str, list[Path]]:
    """Flatten OpenAI chat messages and materialize base64 image parts into `tmp_dir`."""
    prompt, img_items = _extract_prompt_and_images_bytes(messages)
    images: list[Path] = []
    for idx, (_url, ext, raw_bytes) in enumerate(img_items, 1):
        img_path = tmp_dir / f"img_{idx}.{ext}"
        img_path.write_bytes(raw_bytes)
        images.append(img_path)
    return prompt, images


class CodexSession:
    """Warm persistent `codex app-server` JSON-RPC session backed by `flow.codex_daemon.Daemon`.

    Reuses one live daemon process and ephemeral read-only thread across turns so
    repeated multimodal turns avoid cold `codex exec` startup overhead.
    """

    def __init__(
        self,
        *,
        codex_bin: str | None = None,
        idle_timeout_sec: float = _SESSION_IDLE_SEC,
        daemon_factory=None,
    ) -> None:
        self._codex_bin = codex_bin
        self._idle_timeout_sec = max(10.0, float(idle_timeout_sec))
        self._daemon_factory = daemon_factory
        self._lock = threading.Lock()
        self._daemon: codex_daemon.Daemon | None = None
        self._cwd_dir: tempfile.TemporaryDirectory[str] | None = None
        self._thread_id: str = ""
        self._thread_model: str = ""
        self._last_used: float = 0.0

    def _close_locked(self) -> None:
        d, self._daemon = self._daemon, None
        cwd_dir, self._cwd_dir = self._cwd_dir, None
        self._thread_id = ""
        self._thread_model = ""
        if d is not None:
            try:
                d.close()
            except Exception:
                pass
        if cwd_dir is not None:
            try:
                cwd_dir.cleanup()
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _ensure_thread_locked(self, model_id: str, *, reset_thread: bool = False) -> tuple[codex_daemon.Daemon, str]:
        now = time.monotonic()
        if self._daemon is not None and self._last_used and (now - self._last_used) > self._idle_timeout_sec:
            self._close_locked()
        if self._daemon is not None and getattr(self._daemon, "proc", None) is not None:
            if self._daemon.proc.poll() is not None:
                self._close_locked()
        if self._daemon is None:
            exe = self._codex_bin or resolve_codex_binary()
            if not exe:
                raise codex_daemon.DaemonError("Codex CLI not found. Install Codex and sign in with ChatGPT first.")
            if self._daemon_factory is not None:
                self._daemon = self._daemon_factory(exe)
            else:
                self._cwd_dir = tempfile.TemporaryDirectory(prefix="flow-codex-cwd-")
                self._daemon = codex_daemon.Daemon(exe, own=True, cwd=self._cwd_dir.name)
            self._thread_id = ""
            self._thread_model = ""
        mid = str(model_id or "").strip()
        if mid == "codex-default":
            mid = ""
        if reset_thread or not self._thread_id or self._thread_model != mid:
            params: dict = {
                "ephemeral": True,
                "sandbox": "read-only",
                "approvalPolicy": "never",
                "config": {
                    "web_search": "disabled",
                    "mcp_servers": {},
                    "features.shell_tool": False,
                    "features.hooks": False,
                    "features.apps": False,
                    "features.plugins": False,
                    "features.multi_agent": False,
                    "features.memories": False,
                    "features.view_image": False,
                    "skills.include_instructions": False,
                    "project_doc_max_bytes": 0,
                },
            }
            if mid:
                params["model"] = mid
            session = self._daemon.call("thread/start", params, timeout=30.0)
            tid = str(((session.get("thread") or {}).get("id")) or "")
            if not tid:
                raise codex_daemon.DaemonError("codex app-server did not return a thread id")
            self._thread_id = tid
            self._thread_model = mid
        self._last_used = time.monotonic()
        return self._daemon, self._thread_id

    def _run_turn(
        self,
        d: codex_daemon.Daemon,
        thread_id: str,
        prompt: str,
        img_paths: list[Path],
        *,
        timeout: float,
        cancel: threading.Event | None = None,
    ) -> str:
        turn_input: list[dict] = [{"type": "text", "text": prompt or "Reply briefly."}]
        for p in img_paths:
            turn_input.append({"type": "localImage", "path": str(p)})
        turn = d.call("turn/start", {"threadId": thread_id, "input": turn_input}, timeout=30.0)
        turn_id = str(((turn.get("turn") or {}).get("id")) or "")
        parts: list[str] = []
        end = time.monotonic() + max(5.0, float(timeout))
        while True:
            if cancel is not None and cancel.is_set():
                codex_daemon._interrupt(d, thread_id, turn_id)
                raise RuntimeError("Codex turn cancelled.")
            if time.monotonic() >= end:
                codex_daemon._interrupt(d, thread_id, turn_id)
                raise TimeoutError(f"Codex timed out after {timeout:.0f}s")
            note = d.next_note(0.1)
            if note is None:
                continue
            params = note.get("params") or {}
            if params.get("threadId") not in (thread_id, None):
                continue
            note_turn_id = params.get("turnId")
            if turn_id and note_turn_id not in (turn_id, None, ""):
                continue
            method = note.get("method")
            if method == "item/started" and (params.get("item") or {}).get("type") == "agentMessage":
                parts.clear()
            elif method in ("item/agentMessage/delta", "item/plan/delta"):
                delta = str(params.get("delta") or "")
                if delta:
                    parts.append(delta)
            elif method == "turn/completed":
                status = str((params.get("turn") or {}).get("status") or "")
                out = "".join(parts).strip()
                if status == "completed" and out:
                    return out
                if status != "completed":
                    raise codex_daemon.DaemonError(f"codex turn {status}")
                raise codex_daemon.DaemonError("codex returned an empty response")

    def chat(
        self,
        messages: list[dict],
        *,
        model_id: str = "",
        timeout: float = 45.0,
        cancel: threading.Event | None = None,
        reset_thread: bool = False,
    ) -> str:
        """Run one turn on the warm app-server, falling back to `chat_once` if the daemon fails."""
        prompt, img_items = _extract_prompt_and_images_bytes(messages)
        with self._lock:
            try:
                d, tid = self._ensure_thread_locked(model_id, reset_thread=reset_thread)
                with tempfile.TemporaryDirectory(prefix="flow-codex-s-") as tmp:
                    tmp_dir = Path(tmp)
                    img_paths: list[Path] = []
                    for idx, (_url, ext, raw_bytes) in enumerate(img_items, 1):
                        p = tmp_dir / f"img_{idx}.{ext}"
                        p.write_bytes(raw_bytes)
                        img_paths.append(p)
                    reply = self._run_turn(d, tid, prompt, img_paths, timeout=timeout, cancel=cancel)
                    self._last_used = time.monotonic()
                    return reply
            except (codex_daemon.DaemonError, KeyError, OSError):
                self._close_locked()
            except RuntimeError:
                self._close_locked()
                raise
        return chat_once(messages, model_id=model_id, timeout=timeout, codex_bin=self._codex_bin)


def chat_persistent(
    messages: list[dict],
    *,
    model_id: str = "",
    timeout: float = 45.0,
    cancel: threading.Event | None = None,
    session: CodexSession | None = None,
    reset_thread: bool = False,
) -> str:
    """Execute a turn using a warm shared `CodexSession` (with automatic `chat_once` fallback)."""
    global _DEFAULT_SESSION, _ATEXIT_REGISTERED
    if session is not None:
        return session.chat(messages, model_id=model_id, timeout=timeout, cancel=cancel, reset_thread=reset_thread)
    with _DEFAULT_SESSION_LOCK:
        if _DEFAULT_SESSION is None:
            _DEFAULT_SESSION = CodexSession()
            if not _ATEXIT_REGISTERED:
                atexit.register(close_default_session)
                _ATEXIT_REGISTERED = True
        sess = _DEFAULT_SESSION
    return sess.chat(messages, model_id=model_id, timeout=timeout, cancel=cancel, reset_thread=reset_thread)


def close_default_session() -> None:
    global _DEFAULT_SESSION
    with _DEFAULT_SESSION_LOCK:
        sess, _DEFAULT_SESSION = _DEFAULT_SESSION, None
    if sess is not None:
        sess.close()


def chat_once(
    messages: list[dict],
    *,
    model_id: str = "",
    timeout: float = 45.0,
    codex_bin: str | None = None,
) -> str:
    """Execute one read-only non-interactive `codex exec` turn and return its reply."""
    exe = codex_bin or resolve_codex_binary()
    if not exe:
        raise RuntimeError("Codex CLI not found. Install Codex and sign in with ChatGPT first.")
    with tempfile.TemporaryDirectory(prefix="flow-codex-") as tmp:
        tmp_dir = Path(tmp)
        prompt, images = _extract_prompt_and_images(messages, tmp_dir)
        out_path = tmp_dir / "reply.txt"
        cmd = [
            exe,
            "exec",
            "-s", "read-only",
            "--skip-git-repo-check",
            "--ephemeral",
            "-c", 'web_search="disabled"',
            "-c", "mcp_servers={}",
            "-c", "features.shell_tool=false",
            "-c", "features.hooks=false",
            "-c", "features.apps=false",
            "-c", "features.plugins=false",
            "-c", "features.multi_agent=false",
            "-c", "features.memories=false",
            "-c", "features.view_image=false",
            "-c", "skills.include_instructions=false",
            "-c", "project_doc_max_bytes=0",
            "-c", 'model_reasoning_effort="low"',
            "-o", str(out_path),
        ]
        mid = str(model_id or "").strip()
        if mid and mid != "codex-default":
            cmd.extend(["-m", mid])
        for img in images:
            cmd.extend(["-i", str(img)])
        cmd.append("-")
        proc = subprocess.run(
            cmd,
            input=prompt or "Reply briefly.",
            capture_output=True,
            text=True,
            cwd=str(tmp_dir),
            timeout=max(5.0, float(timeout)),
            check=False,
        )
        if out_path.is_file():
            reply = out_path.read_text(encoding="utf-8", errors="replace").strip()
            if reply:
                return reply
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
            raise RuntimeError(f"Codex failed: {err[:240]}")
        return (proc.stdout or "").strip()


class CodexOpenAIBridge:
    """Loopback-only authenticated OpenAI-compatible HTTP bridge backed by `codex exec`."""

    def __init__(self, *, codex_bin: str | None = None, use_persistent: bool = True) -> None:
        self._codex_bin = codex_bin
        self._use_persistent = bool(use_persistent and codex_bin is None)
        self._session: CodexSession | None = CodexSession() if self._use_persistent else None
        self.token = secrets.token_urlsafe(24)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1" if self.port else ""

    def start(self) -> str:
        if self._server is not None and self.port:
            return self.base_url
        bridge = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _authorized(self) -> bool:
                auth = self.headers.get("Authorization") or ""
                return secrets.compare_digest(auth, f"Bearer {bridge.token}")

            def _send_json(self, code: int, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                if not self._authorized():
                    self._send_json(401, {"error": {"message": "unauthorized"}})
                    return
                if self.path.rstrip("/") == "/v1/models":
                    self._send_json(
                        200,
                        {"object": "list", "data": [{"id": mid, "object": "model"} for mid, _ in _CODEX_MODELS]},
                    )
                    return
                self._send_json(404, {"error": {"message": "not found"}})

            def do_POST(self) -> None:  # noqa: N802
                if not self._authorized():
                    self._send_json(401, {"error": {"message": "unauthorized"}})
                    return
                if self.path.rstrip("/") != "/v1/chat/completions":
                    self._send_json(404, {"error": {"message": "not found"}})
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    self._send_json(400, {"error": {"message": "invalid Content-Length"}})
                    return
                if length <= 0 or length > 20_000_000:
                    self._send_json(400, {"error": {"message": "invalid body size"}})
                    return
                try:
                    req = json.loads(self.rfile.read(length).decode("utf-8"))
                    messages = req.get("messages") or []
                    model_id = str(req.get("model") or "codex-default")
                    if bridge._session is not None:
                        reply = bridge._session.chat(messages, model_id=model_id, timeout=90.0)
                    else:
                        reply = chat_once(messages, model_id=model_id, timeout=90.0, codex_bin=bridge._codex_bin)
                except Exception as exc:
                    self._send_json(502, {"error": {"message": str(exc)}})
                    return
                self._send_json(
                    200,
                    {
                        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
                        "object": "chat.completion",
                        "created": int(time.time()),
                        "model": model_id,
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": reply},
                                "finish_reason": "stop",
                            }
                        ],
                    },
                )

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        srv.daemon_threads = True
        self.port = int(srv.server_address[1])
        self._server = srv
        t = threading.Thread(target=srv.serve_forever, daemon=True, name="flow-codex-bridge")
        self._thread = t
        t.start()
        return self.base_url

    def close(self) -> None:
        srv, self._server = self._server, None
        sess, self._session = self._session, None
        self.port = 0
        if sess is not None:
            sess.close()
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
