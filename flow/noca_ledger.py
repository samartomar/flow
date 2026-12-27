"""6-clock monotonic latency ledger and live doctor preflight for NOCA.

Pure stdlib with zero network imports (`urllib`, `http.client`, `socket` forbidden).
Redacts sensitive and typed-text keys recursively before writing JSONL entries.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any

from . import privacy_shield

DEFAULT_LEDGER_PATH = Path.home() / ".flow" / "noca" / "ledger.jsonl"
DEFAULT_MAX_BYTES = 2_000_000

_OMITTED_KEYS: frozenset[str] = frozenset({
    "text",
    "typed_text",
    "payload",
    "input_text",
    "secret",
    "password",
    "token",
    "api_key",
    "query",
    "message",
    "typed",
    "clipboard",
    "url",
})

_URL_IN_TEXT_RE = re.compile(
    r"(https?://)(?:[^/@\s?#]+@)?([^\s/?#]+(?:/[^\s?#]*)?)(?:\?[^\s#]*)?(?:#[^\s]*)?",
    re.I,
)
_OLLAMA_PORT_RE = re.compile(
    r"^(?:[a-z][a-z0-9+.-]*://)?(?:[^/@?#]+@)?(?:\[[^\]]+\]|[^:/?#]+):11434(?=$|[/?#])",
    re.I,
)

_STAGE_KEYS: tuple[str, ...] = (
    "capture_ms",
    "ax_ms",
    "llm_ms",
    "ground_ms",
    "input_ms",
    "settle_ms",
    "ollama_load_ms",
    "ollama_prompt_eval_ms",
    "ollama_eval_ms",
)

_MODEL_KEYS: tuple[str, ...] = ("llm_ms", "ground_ms")
_NON_MODEL_KEYS: tuple[str, ...] = ("capture_ms", "ax_ms", "input_ms", "settle_ms")


def _scrub_string(val: str) -> str:
    if not val:
        return val
    cleaned = _URL_IN_TEXT_RE.sub(r"\1\2", val)
    cleaned, _ = privacy_shield.redact_secrets(cleaned)
    return cleaned


def _redact(value: Any) -> Any:
    """Recursively replace sensitive / typed-text field values and scrub remaining strings."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if str(k).strip().lower() in _OMITTED_KEYS:
                out[k] = "[text omitted]"
            else:
                out[k] = _redact(v)
        return out
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, tuple):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        return _scrub_string(value)
    return value


_MACOS_SYS_LINKS = frozenset({"/var", "/tmp", "/etc"})


def _check_no_symlink_ancestors(target: Path) -> None:
    cur = target
    while True:
        if cur.is_symlink():
            if sys.platform == "darwin" and str(cur) in _MACOS_SYS_LINKS:
                try:
                    if os.lstat(cur).st_uid == 0:
                        cur = cur.parent
                        continue
                except OSError:
                    pass
            raise OSError(f"Refusing symlink path component: {cur}")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return max(0.0, num)


def _percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile for a non-empty list of finite floats."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil((float(pct) / 100.0) * len(ordered)))
    idx = min(len(ordered) - 1, rank - 1)
    return round(ordered[idx], 2)


class LatencyLedger:
    """Thread-safe, auto-rotating JSONL latency span ledger."""

    def __init__(
        self,
        path: Path = DEFAULT_LEDGER_PATH,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        self.path = Path(path)
        self.max_bytes = max(1, int(max_bytes))
        self._lock = threading.Lock()

    def _backup_path(self) -> Path:
        return self.path.with_name(f"{self.path.stem}.1.jsonl")

    def record(self, span: dict) -> None:
        """Redact, optionally rotate, and append one span dict. Fails quietly on OSError."""
        if not isinstance(span, dict):
            return
        clean = _redact(span)
        if not isinstance(clean, dict):
            return
        if "ts" not in clean or clean["ts"] is None:
            clean["ts"] = round(time.time(), 3)
        line = json.dumps(clean, ensure_ascii=False) + "\n"
        with self._lock:
            try:
                _check_no_symlink_ancestors(self.path)
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.chmod(self.path.parent, 0o700)
                _check_no_symlink_ancestors(self.path)
                backup = self._backup_path()
                if backup.is_symlink():
                    raise OSError(f"Refusing symlink backup ledger: {backup}")
                if self.path.exists():
                    try:
                        if self.path.stat().st_size >= self.max_bytes:
                            os.replace(self.path, backup)
                            try:
                                os.chmod(backup, 0o600)
                            except OSError:
                                pass
                    except OSError:
                        pass
                flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(str(self.path), flags, 0o600)
                try:
                    if hasattr(os, "fchmod"):
                        try:
                            os.fchmod(fd, 0o600)
                        except OSError:
                            pass
                    with os.fdopen(fd, "a", encoding="utf-8") as fh:
                        fh.write(line)
                except BaseException:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    raise
            except OSError:
                pass

    def read_recent(self, limit: int = 200) -> list[dict]:
        """Return up to the last `limit` parsed JSON span dicts."""
        cap = int(limit)
        if cap <= 0:
            return []
        with self._lock:
            try:
                if not self.path.is_file():
                    return []
                lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                return []
        entries: list[dict] = []
        for raw in lines:
            text = raw.strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(obj, dict):
                entries.append(obj)
        return entries[-cap:]

    def summarize(self, limit: int = 200) -> dict:
        """Summarize p50/p95 per stage, total latency, and non-model share (%)."""
        entries = self.read_recent(limit=limit)
        if not entries:
            return {
                "count": 0,
                "stages": {},
                "total_p50": 0.0,
                "total_p95": 0.0,
                "non_model_share": 0.0,
            }

        stage_samples: dict[str, list[float]] = {}
        totals: list[float] = []
        sum_non_model = 0.0
        sum_total = 0.0

        for entry in entries:
            for key in _STAGE_KEYS:
                val = _to_float(entry.get(key))
                if val is not None:
                    stage_samples.setdefault(key, []).append(val)
            # Avoid double-counting Ollama sub-timings inside total model time.
            model_ms = sum(_to_float(entry.get(k)) or 0.0 for k in _MODEL_KEYS)
            non_model_ms = sum(_to_float(entry.get(k)) or 0.0 for k in _NON_MODEL_KEYS)
            total_ms = model_ms + non_model_ms
            totals.append(total_ms)
            sum_non_model += non_model_ms
            sum_total += total_ms

        stages = {
            key: {
                "p50": _percentile(vals, 50),
                "p95": _percentile(vals, 95),
                "count": len(vals),
            }
            for key, vals in stage_samples.items()
        }
        raw_share = (sum_non_model / sum_total) * 100.0 if sum_total > 0.0 else 0.0
        non_model_share = round(max(0.0, min(100.0, raw_share)), 2)

        return {
            "count": len(entries),
            "stages": stages,
            "total_p50": _percentile(totals, 50),
            "total_p95": _percentile(totals, 95),
            "non_model_share": non_model_share,
        }


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _check_binary(name: str, label: str, bundled_fn, default_path: Path) -> dict[str, str]:
    if sys.platform != "darwin":
        return _check(name, "NOTE", f"{label} is macOS-only (current platform: {sys.platform}).")
    try:
        bundled = bundled_fn()
    except Exception:
        bundled = None
    if bundled is not None:
        return _check(name, "OK", f"Bundled {label} ready at {bundled}.")
    if default_path.is_file():
        return _check(name, "OK", f"{label} ready at {default_path}.")
    return _check(name, "FIX", f"{label} not found (expected bundled or {default_path}).")


def _is_ollama_endpoint(base_url: str, source: str = "") -> bool:
    """Pure-stdlib Ollama endpoint check (by source tag or port 11434)."""
    if str(source or "").strip().lower() == "ollama":
        return True
    raw = str(base_url or "").strip()
    if not raw:
        return False
    if raw.isdigit():
        return raw == "11434"
    return bool(_OLLAMA_PORT_RE.match(raw))


def _find_ollama_target(mgr, snap: dict, models: list) -> tuple[str, str] | None:
    active_model = getattr(mgr, "_model", None) or snap.get("model")
    if isinstance(active_model, dict):
        base_url = str(active_model.get("base_url") or "")
        source = str(active_model.get("source") or "")
        model_id = str(active_model.get("id") or "")
        if model_id and _is_ollama_endpoint(base_url, source):
            return base_url, model_id

    endpoint = str(getattr(mgr, "endpoint", "") or snap.get("endpoint") or "")
    selected = str(getattr(mgr, "selected_model", "") or snap.get("selected_model") or "")
    if endpoint and selected and _is_ollama_endpoint(endpoint):
        return endpoint, selected

    for entry in models:
        if not isinstance(entry, dict):
            continue
        base_url = str(entry.get("base_url") or "")
        source = str(entry.get("source") or "")
        model_id = str(entry.get("id") or "")
        if model_id and _is_ollama_endpoint(base_url, source):
            return base_url, model_id
    return None


def run_doctor(mgr, *, check_ollama_local_fn=None) -> dict:
    """Run live preflight diagnostics for NOCA and return `{ok, checks}`."""
    from . import noca_native, noca_overlay

    noca_mod = sys.modules.get("flow.noca")
    noca_version = str(
        getattr(mgr, "NOCA_VERSION", None)
        or getattr(noca_mod, "NOCA_VERSION", None)
        or "v0.0.2"
    )
    local_check_fn = (
        check_ollama_local_fn
        if callable(check_ollama_local_fn)
        else (
            getattr(mgr, "check_ollama_model_local", None)
            or getattr(noca_mod, "check_ollama_model_local", None)
        )
    )

    checks: list[dict[str, str]] = []
    snap: dict = {}
    if callable(getattr(mgr, "snapshot", None)):
        try:
            raw_snap = mgr.snapshot()
            if isinstance(raw_snap, dict):
                snap = raw_snap
        except Exception:
            snap = {}

    # 1. Native HUD binary
    checks.append(_check_binary("native_hud", "flow-noca-hud", noca_overlay.bundled_binary, noca_overlay.HUD_BINARY))

    # 2. Native Ctrl binary
    checks.append(_check_binary("native_ctrl", "flow-noca-ctrl", noca_native.bundled_ctrl_binary, noca_native.CTRL_BINARY))

    # 3. Optional NVIDIA NOCA v0.0.2 runtime
    if bool(getattr(mgr, "installed", snap.get("installed", False))):
        checks.append(_check("noca_runtime", "OK", f"NVIDIA NOCA {noca_version} runtime installed."))
    else:
        checks.append(_check("noca_runtime", "NOTE", f"Optional NVIDIA NOCA {noca_version} runtime not installed."))

    # 4. Models
    models = getattr(mgr, "_models", None)
    if not isinstance(models, list) or not models:
        snap_models = snap.get("models")
        models = snap_models if isinstance(snap_models, list) else []
    if len(models) >= 1:
        checks.append(_check("models", "OK", f"{len(models)} vision/LLM model(s) discovered."))
    else:
        checks.append(_check("models", "FIX", "No vision/LLM models configured or discovered."))

    # 5. Ollama locality
    ollama_target = _find_ollama_target(mgr, snap, models)
    if ollama_target is not None:
        base_url, model_id = ollama_target
        if callable(local_check_fn):
            try:
                is_local, reason = local_check_fn(base_url, model_id)
            except Exception as exc:
                is_local, reason = False, f"Check failed: {exc}"
        else:
            is_local, reason = False, "locality check unavailable"
        if is_local:
            checks.append(_check("ollama_locality", "OK", f"Ollama model '{model_id}' is local."))
        else:
            checks.append(_check("ollama_locality", "NOTE", f"Ollama model '{model_id}' is not confirmed local: {reason}"))
    else:
        checks.append(_check("ollama_locality", "NOTE", "No Ollama model active."))

    # 6. Privacy Shield
    if bool(getattr(mgr, "privacy_shield", True)):
        checks.append(_check("privacy_shield", "OK", "Privacy Shield is enabled."))
    else:
        checks.append(_check("privacy_shield", "NOTE", "Privacy Shield is disabled."))

    # 7. Recent latency ledger summary
    summary: dict = {}
    if callable(getattr(mgr, "ledger_summary", None)):
        try:
            res = mgr.ledger_summary()
            if isinstance(res, dict):
                summary = res
        except Exception:
            summary = {}
    elif getattr(mgr, "_ledger", None) is not None:
        try:
            summary = mgr._ledger.summarize()
        except Exception:
            summary = {}
    count = int(summary.get("count") or 0)
    if count > 0:
        p50 = summary.get("total_p50", 0.0)
        share = summary.get("non_model_share", 0.0)
        checks.append(_check("latency_ledger", "OK", f"{count} span(s) recorded; total p50={p50}ms, non-model share={share}%."))
    else:
        checks.append(_check("latency_ledger", "NOTE", "No latency spans recorded yet."))

    ok = all(c["status"] != "FIX" for c in checks)
    return {"ok": ok, "checks": checks}
