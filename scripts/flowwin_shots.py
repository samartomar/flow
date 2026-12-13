"""Photograph the real Tk Flow window in the 14 redesign states.

Uses the same fake-session discipline as compact_shots.py and mac_capture.py:
no microphone, agent, global key or paste is touched. On a Mac, screencapture
must already be permitted; a failure leaves no image and is reported.

    uv run --with pillow python scripts/flowwin_shots.py --out .shots/flowwin
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from flow.flow_notes import NoteStore  # noqa: E402
from flow.flow_window import FlowWindow, attach_tk  # noqa: E402
from flow.history import ANSWERED, ASKED, make_entry  # noqa: E402

ROWS = {
    1: "conversation", 2: "streaming", 3: "unfocused", 4: "lens-list",
    5: "note", 6: "note-ask-drawer", 7: "send-preview", 8: "versions",
    9: "expand-draft", 10: "job", 11: "empty", 12: "no-agent",
    13: "minimised", 14: "windows",
}


def capture_cases(platform: str) -> list[dict]:
    cases = []
    for number, name in ROWS.items():
        host = "macos" if platform == "darwin" else platform
        platforms = ("windows",) if number == 14 else (host,)
        for native_platform in platforms:
            for theme in ("light", "dark", "system"):
                for text_scale in (100, 200):
                    for device_scale in (1, 2):
                        windows = native_platform == "windows"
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
                        })
    return cases

ANSWER = """## Retry belongs in the scheduler

- Move `retry_budget` into `Scheduler`.
- Return an acknowledgement token.

```python
if not batch.acked:
    self.retry(batch)
```

[Runbook](https://example.com/runbook)"""
NOTE = """# Audit logging prompt

Writes go through store.py and the two importers. The ingest loop must not slow down.

- Which writes count, and who reads the log?
- Is async logging acceptable?
- If logging fails, the write still succeeds."""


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


def capture(window, path: Path) -> bool:
    widget = window.view.tk
    widget.lift()
    widget.update_idletasks()
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    box = (x, y, x + widget.winfo_width(), y + widget.winfo_height())
    if sys.platform == "darwin":
        return shots.mac_capture.grab(box, path) is not None
    from PIL import ImageGrab

    path.parent.mkdir(parents=True, exist_ok=True)
    ImageGrab.grab(box, all_screens=True).save(path)
    return path.is_file()


def main() -> int:
    import shots

    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path(".shots/flowwin"))
    args = parser.parse_args()
    root = tk.Tk()
    root.withdraw()
    session = shots.FakeSession()
    session.cli = SimpleNamespace(name="claude")
    session.target_app = "Terminal"
    session.jobs = SimpleNamespace(jobs=[])
    session.conversation = "conv-retry"
    session.exchanges = []
    session.events = lambda: []
    session.answer_job = lambda number, option: True
    session.select_lens = lambda key: True
    session.ask = lambda question: ""
    session.stop_ask = lambda: True
    session.reply = ANSWER
    with tempfile.TemporaryDirectory() as tmp:
        window = FlowWindow(session, NoteStore(Path(tmp)), landing=Landing())
        attach_tk(window, root)
        note = window.new_note(NOTE, target=99, target_app="Terminal")
        second = window.notes.create("# Release note\n\nA small note")
        window.open_conversation()
        session.exchanges = [make_entry(ASKED, "Should retry live in the worker or scheduler?"),
                             make_entry(ANSWERED, ANSWER)]
        window.answer = ANSWER

        def reset():
            conversation = next((t for t in window.tabs if t.kind == "conversation"), None)
            window.current = conversation or window.open_conversation()
            window.visible = True
            window.activated = True
            window.minimised = False
            window.previewing = False
            window.versions_open = False
            window.lenses_open = False
            window.ask_drawer = False
            window.streaming = ""
            window.windows = False
            session.cli = SimpleNamespace(name="claude")
            session.jobs.jobs = []
            window._refresh()

        states = {}
        for number, name in ((1, "conversation"), (3, "unfocused"), (4, "lens-list"),
                             (14, "windows")):
            def state(number=number, name=name):
                reset()
                window.activated = number != 3
                window.lenses_open = number == 4
                window.windows = number == 14
                window._refresh()
            states[number] = (name, state)

        def streaming():
            reset()
            window.streaming = "## Retry\n- Moving it into the scheduler"
            window._refresh()
        states[2] = ("streaming", streaming)

        def note_state():
            reset()
            window.open_note(note.id)
            window.visible = True
            window.activated = True
            window._refresh()
        states[5] = ("note", note_state)

        def drawer():
            note_state()
            window.ask_drawer = True
            window.answer = "Keep the log for 90 days. The support team reads it."
            window._refresh()
        states[6] = ("note-ask-drawer", drawer)

        def preview():
            note_state()
            window.preview_send()
        states[7] = ("send-preview", preview)

        def versions():
            note_state()
            window.type_note(NOTE + "\n\nWho owns retention?")
            window.add_line_to_note("Ask added the retention question.")
            window.show_versions()
        states[8] = ("versions", versions)

        def expand():
            reset()
            session.draft.text = ("can you look at why the nightly export skips the last batch "
                                  "and add a test that drains the queue")
            window.expand_draft()
            window.activated = True
            window._refresh()
        states[9] = ("expand-draft", expand)

        def job():
            reset()
            option = SimpleNamespace(id="allow", label="Go ahead")
            question = SimpleNamespace(
                title="Ready to change 3 files",
                detail="scheduler.py · worker.py · tests/test_retry.py\nMove retry and add its test.",
                options=(option,),
            )
            session.jobs.jobs = [SimpleNamespace(
                num=1, state="needs you", question=question, title="Move the retry")]
            window._refresh()
        states[10] = ("job", job)

        def empty():
            reset()
            window.current = None
            window.tabs = []
            window._refresh()
        states[11] = ("empty", empty)

        def no_agent():
            empty()
            session.cli = None
            window.open_conversation()
            window.visible = True
            window.activated = True
            window._refresh()
        states[12] = ("no-agent", no_agent)

        def minimised():
            reset()
            window.minimise()
        states[13] = ("minimised", minimised)

        captured = 0
        for number in range(1, 15):
            name, set_state = states[number]
            set_state()
            for _ in range(4):
                root.update()
            path = args.out.resolve() / f"{number:02d}-{name}.png"
            if capture(window, path):
                captured += 1
                print(path)
            else:
                print(f"  ! {name}: no capture (permission unavailable)", file=sys.stderr)
        window.view.tk.destroy()
    root.destroy()
    print(f"{captured}/14 real Tk states captured")
    return 0 if captured == 14 else 1


if __name__ == "__main__":
    raise SystemExit(main())
