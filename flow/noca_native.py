"""Pure-stdlib JSONL client for Flow's native macOS `flow-noca-ctrl` daemon.

Zero network imports (`urllib`, `http.client`, `socket` forbidden). Communicates
strictly over stdin/stdout pipes with the Swift helper (`native/flow_noca_ctrl.swift`),
which uses macOS ScreenCaptureKit, CGEvent, Accessibility, and Vision frameworks.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
CTRL_SOURCE = REPO_ROOT / "native" / "flow_noca_ctrl.swift"
CTRL_BINARY = Path.home() / ".flow" / "bin" / "flow-noca-ctrl"
BUNDLE_MACOS = Path.home() / "Applications" / "Flow.app" / "Contents" / "MacOS" / "flow-noca-ctrl"
BUNDLE_RESOURCES = Path.home() / "Applications" / "Flow.app" / "Contents" / "Resources"
FLOW_EVENT_MARKER = 0x464C4F57
_COMPILE_LOCK = threading.Lock()


def _init_session_event_marker() -> int:
    raw = os.environ.get("FLOW_NOCA_EVENT_MARKER", "").strip()
    if raw:
        try:
            val = int(raw, 0)
            if 0 < val <= 0x7FFFFFFFFFFFFFFF:
                return val
        except ValueError:
            pass
    return secrets.randbits(63) or FLOW_EVENT_MARKER


SESSION_EVENT_MARKER = _init_session_event_marker()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bundled_ctrl_binary(
    source: Path = CTRL_SOURCE,
    bundle_bin: Path = BUNDLE_MACOS,
    resources_dir: Path = BUNDLE_RESOURCES,
) -> Path | None:
    """Return the signed bundled `flow-noca-ctrl` only when its source hash matches."""
    if not bundle_bin.is_file() or not source.is_file():
        return None
    src_hash_file = resources_dir / "flow-noca-ctrl.sha256"
    bin_hash_file = resources_dir / "flow-noca-ctrl-bin.sha256"
    if not src_hash_file.is_file() or not bin_hash_file.is_file():
        return None
    try:
        if src_hash_file.read_text(encoding="utf-8").strip() != _sha256_file(source):
            return None
        if bin_hash_file.read_text(encoding="utf-8").strip() != _sha256_file(bundle_bin):
            return None
    except OSError:
        return None
    return bundle_bin


def ensure_ctrl_binary(source: Path = CTRL_SOURCE, target: Path = CTRL_BINARY) -> Path | None:
    """Return a ready `flow-noca-ctrl` binary, compiling from Swift source if needed."""
    if sys.platform != "darwin":
        return None
    bundled = bundled_ctrl_binary(source=source)
    if bundled is not None:
        return bundled
    if not source.is_file():
        return None
    stamp = target.with_suffix(".sha256")
    bin_stamp = target.with_suffix(".bin.sha256")
    with _COMPILE_LOCK:
        try:
            src_hash = _sha256_file(source)
        except OSError:
            return None
        if target.is_file() and stamp.is_file() and bin_stamp.is_file():
            try:
                if (
                    stamp.read_text(encoding="utf-8").strip() == src_hash
                    and bin_stamp.read_text(encoding="utf-8").strip() == _sha256_file(target)
                ):
                    return target
            except OSError:
                pass
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as tf:
                tmp = Path(tf.name)
            proc = subprocess.run(
                [
                    "/usr/bin/xcrun", "swiftc", "-O", "-warnings-as-errors",
                    "-swift-version", "5", "-parse-as-library",
                    "-o", str(tmp), str(source),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            if proc.returncode != 0:
                tmp.unlink(missing_ok=True)
                return None
            bin_hash = _sha256_file(tmp)
            os.replace(tmp, target)
            tmp = None
        except (OSError, subprocess.TimeoutExpired):
            if tmp is not None:
                tmp.unlink(missing_ok=True)
            return None
        try:
            stamp.write_text(src_hash + "\n", encoding="utf-8")
            bin_stamp.write_text(bin_hash + "\n", encoding="utf-8")
        except OSError:
            return None
        return target


def paint_black_rects_rgb(rgb: Any, rects: Sequence[Sequence[float]]) -> tuple[Any, int]:
    """Paint `[x, y, w, h]` rectangles solid black `(0, 0, 0)` on a copy of an RGB numpy array.

    Safely clamps coordinates to image bounds and returns `(masked_copy, masked_count)`.
    """
    masked = rgb.copy()
    if masked.ndim < 2 or not rects:
        return masked, 0
    h, w = int(masked.shape[0]), int(masked.shape[1])
    if h <= 0 or w <= 0:
        return masked, 0
    count = 0
    for rect in rects:
        if not rect or len(rect) != 4:
            continue
        try:
            rx, ry, rw, rh = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(rx) and math.isfinite(ry) and math.isfinite(rw) and math.isfinite(rh)):
            continue
        if rw <= 0 or rh <= 0:
            continue
        x1 = max(0, min(w, int(round(rx))))
        y1 = max(0, min(h, int(round(ry))))
        x2 = max(0, min(w, int(round(rx + rw))))
        y2 = max(0, min(h, int(round(ry + rh))))
        if x2 <= x1 or y2 <= y1:
            continue
        masked[y1:y2, x1:x2] = 0
        count += 1
    return masked, count


def _parse_route(route: str) -> tuple[str, dict[str, str]]:
    """Split a route like `/screenshot/?root_id=win-1` into `(path, query_dict)` without `urllib`."""
    raw = str(route or "").strip()
    if "?" not in raw:
        return raw, {}
    path, qs = raw.split("?", 1)
    params: dict[str, str] = {}
    for pair in qs.split("&"):
        if not pair:
            continue
        if "=" in pair:
            k, v = pair.split("=", 1)
            params[k.strip()] = v.strip()
        else:
            params[pair.strip()] = ""
    return path, params


class NativeMacController:
    """Thread-safe persistent JSONL stdin/stdout client for `flow-noca-ctrl`."""

    def __init__(
        self,
        *,
        binary: Path | None = None,
        hud_pid_fn: Callable[[], int | None] | None = None,
        exclude_pids_fn: Callable[[], Sequence[int] | None] | None = None,
        mask_password_fields: bool = False,
        mask_password_fn: Callable[[], bool] | None = None,
        command: Sequence[str] | None = None,
    ) -> None:
        self._binary_override = binary
        self._command_override = list(command) if command is not None else None
        self._hud_pid_fn = hud_pid_fn
        self._exclude_pids_fn = exclude_pids_fn
        self._mask_password_fields = bool(mask_password_fields)
        self._mask_password_fn = mask_password_fn
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._pending: dict[str, tuple[subprocess.Popen, threading.Event, dict[str, Any]]] = {}
        self._next_id = 0
        self._closed = False

    def _resolve_command(self) -> list[str] | None:
        if self._command_override is not None:
            return list(self._command_override)
        binary = self._binary_override if self._binary_override is not None else ensure_ctrl_binary()
        if binary is None or not Path(binary).is_file():
            return None
        return [str(binary)]

    def available(self) -> bool:
        """Return True when the native controller helper binary/command is usable."""
        if self._command_override is not None:
            return True
        if sys.platform != "darwin" and self._binary_override is None:
            return False
        binary = self._binary_override if self._binary_override is not None else ensure_ctrl_binary()
        return binary is not None and Path(binary).is_file()

    def permissions(self, *, timeout: float = 1.5, force: bool = False) -> dict[str, bool]:
        """Return cached TCC permissions reported by `flow-noca-ctrl` (`health`)."""
        now = time.monotonic()
        cached = getattr(self, "_perm_cache", None)
        cached_at = float(getattr(self, "_perm_cache_at", 0.0) or 0.0)
        if not force and isinstance(cached, dict) and (now - cached_at) < 5.0:
            return dict(cached)
        if not self.available():
            out = {"screen_access": False, "ax_trusted": False, "post_access": False}
            self._perm_cache = out
            self._perm_cache_at = now
            return dict(out)
        resp = self._send_command({"cmd": "health"}, timeout=timeout)
        if not isinstance(resp, dict) or not resp.get("ok"):
            out = {"screen_access": False, "ax_trusted": False, "post_access": False}
        else:
            out = {
                "screen_access": bool(resp.get("screen_access")),
                "ax_trusted": bool(resp.get("ax_trusted")),
                "post_access": bool(resp.get("post_access")),
            }
        self._perm_cache = out
        self._perm_cache_at = now
        return dict(out)

    def can_capture(self) -> bool:
        """Return True when native helper is available and holds Screen Recording access."""
        return self.available() and bool(self.permissions().get("screen_access"))

    def can_act(self) -> bool:
        """Return True when native helper is available and holds Accessibility/post access."""
        if not self.available():
            return False
        perms = self.permissions()
        return bool(perms.get("ax_trusted") or perms.get("post_access"))

    def _should_mask_password_fields(self) -> bool:
        if callable(self._mask_password_fn):
            try:
                return bool(self._mask_password_fn())
            except Exception:
                return True
        return self._mask_password_fields

    def _exclude_pids(self) -> list[int]:
        pids = [os.getpid()]
        if os.environ.get("FLOW_HUD_ALLOW_CAPTURE") != "1":
            if callable(self._hud_pid_fn):
                try:
                    hud_pid = self._hud_pid_fn()
                    if isinstance(hud_pid, int) and not isinstance(hud_pid, bool) and hud_pid > 0 and hud_pid not in pids:
                        pids.append(hud_pid)
                except Exception:
                    pass
            if callable(self._exclude_pids_fn):
                try:
                    extra = self._exclude_pids_fn() or ()
                    for pid in extra:
                        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and pid not in pids:
                            pids.append(pid)
                except Exception:
                    pass
        return pids

    def excludes_hud(self) -> bool:
        """Return True when capture exclusion is enabled and a valid HUD/overlay PID is excluded."""
        if os.environ.get("FLOW_HUD_ALLOW_CAPTURE") == "1":
            return False
        if callable(self._hud_pid_fn):
            try:
                hud_pid = self._hud_pid_fn()
                if isinstance(hud_pid, int) and not isinstance(hud_pid, bool) and hud_pid > 0:
                    return True
            except Exception:
                pass
        if callable(self._exclude_pids_fn):
            try:
                extra = self._exclude_pids_fn() or ()
                if any(isinstance(p, int) and not isinstance(p, bool) and p > 0 for p in extra):
                    return True
            except Exception:
                pass
        return False

    def _spawn_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["FLOW_NOCA_EVENT_MARKER"] = str(SESSION_EVENT_MARKER)
        return env

    def _ensure_started(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            if self._proc is not None and self._proc.poll() is None:
                return True
            cmd = self._resolve_command()
            if not cmd:
                return False
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=self._spawn_env(),
                    text=True,
                    encoding="utf-8",
                    bufsize=1,
                )
            except OSError:
                return False
            reader = threading.Thread(
                target=self._read_loop,
                args=(proc,),
                daemon=True,
                name="noca-ctrl-reader",
            )
            self._proc = proc
            self._reader = reader
            reader.start()
            return True

    @staticmethod
    def _close_proc_streams(proc: subprocess.Popen) -> None:
        for stream in (proc.stdin, proc.stdout):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    def _fail_pending(self, proc: subprocess.Popen, error: str) -> None:
        with self._lock:
            if self._proc is proc:
                self._proc = None
            pending: list[tuple[threading.Event, dict[str, Any]]] = []
            to_remove: list[str] = []
            for req_id, (p, ev, box) in self._pending.items():
                if p is proc:
                    pending.append((ev, box))
                    to_remove.append(req_id)
            for req_id in to_remove:
                self._pending.pop(req_id, None)
        self._close_proc_streams(proc)
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=0.5)
            else:
                proc.wait(timeout=0.1)
        except Exception:
            pass
        for ev, box in pending:
            box["response"] = {"ok": False, "code": "daemon_exited", "error": error}
            ev.set()

    def _read_loop(self, proc: subprocess.Popen) -> None:
        stream = proc.stdout
        if stream is None:
            self._fail_pending(proc, "Controller stdout closed")
            return
        try:
            for line in stream:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except (json.JSONDecodeError, ValueError):
                    continue
                if not isinstance(msg, dict):
                    continue
                req_id = msg.get("id")
                if req_id is None:
                    continue
                key = str(req_id)
                with self._lock:
                    entry = self._pending.pop(key, None)
                if entry is not None:
                    _p, ev, box = entry
                    box["response"] = msg
                    ev.set()
        except Exception:
            pass
        finally:
            self._fail_pending(proc, "Native controller daemon exited")

    def _send_command(self, cmd_payload: dict[str, Any], *, timeout: float = 15.0) -> dict[str, Any]:
        last_err: dict[str, Any] = {"ok": False, "code": "unavailable", "error": "Native controller unavailable"}
        for attempt in range(2):
            if not self._ensure_started():
                return last_err
            with self._lock:
                proc = self._proc
                if proc is None or proc.poll() is not None or proc.stdin is None:
                    self._proc = None
                    last_err = {"ok": False, "code": "daemon_exited", "error": "Native controller not running"}
                    continue
                self._next_id += 1
                req_id = f"req-{self._next_id}"
                ev = threading.Event()
                box: dict[str, Any] = {}
                self._pending[req_id] = (proc, ev, box)

            payload = dict(cmd_payload)
            payload["id"] = req_id
            line = json.dumps(payload, ensure_ascii=False) + "\n"
            write_ok = False
            with self._write_lock:
                try:
                    if proc.stdin is not None and proc.poll() is None:
                        proc.stdin.write(line)
                        proc.stdin.flush()
                        write_ok = True
                except (OSError, ValueError):
                    write_ok = False

            if not write_ok:
                with self._lock:
                    self._pending.pop(req_id, None)
                self._fail_pending(proc, "Failed to write to native controller")
                last_err = {"ok": False, "code": "write_failed", "error": "Failed to write to native controller"}
                continue

            if not ev.wait(timeout=max(0.05, float(timeout))):
                with self._lock:
                    self._pending.pop(req_id, None)
                return {"ok": False, "code": "timeout", "error": f"Native controller timed out after {timeout:.2f}s"}

            resp = box.get("response")
            if isinstance(resp, dict):
                if resp.get("code") == "daemon_exited" and attempt == 0 and not self._closed:
                    last_err = resp
                    time.sleep(0.05)
                    continue
                return resp
            return {"ok": False, "code": "invalid_response", "error": "Invalid controller response"}
        return last_err

    def request(
        self,
        method: str,
        route: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Translate HTTP-style computer routes to native JSONL daemon commands."""
        verb = str(method or "GET").strip().upper()
        path, params = _parse_route(route)
        norm_path = path.rstrip("/") or "/"
        body = payload if isinstance(payload, dict) else {}

        if verb == "GET" and norm_path == "/screenshot":
            try:
                max_edge = int(params.get("max_edge") or body.get("max_edge") or 1280)
                quality = float(body.get("quality") or 0.78)
                window_id = int(body["window_id"]) if body.get("window_id") is not None else None
            except (TypeError, ValueError):
                return {"ok": False, "code": "invalid_params", "error": "Invalid numeric screenshot parameter"}
            cmd: dict[str, Any] = {
                "cmd": "capture",
                "exclude_pids": self._exclude_pids(),
                "max_edge": max_edge,
                "format": str(params.get("format") or body.get("format") or "jpeg"),
                "quality": quality,
                "mask_password_fields": bool(body.get("mask_password_fields", self._should_mask_password_fields())),
            }
            if params.get("luma_only") in ("1", "true", "yes") or body.get("luma_only"):
                cmd["luma_only"] = True
            if params.get("root_id"):
                cmd["root_id"] = params["root_id"]
            elif body.get("root_id"):
                cmd["root_id"] = str(body["root_id"])
            if window_id is not None:
                cmd["window_id"] = window_id
            if body.get("mask_rects"):
                cmd["mask_rects"] = body["mask_rects"]
            resp = self._send_command(cmd, timeout=timeout)
            if not resp.get("ok"):
                return resp
            state_out: dict[str, Any] = {
                "header": {"state_id": str(resp.get("state_id") or "")},
                "geometry": resp.get("geometry") or {},
                "image": {
                    "base64": str(resp.get("base64") or ""),
                    "media_type": str(resp.get("media_type") or "image/jpeg"),
                },
                "cursor": resp.get("cursor") or {},
                "front_window": resp.get("front_window") or {},
                "masked_count": int(resp.get("masked_count") or 0),
            }
            luma_b64 = str(resp.get("luma_b64") or "")
            if luma_b64:
                state_out["luma"] = {
                    "base64": luma_b64,
                    "width": int(resp.get("luma_w") or 64),
                    "height": int(resp.get("luma_h") or 36),
                }
            if isinstance(resp.get("frame_gate"), dict):
                state_out["frame_gate"] = dict(resp["frame_gate"])
            return {"ok": True, "data": {"state": state_out}}

        if verb == "POST" and norm_path == "/actions":
            cmd = {
                "cmd": "actions",
                "actions": list(body.get("actions") or []),
                "glide": bool(body.get("glide", True)),
            }
            if body.get("restore_cursor"):
                cmd["restore_cursor"] = body["restore_cursor"]
            if body.get("state_id"):
                cmd["state_id"] = body["state_id"]
            resp = self._send_command(cmd, timeout=timeout)
            if isinstance(resp, dict):
                out = dict(resp)
                results = list(resp.get("results") or []) if isinstance(resp.get("results"), list) else []
                out.setdefault("data", {"results": results})
                return out
            return resp

        if verb == "GET" and norm_path == "/accessibility/windows":
            resp = self._send_command({"cmd": "ax_windows"}, timeout=timeout)
            if not resp.get("ok"):
                return resp
            roots_out = []
            for r in resp.get("roots") or []:
                if isinstance(r, dict):
                    item = dict(r)
                    item.setdefault("provider", "macos_ax")
                    roots_out.append(item)
            return {
                "ok": True,
                "data": {
                    "roots": roots_out,
                    "front_window": resp.get("front_window") or {},
                },
            }

        if verb in ("GET", "POST") and norm_path == "/accessibility/snapshot":
            cmd = {"cmd": "ax_snapshot"}
            if body.get("max_nodes") is not None:
                cmd["max_nodes"] = int(body["max_nodes"])
            scope = body.get("scope")
            if isinstance(scope, dict) and scope.get("root_id"):
                cmd["root_id"] = str(scope["root_id"])
            elif params.get("root_id"):
                cmd["root_id"] = params["root_id"]
            if body.get("pid") is not None:
                cmd["pid"] = int(body["pid"])
            resp = self._send_command(cmd, timeout=timeout)
            if not resp.get("ok"):
                return resp
            outline = list(resp.get("outline") or [])
            front_win = resp.get("front_window") or {}
            state_id = str(resp.get("state_id") or f"native-ax-{uuid.uuid4().hex[:12]}")
            return {
                "ok": True,
                "data": {
                    "outline": outline,
                    "front_window": front_win,
                    "state": {
                        "header": {"state_id": state_id},
                        "outline": outline,
                        "front_window": front_win,
                    },
                },
            }

        return {"ok": False, "code": "unsupported_route", "error": f"Unsupported route: {verb} {route}"}

    def ax_press(self, ref: str, *, timeout: float = 4.0) -> bool:
        """Invoke AXPress on a cached accessibility ref without moving the cursor."""
        clean = str(ref or "").strip()
        if not clean:
            return False
        resp = self._send_command({"cmd": "ax_press", "ref": clean}, timeout=timeout)
        return bool(resp.get("ok") and resp.get("dispatched", True))

    def ocr(self, image_b64: str, *, level: str = "fast", timeout: float = 1.0) -> list[dict[str, Any]]:
        """Run Vision OCR on a base64 image and return normalized `0..1000` top-left items."""
        if not image_b64:
            return []
        resp = self._send_command(
            {"cmd": "ocr", "base64": str(image_b64), "level": "accurate" if level == "accurate" else "fast"},
            timeout=timeout,
        )
        if not resp.get("ok"):
            return []
        items = resp.get("items")
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def copy_region(
        self,
        raw_bytes: bytes,
        img_w: int,
        img_h: int,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        timeout: float = 4.0,
    ) -> bool:
        """Crop a normalized `[0..1000]` image region in-memory and copy PNG bytes to clipboard."""
        del img_w, img_h
        if not raw_bytes:
            return False
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        resp = self._send_command(
            {
                "cmd": "copy_region",
                "base64": b64,
                "x1": float(x1),
                "y1": float(y1),
                "x2": float(x2),
                "y2": float(y2),
            },
            timeout=timeout,
        )
        return bool(resp.get("ok"))

    def _release_modifiers_oneshot(self, *, timeout: float) -> bool:
        cmd = self._resolve_command()
        if not cmd:
            return False
        proc: subprocess.Popen | None = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=self._spawn_env(),
                text=True,
                encoding="utf-8",
            )
            payload = (
                json.dumps({"cmd": "release_modifiers", "id": "rel-1"}) + "\n"
                + json.dumps({"cmd": "quit", "id": "quit-1"}) + "\n"
            )
            stdout, _ = proc.communicate(payload, timeout=max(0.5, float(timeout)))
            for raw in (stdout or "").splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except (json.JSONDecodeError, ValueError):
                    continue
                if isinstance(msg, dict) and msg.get("id") == "rel-1":
                    return bool(msg.get("ok"))
            return proc.returncode == 0
        except subprocess.TimeoutExpired:
            if proc is not None:
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
            return False
        except Exception:
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
            return False
        finally:
            if proc is not None:
                self._close_proc_streams(proc)

    def release_modifiers(self, *, timeout: float = 2.0) -> bool:
        """Unconditionally release stuck modifier keys and mouse buttons."""
        with self._lock:
            running = (not self._closed) and self._proc is not None and self._proc.poll() is None
        if running:
            resp = self._send_command({"cmd": "release_modifiers"}, timeout=timeout)
            if bool(resp.get("ok")):
                return True
        return self._release_modifiers_oneshot(timeout=timeout)

    def close(self) -> None:
        """Cleanly shut down the daemon, releasing modifiers before terminating."""
        with self._lock:
            self._closed = True
            proc, self._proc = self._proc, None
            pending = list(self._pending.values())
            self._pending.clear()
        for _p, ev, box in pending:
            box["response"] = {"ok": False, "code": "closed", "error": "Native controller closed"}
            ev.set()
        if proc is not None:
            if proc.poll() is None:
                try:
                    with self._write_lock:
                        if proc.stdin is not None and proc.poll() is None:
                            proc.stdin.write('{"cmd":"quit"}\n')
                            proc.stdin.flush()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.terminate()
                        proc.wait(timeout=0.5)
                    except subprocess.TimeoutExpired:
                        try:
                            proc.kill()
                            proc.wait(timeout=0.5)
                        except Exception:
                            pass
                    except Exception:
                        pass
            self._close_proc_streams(proc)
