"""Flow's side of Flow.app on a Mac (docs/mac-app-plan.md, Phases 1-2).

`native/flow_app.swift` is the process macOS sees: it owns the menu-bar icon and the
permissions, and starts this core with `FLOW_APP=1`. The two talk over the core's own
pipes, the shape `keys_mac` already uses with `flow_keys`:

- **in, on stdin**, one command a line, each the same thing the pill's own menu does:
  `open-home [page]`, `open-notes`, `paste-last`, `show-pill`, `hide-pill`,
  `toggle-draft`, `hide-hour`, `pin` (pin the window you are in, or let the pin go: the
  pill's pin end), `mode <dictate|refine|converse>`, `quit`; and
  `access <mic> <listen> <ax>`, each `on`, `off` or `ask` (not asked yet): the three
  permissions as Flow.app sees them, sent at start and whenever one changes, which Home's
  first run draws (Mac parity slice 4). It is kept here, not handed to the pill.
- **out, on stdout**, lines that start `@flow-app `: `ready`, `mode <m>`, `last 0|1`,
  `last-text <base64>`, `status <base64>` (the Ready menu's microphone and agent),
  `draft 0|1`, `fn 0|1` (the legacy keyboard state),
  `state idle|listening|speaking` (the legacy activity line), `health <state>`,
  `failure-info <code> <sentence-base64> <label-base64> <action>` (the shared ladder),
  `failure <code>` / `fixed <code>` (the shared snapshot), and `pill 0|1` (whether the
  pill was asked for), `pin <app>` or `pin -`, `target <app>` or `target -`. A command
  may end in `#<id>`, answered by `ok <id>` or `fail <id> <code>`. Other lines are
  `home <url>`, `home-close`, `ask mic|listen|ax` and `relaunch`. Everything else Flow
  prints goes to the app's
  log, so these are told apart by prefix.

Flow.app starts with the resting pill visible unless Settings turns it off.
The menu-bar icon shows microphone and playback status and can temporarily
show or hide the pill without changing the next launch.

Nothing here runs off a Mac or outside Flow.app: `active()` is the gate, and a terminal
`uv run flow` is exactly what it was.
"""

from __future__ import annotations

import base64
import os
import queue
import sys
import threading

#: Set by Flow.app for the core it starts.
ENV = "FLOW_APP"
#: Optional per-launch IPC nonce set by Flow.app for authenticating stdout frames.
NONCE_ENV = "FLOW_APP_NONCE"
#: What marks a line on stdout as meant for Flow.app rather than for its log.
PREFIX = "@flow-app "
#: The permissions Flow.app reports, in the order `access` sends them.
ACCESS = ("mic", "listen", "ax")
ACCESS_STATES = ("on", "off", "ask")

#: The Link of this run, once started: Flow Home reaches Flow.app through it.
current: "Link | None" = None

#: Modes by the names both sides use; the session's own constants.
MODES = ("dictate", "refine", "converse")
#: How often the menu-bar side is caught up, in ms. The commands are a person's clicks.
POLL_MS = 100


def active(environ=None, platform: str | None = None) -> bool:
    """Whether this core was started by Flow.app on a Mac."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    return platform == "darwin" and environ.get(ENV) == "1"


def hide_from_dock() -> bool:
    """Take the core out of the Dock: Flow.app's menu-bar icon is the way back to the
    pill (Show the pill), as the tray icon is on Windows, and a second "Python" tile
    beside it named nothing anyone chose. `NSApplicationActivationPolicyAccessory`."""
    from .ui import _objc_send
    import ctypes

    got = _objc_send(ctypes.c_void_p)
    set_policy = _objc_send(ctypes.c_bool, ctypes.c_long)
    if got is None or set_policy is None:
        return False
    send, cls, sel = got
    try:
        app = send(cls(b"NSApplication"), sel(b"sharedApplication"))
        return bool(app) and bool(set_policy[0](app, sel(b"setActivationPolicy:"), 1))
    except (OSError, ValueError):
        return False


#: Said when Flow.app is opened while a Flow started from a terminal is still running.
#: The terminal one keeps the lock, so Flow.app hands over to it and closes; without this
#: it vanished with no word (2026-12-08, the first open of Flow.app).
ALREADY_RUNNING = ("Flow is already running from a terminal, so that one is still in "
                   "charge and Flow.app has closed. Quit it (right-click the pill, then "
                   "Quit Flow), then open Flow again.")


def say_already_running(run=None) -> bool:
    """Tell the person, in a macOS alert, why Flow.app closed. `osascript display alert`
    needs no permission. False when it could not be shown."""
    import subprocess

    run = subprocess.run if run is None else run
    try:
        run(["/usr/bin/osascript", "-e", f'display alert "Flow" message "{ALREADY_RUNNING}"'],
            capture_output=True, timeout=120)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def state_of(session) -> str:
    """What the menu-bar icon shows. A reply playing wins over an open mic, because the
    mic is deaf while Flow talks (`Session.hearing`). Only a real True counts."""
    if getattr(session, "talking", False) is True:
        return "speaking"
    live = getattr(session, "ask_live", None)
    if getattr(live, "enabled", False) is True:
        return "speaking" if live.speaking else "listening"
    if getattr(session, "capturing", False) is True:
        return "listening"
    return "idle"


def pinned_name(surface) -> str:
    """What the menu says is pinned: the app's name, or "-" for nothing."""
    if not getattr(surface, "pinned", 0):
        return "-"
    name = getattr(surface, "pinned_name", "")
    return " ".join(name.split()) if isinstance(name, str) and name.strip() else "that window"


def target_name(surface) -> str:
    """The app the pin would take, by the name a Mac shows: the owner of the pill's own
    `paste_target`, so the menu's "Pin to <app>" names what `pin` pins. "-" for none."""
    try:
        from . import windows_mac  # noqa: PLC0415 - darwin only

        pid = windows_mac.window_pid(getattr(surface, "paste_target", 0) or 0)
        exe, _bundle, shown = windows_mac.app_names(pid)
        name = " ".join((shown or exe).split())
        return name or "-"
    except Exception:  # noqa: BLE001
        return "-"


def encoded(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def status_line(snapshot: dict) -> str:
    """The microphone and agent named in the Ready menu's disabled status row."""
    mic = snapshot["mic"]["name"] or "No microphone"
    provider = snapshot["agent"]["name"]
    agent = {"claude": "Claude Code", "codex": "Codex"}.get(provider, provider)
    return " · ".join(part for part in (mic, agent) if part)


def fn_talks(hotkeys) -> bool:
    """Whether Fn is one of the talk keys, which only a profile that chose it makes it."""
    for name in ("chord", "fn_chord"):
        mods = getattr(getattr(hotkeys, name, None), "mods", None)
        if isinstance(mods, (set, frozenset)) and mods == {"fn"}:
            return True
    return False


class Link:
    """The core's end of the pipe to Flow.app.

    A thread reads stdin into a queue; the surface's own Tk loop drains it, because Tk
    is not to be touched from another thread. `attach` is called again on a design
    switch, and the old surface's loop stops by itself when it is no longer current.
    """

    def __init__(self, stdin=None, stdout=None, *, nonce: str | None = None) -> None:
        self.stdin = sys.stdin if stdin is None else stdin
        self.stdout = sys.__stdout__ if stdout is None else stdout
        self._nonce = (os.environ.get(NONCE_ENV, "") if nonce is None else nonce).strip()
        self.commands: queue.Queue[str] = queue.Queue()
        self.surface = None
        self._said: dict[str, str] = {}
        self._target_cache: tuple[int, str] | None = None
        self._snap_key: tuple | None = None
        self._reader: threading.Thread | None = None
        #: The three permissions as Flow.app last said (`access`), or None before.
        self.access: dict[str, str] | None = None

    def start(self) -> None:
        global current
        current = self
        if self._reader is None:
            self._reader = threading.Thread(target=self._read, daemon=True,
                                            name="flow-app")
            self._reader.start()

    def _read(self) -> None:
        saw_quit = False
        try:
            for line in self.stdin:
                line = line.strip()
                if line.startswith("access "):
                    self.heard_access(line)
                elif line:
                    if line.partition("#")[0].strip() == "quit":
                        saw_quit = True
                    self.commands.put(line)
        except (OSError, ValueError):
            pass
        finally:
            if active() and not saw_quit:
                self.commands.put("quit")

    def attach(self, surface) -> None:
        self.surface = surface
        self._said.clear()
        self._target_cache = None
        self._snap_key = None
        # Keep menu visibility controls attached when replacing the surface.
        if hasattr(surface, "menu_bar"):
            surface.menu_bar = True
        if not self._said_ready:
            self.emit("ready")
            self._said_ready = True
        self._report_failure_records()
        self._schedule(surface)

    _said_ready = False

    def _schedule(self, surface) -> None:
        try:
            surface.after(POLL_MS, lambda: self.poll(surface))
        except Exception:  # noqa: BLE001 - a surface being torn down
            pass

    def poll(self, surface) -> None:
        """Drain and report, then come back: the re-schedule is in `finally`, as every
        loop on Tk's thread keeps it (docs/architecture.md, threads), so one raise cannot
        stop the menu bar from hearing the core for the rest of the run."""
        if surface is not self.surface:
            return
        try:
            while True:
                try:
                    self.dispatch(self.commands.get_nowait())
                except queue.Empty:
                    break
            self.report()
        except Exception:  # noqa: BLE001 - the menu is never worth the core
            pass
        finally:
            self._schedule(surface)

    def dispatch(self, line: str) -> bool:
        """Do one command and acknowledge its optional trailing request id."""
        command, marker, request = line.rpartition("#")
        if not marker:
            command, request = line, ""
        s = self.surface

        def reply(ok: bool, code: str = "") -> bool:
            if request:
                self.emit("ok", request) if ok else self.emit("fail", request, code)
            return ok

        if s is None:
            word, _, _arg = command.partition(" ")
            if word == "open-home":
                self.commands.put(line)
                return True
            return reply(False, "no_surface")
        word, _, arg = command.partition(" ")
        try:
            if word == "open-home":
                s._open_home(arg or "home")
            elif word == "paste-last":
                s._paste_last()
            elif word == "show-pill":
                s._reopen()
            elif word == "hide-pill" and callable(getattr(s, "hide_pill", None)):
                s.hide_pill()
            elif word == "pin" and callable(getattr(s, "_toggle_pin", None)):
                s._toggle_pin()
            elif word == "open-notes" and callable(getattr(s, "_open_notes", None)):
                s._open_notes()
            elif word == "toggle-draft" and callable(getattr(s, "_toggle_landing", None)):
                s._toggle_landing()
            elif word == "hide-hour" and callable(getattr(s, "_hide_for_hour", None)):
                s._hide_for_hour()
            elif word == "mode" and arg in MODES:
                s._pick_mode(arg)
            elif word == "quit":
                s.quit_app()
            else:
                return reply(False, "unknown_command")
        except Exception:  # noqa: BLE001 - a menu click never takes the core down
            return reply(False, "command_failed")
        return reply(True)

    def _report_failure_records(self) -> None:
        from .failure import _CAUSES

        for code, (sentence, label, action) in _CAUSES.items():
            self.emit("failure-info", code, encoded(sentence), encoded(label), action)

    def report(self) -> None:
        """Tell Flow.app what its menu shows, when it changed."""
        session = getattr(self.surface, "session", None)
        if session is None:
            return
        mode = getattr(session, "mode", "")
        last = getattr(session, "last_handed", "")
        self._say("mode", mode if mode in MODES else "")
        self._say("last", "1" if isinstance(last, str) and last else "0")
        last_text = encoded(last) if isinstance(last, str) else ""
        if self._said.get("last-text") != last_text:
            self._said["last-text"] = last_text
            self.emit("last-text", last_text)
        self._say("fn", "1" if fn_talks(getattr(self.surface, "hotkeys", None)) else "0")
        state = state_of(session)
        self._say("state", state)
        self._say("pill", "1" if getattr(self.surface, "pill_wanted", False) is True else "0")
        self._say("pin", pinned_name(self.surface))
        wid = getattr(self.surface, "paste_target", 0) or 0
        if self._target_cache is None or self._target_cache[0] != wid:
            self._target_cache = (wid, target_name(self.surface))
        self._say("target", self._target_cache[1])
        holds = getattr(self.surface, "_holds_here", None)
        draft = "1" if callable(holds) and holds() is True else "0"
        snap_key = self._snapshot_key(session)
        idle = (
            state == "idle"
            and getattr(session, "asking", False) is not True
            and getattr(session, "activity", None) is None
        )
        if idle and snap_key == self._snap_key:
            self._say("draft", draft)
            return
        from .snapshot import build_snapshot

        snap = build_snapshot(session, self.surface, access=self.access)
        self._snap_key = snap_key
        self._say("status", encoded(status_line(snap)))
        self._say("draft", draft)
        self._say("health", snap["health"])
        failures = ",".join(f["code"] for f in snap["failures"])
        if self._said.get("failures") != failures:
            previous = set(self._said.get("failures", "").split(",")) - {""}
            current = {f["code"] for f in snap["failures"]}
            for code in sorted(current - previous):
                self.emit("failure", code)
            for code in sorted(previous - current):
                self.emit("fixed", code)
            self._said["failures"] = failures

    def _snapshot_key(self, session) -> tuple:
        asr = getattr(session, "asr", None)
        mic = getattr(session, "mic", None)
        live = getattr(session, "ask_live", None)
        hotkeys = getattr(self.surface, "hotkeys", None)
        helper = getattr(hotkeys, "helper", None)
        active = getattr(session, "failures", ())
        failures = tuple(
            tuple(sorted((k, repr(v)) for k, v in e.items()))
            if isinstance(e, dict) else repr(e)
            for e in (active if isinstance(active, (list, tuple)) else ())
        )
        access = tuple(sorted(self.access.items())) if self.access else None
        return (
            getattr(session, "capturing", False) is True,
            getattr(session, "talking", False) is True,
            getattr(session, "asking", False) is True,
            getattr(session, "activity", None) is not None,
            getattr(session, "stopped", False) is True,
            getattr(live, "enabled", False) is True,
            bool(getattr(live, "speaking", False)),
            bool(getattr(asr, "loading", False)),
            bool(getattr(asr, "loaded", False)),
            getattr(mic, "device_name", None),
            getattr(session, "provider", None),
            failures,
            access,
            getattr(self.surface, "pill_wanted", False) is True,
            helper is not None,
            getattr(helper, "proc", None) is not None,
            getattr(helper, "alive", True),
        )

    def _say(self, key: str, value: str) -> None:
        if value and self._said.get(key) != value:
            self._said[key] = value
            self.emit(key, value)

    def heard_access(self, line: str) -> bool:
        """`access <mic> <listen> <ax>` from Flow.app. False when malformed."""
        words = line.split()[1:]
        if len(words) != len(ACCESS) or any(w not in ACCESS_STATES for w in words):
            return False
        self.access = dict(zip(ACCESS, words))
        return True

    def emit(self, *words: str) -> None:
        try:
            payload = " ".join(words)
            if self._nonce:
                self.stdout.write(f"{PREFIX}{self._nonce} {payload}\n")
            else:
                self.stdout.write(PREFIX + payload + "\n")
            self.stdout.flush()
        except (OSError, ValueError, AttributeError):
            pass
