"""Pure-stdlib SQLite event tracker and native macOS overlay controller for NOCA.

Reads NOCA's live `tasks.sqlite3` in read-only mode to extract:
- The full planned step checklist with `completed` / `active` / `pending` states
- Exact screen coordinates and Accessibility target frames for `computer_action` calls
- Concise human-readable labels for the active tool call and action badges

Controls the optional native Swift helper (`native/flow_noca_hud.swift`) over JSONL
stdin/stdout with zero external dependencies and zero network access.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
HUD_SOURCE = REPO_ROOT / "native" / "flow_noca_hud.swift"
HUD_BINARY = Path.home() / ".flow" / "bin" / "flow-noca-hud"
BUNDLE_MACOS = Path.home() / "Applications" / "Flow.app" / "Contents" / "MacOS" / "flow-noca-hud"
BUNDLE_RESOURCES = Path.home() / "Applications" / "Flow.app" / "Contents" / "Resources"
DEFAULT_COORDINATE_SCALE = 1000


_NUMERIC_STEP_ID_RE = re.compile(r"^(?:step[-_ ]?)?\d+$", re.IGNORECASE)


def _human_step_label(step_id: str, description: str = "") -> str:
    raw_id = str(step_id or "").strip()
    if raw_id and not _NUMERIC_STEP_ID_RE.match(raw_id):
        text = raw_id.replace("-", " ").replace("_", " ").strip()
        return text[:1].upper() + text[1:]
    desc = " ".join(str(description or "").strip().split())
    if desc:
        short = re.split(r"(?<=[.;:])\s+", desc, maxsplit=1)[0].rstrip(".;:")
        if len(short) > 44:
            short = short[:43].rsplit(" ", 1)[0] + "…"
        return short[:1].upper() + short[1:]
    if raw_id:
        return raw_id if raw_id.lower().startswith("step") else f"Step {raw_id}"
    return "Working"


def _format_retry_label(data: dict) -> str:
    raw_status = data.get("status")
    status = int(raw_status) if isinstance(raw_status, int) and not isinstance(raw_status, bool) else 0
    raw_attempt = data.get("attempt")
    attempt = int(raw_attempt) if isinstance(raw_attempt, int) and not isinstance(raw_attempt, bool) else 0
    suffix = f" ({attempt})" if attempt > 1 else ""
    if status == 429:
        return f"Rate limited (429) · retrying{suffix}…"
    if status == 402:
        return f"Credits needed (402) · retrying{suffix}…"
    if status in (401, 403):
        return f"API key rejected ({status})"
    if 500 <= status < 600:
        return f"Provider error ({status}) · retrying{suffix}…"
    return "Retrying model request…"


def _describe_tool_action(tool: str, args: dict) -> str:
    name = (tool or "").strip().lower()
    if name == "terminal":
        cmd = str(args.get("shell_command") or "").strip().splitlines()
        snippet = cmd[0].strip() if cmd else ""
        if snippet:
            if len(snippet) > 36:
                snippet = snippet[:35] + "…"
            return f"Terminal: {snippet}"
        return "Running terminal command…"
    if name == "computer":
        if str(args.get("action") or "").lower() == "screenshot":
            return "Looking at screen…"
        return "Inspecting screen…"
    if name == "accessibility":
        cmd = str(args.get("command") or "").lower()
        if cmd == "windows":
            return "Finding window…"
        if cmd == "snapshot":
            return "Reading UI elements…"
        return "Inspecting window…"
    if name == "computer_action":
        actions = args.get("actions") or []
        first = actions[0] if isinstance(actions, list) and actions and isinstance(actions[0], dict) else {}
        act = str(first.get("action") or "").lower()
        if act in ("click", "double_click", "right_click", "drag", "move", "move_pointer"):
            return "Clicking on screen…"
        if act == "press":
            return "Pressing button…"
        if act in ("key_press", "type_text", "hotkey", "clipboard_write_and_paste"):
            return "Typing / pressing keys…"
        return "Acting on screen…"
    if name.startswith("browser"):
        return "Using browser…"
    return f"Running {tool}…" if tool else "Working…"


def _extract_node_name(node: dict) -> str:
    for field in ("name", "value", "description", "text"):
        raw = node.get(field)
        if isinstance(raw, dict) and raw.get("status") == "present":
            val = str(raw.get("value") or "").strip()
            if val:
                return val
        elif isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def _rect_from_bounds(bounds) -> list[float] | None:
    if not isinstance(bounds, dict):
        return None
    try:
        x = float(bounds["x"])
        y = float(bounds["y"])
        w = float(bounds["width"])
        h = float(bounds["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return [x, y, w, h]


def _anchor_point(rect: list[float], anchor: str) -> tuple[float, float]:
    x, y, w, h = rect
    a = (anchor or "center").lower()
    if "left" in a:
        px = x
    elif "right" in a:
        px = x + w
    else:
        px = x + w / 2.0
    if "top" in a:
        py = y
    elif "bottom" in a:
        py = y + h
    else:
        py = y + h / 2.0
    return px, py


def _clip_label(text: str, limit: int = 26) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1] + "…"


def _format_hotkey(keys: list) -> str:
    mapping = {
        "command": "⌘", "cmd": "⌘", "super": "⌘", "meta": "⌘",
        "shift": "⇧", "option": "⌥", "alt": "⌥", "control": "⌃", "ctrl": "⌃",
        "return": "↵", "enter": "↵", "escape": "Esc", "esc": "Esc",
        "backspace": "⌫", "delete": "⌫", "tab": "⇥", "space": "Space",
    }
    parts = []
    for k in keys:
        s = str(k or "").strip()
        if not s:
            continue
        parts.append(mapping.get(s.lower(), s.upper() if len(s) == 1 else s))
    return "".join(parts) if any(p in ("⌘", "⇧", "⌥", "⌃") for p in parts) else "+".join(parts)


def _format_action_label(action: dict, node_name: str = "") -> str:
    act = str(action.get("action") or "click").lower()
    if act in ("press", "invoke", "select", "expand", "collapse", "focus"):
        verb = act.capitalize()
        if node_name:
            return f'{verb} "{_clip_label(node_name, 16)}"'
        return verb
    if act == "click":
        count = int(action.get("count") or 1)
        verb = "Double-click" if count == 2 else ("Right-click" if action.get("button") == "right" else "Click")
        if node_name:
            return f'{verb} "{_clip_label(node_name, 16)}"'
        return verb
    if act == "type_text":
        return "Type text"
    if act == "clipboard_write_and_paste":
        return "Paste text"
    if act == "key_press":
        key = str(action.get("key") or "").strip()
        return f'Key "{key}"' if key else "Key press"
    if act == "hotkey":
        keys = action.get("keys") or []
        return _format_hotkey(keys) if isinstance(keys, list) and keys else "Hotkey"
    if act == "set_text":
        return "Set text"
    if act == "scroll":
        return f"Scroll {action.get('direction') or ''}".strip()
    if act == "drag":
        return "Drag"
    if act == "move_pointer":
        return "Move"
    return act.replace("_", " ").capitalize()


def _apply_geometry(px: float, py: float, geom: dict | None, *, from_grid: bool, coordinate_scale: int) -> tuple[float, float]:
    if not geom:
        return px, py
    cx, cy = px, py
    if from_grid and coordinate_scale > 0:
        img_w = geom.get("image_width_px")
        img_h = geom.get("image_height_px")
        if isinstance(img_w, (int, float)) and isinstance(img_h, (int, float)) and img_w > 0 and img_h > 0:
            cx = px * float(img_w) / float(coordinate_scale)
            cy = py * float(img_h) / float(coordinate_scale)
    tf = geom.get("capture_to_desktop_transform")
    if isinstance(tf, dict):
        try:
            a = float(tf.get("a", 1.0))
            b = float(tf.get("b", 0.0))
            c = float(tf.get("c", 0.0))
            d = float(tf.get("d", 1.0))
            tx = float(tf.get("tx", 0.0))
            ty = float(tf.get("ty", 0.0))
            return a * cx + b * cy + tx, c * cx + d * cy + ty
        except (TypeError, ValueError):
            pass
    scale = geom.get("display_scale")
    origin = geom.get("capture_origin_desktop_px") or {}
    if isinstance(scale, (int, float)) and scale > 0:
        ox = float(origin.get("x", 0.0)) if isinstance(origin, dict) else 0.0
        oy = float(origin.get("y", 0.0)) if isinstance(origin, dict) else 0.0
        return ox + cx / float(scale), oy + cy / float(scale)
    return cx, cy


class NocaOverlayTracker:
    """Incremental read-only parser for NOCA's `tasks.sqlite3` event log."""

    def __init__(self, *, coordinate_scale: int = DEFAULT_COORDINATE_SCALE) -> None:
        self.coordinate_scale = int(coordinate_scale) if coordinate_scale > 0 else DEFAULT_COORDINATE_SCALE
        self._task_id = ""
        self._last_seq = 0
        self._step_id = ""
        self._action_label = ""
        self._window_bounds: dict[str, list[float]] = {}
        self._active_window_bounds: list[float] | None = None
        self._ax_nodes: dict[str, dict[str, dict]] = {}
        self._latest_ax_nodes: dict[str, dict] = {}
        self._focused_bounds: list[float] | None = None
        self._geometry: dict[str, dict] = {}
        self._latest_geometry: dict | None = None
        self._started_cues: dict[str, bool] = {}
        self._background_ax = False

    def reset(self, task_id: str = "") -> None:
        self._task_id = task_id
        self._last_seq = 0
        self._step_id = ""
        self._action_label = ""
        self._window_bounds.clear()
        self._active_window_bounds = None
        self._ax_nodes.clear()
        self._latest_ax_nodes.clear()
        self._focused_bounds = None
        self._geometry.clear()
        self._latest_geometry = None
        self._started_cues.clear()
        self._background_ax = False

    def _remember_geometry(self, state_id: str | None, visual: dict | None) -> None:
        if not isinstance(visual, dict):
            return
        geom = visual.get("geometry")
        if not isinstance(geom, dict):
            return
        self._latest_geometry = geom
        if state_id:
            self._geometry[state_id] = geom

    def _record_ax_windows(self, data: dict) -> dict | None:
        roots = data.get("roots")
        if not isinstance(roots, list):
            return None
        chosen_active = None
        chosen_name = ""
        for root in roots:
            if not isinstance(root, dict):
                continue
            rid = str(root.get("root_id") or "")
            rect = _rect_from_bounds(root.get("bounds"))
            if rid and rect:
                self._window_bounds[rid] = rect
            if rect and (root.get("focused") or root.get("active")):
                chosen_active = rect
                chosen_name = str(root.get("app_name") or root.get("title") or "").strip()
        if chosen_active is not None:
            self._active_window_bounds = chosen_active
            return {
                "kind": "move",
                "x": round(chosen_active[0] + chosen_active[2] / 2.0, 1),
                "y": round(chosen_active[1] + chosen_active[3] / 2.0, 1),
                "rect": [round(v, 1) for v in chosen_active],
                "label": f"Inspecting {_clip_label(chosen_name, 16)}" if chosen_name else "Inspecting window",
            }
        return None

    def _record_ax_snapshot(self, data: dict) -> None:
        state = data.get("state") or {}
        header = state.get("header") if isinstance(state, dict) else {}
        state_id = str((header or {}).get("state_id") or "")
        outline = state.get("outline") if isinstance(state, dict) else None
        if not isinstance(outline, list):
            outline = data.get("nodes") if isinstance(data.get("nodes"), list) else None
        if not isinstance(outline, list):
            return
        bucket: dict[str, dict] = {}
        focused_rect = None
        root_rect = None
        for node in outline:
            if not isinstance(node, dict):
                continue
            ref = str(node.get("ref") or "").strip()
            rect = _rect_from_bounds(node.get("bounds"))
            if not ref:
                continue
            info = {
                "bounds": rect,
                "name": _extract_node_name(node),
                "role": str(node.get("role") or ""),
                "focused": bool(node.get("focused")),
            }
            bucket[ref] = info
            if node.get("focused") and rect:
                focused_rect = rect
            if node.get("role") == "window" and rect and root_rect is None:
                root_rect = rect
        if bucket:
            if state_id:
                self._ax_nodes[state_id] = bucket
            self._latest_ax_nodes = bucket
        if focused_rect is not None:
            self._focused_bounds = focused_rect
        elif root_rect is not None:
            self._active_window_bounds = root_rect

    def _resolve_target_item(self, state_id: str, action: dict) -> dict | None:
        kind = str(action.get("action") or "click").lower()
        target = action.get("target")
        if not isinstance(target, dict):
            target = action.get("to") if isinstance(action.get("to"), dict) else {}
        nodes = self._ax_nodes.get(state_id) or self._latest_ax_nodes
        geom = self._geometry.get(state_id) or self._latest_geometry

        if "ref" in target:
            ref = str(target.get("ref") or "").strip()
            node = nodes.get(ref) if nodes else None
            if node and node.get("bounds"):
                rect = list(node["bounds"])
                px, py = rect[0] + rect[2] / 2.0, rect[1] + rect[3] / 2.0
                return {
                    "kind": kind,
                    "x": round(px, 1),
                    "y": round(py, 1),
                    "rect": [round(v, 1) for v in rect],
                    "label": _format_action_label(action, node.get("name", "")),
                }
            return None

        if isinstance(target.get("point"), dict):
            pt = target["point"]
            try:
                raw_x = float(pt["x"])
                raw_y = float(pt["y"])
            except (KeyError, TypeError, ValueError):
                return None
            space = str(pt.get("space") or "capture_px").lower()
            if space == "desktop_px":
                dx, dy = raw_x, raw_y
            elif space == "capture_px":
                dx, dy = _apply_geometry(raw_x, raw_y, geom, from_grid=True, coordinate_scale=self.coordinate_scale)
            else:
                dx, dy = _apply_geometry(raw_x, raw_y, geom, from_grid=False, coordinate_scale=self.coordinate_scale)
            return {
                "kind": kind,
                "x": round(dx, 1),
                "y": round(dy, 1),
                "rect": None,
                "label": _format_action_label(action),
            }

        if isinstance(target.get("region"), dict):
            reg = target["region"]
            try:
                rx = float(reg["x"])
                ry = float(reg["y"])
                rw = float(reg["width"])
                rh = float(reg["height"])
            except (KeyError, TypeError, ValueError):
                return None
            space = str(reg.get("space") or "capture_px").lower()
            if space == "desktop_px":
                rect = [rx, ry, rw, rh]
            else:
                from_grid = space == "capture_px"
                x1, y1 = _apply_geometry(rx, ry, geom, from_grid=from_grid, coordinate_scale=self.coordinate_scale)
                x2, y2 = _apply_geometry(rx + rw, ry + rh, geom, from_grid=from_grid, coordinate_scale=self.coordinate_scale)
                rect = [min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)]
            px, py = _anchor_point(rect, str(reg.get("anchor") or "center"))
            return {
                "kind": kind,
                "x": round(px, 1),
                "y": round(py, 1),
                "rect": [round(v, 1) for v in rect],
                "label": _format_action_label(action),
            }

        if target.get("focused"):
            rect = self._focused_bounds or self._active_window_bounds
            if rect:
                px, py = rect[0] + rect[2] / 2.0, rect[1] + rect[3] / 2.0
                return {
                    "kind": kind,
                    "x": round(px, 1),
                    "y": round(py, 1),
                    "rect": [round(v, 1) for v in rect],
                    "label": _format_action_label(action),
                }
            return None

        return None

    def _build_cue_from_sequence(self, items: list[dict]) -> dict | None:
        if not items:
            return None
        first = items[0]
        cue = dict(first)
        if len(items) > 1:
            cue["sequence"] = items
        return cue

    def _handle_event(self, kind: str, data: dict, emitted_actions: list[dict]) -> None:
        if kind == "progress":
            started = data.get("started_steps")
            if isinstance(started, list) and started:
                self._step_id = str(started[-1] or "").strip()
            return
        if kind != "audit":
            return

        if data.get("step_id"):
            self._step_id = str(data["step_id"]).strip()

        ev = str(data.get("event") or "")
        phase = str(data.get("phase") or "")
        tool = str(data.get("tool") or "").strip().lower()
        call_id = str(data.get("call_id") or "")

        if phase == "compaction":
            self._action_label = "Compacting memory…"
            return
        if phase == "planner" and ev == "model_request":
            self._action_label = "Planning steps…"
            return
        if ev == "model_request":
            self._action_label = "Thinking…"
            return
        if ev == "model_retry":
            self._action_label = _format_retry_label(data)
            return

        if ev == "tool_started":
            args = data.get("arguments") if isinstance(data.get("arguments"), dict) else {}
            self._action_label = _describe_tool_action(tool, args)
            if tool == "computer_action":
                state_id = str(args.get("state_id") or "")
                raw_actions = args.get("actions") or []
                items: list[dict] = []
                safe_actions = {"press", "click", "select", "invoke", "set_text", "set_value"}
                all_semantic = isinstance(raw_actions, list) and bool(raw_actions)
                if isinstance(raw_actions, list):
                    for act in raw_actions:
                        if not isinstance(act, dict):
                            all_semantic = False
                            continue
                        act_name = str(act.get("action") or "").strip().lower()
                        tgt = act.get("target")
                        if act_name not in safe_actions or not isinstance(tgt, dict) or not str(tgt.get("ref") or "").strip():
                            all_semantic = False
                        resolved = self._resolve_target_item(state_id, act)
                        if resolved is not None:
                            items.append(resolved)
                self._background_ax = all_semantic
                cue = self._build_cue_from_sequence(items)
                if cue is not None:
                    emitted_actions.append(cue)
                    if call_id:
                        self._started_cues[call_id] = True
                    # Show crisp specific label in footer when available
                    self._action_label = cue.get("label") or self._action_label
            return

        if ev == "tool_finished":
            result = data.get("result")
            if not isinstance(result, dict) or not result.get("ok"):
                return
            payload_data = result.get("data")
            if not isinstance(payload_data, dict):
                return
            if tool == "accessibility":
                if "roots" in payload_data:
                    move_cue = self._record_ax_windows(payload_data)
                    if move_cue is not None:
                        emitted_actions.append(move_cue)
                else:
                    self._record_ax_snapshot(payload_data)
            elif tool == "computer":
                state = payload_data.get("state")
                if isinstance(state, dict):
                    header = state.get("header") if isinstance(state.get("header"), dict) else {}
                    self._remember_geometry(str(header.get("state_id") or ""), state)
            elif tool == "computer_action":
                results = payload_data.get("results")
                fallback_items: list[dict] = []
                if isinstance(results, list):
                    for res in results:
                        if not isinstance(res, dict):
                            continue
                        succ = res.get("successor")
                        if isinstance(succ, dict):
                            self._remember_geometry(str(succ.get("state_id") or ""), succ.get("visual"))
                        exec_info = res.get("execution")
                        if isinstance(exec_info, dict) and exec_info.get("system_pointer_moved") is True:
                            self._background_ax = False
                        if call_id and not self._started_cues.get(call_id):
                            coords = exec_info.get("desktop_coordinates") if isinstance(exec_info, dict) else None
                            if isinstance(coords, dict):
                                try:
                                    dx = float(coords["x"])
                                    dy = float(coords["y"])
                                    act_name = str(res.get("action") or "click").lower()
                                    fallback_items.append({
                                        "kind": act_name,
                                        "x": round(dx, 1),
                                        "y": round(dy, 1),
                                        "rect": None,
                                        "label": act_name.replace("_", " ").capitalize(),
                                    })
                                except (KeyError, TypeError, ValueError):
                                    pass
                final_succ = payload_data.get("final_successor")
                if isinstance(final_succ, dict):
                    self._remember_geometry(str(final_succ.get("state_id") or ""), final_succ.get("visual"))
                if fallback_items:
                    cue = self._build_cue_from_sequence(fallback_items)
                    if cue is not None:
                        emitted_actions.append(cue)
                if call_id:
                    self._started_cues.pop(call_id, None)

    def poll(self, db_path: Path, task_id: str) -> dict | None:
        """Read new events for `task_id` from `tasks.sqlite3` and return rich overlay progress."""
        if not task_id or not db_path.is_file():
            return None
        if task_id != self._task_id:
            self.reset(task_id)
        con = None
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.3)
            row = con.execute(
                "SELECT status, plan, used_requests FROM tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                return None
            status = str(row[0] or "")
            raw_plan = row[1]
            used = int(row[2] or 0)

            completed_ids: set[str] = set()
            for sid, raw_res in con.execute(
                "SELECT id, result FROM steps WHERE task_id = ? ORDER BY revision ASC",
                (task_id,),
            ).fetchall():
                sid_str = str(sid or "").strip()
                if not sid_str:
                    continue
                if isinstance(raw_res, str):
                    try:
                        parsed_res = json.loads(raw_res)
                        if isinstance(parsed_res, dict) and parsed_res.get("status") == "completed":
                            completed_ids.add(sid_str)
                    except (json.JSONDecodeError, ValueError):
                        pass

            events = con.execute(
                "SELECT seq, kind, payload FROM events WHERE task_id = ? AND seq > ? ORDER BY seq ASC",
                (task_id, self._last_seq),
            ).fetchall()
        except Exception:
            return None
        finally:
            if con is not None:
                try:
                    con.close()
                except Exception:
                    pass

        plan_steps: list[dict] = []
        if isinstance(raw_plan, str) and raw_plan.strip():
            try:
                parsed_plan = json.loads(raw_plan)
                if isinstance(parsed_plan, dict) and isinstance(parsed_plan.get("steps"), list):
                    plan_steps = [s for s in parsed_plan["steps"] if isinstance(s, dict)]
                elif isinstance(parsed_plan, list):
                    plan_steps = [s for s in parsed_plan if isinstance(s, dict)]
            except (json.JSONDecodeError, ValueError):
                plan_steps = []

        emitted_actions: list[dict] = []
        for seq, kind, payload in events:
            if isinstance(seq, int) and seq > self._last_seq:
                self._last_seq = seq
            if not isinstance(payload, str):
                continue
            try:
                data = json.loads(payload)
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(data, dict):
                self._handle_event(str(kind or ""), data, emitted_actions)

        step_index_map: dict[str, int] = {}
        step_desc_map: dict[str, str] = {}
        checklist: list[dict] = []
        for idx, step in enumerate(plan_steps, 1):
            sid = str(step.get("id") or "").strip()
            if not sid:
                continue
            desc = str(step.get("description") or "").strip()
            step_index_map[sid] = idx
            step_desc_map[sid] = desc
            if sid in completed_ids or status == "succeeded":
                st = "completed"
            elif sid == self._step_id and status in ("planning", "running", "awaiting_input"):
                st = "active"
            else:
                st = "pending"
            checklist.append({
                "id": sid,
                "label": _human_step_label(sid, desc),
                "profile": str(step.get("profile") or ""),
                "status": st,
            })

        # If no step is marked active yet while running, highlight first non-completed step.
        if status in ("running", "awaiting_input") and checklist and not any(s["status"] == "active" for s in checklist):
            for s in checklist:
                if s["status"] == "pending":
                    s["status"] = "active"
                    break

        step_name = _human_step_label(self._step_id, step_desc_map.get(self._step_id, "")) if self._step_id else ""
        step_idx = step_index_map.get(self._step_id, 0)
        total_steps = len(checklist)
        if step_idx and total_steps:
            step_prefix = f"Step {step_idx}/{total_steps} · {step_name}"
        elif step_name:
            step_prefix = step_name
        else:
            step_prefix = "Planning…" if status == "planning" else "Working…"

        parts = [step_prefix]
        if self._action_label and self._action_label.lower() != step_prefix.lower():
            parts.append(self._action_label)
        label = " · ".join(parts)
        if used > 0:
            unit = "req" if used == 1 else "reqs"
            label = f"{label} ({used} {unit})"

        action_footer = self._action_label or step_prefix
        if used > 0:
            unit = "req" if used == 1 else "reqs"
            action_footer = f"{action_footer} · {used} {unit}"

        step_speech = step_name
        return {
            "status": status,
            "used_requests": used,
            "step_label": label,
            "action_label": action_footer,
            "current_step_id": self._step_id,
            "step_speech": step_speech,
            "steps": checklist,
            "actions": emitted_actions,
            "background_ax": self._background_ax,
            "target_window_rect": list(self._active_window_bounds) if self._active_window_bounds else None,
        }


# MARK: - Native Helper Resolution & Controller

def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bundled_binary(
    source: Path = HUD_SOURCE,
    bundle_bin: Path = BUNDLE_MACOS,
    resources_dir: Path = BUNDLE_RESOURCES,
) -> Path | None:
    """Return the signed bundled `flow-noca-hud` only when its source hash matches."""
    if not bundle_bin.is_file() or not source.is_file():
        return None
    src_hash_file = resources_dir / "flow-noca-hud.sha256"
    bin_hash_file = resources_dir / "flow-noca-hud-bin.sha256"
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


def ensure_binary(source: Path = HUD_SOURCE, target: Path = HUD_BINARY) -> Path | None:
    """Return a ready `flow-noca-hud` binary, compiling from Swift source if needed."""
    if sys.platform != "darwin":
        return None
    bundled = bundled_binary(source=source)
    if bundled is not None:
        return bundled
    if not source.is_file():
        return None
    stamp = target.with_suffix(".sha256")
    src_hash = _sha256_file(source)
    if target.is_file() and stamp.is_file():
        try:
            if stamp.read_text(encoding="utf-8").strip() == src_hash:
                return target
        except OSError:
            pass
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(f".tmp.{os.getpid()}")
    proc = subprocess.run(
        [
            "/usr/bin/xcrun", "swiftc", "-O", "-warnings-as-errors",
            "-swift-version", "5", "-parse-as-library",
            "-o", str(tmp), str(source),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        tmp.unlink(missing_ok=True)
        return None
    os.replace(tmp, target)
    try:
        stamp.write_text(src_hash + "\n", encoding="utf-8")
    except OSError:
        pass
    return target


def find_controller_pids() -> list[int]:
    """Return running `computer_controller` PIDs so the overlay ignores their synthetic events."""
    if sys.platform != "darwin":
        return []
    try:
        out = subprocess.check_output(
            ["/usr/bin/pgrep", "-f", "computer_controller"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        )
    except Exception:
        return []
    pids: list[int] = []
    for line in out.splitlines():
        s = line.strip()
        if s.isdigit():
            pids.append(int(s))
    return pids


class NocaOverlayController:
    """Lazy-started JSONL client for the native macOS `flow-noca-hud` helper."""

    def __init__(
        self,
        *,
        enabled: bool | None = None,
        binary: Path | None = None,
        takeover_enabled: bool = True,
        on_stop: Callable[[], None] | None = None,
        on_steer: Callable[[], None] | None = None,
        on_end_voice: Callable[[], None] | None = None,
        on_pause: Callable[[str], None] | None = None,
        on_resume: Callable[[], None] | None = None,
        on_takeover: Callable[[str], None] | None = None,
        on_submit: Callable[[str], None] | None = None,
        on_mic_toggle: Callable[[], None] | None = None,
        on_approve: Callable[[], None] | None = None,
        on_approve_all: Callable[[], None] | None = None,
        on_deny: Callable[[], None] | None = None,
        on_annotation_clicked: Callable[[str], None] | None = None,
        on_event: Callable[[dict], None] | None = None,
    ) -> None:
        self._enabled = (sys.platform == "darwin") if enabled is None else bool(enabled)
        self._binary_override = binary
        self._takeover_enabled = bool(takeover_enabled)
        self._on_stop = on_stop
        self._on_steer = on_steer
        self._on_end_voice = on_end_voice
        self._on_pause = on_pause
        self._on_resume = on_resume
        self._on_takeover = on_takeover
        self._on_submit = on_submit
        self._on_mic_toggle = on_mic_toggle
        self._on_approve = on_approve
        self._on_approve_all = on_approve_all
        self._on_deny = on_deny
        self._on_annotation_clicked = on_annotation_clicked
        self._on_event = on_event
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._active = False
        self._cached_pids: list[int] = []
        self._pids_checked_at = 0.0

    @property
    def pid(self) -> int | None:
        """Return the running `flow-noca-hud` process ID so captures can exclude it."""
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            return proc.pid
        return None

    def _ensure_started(self) -> bool:
        if not self._enabled:
            return False
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
        binary = self._binary_override if self._binary_override is not None else ensure_binary()
        if binary is None or not binary.is_file():
            return False
        env = os.environ.copy()
        try:
            from . import noca_native
            marker = getattr(noca_native, "SESSION_EVENT_MARKER", noca_native.FLOW_EVENT_MARKER)
            if marker is not None:
                env["FLOW_NOCA_EVENT_MARKER"] = str(marker)
        except Exception:
            pass
        try:
            proc = subprocess.Popen(
                [str(binary)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                bufsize=1,
                env=env,
            )
        except OSError:
            return False
        reader = threading.Thread(target=self._read_loop, args=(proc,), daemon=True, name="noca-hud-reader")
        with self._lock:
            self._proc = proc
            self._reader = reader
        reader.start()
        return True

    def _read_loop(self, proc: subprocess.Popen) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for line in stream:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    event = json.loads(raw)
                except (json.JSONDecodeError, ValueError):
                    continue
                if not isinstance(event, dict):
                    continue
                kind = event.get("event")
                if callable(self._on_event):
                    try:
                        self._on_event(event)
                    except Exception:
                        pass
                if kind == "stop_clicked" and callable(self._on_stop):
                    try:
                        self._on_stop()
                    except Exception:
                        pass
                elif kind == "steer_clicked" and callable(self._on_steer):
                    try:
                        self._on_steer()
                    except Exception:
                        pass
                elif kind == "end_voice_clicked" and callable(self._on_end_voice):
                    try:
                        self._on_end_voice()
                    except Exception:
                        pass
                elif kind == "paused" and callable(self._on_pause):
                    reason = str(event.get("reason") or "mouse")
                    try:
                        self._on_pause(reason)
                    except Exception:
                        pass
                elif kind == "resume_clicked" and callable(self._on_resume):
                    try:
                        self._on_resume()
                    except Exception:
                        pass
                elif kind == "takeover" and callable(self._on_takeover):
                    reason = str(event.get("reason") or "input")
                    try:
                        self._on_takeover(reason)
                    except Exception:
                        pass
                elif kind == "command_submitted" and callable(self._on_submit):
                    text = str(event.get("text") or "").strip()
                    if text:
                        try:
                            self._on_submit(text)
                        except Exception:
                            pass
                elif kind == "mic_toggled" and callable(self._on_mic_toggle):
                    try:
                        self._on_mic_toggle()
                    except Exception:
                        pass
                elif kind == "approve_clicked" and callable(self._on_approve):
                    try:
                        self._on_approve()
                    except Exception:
                        pass
                elif kind == "approve_all_clicked" and callable(self._on_approve_all):
                    try:
                        self._on_approve_all()
                    except Exception:
                        pass
                elif kind == "deny_clicked" and callable(self._on_deny):
                    try:
                        self._on_deny()
                    except Exception:
                        pass
                elif kind == "annotation_clicked" and callable(self._on_annotation_clicked):
                    ann_id = str(event.get("id") or "")
                    try:
                        self._on_annotation_clicked(ann_id)
                    except Exception:
                        pass
        except Exception:
            pass

    def _send(self, payload: dict) -> bool:
        data = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None or proc.stdin is None:
                return False
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def _ignore_pids(self) -> list[int]:
        now = time.monotonic()
        if now - self._pids_checked_at > 5.0:
            self._cached_pids = find_controller_pids()
            self._pids_checked_at = now
        pids = list(self._cached_pids)
        me = os.getpid()
        if me not in pids:
            pids.append(me)
        return pids

    def update_state(
        self,
        *,
        active: bool,
        status: str = "running",
        query: str = "",
        model: str = "",
        summary: str = "",
        summary_is_error: bool = False,
        started_epoch_ms: float = 0.0,
        used_requests: int = 0,
        action_label: str = "",
        steps: list[dict] | None = None,
        glow: bool | None = None,
        pill_frame: list[float] | None = None,
        takeover_enabled: bool | None = None,
        takeover_mode: str = "full",
        target_window_rect: list[float] | None = None,
        pending_request: dict | None = None,
        mic_active: bool = False,
    ) -> None:
        if not self._enabled:
            return
        if not active:
            self.hide()
            return
        if not self._ensure_started():
            return
        is_passive = status in ("listening", "done", "failed", "paused")
        self._active = not is_passive
        payload: dict = {
            "cmd": "state",
            "active": True,
            "status": status,
            "query": query,
            "model": model,
            "summary": summary,
            "summary_is_error": bool(summary_is_error),
            "started_epoch_ms": started_epoch_ms or (time.time() * 1000.0),
            "used_requests": int(used_requests or 0),
            "action_label": action_label,
            "steps": list(steps or []),
            "glow": (not is_passive) if glow is None else bool(glow),
            "mic_active": bool(mic_active),
            "takeover_enabled": (
                (not is_passive) and self._takeover_enabled
                if takeover_enabled is None
                else bool(takeover_enabled)
            ),
            "takeover_mode": "background_ax" if takeover_mode == "background_ax" else "full",
            "ignore_pids": self._ignore_pids(),
        }
        if isinstance(pending_request, dict) and pending_request:
            pr_payload: dict = {
                "id": str(pending_request.get("id") or ""),
                "kind": str(pending_request.get("kind") or "approval"),
                "title": str(pending_request.get("title") or "Approval needed"),
                "detail": str(pending_request.get("detail") or pending_request.get("question") or ""),
            }
            if pending_request.get("target_x") is not None:
                pr_payload["target_x"] = float(pending_request["target_x"])
            if pending_request.get("target_y") is not None:
                pr_payload["target_y"] = float(pending_request["target_y"])
            target_rect = pending_request.get("target_rect")
            if isinstance(target_rect, (list, tuple)) and len(target_rect) == 4:
                pr_payload["target_rect"] = [float(v) for v in target_rect]
            if "hand_only" in pending_request:
                pr_payload["hand_only"] = bool(pending_request.get("hand_only"))
            payload["pending_request"] = pr_payload
        if target_window_rect and len(target_window_rect) == 4:
            payload["target_window_rect"] = target_window_rect
        if pill_frame and len(pill_frame) == 4:
            payload["pill_frame"] = pill_frame
        self._send(payload)

    def duck(self, hidden: bool) -> None:
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            self._send({"cmd": "duck", "hidden": bool(hidden)})

    def show_numbers(self, items: list[dict]) -> None:
        if not self._enabled:
            return
        if not items:
            self.hide_numbers()
            return
        if not self._ensure_started():
            return
        self._send({"cmd": "numbers", "items": list(items)})

    def hide_numbers(self) -> None:
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            self._send({"cmd": "numbers", "items": []})

    def show_highlight(
        self,
        *,
        x: float,
        y: float,
        rect: list[float] | None = None,
        label: str = "",
    ) -> None:
        if not self._enabled or not self._ensure_started():
            return
        payload: dict = {"cmd": "highlight", "x": float(x), "y": float(y), "label": str(label or "")}
        if rect and len(rect) == 4:
            payload["rect"] = [float(v) for v in rect]
        self._send(payload)

    def annotate(self, items: list[dict], *, clear: bool = False) -> None:
        if not self._enabled:
            return
        if not self._ensure_started():
            return
        self._send({"cmd": "annotate", "items": list(items or []), "clear": bool(clear)})

    def clear_annotations(self) -> None:
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            self._send({"cmd": "clear_annotations"})

    def emit_action(self, cue: dict) -> None:
        if not self._enabled or not isinstance(cue, dict):
            return
        kind = cue.get("kind")
        if kind == "annotate":
            self.annotate(cue.get("items") or [], clear=bool(cue.get("clear", False)))
            return
        if kind == "numbers":
            self.show_numbers(cue.get("items") or [])
            return
        if kind == "highlight":
            self.show_highlight(
                x=float(cue.get("x") or 0),
                y=float(cue.get("y") or 0),
                rect=cue.get("rect"),
                label=str(cue.get("label") or ""),
            )
            return
        if not self._active:
            return
        self._send({"cmd": "action", **cue})

    def hide(self) -> None:
        self._active = False
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            self._send({"cmd": "hide"})

    def close(self) -> None:
        self._active = False
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write('{"cmd":"quit"}\n')
                    proc.stdin.flush()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.terminate()
                except OSError:
                    pass
