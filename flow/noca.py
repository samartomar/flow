"""Opt-in NOCA v0.0.2 desktop-control runtime, installer, and task state machine.

Pure stdlib (zero new Flow runtime dependencies). Manages:
- SHA-256-verified NOCA v0.0.2 native controllers under `~/.flow/noca/controllers/`
- Isolated `noca-agent` v0.0.2 venv under `~/.flow/noca/agent/`
- Local TLS certificate + 32-byte bearer token under `~/.flow/noca/creds/` (never stored
  in `profile.json` or `agent.toml`; passed via `NOCA_AGENT_SERVICES__AUTH_TOKEN`)
- Local OpenAI-compatible model auto-detection (Splash Muse-Glimmer on 8095 / 18869, or
  an explicit custom URL)
- Resumable task state machine supporting explicit `Approve`, `Approve all`, `Deny`,
  clarifying-question replies, and clean `Stop`
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import ssl
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile

NOCA_VERSION = "v0.0.2"
NOCA_REPO_URL = "https://github.com/NVIDIA/NOCA.git"
NOCA_RELEASE_BASE = f"https://github.com/NVIDIA/NOCA/releases/download/{NOCA_VERSION}"
NOCA_DIR = Path.home() / ".flow" / "noca"
LOCAL_PROBES: tuple[tuple[str, int], ...] = (
    ("splash", 8095),
    ("splash", 18869),
    ("splash", 18870),
    ("lmstudio", 1234),
    ("ollama", 11434),
    ("llama-server", 8080),
)
DEFAULT_LIMITS = {
    "max_steps": 25,
    "max_substeps": 40,
    "max_model_requests": 30,
    "request_timeout_seconds": 60,
}
DEFAULT_MAX_IMAGE_WIDTH = 1024
DEFAULT_IMAGE_JPEG_QUALITY = 82
DEFAULT_STATE_TTL_MS = 120_000
PERMISSION_HINT = (
    " (macOS Screen/Accessibility permissions are not yet granted to "
    "computer_controller — check Settings → Agents & Models.)"
)
MAX_AUTO_APPROVALS = 50
CACHE_TTL_SEC = 10.0

CONTROLLER_ASSETS: dict[str, tuple[str, str]] = {
    "macos-arm64": (
        f"noca-controllers-macos-arm64-{NOCA_VERSION}.tar.gz",
        "63b3c825de632cabe83d98576e8634061e8f4c7c2b8ea2bdacc12f3aa6f70ce9",
    ),
    "windows-x64": (
        f"noca-controllers-windows-{NOCA_VERSION}.zip",
        "73fd1a38102a38001b18d332de8462431d3c8d9b6a5e16d65efc35ea933c7843",
    ),
}

TERMINAL_STATES = frozenset({"succeeded", "failed", "stopped"})
ACTIVE_STATES = frozenset({"planning", "running", "awaiting_input"})


def platform_key() -> str | None:
    """Return the pinned controller asset key for this host, or None if unsupported."""
    machine = platform.machine().lower()
    if sys.platform == "darwin" and machine in ("arm64", "aarch64"):
        return "macos-arm64"
    if sys.platform == "win32" and machine in ("amd64", "x86_64"):
        return "windows-x64"
    return None


def _normalize_models_url(endpoint: str) -> tuple[str, str]:
    """Return (base_url_for_toml, models_probe_url) for a user-supplied URL or port."""
    raw = (endpoint or "").strip().rstrip("/")
    if not raw:
        return "", ""
    if raw.isdigit():
        base = f"http://127.0.0.1:{raw}/v1"
    elif "://" not in raw:
        base = f"http://{raw}"
    else:
        base = raw
    if base.endswith("/models"):
        models_url = base
        base = base[: -len("/models")]
    elif base.endswith("/v1"):
        models_url = f"{base}/models"
    else:
        base = f"{base}/v1"
        models_url = f"{base}/models"
    return base, models_url


def _probe_all_models_url(base_url: str, models_url: str, *, source: str, timeout: float) -> list[dict]:
    try:
        with urllib.request.urlopen(models_url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
        return []
    raw_models = data.get("data") or []
    if not isinstance(raw_models, list):
        return []
    found: list[dict] = []
    for entry in raw_models:
        if not isinstance(entry, dict):
            continue
        model_id = str(entry.get("id") or "").strip()
        if not model_id:
            continue
        ctx = entry.get("context_length") or entry.get("max_model_len")
        ctx_int = int(ctx) if isinstance(ctx, (int, float)) and ctx > 0 else 32768
        ctx_int = min(131072, max(4096, ctx_int))
        found.append({
            "base_url": base_url,
            "id": model_id,
            "label": _short_model_label(model_id),
            "context_window": ctx_int,
            "vision": bool(entry.get("vision", False) or "image" in (entry.get("input_modalities") or ())),
            "source": source,
        })
    return found


def _probe_models_url(base_url: str, models_url: str, *, source: str, timeout: float) -> dict | None:
    models = _probe_all_models_url(base_url, models_url, source=source, timeout=timeout)
    return models[0] if models else None


def discover_models(endpoint: str = "", *, timeout: float = 0.35) -> list[dict]:
    """Discover OpenAI-compatible local models across Splash, LM Studio, Ollama, llama-server, and custom URL."""
    targets: list[tuple[str, str, str]] = []
    custom_base, custom_models = _normalize_models_url(endpoint)
    if custom_base:
        targets.append((custom_base, custom_models, "custom"))
    for source, port in LOCAL_PROBES:
        base = f"http://127.0.0.1:{port}/v1"
        if base != custom_base:
            targets.append((base, f"{base}/models", source))

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=len(targets) or 1) as pool:
        futures = [
            pool.submit(_probe_all_models_url, base, models_url, source=source, timeout=timeout)
            for base, models_url, source in targets
        ]
        for fut in futures:
            try:
                results.extend(fut.result())
            except Exception:
                continue

    deduped: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in results:
        source = item.get("source", "")
        model_id = item.get("id", "")
        key = ("splash", model_id) if source == "splash" else (item.get("base_url", ""), model_id)
        if key in seen or not model_id:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _pick_model(models: list[dict], endpoint: str = "", model_id: str = "") -> dict | None:
    if not models:
        return None
    custom_base, _ = _normalize_models_url(endpoint)
    want_id = (model_id or "").strip()
    candidates = models
    if custom_base:
        matched = [m for m in models if m.get("base_url") == custom_base]
        if matched:
            candidates = matched
    if want_id:
        for m in candidates:
            if m.get("id") == want_id:
                return m
        for m in models:
            if m.get("id") == want_id:
                return m
    return candidates[0]


def detect_model(endpoint: str = "", model_id: str = "", *, timeout: float = 0.35) -> dict | None:
    """Return the selected or highest-priority available local LLM."""
    models = discover_models(endpoint, timeout=timeout)
    return _pick_model(models, endpoint=endpoint, model_id=model_id)


def verify_sha256(path: Path, expected: str) -> None:
    """Raise ValueError if `path` does not match the pinned SHA-256 hex digest."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    if actual != expected.lower():
        raise ValueError(f"Checksum mismatch for {path.name}: expected {expected}, got {actual}")


def ensure_creds(creds_dir: Path) -> tuple[Path, Path, Path, Path]:
    """Ensure local self-signed TLS cert/CA and 32-byte bearer token exist."""
    creds_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        os.chmod(creds_dir, 0o700)
    key_file = creds_dir / "server-key.pem"
    cert_file = creds_dir / "server-cert.pem"
    ca_file = creds_dir / "ca.pem"
    token_file = creds_dir / "service-auth-token"
    if not (key_file.is_file() and cert_file.is_file() and ca_file.is_file()):
        openssl = shutil.which("openssl")
        if not openssl:
            raise RuntimeError("openssl is required to generate local NOCA TLS certificates.")
        subprocess.run(
            [
                openssl, "req", "-x509", "-newkey", "rsa:3072", "-noenc",
                "-sha256", "-days", "365",
                "-keyout", str(key_file),
                "-out", str(cert_file),
                "-subj", "/CN=localhost",
                "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
                "-addext", "basicConstraints=critical,CA:FALSE",
                "-addext", "extendedKeyUsage=serverAuth",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        shutil.copyfile(cert_file, ca_file)
        if sys.platform != "win32":
            os.chmod(key_file, 0o600)
            os.chmod(cert_file, 0o644)
            os.chmod(ca_file, 0o644)
    if not token_file.is_file() or not token_file.read_text(encoding="utf-8").strip():
        token_file.write_text(secrets.token_urlsafe(32) + "\n", encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(token_file, 0o600)
    return key_file, cert_file, ca_file, token_file


def write_controller_env(controllers_dir: Path, creds_dir: Path) -> Path:
    """Write controller `.env` with credentials pointing to `creds_dir`."""
    controllers_dir.mkdir(parents=True, exist_ok=True)
    key_file, cert_file, ca_file, token_file = ensure_creds(creds_dir)
    lines = [
        "COMPUTER_INTERACTION_HOST=127.0.0.1",
        "TERMINAL_HOST=127.0.0.1",
        "NOCA_SERVICE_AUTH_PUBLIC_DOCS=false",
        f'NOCA_SERVICE_AUTH_TOKEN_FILE="{token_file}"',
        f'NOCA_SERVICE_TLS_CERT_FILE="{cert_file}"',
        f'NOCA_SERVICE_TLS_KEY_FILE="{key_file}"',
        f'NOCA_SERVICE_TLS_CA_FILE="{ca_file}"',
        "BROWSER_HEADLESS=false",
        f"VISUAL_STATE_TTL_MS={DEFAULT_STATE_TTL_MS}",
        f"SEMANTIC_STATE_TTL_MS={DEFAULT_STATE_TTL_MS}",
    ]
    if sys.platform == "darwin":
        chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if chrome.is_file():
            lines.append(f'BROWSER_EXECUTABLE_PATH="{chrome}"')
    env_path = controllers_dir / ".env"
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # NOCA v0.0.2's run_macos.sh only forwards BROWSER_*, NOCA_*, and
    # COMPUTER_INTERACTION_* into the launchd plist; extend that allowlist
    # so VISUAL_STATE_TTL_MS and SEMANTIC_STATE_TTL_MS actually take effect.
    runner = controllers_dir / "run_macos.sh"
    if runner.is_file():
        runner_text = runner.read_text(encoding="utf-8")
        old_loop = "${!BROWSER_@} ${!NOCA_@} ${!COMPUTER_INTERACTION_@}"
        new_loop = "${!BROWSER_@} ${!NOCA_@} ${!COMPUTER_INTERACTION_@} ${!VISUAL_STATE_@} ${!SEMANTIC_STATE_@}"
        if old_loop in runner_text and new_loop not in runner_text:
            runner.write_text(runner_text.replace(old_loop, new_loop, 1), encoding="utf-8")
    return env_path


def write_agent_config(config_path: Path, state_dir: Path, ca_file: Path, model_info: dict) -> Path:
    """Write `agent.toml` with bounded limits and without embedding any service bearer token."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    ctx = int(model_info.get("context_window") or 32768)
    ctx = min(131072, max(4096, ctx))
    max_out = min(8192, max(1024, ctx // 4))
    compact_tokens = min(32_000, max(2_048, (ctx - max_out) // 2))
    text = (
        f'state_dir = {json.dumps(str(state_dir))}\n\n'
        "[models.default]\n"
        f'model = {json.dumps(str(model_info["id"]))}\n'
        f'base_url = {json.dumps(str(model_info["base_url"]))}\n'
        'api_key = "local"\n'
        f"context_window = {ctx}\n"
        f"max_output_tokens = {max_out}\n"
        "coordinate_scale = 1000\n"
        "flat_actions = true\n"
        "constrained_planner_schema = true\n"
        "repair_json_arguments = true\n\n"
        "[limits]\n"
        f"max_steps = {DEFAULT_LIMITS['max_steps']}\n"
        f"max_substeps = {DEFAULT_LIMITS['max_substeps']}\n"
        f"max_model_requests = {DEFAULT_LIMITS['max_model_requests']}\n"
        f"request_timeout_seconds = {DEFAULT_LIMITS['request_timeout_seconds']}\n"
        f"context_compaction_tokens = {compact_tokens}\n\n"
        "[services]\n"
        'base_host = "localhost"\n'
        "computer_use_port = 8000\n"
        "browser_port = 8001\n"
        "terminal_use_port = 8002\n"
        f'ca_file = {json.dumps(str(ca_file))}\n'
    )
    config_path.write_text(text, encoding="utf-8")
    return config_path


_SITECUSTOMIZE_SOURCE = '''"""Downscale oversized images in OpenAI Chat data URIs without mutating stored artifacts."""

from __future__ import annotations

import base64
from functools import lru_cache
import hashlib
from io import BytesIO
import os


def _read_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _install_image_downscale_shim() -> None:
    try:
        from PIL import Image
        from pydantic_ai.messages import BinaryContent
    except Exception:
        return

    original_prop = BinaryContent.data_uri
    original_fget = original_prop.fget
    if original_fget is None or getattr(original_fget, "_flow_noca_patched", False):
        return

    @lru_cache(maxsize=32)
    def _encode_resized(data: bytes, digest: bytes, max_width: int, quality: int) -> str | None:
        del digest
        with Image.open(BytesIO(data)) as im:
            if im.width <= max_width:
                return None
            new_h = max(1, round(im.height * max_width / im.width))
            resized = im.convert("RGB").resize((max_width, new_h), Image.Resampling.LANCZOS)
            buf = BytesIO()
            resized.save(buf, format="JPEG", quality=quality, optimize=False)
            return f"data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode('ascii')}"

    def _patched_data_uri(self: BinaryContent) -> str:
        max_width = _read_int("FLOW_NOCA_MAX_IMAGE_WIDTH", 0)
        if max_width > 0 and self.media_type in ("image/png", "image/jpeg", "image/webp"):
            quality = min(95, max(40, _read_int("FLOW_NOCA_IMAGE_JPEG_QUALITY", 82)))
            try:
                digest = hashlib.sha256(self.data).digest()
                encoded = _encode_resized(self.data, digest, max_width, quality)
                if encoded is not None:
                    return encoded
            except Exception:
                pass
        return original_fget(self)

    _patched_data_uri._flow_noca_patched = True  # type: ignore[attr-defined]
    BinaryContent.data_uri = property(_patched_data_uri)  # type: ignore[method-assign]


_install_image_downscale_shim()
'''

_MACOS_DESKTOP_SKILL = """---
name: macos-desktop
description: Launch and focus macOS desktop apps reliably before GUI actions.
kind: planning
profiles: [terminal_use, computer_use]
---
## Planning
Launch or bring macOS apps to the foreground using a `terminal_use` step (`open -a "App Name"`, for example `open -a Calculator`) BEFORE a `computer_use` step interacts with the app. Do not use Spotlight (`Cmd+Space`) or Launchpad to launch apps on macOS because macOS system overlays do not expose a focusable window root and focused keyboard input is rejected by focus preflight.

## Execution
- In `terminal_use`, run `open -a "<App Name>"` (and wait ~0.5s if launching fresh).
- In `computer_use`, before sending focused keyboard input (`type_text`, `key_press`, `hotkey`), capture the specific application window (`root_id` from `accessibility(command="windows")`) or click inside the app window so focus preflight passes.
- On Calculator, you may also click the visible digit buttons directly.
"""


def write_runtime_shims(runtime_dir: Path) -> Path:
    """Write `sitecustomize.py` to downscale wide images in model requests only."""
    runtime_dir.mkdir(parents=True, exist_ok=True)
    shim_path = runtime_dir / "sitecustomize.py"
    shim_path.write_text(_SITECUSTOMIZE_SOURCE, encoding="utf-8")
    return shim_path


def write_skills(skills_dir: Path, *, platform_name: str | None = None) -> Path:
    """Write platform-specific NOCA skills into `skills_dir`."""
    plat = platform_name or sys.platform
    skills_dir.mkdir(parents=True, exist_ok=True)
    if plat == "darwin":
        skill_file = skills_dir / "macos-desktop" / "SKILL.md"
        skill_file.parent.mkdir(parents=True, exist_ok=True)
        skill_file.write_text(_MACOS_DESKTOP_SKILL, encoding="utf-8")
    return skills_dir


def _extract_archive(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(dest)
    else:
        with tarfile.open(archive, "r:gz") as tf:
            members = []
            dest_resolved = dest.resolve()
            for member in tf.getmembers():
                target = (dest_resolved / member.name).resolve()
                if dest_resolved not in target.parents and target != dest_resolved:
                    raise ValueError(f"Refusing unsafe tar member: {member.name}")
                members.append(member)
            tf.extractall(dest, members=members)


def format_approval_summary(approvals: list[dict]) -> tuple[str, str]:
    """Return a compact (title, detail) pair for the pill approval card."""
    if not approvals:
        return "Approval needed", ""
    first = approvals[0]
    tool = str(first.get("tool") or first.get("profile") or "action").replace("_", " ").title()
    args = first.get("args") or {}
    if isinstance(args, dict):
        if "shell_command" in args:
            detail = str(args["shell_command"])
        elif "url" in args:
            detail = str(args["url"])
        elif "path" in args:
            detail = f"{args.get('command', '')} {args['path']}".strip()
        else:
            detail = json.dumps(args, ensure_ascii=False)
    else:
        detail = str(args)
    count = len(approvals)
    title = f"Approve {tool}" if count == 1 else f"Approve {count} actions ({tool})"
    detail = " ".join(detail.split())
    if len(detail) > 180:
        detail = detail[:177] + "…"
    return title, detail


def _short_model_label(model_id: str) -> str:
    if not model_id:
        return ""
    name = model_id.rsplit("/", 1)[-1]
    if "-GGUF:" in name:
        return name.split("-GGUF:", 1)[0]
    return name.removesuffix("-GGUF")


def _extract_step_label(data: dict) -> str:
    steps = data.get("steps") or []
    for step in reversed(steps):
        if isinstance(step, dict) and step.get("status") in ("running", "awaiting_input"):
            profile = str(step.get("profile") or "").replace("_use", "").replace("_", " ").title()
            step_id = str(step.get("step_id") or "").replace("-", " ").replace("_", " ").strip()
            if profile and step_id:
                return f"{profile} · {step_id}"
            return profile or step_id
    return ""


class NocaManager:
    """Owns NOCA installation, local controller lifecycle, discovery, and task runs."""

    def __init__(self, *, profile=None, root: Path | None = None, on_change=None) -> None:
        self.profile = profile
        self.root = Path(root) if root is not None else NOCA_DIR
        self._on_change = on_change
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._active_proc: subprocess.Popen | None = None
        self._services_started_by_flow = False
        self._last_refresh = 0.0
        self._refreshing = False
        self._installing = False
        self._install_status = ""
        self._install_error = ""
        self._model: dict | None = None
        self._models: list[dict] = []
        self._services: dict = {
            "terminal_ready": False,
            "browser_ready": False,
            "computer_up": False,
            "computer_ready": False,
            "missing_components": [],
        }
        self._task: dict | None = None
        self._revision = 0
        self._spoken_task_id = ""

    # -- paths ----------------------------------------------------------------

    @property
    def controllers_dir(self) -> Path:
        return self.root / "controllers"

    @property
    def agent_dir(self) -> Path:
        return self.root / "agent"

    @property
    def creds_dir(self) -> Path:
        return self.root / "creds"

    @property
    def state_dir(self) -> Path:
        return self.root / "state"

    @property
    def runtime_dir(self) -> Path:
        return self.root / "runtime"

    @property
    def skills_dir(self) -> Path:
        return self.root / "skills"

    @property
    def config_path(self) -> Path:
        return self.root / "agent.toml"

    @property
    def token_path(self) -> Path:
        return self.creds_dir / "service-auth-token"

    @property
    def ca_path(self) -> Path:
        return self.creds_dir / "ca.pem"

    @property
    def computer_binary(self) -> Path:
        suffix = ".exe" if sys.platform == "win32" else ""
        return self.controllers_dir / f"computer_controller{suffix}"

    @property
    def agent_bin(self) -> Path:
        if sys.platform == "win32":
            return self.agent_dir / ".venv" / "Scripts" / "noca-agent.exe"
        return self.agent_dir / ".venv" / "bin" / "noca-agent"

    @property
    def controllers_installed(self) -> bool:
        suffix = ".exe" if sys.platform == "win32" else ""
        return all(
            (self.controllers_dir / f"{name}{suffix}").is_file()
            for name in ("computer_controller", "browser_controller", "terminal_controller")
        )

    @property
    def agent_installed(self) -> bool:
        return self.agent_bin.is_file()

    @property
    def installed(self) -> bool:
        return self.controllers_installed and self.agent_installed

    # -- profile properties ---------------------------------------------------

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.profile, "noca_enabled", False))

    @property
    def auto_approve(self) -> bool:
        return bool(getattr(self.profile, "noca_auto_approve", False))

    @property
    def talkback(self) -> bool:
        return bool(getattr(self.profile, "noca_talkback", False))

    @property
    def endpoint(self) -> str:
        val = getattr(self.profile, "noca_endpoint", "")
        return val.strip() if isinstance(val, str) else ""

    @property
    def selected_model(self) -> str:
        val = getattr(self.profile, "noca_model", "")
        return val.strip() if isinstance(val, str) else ""

    def configure(
        self,
        *,
        enabled: bool | None = None,
        auto_approve: bool | None = None,
        talkback: bool | None = None,
        endpoint: str | None = None,
        model: str | None = None,
    ) -> dict:
        if self.profile is not None:
            if enabled is not None:
                self.profile.noca_enabled = bool(enabled)
            if auto_approve is not None:
                self.profile.noca_auto_approve = bool(auto_approve)
            if talkback is not None:
                self.profile.noca_talkback = bool(talkback)
            if endpoint is not None:
                self.profile.noca_endpoint = str(endpoint).strip()[:200]
            if model is not None:
                self.profile.noca_model = str(model).strip()[:200]
            self.profile.save()
        self._bump()
        if enabled is True:
            self.refresh_async(force=True)
        return self.snapshot()

    # -- revision & notification ---------------------------------------------

    def _bump(self) -> None:
        with self._lock:
            self._revision += 1
        if callable(self._on_change):
            try:
                self._on_change()
            except Exception:
                pass

    # -- discovery & service probes ------------------------------------------

    def _probe_services(self, *, timeout: float = 0.35) -> dict:
        out = {
            "terminal_ready": False,
            "browser_ready": False,
            "computer_up": False,
            "computer_ready": False,
            "missing_components": [],
        }
        if not self.token_path.is_file() or not self.ca_path.is_file():
            return out
        try:
            token = self.token_path.read_text(encoding="utf-8").strip()
            ctx = ssl.create_default_context(cafile=str(self.ca_path))
        except Exception:
            return out

        def get_json(url: str) -> tuple[int, dict]:
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
            try:
                with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace")
                try:
                    return exc.code, json.loads(raw)
                except json.JSONDecodeError:
                    return exc.code, {}
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                return 0, {}

        comp_code, comp = get_json("https://localhost:8000/health/ready")
        browser_code, _ = get_json("https://localhost:8001/health")
        term_code, _ = get_json("https://localhost:8002/health")
        out["computer_up"] = comp_code in (200, 503)
        out["computer_ready"] = comp_code == 200 and bool((comp.get("data") or {}).get("ready"))
        out["missing_components"] = [
            str(item.get("name"))
            for item in (comp.get("data") or {}).get("components", [])
            if item.get("status") != "ready" and item.get("name")
        ]
        out["browser_ready"] = browser_code == 200
        out["terminal_ready"] = term_code == 200
        return out

    def refresh_sync(self) -> dict:
        models = discover_models(self.endpoint, timeout=0.45)
        model = _pick_model(models, endpoint=self.endpoint, model_id=self.selected_model)
        services = self._probe_services(timeout=0.45)
        with self._lock:
            self._models = models
            self._model = model
            self._services = services
            self._last_refresh = time.monotonic()
            self._revision += 1
        return self.snapshot()

    def refresh_async(self, *, force: bool = False) -> None:
        with self._lock:
            if self._refreshing:
                return
            if not force and (time.monotonic() - self._last_refresh) < CACHE_TTL_SEC:
                return
            self._refreshing = True

        def worker() -> None:
            try:
                self.refresh_sync()
            finally:
                with self._lock:
                    self._refreshing = False
                if callable(self._on_change):
                    try:
                        self._on_change()
                    except Exception:
                        pass

        threading.Thread(target=worker, daemon=True, name="noca-refresh").start()

    # -- install & controller lifecycle --------------------------------------

    def install_async(self) -> dict:
        with self._lock:
            if self._installing:
                return self.snapshot()
            self._installing = True
            self._install_error = ""
            self._install_status = f"Preparing NOCA {NOCA_VERSION}…"
            self._revision += 1

        def set_status(text: str) -> None:
            with self._lock:
                self._install_status = text
                self._revision += 1

        def worker() -> None:
            try:
                key = platform_key()
                if key is None:
                    raise RuntimeError("NOCA prebuilt controllers support Apple silicon macOS and x64 Windows.")
                self.root.mkdir(parents=True, exist_ok=True)
                if not self.controllers_installed:
                    asset_name, expected_sha = CONTROLLER_ASSETS[key]
                    set_status(f"Downloading {asset_name}…")
                    archive = self.root / asset_name
                    url = f"{NOCA_RELEASE_BASE}/{asset_name}"
                    urllib.request.urlretrieve(url, archive)
                    set_status("Verifying checksum…")
                    verify_sha256(archive, expected_sha)
                    set_status("Extracting controllers…")
                    staging = self.root / ".controllers-tmp"
                    if staging.exists():
                        shutil.rmtree(staging)
                    _extract_archive(archive, staging)
                    if self.controllers_dir.exists():
                        shutil.rmtree(self.controllers_dir)
                    staging.rename(self.controllers_dir)
                    archive.unlink(missing_ok=True)
                write_controller_env(self.controllers_dir, self.creds_dir)
                if not self.agent_installed:
                    uv = shutil.which("uv")
                    if not uv:
                        raise RuntimeError("uv is required to install noca-agent.")
                    set_status(f"Cloning noca-agent {NOCA_VERSION}…")
                    src = self.root / "src"
                    if src.exists():
                        shutil.rmtree(src)
                    subprocess.run(
                        [
                            "git", "clone", "--depth", "1", "--branch", NOCA_VERSION,
                            "--filter=blob:none", "--sparse", NOCA_REPO_URL, str(src),
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    subprocess.run(
                        ["git", "sparse-checkout", "set", "agent"],
                        cwd=src,
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    set_status("Installing noca-agent in isolated environment…")
                    agent_src = src / "agent"
                    subprocess.run(
                        [uv, "sync", "--locked", "--no-dev"],
                        cwd=agent_src,
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    if self.agent_dir.exists():
                        shutil.rmtree(self.agent_dir)
                    agent_src.rename(self.agent_dir)
                    shutil.rmtree(src, ignore_errors=True)
                set_status("Ready")
                self.refresh_sync()
            except Exception as exc:
                with self._lock:
                    self._install_error = str(exc)
                    self._install_status = ""
                    self._revision += 1
            finally:
                with self._lock:
                    self._installing = False
                    self._revision += 1
                if callable(self._on_change):
                    try:
                        self._on_change()
                    except Exception:
                        pass

        threading.Thread(target=worker, daemon=True, name="noca-install").start()
        return self.snapshot()

    def start_services(self) -> dict:
        if not self.controllers_installed:
            raise RuntimeError(f"NOCA {NOCA_VERSION} controllers are not installed yet.")
        write_controller_env(self.controllers_dir, self.creds_dir)
        if sys.platform == "darwin":
            runner = self.controllers_dir / "run_macos.sh"
            subprocess.run([str(runner), "start"], cwd=self.controllers_dir, check=True,
                           capture_output=True, text=True, timeout=60)
        elif sys.platform == "win32":
            runner = self.controllers_dir / "run_executables.bat"
            if runner.is_file():
                subprocess.Popen(
                    [str(runner)],
                    cwd=self.controllers_dir,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        else:
            raise RuntimeError("NOCA controllers are supported on macOS and Windows.")
        self._services_started_by_flow = True
        return self.refresh_sync()

    def stop_services(self) -> dict:
        if sys.platform == "darwin":
            runner = self.controllers_dir / "run_macos.sh"
            if runner.is_file():
                subprocess.run([str(runner), "stop"], cwd=self.controllers_dir, check=False,
                               capture_output=True, text=True, timeout=30)
        self._services_started_by_flow = False
        return self.refresh_sync()

    def open_privacy(self, target: str) -> dict:
        """Open Finder on `computer_controller` or macOS Privacy & Security panes."""
        if target not in ("reveal", "accessibility", "screen"):
            raise ValueError("Unknown privacy target.")
        if sys.platform == "darwin":
            cmds = {
                "reveal": ["/usr/bin/open", "-R", str(self.computer_binary)],
                "accessibility": [
                    "/usr/bin/open",
                    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
                ],
                "screen": [
                    "/usr/bin/open",
                    "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
                ],
            }
            subprocess.Popen(cmds[target])
        return self.snapshot()

    # -- task runner subprocess ----------------------------------------------

    def _run_cli(self, args: list[str], token: str) -> dict:
        env = {
            **os.environ,
            "NOCA_AGENT_SERVICES__AUTH_TOKEN": token,
            "PYDANTIC_AI_NO_BANNER": "1",
        }
        if (self.runtime_dir / "sitecustomize.py").is_file():
            existing_pp = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = (
                f"{self.runtime_dir}{os.pathsep}{existing_pp}"
                if existing_pp
                else str(self.runtime_dir)
            )
            env["FLOW_NOCA_MAX_IMAGE_WIDTH"] = str(DEFAULT_MAX_IMAGE_WIDTH)
            env["FLOW_NOCA_IMAGE_JPEG_QUALITY"] = str(DEFAULT_IMAGE_JPEG_QUALITY)
        if self.skills_dir.is_dir():
            env["NOCA_SKILLS_DIR"] = str(self.skills_dir)
        kwargs: dict = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            [str(self.agent_bin), "--config", str(self.config_path), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            **kwargs,
        )
        with self._lock:
            self._active_proc = proc
        try:
            stdout, stderr = proc.communicate(timeout=300)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise RuntimeError("NOCA agent timed out after 300 seconds.")
        finally:
            with self._lock:
                if self._active_proc is proc:
                    self._active_proc = None
        raw = (stdout or "").strip()
        if not raw:
            err = (stderr or "").strip() or f"exit code {proc.returncode}"
            raise RuntimeError(f"noca-agent failed: {err}")
        return json.loads(raw.splitlines()[-1])

    def _apply_response(self, task_id: str, resp: dict, *, auto_approve_run: bool) -> dict | None:
        """Update `_task` from a `noca-agent` JSON response; return pending approval dict if auto-approving."""
        data = resp.get("data") or {}
        if not resp.get("ok"):
            err = (resp.get("error") or {}).get("message") or "NOCA task failed."
            with self._lock:
                self._task = {
                    **(self._task or {"task_id": task_id, "query": "", "started_at": time.monotonic()}),
                    "status": "failed",
                    "error": err,
                    "conclusion": err,
                    "pending_request": None,
                    "auto_approve_run": auto_approve_run,
                    "finished_at": time.monotonic(),
                }
                self._revision += 1
            return None

        status = str(data.get("status") or "unknown")
        used = int(data.get("used_requests") or 0)
        final = data.get("final") or {}
        conclusion = str(final.get("conclusion") or "").strip()
        pending_list = [r for r in (data.get("requests") or []) if r.get("status") == "pending"]
        pending_request = None
        if status == "awaiting_input" and pending_list:
            req = pending_list[0]
            payload = req.get("payload") or {}
            approvals = payload.get("approvals") or []
            if approvals:
                title, detail = format_approval_summary(approvals)
                pending_request = {
                    "id": str(req.get("id") or ""),
                    "kind": "approval",
                    "title": title,
                    "detail": detail,
                    "question": str(payload.get("question") or "Approve or deny this action."),
                    "approvals": approvals,
                }
                if auto_approve_run:
                    return pending_request
            else:
                pending_request = {
                    "id": str(req.get("id") or ""),
                    "kind": "question",
                    "title": "NOCA needs your input",
                    "detail": str(payload.get("question") or "Reply to continue."),
                    "question": str(payload.get("question") or "Reply to continue."),
                    "approvals": [],
                }

        with self._lock:
            prev = self._task or {"task_id": task_id, "query": "", "started_at": time.monotonic()}
            services = self._services
            if status == "failed" and services.get("computer_up") and not services.get("computer_ready"):
                if PERMISSION_HINT.strip() not in conclusion:
                    conclusion = f"{conclusion}{PERMISSION_HINT}".strip()
            self._task = {
                **prev,
                "status": status,
                "used_requests": used,
                "step_label": _extract_step_label(data),
                "conclusion": conclusion,
                "error": conclusion if status == "failed" else "",
                "pending_request": pending_request,
                "auto_approve_run": auto_approve_run,
                "finished_at": time.monotonic() if status in TERMINAL_STATES else None,
            }
            self._revision += 1
        return None

    def _apply_progress_snapshot(self, task_id: str, resp: dict) -> None:
        if not resp.get("ok"):
            return
        data = resp.get("data") or {}
        status = str(data.get("status") or "")
        if status not in ("planning", "running"):
            return
        used = int(data.get("used_requests") or 0)
        step = _extract_step_label(data)
        if not step:
            step = "Planning…" if status == "planning" else "Working…"
        if used > 0:
            unit = "req" if used == 1 else "reqs"
            label = f"{step} ({used} {unit})"
        else:
            label = step
        changed = False
        with self._lock:
            task = self._task
            if (
                task
                and task.get("task_id") == task_id
                and task.get("status") in ("planning", "running")
                and (task.get("step_label") != label or task.get("used_requests") != used)
            ):
                task["status"] = status
                task["used_requests"] = used
                task["step_label"] = label
                self._revision += 1
                changed = True
        if changed and callable(self._on_change):
            try:
                self._on_change()
            except Exception:
                pass

    def _poll_task_progress(self, task_id: str, done_event: threading.Event, token: str) -> None:
        env = {
            **os.environ,
            "NOCA_AGENT_SERVICES__AUTH_TOKEN": token,
            "PYDANTIC_AI_NO_BANNER": "1",
        }
        kwargs: dict = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        while not done_event.wait(2.0):
            if self._stop_event.is_set():
                return
            try:
                proc = subprocess.run(
                    [str(self.agent_bin), "--config", str(self.config_path), "status", "--task-id", task_id],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=5.0,
                    check=False,
                    **kwargs,
                )
                raw = (proc.stdout or "").strip()
                if not raw:
                    continue
                self._apply_progress_snapshot(task_id, json.loads(raw.splitlines()[-1]))
            except Exception:
                continue

    def _spawn_loop(self, task_id: str, initial_args: list[str], *, auto_approve_run: bool) -> None:
        def worker() -> None:
            approvals_done = 0
            try:
                token = self.token_path.read_text(encoding="utf-8").strip()
                args = initial_args
                while not self._stop_event.is_set():
                    poll_done = threading.Event()
                    poller = threading.Thread(
                        target=self._poll_task_progress,
                        args=(task_id, poll_done, token),
                        daemon=True,
                        name=f"noca-poll-{task_id}",
                    )
                    poller.start()
                    try:
                        resp = self._run_cli(args, token)
                    finally:
                        poll_done.set()
                    if self._stop_event.is_set():
                        return
                    with self._lock:
                        effective_auto = bool((self._task or {}).get("auto_approve_run", auto_approve_run))
                    auto_req = self._apply_response(task_id, resp, auto_approve_run=effective_auto)
                    if auto_req is None:
                        return
                    if approvals_done >= MAX_AUTO_APPROVALS:
                        with self._lock:
                            if self._task:
                                self._task["pending_request"] = auto_req
                                self._task["auto_approve_run"] = False
                                self._revision += 1
                        return
                    approvals_done += 1
                    with self._lock:
                        if self._task:
                            self._task["status"] = "running"
                            self._task["step_label"] = f"Auto-approved · {auto_req['title']}"
                            self._task["pending_request"] = None
                            self._revision += 1
                    if callable(self._on_change):
                        try:
                            self._on_change()
                        except Exception:
                            pass
                    self._run_cli(
                        ["respond", "--task-id", task_id, "--request-id", auto_req["id"], "--decision", "approve"],
                        token,
                    )
                    if self._stop_event.is_set():
                        return
                    args = ["resume", "--task-id", task_id]
            except Exception as exc:
                if self._stop_event.is_set():
                    return
                with self._lock:
                    prev = self._task or {"task_id": task_id, "query": "", "started_at": time.monotonic()}
                    self._task = {
                        **prev,
                        "status": "failed",
                        "error": str(exc),
                        "conclusion": str(exc),
                        "pending_request": None,
                        "finished_at": time.monotonic(),
                    }
                    self._revision += 1
            finally:
                if callable(self._on_change):
                    try:
                        self._on_change()
                    except Exception:
                        pass

        threading.Thread(target=worker, daemon=True, name=f"noca-{task_id}").start()

    # -- public task controls ------------------------------------------------

    def _set_task_step(self, task_id: str, label: str) -> None:
        with self._lock:
            if self._task and self._task.get("task_id") == task_id and self._task.get("status") in ACTIVE_STATES:
                self._task["step_label"] = label
                self._revision += 1
        if callable(self._on_change):
            try:
                self._on_change()
            except Exception:
                pass

    def _fail_task(self, task_id: str, message: str) -> None:
        with self._lock:
            if self._task and self._task.get("task_id") == task_id:
                self._task["status"] = "failed"
                self._task["error"] = message
                self._task["conclusion"] = message
                self._task["pending_request"] = None
                self._task["finished_at"] = time.monotonic()
                self._revision += 1
        if callable(self._on_change):
            try:
                self._on_change()
            except Exception:
                pass

    def start_task(self, query: str, *, auto_approve: bool | None = None) -> dict:
        text = (query or "").strip()
        if not text:
            raise ValueError("Say or type a task first.")
        with self._lock:
            if self._task and self._task.get("status") in ACTIVE_STATES:
                raise RuntimeError("A computer task is already running.")
        if not self.installed:
            raise RuntimeError(f"Install NOCA {NOCA_VERSION} in Settings → Agents & Models first.")
        effective_auto = self.auto_approve if auto_approve is None else bool(auto_approve)
        task_id = f"flow-{uuid.uuid4().hex[:8]}"
        self._stop_event.clear()
        with self._lock:
            self._task = {
                "task_id": task_id,
                "query": text,
                "model_label": "",
                "status": "planning",
                "used_requests": 0,
                "step_label": "Preparing…",
                "conclusion": "",
                "error": "",
                "pending_request": None,
                "auto_approve_run": effective_auto,
                "started_at": time.monotonic(),
                "finished_at": None,
            }
            self._revision += 1

        def prepare_and_run() -> None:
            try:
                model = detect_model(self.endpoint, self.selected_model, timeout=0.6)
                if self._stop_event.is_set():
                    return
                if model is None:
                    self._fail_task(
                        task_id,
                        "No local model server found. Start Splash, Ollama, or LM Studio, or pick one in Settings → Agents & Models.",
                    )
                    return
                with self._lock:
                    self._model = model
                    if self._task and self._task.get("task_id") == task_id:
                        self._task["model_label"] = _short_model_label(model["id"])
                        self._revision += 1
                services = self._probe_services(timeout=0.45)
                if self._stop_event.is_set():
                    return
                if not (services["terminal_ready"] and services["browser_ready"]):
                    self._set_task_step(task_id, "Starting local services…")
                    self.start_services()
                    services = self._probe_services(timeout=0.6)
                    if self._stop_event.is_set():
                        return
                with self._lock:
                    self._services = services
                    self._last_refresh = time.monotonic()
                ensure_creds(self.creds_dir)
                write_agent_config(self.config_path, self.state_dir, self.ca_path, model)
                write_runtime_shims(self.runtime_dir)
                write_skills(self.skills_dir)
                self._set_task_step(task_id, "Planning…")
                args = ["run", "--task-id", task_id, "--mode", "sequential", "--query", text]
                if effective_auto:
                    args.append("--approve-tools")
                self._spawn_loop(task_id, args, auto_approve_run=effective_auto)
            except Exception as exc:
                if not self._stop_event.is_set():
                    self._fail_task(task_id, str(exc))

        threading.Thread(target=prepare_and_run, daemon=True, name=f"noca-prep-{task_id}").start()
        return self.snapshot()

    def approve(self, request_id: str, *, approve_all: bool = False) -> dict:
        with self._lock:
            task = self._task
            if not task or task.get("status") != "awaiting_input":
                return self.snapshot()
            task_id = task["task_id"]
            if approve_all:
                task["auto_approve_run"] = True
            auto_run = bool(task.get("auto_approve_run"))
            task["status"] = "running"
            task["step_label"] = "Continuing…" if not approve_all else "Auto-approving rest of task…"
            task["pending_request"] = None
            self._revision += 1
        self._stop_event.clear()
        self._spawn_respond_and_resume(
            task_id,
            ["respond", "--task-id", task_id, "--request-id", request_id, "--decision", "approve"],
            auto_approve_run=auto_run,
        )
        return self.snapshot()

    def deny(self, request_id: str) -> dict:
        with self._lock:
            task = self._task
            if not task or task.get("status") != "awaiting_input":
                return self.snapshot()
            task_id = task["task_id"]
            auto_run = bool(task.get("auto_approve_run"))
            task["status"] = "running"
            task["step_label"] = "Denied — replanning…"
            task["pending_request"] = None
            self._revision += 1
        self._stop_event.clear()
        self._spawn_respond_and_resume(
            task_id,
            ["respond", "--task-id", task_id, "--request-id", request_id, "--decision", "deny"],
            auto_approve_run=auto_run,
        )
        return self.snapshot()

    def answer(self, request_id: str, text: str) -> dict:
        reply = (text or "").strip()
        if not reply:
            return self.snapshot()
        with self._lock:
            task = self._task
            if not task or task.get("status") != "awaiting_input":
                return self.snapshot()
            task_id = task["task_id"]
            auto_run = bool(task.get("auto_approve_run"))
            task["status"] = "running"
            task["step_label"] = "Continuing with your reply…"
            task["pending_request"] = None
            self._revision += 1
        self._stop_event.clear()
        self._spawn_respond_and_resume(
            task_id,
            ["respond", "--task-id", task_id, "--request-id", request_id, "--answer", reply],
            auto_approve_run=auto_run,
        )
        return self.snapshot()

    def _spawn_respond_and_resume(self, task_id: str, respond_args: list[str], *, auto_approve_run: bool) -> None:
        def starter() -> None:
            try:
                token = self.token_path.read_text(encoding="utf-8").strip()
                self._run_cli(respond_args, token)
                if self._stop_event.is_set():
                    return
                self._spawn_loop(task_id, ["resume", "--task-id", task_id], auto_approve_run=auto_approve_run)
            except Exception as exc:
                if self._stop_event.is_set():
                    return
                with self._lock:
                    if self._task and self._task.get("task_id") == task_id:
                        self._task["status"] = "failed"
                        self._task["error"] = str(exc)
                        self._task["conclusion"] = str(exc)
                        self._task["pending_request"] = None
                        self._task["finished_at"] = time.monotonic()
                        self._revision += 1
                if callable(self._on_change):
                    try:
                        self._on_change()
                    except Exception:
                        pass

        threading.Thread(target=starter, daemon=True, name=f"noca-resp-{task_id}").start()

    def stop_task(self) -> dict:
        self._stop_event.set()
        with self._lock:
            task = self._task
            proc = self._active_proc
            task_id = task["task_id"] if task else ""
            if task and task.get("status") in ACTIVE_STATES:
                task["status"] = "stopped"
                task["step_label"] = "Stopped"
                task["conclusion"] = "Task stopped."
                task["pending_request"] = None
                task["finished_at"] = time.monotonic()
                self._revision += 1
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        if task_id and self.agent_installed and self.token_path.is_file() and self.config_path.is_file():
            def remote_stop() -> None:
                try:
                    token = self.token_path.read_text(encoding="utf-8").strip()
                    self._run_cli(["stop", "--task-id", task_id], token)
                except Exception:
                    pass

            threading.Thread(target=remote_stop, daemon=True, name=f"noca-stop-{task_id}").start()
        return self.snapshot()

    def clear_task(self) -> dict:
        with self._lock:
            if self._task and self._task.get("status") in TERMINAL_STATES:
                self._task = None
                self._revision += 1
        return self.snapshot()

    def mark_spoken(self, task_id: str) -> bool:
        with self._lock:
            if not task_id or self._spoken_task_id == task_id:
                return False
            self._spoken_task_id = task_id
            return True

    def snapshot(self) -> dict:
        with self._lock:
            model = dict(self._model) if self._model else None
            models = [dict(m) for m in self._models]
            services = dict(self._services)
            task = dict(self._task) if self._task else None
            if model:
                model["label"] = _short_model_label(model["id"])
            return {
                "revision": self._revision,
                "version": NOCA_VERSION,
                "supported": platform_key() is not None,
                "enabled": self.enabled,
                "auto_approve": self.auto_approve,
                "talkback": self.talkback,
                "endpoint": self.endpoint,
                "selected_model": self.selected_model,
                "installed": self.installed,
                "controllers_installed": self.controllers_installed,
                "agent_installed": self.agent_installed,
                "installing": self._installing,
                "install_status": self._install_status,
                "install_error": self._install_error,
                "model": model,
                "models": models,
                "services": services,
                "computer_binary": str(self.computer_binary),
                "busy": bool(task and task.get("status") in ACTIVE_STATES),
                "task": task,
            }

    def close(self) -> None:
        self.stop_task()
        if self._services_started_by_flow:
            try:
                self.stop_services()
            except Exception:
                pass
