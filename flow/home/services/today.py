"""Today service behind Home's public API router."""

from .. import api as _api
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
            engine = getattr(asr, "engine", "whisper")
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
        setup = [
            {"id": "mic", "title": "Microphone",
             "done": proved("mic") or older_profile and bool(live["mic"]),
             "detail": live["mic"] or "no microphone found", "page": "settings"},
            {"id": "model", "title": "Speech model", "done": live["loaded"],
             "detail": (_loaded_detail(live) if live["loaded"]
                        else "loading" if live["loading"] else "not loaded yet"),
             "page": "models"},
            {"id": "agent", "title": "Ask and Refine", "done": bool(live["cli"]),
             "detail": (f"{live['cli']} found on {HERE}" if live["cli"]
                        else "install claude or codex to ask questions and refine prompts"),
             "page": "models"},
            {"id": "workspace", "title": "A workspace for Ask", "done": bool(live["workspace"]),
             "detail": live["workspace"] or "the project folder answers are about",
             "page": "settings"},
            {"id": "voice", "title": "Tune Flow to your voice", "done": calibrated,
             "detail": f"tuned {tuned}" if tuned else "60 seconds of reading aloud",
             "page": "voice"},
            {"id": "words", "title": "Fix the names Flow mishears",
             "done": live["corrections"] > 0,
             "detail": (f"{live['corrections']} correction"
                        + ("" if live["corrections"] == 1 else "s") if live["corrections"]
                        else 'say "change X to Y", or add a correction on Dictate'),
             "page": "dictate"},
            {"id": "permissions", "title": "Permissions",
             "done": proved("permissions") or older_profile,
             "detail": "checked during the first run", "page": "settings"},
            {"id": "languages", "title": "Languages you speak",
             "done": proved("languages") or older_profile and bool(getattr(profile, "languages", ())),
             "detail": "your answer is saved, but does not narrow detection yet",
             "page": "settings"},
            {"id": "history", "title": "History",
             "done": proved("history") or older_profile and getattr(profile, "history", None) is not None,
             "detail": "your keeping choice from the first run", "page": "history"},
        ]
        # Both paths passed, never defaulted: the files this session actually uses, which
        # under a test or the demo are not the ones in the user's home folder.
        reading = stats.read(trace=self.api.home.trace_path, profile=profile.path) \
            if profile is not None else stats.Reading()
        today, life = reading.today, reading.life
        saved = max(0, round(today.words / stats.TYPING_WPM - today.ms / 60000))
        now = time.time()
        h = self.api._history()
        if h.choice == KEEP:
            recent = [_entry_view(e, now) for e in h.entries(HISTORY_FILTERS["all"])
                      if e["at"] >= _midnight(now)][:7]
            for row in recent:
                row["side"] = "ask" if row["kind"] == ASKED else "dictate"
        else:
            recent = []
            for index, item in enumerate(live["recent"]):
                side = "ask" if item["kind"] in (RECENT_ASKED, RECENT_ANSWERED) else "dictate"
                recent.append({"id": f"memory-{index}", "side": side,
                               "kind": item["kind"], "text": item["text"],
                               "outcome": "asked" if side == "ask" else "dictated",
                               "recover": False})
        snapshot = build_snapshot(s, self.api.home.surface)
        return {
            "date": time.strftime("%A %d %B").replace(" 0", " "),
            "stats": {
                "today_words": today.words,
                "today_minutes": round(today.ms / 60000, 1),
                "saved_minutes": saved,
                "typing_wpm": stats.TYPING_WPM,
                "since": (time.strftime("%H:%M", time.localtime(today.since))
                          if today.since else None),
                "all_words": life.words if life.counted else None,
            },
            "read_aloud": live["read_aloud"],
            "setup": setup,
            "first_run": first_run,
            "recent": recent,
            "mode": live["mode"],
            "workspace": live["workspace"],
            "cli": live["cli"],
            "shortcuts": self.api._shortcut_names(),
            "history": self.api._history_state(),
            "receipt": self.api._receipt_summary(),
            "running": snapshot["health"] != "stopped",
            "health": snapshot["health"],
            "accuracy": accuracy_summary(self.api.home),
            "day_one": not recent,
            "model": snapshot["model"],
            "agent_available": bool(live["cli"]),
            "tips": ([] if not recent else [{
                "id": "fix-word", "title": "Fix a word by saying it",
                "text": "Hold the keys and say “change cube control to kubectl”.",
            }]),
        }

    def _receipt_items(self) -> list[dict]:
        now = time.time()
        midnight = _midnight(now)
        h = self.api._history()
        entries = h.entries((REFINED, ASKED)) if h.choice == KEEP else \
            list(getattr(self.api.session, "egress", []))
        items = []
        for e in entries:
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

    def _receipt_summary(self) -> dict:
        items = self.api._receipt_items()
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


globals().update({name: value for name, value in vars(_api).items()
                  if name not in {"Api", "_page_services"}})
SERVICES.register(TodayService)
