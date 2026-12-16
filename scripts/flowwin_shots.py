"""Capture equivalent drawn and real Tk Flow-window states, with an external manifest.

The production side is always FlowWindow + TkFlowWindow over a controlled session.
macOS pixels come from screencapture; references are the exact flowwin HTML element.
No drawing builder, resized native image, or composite is used as production evidence.

    uv run --no-sync --with pillow --with playwright python scripts/flowwin_shots.py \
      --out /path/flow-visual-fix-notes/VF-18F/captures
"""

from __future__ import annotations

import argparse
import datetime
import json
import shlex
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import flow.flow_window as flow_window_module  # noqa: E402
from flow.flow_notes import ASK_LINE, REFINE_PROMPT, YOU_SAID, NoteStore  # noqa: E402
from flow.flow_window import FlowTab, FlowWindow, attach_tk  # noqa: E402
from flow.history import ANSWERED, ASKED, make_entry  # noqa: E402

QUESTION = "Should the retry live in the worker or in the scheduler?"
ANSWER = """Put it in the **scheduler**. The worker can’t tell a slow batch from a lost one, but the scheduler sees both, so it can back off per customer.
- Move `retry_budget` from `worker.py` into `Scheduler`.
- Have the worker return an acknowledgement token.
- Retry only batches without one.
```
if not batch.acked:
    self.retry(
        batch,
        backoff=self.budget.for_(customer),
    )
```"""
NOTE = """Add audit logging to every write path

Writes go through store.py and the two importers. The ingest loop must not slow down.

- Which writes count, and who reads the log?
- Is async logging acceptable?
- If logging fails, the write still succeeds and the failure is counted."""
ROWS = {
    1: "conversation", 2: "streaming", 3: "unfocused", 4: "perspective-list",
    5: "note", 6: "note-ask-drawer", 7: "send-preview", 8: "versions",
    9: "expand-draft", 10: "job", 11: "empty", 12: "no-agent",
    13: "minimised", 14: "windows",
}


def capture_cases(platform: str) -> list[dict]:
    cases = []
    for number, name in ROWS.items():
        host = {"darwin": "macos", "win32": "windows"}.get(platform, platform)
        platforms = ("windows",) if number == 14 else (host,)
        for native_platform in platforms:
            for theme in ("light", "dark", "system"):
                for text_scale in (100, 200):
                    for device_scale in (1, 2):
                        windows = native_platform == "windows" and host != "windows"
                        unavailable_backing = native_platform == "macos" and device_scale == 1
                        blocked = windows or unavailable_backing
                        reason = ("Windows-only native capture is unavailable on macOS."
                                  if windows else
                                  "This Retina host has no real 1x backing; resampling is not a native capture."
                                  if unavailable_backing else "")
                        cases.append({
                            "id": f"FW{number:02d}-{native_platform}-{theme}-{text_scale}-{device_scale}x",
                            "row": f"FW{number:02d}", "name": name,
                            "reference_html": f"design/redesign/screens/flowwin/{number}-{name}.html",
                            "platform": native_platform, "viewport": (1440, 900),
                            "native_size": (460, 44 if number == 13 else 640),
                            "theme": theme, "text_scale": text_scale,
                            "device_scale": device_scale, "blocked": blocked, "reason": reason,
                            "status": "unverified" if blocked else "pending",
                            "fixture": "controlled shots.FakeSession; real FlowWindow/TkFlowWindow; Terminal target 99",
                            "interactions": [],
                        })
    return cases


def _revision() -> str:
    import subprocess
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True,
                          text=True, check=True).stdout.strip()


def run_walk(out: Path, cases: list[dict], reference, production, compare,
             argv: list[str]) -> int:
    out = out.expanduser().resolve()
    if out == REPO or REPO in out.parents:
        raise ValueError(f"capture output must be outside the repository: {out}")
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for planned in cases:
        case = dict(planned)
        directory = out / case["row"] / case["id"]
        directory.mkdir(parents=True, exist_ok=True)
        case.update({
            "directory": str(directory),
            "reference_png": str(directory / "reference.png"),
            "production_png": str(directory / "production.png"),
            "pair_png": str(directory / "pair.png"),
            "captured_pair": False,
        })
        reference_path = Path(case["reference_png"])
        production_path = Path(case["production_png"])
        try:
            reference(case, reference_path)
            if not reference_path.is_file() or not reference_path.stat().st_size:
                raise RuntimeError(f"missing reference capture: {reference_path}")
            if case["blocked"]:
                case["status"] = "unverified"
            else:
                captured = production(case, production_path)
                if not captured or not production_path.is_file() or not production_path.stat().st_size:
                    raise RuntimeError(f"missing production capture: {production_path}")
                comparison = compare(case)
                case["comparison"] = comparison
                case["captured_pair"] = True
                if comparison and comparison.get("changed_pixels") == 0:
                    case["status"] = "unverified"
                    case["reason"] = "Identical pixels still require independent visual and interaction review."
                else:
                    case["status"] = "fail"
                    case["reason"] = "Reference/production pixels differ; inspect pair.png. Independent acceptance is not claimed."
        except Exception as exc:
            case["status"] = "fail"
            case["reason"] = f"capture/state exception: {type(exc).__name__}: {exc}"
        results.append(case)
    summary = {
        "captured_pairs": sum(case["captured_pair"] for case in results),
        "reference_captures": sum(Path(case["reference_png"]).is_file() for case in results),
        "production_captures": sum(Path(case["production_png"]).is_file() for case in results),
        "fail": sum(case["status"] == "fail" for case in results),
        "unverified": sum(case["status"] == "unverified" for case in results),
        "pass": sum(case["status"] == "pass" for case in results),
    }
    manifest = {
        "schema": "flow-window-native-capture/v1",
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "command": shlex.join([sys.executable, str(Path(__file__).resolve()), *argv]),
        "repository": str(REPO), "revision": _revision(),
        "summary": summary, "cases": results,
    }
    with (out / "run-manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    json.dump(summary, sys.stdout, sort_keys=True)
    print()
    return 1 if not summary["captured_pairs"] or summary["fail"] else 0


class Landing:
    def capture(self):
        return 99, "Terminal"

    def preview(self, target):
        return "Terminal"

    def land(self, text, target):
        return ""

    def start_dictation(self):
        pass

    def stop_dictation(self):
        pass


def _native_window_id(widget) -> int | None:
    import ctypes
    import os
    import mac_capture
    cf, cg = mac_capture._cf, mac_capture._cg
    keys = {name: mac_capture._key(name) for name in (
        "kCGWindowOwnerPID", "kCGWindowNumber", "kCGWindowBounds")}

    def number(dictionary, key):
        value = cf.CFDictionaryGetValue(dictionary, keys[key])
        if not value:
            return None
        out = ctypes.c_int64()
        cf.CFNumberGetValue(value, 4, ctypes.byref(out))
        return out.value

    array = cg.CGWindowListCopyWindowInfo(1, 0)
    expected = (widget.winfo_rootx(), widget.winfo_rooty(),
                widget.winfo_width(), widget.winfo_height())
    try:
        for index in range(cf.CFArrayGetCount(array)):
            dictionary = cf.CFArrayGetValueAtIndex(array, index)
            if number(dictionary, "kCGWindowOwnerPID") != os.getpid():
                continue
            rect = mac_capture._Rect()
            cg.CGRectMakeWithDictionaryRepresentation(
                cf.CFDictionaryGetValue(dictionary, keys["kCGWindowBounds"]), ctypes.byref(rect))
            actual = (rect.x, rect.y, rect.w, rect.h)
            if all(abs(a - b) <= 1 for a, b in zip(actual, expected)):
                return number(dictionary, "kCGWindowNumber")
    finally:
        cf.CFRelease(array)
        for value in keys.values():
            cf.CFRelease(value)
    return None


def grab(window, path: Path) -> tuple[tuple[int, int], str] | None:
    widget = window.view.tk
    import time
    widget.lift()
    widget.update_idletasks()
    time.sleep(0.06)
    widget.update()
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    box = (x, y, x + widget.winfo_width(), y + widget.winfo_height())
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        import subprocess
        from PIL import Image
        window_id = _native_window_id(widget)
        if window_id is not None:
            done = subprocess.run(["screencapture", "-x", "-o", f"-l{window_id}", str(path)],
                                  capture_output=True, text=True)
            if done.returncode == 0 and path.is_file():
                with Image.open(path) as image:
                    return image.size, "screencapture -x -o -l native CGWindowID"
            path.unlink(missing_ok=True)
        return None
    from PIL import Image, ImageGrab
    ImageGrab.grab(box, all_screens=True).save(path)
    with Image.open(path) as image:
        return image.size, "PIL ImageGrab native rectangle"


class NativeWalk:
    def __init__(self):
        import shots
        from flow.ui import _load_fonts

        _load_fonts()

        self.root = tk.Tk()
        self.root.withdraw()
        self.tmp = tempfile.TemporaryDirectory()
        self.session = shots.FakeSession()
        self.system_dark = flow_window_module._system_dark
        self.session.cli = "claude"
        self.session.target_app = "Terminal"
        self.session.jobs = SimpleNamespace(jobs=[])
        self.session.conversation = "conv-retry"
        self.session.exchanges = []
        self.session.events = lambda: []
        self.session.answer_job = lambda number, option: True
        self.session.select_perspective = lambda key: True
        self.session.ask = lambda question: ""
        self.session.stop_ask = lambda: True
        self.session.reply = ANSWER
        self.window = FlowWindow(self.session, NoteStore(Path(self.tmp.name)), landing=Landing())
        attach_tk(self.window, self.root)

    def close(self):
        flow_window_module._system_dark = self.system_dark
        try:
            self.window.view.tk.destroy()
        finally:
            self.root.destroy()
            self.tmp.cleanup()

    def update(self):
        for _ in range(4):
            self.root.update()

    def reset(self, case):
        w, s = self.window, self.session
        entry = w.view.widget("composer-entry")
        if entry is not None:
            entry.configure(state="normal")
            entry.delete(0, "end")
        w.notes = NoteStore(Path(self.tmp.name) / case["id"])
        w.tabs = []
        w.current = None
        number = int(case["row"][2:])
        s.conversation = "conv-retry"
        s.workspace = "billing"
        w.visible = False
        w.streaming = ""
        w.answer = s.reply = ""
        w.conversations = None
        asked_at = datetime.datetime.now().replace(hour=14, minute=20)
        s.exchanges = [make_entry(ASKED, QUESTION, at=asked_at.timestamp())]
        if number == 10:
            s.exchanges = [make_entry(ASKED, "Go do it: move the retry into the scheduler and add the test.",
                                      at=asked_at.replace(hour=15, minute=10).timestamp()),
                           make_entry(ANSWERED, "", at=asked_at.replace(hour=15, minute=12).timestamp())]
        elif number not in (2, 12):
            s.exchanges.append(make_entry(ANSWERED, ANSWER, at=asked_at.timestamp()))
            w.answer = s.reply = ANSWER
        conversation = w.open_conversation()
        conversation.title = "Move the retry into the scheduler" if number == 10 else "Retry: worker or scheduler?"
        # Keep fixture timestamps deterministic without replacing the real NoteStore.
        def clock(hour, minute, days=0):
            instant = asked_at.replace(hour=hour, minute=minute) - datetime.timedelta(days=days)
            return patch("flow.flow_notes.time", SimpleNamespace(time=instant.timestamp))

        if number == 11:
            with clock(9, 40):
                self.note = w.notes.create("Audit logging prompt")
            with clock(8, 0, 12):
                w.notes.create("Release note, 0.9")
            w.conversations = SimpleNamespace(list=lambda: [{
                "conv": "conv-cache", "title": "Cache key and platform",
                "last": (asked_at - datetime.timedelta(days=1)).timestamp(),
            }])
        else:
            with clock(14, 2):
                self.note = w.notes.create("add audit logging to every write path but not in the hot loop", YOU_SAID)
            with clock(14, 3):
                w.notes.update(self.note.id, "Writes go through store.py and the two importers.")
            with clock(14, 4):
                w.notes.update(self.note.id, NOTE.rsplit("\n", 1)[0], REFINE_PROMPT)
            with clock(14, 6):
                self.note = w.notes.update(self.note.id, NOTE, ASK_LINE)
        if number != 9:
            w.tabs.append(FlowTab(self.note.id, "note", "Audit logging prompt", 99, "Terminal"))
        if number not in (9, 10):
            w.tabs.append(FlowTab("conv-cache", "conversation", "Cache key and platform"))
        s.profile.theme = case["theme"]
        flow_window_module._system_dark = (lambda: True) if case["theme"] == "system" else self.system_dark
        case["system_color_scheme"] = "dark (controlled OS remap)" if case["theme"] == "system" else "host"
        s.profile.perspective = "business" if number == 6 else "architecture"
        s.profile.perspective_keys = lambda: ("architecture", "business", "none")
        s.profile.perspective_label = lambda key: {
            "none": "Plain", "architecture": "Architect", "business": "Sceptic",
        }[key]
        w.current = conversation
        w.visible = True
        w.activated = False
        w.minimised = False
        w.previewing = False
        w.versions_open = False
        w.perspectives_open = False
        w.more_open = False
        w.composer_text = ""
        w.job_changes_open = False
        w.ask_drawer = False
        w.streaming = ""
        w.windows = sys.platform == "win32"
        s.cli = "claude"
        s._provider = lambda: "claude"
        s.jobs.jobs = []
        s.events = lambda: []
        w.view.set_text_scale(case["text_scale"] / 100)
        w.view.tk.geometry(f"{case['native_size'][0]}x{case['native_size'][1]}+40+40")
        w._refresh()
        self.update()
        case["interactions"].append("opened native window without activation")
        case["non_activation_after_open"] = not w.activated

    def activate(self):
        self.window.activate()
        self.update()

    def note_state(self):
        self.window.open_note(self.note.id)
        self.window.visible = True
        self.window._refresh()
        self.update()

    def set_state(self, number, case):
        w, s = self.window, self.session
        self.reset(case)
        if number in (1, 14):
            self.activate()
        elif number == 2:
            self.activate()
            s.waited = 6.0
            s.events = lambda: [SimpleNamespace(
                kind="window_partial", text=ANSWER.split("back off")[0])]
            w.pump_events()
            s.events = lambda: []
            self.update()
            case["interactions"].append("pumped a controlled real streaming event")
        elif number == 3:
            w._refresh()
        elif number == 4:
            self.activate()
            entry = w.view.widget("composer-entry")
            entry.focus_force()
            self.update()
            entry.event_generate("<FocusIn>")
            self.update()
            entry.insert(0, "/")
            entry.event_generate("<KeyRelease>", keysym="slash")
            self.update()
            composer_value = w.view.widget("composer-entry").get()
            if not w.perspectives_open or composer_value != "/":
                raise RuntimeError(f"real slash interaction did not open the perspective list: "
                                   f"text={composer_value!r}, open={w.perspectives_open}")
            case["interactions"].append("typed / and generated KeyRelease in composer")
        elif number == 5:
            self.note_state()
            editor = w.view.widget("note-editor")
            editor.insert("end", "\nPersistence probe.")
            editor.edit_modified(True)
            w.close()
            if w.visible or w.activated:
                raise RuntimeError("close did not hide and deactivate the window")
            w.open("notes", self.note.id)
            self.update()
            if "Persistence probe." not in w.notes.get(self.note.id).text:
                raise RuntimeError("close/reopen did not flush the real editor")
            if not case.get("nested_markdown_fixture"):
                at = datetime.datetime.now().replace(hour=14, minute=6)
                with patch("flow.flow_notes.time", SimpleNamespace(time=at.timestamp)):
                    w.notes.update(self.note.id, NOTE, ASK_LINE)
                w.current.title = "Audit logging prompt"
            self.activate()
            case["interactions"].append("edited, closed, reopened and verified NoteStore persistence")
            case["close_reopen_persistence"] = True
        elif number == 6:
            self.note_state()
            self.activate()
            w.ask_about_note("What is missing?")
            s.events = lambda: [SimpleNamespace(
                kind="reply", text=("It never says who reads the log. If it’s an auditor, logs must be kept "
                                   "a year and can’t be edited. Add a line saying who reads it and for how long."))]
            w.pump_events()
            s.events = lambda: []
            self.update()
            case["interactions"].append("asked about note and pumped its real reply event")
        elif number == 7:
            self.note_state()
            self.activate()
            w.preview_send()
            self.update()
            case["interactions"].append("opened Send preview through the controller")
        elif number == 8:
            self.note_state()
            self.activate()
            w.show_versions()
            w.select_version(w.version_rows()[-1].id)
            self.update()
            case["interactions"].append("created real versions and opened their popover")
        elif number == 9:
            s.draft.text = ("can you look at why the nightly export skips the last batch "
                            "when the queue drains early and maybe add a test that drains it in one tick")
            s.draft.held_since = time.monotonic() - 120
            w.expand_draft()
            self.activate()
            case["interactions"].append("expanded the controlled held draft")
        elif number == 10:
            option = SimpleNamespace(id="allow", label="Go ahead")
            question = SimpleNamespace(
                title="Ready to change 3 files",
                detail=("`scheduler.py` `worker.py` `tests/test_retry.py`\n"
                        "Moves the retry budget into the scheduler, returns an acknowledgement "
                        "from the worker, and adds a test that drains the queue in one tick."),
                options=(option,),
            )
            s.jobs.jobs = [SimpleNamespace(
                num=1, state="needs you", question=question, title="Move the retry")]
            self.activate()
        elif number == 11:
            w.current = None
            w.tabs = []
            w._refresh()
            self.activate()
        elif number == 12:
            s.cli = None
            s._provider = lambda: ""
            self.activate()
            w.visible = True
            w._refresh()
            self.update()
            if w.view.widget("composer-entry").cget("state") != "disabled":
                raise RuntimeError("no-agent composer is not disabled")
            case["interactions"].append("verified disabled no-agent composer")
        elif number == 13:
            self.activate()
            w.minimise()
            self.update()
            case["interactions"].append("minimised the real window to its tab strip")
        self.update()

    def after_capture(self, number, case):
        w = self.window
        if number == 2:
            w.view.widget("stop-streaming").invoke()
            self.update()
            case["stop_interaction"] = not w.streaming
        elif number == 6:
            w.view.widget("drawer-close").invoke()
            self.update()
            case["drawer_close_interaction"] = not w.ask_drawer
        elif number == 7:
            w.view.widget("back-to-editing").invoke()
            self.update()
            case["back_to_editing_interaction"] = not w.previewing
        elif number == 13:
            w.view.widget("restore-window").invoke()
            self.update()
            case["restore_interaction"] = not w.minimised
        case["interactions"].append("captured native pixels before post-capture interaction probes")

    def capture(self, case, path):
        number = int(case["row"][2:])
        self.set_state(number, case)
        expected = case["native_size"]
        widget = self.window.view.tk
        actual = (widget.winfo_width(), widget.winfo_height())
        if actual != expected:
            raise RuntimeError(f"native geometry {actual} does not match {expected}")
        captured = grab(self.window, path)
        if captured is None:
            raise RuntimeError("screencapture did not produce a native PNG")
        dimensions, case["capture_method"] = captured
        required = tuple(value * case["device_scale"] for value in expected)
        if dimensions != required:
            raise RuntimeError(f"native backing dimensions {dimensions} do not match real {required}")
        from PIL import Image, ImageStat
        with Image.open(path) as image:
            if not any(ImageStat.Stat(image.convert("RGB")).stddev):
                path.unlink(missing_ok=True)
                raise RuntimeError("native capture has no pixel variation (locked or blank framebuffer)")
        case["production_dimensions"] = list(dimensions)
        self.after_capture(number, case)
        if number in (2, 6, 7, 13):
            after = path.with_name("after-operation.png")
            result = grab(self.window, after)
            if not result or result[0] != (460 * case["device_scale"], 640 * case["device_scale"]):
                raise RuntimeError("post-operation capture missing or unexpected size")
            case["after_operation_png"] = str(after)
            if not all(value for key, value in case.items() if key.endswith("_interaction")):
                raise RuntimeError("post-operation state probe failed")
        return dimensions


def reference_shot(browser, case, path):
    page = browser.new_page(
        viewport={"width": case["viewport"][0], "height": case["viewport"][1]},
        device_scale_factor=case["device_scale"],
    )
    try:
        page.emulate_media(color_scheme="dark" if case["theme"] in ("dark", "system") else "light")
        page.goto((REPO / case["reference_html"]).as_uri(), wait_until="load")
        page.evaluate("theme => { document.documentElement.dataset.theme = theme; }", case["theme"])
        page.evaluate("""() => {
            const style = document.createElement('style');
            style.textContent = '.fw { bottom: auto; height: 640px; }';
            document.head.appendChild(style);
        }""")
        if case["text_scale"] != 100:
            # Enlarge type inside the same 460px window as Tk. Zooming the
            # document would double both the window and its backing dimensions.
            page.evaluate("""scale => {
                const sizes = Array.from(document.querySelectorAll('.fw, .fw *, .minbar, .minbar *'))
                    .filter(el => el instanceof HTMLElement)
                    .map(el => [el, getComputedStyle(el).fontSize, getComputedStyle(el).lineHeight]);
                for (const [el, size, line] of sizes) {
                    el.style.fontSize = parseFloat(size) * scale + 'px';
                    if (line !== 'normal') el.style.lineHeight = parseFloat(line) * scale + 'px';
                }
            }""", case["text_scale"] / 100)
        page.evaluate("document.fonts.ready")
        page.locator(".fw, .minbar").screenshot(
            path=str(path), animations="disabled", caret="initial", timeout=15000)
    finally:
        page.close()


def compare_pair(case):
    from reference_shots import _pair
    return _pair(Path(case["reference_png"]), Path(case["production_png"]), Path(case["pair_png"]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--id", action="append", default=[], help="FW row; repeatable")
    parser.add_argument("--theme", action="append", choices=("light", "dark", "system"), default=[])
    parser.add_argument("--text-scale", action="append", type=int, choices=(100, 200), default=[])
    parser.add_argument("--device-scale", action="append", type=int, choices=(1, 2), default=[])
    args = parser.parse_args(argv)
    actual_argv = list(sys.argv[1:] if argv is None else argv)
    cases = [case for case in capture_cases(sys.platform)
             if (not args.id or case["row"] in args.id)
             and (not args.theme or case["theme"] in args.theme)
             and (not args.text_scale or case["text_scale"] in args.text_scale)
             and (not args.device_scale or case["device_scale"] in args.device_scale)]
    if not cases:
        parser.error("no capture cases match the requested variants")
    from playwright.sync_api import sync_playwright

    native = None
    native_error = None
    try:
        native = NativeWalk()
    except Exception as exc:
        native_error = exc
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            try:
                def production(case, path):
                    if native_error is not None:
                        raise native_error
                    return native.capture(case, path)

                return run_walk(args.out, cases,
                                lambda case, path: reference_shot(browser, case, path),
                                production, compare_pair, actual_argv)
            finally:
                browser.close()
    finally:
        if native is not None:
            native.close()


if __name__ == "__main__":
    raise SystemExit(main())
