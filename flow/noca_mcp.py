"""Opt-in local MCP stdio server (`python -m flow.noca_mcp`) for Flow / NOCA.

Pure stdlib JSON-RPC 2.0 NDJSON transport with:
- One-way mode latch (`dry_run` < `guide` < `review` < `act`): clients can only downgrade
- Default dry-run `flow_act(live=False)` and Privacy Shield gate on live actions
- Strictly read-only `flow_resume_status`
- Orphan reaping on client disconnect (EOF) or cancelled-call timeout (default 30s)
- Loopback-only, symlink-rejecting `BridgeConfig` (`0o700` dir, `0o600` file, 32-byte token)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from typing import Any, IO

MODE_ORDER: tuple[str, ...] = ("dry_run", "guide", "review", "act")
DEFAULT_BRIDGE_DIR = Path.home() / ".flow" / "mcp"
DEFAULT_BRIDGE_FILE = DEFAULT_BRIDGE_DIR / "bridge.json"
PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "flow-noca", "version": "1.0.0"}


def clamp_mode(requested: str, ceiling: str) -> str:
    """Return the weaker of `requested` and `ceiling` (one-way downgrade latch)."""
    req = str(requested or "").strip().lower()
    ceil = str(ceiling or "").strip().lower()
    req_idx = MODE_ORDER.index(req) if req in MODE_ORDER else 0
    ceil_idx = MODE_ORDER.index(ceil) if ceil in MODE_ORDER else 0
    return MODE_ORDER[min(req_idx, ceil_idx)]


def _check_no_symlink(target: Path) -> None:
    if target.parent.is_symlink():
        raise ValueError(f"Refusing symlink parent directory: {target.parent}")
    if target.is_symlink():
        raise ValueError(f"Refusing symlink target file: {target}")


class BridgeConfig:
    """Loopback-only bridge config with strict permissions and symlink refusal."""

    @classmethod
    def write(
        cls,
        path: Path = DEFAULT_BRIDGE_FILE,
        *,
        port: int = 0,
        token: str | None = None,
        ceiling_mode: str = "review",
    ) -> dict:
        target = Path(path)
        _check_no_symlink(target)
        norm_ceiling = str(ceiling_mode or "").strip().lower()
        if norm_ceiling not in MODE_ORDER:
            raise ValueError(f"ceiling_mode must be one of {MODE_ORDER}")
        target.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(target.parent, 0o700)
        _check_no_symlink(target)

        eff_token = str(token).strip() if token else secrets.token_hex(32)
        if not eff_token:
            eff_token = secrets.token_hex(32)
        cfg = {
            "host": "127.0.0.1",
            "port": int(port),
            "token": eff_token,
            "ceiling_mode": norm_ceiling,
        }
        tmp = target.with_name(f".{target.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(tmp), flags, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(cfg, indent=2) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            _check_no_symlink(target)
            os.replace(tmp, target)
            os.chmod(target, 0o600)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        return cfg

    @classmethod
    def read(cls, path: Path = DEFAULT_BRIDGE_FILE) -> dict | None:
        target = Path(path)
        _check_no_symlink(target)
        if not target.exists():
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(target), flags)
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            data = json.loads(fh.read())
        if not isinstance(data, dict):
            raise ValueError("Bridge config must be a JSON object.")
        if data.get("host") != "127.0.0.1":
            raise ValueError("Bridge config host must be loopback 127.0.0.1.")
        tok = data.get("token")
        if not isinstance(tok, str) or not tok.strip():
            raise ValueError("Bridge config token must be a non-empty string.")
        return data


def print_client_config(
    client: str,
    *,
    python_exe: str | None = None,
    cwd: str | None = None,
) -> str:
    """Return copy-pasteable MCP configuration for Claude, Cursor, or Codex."""
    key = str(client or "").strip().lower()
    py = python_exe or sys.executable
    args = ["-m", "flow.noca_mcp"]
    if key in ("claude", "cursor"):
        entry: dict[str, Any] = {"command": py, "args": args}
        if cwd:
            entry["cwd"] = str(cwd)
        return json.dumps({"mcpServers": {"flow": entry}}, indent=2)
    if key == "codex":
        lines = [
            "[mcp_servers.flow]",
            f"command = {json.dumps(py)}",
            f"args = {json.dumps(args)}",
        ]
        if cwd:
            lines.append(f"cwd = {json.dumps(str(cwd))}")
        return "\n".join(lines)
    raise ValueError(f"Unsupported client {client!r}; expected one of claude, codex, cursor.")


TOOLS: list[dict[str, Any]] = [
    {
        "name": "flow_observe",
        "description": "Observe the current screen, front window geometry, optional AX controls, and optional image (elided when unchanged).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_image": {"type": "boolean", "default": True},
                "since_observation_id": {"type": "string", "default": ""},
                "include_ax": {"type": "boolean", "default": True},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "flow_act",
        "description": "Preview or execute desktop actions. Defaults strictly to live=false (dry-run preview). Respects ceiling_mode and Privacy Shield.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "actions": {"type": "array", "items": {"type": "object"}},
                "live": {"type": "boolean", "default": False},
                "return_observation": {"type": "boolean", "default": True},
            },
            "required": ["actions"],
            "additionalProperties": False,
        },
    },
    {
        "name": "flow_annotate",
        "description": "Draw read-only whiteboard annotations on Flow's native HUD overlay.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "object"}},
                "clear": {"type": "boolean", "default": False},
            },
            "required": ["items"],
            "additionalProperties": False,
        },
    },
    {
        "name": "flow_run_task",
        "description": "Run a Flow/NOCA computer task clamped by the one-way ceiling mode latch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal": {"type": "string"},
                "mode": {"type": "string", "enum": list(MODE_ORDER), "default": "review"},
                "wait": {"type": "boolean", "default": True},
            },
            "required": ["goal"],
            "additionalProperties": False,
        },
    },
    {
        "name": "flow_status",
        "description": "Return active task snapshot, steps, and pending approval metadata.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "flow_resume_status",
        "description": "Strictly read-only check of whether the human approved or resumed a paused task locally. Never approves or resumes.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "flow_stop",
        "description": "Immediately stop any active task and release stuck modifier keys.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class FlowMcpServer:
    """Stdio JSON-RPC 2.0 NDJSON MCP server with safety gates and orphan reaping."""

    def __init__(
        self,
        backend: Any,
        *,
        ceiling_mode: str = "review",
        orphan_timeout_sec: float = 30.0,
    ) -> None:
        norm_ceiling = str(ceiling_mode or "").strip().lower()
        if norm_ceiling not in MODE_ORDER:
            raise ValueError(f"ceiling_mode must be one of {MODE_ORDER}")
        self.backend = backend
        self.ceiling_mode = norm_ceiling
        self.orphan_timeout_sec = float(orphan_timeout_sec)
        self._lock = threading.Lock()
        self._owns_active_task = False
        self._cancel_ts: float | None = None
        self._last_obs_id = ""
        self._last_img_hash = ""

    def _observe_impl(
        self,
        *,
        include_image: bool = True,
        since_observation_id: str = "",
        include_ax: bool = True,
    ) -> dict[str, Any]:
        raw = self.backend.observe(
            include_image=include_image,
            since_observation_id=since_observation_id,
            include_ax=include_ax,
        )
        if not isinstance(raw, dict):
            raw = {}
        img_b64 = str(raw.get("image_base64") or "")
        media_type = str(raw.get("media_type") or "image/jpeg")
        img_hash = hashlib.sha256(img_b64.encode("ascii", errors="ignore")).hexdigest() if img_b64 else ""

        with self._lock:
            since = str(since_observation_id or "").strip()
            raw_obs_id = str(raw.get("observation_id") or "")
            unchanged = bool(raw.get("unchanged"))
            if since and not unchanged:
                if img_hash and img_hash == self._last_img_hash and since == self._last_obs_id:
                    unchanged = True
                elif not img_hash and raw_obs_id and raw_obs_id == since:
                    unchanged = True
            obs_id = raw_obs_id or (img_hash[:16] if img_hash else self._last_obs_id or "obs-0")
            if img_hash:
                self._last_img_hash = img_hash
            self._last_obs_id = obs_id

        result: dict[str, Any] = {
            "observation_id": obs_id,
            "unchanged": unchanged,
            "front_window": raw.get("front_window") or {},
            "geometry": raw.get("geometry") or {},
        }
        if include_ax:
            result["ax_controls"] = list(raw.get("ax_controls") or [])
        if include_image and not unchanged and img_b64:
            result["image_base64"] = img_b64
            result["media_type"] = media_type
        return result

    def _privacy_block_reason(self) -> str | None:
        check_fn = getattr(self.backend, "check_privacy", None)
        if callable(check_fn):
            reason = check_fn()
            return str(reason) if reason else None
        return None

    def _tool_observe(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._observe_impl(
            include_image=bool(args.get("include_image", True)),
            since_observation_id=str(args.get("since_observation_id") or ""),
            include_ax=bool(args.get("include_ax", True)),
        )

    def _tool_act(self, args: dict[str, Any]) -> dict[str, Any]:
        actions = args.get("actions")
        if not isinstance(actions, list):
            raise ValueError("actions must be a list of action objects.")
        live = bool(args.get("live", False))
        return_observation = bool(args.get("return_observation", True))

        if not live:
            resp: dict[str, Any] = {
                "ok": True,
                "dry_run": True,
                "executed": False,
                "actions": actions,
                "note": "Dry-run preview only. Pass live=true to execute.",
            }
        elif self.ceiling_mode in ("dry_run", "guide"):
            resp = {
                "ok": False,
                "blocked": True,
                "dry_run": True,
                "executed": False,
                "actions": actions,
                "reason": f"Live execution blocked by ceiling_mode={self.ceiling_mode!r}.",
            }
        else:
            blocked_reason = self._privacy_block_reason()
            if blocked_reason:
                resp = {
                    "ok": False,
                    "blocked": True,
                    "executed": False,
                    "reason": blocked_reason,
                }
            elif self.ceiling_mode == "review":
                resp = {
                    "ok": False,
                    "blocked": True,
                    "dry_run": True,
                    "executed": False,
                    "actions": actions,
                    "reason": "review mode requires human approval — use flow_run_task(mode='review') or set ceiling to 'act'",
                }
            else:
                with self._lock:
                    self._owns_active_task = True
                    self._cancel_ts = None
                raw = self.backend.act(actions, live=True)
                resp = dict(raw) if isinstance(raw, dict) else {"ok": True, "executed": True}
                resp.setdefault("ok", True)
                resp.setdefault("executed", True)
                resp.setdefault("dry_run", False)

        if return_observation:
            resp["observation"] = self._observe_impl(include_image=True, include_ax=True)
        return resp

    def _tool_annotate(self, args: dict[str, Any]) -> dict[str, Any]:
        items = args.get("items")
        if not isinstance(items, list):
            raise ValueError("items must be a list of annotation objects.")
        clear = bool(args.get("clear", False))
        raw = self.backend.annotate(items, clear=clear)
        resp = dict(raw) if isinstance(raw, dict) else {"ok": True}
        resp.setdefault("ok", True)
        resp.setdefault("count", len(items))
        resp.setdefault("clear", clear)
        return resp

    def _tool_run_task(self, args: dict[str, Any]) -> dict[str, Any]:
        goal = str(args.get("goal") or "").strip()
        if not goal:
            raise ValueError("goal must be a non-empty string.")
        requested_mode = str(args.get("mode") or "review").strip().lower()
        effective_mode = clamp_mode(requested_mode, self.ceiling_mode)
        wait = bool(args.get("wait", True))
        with self._lock:
            self._owns_active_task = True
            self._cancel_ts = None
        raw = self.backend.run_task(goal, mode=effective_mode, wait=wait)
        resp = dict(raw) if isinstance(raw, dict) else {}
        resp["mode"] = effective_mode
        resp["requested_mode"] = requested_mode
        resp["clamped"] = effective_mode != requested_mode
        return resp

    def _tool_status(self, _args: dict[str, Any]) -> dict[str, Any]:
        raw = self.backend.status()
        return dict(raw) if isinstance(raw, dict) else {}

    def _tool_resume_status(self, _args: dict[str, Any]) -> dict[str, Any]:
        """Strictly read-only check of whether the human approved/resumed locally."""
        fn = getattr(self.backend, "resume_status", None)
        if callable(fn):
            raw = fn()
            data = dict(raw) if isinstance(raw, dict) else {}
        else:
            snap = self.backend.status()
            task = (snap.get("task") or {}) if isinstance(snap, dict) else {}
            st = str(task.get("status") or "idle")
            data = {
                "status": st,
                "paused": st == "paused",
                "awaiting_input": st == "awaiting_input",
                "resumed": st in ("running", "planning", "executing"),
            }
        data.setdefault("status", "idle")
        data["paused"] = bool(data.get("paused", data["status"] == "paused"))
        data["awaiting_input"] = bool(data.get("awaiting_input", data["status"] == "awaiting_input"))
        data["resumed"] = bool(data.get("resumed", False))
        data["read_only"] = True
        return data

    def _tool_stop(self, _args: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._owns_active_task = False
            self._cancel_ts = None
        raw = self.backend.stop()
        resp = dict(raw) if isinstance(raw, dict) else {}
        resp.setdefault("stopped", True)
        return resp

    def cancel_active(self, now: float | None = None) -> None:
        """Record a client-side cancellation timestamp for orphan timeout reaping."""
        with self._lock:
            if self._owns_active_task:
                self._cancel_ts = time.monotonic() if now is None else float(now)

    def heartbeat(self) -> None:
        """Clear pending orphan-cancel timer on client activity."""
        with self._lock:
            self._cancel_ts = None

    def check_orphan_timeout(self, now: float | None = None) -> bool:
        """Reap owned active execution if cancelled and idle >= `orphan_timeout_sec`."""
        should_reap = False
        with self._lock:
            if self._owns_active_task and self._cancel_ts is not None:
                ts = time.monotonic() if now is None else float(now)
                if ts - self._cancel_ts >= self.orphan_timeout_sec:
                    should_reap = True
        if should_reap:
            self._reap_orphan()
            return True
        return False

    def _reap_orphan(self) -> None:
        with self._lock:
            owns = self._owns_active_task
            self._owns_active_task = False
            self._cancel_ts = None
        if owns:
            try:
                self.backend.stop()
            except Exception:
                pass

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any] | None:
        handlers = {
            "flow_observe": self._tool_observe,
            "flow_act": self._tool_act,
            "flow_annotate": self._tool_annotate,
            "flow_run_task": self._tool_run_task,
            "flow_status": self._tool_status,
            "flow_resume_status": self._tool_resume_status,
            "flow_stop": self._tool_stop,
        }
        fn = handlers.get(name)
        if fn is None:
            return None
        return fn(args)

    def handle_message(self, raw_line: str) -> dict[str, Any] | None:
        """Handle one NDJSON JSON-RPC 2.0 line and return a response dict or None."""
        try:
            msg = json.loads(raw_line)
        except (json.JSONDecodeError, ValueError):
            return _jsonrpc_error(None, -32700, "Parse error")
        if not isinstance(msg, dict):
            return _jsonrpc_error(None, -32600, "Invalid Request")

        req_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params")
        if params is None:
            params = {}

        if method == "notifications/initialized":
            return None
        if method == "notifications/cancelled":
            self.cancel_active()
            return None
        if req_id is None and method.startswith("notifications/"):
            return None

        if method == "initialize":
            return _jsonrpc_result(req_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": dict(SERVER_INFO),
            })
        if method == "ping":
            return _jsonrpc_result(req_id, {})
        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": [dict(t) for t in TOOLS]})
        if method == "tools/call":
            if not isinstance(params, dict):
                return _jsonrpc_error(req_id, -32602, "Invalid params")
            name = str(params.get("name") or "")
            args = params.get("arguments")
            if args is None:
                args = {}
            if not isinstance(args, dict):
                return _jsonrpc_error(req_id, -32602, "Tool arguments must be an object")
            try:
                out = self._dispatch_tool(name, args)
            except ValueError as exc:
                return _jsonrpc_error(req_id, -32602, str(exc))
            except Exception as exc:
                return _jsonrpc_result(req_id, {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}],
                    "isError": True,
                })
            if out is None:
                return _jsonrpc_error(req_id, -32602, f"Unknown tool: {name}")
            is_err = bool(out.get("ok") is False)
            payload: dict[str, Any] = {
                "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
            }
            if is_err:
                payload["isError"] = True
            return _jsonrpc_result(req_id, payload)

        return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")

    def serve(self, stdin: IO[str] | None = None, stdout: IO[str] | None = None) -> None:
        """Serve NDJSON JSON-RPC 2.0 requests until EOF, reaping orphans on disconnect."""
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout
        try:
            for line in in_stream:
                raw = line.strip()
                if not raw:
                    continue
                self.heartbeat()
                resp = self.handle_message(raw)
                if resp is not None:
                    out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
                    out_stream.flush()
        finally:
            self._reap_orphan()


class LocalNocaBackend:
    """Default local backend wrapping `NocaManager` and its `NativeMacController`."""

    def __init__(self, mgr: Any) -> None:
        self.mgr = mgr

    def _ctrl(self):
        return getattr(self.mgr, "_native_ctrl", None)

    def _front_window(self) -> dict[str, Any]:
        ctrl = self._ctrl()
        if ctrl is None:
            return {}
        try:
            env = ctrl.request("GET", "/accessibility/windows", timeout=2.0)
            return dict(((env.get("data") or {}).get("front_window")) or {})
        except Exception:
            return {}

    def check_privacy(self) -> str | None:
        from . import privacy_shield

        if not bool(getattr(self.mgr, "privacy_shield", True)):
            return None
        win = self._front_window()
        if not win:
            return None
        decision = privacy_shield.check_target(
            app=str(win.get("app_name") or win.get("app") or ""),
            title=str(win.get("title") or ""),
            enabled=True,
            extra_apps=getattr(self.mgr, "privacy_shield_apps", ()),
        )
        if decision.blocked:
            return decision.reason or "Privacy Shield blocked this window."
        return None

    def observe(
        self,
        *,
        include_image: bool = True,
        since_observation_id: str = "",
        include_ax: bool = True,
    ) -> dict[str, Any]:
        del since_observation_id
        ctrl = self._ctrl()
        if ctrl is None:
            return {"observation_id": "", "unchanged": False, "front_window": {}, "geometry": {}, "ax_controls": []}
        shot_env = ctrl.request("GET", "/screenshot/", timeout=8.0)
        state = ((shot_env.get("data") or {}).get("state")) or {}
        header = state.get("header") or {}
        image = state.get("image") or {}
        out: dict[str, Any] = {
            "observation_id": str(header.get("state_id") or ""),
            "unchanged": False,
            "front_window": state.get("front_window") or {},
            "geometry": state.get("geometry") or {},
        }
        if include_image:
            out["image_base64"] = str(image.get("base64") or "")
            out["media_type"] = str(image.get("media_type") or "image/jpeg")
        if include_ax:
            ax_env = ctrl.request("GET", "/accessibility/snapshot", timeout=2.0)
            out["ax_controls"] = list(((ax_env.get("data") or {}).get("outline")) or [])
        return out

    def act(self, actions: list[dict[str, Any]], *, live: bool = False) -> dict[str, Any]:
        if not live:
            return {"ok": True, "dry_run": True, "executed": False, "actions": actions}
        ctrl = self._ctrl()
        if ctrl is None:
            return {"ok": False, "executed": False, "error": "Native controller unavailable."}
        resp = ctrl.request("POST", "/actions", payload={"actions": actions}, timeout=10.0)
        return {"ok": bool(resp.get("ok")), "executed": bool(resp.get("ok")), "result": resp}

    def annotate(self, items: list[dict[str, Any]], *, clear: bool = False) -> dict[str, Any]:
        emit = getattr(self.mgr, "_emit_overlay_cue", None)
        if callable(emit):
            emit({"kind": "annotate", "items": [] if clear else items, "clear": clear})
        return {"ok": True, "count": 0 if clear else len(items), "clear": clear}

    def run_task(self, goal: str, *, mode: str = "review", wait: bool = True) -> dict[str, Any]:
        del wait
        try:
            snap = self.mgr.start_task(goal, execution_mode=mode)
        except TypeError as exc:
            if "execution_mode" not in str(exc):
                raise
            if hasattr(self.mgr, "configure"):
                self.mgr.configure(execution_mode=mode)
            snap = self.mgr.start_task(goal)
        task = (snap.get("task") or {}) if isinstance(snap, dict) else {}
        return {"task_id": str(task.get("task_id") or ""), "status": str(task.get("status") or "")}

    def status(self) -> dict[str, Any]:
        return self.mgr.snapshot() if callable(getattr(self.mgr, "snapshot", None)) else {}

    def stop(self) -> dict[str, Any]:
        if callable(getattr(self.mgr, "stop_task", None)):
            self.mgr.stop_task()
        ctrl = self._ctrl()
        if ctrl is not None:
            try:
                ctrl.release_modifiers()
            except Exception:
                pass
        return {"stopped": True}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="flow-noca-mcp", description="Flow / NOCA opt-in local MCP stdio server")
    parser.add_argument("--print-config", choices=("claude", "codex", "cursor"), help="Print client MCP config and exit")
    parser.add_argument("--ceiling-mode", choices=MODE_ORDER, default="review", help="Maximum execution mode allowed")
    args = parser.parse_args(argv)

    if args.print_config:
        print(print_client_config(args.print_config))
        return 0

    from . import noca

    mgr = noca.NocaManager()
    try:
        server = FlowMcpServer(LocalNocaBackend(mgr), ceiling_mode=args.ceiling_mode)
        server.serve(sys.stdin, sys.stdout)
    finally:
        mgr.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
