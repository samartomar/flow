from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from ..api import ApiError, _update_ready


LABEL = "com.samartomar.flow"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _run(arguments: list[str]) -> None:
    try:
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ApiError(f"could not change Open at login: {exc}") from exc
    if result.returncode:
        detail = result.stderr.strip() or f"launchctl exited {result.returncode}"
        raise ApiError(f"could not change Open at login: {detail}")


def _windows_command() -> str:
    if getattr(sys, "frozen", False):
        arguments = [sys.executable]
    else:
        exe = Path(sys.executable)
        pythonw = exe.with_name("pythonw.exe")
        target = (str(pythonw)
                  if exe.name.lower() == "python.exe" and pythonw.is_file()
                  else sys.executable)
        arguments = [target, "-m", "flow"]
    return subprocess.list2cmdline(arguments)


def _windows_open_at_login() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, LABEL)
            return bool(value)
    except OSError:
        return False


def _set_windows_open_at_login(enabled: bool) -> None:
    import winreg

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, LABEL, 0, winreg.REG_SZ, _windows_command())
            else:
                try:
                    winreg.DeleteValue(key, LABEL)
                except FileNotFoundError:
                    pass
    except OSError as exc:
        raise ApiError(f"could not change Open at login: {exc}") from exc


def open_at_login() -> bool:
    if sys.platform == "win32":
        return _windows_open_at_login()
    return sys.platform == "darwin" and _agent_path().is_file()


def set_open_at_login(enabled: bool) -> None:
    if not isinstance(enabled, bool):
        raise ApiError("Open at login is true or false")
    if sys.platform == "win32":
        _set_windows_open_at_login(enabled)
        return
    if sys.platform != "darwin":
        raise ApiError("Open at login is available on macOS and Windows")
    path = _agent_path()
    domain = f"gui/{os.getuid()}"
    if not enabled:
        if path.exists():
            try:
                _run(["/bin/launchctl", "bootout", domain, str(path)])
            except ApiError as exc:
                msg = str(exc).lower()
                if not any(hint in msg for hint in (
                    "not loaded", "no such process", "could not find",
                    "input/output error", "exited 3", "exited 5", "exited 113",
                )):
                    raise
            finally:
                path.unlink(missing_ok=True)
        return
    arguments = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "flow"]
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": arguments,
        "RunAtLoad": True,
    }))
    temporary.replace(path)
    try:
        _run(["/bin/launchctl", "bootstrap", domain, str(path)])
    except ApiError:
        path.unlink(missing_ok=True)
        raise


class MacDataService:
    def __init__(self, api) -> None:
        self.api = api

    def set_this_mac(self, body: dict) -> None:
        if "open_at_login" in body:
            set_open_at_login(body["open_at_login"])
        if body.get("restart_update"):
            ready = getattr(self.api.home, "update_ready", None) or _update_ready()
            if not ready:
                raise ApiError("there is no downloaded update to restart to", 409)
            from ...ui import modifiers_held

            hotkeys = self.api.home.hotkeys
            if self.api._call(lambda: modifiers_held(hotkeys)):
                raise ApiError("let go of the keys, then choose Download again", 409)
            raise ApiError("this copy cannot install an update itself; choose Download instead", 409)
        if body.get("start_over"):
            if body.get("confirmation") != "START OVER":
                raise ApiError("confirm Start over before forgetting your data")
            busy = self.api.home.voice.busy()
            if busy:
                raise ApiError(busy, 409)
            self.api.history_choice({"choice": "off"})
            lexicon = self.api._lexicon_path()
            if lexicon is not None:
                try:
                    from flow.snippets import path_for

                    lexicon.unlink(missing_ok=True)
                    path_for(lexicon).unlink(missing_ok=True)
                except OSError as exc:
                    raise ApiError(f"could not forget corrections: {exc}") from exc

            def forget_learning() -> None:
                from collections import Counter

                from ...audio import SpeechGate

                profile = self.api.profile
                profile.pairs = Counter()
                profile.misroutes = Counter()
                profile.dismissed = set()
                for name in ("floor_db", "speech_db", "confidence", "calibrated_at",
                             "calibrated_device"):
                    setattr(profile, name, None)
                gate = getattr(self.api.session, "gate", None)
                if gate is not None:
                    fresh = SpeechGate()
                    gate.floor_db, gate.margin_db = fresh.floor_db, fresh.margin_db
                for name in ("recent", "egress", "_recent", "_egress"):
                    values = getattr(self.api.session, name, None)
                    if callable(getattr(values, "clear", None)):
                        values.clear()

            self.api._call(forget_learning)
            self.api._save()
