from __future__ import annotations

import os
import queue
import sys
from pathlib import Path

from ... import answer_styles, ask_choices, kinds, perspectives, transforms as tx
from ...edits import SEND_WORD_PRESETS, enter_word
from ...profile import STYLES_MAX
from ...refine import NAME_MAX, STYLE_MAX
from ...shortcuts import parsed_overrides
from ...version import check_update, version
from .. import api as _api, voicepacks as _voicepacks
from ..api import (
    AGENT_NAMES,
    ASK_CHORD_EXAMPLE,
    CHORD_EXAMPLE,
    HERE,
    HOTKEY_LABELS,
    ApiError,
    _app_rows,
    _ask_choices,
    _hotkey_module,
    _shortcut,
    _update_ready,
    _writing,
)
from . import SERVICES, call_mutating
from .settings_mac_data import MacDataService, open_at_login as _open_at_login


def _commit(api, profile, apply, restore) -> None:
    """Run `apply()` and `profile.save()` on the session thread, rolling back on failure."""
    def run() -> None:
        snap = restore()
        apply()
        try:
            ok = profile.save()
        except Exception:
            snap()
            raise
        if not ok:
            snap()
            raise ApiError("could not save settings")

    call = getattr(api, "_call_mutating", None)
    if callable(call):
        call(run)
    else:
        api._call(run)


def _hotkey_overrides(profile):
    return {action: combo for action, combo, _ in parsed_overrides(getattr(profile, "hotkeys", {}))}


def _with_hotkey(table, action, shortcut):
    # Preserve all unrelated entries, including hand edits we cannot parse.
    result = {key: value for key, value in table.items()
              if not isinstance(key, str) or key.strip().lower() != action}
    if shortcut:
        result[action] = shortcut
    return result


@SERVICES.register
class SettingsService:
    METHODS = ('google_sync', 'transfer', 'settings', '_speech_card', '_owned_bindings', 'recorder_validate', '_refresh_hold', 'record_shortcut', '_recorded_value', '_assign_recorded', 'settings_build', 'report_preview', 'set_this_mac', 'set_mic_order', 'set_mic_volume', 'set_theme', 'set_display_name', '_save_display_name', 'set_mic', 'set_gesture', 'set_hotkey', 'set_chord', 'set_ask_chord', 'set_send', 'set_workspace', 'add_workspace', '_switch_workspace', 'forget_workspace', 'set_read_answers', 'set_dev_vocab', 'set_privacy_shield', 'smart_turn_action', 'set_voice_id', 'noca_action', 'set_warm', 'set_check_update', 'set_flows', 'set_app', '_styles_changed', 'set_style', 'new_style', 'set_answer_style', 'new_answer_style', 'set_perspective', 'new_perspective', 'set_writing', 'update')

    def __init__(self, api) -> None:
        self.api = api

    def google_sync(self, body):
        sync = getattr(self.api.home, "sync", None)
        if body.get("action") in ("profile", "photo"):
            summary = sync.profile(load_photo=body["action"] == "photo") if sync else {"available": False, "busy": False}
            return dict(summary, greeting=getattr(self.api.profile, "display_name", ""))
        if sync is None:
            return {"available": False, "busy": False}
        return sync.command(body)

    def transfer(self, body):
        import json
        from flow import portable
        from flow.exports import save_download

        profile = self.api._need_profile()
        path = self.api.home.lexicon_path

        def run():
            action = body.get("action")
            categories = body.get("categories")
            sync = getattr(self.api.home, "sync", None)
            connected = sync and sync.account
            backup = sync.backup if connected else profile.path.parent / "sync" / "offline.import.json"
            if action in ("recover", "restore", "forget"):
                return sync.recover(body) if connected else portable.recover(profile, path, backup, body)
            if action == "review":
                data = portable.export(profile, path, portable.CATEGORIES)
                return data | {"keys": {
                    "terms": [portable.term_key(term) for term in data["terms"]],
                    "pairs": [portable.pair_key(wrong) for wrong, _ in data["pairs"]],
                }}
            if action in ("export", "download") and isinstance(categories, list):
                data = portable.export(profile, path, categories)
                text = json.dumps(data, ensure_ascii=False, indent=2)
                if action == "download":
                    reviewed = body.get("reviewed")
                    if not isinstance(reviewed, dict):
                        raise ValueError("Review before exporting.")
                    if any(data[c] != reviewed.get(c) for c in categories):
                        raise _api.ApiError("Your settings changed. Review them again.")
                    return {"name": save_download("Flow-settings", ".json", text.encode())}
                return {"file": text}
            if action in ("preview", "apply") and isinstance(body.get("file"), str):
                data = portable.loads(body["file"])
                if action == "preview":
                    return portable.preview(profile, path, data)
                current = portable.preview(profile, path, data)
                if current["changes"] != body.get("reviewed"):
                    raise _api.ApiError("Your settings changed. Review the file again.")
                portable.apply_with_backup(profile, path, data, body.get("choices"), backup)
                return {"applied": True}
            raise ValueError("Choose a transfer action.")

        try:
            def transfer_locked():
                sync = getattr(self.api.home, "sync", None)
                if not sync:
                    return run()
                with sync.lock:
                    if sync.busy and body.get("action") in ("apply", "restore", "forget"):
                        raise _api.ApiError("Wait for sync to finish.")
                    return run()

            return self.api._call(transfer_locked)
        except OSError as exc:
            raise _api.ApiError("Check access to your settings and Downloads folders.") from exc
        except (ValueError, RecursionError, TypeError, KeyError) as exc:
            raise _api.ApiError("Check the settings file and selected categories.") from exc

    def settings(self, _body: dict) -> dict:
        from ... import mic_volume
        from ...audio import input_devices

        s = self.api.session
        profile = self.api.profile
        hotkeys = self.api.home.hotkeys
        chord = getattr(hotkeys, "chord", None) if hotkeys is not None else None
        ask_chord = getattr(hotkeys, "ask_chord", None) if hotkeys is not None else None

        def read() -> dict:
            mic = getattr(s, "mic", None)
            return {
                "current": getattr(mic, "device_name", "") or "",
                "last_silent_blocks": getattr(self.api.home.surface, "last_silent_blocks", None),
                # A device index with no name behind it came from `--device`: the page
                # says so, because that is the one choice this page did not make.
                "flag": (getattr(mic, "pinned", None) is not None
                         and not getattr(mic, "want", None)),
                "workspace": getattr(s, "workspace", None),
                "agent": getattr(s, "provider", "") or "",
                "preferences": _api.agents.preferences(s),
                "read_answers": not bool(getattr(s, "muted", True)),
            }

        live = self.api._call(read)
        chosen = getattr(hotkeys, "chosen", {}) if hotkeys is not None else {}
        overrides = _hotkey_overrides(profile)
        table = getattr(hotkeys, "shortcuts", None) if hotkeys is not None else None
        notes = dict(getattr(table, "clashes", {}) or {})
        for action in getattr(hotkeys, "failed", ()) or ():
            if action in ("ask_once", "refine_once"):
                notes[action] = "Not active. Choose Change to retry this shortcut or pick another."
        for action in getattr(table, "voiceover", ()) or ():
            notes[action] = ("off while VoiceOver runs: it uses Control+Option, and Flow "
                             "gives those keys back until it stops")
        style_keys = dict(getattr(profile, "style_shortcuts", {}) or {})
        if sys.platform == "darwin":
            style_keys.setdefault(tx.PALETTE, chosen.get("style:tx:palette", ""))
        rows = [{"action": action, "label": label, "shortcut": chosen.get(action, ""),
                 "override": overrides.get(action, "") if isinstance(overrides.get(action), str)
                 else "", "note": notes.get(action, "")}
                for action, label in HOTKEY_LABELS.items()]
        mic_order = list(getattr(profile, "mic_order", []) or []) if profile is not None else []
        devices = input_devices()
        if live["current"] and all(dev["name"] != live["current"] for dev in devices):
            devices.append({"index": -1, "name": live["current"], "default": True})
        devices.sort(key=lambda dev: (mic_order.index(dev["name"])
                                      if dev["name"] in mic_order else len(mic_order),
                                      not dev.get("default", False), dev["name"]))
        listen = self.api.home.voice.listen.public()
        events = getattr(hotkeys, "recorder_events", None)
        if events is None:
            events = getattr(getattr(hotkeys, "button_hook", None), "recorder_events", None)
        try:
            kind, name = events.get_nowait() if events is not None else ("", "")
        except queue.Empty:
            kind, name = "", ""
        button_event = name if kind == "b" else ""
        lexicon_path = self.api._lexicon_path()
        paths = {
            "settings": str(profile.path.parent) if profile is not None else "",
            "trace": str(Path(self.api.home.trace_path).parent) if self.api.home.trace_path else "",
            "lexicon": str(lexicon_path) if lexicon_path is not None else "",
        }
        return {
            "mic": {
                "devices": [{**dev, "level_db": listen.get("level_db", -90)
                             if dev["name"] == (listen.get("device") or live["current"]) else -90,
                             "listening": listen.get("state") == "listening"
                             and dev["name"] == (listen.get("device") or live["current"])}
                            for dev in devices],
                "order": mic_order,
                "listen": listen,
                "current": live["current"],
                "chosen": getattr(profile, "mic_device", None) if profile is not None else None,
                "flag": live["flag"],
                "last_silent_blocks": live["last_silent_blocks"],
                "input_volume": mic_volume.get_input_volume(),
            },
            "shortcuts": {
                "available": hotkeys is not None,
                "lite": bool(self.api.home.lite),
                "chord": {
                    "keys": getattr(profile, "chord", "") if profile is not None else "",
                    "active": chord is not None,
                    "describe": chord.describe() if chord is not None else "",
                    "gesture": getattr(chord, "gesture", None)
                    or (getattr(profile, "gesture", "hold") if profile is not None else "hold"),
                },
                "ask_chord": {
                    "keys": getattr(profile, "ask_chord", "") if profile is not None else "",
                    "active": ask_chord is not None,
                    "describe": ask_chord.describe() if ask_chord is not None else "",
                },
                "hotkeys": rows,
            },
            "send": {
                "word": s.send_words[0],
                "enter_word": s.send_words[1],
                "presets": list(SEND_WORD_PRESETS),
                "pastes": bool(getattr(s, "pastes", True)),
            },
            "workspaces": {
                "current": live["workspace"],
                "recent": list(getattr(profile, "workspaces", []) or []) if profile else [],
                "trusted": list(getattr(profile, "trusted_workspaces", []) or []) if profile else [],
            },
            "ask": {"read_answers": live["read_answers"],
                    "speaks": getattr(s, "speaker", None) is not None},
            "startup": {
                "warm": bool(getattr(profile, "warm", True)) if profile else True,
                # Read the same way `warm` is - through getattr, defaulting to the safe
                # answer when there is no profile at all, which is what a demo or a
                # `--no-profile` launch hands this page. Off is the answer that can
                # never be wrong about somebody's privacy.
                "check": bool(getattr(profile, "check_update", False)) if profile else False,
            },
            # No "design" and no "classic" here since 2026-11-23: Flow has one pill
            # (decisions.md, "One surface"), so the page has no Design row to draw, no
            # Classic panel to size or place, and no route for either.
            # Whether Refine and Ask raise a panel while you talk (the earlier flow).
            "flows": {"panel": bool(getattr(profile, "panel_flows", False)) is True
                      if profile is not None else False},
            "apps": _app_rows(profile),
            "writing": _writing(profile),
            "transform_names": {tx.PALETTE: "Open palette",
                                **({tx.VIEW_CHANGES: "See changes"} if sys.platform == "darwin" else {}),
                                **{key: row["name"] for key, row in tx.catalog(profile).items()}},
            "style_shortcuts": style_keys,
            "perspectives": _ask_choices(profile, perspectives),
            "answer_styles": _ask_choices(profile, answer_styles),
            "paths": paths,
            "profile": profile is not None,
            "display_name": getattr(profile, "display_name", ""),
            "playback": getattr(profile, "keep_audio_session", True),
            "auto_train": {
                "enabled": bool(getattr(profile, "auto_train", True)) if profile is not None else False,
                "retention_days": 7,
                "clips": len(getattr(s, "history", None).playable_ids()) if getattr(s, "history", None) is not None else 0,
                "last": dict(getattr(profile, "auto_train_last", {}) or {}) if profile is not None else {},
            },
            "dev_vocab": (
                bool(getattr(profile, "dev_vocab", True))
                if profile is not None
                else bool(getattr(getattr(s, "asr", None), "dev_vocab", True))
            ),
            "privacy_shield": {
                "enabled": bool(getattr(profile, "privacy_shield", True)) if profile is not None else True,
                "extra_apps": list(getattr(profile, "privacy_shield_apps", []) or []) if profile is not None else [],
            },
            "smart_turn": _voicepacks.smart_turn_status(),
            "voice_id": self._voice_id_status(profile),
            "theme": getattr(profile, "theme", "light") if profile is not None else "light",
            "version": version(),
            "history": self.api._history_state(),
            "recorder": {"undo": getattr(self.api.home, "recorder_undo_token", None),
                         "event": button_event,
                         "device_name": getattr(hotkeys, "recorder_device_name", "")},
            "speech_model": self.api._speech_card(),
            "agent": {"current": live["agent"], "preferences": live["preferences"],
                      "label": AGENT_NAMES.get(live["agent"], live["agent"] or "None"),
                      "choices": ["auto"] + [c.name for c in _api.available()]},
            "projects": {"current": live["workspace"],
                         "recent": list(getattr(profile, "workspaces", []) or []) if profile else [],
                         "trusted": list(getattr(profile, "trusted_workspaces", []) or []) if profile else []},
            "updates": {"version": version(),
                        "ready": getattr(self.api.home, "update_ready", None) or _update_ready(),
                        "check": bool(getattr(profile, "check_update", False)) if profile else False},
            "this_mac": {
                "open_at_login": _open_at_login(),
                "sounds": bool(getattr(profile, "sounds", False)) if profile else False,
                "pause_media": bool(getattr(profile, "pause_media", False)) if profile else False,
                "ignored_apps": list(getattr(profile, "ignored_apps", []) or []) if profile else [],
                "sound_files": ["start.wav", "stop.wav"],
            },
            "pill": {"shown": not bool(getattr(self.api.home.surface, "_hidden", False))
                     and getattr(self.api.home.surface, "pill_wanted", True) is not False},
            "noca": self._noca_snapshot(),
        }

    def _noca_snapshot(self) -> dict:
        mgr = getattr(self.api.home, "noca", None)
        if mgr is None:
            return {"supported": False, "enabled": False}
        if mgr.enabled:
            mgr.refresh_async()
        return mgr.snapshot()

    def noca_action(self, body: dict) -> dict:
        """Manage the opt-in NOCA third-pill desktop-control runtime."""
        mgr = getattr(self.api.home, "noca", None)
        if mgr is None:
            raise ApiError("Desktop control is not available in this session.")
        action = str(body.get("action") or "status")
        if action == "status":
            return mgr.snapshot()
        if action == "refresh":
            return mgr.refresh_sync()
        if action in ("enable", "auto_approve", "talkback", "continuous", "debug_log"):
            self.api._need_profile()
            want = bool(body.get("on"))
            key = {
                "enable": "enabled",
                "auto_approve": "auto_approve",
                "talkback": "talkback",
                "continuous": "continuous",
                "debug_log": "debug_log",
            }[action]
            snap = mgr.configure(**{key: want})
            if action == "enable":
                surface = self.api.home.surface
                if surface is not None and callable(getattr(surface, "_sync_noca_pill", None)):
                    try:
                        call_mutating(self.api, surface._sync_noca_pill)
                    except Exception:
                        pass
            return snap
        if action == "endpoint":
            self.api._need_profile()
            new_ep = str(body.get("endpoint") or "").strip()
            new_model = body.get("model")
            if new_model is None:
                new_model = "" if new_ep != mgr.endpoint else None
            mgr.configure(endpoint=new_ep, model=str(new_model).strip() if new_model is not None else None)
            return mgr.refresh_sync()
        if action == "set_api_key":
            self.api._need_profile()
            try:
                return mgr.set_api_key(str(body.get("api_key") or ""), endpoint=body.get("endpoint"))
            except (ValueError, OSError) as exc:
                raise ApiError(str(exc)) from exc
        if action == "clear_api_key":
            self.api._need_profile()
            try:
                return mgr.set_api_key("", endpoint=body.get("endpoint"))
            except (ValueError, OSError) as exc:
                raise ApiError(str(exc)) from exc
        if action == "select_model":
            self.api._need_profile()
            new_ep = str(body.get("endpoint") or "").strip()
            new_model = str(body.get("model") or "").strip()
            mgr.configure(endpoint=new_ep, model=new_model)
            return mgr.refresh_sync()
        if action == "approval_mode":
            self.api._need_profile()
            try:
                return mgr.configure(approval_mode=str(body.get("mode") or ""))
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
        if action == "execution_mode":
            self.api._need_profile()
            try:
                return mgr.configure(execution_mode=str(body.get("mode") or ""))
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
        if action == "test_model":
            result = mgr.test_vision_model()
            snap = mgr.snapshot()
            snap["model_test"] = result
            return snap
        if action == "lock_window":
            try:
                return mgr.lock_active_window()
            except Exception as exc:
                raise ApiError(str(exc)) from exc
        if action == "unlock_window":
            return mgr.unlock_window()
        if action == "install":
            return mgr.install_async()
        if action == "start_services":
            try:
                return mgr.start_services()
            except Exception as exc:
                raise ApiError(str(exc)) from exc
        if action == "stop_services":
            return mgr.stop_services()
        if action == "stop_task":
            return mgr.stop_task()
        if action == "doctor":
            return mgr.doctor()
        if action == "ledger":
            raw_limit = body.get("limit", 200)
            try:
                limit = max(1, min(5000, int(raw_limit)))
            except (TypeError, ValueError):
                limit = 200
            return mgr.ledger_summary(limit=limit)
        if action == "open_privacy":
            try:
                return mgr.open_privacy(str(body.get("target") or ""))
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
        raise ApiError("Unknown NOCA action.")

    def _speech_card(self) -> dict:
        from .settings_speech_agent import speech_card

        return self.api._call(lambda: speech_card(self.api))

    def _owned_bindings(self, action="") -> list[str]:
        profile = self.api.profile
        if profile is None:
            return []
        overrides = _hotkey_overrides(profile)
        if action in ("ask_once", "refine_once") and action in getattr(self.api.home.hotkeys, "failed", ()):
            overrides.pop(action, None)
        return [profile.chord, profile.ask_chord, *overrides.values(),
                *getattr(profile, "style_shortcuts", {}).values()]

    def recorder_validate(self, body: dict) -> dict:
        from ...recorder import validate

        action = body.get("action", "")
        return validate(_shortcut(body), platform=body.get("platform"),
                        owned=self.api._owned_bindings(action),
                        allow_modifier_only=action in ("dictate", "ask"),
                        allow_buttons=not action or action in ("dictate", "ask"))

    def _refresh_hold(self, action: str) -> bool:
        if action not in ("dictate", "ask"):
            return True
        hotkeys = self.api.home.hotkeys
        if hotkeys is None:
            return True
        from ...recorder import BUTTONS

        shortcut = self.api._recorded_value(action)
        attr = "chord" if action == "dictate" else "ask_chord"
        previous = getattr(hotkeys, attr, None)
        ask = action == "ask"
        gesture = "hold" if ask else getattr(self.api.profile, "gesture", "hold")
        if not (shortcut or "").strip():
            new = None
        elif shortcut in BUTTONS:
            from ...buttons import button_hold

            new = button_hold(hotkeys.presses, shortcut, ask=ask, gesture=gesture)
            new.start()
        elif sys.platform == "darwin":
            from ...keys_mac import MacChord, parse_chord

            mods, _why = parse_chord(shortcut)
            if mods is None:
                return False
            new = MacChord(hotkeys.presses, mods, gesture=gesture,
                           action="ask" if ask else "talk",
                           end_action="ask-end" if ask else "talk-end",
                           break_action="ask-break" if ask else "talk-break",
                           toggle_action="ask-toggle" if ask else "toggle")
            new.installed = True
        else:
            from ...hotkey import ASK_ACTIONS, Chord, parse_chord

            mods, _why = parse_chord(shortcut)
            if mods is None:
                return False
            options = ASK_ACTIONS if ask else {"gesture": gesture}
            new = Chord(hotkeys.presses, mods, **options)
            talk = getattr(hotkeys, "chord", None)
            if not (ask and isinstance(talk, Chord) and getattr(talk, "installed", False)):
                if not new.start():
                    return False
        setattr(hotkeys, attr, new)
        if ask and not hasattr(hotkeys, "replace_ask_chord"):
            talk = getattr(hotkeys, "chord", None)
            riders = getattr(talk, "riders", None)
            if isinstance(riders, list):
                if previous is not None and previous in riders:
                    riders[:] = [rider for rider in riders if rider is not previous]
                if new is not None and not getattr(new, "installed", False) and new not in riders:
                    riders.append(new)
        mouse = getattr(hotkeys, "button_hook", None)
        if mouse is not None:
            mouse.listeners = [listener for listener in mouse.listeners if listener is not previous]
            if shortcut in BUTTONS and new is not None:
                mouse.listeners.append(new)
        if previous is not None and previous is not new:
            previous.stop()
        return True

    def _save_recording(self, action, shortcut):
        """Keep the Windows registration and profile together, including on Undo."""
        keys = self.api.home.hotkeys
        register = getattr(keys, "rebind_capture", None)
        if action not in ("ask_once", "refine_once") or not callable(register):
            profile = self.api._need_profile()

            def snap():
                prev = self.api._recorded_value(action)
                return lambda: self.api._assign_recorded(action, prev)

            _commit(
                self.api, profile,
                lambda: self.api._assign_recorded(action, shortcut),
                snap,
            )
            return

        def apply():
            profile = self.api.profile
            original = profile.hotkeys
            previous = keys.chosen.get(action, "")
            inactive = action in getattr(keys, "failed", ())
            if not register(action, shortcut):
                raise ApiError("Windows could not register this shortcut. Try another key.")
            try:
                profile.hotkeys = _with_hotkey(original, action, shortcut)
                if not profile.save():
                    raise ApiError("could not save settings")
            except Exception:
                profile.hotkeys = original
                if not register(action, previous):
                    # Another program may have claimed the old key during the save.
                    if register(action, "") and action not in keys.failed:
                        keys.failed.append(action)
                    raise ApiError("Could not restore the previous shortcut. Restart Flow.")
                if inactive and action not in keys.failed:
                    keys.failed.append(action)
                raise

        call_mutating(self.api, apply)

    def record_shortcut(self, body: dict) -> dict:
        import secrets

        from ...recorder import validate

        profile = self.api._need_profile()
        if "undo" in body:
            token = body.get("undo")
            previous = getattr(self.api.home, "recorder_undo", {}).get(token)
            if previous is None:
                raise ApiError("that recording has already been undone or is too old")
            action, shortcut = previous

            self._save_recording(action, shortcut)
            if not self.api._refresh_hold(action):
                raise ApiError("the previous hold could not be restored; restart Flow to use it")
            self.api.home.recorder_undo.pop(token, None)
            self.api.home.recorder_undo_token = None
            self.api._refresh_style_keys()
            return self.api.settings({})
        action = body.get("action")
        if action not in ("dictate", "ask", *HOTKEY_LABELS) \
                and not str(action).startswith("style:"):
            raise ApiError("record the Dictate or Ask hold, a Flow shortcut, or a style key")
        result = validate(_shortcut(body), owned=self.api._owned_bindings(action),
                          allow_modifier_only=action in ("dictate", "ask"),
                          allow_buttons=not action or action in ("dictate", "ask"))
        if not result["accepted"]:
            return {**self.api.settings({}), "recorder": {"undo": None, **result}}
        previous = self.api._recorded_value(action)

        self._save_recording(action, result["binding"])
        if not self.api._refresh_hold(action):
            self._save_recording(action, previous)
            raise ApiError("that hold could not start; the previous one is still active")
        token = secrets.token_urlsafe(18)
        if not hasattr(self.api.home, "recorder_undo"):
            self.api.home.recorder_undo = {}
        self.api.home.recorder_undo = {token: (action, previous)}
        self.api.home.recorder_undo_token = token
        self.api._refresh_style_keys()
        page = self.api.settings({})
        page["recorder"].update(result)
        return page

    def _recorded_value(self, action: str) -> str | None:
        if action == "dictate":
            return self.api.profile.chord
        if action == "ask":
            return self.api.profile.ask_chord
        if action in HOTKEY_LABELS:
            return _hotkey_overrides(self.api.profile).get(action, "")
        # Undo must distinguish an unbound palette ("") from the Mac default (absent).
        return getattr(self.api.profile, "style_shortcuts", {}).get(action.split(":", 1)[1])

    def _assign_recorded(self, action: str, shortcut: str | None) -> None:
        if action == "dictate":
            self.api.profile.chord = shortcut
        elif action == "ask":
            self.api.profile.ask_chord = shortcut
        elif action in HOTKEY_LABELS:
            self.api.profile.hotkeys = _with_hotkey(self.api.profile.hotkeys, action, shortcut)
        else:
            key = action.split(":", 1)[1]
            controls = (tx.PALETTE, tx.VIEW_CHANGES) if sys.platform == "darwin" else (tx.PALETTE,)
            if key not in (*self.api.profile.style_keys(), *controls, *tx.catalog(self.api.profile)):
                raise ApiError("that is not one of your styles")
            table = dict(self.api.profile.style_shortcuts)
            if shortcut or (shortcut == "" and key == tx.PALETTE and sys.platform == "darwin"):
                table[key] = shortcut
            else:
                table.pop(key, None)
            self.api.profile.style_shortcuts = table

    def settings_build(self, body: dict) -> dict:
        from .settings_speech_agent import change_build

        change_build(self.api, body)
        return self.api.settings({})

    def report_preview(self, _body: dict) -> dict:
        from ..report import build

        return {"text": build(self.api.home, self.api._mac_access()), "previewed": True}

    def set_this_mac(self, body: dict) -> dict:
        MacDataService(self.api).set_this_mac(body)
        profile = self.api._need_profile()
        ignored = body.get("ignored_apps", getattr(profile, "ignored_apps", []))
        if not isinstance(ignored, list) or len(ignored) > 64 \
                or any(not isinstance(app, str) or not app.strip() or len(app) > 80
                       or "/" in app or "\\" in app for app in ignored):
            raise ApiError("name the apps Flow ignores, one at a time")

        def apply() -> None:
            surface = self.api.home.surface
            if "pill_shown" in body and surface is None:
                raise ApiError("the pill is not available")
            prev = (profile.sounds, profile.pause_media, profile.pill_shown,
                    list(profile.ignored_apps))
            if "sounds" in body:
                profile.sounds = bool(body["sounds"])
            if "pause_media" in body:
                profile.pause_media = bool(body["pause_media"])
            if "pill_shown" in body:
                profile.pill_shown = bool(body["pill_shown"])
            profile.ignored_apps = list(dict.fromkeys(app.strip().lower() for app in ignored))
            if not profile.save():
                (profile.sounds, profile.pause_media, profile.pill_shown,
                 profile.ignored_apps) = prev
                raise ApiError("could not save settings")
            if "pill_shown" in body:
                surface.pill_wanted = profile.pill_shown
                if surface.pill_wanted:
                    surface.show_from_tray()
                elif getattr(surface, "menu_bar", False):
                    surface.hide_pill()
                else:
                    surface.hide_to_tray()

        call_mutating(self.api, apply)
        return self.api.settings({})

    def set_mic_order(self, body: dict) -> dict:
        names = body.get("names")
        if not isinstance(names, list) or len(names) > 32 \
                or any(not isinstance(name, str) or not name.strip() for name in names) \
                or len(set(names)) != len(names):
            raise ApiError("order the microphones by name, without duplicates")
        profile = self.api._need_profile()

        def snap():
            prev = list(profile.mic_order)
            return lambda: setattr(profile, "mic_order", prev)

        _commit(self.api, profile, lambda: setattr(profile, "mic_order", list(names)), snap)
        return self.api.settings({})

    def _save_display_name(self, name) -> None:
        if not isinstance(name, str) or len(name.strip()) > 60:
            raise ApiError("Enter a name up to 60 characters.")
        profile = self.api._need_profile()
        cleaned = " ".join(name.split())

        def snap():
            prev = profile.display_name
            return lambda: setattr(profile, "display_name", prev)

        _commit(self.api, profile, lambda: setattr(profile, "display_name", cleaned), snap)

    def set_display_name(self, body: dict) -> dict:
        self._save_display_name(body.get("display_name"))
        return self.api.settings({})

    def set_theme(self, body: dict) -> dict:
        theme = body.get("theme")
        from flow.profile import THEMES
        if theme not in THEMES:
            raise ApiError("the theme is light, dark or system")
        profile = self.api._need_profile()

        def snap():
            prev = profile.theme
            return lambda: setattr(profile, "theme", prev)

        _commit(self.api, profile, lambda: setattr(profile, "theme", theme), snap)
        return self.api.settings({})

    def set_mic_volume(self, body: dict) -> dict:
        from ... import mic_volume

        volume = body.get("volume")
        if isinstance(volume, bool) or not isinstance(volume, int) or not 0 <= volume <= 100:
            raise ApiError("Choose a microphone volume between 0 and 100.")
        ok, actual, err = mic_volume.set_input_volume(volume)
        if not ok:
            raise ApiError(err or "Could not change microphone input volume.")
        return {"volume": actual if actual is not None else volume}

    def set_mic(self, body: dict) -> dict:
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            raise ApiError("a microphone is named by its name")
        self.api.home.voice.stop_all()
        if not call_mutating(self.api, lambda: self.api.session.set_microphone(name or None)):
            raise ApiError("the microphone did not change - the note on the pill says why")
        return self.api.settings({})

    def set_gesture(self, body: dict) -> dict:
        gesture = body.get("gesture")
        if gesture not in ("hold", "toggle"):
            raise ApiError("the gesture is hold or toggle")
        chord = getattr(self.api.home.hotkeys, "chord", None) if self.api.home.hotkeys else None
        profile = self.api._need_profile()

        def apply() -> None:
            # The same one-line change `ui.Pill._gesture_menu` makes: the hook reads the
            # attribute on every key event, so assigning it is the whole switch.
            if chord is not None:
                chord.gesture = gesture
            profile.gesture = gesture

        def snap():
            prev_gesture = profile.gesture
            prev_chord = getattr(chord, "gesture", None) if chord is not None else None

            def restore():
                profile.gesture = prev_gesture
                if chord is not None:
                    chord.gesture = prev_chord

            return restore

        _commit(self.api, profile, apply, snap)
        return self.api.settings({})

    def set_hotkey(self, body: dict) -> dict:
        action = body.get("action")
        shortcut = _shortcut(body)
        if action not in HOTKEY_LABELS:
            raise ApiError("there is no shortcut by that name")
        if not isinstance(shortcut, str):
            raise ApiError("a shortcut is written like ctrl+alt+space")
        shortcut = shortcut.strip().lower()
        profile = self.api._need_profile()
        if shortcut:
            parse = _hotkey_module("parse")
            if parse is not None:
                binding, why = parse(shortcut)
                if binding is None:
                    raise ApiError(f"{shortcut}: {why}")

        def snap():
            prev = dict(profile.hotkeys)
            return lambda: setattr(profile, "hotkeys", prev)

        _commit(
            self.api, profile,
            lambda: setattr(profile, "hotkeys", _with_hotkey(profile.hotkeys, action, shortcut)),
            snap,
        )
        return self.api.settings({})

    def set_chord(self, body: dict) -> dict:
        keys = body.get("keys", "")
        if not isinstance(keys, str):
            raise ApiError(f"the chord is written like {CHORD_EXAMPLE}")
        keys = keys.strip().lower()
        profile = self.api._need_profile()
        if keys:
            parse_chord = _hotkey_module("parse_chord")
            if parse_chord is not None:
                mods, why = parse_chord(keys)
                if mods is None:
                    raise ApiError(f"{keys}: {why}")
                ask, _why = parse_chord(getattr(profile, "ask_chord", "") or "")
                if ask is not None and ask == mods:
                    raise ApiError(f"{keys}: those are the Ask keys - one press would "
                                   "start both")

        def snap():
            prev = profile.chord
            return lambda: setattr(profile, "chord", prev)

        _commit(self.api, profile, lambda: setattr(profile, "chord", keys), snap)
        return self.api.settings({})

    def set_ask_chord(self, body: dict) -> dict:
        """Ask's keys, as `set_chord` sets the talk keys: judged by `parse_chord`, empty
        for off, applied at the next start. The talk keys' own shape is refused — one
        press would start both holds."""
        keys = body.get("keys", "")
        if not isinstance(keys, str):
            raise ApiError(f"the Ask keys are written like {ASK_CHORD_EXAMPLE}")
        keys = keys.strip().lower()
        profile = self.api._need_profile()
        if keys:
            parse_chord = _hotkey_module("parse_chord")
            if parse_chord is not None:
                mods, why = parse_chord(keys)
                if mods is None:
                    raise ApiError(f"{keys}: {why}")
                talk, _why = parse_chord(getattr(profile, "chord", "") or "")
                if talk is not None and talk == mods:
                    raise ApiError(f"{keys}: those are the talk keys - one press would "
                                   "start both")

        def snap():
            prev = profile.ask_chord
            return lambda: setattr(profile, "ask_chord", prev)

        _commit(self.api, profile, lambda: setattr(profile, "ask_chord", keys), snap)
        return self.api.settings({})

    def set_send(self, body: dict) -> dict:
        word = body.get("word")
        profile = self.api._need_profile()
        # The presets only, as the menu offers: each passed the 0-of-580 corpus gate that
        # "boom" did (`edits.SEND_WORD_PRESETS`), and a word typed into a box cannot be
        # measured before it is live. A word already set by hand is kept, not refused.
        if word not in SEND_WORD_PRESETS and word != profile.send_word:
            raise ApiError("choose one of the listed words - each was tested so it does not "
                           "fire by accident")

        def apply() -> None:
            profile.send_word = word
            profile.send_enter_word = enter_word(word)

        def snap():
            prev_word, prev_enter = profile.send_word, profile.send_enter_word

            def restore():
                profile.send_word = prev_word
                profile.send_enter_word = prev_enter

            return restore

        _commit(self.api, profile, apply, snap)
        return self.api.settings({})

    def set_workspace(self, body: dict) -> dict:
        if "trust" in body:
            path = body.get("trust")
            trusted = body.get("trusted")
            if not isinstance(path, str) or not path.strip() or not isinstance(trusted, bool):
                raise ApiError("specify a folder path and whether to trust it")
            if not os.path.isabs(path.strip()) or "\x00" in path:
                raise ApiError("a trusted workspace must be an absolute folder path")
            if trusted and not Path(path).is_dir():
                raise ApiError(f"{path} is not a folder on {HERE}")
            profile = self.api._need_profile()

            def snap():
                prev = list(profile.trusted_workspaces)
                return lambda: setattr(profile, "trusted_workspaces", prev)

            _commit(self.api, profile, lambda: profile.set_workspace_trusted(path, trusted), snap)
            return self.api.settings({})
        path = body.get("path")
        if path is not None and not isinstance(path, str):
            raise ApiError("a workspace is a folder path")
        if path and not Path(path).is_dir():
            raise ApiError(f"{path} is not a folder on {HERE}")
        self.api._switch_workspace(path or None)
        return self.api.settings({})

    def add_workspace(self, body: dict) -> dict:
        path = body.get("path")
        if path in (None, ""):
            path = _api.pick_folder()
            if not path:
                return self.api.settings({})
        if not isinstance(path, str) or not Path(path).is_dir():
            raise ApiError(f"{path} is not a folder on {HERE}")
        self.api._switch_workspace(path)
        return self.api.settings({})

    def _switch_workspace(self, path: str | None) -> None:
        """Move Ask to `path`, or say that it stayed.

        `Session.set_workspace` answers False both for the folder it is already in, which
        is no refusal at all, and for a switch it refused — the folder has gone, or an
        answer is still in flight — with a note on the pill saying which. Only the second
        is an error here: the page must not report a change that the next question will
        not be grounded in.
        """
        from ...profile import path_key

        s = self.api.session

        def switch() -> bool:
            return bool(s.set_workspace(path)) or \
                path_key(getattr(s, "workspace", None)) == path_key(path)

        if not call_mutating(self.api, switch):
            raise ApiError("the workspace did not change - the note on the pill says why")

    def forget_workspace(self, body: dict) -> dict:
        path = body.get("path")
        profile = self.api._need_profile()
        from ...profile import path_key

        def snap():
            prev = list(profile.workspaces)
            prev_trusted = list(profile.trusted_workspaces)

            def restore():
                profile.workspaces = prev
                profile.trusted_workspaces = prev_trusted

            return restore

        def apply():
            profile.workspaces = [w for w in profile.workspaces if path_key(w) != path_key(path)]
            if isinstance(path, str) and path.strip():
                profile.set_workspace_trusted(path, False)

        _commit(self.api, profile, apply, snap)
        return self.api.settings({})

    def set_read_answers(self, body: dict) -> dict:
        """Whether Ask's answers are read aloud (decisions.md 2026-11-24). Off by
        default; the same switch as the Voice page's mute, remembered in the profile."""
        want = bool(body.get("on"))
        s = self.api.session
        if getattr(s, "speaker", None) is None:
            raise ApiError(f"spoken replies are not available on {HERE}")
        call_mutating(self.api,
                      lambda: s.toggle_speech() if (not bool(s.muted)) != want else None)
        return self.api.settings({})

    def set_dev_vocab(self, body: dict) -> dict:
        """Toggle Flow's contextual developer vocabulary post-processor and save it."""
        profile = self.api._need_profile()
        want = bool(body.get("on"))
        s = self.api.session

        def apply() -> None:
            profile.dev_vocab = want
            asr = getattr(s, "asr", None)
            if hasattr(asr, "dev_vocab"):
                asr.dev_vocab = want

        def snap():
            prev = profile.dev_vocab
            asr = getattr(s, "asr", None)
            had_attr = hasattr(asr, "dev_vocab")
            prev_asr = getattr(asr, "dev_vocab", None) if had_attr else None

            def restore():
                profile.dev_vocab = prev
                if had_attr:
                    asr.dev_vocab = prev_asr

            return restore

        _commit(self.api, profile, apply, snap)
        return self.api.settings({})

    def set_privacy_shield(self, body: dict) -> dict:
        """Toggle the local Privacy Shield and optionally update custom protected apps."""
        profile = self.api._need_profile()
        has_on = "on" in body
        want = bool(body.get("on")) if has_on else bool(getattr(profile, "privacy_shield", True))
        raw_apps = body.get("extra_apps")
        has_apps = isinstance(raw_apps, list)
        apps = [
            str(item).strip()[:80] for item in raw_apps[:50]
            if isinstance(item, str) and str(item).strip()
        ] if has_apps else list(getattr(profile, "privacy_shield_apps", []) or [])

        def apply() -> None:
            profile.privacy_shield = want
            if has_apps:
                profile.privacy_shield_apps = list(apps)

        def snap():
            prev_on = bool(getattr(profile, "privacy_shield", True))
            prev_apps = list(getattr(profile, "privacy_shield_apps", []) or [])

            def restore():
                profile.privacy_shield = prev_on
                profile.privacy_shield_apps = prev_apps

            return restore

        _commit(self.api, profile, apply, snap)
        return self.api.settings({})

    def _voice_id_status(self, profile) -> dict:
        from ... import voice_id

        v = voice_id.VoiceIdVerifier(
            enabled=bool(getattr(profile, "voice_id_enabled", False)) if profile is not None else False,
            threshold=float(getattr(profile, "voice_id_threshold", voice_id.DEFAULT_THRESHOLD)) if profile is not None else voice_id.DEFAULT_THRESHOLD,
        )
        return v.status()

    def set_voice_id(self, body: dict) -> dict:
        """Toggle optional Speaker Voice ID gating, update threshold, or clear voiceprint."""
        from ... import voice_id

        profile = self.api._need_profile()
        if str(body.get("action") or "") == "clear":
            voice_id.clear_voiceprint()
            return self.api.settings({})
        has_on = "on" in body
        want_on = bool(body.get("on")) if has_on else bool(getattr(profile, "voice_id_enabled", False))
        has_th = "threshold" in body and isinstance(body.get("threshold"), (int, float))
        want_th = max(0.45, min(0.85, float(body["threshold"]))) if has_th else float(getattr(profile, "voice_id_threshold", 0.62))

        def apply() -> None:
            profile.voice_id_enabled = want_on
            profile.voice_id_threshold = want_th

        def snap():
            prev_on = bool(getattr(profile, "voice_id_enabled", False))
            prev_th = float(getattr(profile, "voice_id_threshold", 0.62))

            def restore():
                profile.voice_id_enabled = prev_on
                profile.voice_id_threshold = prev_th

            return restore

        _commit(self.api, profile, apply, snap)
        return self.api.settings({})

    def smart_turn_action(self, body: dict) -> dict:
        """Download, remove, or check status of the optional Smart Turn v3.2 ONNX model."""
        action = str(body.get("action") or "status")
        if action == "download":
            return _voicepacks.download_smart_turn_async()
        if action == "remove":
            return _voicepacks.remove_smart_turn()
        if action == "status":
            return _voicepacks.smart_turn_status()
        raise ApiError("Unknown Smart Turn action.")

    def set_warm(self, body: dict) -> dict:
        profile = self.api._need_profile()
        want = bool(body.get("on"))

        def snap():
            prev = profile.warm
            return lambda: setattr(profile, "warm", prev)

        _commit(self.api, profile, lambda: setattr(profile, "warm", want), snap)
        return self.api.settings({})

    def set_check_update(self, body: dict) -> dict:
        """Turn the startup update check on or off, and save it.

        A separate handler from `set_warm` rather than another key on it, because the two
        are not the same kind of setting and the difference is the whole reason this one
        defaults off: `warm` decides whether this machine spends CPU, and `check` decides
        whether it opens a connection to somebody else's. Saving it is the moment the
        promise changes, so it goes through `_call` like any other write rather than
        being applied to the object behind the bridge's back.

        Takes effect on the next launch, and says so in the page text rather than here:
        the thread is started in `__main__` before this page can exist, so nothing this
        handler does can reach the check that already ran or not run.
        """
        profile = self.api._need_profile()
        want = bool(body.get("on"))

        def snap():
            prev = profile.check_update
            return lambda: setattr(profile, "check_update", prev)

        _commit(self.api, profile, lambda: setattr(profile, "check_update", want), snap)
        return self.api.settings({})

    def set_flows(self, body: dict) -> dict:
        """Turn the earlier panel flow on or off, now: the pill on screen is told as
        well as the profile, so the next hold is already the flow that was chosen."""
        profile = self.api._need_profile()
        panel = body.get("panel")
        if not isinstance(panel, bool):
            raise ApiError("say true or false")
        surface = self.api.home.surface
        session = self.api.session

        if sys.platform == "darwin" and getattr(session, "flow_window", None) is not None:
            panel = False

        def apply() -> None:
            profile.panel_flows = panel
            # Only a surface that has the flow is told. The shipped surface has no
            # such attribute and keeps its own.
            if surface is not None and hasattr(type(surface), "panel_flows"):
                surface.panel_flows = panel
                session.refine_says_more = panel
                session.refine_lands = not panel

        def snap():
            prev_panel = profile.panel_flows
            has_surface = surface is not None and hasattr(type(surface), "panel_flows")
            prev_surface = (surface.panel_flows, getattr(session, "refine_says_more", None),
                            getattr(session, "refine_lands", None)) if has_surface else None

            def restore():
                profile.panel_flows = prev_panel
                if has_surface:
                    surface.panel_flows, session.refine_says_more, session.refine_lands = prev_surface

            return restore

        _commit(self.api, profile, apply, snap)
        return self.api.settings({})

    def set_app(self, body: dict) -> dict:
        """One program's two settings: the kind Refine writes there, and an extra
        instruction for it. Each is changed only when the request names it, so the
        page's kind picker cannot wipe an instruction and the reverse.

        An instruction that is absent keeps its old meaning - remove the entry - only
        when no kind is named either, which is the request every caller made before
        kinds existed.
        """
        profile = self.api._need_profile()
        raw = body.get("exe")
        exe = raw.strip().lower() if isinstance(raw, str) else ""
        text = body.get("instruction")
        kind = body.get("kind")
        mac = sys.platform == "darwin"
        if mac and (body.get("app_name") or exe.endswith(".app")):
            from flow.home.mac_apps import executable
            exe = executable(exe)
        if (exe in ("", ".", "..") or len(exe) > 80 or not exe.isprintable()
                or "/" in exe or "\\" in exe or (not mac and not exe.endswith(".exe"))):
            raise ApiError("Enter an app name, like Mail or Google Chrome." if mac else
                           "name the program as its file is called, like code.exe")
        if text is not None and (not isinstance(text, str) or len(text) > 400):
            raise ApiError("keep the instruction to a sentence or two")
        if kind == kinds.SITE and not kinds.is_browser(exe):
            raise ApiError("Match site is only for browsers.")
        if (kind is not None and kind not in ("", kinds.AUTO, kinds.SITE) and not kinds.valid(kind)
                and not (mac and kind in tuple(kinds.LOCAL_STYLES))):
            raise ApiError("that is not one of your styles")

        def apply() -> None:
            if text is not None or kind is None:
                table = dict(profile.apps)
                if text and text.strip():
                    table[exe] = text.strip()
                else:
                    table.pop(exe, None)
                profile.apps = table
            if kind is not None:
                if mac:
                    dictate_apps = dict(profile.dictate_apps)
                    if kind in ("", kinds.AUTO):
                        dictate_apps.pop(exe, None)
                    else:
                        dictate_apps[exe] = kind
                    profile.dictate_apps = dictate_apps
                    return
                chosen = dict(getattr(profile, "kinds", {}) or {})
                if kinds.valid(kind) or kind == kinds.SITE:
                    chosen[exe] = kind
                else:
                    # "" and "auto" both mean: let Flow work it out from the window.
                    chosen.pop(exe, None)
                profile.kinds = chosen

        def snap():
            prev_apps = dict(profile.apps)
            prev_dictate = dict(profile.dictate_apps)
            prev_kinds = dict(getattr(profile, "kinds", {}) or {})

            def restore():
                profile.apps = prev_apps
                profile.dictate_apps = prev_dictate
                profile.kinds = prev_kinds

            return restore

        _commit(self.api, profile, apply, snap)
        return self.api.settings({})

    def _styles_changed(self) -> None:
        """A style was added, renamed or deleted: every caller of `kinds` sees it now."""
        kinds.register(getattr(self.api.profile, "styles", None))

    def set_style(self, body: dict) -> dict:
        """Change one style (decisions.md 2026-11-24): its instructions, a built-in back
        to the original, one of yours renamed, or one of yours deleted.

        A deleted style that was selected, or chosen for a program, falls back to Prompt
        there, as `kinds.resolve` would read it anyway - said by the page, not guessed.
        """
        profile = self.api._need_profile()
        key = body.get("key")
        text, name = body.get("instructions"), body.get("name")
        if key not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if text is not None and (not isinstance(text, str) or not text.strip()
                                 or len(text) > STYLE_MAX):
            raise ApiError(f"a style needs instructions, at most {STYLE_MAX} characters")
        builtin = key in kinds.ORDER
        if name is not None:
            if builtin:
                raise ApiError("a built-in style keeps its name")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > kinds.NAME_MAX:
                raise ApiError(f"give it a name of at most {kinds.NAME_MAX} characters")
        if body.get("delete") and builtin:
            raise ApiError("a built-in style cannot be deleted - put it back to the original")

        def apply() -> None:
            if body.get("delete"):
                profile.styles = [e for e in profile.styles if e["key"] != key]
                profile.kinds = {exe: k for exe, k in profile.kinds.items() if k != key}
                profile.style_used.pop(key, None)
                profile.dictate_apps = {app: k for app, k in profile.dictate_apps.items() if k != key}
                if profile.dictate_default == key:
                    profile.dictate_default = "clean"
                if profile.refine_kind == key:
                    profile.refine_kind = kinds.PROMPT
                return
            if builtin:
                edits = dict(profile.style_edits)
                if body.get("reset"):
                    edits.pop(key, None)
                elif text is not None:
                    edits[key] = text.strip()
                profile.style_edits = edits
                return
            for entry in profile.styles:
                if entry["key"] == key:
                    if text is not None:
                        entry["instructions"] = text.strip()
                    if name is not None:
                        entry["name"] = " ".join(name.split())

        def snap():
            prev = (
                [dict(e) for e in profile.styles],
                dict(profile.kinds),
                dict(profile.style_used),
                dict(profile.dictate_apps),
                profile.dictate_default,
                profile.refine_kind,
                dict(profile.style_edits),
            )

            def restore():
                (profile.styles, profile.kinds, profile.style_used,
                 profile.dictate_apps, profile.dictate_default,
                 profile.refine_kind, profile.style_edits) = prev

            return restore

        _commit(self.api, profile, apply, snap)
        self.api._styles_changed()
        return self.api.settings({})

    def new_style(self, body: dict) -> dict:
        """A style of your own: a name you can pick it by, and instructions."""
        profile = self.api._need_profile()
        name, text = body.get("name"), body.get("instructions")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > kinds.NAME_MAX:
            raise ApiError(f"give it a name of at most {kinds.NAME_MAX} characters")
        if not isinstance(text, str) or not text.strip() or len(text) > STYLE_MAX:
            raise ApiError(f"a style needs instructions, at most {STYLE_MAX} characters")
        if len(profile.styles) >= STYLES_MAX:
            raise ApiError(f"that is {STYLES_MAX} styles already - delete one first")
        clean = " ".join(name.split())
        if any(e["name"].lower() == clean.lower() for e in profile.styles) or any(
                kinds.KINDS[k].label.lower() == clean.lower() for k in kinds.ORDER):
            raise ApiError("there is a style with that name already")
        base = key = kinds.custom_key(clean)
        n = 2
        while key in profile.style_keys():
            key = f"{base}-{n}"
            n += 1

        def apply() -> None:
            profile.styles = [*profile.styles,
                              {"key": key, "name": clean, "instructions": text.strip()}]

        def snap():
            prev = [dict(e) for e in profile.styles]
            return lambda: setattr(profile, "styles", prev)

        _commit(self.api, profile, apply, snap)
        self.api._styles_changed()
        return self.api.settings({})

    def set_answer_style(self, body):
        return self._change_choice(body, answer_styles)

    def new_answer_style(self, body):
        return self._change_choice(body, answer_styles, create=True)

    def set_perspective(self, body):
        return self._change_choice(body, perspectives)

    def new_perspective(self, body):
        return self._change_choice(body, perspectives, create=True)

    def _change_choice(self, body, catalog, *, create=False):
        """Only the route chooses the catalog. Keys are local to that catalog."""
        profile = self.api._need_profile()
        field, title = catalog.FIELD, catalog.TITLE
        own = getattr(profile, field + "s")
        keys = getattr(profile, field + "_keys")()
        label = getattr(profile, field + "_label")
        edits = getattr(profile, field + "_edits")
        key = body.get("key")
        name, text = body.get("name"), body.get("instructions")
        if create:
            if len(own) >= STYLES_MAX:
                raise ApiError(f"Delete one of your {title}s first.")
        elif key not in keys:
            raise ApiError(f"That is not one of your {title}s.")
        elif key == catalog.NONE and (text is not None or name is not None
                                     or body.get("reset") or body.get("delete")):
            raise ApiError(f"{label(key)} cannot be changed.")
        elif key in catalog.BUILT_IN and (name is not None or body.get("delete")):
            raise ApiError(f"A built-in {title} cannot be renamed or deleted.")
        if create or text is not None:
            if not isinstance(text, str) or not text.strip() or len(text) > ask_choices.TEXT_MAX:
                raise ApiError(f"Enter instructions up to {ask_choices.TEXT_MAX} characters.")
            text = text.strip()
        if create or name is not None:
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > ask_choices.NAME_MAX:
                raise ApiError(f"Enter a name up to {ask_choices.NAME_MAX} characters.")
            name = " ".join(name.split())
            if any(label(k).casefold() == name.casefold() for k in keys if create or k != key):
                raise ApiError(f"One of your {title}s already has that name.")
        if create:
            base = key = ask_choices.custom_key(name)
            n = 2
            while key in keys:
                key = f"{base}-{n}"
                n += 1

        def apply():
            if create:
                own.append({"key": key, "name": name, "instructions": text})
                return
            if body.get("delete"):
                own[:] = [e for e in own if e["key"] != key]
                getattr(profile, field + "_used").pop(key, None)
                if getattr(profile, field) == key:
                    setattr(profile, field, catalog.NONE)
                return
            if body.get("select"):
                setattr(profile, field, key)
            if key in catalog.BUILT_IN:
                if body.get("reset"):
                    edits.pop(key, None)
                elif text is not None:
                    edits[key] = text
            else:
                entry = next(e for e in own if e["key"] == key)
                if name is not None:
                    entry["name"] = name
                if text is not None:
                    entry["instructions"] = text

        def snap():
            prev_own = [dict(e) for e in own]
            prev_used = dict(getattr(profile, field + "_used"))
            prev_sel = getattr(profile, field)
            prev_edits = dict(edits)

            def restore():
                own[:] = prev_own
                used = getattr(profile, field + "_used")
                used.clear()
                used.update(prev_used)
                setattr(profile, field, prev_sel)
                edits.clear()
                edits.update(prev_edits)

            return restore

        _commit(self.api, profile, apply, snap)
        return self.api.settings({})

    def set_writing(self, body: dict) -> dict:
        """What Refine writes when no program's own entry decides it, and the name an
        email is signed with."""
        profile = self.api._need_profile()
        from flow.profile import REFINE_FALLBACKS
        fallback = body.get("fallback")
        if "fallback" in body and fallback not in REFINE_FALLBACKS:
            raise ApiError("Choose where Refine should put the result.")
        default, name = body.get("default"), body.get("name")
        refine_kind = body.get("refine_kind")
        mac = sys.platform == "darwin"
        if default is not None and default not in profile.style_keys() and not (
                mac and default in tuple(kinds.LOCAL_STYLES)):
            raise ApiError("that is not one of your styles")
        if refine_kind is not None and refine_kind not in profile.style_keys():
            raise ApiError("that is not one of your styles")
        if name is not None and (not isinstance(name, str) or len(name.strip()) > NAME_MAX):
            raise ApiError(f"keep the name under {NAME_MAX} characters")

        def apply() -> None:
            if default is not None:
                if mac:
                    profile.dictate_default = default
                    if default in profile.style_keys():
                        profile.refine_kind = default
                else:
                    profile.refine_kind = default
            if refine_kind is not None:
                profile.refine_kind = refine_kind
            if fallback is not None:
                profile.refine_fallback = fallback
            if name is not None:
                profile.name = " ".join(name.split())

        def snap():
            prev = (profile.dictate_default, profile.refine_kind,
                    profile.refine_fallback, profile.name)

            def restore():
                (profile.dictate_default, profile.refine_kind,
                 profile.refine_fallback, profile.name) = prev

            return restore

        _commit(self.api, profile, apply, snap)
        return self.api.settings({})

    def update(self, body: dict) -> dict:
        if body.get("download") is True:
            ready = getattr(self.api.home, "update_ready", None) or _update_ready()
            if not ready:
                raise ApiError("check for an update before choosing Download", 409)
            from flow.version import where_to_update

            destination = where_to_update()
            if not destination.startswith(("https://", "http://")):
                return {"line": destination, "ran": True}
            import webbrowser

            if not webbrowser.open(destination):
                raise ApiError(f"could not open the download page: {destination}", 409)
            return {"line": f"Opened the Flow {ready} download page. Download and install it to update.",
                    "ran": True}
        line, ran = check_update()
        return {"line": line, "ran": ran}
