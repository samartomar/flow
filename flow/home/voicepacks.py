"""Better voices, added from Flow Home (decisions.md 2026-09-23, "Better voices from Flow
Home").

Every voice Windows lets a program use is the 2013 generation, and installing Windows
voices does not change that — `speak.installed_voices` carries the measurement. Two
engines do: **Piper**, which speaks on this PC, and **the Microsoft natural voices**, the
family Narrator's Ava, Guy and Sonia come from, reached over Microsoft's speech service.
Both were extras somebody installed from a terminal. Models ▸ Better voices adds them with
a press:

- **The engine** — `piper-tts` or `edge-tts`, installed into the environment this Flow
  runs from, at the exact versions `uv.lock` resolved for the `voice` and `edge`
  extras: `uv pip install` when uv is here, `python -m pip` when pip is, and neither in the
  Windows download, which ships both engines instead of installing them. The default
  install still declares three dependencies (R16): an engine arrives when somebody asks.
- **Piper's voices** — eight English voices from Piper's own catalogue, fetched into
  `~/.flow/voices/` with progress and checked against the catalogue's MD5 before they are
  used, as a speech model is fetched on the same page.

**Nothing here changes the voice Flow speaks with.** Adding the Microsoft voices lists
them; choosing one — which is what sends an answer's text to Microsoft — is still a
choice made in the list above, as it always was (`flow/edge.py`).
"""

from __future__ import annotations

import hashlib
import hmac
import importlib
import importlib.util
import os
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .. import fs_safe
from .models import human

#: The two engines, by the name the page and the voice list use. `spec` is the extra's own
#: requirement in `pyproject.toml` (a test holds them equal), `module` what has to import
#: for the engine to be there, `size` what the install fetches, measured 2026-09-23 on
#: PyPI for piper-tts 1.8.0, the version pinned below: its
#: Windows wheel is 34.1 MB (onnxruntime, which it runs on,
#: ships with Flow); edge-tts and aiohttp with its eight small
#: dependencies are about 2 MB.
#:
#: The number after `>=` is also the oldest copy that works, and `outdated` reads it: an
#: engine already here but below it is offered an update instead of being called "Added".
#: That is not hypothetical. Microsoft's speech service began refusing edge-tts 7.2.8 and
#: older around 2026-10-10 (measured 2026-11-23 from this repository: 7.2.8 is answered
#: HTTP 403 on the handshake, 7.3.1 speaks; the voice *list* still loads on both, which
#: is how a Natural voice could be chosen and say nothing). Every Flow that had added
#: the Microsoft voices before then held a copy that could not speak and said "Added".
#: `old` is what the page says about a copy below the floor.
#:
#: `pin` is what is actually installed: the exact version `uv.lock` resolved for that
#: extra (a test holds them equal). The range alone let a press of "Add" fetch whatever
#: PyPI served that minute — the newest upload, which is the one most likely to be a
#: hijacked account (`exclude-newer` in pyproject.toml makes the same argument for the
#: lock). Pinned here rather than read out of `uv.lock` at install time, because the
#: documented install is `uv tool install git+…`, and that wheel carries no lock to read:
#: a constant works for a checkout and an installed tool alike. Only the engine itself is
#: exact; what it depends on is resolved by the installer, as `uv tool install` does.
ENGINES = {
    "piper": {"spec": "piper-tts>=1.6", "pin": "piper-tts==1.8.0", "module": "piper",
              "extra": "voice", "size": 34_119_688,
              "old": "This copy of Piper is older than this Flow can use."},
    "edge": {"spec": "edge-tts>=7.3", "pin": "edge-tts==7.3.1", "module": "edge_tts",
             "extra": "edge", "size": 2_000_000,
             "old": "Microsoft's voice service no longer answers this copy of its "
                    "voices, so they are silent."},
}

#: Engines whose update is picked up without a restart: pure Python, and imported by
#: Flow at the moment of use (`flow/edge.py` imports `edge_tts` inside each call), so
#: dropping the loaded copy is enough for the next reply to load the new one. Piper is
#: not here: it holds a model and native code, and a second copy of those in one process
#: is not something to find out about in the middle of an answer.
RELOADS = frozenset({"edge"})

#: Hash-pinned requirements manifests generated from `uv.lock` for the optional voice engines.
LOCKED_REQUIREMENTS = {
    "piper-tts==1.8.0": Path(__file__).resolve().parent.parent / "voice-requirements.txt",
    "edge-tts==7.3.1": Path(__file__).resolve().parent.parent / "edge-requirements.txt",
}

_INSTALLER_ENV_KEYS = (
    "PATH", "HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR",
    "LANG", "LC_ALL", "UV_CACHE_DIR", "PIP_CACHE_DIR", "SSL_CERT_FILE",
    "SYSTEMROOT", "COMSPEC", "WINDIR", "LOCALAPPDATA", "APPDATA", "PATHEXT",
)
_PROXY_ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
_NO_PROXY_ENV_KEYS = ("NO_PROXY", "no_proxy")

#: How long an install may take before it is given up on. A slow connection and a cold
#: uv cache are minutes, not hours.
INSTALL_TIMEOUT_SEC = 600

#: Where Piper's voices come from: its own repository, at the tag the catalogue below was
#: read from, so a later reshuffle upstream cannot change what a name downloads.
#: `HF_ENDPOINT` is honoured, as for the speech models ("Without HuggingFace", the guide).
PIPER_REPO = "rhasspy/piper-voices"
PIPER_REVISION = "v1.0.0"

#: Listen before you download — Piper's own page of samples, one per voice.
PIPER_SAMPLES = "https://rhasspy.github.io/piper-samples/"


@dataclass(frozen=True)
class PiperVoice:
    """One voice from Piper's catalogue, as `voices.json` at `PIPER_REVISION` has it."""

    key: str       # the file stem, and so `Voice.name` after "Piper "
    path: str      # the .onnx under the repository
    accent: str
    quality: str
    size: int      # bytes of the .onnx
    md5: str       # of the .onnx
    json_md5: str  # of the .onnx.json sidecar
    sha256: str = ""
    json_sha256: str = ""

    @property
    def label(self) -> str:
        name = self.key.split("-")[1].replace("_", " ").title()
        return f"{name} - {self.accent}, {self.quality} quality"


#: Eight single-speaker English voices, British and American, high quality first. Read
#: from `voices.json` at `PIPER_REVISION` on 2026-09-23. No genders: Piper's catalogue
#: states none, and `piper._gender` explains why Flow does not read one off a name — the
#: samples page is where to hear them.
CATALOG = (
    PiperVoice("en_GB-cori-high", "en/en_GB/cori/high/en_GB-cori-high.onnx",
               "British", "high", 114_219_352,
               "3474a80133d9a03e6870d2ac42c18806", "0f7d42e77a99193006aa34a34442f5e0"),
    PiperVoice("en_US-lessac-high", "en/en_US/lessac/high/en_US-lessac-high.onnx",
               "American", "high", 113_895_201,
               "99d1f6181a7f5ccbe3f117ba8ce63c93", "02e8e364c86b5d3b75e81704b0369856"),
    PiperVoice("en_US-ryan-high", "en/en_US/ryan/high/en_US-ryan-high.onnx",
               "American", "high", 120_786_792,
               "5d879a17bddf5007f76655b445ba78b4", "444ff9d6c17218a0eb1d12a20559d869"),
    PiperVoice("en_GB-alan-medium", "en/en_GB/alan/medium/en_GB-alan-medium.onnx",
               "British", "medium", 63_201_294,
               "8f6b35eeb8ef6269021c6cb6d2414c9b", "b11d9afd0a8f5372c42a52fbd6e021d4"),
    PiperVoice("en_GB-jenny_dioco-medium",
               "en/en_GB/jenny_dioco/medium/en_GB-jenny_dioco-medium.onnx",
               "British", "medium", 63_201_294,
               "d08f2f7edf0c858275a7eca74ff2a9e4", "e999a9c0aa535fb42e43b04cebcd65d2"),
    PiperVoice("en_GB-northern_english_male-medium",
               "en/en_GB/northern_english_male/medium/"
               "en_GB-northern_english_male-medium.onnx",
               "Northern English", "medium", 63_201_294,
               "4c9a9735bfb76ad67c8b31b23d6840a0", "0ce3f61a9604616ed475c921fdeedb1a"),
    PiperVoice("en_US-amy-medium", "en/en_US/amy/medium/en_US-amy-medium.onnx",
               "American", "medium", 63_201_294,
               "778d28aeb95fcdf8a882344d9df142fc", "7f37dadb26340c90ebc8088e0b252310"),
    PiperVoice("en_US-hfc_male-medium",
               "en/en_US/hfc_male/medium/en_US-hfc_male-medium.onnx",
               "American", "medium", 63_201_294,
               "cd2fda1933f0653d3ddc85e5f30ebdd2", "9b4849dbc1e72f35de7391528dea60d9"),
)
BY_KEY = {v.key: v for v in CATALOG}

#: Bytes read per step of a download, and how long one read may wait.
CHUNK = 1 << 20
READ_TIMEOUT_SEC = 30
SIDECAR_MAX_BYTES = 1 << 20
_ORIG_URLOPEN = urllib.request.urlopen


def _url_allowed(url: str, *, allow_local_http: bool = False) -> bool:
    parsed = urllib.parse.urlsplit(url)
    if not parsed.netloc or parsed.username or parsed.password:
        return False
    scheme = parsed.scheme.lower()
    if scheme == "https":
        return True
    return allow_local_http and scheme == "http" and (parsed.hostname or "").lower() == "127.0.0.1"


def _hf_endpoint(*, allow_local_http: bool = False) -> str:
    raw = (os.environ.get("HF_ENDPOINT") or "https://huggingface.co").strip().rstrip("/")
    if not _url_allowed(raw, allow_local_http=allow_local_http):
        raise ValueError("HF_ENDPOINT must start with https://")
    return raw


def _redirect_host_allowed(host: str, *, origin_host: str = "") -> bool:
    h = (host or "").rstrip(".").lower()
    if not h:
        return False
    if origin_host and h == origin_host.rstrip(".").lower():
        return True
    return h == "huggingface.co" or h.endswith(".huggingface.co") or h.endswith(".hf.co")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block redirects away from HTTPS or trusted Hugging Face / origin hosts."""

    def __init__(self, *, allow_local_http: bool = False, origin_host: str = "") -> None:
        self._allow_local_http = allow_local_http
        self._origin_host = origin_host

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        origin_host = self._origin_host or (urllib.parse.urlsplit(req.full_url).hostname or "")
        target_host = urllib.parse.urlsplit(target).hostname or ""
        if not _url_allowed(target, allow_local_http=self._allow_local_http) or not _redirect_host_allowed(
                target_host, origin_host=origin_host):
            raise urllib.error.HTTPError(
                target, code,
                f"blocked untrusted redirect to {urllib.parse.urlsplit(target).scheme}://{target_host}",
                headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _safe_fetch(url: str, *, allow_local_http: bool = False):
    if not _url_allowed(url, allow_local_http=allow_local_http):
        raise ValueError("voice download URL must use https://")
    origin_host = urllib.parse.urlsplit(url).hostname or ""
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        response = urllib.request.urlopen(url, timeout=READ_TIMEOUT_SEC)
    else:
        opener = urllib.request.build_opener(
            _SafeRedirectHandler(allow_local_http=allow_local_http, origin_host=origin_host))
        response = opener.open(url, timeout=READ_TIMEOUT_SEC)
    final_url = response.geturl() if hasattr(response, "geturl") else ""
    if isinstance(final_url, str) and final_url:
        final_host = urllib.parse.urlsplit(final_url).hostname or ""
        if not _url_allowed(final_url, allow_local_http=allow_local_http) or not _redirect_host_allowed(
                final_host, origin_host=origin_host):
            response.close()
            raise ValueError("blocked untrusted redirect during voice download")
    return response


def voices_dir() -> Path:
    """Where Piper's voices live — `piper.VOICES_DIR`, read when asked so a test can move
    it."""
    from .. import piper

    return piper.VOICES_DIR


def importable(module: str) -> bool:
    """Whether `module` would import now. Cheap: no import happens."""
    importlib.invalidate_caches()
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def installed_version(package: str) -> str:
    """The version of `package` on this PC's disk now, or "" when it cannot be read."""
    import importlib.metadata

    importlib.invalidate_caches()
    try:
        return importlib.metadata.version(package)
    except Exception:
        return ""


def _numbers(version: str) -> tuple[int, ...] | None:
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return None


def too_old(have: str, floor: str) -> bool:
    """Whether version `have` is below `floor`. False when either cannot be read as
    numbers: a version Flow cannot compare is left alone, never called old."""
    a, b = _numbers(have), _numbers(floor)
    return a is not None and b is not None and a < b


def _forget(module: str) -> None:
    """Drop a loaded engine, so its next use imports what was just installed."""
    for name in [n for n in sys.modules if n == module or n.startswith(module + ".")]:
        sys.modules.pop(name, None)
    importlib.invalidate_caches()


def _scrubbed_installer_env() -> dict[str, str]:
    """Build a minimal environment for package installs without leaking user secrets."""
    env = {k: os.environ[k] for k in _INSTALLER_ENV_KEYS if k in os.environ}
    for key in _NO_PROXY_ENV_KEYS:
        if key in os.environ:
            env[key] = os.environ[key]
    for key in _PROXY_ENV_KEYS:
        val = os.environ.get(key)
        if not val:
            continue
        parsed = urllib.parse.urlsplit(val)
        if not parsed.username and not parsed.password:
            env[key] = val
    return env


def installer(spec: str) -> tuple[list[str] | None, str]:
    """The command that installs `spec` into this Flow's own environment, or None and why
    not.

    uv first — `uv run` puts its own path in `UV`, and PATH has it on every machine that
    installed Flow with it — then pip, if the environment has one (a uv environment does
    not). When `spec` matches a committed lock-derived requirements manifest, enforce
    `--require-hashes` and `--only-binary :all:`. A built download cannot install anything
    into itself, which is why it ships both engines; one that is missing an engine was
    built without it.
    """
    if getattr(sys, "frozen", False):
        return None, "this download of Flow cannot add packages - it ships both engines"
    from ..refine import trusted

    def _trusted_uv(candidate: str | None) -> str | None:
        path = trusted(candidate) if candidate else None
        if not path:
            return None
        if fs_safe.is_link(path):
            try:
                return str(fs_safe.verify_owned_executable(
                    path, allow_symlinks=True, allow_homebrew=True))
            except OSError:
                return None
        return path

    uv = _trusted_uv(os.environ.get("UV"))
    if not uv:
        uv = _trusted_uv(_which("uv"))
    req = LOCKED_REQUIREMENTS.get(spec)
    use_locked = req is not None and req.is_file() and not fs_safe.is_link(req)
    if uv:
        if use_locked:
            return [uv, "pip", "install", "--no-config", "--python", sys.executable,
                    "--require-hashes", "--only-binary", ":all:", "-r", str(req)], ""
        return [uv, "pip", "install", "--no-config", "--python", sys.executable,
                "--only-binary", ":all:", spec], ""
    if importable("pip"):
        if use_locked:
            return [sys.executable, "-m", "pip", "install", "--isolated",
                    "--require-hashes", "--only-binary", ":all:", "-r", str(req)], ""
        return [sys.executable, "-m", "pip", "install", "--isolated",
                "--only-binary", ":all:", spec], ""
    return None, f"neither uv nor pip is here to install with - run: uv pip install \"{spec}\""


def _which(name: str) -> str | None:
    """`shutil.which`, on the PATH an agent CLI is looked for on when Flow runs on a Mac.

    A Flow started from Finder has launchd's PATH, and `uv` lives where the agent CLIs do
    (`~/.local/bin` from its installer, `/opt/homebrew/bin` from Homebrew) - so the same
    widening `refine.search_path` explains. Unchanged everywhere else.
    """
    if sys.platform == "darwin":
        from ..refine import search_path

        return shutil.which(name, path=search_path())
    return shutil.which(name)


@dataclass
class Job:
    """One engine install or one voice download, as the page shows it."""

    state: str = "running"  # running | done | failed | cancelled
    done: int = 0
    total: int = 0
    error: str = ""
    cancel: threading.Event = field(default_factory=threading.Event)

    def public(self) -> dict:
        return {"state": self.state, "done": self.done, "total": self.total,
                "error": self.error}


class Cancelled(Exception):
    pass


class VoicePacks:
    """The Better voices card: the two engines, and Piper's catalogue."""

    def __init__(self, session=None, *, run=subprocess.run, fetch=None,
                 allow_local_http: bool = False) -> None:
        self.session = session
        #: The subprocess runner and the URL opener, replaceable so the suite can say what
        #: an install or a download did without doing either.
        self._run = run
        self._allow_local_http = allow_local_http
        self._fetch = fetch or (lambda url: _safe_fetch(
            url, allow_local_http=self._allow_local_http))
        self._engines: dict[str, Job] = {}
        self._voices: dict[str, Job] = {}
        self._lock = threading.Lock()

    # The machine, asked through these three so the demo can stand in for it — its "Add
    # Piper" must not install anything into the environment it is running from.

    def _importable(self, module: str) -> bool:
        return importable(module)

    def _installer(self, spec: str) -> tuple[list[str] | None, str]:
        return installer(spec)

    def _folder(self) -> Path:
        return voices_dir()

    def _version(self, package: str) -> str:
        return installed_version(package)

    def _loaded(self, module: str) -> bool:
        return module in sys.modules

    # -- the engines -----------------------------------------------------------------

    def outdated(self, engine: str) -> bool:
        """Whether `engine` is here but older than the oldest copy that works."""
        about = ENGINES[engine]
        package, floor = about["spec"].split(">=")
        return self._importable(about["module"]) and too_old(self._version(package), floor)

    def install(self, engine: str) -> Job:
        """Install `engine` - or update it, which is the same command - or return the
        install already running."""
        if engine not in ENGINES:
            raise ValueError(f"no engine called {engine}")
        with self._lock:
            job = self._engines.get(engine)
            if job is not None and job.state == "running":
                return job
            job = self._engines[engine] = Job(total=ENGINES[engine]["size"])
        threading.Thread(target=self._install, args=(engine, job), daemon=True,
                         name=f"install-{engine}").start()
        return job

    def _set_job(self, job: Job, *, state: str | None = None,
                 error: str | None = None, done: int | None = None) -> None:
        with self._lock:
            if state is not None:
                job.state = state
            if error is not None:
                job.error = error
            if done is not None:
                job.done = done

    def _install(self, engine: str, job: Job) -> None:
        about = ENGINES[engine]
        # Read before the install: afterwards the disk holds the new copy, and whether
        # this process is still running the old one is what decides the last step.
        stale = self.outdated(engine) and self._loaded(about["module"])
        command, why = self._installer(about["pin"])
        if command is None:
            self._set_job(job, state="failed", error=why)
            return
        try:
            done = self._run(command, env=_scrubbed_installer_env(),
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=INSTALL_TIMEOUT_SEC,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            self._set_job(
                job, state="failed",
                error=f"the install took more than {INSTALL_TIMEOUT_SEC // 60} minutes")
            return
        except OSError as exc:
            self._set_job(job, state="failed", error=f"could not run the installer: {exc}")
            return
        if done.returncode != 0:
            self._set_job(job, state="failed", error=_last_line(done.stderr or done.stdout))
            return
        if not self._importable(about["module"]):
            self._set_job(
                job, state="failed",
                error="installed, but this Flow cannot load it yet - restart Flow")
            return
        if self.outdated(engine):
            # The installer said yes and the copy on disk is still the old one: another
            # environment was written to, or the pin itself is below the floor.
            self._set_job(
                job, state="failed",
                error="the update did not replace the old copy - restart Flow and try again")
            return
        if stale:
            # An update, into a process that has the old copy loaded and would go on
            # being refused with it.
            if engine in RELOADS:
                _forget(about["module"])
            else:
                self._set_job(job, state="failed", error="updated - restart Flow to use it")
                return
        self._set_job(job, state="done", done=job.total)
        # Listed now, not at the next launch: the engine's voices join the list, and for
        # the Microsoft voices that is one request to the service for its catalogue.
        _voices_changed(engine)

    # -- Piper's voices ----------------------------------------------------------------

    def download(self, key: str) -> Job:
        voice = BY_KEY.get(key)
        if voice is None:
            raise ValueError("Flow does not know that voice")
        with self._lock:
            job = self._voices.get(key)
            if job is not None and job.state == "running":
                return job
            job = self._voices[key] = Job(total=voice.size)
        threading.Thread(target=self._download, args=(voice, job), daemon=True,
                         name=f"voice-{key}").start()
        return job

    def cancel(self, key: str) -> bool:
        with self._lock:
            job = self._voices.get(key)
            if job is None or job.state != "running":
                return False
            job.cancel.set()
            return True

    def delete(self, key: str) -> bool:
        """Take a downloaded voice off this PC. False when it was not here."""
        if key not in BY_KEY:
            raise ValueError("Flow does not know that voice")
        with self._lock:
            job = self._voices.get(key)
            if job is not None and job.state == "running":
                raise RuntimeError("that voice is still downloading - cancel it first")
        folder = self._folder()
        gone = False
        for suffix in (".onnx", ".onnx.json"):
            try:
                (folder / f"{key}{suffix}").unlink()
                gone = True
            except FileNotFoundError:
                pass
        if gone:
            _voices_changed("piper")
        return gone

    def _download(self, voice: PiperVoice, job: Job) -> None:
        folder = self._folder()
        model = folder / f"{voice.key}.onnx"
        sidecar = folder / f"{voice.key}.onnx.json"
        final_state = "failed"
        try:
            fs_safe.ensure_private_dir(folder)
            # The sidecar first — it is small, and `piper.voices` lists a model only with
            # its sidecar beside it, so the model landing last is what makes it appear.
            self._fetch_to(voice.path + ".json", sidecar, voice.json_md5, None,
                           max_bytes=SIDECAR_MAX_BYTES,
                           expected_sha256=voice.json_sha256)
            self._fetch_to(voice.path, model, voice.md5, job,
                           expected_size=voice.size or None,
                           max_bytes=voice.size or (256 * 1024 * 1024),
                           expected_sha256=voice.sha256)
            final_state = "done"
            self._set_job(job, state="done")
        except Cancelled:
            final_state = "cancelled"
            self._set_job(job, state="cancelled")
        except Exception as exc:
            self._set_job(job, state="failed", error=_why(exc))
        if final_state != "done":
            # What did not finish goes: the `.part`s, and a sidecar whose model never
            # landed — half a pair is not a voice, and would make the row look done.
            if not fs_safe.is_link(folder):
                for path in (model, sidecar):
                    part = path.with_name(path.name + ".part")
                    if not fs_safe.is_link(part):
                        part.unlink(missing_ok=True)
                if not fs_safe.is_link(model) and not model.is_file() and not fs_safe.is_link(sidecar):
                    sidecar.unlink(missing_ok=True)
            return
        _voices_changed("piper")

    def _fetch_to(self, path: str, dest: Path, md5: str, job: Job | None, *,
                  expected_size: int | None = None,
                  max_bytes: int = 256 * 1024 * 1024,
                  expected_sha256: str = "") -> None:
        """Fetch one file into `dest` through a `.part`, checked before it is renamed."""
        base = _hf_endpoint(allow_local_http=self._allow_local_http)
        url = f"{base}/{PIPER_REPO}/resolve/{PIPER_REVISION}/{path}"
        part = dest.with_name(dest.name + ".part")
        if fs_safe.is_link(dest) or fs_safe.is_link(part):
            raise OSError("Refusing symlinked voice file")
        digest = hashlib.md5()
        sha256 = hashlib.sha256() if expected_sha256 else None
        got = 0
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_TRUNC
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_BINARY", 0)
        )
        with self._fetch(url) as response:
            fd = os.open(part, flags, 0o600)
            fd_owned = False
            try:
                with os.fdopen(fd, "wb") as out:
                    fd_owned = True
                    headers = getattr(response, "headers", None)
                    if headers is not None and hasattr(headers, "get"):
                        raw_len = headers.get("Content-Length")
                        if raw_len is not None:
                            try:
                                announced = int(raw_len)
                            except ValueError as exc:
                                raise ValueError(f"{dest.name} reported an invalid size") from exc
                            if announced < 0 or announced > max_bytes or (
                                    expected_size is not None and announced != expected_size):
                                raise ValueError(f"{dest.name} size mismatch")
                    while True:
                        if job is not None and job.cancel.is_set():
                            raise Cancelled()
                        chunk = response.read(min(CHUNK, max_bytes - got + 1))
                        if not chunk:
                            break
                        got += len(chunk)
                        if got > max_bytes:
                            raise ValueError(f"{dest.name} exceeded the expected size")
                        out.write(chunk)
                        digest.update(chunk)
                        if sha256 is not None:
                            sha256.update(chunk)
                        if job is not None:
                            with self._lock:
                                job.done += len(chunk)
            except BaseException:
                if not fd_owned:
                    fs_safe._close_quietly(fd)
                raise
        if expected_size is not None and got != expected_size:
            part.unlink(missing_ok=True)
            raise ValueError(f"{dest.name} did not arrive whole - try again")
        if not hmac.compare_digest(digest.hexdigest(), md5):
            part.unlink(missing_ok=True)
            raise ValueError(f"{dest.name} did not arrive whole - try again")
        if sha256 is not None and not hmac.compare_digest(sha256.hexdigest().lower(), expected_sha256.lower()):
            part.unlink(missing_ok=True)
            raise ValueError(f"{dest.name} did not arrive whole - try again")
        if fs_safe.is_link(part) or fs_safe.is_link(dest):
            raise OSError("Refusing symlinked voice file")
        os.replace(part, dest)

    # -- what the page draws -------------------------------------------------------------

    def snapshot(self, current_voice: str | None = None) -> dict:
        with self._lock:
            engines = dict(self._engines)
            voices = dict(self._voices)
        folder = self._folder()

        def engine(name: str) -> dict:
            about = ENGINES[name]
            job = engines.get(name)
            here = self._importable(about["module"])
            # Here, and too old to work: the page offers an update, and `can` then means
            # what it means for an engine that is absent - whether this Flow can install.
            old = here and self.outdated(name)
            ready = here and not old
            command, why = (None, "") if ready else self._installer(about["spec"])
            return {
                "installed": here,
                "outdated": old,
                "old": about["old"] if old else "",
                "job": job.public() if job is not None else None,
                "can": ready or command is not None,
                "why": "" if ready or command is not None else why,
                "size_text": human(about["size"]),
                "spec": about["spec"],
            }

        rows = []
        for v in CATALOG:
            job = voices.get(v.key)
            here = (folder / f"{v.key}.onnx").is_file() and \
                (folder / f"{v.key}.onnx.json").is_file()
            rows.append({
                "key": v.key, "label": v.label, "size_text": human(v.size),
                "installed": here, "in_use": current_voice == f"Piper {v.key}",
                "job": job.public() if job is not None and not here else None,
            })
        return {"piper": {**engine("piper"), "voices": rows, "samples": PIPER_SAMPLES},
                "edge": engine("edge")}

    def busy(self) -> bool:
        with self._lock:
            jobs = list(self._engines.values()) + list(self._voices.values())
        return any(j.state == "running" for j in jobs)


def _voices_changed(engine: str) -> None:
    try:
        from ..speak import voices_changed

        voices_changed(engine)
    except Exception:
        pass  # a list that did not refresh is refreshed by the next launch


def _last_line(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return (lines[-1] if lines else "the installer failed and said nothing")[:240]


def _why(exc: Exception) -> str:
    text = str(exc) or type(exc).__name__
    lowered = text.lower()
    if any(word in lowered for word in ("urlopen", "getaddrinfo", "timed out",
                                        "connection", "unreachable", "network")):
        return "could not reach huggingface.co - check the connection and try again"
    if "no space" in lowered:
        return "not enough disk space"
    return text[:200]


#: Optional on-device Smart Turn v3.2 prosodic end-of-turn model (BSD-2-Clause, Pipecat).
SMART_TURN_MODEL = {
    "id": "smart-turn-v3.2-cpu",
    "label": "Smart Turn v3.2",
    "repo": "pipecat-ai/smart-turn-v3",
    "revision": "f766f81d3cfdf7737ac64aad813d91bbfd56bf93",
    "filename": "smart-turn-v3.2-cpu.onnx",
    "size": 8_679_182,
    "sha256": "2bb026316b14a660486a75b1733cd3fbab8c2fd0314dc9af7be49f8cca967e4f",
}

_SMART_TURN_LOCK = threading.Lock()
_SMART_TURN_STATE: dict[str, object] = {
    "downloading": False,
    "done": 0,
    "total": int(SMART_TURN_MODEL["size"]),
    "error": "",
}


def smart_turn_path(models_dir: Path | None = None) -> Path:
    base = Path(models_dir) if models_dir is not None else (Path.home() / ".flow" / "models")
    return base / str(SMART_TURN_MODEL["filename"])


def smart_turn_status(models_dir: Path | None = None) -> dict:
    target = smart_turn_path(models_dir)
    try:
        installed = target.is_file() and target.stat().st_size > 0
    except OSError:
        installed = False
    with _SMART_TURN_LOCK:
        downloading = bool(_SMART_TURN_STATE["downloading"])
        done = int(_SMART_TURN_STATE["done"])
        total = int(_SMART_TURN_STATE["total"] or SMART_TURN_MODEL["size"])
        error = str(_SMART_TURN_STATE["error"] or "")
    return {
        "id": SMART_TURN_MODEL["id"],
        "label": SMART_TURN_MODEL["label"],
        "installed": installed,
        "downloading": downloading,
        "done": done,
        "total": total,
        "size_text": human(int(SMART_TURN_MODEL["size"])),
        "error": error,
        "path": str(target),
    }


def _smart_turn_url() -> str:
    endpoint = (os.environ.get("HF_ENDPOINT") or "https://huggingface.co").strip().rstrip("/")
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        endpoint = "https://huggingface.co"
    return (
        f"{endpoint}/{SMART_TURN_MODEL['repo']}/resolve/"
        f"{SMART_TURN_MODEL['revision']}/{SMART_TURN_MODEL['filename']}"
    )


def download_smart_turn(models_dir: Path | None = None, *, timeout: float = 120.0) -> dict:
    """Download and SHA-256-verify `smart-turn-v3.2-cpu.onnx` atomically."""
    target = smart_turn_path(models_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f".{target.name}.part")
    expected_sha = str(SMART_TURN_MODEL["sha256"]).lower()
    expected_size = int(SMART_TURN_MODEL["size"])
    url = _smart_turn_url()
    with _SMART_TURN_LOCK:
        _SMART_TURN_STATE.update({"downloading": True, "done": 0, "total": expected_size, "error": ""})
    hasher = hashlib.sha256()
    done = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Flow"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_len = resp.headers.get("Content-Length") if getattr(resp, "headers", None) else None
            total = int(content_len) if (content_len and content_len.isdigit()) else expected_size
            with _SMART_TURN_LOCK:
                _SMART_TURN_STATE["total"] = total
            with open(part, "wb") as handle:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    handle.write(chunk)
                    hasher.update(chunk)
                    done += len(chunk)
                    with _SMART_TURN_LOCK:
                        _SMART_TURN_STATE["done"] = done
        actual_sha = hasher.hexdigest().lower()
        if not hmac.compare_digest(actual_sha, expected_sha):
            raise ValueError("Smart Turn v3.2 checksum mismatch.")
        os.replace(part, target)
        with _SMART_TURN_LOCK:
            _SMART_TURN_STATE.update({"downloading": False, "done": done, "error": ""})
    except Exception as exc:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        with _SMART_TURN_LOCK:
            _SMART_TURN_STATE.update({"downloading": False, "error": _why(exc)})
        raise
    return smart_turn_status(models_dir)


def download_smart_turn_async(models_dir: Path | None = None) -> dict:
    """Start downloading Smart Turn v3.2 in a background thread if not already running."""
    with _SMART_TURN_LOCK:
        if _SMART_TURN_STATE["downloading"]:
            return smart_turn_status(models_dir)
        _SMART_TURN_STATE.update({"downloading": True, "done": 0, "total": int(SMART_TURN_MODEL["size"]), "error": ""})

    def _run() -> None:
        try:
            download_smart_turn(models_dir)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True, name="smart-turn-download").start()
    return smart_turn_status(models_dir)


def remove_smart_turn(models_dir: Path | None = None) -> dict:
    """Remove the downloaded Smart Turn v3.2 ONNX file if present."""
    target = smart_turn_path(models_dir)
    part = target.with_name(f".{target.name}.part")
    for path in (target, part):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    with _SMART_TURN_LOCK:
        _SMART_TURN_STATE.update({"downloading": False, "done": 0, "error": ""})
    return smart_turn_status(models_dir)
