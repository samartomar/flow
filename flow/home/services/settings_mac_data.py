from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from ... import fs_safe
from ..api import ApiError, _update_ready


LABEL = "com.samartomar.flow"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _run(arguments: list[str], *, ignore_hints: tuple[str, ...] = ()) -> None:
    try:
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ApiError("could not change Open at login") from exc
    if result.returncode:
        detail = (result.stderr or "").strip().lower()
        if ignore_hints and any(hint in detail for hint in ignore_hints):
            return
        raise ApiError("could not change Open at login")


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
        raise ApiError("could not change Open at login") from exc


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
                _run(
                    ["/bin/launchctl", "bootout", domain, str(path)],
                    ignore_hints=(
                        "not loaded", "no such process", "could not find",
                        "input/output error", "exited 3", "exited 5", "exited 113",
                    ),
                )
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
                    raise ApiError("could not forget corrections") from exc
            profile = self.api.profile
            if profile is not None:
                sync_dir = profile.path.parent / "sync"
                if (sync_dir.exists() and not fs_safe.is_link(sync_dir.parent)
                        and not fs_safe.is_link(sync_dir)):
                    sync_real = Path(os.path.realpath(sync_dir))
                    for entry in list(sync_dir.iterdir()):
                        if fs_safe.is_link(entry) or not entry.is_file():
                            continue
                        if Path(os.path.realpath(entry)).parent != sync_real:
                            continue
                        is_import = entry.name == "offline.import.json" or entry.name.endswith(".import.json")
                        is_baseline = (
                            entry.suffix == ".json"
                            and len(entry.stem) == 64
                            and all(ch in "0123456789abcdef" for ch in entry.stem)
                        )
                        if is_import or is_baseline:
                            try:
                                entry.unlink(missing_ok=True)
                            except OSError as exc:
                                raise ApiError("could not forget sync cache") from exc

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
