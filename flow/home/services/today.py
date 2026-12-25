"""Today service behind Home's public API router."""

from __future__ import annotations

import sys
import time

from ... import stats
from ...history import ASKED, KEEP, REFINED, answers_by_question
from ...session import DICTATE, RECENT_ANSWERED, RECENT_ASKED
from ...snapshot import build_snapshot
from ..api import (
    AGENT_NAMES,
    ENGINE_NAMES,
    HERE,
    HISTORY_FILTERS,
    MODE_KEYS,
    _day,
    _entry_view,
    _loaded_detail,
    _midnight,
)
from ..voice import accuracy_measurements, accuracy_summary
from . import SERVICES


class TodayService:
    METHODS = ('home_receipt', 'home_page', '_receipt_items', '_receipt_summary', '_history_state', '_shortcut_names')

    def __init__(self, api) -> None:
        self.api = api

    def home_receipt(self, _body: dict) -> dict:
        return {**self.api._receipt_summary(), "items": self.api._receipt_items()}

    def home_page(self, _body: dict) -> dict:
        s = self.api.session
        profile = self.api.profile

        def read() -> dict:
            asr = getattr(s, "asr", None)
            lexicon = getattr(asr, "lexicon", None)
            try:
                terms = len(lexicon.terms()) if lexicon is not None else 0
                corrections = len(lexicon.pairs()) if lexicon is not None else 0
            except Exception:
                terms = corrections = 0
            names = getattr(asr, "names", None)
            engine = getattr(asr, "engine", "parakeet")
            return {
                "read_aloud": "unavailable" if getattr(s, "speaker", None) is None else
                              "off" if getattr(s, "muted", True) else "on",
                "recent": [{"kind": role, "text": text}
                           for role, text in list(getattr(s, "recent", []))[:8]],
                "workspace": getattr(s, "workspace", None),
                "cli": getattr(s, "provider", "") or "",
                "mic": getattr(getattr(s, "mic", None), "device_name", "") or "",
                "loaded": bool(getattr(asr, "loaded", False)),
                "loading": bool(getattr(asr, "loading", False)),
                "downloaded_bytes": getattr(asr, "downloaded_bytes", None),
                "total_bytes": getattr(asr, "total_bytes", None),
                # The Speech model row's name, which reads ", on the CPU" after it: an
                # engine with no tier names (Parakeet, Apple's) is named as itself.api.
                "final": names[1] if isinstance(names, tuple)
                else ENGINE_NAMES.get(engine, ""),
                "backend": getattr(asr, "device", "") if engine == "parakeet" else "",
                "engine": engine,
                "device": getattr(asr, "device", "") if asr is not None else "",
                "terms": terms,
                "corrections": corrections,
                "mode": MODE_KEYS.get(getattr(s, "mode", DICTATE), "dictate"),
            }

        live = self.api._call(read)
        calibrated = bool(profile is not None and profile.calibrated)
        first_run = self.api.home.firstrun.public() if self.api.home.firstrun is not None else {
            "steps": [], "current": "done", "records": [], "last": None}
        latest = {row["step"]: row for row in first_run["records"]}
        older_profile = not latest and bool(profile is not None and profile.welcomed)

        def proved(step: str) -> bool:
            return latest.get(step, {}).get("outcome") == "passed"

        tuned = ""
        if calibrated and profile.calibrated_at:
            tuned = time.strftime("%d %b", time.localtime(profile.calibrated_at))
        permissions_done = proved("permissions") or older_profile
        permissions = "Microphone access for desktop apps"
        if sys.platform == "darwin":
            permissions = "Microphone, Input Monitoring and Accessibility"
            if permissions_done:
                permissions += " are on"
        history_done = proved("history") or older_profile and getattr(profile, "history", None) is not None
        agent_name = AGENT_NAMES.get(live["cli"], live["cli"]) if live["cli"] else "Ask and writing styles"
        downloading = (live["downloaded_bytes"] is not None and live["total_bytes"])
        download_detail = (f"Downloading, {round(live['downloaded_bytes'] / 1e6)} of "
                           f"{round(live['total_bytes'] / 1e6)} MB") if downloading else "Downloading"
        setup = [
            {"id": "mic", "title": "Microphone",
             "done": proved("mic") or older_profile and bool(live["mic"]),
             "detail": live["mic"] or "no microphone found", "page": "settings"},
            {"id": "permissions", "title": "Permissions", "done": permissions_done,
             "detail": permissions, "page": "settings"},
            {"id": "agent", "title": agent_name, "done": bool(live["cli"]),
             "detail": (f"Found on {HERE}, for rewriting and questions" if live["cli"]
                        else "install claude or codex to ask questions and refine prompts"),
             "page": "settings"},
            {"id": "model", "title": "Speech model", "done": live["loaded"],
             "detail": (_loaded_detail(live) if live["loaded"]
                        else download_detail if live["loading"] else "not loaded yet"),
             "page": "models"},
            {"id": "workspace", "title": "A folder for Ask", "done": bool(live["workspace"]),
             "detail": live["workspace"] or "The project your questions are about",
             "page": "settings", "action": "Choose folder"},
            {"id": "history", "title": "History", "done": history_done,
             "detail": ("On, on this device only" if history_done and getattr(profile, "history", None) == KEEP
                        else "Off. Keeping it lets you find and paste things again."),
             "page": "history", "action": "Keep 30 days"},
        ]
        # Both paths passed, never defaulted: the files this session actually uses, which
        # under a test or the demo are not the ones in the user's home folder.
        reading = stats.read(trace=self.api.home.trace_path, profile=profile.path) \
            if profile is not None else stats.Reading()
        today, life = reading.today, reading.life
        saved = max(0, round(today.words / stats.TYPING_WPM - today.ms / 60000))
        all_saved = (
            max(0, round(life.words / stats.TYPING_WPM - life.ms / 60000))
            if life.counted
            else None
        )
        now = time.time()
        h = self.api._history()
        earlier = {}
        history_snapshot = None
        if h.choice == KEEP:
            playable = h.playable_ids()
            midnight = _midnight(now)
            today_entries = []
            # Home previews three previous active days. History keeps the full list.
            history_snapshot = h.entries()
            answers = answers_by_question(history_snapshot)
            for entry in history_snapshot:
                if entry["kind"] not in HISTORY_FILTERS["all"]:
                    continue
                if entry["at"] >= midnight:
                    today_entries.append(entry)
                    continue
                day = _day(entry["at"], now)
                if day not in earlier and len(earlier) == 3:
                    break
                group = earlier.setdefault(day, {"day": day, "entries": [], "count": 0})
                group["count"] += 1
                if len(group["entries"]) < 5:
                    group["entries"].append({**_entry_view(entry, now), "playable": entry["id"] in playable})
            views = [_entry_view(e, now) for e in today_entries]
            for row in views:
                row["playable"] = row["id"] in playable
                row["side"] = "ask" if row["kind"] == ASKED else "dictate"
                if row["kind"] == ASKED:
                    row["answer"] = answers.get(row["id"], "")
                    row["workspace"] = str(row.get("ws", "")).replace("\\", "/").rstrip("/").split("/")[-1]
                    row["agent"] = AGENT_NAMES.get(row.get("cli"), row.get("cli", ""))
            recent = views[:7]
            today_count = len(views)
            apps = len({row["app"] for row in views if row.get("app") and row["kind"] != ASKED})
        else:
            recent = []
            for index, item in enumerate(live["recent"]):
                side = "ask" if item["kind"] in (RECENT_ASKED, RECENT_ANSWERED) else "dictate"
                recent.append({"id": f"memory-{index}", "side": side,
                               "kind": item["kind"], "text": item["text"],
                               "outcome": "asked" if side == "ask" else "dictated",
                               "recover": False, "playable": False})
            today_count = len(recent)
            apps = 0
        snapshot = build_snapshot(s, self.api.home.surface)
        accuracy = accuracy_summary(self.api.home)
        series = accuracy_measurements(self.api.home)
        accuracy["series"] = series
        accuracy["previous_at"] = series[-2]["at"] if len(series) > 1 else None
        return {
            "display_name": getattr(profile, "display_name", ""),
            "date": time.strftime("%A %d %B").replace(" 0", " "),
            "stats": {
                "today_words": today.words,
                "today_count": today_count,
                "apps": apps,
                "today_minutes": round(today.ms / 60000, 1),
                "saved_minutes": saved,
                "all_saved_minutes": all_saved,
                "typing_wpm": stats.TYPING_WPM,
                "since": (time.strftime("%H:%M", time.localtime(today.since))
                          if today.since else None),
                "all_words": life.words if life.counted else None,
            },
            "read_aloud": live["read_aloud"],
            "setup": setup,
            "first_run": first_run,
            "recent": recent,
            "playback_enabled": h.playback_epoch is not None,
            "earlier": list(earlier.values()),
            "mode": live["mode"],
            "workspace": live["workspace"],
            "cli": live["cli"],
            "shortcuts": self.api._shortcut_names(),
            "history": self.api._history_state(),
            "receipt": self.api._receipt_summary(history_snapshot),
            "running": snapshot["health"] != "stopped",
            "health": snapshot["health"],
            "failures": snapshot["failures"],
            "status": snapshot,
            "accuracy": accuracy,
            "day_one": not older_profile and first_run["current"] != "done",
            "model": {**snapshot["model"], "downloaded_bytes": live["downloaded_bytes"],
                      "total_bytes": live["total_bytes"]},
            "agent_available": bool(live["cli"]),
            "tips": ([] if not recent else [{
                "id": "fix-word", "title": "Fix a word by saying it",
                "text": "Hold the keys and say “change cube control to kubectl”.",
            }]),
        }

    def _receipt_items(self, entries=None) -> list[dict]:
        now = time.time()
        midnight = _midnight(now)
        if entries is None:
            h = self.api._history()
            source = h.entries((REFINED, ASKED)) if h.choice == KEEP else \
                list(getattr(self.api.session, "egress", []))
        else:
            source = [e for e in entries if e["kind"] in (REFINED, ASKED)]
        items = []
        for e in source:
            agent = e.get("cli", "")
            if e["at"] < midnight or not agent:
                continue
            if e["kind"] == ASKED:
                text = e["text"]
                kind = "audio" if e.get("via") == "live" else "question"
            else:
                text = e.get("corrected") or e.get("heard") or e["text"]
                kind = "refine"
            items.append({"id": e["id"], "at": e["at"],
                          "agent": "OpenAI" if kind == "audio" else AGENT_NAMES.get(agent, agent),
                          "kind": kind, "text": text})
        return items

    def _receipt_summary(self, entries=None) -> dict:
        items = self.api._receipt_items(entries) if entries is not None else self.api._receipt_items()
        audio = sum(item["kind"] == "audio" for item in items)
        texts = len(items) - audio
        agents: dict[str, int] = {}
        for item in items:
            if item["kind"] != "audio":
                agents[item["agent"]] = agents.get(item["agent"], 0) + 1
        audio_line = (f"Your audio never left {HERE}." if not audio else
                      f"{audio} audio question{'' if audio == 1 else 's'} went to OpenAI.")
        text_line = (f"{texts} text{'' if texts == 1 else 's'} went to "
                     + ", ".join(agents) + ".") if texts else "No texts left " + HERE + "."
        return {"texts": texts, "audio": audio,
                "agents": [{"name": name, "texts": count} for name, count in agents.items()],
                "sentence": audio_line + " " + text_line}

    def _history_state(self) -> dict:
        """What the other pages say about History: whether it keeps, and for how long."""
        h = self.api._history()
        return {"choice": h.choice, "keeping": h.keeping, "days": h.days,
                "paused": h.paused}

    def _shortcut_names(self) -> dict:
        """The keys the Home page names for each side, as they registered here."""
        hotkeys = self.api.home.hotkeys
        chord = getattr(hotkeys, "chord", None) if hotkeys is not None else None
        ask = getattr(hotkeys, "ask_chord", None) if hotkeys is not None else None
        return {
            "dictate": chord.describe() if chord is not None else "",
            "gesture": getattr(chord, "gesture", "") if chord is not None else "",
            # Ask's own hold (decisions.md 2026-09-23, "Ask's own hold"), as it
            # installed this launch — "" when it is off or its hook was refused.
            "ask": ask.describe() if ask is not None else "",
            **{action: key for action, key in (getattr(hotkeys, "chosen", {}) or {}).items()
               if action in ("refine_once", "ask_once")},
            # Whether a Type paste can be corrected by voice this launch: that
            # watches the keyboard through a chord's hook, so with no chord it
            # cannot (decisions.md 2026-09-23, "Correcting a Type paste").
            "corrects": getattr(hotkeys, "hook", None) is not None
            if hotkeys is not None else False,
            "toggle": (getattr(hotkeys, "chosen", {}) or {}).get("toggle", "")
            if hotkeys is not None else "",
            "mode": (getattr(hotkeys, "chosen", {}) or {}).get("mode", "")
            if hotkeys is not None else "",
            "paste_last": (getattr(hotkeys, "chosen", {}) or {}).get("paste_last", "")
            if hotkeys is not None else "",
            "rewrite": (getattr(hotkeys, "chosen", {}) or {}).get("rewrite", "")
            if hotkeys is not None else "",
        }


SERVICES.register(TodayService)
