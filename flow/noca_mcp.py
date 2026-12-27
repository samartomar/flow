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
import math
import os
from pathlib import Path
import secrets
import signal
import stat
import sys
import threading
import time
from typing import Any, IO

from . import browser_bridge, noca_direct, privacy_shield

MODE_ORDER: tuple[str, ...] = ("dry_run", "guide", "review", "act")
DEFAULT_BRIDGE_DIR = Path.home() / ".flow" / "mcp"
DEFAULT_BRIDGE_FILE = DEFAULT_BRIDGE_DIR / "bridge.json"
PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "flow-noca", "version": "1.0.0"}
MAX_LINE_BYTES = 1_048_576
MIN_BRIDGE_TOKEN_LEN = 32
_MACOS_SYS_LINKS = frozenset({"/var", "/tmp", "/etc"})


def clamp_mode(requested: str, ceiling: str) -> str:
    """Return the weaker of `requested` and `ceiling` (one-way downgrade latch)."""
    req = str(requested or "").strip().lower()
    ceil = str(ceiling or "").strip().lower()
    req_idx = MODE_ORDER.index(req) if req in MODE_ORDER else 0
    ceil_idx = MODE_ORDER.index(ceil) if ceil in MODE_ORDER else 0
    return MODE_ORDER[min(req_idx, ceil_idx)]


def _check_no_symlink(target: Path) -> None:
    cur = target
    while True:
        if cur.is_symlink():
            if sys.platform == "darwin" and str(cur) in _MACOS_SYS_LINKS:
                try:
                    if os.lstat(cur).st_uid == 0:
                        cur = cur.parent
                        continue
                except OSError:
                    pass
            raise ValueError(f"Refusing symlink path component: {cur}")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def _verify_private_stat(st: os.stat_result, label: str) -> None:
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise ValueError(f"Refusing {label} not owned by current user.")
    if os.name == "posix" and (stat.S_IMODE(st.st_mode) & 0o077):
        raise ValueError(f"Refusing {label} with group/world-accessible permissions.")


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
        if isinstance(port, bool) or not isinstance(port, int) or not (0 <= port <= 65535):
            raise ValueError("port must be an integer in 0..65535")
        if token is not None:
            if not isinstance(token, str) or len(token.strip()) < MIN_BRIDGE_TOKEN_LEN:
                raise ValueError(f"Bridge config token must be at least {MIN_BRIDGE_TOKEN_LEN} characters.")
            eff_token = token.strip()
        else:
            eff_token = secrets.token_hex(32)

        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(target.parent, 0o700)
        _check_no_symlink(target)
        _verify_private_stat(os.lstat(target.parent), f"directory {target.parent}")

        cfg = {
            "host": "127.0.0.1",
            "port": port,
            "token": eff_token,
            "ceiling_mode": norm_ceiling,
        }
        tmp = target.with_name(f".{target.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(tmp), flags, 0o600)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(cfg, indent=2) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            _check_no_symlink(target)
            os.replace(tmp, target)
            os.chmod(target, 0o600)
            _verify_private_stat(os.lstat(target), f"config file {target}")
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
        _verify_private_stat(os.lstat(target.parent), f"directory {target.parent}")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(target), flags)
        try:
            _verify_private_stat(os.fstat(fd), f"config file {target}")
            with os.fdopen(fd, "r", encoding="utf-8") as fh:
                data = json.loads(fh.read())
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        if not isinstance(data, dict):
            raise ValueError("Bridge config must be a JSON object.")
        if data.get("host") != "127.0.0.1":
            raise ValueError("Bridge config host must be loopback 127.0.0.1.")
        port = data.get("port")
        if isinstance(port, bool) or not isinstance(port, int) or not (0 <= port <= 65535):
            raise ValueError("Bridge config port must be an integer in 0..65535.")
        ceiling = data.get("ceiling_mode")
        if not isinstance(ceiling, str) or ceiling.strip().lower() not in MODE_ORDER:
            raise ValueError(f"Bridge config ceiling_mode must be one of {MODE_ORDER}.")
        tok = data.get("token")
        if not isinstance(tok, str) or len(tok.strip()) < MIN_BRIDGE_TOKEN_LEN:
            raise ValueError(f"Bridge config token must be at least {MIN_BRIDGE_TOKEN_LEN} characters.")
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


def _require_bool(args: dict[str, Any], key: str, default: bool) -> bool:
    if key not in args or args[key] is None:
        return default
    val = args[key]
    if not isinstance(val, bool):
        raise ValueError(f"{key} must be a boolean.")
    return val


_MCP_CTRL_ACTIONS: frozenset[str] = frozenset({
    "click",
    "double_click",
    "right_click",
    "move",
    "move_pointer",
    "drag",
    "scroll",
    "type_text",
    "set_text",
    "select_text",
    "key_press",
    "hotkey",
})
_MCP_COORD_POINT_ACTIONS: frozenset[str] = frozenset({
    "click",
    "double_click",
    "right_click",
    "move",
    "move_pointer",
    "zoom_click",
})
_MCP_CLICK_ACTIONS: frozenset[str] = frozenset({
    "click",
    "double_click",
    "right_click",
})


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _validate_and_sanitize_actions(actions: Any, *, require_ctrl: bool = False) -> list[dict[str, Any]]:
    if not isinstance(actions, list):
        raise ValueError("actions must be a list of action objects.")
    if len(actions) > noca_direct.MAX_ACTIONS_PER_ROUND:
        raise ValueError(f"actions cannot exceed {noca_direct.MAX_ACTIONS_PER_ROUND} items per call.")
    sanitized: list[dict[str, Any]] = []
    for idx, item in enumerate(actions):
        if not isinstance(item, dict):
            raise ValueError(f"Action at index {idx} must be an object.")
        raw_name = str(item.get("action") or "").strip().lower()
        if require_ctrl and raw_name not in _MCP_CTRL_ACTIONS:
            raise ValueError(f"Unsupported controller action {raw_name!r} at index {idx}.")
        if raw_name in _MCP_COORD_POINT_ACTIONS:
            if require_ctrl and not (_is_finite_num(item.get("x")) and _is_finite_num(item.get("y"))):
                raise ValueError(f"Action {raw_name!r} at index {idx} requires numeric x and y.")
        if raw_name == "drag":
            if require_ctrl and not all(_is_finite_num(item.get(k)) for k in ("x1", "y1", "x2", "y2")):
                raise ValueError(f"Action 'drag' at index {idx} requires numeric x1, y1, x2, and y2.")
        if raw_name == "set_text":
            raw_text = item.get("text")
            if not isinstance(raw_text, str):
                raise ValueError(f"Action 'set_text' at index {idx} requires string text.")
            clean_set: dict[str, Any] = {"action": "set_text", "text": raw_text[:2000]}
            ref = str(item.get("ref") or (item.get("target") or {}).get("ref") if isinstance(item.get("target"), dict) else item.get("ref") or "").strip()[:40]
            if ref:
                clean_set["ref"] = ref
            lbl = str(item.get("label") or "").strip()[:48]
            if lbl:
                clean_set["label"] = lbl
            sanitized.append(clean_set)
            continue
        norm_item = item
        if raw_name == "move":
            norm_item = dict(item)
            norm_item["action"] = "move_pointer"
        clean = noca_direct._sanitize_action(norm_item)
        if clean is None:
            raise ValueError(f"Invalid or unsupported action at index {idx}.")
        sanitized.append(clean)
    return sanitized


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
        self._orphan_timer: threading.Timer | None = None
        self._last_obs_id = ""
        self._last_img_hash = ""

    def _observe_impl(
        self,
        *,
        include_image: bool = True,
        since_observation_id: str = "",
        include_ax: bool = True,
    ) -> dict[str, Any]:
        blocked_reason = self._privacy_block_reason()
        if blocked_reason:
            blocked_out: dict[str, Any] = {
                "ok": False,
                "blocked": True,
                "reason": blocked_reason,
                "observation_id": "",
                "unchanged": False,
                "front_window": {},
                "geometry": {},
            }
            if include_ax:
                blocked_out["ax_controls"] = []
            return blocked_out

        raw = self.backend.observe(
            include_image=include_image,
            since_observation_id=since_observation_id,
            include_ax=include_ax,
        )
        if not isinstance(raw, dict):
            raw = {}
        if raw.get("blocked") or raw.get("ok") is False:
            blocked_out = {
                "ok": False,
                "blocked": bool(raw.get("blocked", True)),
                "reason": str(raw.get("reason") or raw.get("error") or "Observation blocked."),
                "observation_id": "",
                "unchanged": False,
                "front_window": {},
                "geometry": {},
            }
            if include_ax:
                blocked_out["ax_controls"] = []
            return blocked_out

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
            include_image=_require_bool(args, "include_image", True),
            since_observation_id=str(args.get("since_observation_id") or ""),
            include_ax=_require_bool(args, "include_ax", True),
        )

    def _tool_act(self, args: dict[str, Any]) -> dict[str, Any]:
        is_local_backend = isinstance(self.backend, LocalNocaBackend)
        sanitized = _validate_and_sanitize_actions(args.get("actions"), require_ctrl=is_local_backend)
        live = _require_bool(args, "live", False)
        return_observation = _require_bool(args, "return_observation", True)

        if not live:
            resp: dict[str, Any] = {
                "ok": True,
                "dry_run": True,
                "executed": False,
                "actions": sanitized,
                "note": "Dry-run preview only. Pass live=true to execute.",
            }
        elif self.ceiling_mode in ("dry_run", "guide"):
            resp = {
                "ok": False,
                "blocked": True,
                "dry_run": True,
                "executed": False,
                "actions": sanitized,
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
                    "actions": sanitized,
                    "reason": "review mode requires human approval — use flow_run_task(mode='review') or set ceiling to 'act'",
                }
            else:
                front_win = self.backend._front_window() if callable(getattr(self.backend, "_front_window", None)) else {}
                risk = noca_direct.classify_action_risk(
                    sanitized,
                    front_app=str((front_win or {}).get("app_name") or (front_win or {}).get("app") or ""),
                    front_bundle_id=str((front_win or {}).get("bundle_id") or ""),
                    front_title=str((front_win or {}).get("title") or ""),
                )
                if risk.get("hand_only"):
                    resp = {
                        "ok": False,
                        "blocked": True,
                        "executed": False,
                        "actions": sanitized,
                        "reason": risk.get("reason") or "High-risk hand_only actions are blocked over MCP.",
                    }
                else:
                    with self._lock:
                        self._owns_active_task = True
                        self._cancel_ts = None
                    raw = self.backend.act(sanitized, live=True)
                    resp = dict(raw) if isinstance(raw, dict) else {"ok": True, "executed": True}
                    resp.setdefault("ok", True)
                    resp.setdefault("executed", bool(resp.get("ok")))
                    resp.setdefault("dry_run", False)

        if return_observation:
            resp["observation"] = self._observe_impl(include_image=True, include_ax=True)
        return resp

    def _tool_annotate(self, args: dict[str, Any]) -> dict[str, Any]:
        items = args.get("items")
        if not isinstance(items, list):
            raise ValueError("items must be a list of annotation objects.")
        clear = _require_bool(args, "clear", False)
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
        wait = _require_bool(args, "wait", True)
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
            timer, self._orphan_timer = self._orphan_timer, None
        if timer is not None:
            timer.cancel()
        raw = self.backend.stop()
        resp = dict(raw) if isinstance(raw, dict) else {}
        resp.setdefault("stopped", True)
        return resp

    def cancel_active(self, now: float | None = None) -> None:
        """Record a client-side cancellation timestamp and arm orphan reaper timer."""
        old_timer: threading.Timer | None = None
        new_timer: threading.Timer | None = None
        with self._lock:
            if self._owns_active_task:
                self._cancel_ts = time.monotonic() if now is None else float(now)
                old_timer, self._orphan_timer = self._orphan_timer, None
                if now is None and self.orphan_timeout_sec > 0.0:
                    new_timer = threading.Timer(self.orphan_timeout_sec, self.check_orphan_timeout)
                    new_timer.daemon = True
                    self._orphan_timer = new_timer
        if old_timer is not None:
            old_timer.cancel()
        if new_timer is not None:
            new_timer.start()

    def heartbeat(self) -> None:
        """Clear pending orphan-cancel timer on client activity."""
        with self._lock:
            self._cancel_ts = None
            timer, self._orphan_timer = self._orphan_timer, None
        if timer is not None:
            timer.cancel()

    def check_orphan_timeout(self, now: float | None = None) -> bool:
        """Reap owned active execution if cancelled and idle >= `orphan_timeout_sec`."""
        should_reap = False
        rearm_timer: threading.Timer | None = None
        with self._lock:
            if self._owns_active_task and self._cancel_ts is not None:
                ts = time.monotonic() if now is None else float(now)
                elapsed = ts - self._cancel_ts
                if elapsed >= self.orphan_timeout_sec:
                    should_reap = True
                elif now is None and self.orphan_timeout_sec > 0.0:
                    remaining = max(self.orphan_timeout_sec - elapsed, 0.005)
                    rearm_timer = threading.Timer(remaining, self.check_orphan_timeout)
                    rearm_timer.daemon = True
                    self._orphan_timer = rearm_timer
        if should_reap:
            self._reap_orphan()
            return True
        if rearm_timer is not None:
            rearm_timer.start()
        return False

    def _reap_orphan(self) -> None:
        with self._lock:
            owns = self._owns_active_task
            self._owns_active_task = False
            self._cancel_ts = None
            timer, self._orphan_timer = self._orphan_timer, None
        if timer is not None:
            timer.cancel()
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

        has_id = "id" in msg
        req_id = msg.get("id")
        if has_id and req_id is not None and (isinstance(req_id, bool) or not isinstance(req_id, (str, int))):
            return _jsonrpc_error(None, -32600, "Invalid Request")
        if "jsonrpc" in msg and msg["jsonrpc"] != "2.0":
            return _jsonrpc_error(req_id if has_id else None, -32600, "Invalid Request")

        raw_method = msg.get("method")
        if not isinstance(raw_method, str) or not raw_method:
            if not has_id:
                return None
            return _jsonrpc_error(req_id, -32600, "Invalid Request")
        method = raw_method
        params = msg.get("params")
        if params is None:
            params = {}

        if not has_id:
            if method == "notifications/cancelled":
                self.cancel_active()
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
            while True:
                line = in_stream.readline(MAX_LINE_BYTES + 1)
                if not line:
                    break
                if len(line) > MAX_LINE_BYTES:
                    err = _jsonrpc_error(None, -32600, "Invalid Request: line exceeds maximum length")
                    out_stream.write(json.dumps(err, ensure_ascii=False) + "\n")
                    out_stream.flush()
                    break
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
            if not isinstance(env, dict) or env.get("ok") is False:
                return {}
            data = env.get("data") or {}
            fw = data.get("front_window")
            if isinstance(fw, dict) and fw:
                return dict(fw)
            roots = data.get("roots") or []
            if isinstance(roots, list):
                focused = next((r for r in roots if isinstance(r, dict) and r.get("focused")), None)
                if focused is None:
                    focused = next((r for r in roots if isinstance(r, dict) and r.get("active")), None)
                if focused is not None:
                    return dict(focused)
            return {}
        except Exception:
            return {}

    def _locked_window(self) -> dict[str, Any] | None:
        lock = getattr(self.mgr, "_lock", None)
        if lock is not None:
            try:
                with lock:
                    lw = getattr(self.mgr, "_locked_window", None)
                    return dict(lw) if isinstance(lw, dict) else None
            except Exception:
                return None
        lw = getattr(self.mgr, "_locked_window", None)
        return dict(lw) if isinstance(lw, dict) else None

    def check_privacy(self) -> str | None:
        if not bool(getattr(self.mgr, "privacy_shield", True)):
            return None
        win = self._front_window()
        if not win:
            return "Unable to verify active window under Privacy Shield."
        app_name = str(win.get("app_name") or win.get("app") or "")
        title = str(win.get("title") or "")
        url = str(win.get("url") or "")
        norm_browser = browser_bridge.normalize_browser(app_name)
        if norm_browser or (app_name.strip().lower() in browser_bridge._ALL_BROWSERS):
            try:
                tab_info = browser_bridge.active_tab_info(app_name)
                if tab_info:
                    if tab_info[0]:
                        url = str(tab_info[0])
                    if not title and tab_info[1]:
                        title = str(tab_info[1])
            except Exception:
                pass
        decision = privacy_shield.check_target(
            app=app_name,
            title=title,
            url=url,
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
        blocked = self.check_privacy()
        if blocked:
            return {
                "ok": False,
                "blocked": True,
                "reason": blocked,
                "observation_id": "",
                "unchanged": False,
                "front_window": {},
                "geometry": {},
                "ax_controls": [],
            }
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
            raw_ax = list(((ax_env.get("data") or {}).get("outline")) or [])
            if bool(getattr(self.mgr, "privacy_shield", True)):
                raw_ax, _ = privacy_shield.redact_ax_nodes(raw_ax)
            out["ax_controls"] = raw_ax
        return out

    def act(self, actions: list[dict[str, Any]], *, live: bool = False) -> dict[str, Any]:
        try:
            sanitized = _validate_and_sanitize_actions(actions, require_ctrl=True)
        except ValueError as exc:
            return {"ok": False, "blocked": True, "executed": False, "error": str(exc), "reason": str(exc)}
        if not live:
            return {"ok": True, "dry_run": True, "executed": False, "actions": sanitized}
        blocked = self.check_privacy()
        if blocked:
            return {"ok": False, "blocked": True, "executed": False, "error": blocked, "reason": blocked}
        win = self._front_window()
        locked = self._locked_window()
        if locked:
            if not win:
                msg = "Locked window active: unable to verify front window."
                return {"ok": False, "blocked": True, "executed": False, "error": msg, "reason": msg}
            locked_root = str(locked.get("root_id") or "")
            win_root = str(win.get("root_id") or win.get("window_id") or "")
            locked_app = str(locked.get("app_name") or "").strip().lower()
            win_app = str(win.get("app_name") or win.get("app") or "").strip().lower()
            mismatch = (
                (locked_root and win_root and locked_root != win_root)
                or (locked_app and win_app and locked_app != win_app)
                or (not win_root and not win_app)
            )
            if mismatch:
                msg = f"Locked to {locked.get('app_name') or 'window'}; active window does not match."
                return {"ok": False, "blocked": True, "executed": False, "error": msg, "reason": msg}

        ctrl = self._ctrl()
        geometry: dict | None = None
        needs_geom = any(
            str(a.get("action") or "") in (_MCP_COORD_POINT_ACTIONS | {"drag", "scroll"})
            for a in sanitized
        )
        has_coord_clicks = any(str(a.get("action") or "") in _MCP_CLICK_ACTIONS for a in sanitized)
        if ctrl is not None and needs_geom:
            try:
                shot_env = ctrl.request("GET", "/screenshot/", timeout=4.0)
                if isinstance(shot_env, dict):
                    state = ((shot_env.get("data") or {}).get("state")) or {}
                    if isinstance(state.get("geometry"), dict):
                        geometry = dict(state["geometry"])
            except Exception:
                geometry = None
            if geometry is None and isinstance(win.get("bounds"), dict):
                wb = win["bounds"]
                try:
                    if float(wb.get("width", 0)) > 0 and float(wb.get("height", 0)) > 0:
                        geometry = {"capture_bounds_desktop_px": dict(wb)}
                except (TypeError, ValueError):
                    geometry = None

        ax_labels: list[str] = []
        if ctrl is not None and has_coord_clicks:
            try:
                ax_env = ctrl.request("GET", "/accessibility/snapshot", timeout=2.0)
                data = (ax_env.get("data") or {}) if isinstance(ax_env, dict) else {}
                outline = data.get("outline")
                if not isinstance(outline, list):
                    outline = (data.get("state") or {}).get("outline")
                if isinstance(outline, list) and outline:
                    ax_labels = noca_direct.collect_overlapping_ax_labels(
                        sanitized,
                        outline,
                        geometry=geometry,
                    )
            except Exception:
                ax_labels = []

        risk = noca_direct.classify_action_risk(
            sanitized,
            front_app=str(win.get("app_name") or win.get("app") or ""),
            front_bundle_id=str(win.get("bundle_id") or ""),
            front_title=str(win.get("title") or ""),
            ax_label=" ".join(ax_labels),
        )
        if risk.get("hand_only"):
            msg = str(risk.get("reason") or "High-risk hand_only actions are blocked over MCP.")
            return {"ok": False, "blocked": True, "executed": False, "error": msg, "reason": msg}
        if ctrl is None:
            return {"ok": False, "executed": False, "error": "Native controller unavailable."}

        ctrl_actions: list[dict[str, Any]] = []
        for act in sanitized:
            aname = str(act.get("action") or "")
            if aname == "set_text":
                target = {"ref": act["ref"]} if act.get("ref") else {"focused": True}
                ctrl_actions.append({"action": "set_text", "target": target, "text": act.get("text", "")})
                continue
            ctrl_act, _cue = noca_direct._translate_to_controller_action(act, geometry)
            if ctrl_act is None:
                msg = f"Unsupported controller action: {aname!r}."
                return {"ok": False, "blocked": True, "executed": False, "error": msg, "reason": msg}
            ctrl_actions.append(ctrl_act)

        resp = ctrl.request("POST", "/actions", payload={"actions": ctrl_actions}, timeout=10.0)
        if not isinstance(resp, dict):
            return {"ok": False, "executed": False, "error": "Invalid controller response."}
        if resp.get("blocked_secure_field"):
            err = str(resp.get("error") or "Blocked action in secure field.")
            return {"ok": False, "blocked": True, "executed": False, "error": err, "reason": err, "result": resp}
        results = resp.get("results")
        if results is None and isinstance(resp.get("data"), dict):
            results = resp["data"].get("results")
        has_failed_item = isinstance(results, list) and any(
            isinstance(r, dict) and r.get("dispatched") is False
            for r in results
        )
        if not resp.get("ok") or has_failed_item:
            err = str(resp.get("error") or "Controller failed to dispatch action.")
            return {"ok": False, "executed": False, "error": err, "reason": err, "result": resp}
        return {"ok": True, "executed": True, "result": resp}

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
            raise RuntimeError("Manager does not support scoped execution_mode without mutating profile.") from exc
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
    prev_sigterm = None
    installed_sigterm = False

    def _on_sigterm(_signum: int, _frame: Any) -> None:
        try:
            mgr.stop_task()
        except Exception:
            pass
        try:
            mgr.close()
        except Exception:
            pass
        raise SystemExit(0)

    if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):
        prev_sigterm = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, _on_sigterm)
        installed_sigterm = True
    try:
        server = FlowMcpServer(LocalNocaBackend(mgr), ceiling_mode=args.ceiling_mode)
        server.serve(sys.stdin, sys.stdout)
    finally:
        if installed_sigterm and prev_sigterm is not None:
            try:
                signal.signal(signal.SIGTERM, prev_sigterm)
            except Exception:
                pass
        mgr.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
