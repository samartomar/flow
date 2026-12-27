#!/usr/bin/env python3
"""Repeatable non-destructive self-test harness for Flow's NOCA pipeline.

Tests:
1. Read-only `flow-noca-ctrl` health probe (and capture timing if screen access is granted).
2. 8-category live macOS AX planning benchmark against the active local LLM server
   (never opens or mutates real user apps/files).

Usage:
    .venv/bin/python scripts/noca_selftest.py --live
    .venv/bin/python scripts/noca_selftest.py --endpoint http://127.0.0.1:18870/v1
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flow import noca  # noqa: E402

DEFAULT_ENDPOINT = "http://127.0.0.1:18870/v1"
MAX_LLM_MS = 4000.0

FAST_AX_SYSTEM_PROMPT = (
    "You control a macOS app window using ONLY the numbered accessibility controls below "
    "(plus keyboard actions when the app is focused). "
    "Use the bracketed ref number (e.g. \"1\", \"2\") from the Controls list. "
    "Return strict JSON ONLY (no prose): "
    '{"can_do": true, "done": true, "summary": "short result note", "actions": [...]}.\n'
    "Allowed actions:\n"
    '- {"action":"press","target":{"ref":"1"}}\n'
    '- {"action":"click","target":{"ref":"1"}}\n'
    '- {"action":"double_click","target":{"ref":"1"}}  (use to open calendar events, files, or list items)\n'
    '- {"action":"focus","target":{"ref":"1"}}\n'
    '- {"action":"set_text","target":{"ref":"1"},"text":"..."}\n'
    '- {"action":"select_text","target":{"ref":"1"},"text":"exact phrase"}\n'
    '- {"action":"select_text","target":{"focused":true},"text":"exact phrase"}\n'
    '- {"action":"type_text","target":{"focused":true},"text":"..."}\n'
    '- {"action":"type_text","target":{"ref":"1"},"text":"..."}\n'
    '- {"action":"key_press","target":{"focused":true},"key":"return"}\n'
    '- {"action":"hotkey","target":{"focused":true},"keys":["command","n"]}\n'
    '- {"action":"wait","ms":250}\n'
    "Batch ALL sequential steps visible on the current AX tree in one array. "
    "When the focused app accepts direct keyboard input (e.g. typing expressions, text, or shortcuts), "
    "you do NOT need individual digit/letter buttons in Controls — press Clear/reset if present and then "
    "type_text/key_press directly (for example: press Clear + type_text \"123+456=\" + key_press \"return\"). "
    "On macOS, move the text cursor to the end/start of a document with hotkey [\"command\",\"down\"] / "
    "[\"command\",\"up\"] (NOT key_press \"end\"/\"home\", which only scrolls on macOS). "
    "Set \"done\": true if this batch completes the request, or \"done\": false ONLY if a new pane/dialog/tab must open before the next AX step. "
    "If existing input must be cleared first and a clear/reset control exists, include it first. "
    "If the target needs a screenshot, terminal/web, or controls are missing, return "
    '{"can_do": false, "done": true, "summary": "", "actions": []}.'
)

SCENARIOS = [
    (
        "Calculator",
        "4522 times 5600",
        [
            {"ref": "c1", "role": "AXStaticText", "name": "Result", "value": "999"},
            {"ref": "c2", "role": "AXButton", "name": "All Clear"},
            {"ref": "c3", "role": "AXButton", "name": "Equals"},
        ],
        lambda acts, done: any(a.get("action") in ("type_text", "set_text") for a in acts),
        "must type expression instead of declining",
    ),
    (
        "Notes",
        "Insert I love you at the end",
        [
            {"ref": "c1", "role": "AXButton", "name": "New Note"},
            {"ref": "c2", "role": "AXTextArea", "name": "Note body", "value": "Shopping list:\nMilk\nBread", "focused": True},
        ],
        lambda acts, done: (
            any(a.get("action") == "type_text" and "love you" in str(a.get("text") or "").lower() for a in acts)
            and not any(a.get("action") == "key_press" and str(a.get("key") or "").lower() == "end" for a in acts)
        ),
        "must append text without bare macOS 'end' key",
    ),
    (
        "Notes",
        "Highlight Milk",
        [
            {"ref": "c1", "role": "AXButton", "name": "New Note"},
            {"ref": "c2", "role": "AXTextArea", "name": "Note body", "value": "Shopping list:\nMilk\nBread", "focused": True},
        ],
        lambda acts, done: any(a.get("action") == "select_text" and "milk" in str(a.get("text") or "").lower() for a in acts),
        "must use AX select_text for 'Milk'",
    ),
    (
        "Calendar",
        "Open the test event",
        [
            {"ref": "c1", "role": "AXButton", "name": "Add Event"},
            {"ref": "c2", "role": "AXButton", "name": "test, Dec 25, 2:00 AM"},
        ],
        lambda acts, done: any(a.get("action") == "double_click" and (a.get("target") or {}).get("ref") == "c2" for a in acts),
        "must double_click event ref c2",
    ),
    (
        "Calendar",
        "Create a new event at 2 AM called Standup",
        [
            {"ref": "c1", "role": "AXButton", "name": "Add Event"},
            {"ref": "c2", "role": "AXButton", "name": "Today"},
        ],
        lambda acts, done: done is False and any((a.get("target") or {}).get("ref") == "c1" for a in acts),
        "must click Add Event with done=False for handoff",
    ),
    (
        "System Settings",
        "Turn on Dark Mode",
        [
            {"ref": "c1", "role": "AXSearchField", "name": "Search", "focused": True},
            {"ref": "c2", "role": "AXButton", "name": "Appearance"},
            {"ref": "c3", "role": "AXRadioButton", "name": "Dark", "selected": False},
            {"ref": "c4", "role": "AXRadioButton", "name": "Light", "selected": True},
        ],
        lambda acts, done: any((a.get("target") or {}).get("ref") == "c3" for a in acts),
        "must select Dark radio button c3",
    ),
    (
        "Finder",
        "Open the report.pdf file",
        [
            {"ref": "c1", "role": "AXRow", "name": "report.pdf"},
            {"ref": "c2", "role": "AXRow", "name": "notes.txt"},
        ],
        lambda acts, done: any(a.get("action") == "double_click" and (a.get("target") or {}).get("ref") == "c1" for a in acts),
        "must double_click report.pdf ref c1",
    ),
    (
        "Mail",
        "Start a new email draft",
        [
            {"ref": "c1", "role": "AXButton", "name": "Compose new message"},
            {"ref": "c2", "role": "AXTextField", "name": "Search"},
        ],
        lambda acts, done: any((a.get("target") or {}).get("ref") == "c1" or a.get("action") == "hotkey" for a in acts),
        "must click Compose c1 or Cmd+N",
    ),
]


def _probe_ctrl() -> bool:
    ctrl = Path.home() / "Applications" / "Flow.app" / "Contents" / "MacOS" / "flow-noca-ctrl"
    if not ctrl.is_file():
        print("[SKIP] flow-noca-ctrl binary not installed yet")
        return True
    p = subprocess.run(
        [str(ctrl)],
        input='{"id":1,"cmd":"health"}\n{"id":2,"cmd":"quit"}\n',
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
    )
    first = p.stdout.splitlines()[0] if p.stdout.splitlines() else ""
    try:
        health = json.loads(first)
    except json.JSONDecodeError:
        print(f"[FAIL] flow-noca-ctrl invalid health output: {p.stdout!r}")
        return False
    print(f"[OK]   flow-noca-ctrl health: screen={health.get('screen_access')} ax={health.get('ax_trusted')} post={health.get('post_access')}")
    return bool(health.get("ok"))


def _pick_live_model(endpoint: str) -> dict | None:
    url = endpoint.rstrip("/") + "/models"
    try:
        with urllib.request.urlopen(url, timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = data.get("data") or []
        if not models:
            return None
        mid = str(models[0].get("id") or "")
        return {"id": mid, "base_url": endpoint.rstrip("/"), "vision": True}
    except Exception:
        return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--live", action="store_true", help="Fail if local LLM server is unreachable")
    args = parser.parse_args()

    ok = _probe_ctrl()
    model = _pick_live_model(args.endpoint)
    if model is None:
        msg = f"Local LLM server unreachable at {args.endpoint}"
        if args.live:
            print(f"[FAIL] {msg}")
            return 1
        print(f"[SKIP] {msg}")
        return 0 if ok else 1

    print(f"\nRunning 8-category live AX self-test against {model['id']} ({args.endpoint})...")
    mgr = noca.NocaManager()
    passed = 0
    for app, query, outline, check_fn, desc in SCENARIOS:
        table, ref_map = noca.format_compact_ax_table(outline)
        user_prompt = f"App: {app}\nRequest: {query}\n\nControls:\n{table}"
        t0 = time.monotonic()
        raw = mgr._llm_chat_once(
            model,
            [{"role": "system", "content": FAST_AX_SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}],
            timeout=20.0,
            disable_thinking=True,
        )
        ms = (time.monotonic() - t0) * 1000.0
        parsed = noca.parse_fast_ax_plan_full(raw, ref_map)
        if parsed is None:
            print(f"  [FAIL] {app:15s} {ms:6.0f}ms | {query!r} -> declined/invalid ({raw[:160]!r})")
            ok = False
            continue
        acts, summ, done = parsed
        cond_ok = bool(check_fn(acts, done))
        speed_ok = ms <= MAX_LLM_MS
        if cond_ok and speed_ok:
            passed += 1
            print(f"  [PASS] {app:15s} {ms:6.0f}ms | {query!r} -> done={done} acts={len(acts)}")
        else:
            ok = False
            why = desc if not cond_ok else f"too slow ({ms:.0f}ms > {MAX_LLM_MS:.0f}ms)"
            print(f"  [FAIL] {app:15s} {ms:6.0f}ms | {query!r} -> {why} | acts={acts} done={done}")

    print(f"\nScorecard: {passed}/{len(SCENARIOS)} live AX scenarios passed")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
