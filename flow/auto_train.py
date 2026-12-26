"""Local 7-day auto-training from persisted recordings and History entries.

Everything here runs 100% locally with zero network access and zero extra
runtime dependencies. It performs two practical, reversible adaptations:

1. **Acoustic room & voice calibration** from the last 7 days of persisted
   16 kHz mono WAV recordings, reusing `calibrate._split` and `calibrate.apply`
   to keep `floor_db`, `speech_db`, and `SpeechGate` margins tuned to this room
   and microphone.
2. **Correction & vocabulary mining** from the last 7 days of History entries,
   recording recurring user fixes via `profile.learn_pair(...)` (so Dictionary
   offers one-click corrections) and surfacing words that repeatedly decode with
   low ASR confidence.

This does not fine-tune neural ASR model weights on-device.
"""

from __future__ import annotations

import difflib
import math
import re
import threading
import time
import wave
from collections import Counter
from pathlib import Path

import numpy as np

from . import SAMPLE_RATE, audio, calibrate, clean, history, lexicon

CADENCE_DAYS = history.AUDIO_RETENTION_DAYS
CADENCE_SECONDS = CADENCE_DAYS * 86400.0
MAX_CLIPS = 120
MAX_BLOCKS = 4000
LOW_CONF_MIN_COUNT = 3
FIRST_RUN_MIN_CLIPS = 10
START_DELAY_SEC = 20.0
RECHECK_SEC = 6 * 3600.0
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'’-]{2,39}")
_EDGE = ".,!?;:\"'()[]{}"

_SCHED_LOCK = threading.Lock()
_SCHED_THREAD: threading.Thread | None = None


def _read_levels(path: Path, remaining_blocks: int) -> list[float]:
    if remaining_blocks <= 0 or path.is_symlink() or not path.is_file():
        return []
    try:
        with wave.open(str(path), "rb") as wav:
            if (wav.getnchannels() != 1
                    or wav.getsampwidth() != 2
                    or wav.getframerate() != SAMPLE_RATE):
                return []
            max_frames = remaining_blocks * audio.BLOCK
            raw = wav.readframes(min(wav.getnframes(), max_frames))
    except (OSError, wave.Error, EOFError):
        return []
    if not raw:
        return []
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    levels: list[float] = []
    block = audio.BLOCK
    for start in range(0, len(samples) - block + 1, block):
        chunk = samples[start : start + block]
        if not chunk.any():
            continue
        level = audio.rms_db(chunk)
        if math.isfinite(level):
            levels.append(float(level))
            if len(levels) >= remaining_blocks:
                break
    return levels


def analyze_clips(clips: list[tuple[dict, Path]]) -> tuple[float, float, float, float, int]:
    """Compute (floor_db, speech_db, speech_sec, quiet_sec, used_clips)."""
    levels: list[float] = []
    used = 0
    for _entry, path in clips[:MAX_CLIPS]:
        remaining = MAX_BLOCKS - len(levels)
        if remaining <= 0:
            break
        chunk_levels = _read_levels(path, remaining)
        if chunk_levels:
            levels.extend(chunk_levels)
            used += 1
    if len(levels) < 4:
        return -55.0, -55.0, 0.0, 0.0, used
    floor_db, speech_db, mid = calibrate._split(levels)
    floor_db = max(audio.FLOOR_MIN_DB, min(audio.FLOOR_MAX_DB, floor_db))
    per_block = audio.BLOCK / SAMPLE_RATE
    speech_sec = sum(1 for lv in levels if lv >= mid) * per_block
    quiet_sec = sum(1 for lv in levels if lv < mid) * per_block
    return floor_db, speech_db, speech_sec, quiet_sec, used


def _known_words(lexicon_path: Path | None, dismissed: set[str]) -> set[str]:
    known: set[str] = set()
    if lexicon_path is not None:
        try:
            text = Path(lexicon_path).read_text(encoding="utf-8", errors="replace")
            terms, pairs = lexicon.entries(text)
            for term in terms:
                known.add(term.casefold())
            for wrong, right in pairs:
                known.add(wrong.casefold())
                known.add(right.casefold())
        except OSError:
            pass
    for item in dismissed:
        wrong, _, right = item.partition(" -> ")
        if wrong:
            known.add(wrong.casefold())
        if right:
            known.add(right.casefold())
    return known


def _extract_fix_pairs(heard: str, landed: str) -> list[tuple[str, str]]:
    h_tokens = heard.split()
    l_tokens = landed.split()
    if not h_tokens or not l_tokens or abs(len(h_tokens) - len(l_tokens)) > 8:
        return []
    matcher = difflib.SequenceMatcher(
        a=[t.strip(_EDGE).casefold() for t in h_tokens],
        b=[t.strip(_EDGE).casefold() for t in l_tokens],
        autojunk=False,
    )
    pairs: list[tuple[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "replace":
            continue
        if not (1 <= i2 - i1 <= 2 and 1 <= j2 - j1 <= 2):
            continue
        wrong = " ".join(h_tokens[i1:i2]).strip(_EDGE)
        right = " ".join(l_tokens[j1:j2]).strip(_EDGE)
        if not wrong or not right or wrong == right:
            continue
        if wrong.lower() == right.lower() and right == right.lower():
            continue
        if len(right) > 40 or len(right.split()) > 4:
            continue
        pairs.append((wrong, right))
    return pairs


def mine_history(
    entries: list[dict],
    *,
    lexicon_path: Path | None = None,
    dismissed: set[str] | None = None,
    mined_until: float = 0.0,
) -> tuple[float | None, list[tuple[str, str]], list[str], float]:
    """Return (median_confidence, fix_pairs, low_conf_words, newest_mined_at)."""
    token_scores: list[float] = []
    word_scores: list[float] = []
    low_counts: Counter[str] = Counter()
    known = _known_words(lexicon_path, dismissed or set())
    pairs: list[tuple[str, str]] = []
    newest_at = float(mined_until)

    for entry in entries:
        at = float(entry.get("at") or 0.0)
        for item in entry.get("word_scores") or ():
            score = item.get("score")
            scale = item.get("scale")
            word = str(item.get("word") or "").strip(_EDGE)
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
                continue
            if scale == "token":
                token_scores.append(float(score))
                unsure = score < clean.TOKEN_LOGPROB_MIN
            elif scale == "word":
                word_scores.append(float(score))
                unsure = score < clean.WORD_CONF_MIN
            else:
                continue
            if unsure and _WORD_RE.fullmatch(word) and word.casefold() not in known:
                low_counts[word] += 1

        if at > mined_until and entry.get("kind") == history.DICTATED and entry.get("fixed") is True:
            heard = str(entry.get("heard") or "").strip()
            landed = str(entry.get("text") or "").strip()
            if heard and landed and heard != landed:
                pairs.extend(_extract_fix_pairs(heard, landed))
            if at > newest_at:
                newest_at = at

    chosen_scores = token_scores if token_scores else word_scores
    confidence: float | None = None
    if chosen_scores:
        ordered = sorted(chosen_scores)
        confidence = round(ordered[len(ordered) // 2], 3)

    low_words = [
        word for word, count in low_counts.most_common()
        if count >= LOW_CONF_MIN_COUNT
    ][:8]
    return confidence, pairs, low_words, newest_at


def _summary(clips: int, speech_sec: float, cal_updated: bool, pairs_learned: int, low_words: list[str]) -> str:
    if clips == 0 and pairs_learned == 0 and not low_words:
        return "No recent recordings yet — dictate with History and Playback on."
    parts: list[str] = []
    if cal_updated:
        parts.append(f"Updated room & voice tuning from {clips} recording{'s' if clips != 1 else ''}")
    elif clips > 0:
        parts.append(
            f"Checked {clips} recording{'s' if clips != 1 else ''} ({speech_sec:.1f}s speech)"
            " — speak a bit more to tune room thresholds"
        )
    if pairs_learned > 0:
        parts.append(f"learned {pairs_learned} word fix{'es' if pairs_learned != 1 else ''}")
    if low_words:
        parts.append(f"flagged {len(low_words)} tricky word{'s' if len(low_words) != 1 else ''}")
    return ", ".join(parts) + "."


def analyze(
    hist,
    profile,
    *,
    lexicon_path: Path | None = None,
    now: float | None = None,
) -> dict:
    """Compute acoustic and history mining metrics off the session thread."""
    ts = time.time() if now is None else float(now)
    cutoff = ts - CADENCE_SECONDS
    entries = [e for e in hist.entries(kinds=history.HANDED) if float(e.get("at") or 0.0) >= cutoff]
    clips = hist.audio_clips(days=CADENCE_DAYS)
    floor_db, speech_db, speech_sec, quiet_sec, used_clips = analyze_clips(clips)
    last = getattr(profile, "auto_train_last", None) or {}
    mined_until = float(last.get("mined_until") or 0.0)
    dismissed = set(getattr(profile, "dismissed", ()) or ())
    confidence, pairs, low_words, newest_at = mine_history(
        entries,
        lexicon_path=lexicon_path,
        dismissed=dismissed,
        mined_until=mined_until,
    )
    return {
        "at": round(ts, 3),
        "clips": used_clips,
        "floor_db": floor_db,
        "speech_db": speech_db,
        "speech_sec": round(speech_sec, 1),
        "quiet_sec": round(quiet_sec, 1),
        "confidence": confidence,
        "pairs": pairs,
        "low_confidence": low_words,
        "mined_until": round(newest_at, 3),
    }


def apply_result(analysis: dict, profile, *, gate=None, device: str | None = None) -> dict:
    """Apply analyzed metrics to `profile` (and live `gate` if given). Returns receipt."""
    cal_updated = False
    speech_sec = float(analysis.get("speech_sec") or 0.0)
    quiet_sec = float(analysis.get("quiet_sec") or 0.0)
    floor_db = float(analysis.get("floor_db") or -55.0)
    speech_db = float(analysis.get("speech_db") or -55.0)
    confidence = analysis.get("confidence")

    if (speech_sec >= calibrate.MIN_SPEECH_SEC
            and quiet_sec >= calibrate.MIN_QUIET_SEC
            and speech_db > floor_db + 3.0):
        same_device = (
            not device
            or not getattr(profile, "calibrated_device", None)
            or profile.calibrated_device == device
        )
        if getattr(profile, "calibrated", False) and same_device:
            new_floor = 0.6 * float(profile.floor_db) + 0.4 * floor_db
            new_speech = 0.6 * float(profile.speech_db) + 0.4 * speech_db
        else:
            new_floor = floor_db
            new_speech = speech_db
        new_floor = max(audio.FLOOR_MIN_DB, min(audio.FLOOR_MAX_DB, new_floor))
        if new_speech > new_floor + 1.0:
            conf_value = confidence if confidence is not None else getattr(profile, "confidence", None)
            profile.record_calibration(
                new_floor,
                new_speech,
                conf_value,
                device=device or getattr(profile, "calibrated_device", None),
            )
            if gate is not None:
                calibrate.apply(profile, gate)
            cal_updated = True

    pairs = analysis.get("pairs") or ()
    for wrong, right in pairs:
        profile.learn_pair(wrong, right)

    low_words = list(analysis.get("low_confidence") or ())[:8]
    clips = int(analysis.get("clips") or 0)
    receipt = {
        "at": float(analysis["at"]),
        "mined_until": float(analysis.get("mined_until") or 0.0),
        "clips": clips,
        "speech_sec": round(speech_sec, 1),
        "calibration_updated": cal_updated,
        "pairs_learned": len(pairs),
        "low_confidence": low_words,
        "summary": _summary(clips, speech_sec, cal_updated, len(pairs), low_words),
    }
    profile.auto_train_last = receipt
    return receipt


def run(
    hist,
    profile,
    *,
    gate=None,
    lexicon_path: Path | None = None,
    device: str | None = None,
    now: float | None = None,
) -> dict:
    """Analyze the last 7 days of recordings & History and apply local updates."""
    analysis = analyze(hist, profile, lexicon_path=lexicon_path, now=now)
    return apply_result(analysis, profile, gate=gate, device=device)


def is_due(profile, hist=None, *, now: float | None = None) -> bool:
    """True when automatic 7-day training should run."""
    if profile is None or not getattr(profile, "auto_train", True):
        return False
    if getattr(profile, "history", None) != history.KEEP:
        return False
    if getattr(profile, "keep_audio_session", False) is not True:
        return False
    if hist is not None and not getattr(hist, "keeping", False):
        return False
    ts = time.time() if now is None else float(now)
    last = getattr(profile, "auto_train_last", None) or {}
    last_at = float(last.get("at") or 0.0)
    if last_at > 0:
        return ts - last_at >= CADENCE_SECONDS
    if hist is None:
        return False
    clips = hist.audio_clips(days=CADENCE_DAYS)
    if not clips:
        return False
    if len(clips) >= FIRST_RUN_MIN_CLIPS:
        return True
    oldest = min(float(entry.get("at") or ts) for entry, _path in clips)
    return ts - oldest >= CADENCE_SECONDS


def start_scheduler(home) -> threading.Thread | None:
    """Start one quiet daemon thread that runs local auto-training every 7 days."""
    global _SCHED_THREAD
    profile = getattr(home, "profile", None)
    if profile is None:
        return None
    with _SCHED_LOCK:
        if _SCHED_THREAD is not None and _SCHED_THREAD.is_alive():
            return _SCHED_THREAD

        def worker() -> None:
            time.sleep(START_DELAY_SEC)
            while True:
                try:
                    session = getattr(home, "session", None)
                    hist = getattr(session, "history", None)
                    prof = getattr(home, "profile", None)
                    if hist is not None and prof is not None and is_due(prof, hist):
                        lex_path = getattr(home, "lexicon_path", None)
                        analysis = analyze(hist, prof, lexicon_path=lex_path)

                        def commit() -> None:
                            mic = getattr(session, "mic", None)
                            dev = getattr(mic, "device_name", "") or None
                            gate = getattr(session, "gate", None)
                            apply_result(analysis, prof, gate=gate, device=dev)
                            prof.save()

                        home.bridge.call(commit)
                except Exception:
                    pass
                time.sleep(RECHECK_SEC)

        thread = threading.Thread(target=worker, daemon=True, name="auto-train")
        _SCHED_THREAD = thread
        thread.start()
        return thread
