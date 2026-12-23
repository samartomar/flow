"""Parakeet catalogs, downloads and hardware details for Home."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

from .. import parakeet

@dataclass(frozen=True)
class Spec:
    """One model Flow can run."""

    name: str
    repo: str
    #: What the download weighs, about — measured as the models sit on disk here.
    size: int
    errors: float | None = None
    #: Real-time factor on the same card. None: not measured there.
    rtf: float | None = None
    #: A few words for the row, when the model has a job only it does.
    note: str = ""
    engine: str = "parakeet"
    #: What `rtf` was measured on when that is not `MEASURED_ON`'s GTX 1070. "" means it
    #: was; anything else is shown beside the speed so the column is never mislabelled.
    basis: str = ""
    #: Which build of the model, for the Parakeet rows: `parakeet.VARIANTS`' key.
    variant: str = ""

    maker = "NVIDIA"
    family = "Parakeet"


_MB = 1024 * 1024

PARAKEET = Spec(
    "parakeet-tdt-0.6b-v3", parakeet.VARIANTS["fp32"].name, parakeet.VARIANTS["fp32"].bytes,
    14.7, 0.068, engine="parakeet", basis="CPU", variant="fp32",
    note="the most accurate model measured, and it runs on the CPU")
PARAKEET_INT8 = Spec(
    "parakeet-tdt-0.6b-v3-int8", parakeet.VARIANTS["int8"].name,
    parakeet.VARIANTS["int8"].bytes, 16.9, 0.067, engine="parakeet", basis="CPU",
    variant="int8",
    note="the light one: a quarter of the size, a little behind on Japanese-accented English")
#: The GPU build: 14.5 errors per 100 words (CUDA and Vulkan agree to a tenth), and a speed
#: that depends on the backend this PC would use - `GPU_RTF`. `rtf` here is CUDA's, shown
#: only when no backend can be told.
PARAKEET_GPU = Spec(
    "parakeet-tdt-0.6b-v3-gpu", parakeet.VARIANTS["gpu"].name, parakeet.VARIANTS["gpu"].bytes,
    14.5, 0.016, engine="parakeet", variant="gpu",
    note="runs on the GPU through parakeet.cpp; 8-bit weights, no accuracy lost")
PARAKEET_V2_INT8 = Spec(
    "parakeet-tdt-0.6b-v2-int8", parakeet.VARIANTS["v2-int8"].name,
    parakeet.VARIANTS["v2-int8"].bytes, 16.0, 0.021, engine="parakeet",
    basis="Windows CPU", variant="v2-int8",
    note="an English-only choice with fewer errors overall on the accent suite")
PARAKEET_V2_GPU = Spec(
    "parakeet-tdt-0.6b-v2-gpu", parakeet.VARIANTS["v2-gpu"].name,
    parakeet.VARIANTS["v2-gpu"].bytes, 15.54, engine="parakeet", variant="v2-gpu",
    note="English only through parakeet.cpp")
KOYAL_HI_INT8 = Spec(
    "koyal-hi-120m-1.0-int8", parakeet.VARIANTS["koyal-hi-int8"].name,
    parakeet.VARIANTS["koyal-hi-int8"].bytes, 9.63, 0.011, engine="parakeet",
    basis="CPU (FLEURS Hindi)", variant="koyal-hi-int8",
    note="Hindi Devanagari with punctuation and digits, through onnx-asr")
QWEN3_06B = Spec(
    "qwen3-asr-0.6b-q8_0", parakeet.VARIANTS["qwen3-0.6b"].name,
    parakeet.VARIANTS["qwen3-0.6b"].bytes, 15.67, 0.024, engine="parakeet",
    basis="Metal", variant="qwen3-0.6b",
    note="30 languages including English and Hindi, through transcribe.cpp")
PARAKEET_SPECS = (PARAKEET, PARAKEET_INT8, PARAKEET_GPU, PARAKEET_V2_INT8, PARAKEET_V2_GPU,
                  KOYAL_HI_INT8, QWEN3_06B)

#: Real-time factor of the GPU build on the GTX 1070, 300 EdAcc clips, by backend. CUDA
#: 0.016 (63x real time, p50 88 ms) on parakeet.cpp v0.6.1, 2026-11-08 - it was 0.020 (p50
#: 107 ms) on v0.5.0, with the same 14.5 errors. Vulkan 0.036 (27x, p50 211 ms) is still
#: v0.5.0's: not re-measured on v0.6.1, so if anything it understates the speed.
#:
#: Metal is not the GTX 1070, so it carries its own basis (`GPU_BASIS`): 0.010 (103x real
#: time, p50 53 ms, p95 112 ms, load 0.4 s warm) on an Apple M5 Pro (20-core GPU, macOS
#: 27.2), parakeet.cpp v0.6.1, 2026-12-06, same 300 clips, **14.5 errors per 100 words** -
#: the same model file, and level with CUDA's 14.5 to a tenth.
GPU_RTF = {"cuda": 0.016, "vulkan": 0.036, "metal": 0.010}

#: What a backend's `GPU_RTF` was measured on, when it is not `MEASURED_ON`'s GTX 1070 -
#: said beside the speed as the ONNX rows' "CPU" is.
GPU_BASIS = {"metal": "an M5 Pro"}

SPECS = {spec.name: spec for spec in PARAKEET_SPECS}
BY_VARIANT = {spec.variant: spec for spec in PARAKEET_SPECS}

#: What `errors` and `rtf` were measured on, said wherever they are shown.
MEASURED_ON = "300 clips of accented English (EdAcc), on a GTX 1070"


def human(size: int) -> str:
    """Bytes as somebody reads a download: '2.9 GB', '464 MB'."""
    if size >= 1024 ** 3:
        return f"{size / 1024 ** 3:.1f} GB"
    return f"{size / _MB:.0f} MB"


def is_here(spec: Spec) -> bool:
    """Whether a finished copy of `spec` is on this PC, whichever engine runs it."""
    return parakeet.model_present(spec.variant)


def remove(spec: Spec) -> bool:
    """Delete `spec` from this PC. True when anything was removed."""
    import shutil

    root = parakeet.variant_dir(spec.variant)
    if not root.exists():
        return False
    shutil.rmtree(root, ignore_errors=True)
    # The two languages share one helper. Keep it until its last model goes.
    if parakeet.is_gpu(spec.variant) and not any(
            parakeet.variant_dir(key).exists() for key in BY_VARIANT if parakeet.is_gpu(key)):
        backend = parakeet.gpu_backend()[0]
        if backend in parakeet.RUNTIMES:
            shutil.rmtree(parakeet.runtime_dir(backend), ignore_errors=True)
    if parakeet.is_transcribe(spec.variant) and not any(
            parakeet.variant_dir(key).exists() for key in BY_VARIANT if parakeet.is_transcribe(key)):
        from .. import transcribe_runtime

        rt, _ = transcribe_runtime.platform_runtime()
        if rt is not None:
            shutil.rmtree(transcribe_runtime.runtime_dir(rt), ignore_errors=True)
    return not root.exists()


# -- the machine ---------------------------------------------------------------------


_GPU: dict | None = None
_GPU_LOCK = threading.Lock()


def gpu() -> dict | None:
    """{"name", "memory_mb"} for the first NVIDIA card, from `nvidia-smi`, or None. On a
    Mac, the Apple GPU instead (`_apple_gpu`).

    Asked once per process: the card does not change mid-session, and the query is a
    process start.
    """
    global _GPU
    with _GPU_LOCK:
        if _GPU is not None:
            return _GPU or None
        result: dict = {}
        if sys.platform == "darwin":
            result = _apple_gpu()
        else:
            try:
                exe = parakeet._nvidia_smi()
                if exe:
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
                    out = subprocess.run(
                        [exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                        capture_output=True, text=True, timeout=5, creationflags=flags,
                    ).stdout.strip().splitlines()
                    if out:
                        name, _, memory = out[0].partition(",")
                        result = {"name": name.strip(), "memory_mb": int(float(memory.strip() or 0))}
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        _GPU = result
        return _GPU or None


def warm_gpu() -> None:
    """Probe GPU details in a background daemon thread if not yet cached."""
    with _GPU_LOCK:
        if _GPU is not None:
            return
    threading.Thread(target=gpu, daemon=True, name="gpu-probe").start()


def _apple_gpu() -> dict:
    """{"name", "memory_mb": None} for an Apple silicon GPU, or {} on an Intel Mac.

    The name is the chip's ("Apple M5 Pro, 20-core GPU, Metal"), from the GPU driver's own
    registry entry - `ioreg`, 23 ms measured on an M5 Pro, where `system_profiler` takes
    most of a second. **No memory figure**, deliberately: the page writes "N GB video
    memory" after it, and an Apple GPU has no memory of its own - it shares the Mac's, so
    any number there would be the machine's RAM under a label that says otherwise.
    """
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-rc", "AGXAccelerator", "-d1"], capture_output=True,
                             text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    fields = {}
    for line in out.splitlines():
        key, sep, value = line.strip().partition(" = ")
        if sep and key.strip('"') in ("model", "gpu-core-count"):
            fields.setdefault(key.strip('"'), value.strip().strip('"'))
    model = fields.get("model", "")
    if not model:
        return {}
    cores = fields.get("gpu-core-count", "")
    name = f"{model}, {cores}-core GPU, Metal" if cores.isdigit() else f"{model} GPU, Metal"
    return {"name": name, "memory_mb": None}


class Cancelled(Exception):
    """Raised inside the download's progress callback to stop it."""


@dataclass
class Download:
    """One download's state, as the page shows it."""

    name: str
    state: str = "running"  # running | done | failed | cancelled
    done: int = 0
    total: int = 0
    error: str = ""
    #: Optional activation after download ("build" or "engine").
    then_use: str = ""
    cancel: threading.Event | None = None
    repair: bool = False
    finished: threading.Event = field(default_factory=threading.Event)
    clock: object = field(default=time.monotonic, repr=False, compare=False)
    started_at: float = 0.0
    last_byte_at: float = 0.0
    paused_at: float | None = None
    paused_seconds: float = 0.0
    slow_ignored: bool = False
    pause_requested: bool = False
    resume_state: object = None
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False,
                                  repr=False, compare=False)

    def __post_init__(self) -> None:
        self.started_at = self.last_byte_at = float(self.clock())

    def progress(self, done: int, total: int) -> None:
        with self._lock:
            if done > self.done:
                self.last_byte_at = float(self.clock())
                self.slow_ignored = False
            self.done = done
            self.total = total or self.total

    def keep_going(self) -> None:
        with self._lock:
            self.slow_ignored = True

    def public(self) -> dict:
        with self._lock:
            now = float(self.clock())
            paused = now - self.paused_at if self.paused_at is not None else 0.0
            elapsed = max(0.0, now - self.started_at - self.paused_seconds - paused)
            projected = None
            if self.done > 0 and self.total > self.done and elapsed > 0:
                projected = elapsed * (self.total - self.done) / self.done
            slow = (self.state == "running" and not self.slow_ignored
                    and ((self.done == 0 and elapsed >= 15.0)
                         or (projected is not None and projected > 600.0)))
            actions = ["resume"] if self.state == "paused" else \
                ["keep_going", "pause"] if slow else []
            return {"state": self.state, "done": self.done, "total": self.total,
                    "error": self.error, "slow": slow,
                    "projected_seconds": round(projected, 1) if projected is not None else None,
                    "actions": actions}


class Downloader:
    """Downloads on threads of their own, one per model, with their state kept for the page."""

    def __init__(self, on_done=None) -> None:
        self._jobs: dict[str, Download] = {}
        self._lock = threading.RLock()
        #: Called with the finished `Download` on its thread. Home uses it to swap to a
        #: model somebody chose before it was here.
        self.on_done = on_done

    def jobs(self) -> dict[str, Download]:
        with self._lock:
            return dict(self._jobs)

    def cancel_engine_activation(self) -> None:
        """Keep downloading for the cache, but forget any earlier engine choice."""
        with self._lock:
            for job in self._jobs.values():
                if job.then_use == "engine":
                    job.then_use = ""

    def start(self, spec: Spec, then_use: str = "", *, repair: bool = False,
              resume_from: int | None = None) -> Download:
        """Start downloading `spec`, or return the download already running."""
        with self._lock:
            if then_use == "engine":
                self.cancel_engine_activation()
            previous = self._jobs.get(spec.name)
            if (previous is not None and previous.state == "running"
                    and not previous.cancel.is_set()):
                if then_use:
                    previous.then_use = then_use
                return previous
            resuming = previous is not None and previous.state == "paused"
            if resume_from is None:
                resume_from = previous.done if resuming else 0
            job = Download(spec.name, total=spec.size, then_use=then_use, done=resume_from,
                           cancel=threading.Event(), repair=repair,
                           resume_state=previous.resume_state if resuming else None)
            self._jobs[spec.name] = job
        threading.Thread(target=self._run, args=(spec, job, previous), daemon=True,
                         name=f"download-{spec.name}").start()
        return job

    def pause(self, name: str) -> bool:
        with self._lock:
            job = self._jobs.get(name)
            if job is None or job.state != "running" or job.cancel is None:
                return False
            job.pause_requested = True
            job.paused_at = float(job.clock())
            job.state = "paused"
            job.cancel.set()
            return True

    def resume(self, name: str) -> Download | None:
        with self._lock:
            job = self._jobs.get(name)
            if job is None or job.state != "paused":
                return None
            spec = SPECS[name]
            # Resume and transfer any pending activation under the same lock.
            return self.start(spec, then_use=job.then_use, repair=job.repair,
                              resume_from=job.done)

    def keep_going(self, name: str) -> bool:
        with self._lock:
            job = self._jobs.get(name)
            if job is None:
                return False
            job.keep_going()
            return True

    def cancel(self, name: str) -> bool:
        with self._lock:
            job = self._jobs.get(name)
            if job is None or job.state != "running" or job.cancel is None:
                return False
            job.cancel.set()
            return True

    def _run(self, spec: Spec, job: Download, previous: Download | None) -> None:
        state, error = "failed", ""
        try:
            # A retry can arrive before the canceled worker has closed the
            # response and cleaned up its staging directory. Serialize installs
            # of the same model even when the UI is already showing its retry.
            if previous is not None:
                previous.finished.wait()
            if job.cancel.is_set():
                raise Cancelled()
            self._run_parakeet(spec, job)
            state = "done"
        except (Cancelled, parakeet.Cancelled):
            state = "paused" if job.pause_requested else "cancelled"
        except parakeet.NotAvailable as exc:
            # Already said the way somebody can act on it, and not a Hugging Face message.
            error = str(exc)[:200]
        except Exception as exc:
            error = _why(exc)
        finally:
            # Decide completion under the same lock that accepts cancellation.
            with self._lock, job._lock:
                if job.pause_requested:
                    state, error = "paused", ""
                elif job.cancel.is_set():
                    state, error = "cancelled", ""
                if state == "done" and job.total and job.done < job.total:
                    job.done = job.total
                job.state, job.error = state, error
                done_ok = job.state == "done"
            job.finished.set()
        if done_ok and self.on_done is not None:
            try:
                self.on_done(job)
            except Exception:
                pass


    @staticmethod
    def _run_parakeet(spec: Spec, job: Download) -> None:
        """Fetch a Parakeet variant with the page's own progress and cancel."""
        def progress(done: int, total: int) -> None:
            job.progress(done, total)

        options = {"repair": True} if job.repair else {}
        resume = job.resume_state if isinstance(job.resume_state, dict) else {}
        job.resume_state = resume
        parakeet.fetch(spec.variant, progress=progress,
                       cancelled=job.cancel.is_set if job.cancel is not None else None,
                       pausing=lambda: job.pause_requested, resume=resume, **options)


def _why(exc: Exception) -> str:
    """A download failure, said the way somebody can act on."""
    text = str(exc) or type(exc).__name__
    lowered = text.lower()
    if any(word in lowered for word in ("connection", "resolve", "offline", "timed out",
                                        "max retries", "network")):
        return "could not reach huggingface.co - check the connection and try again"
    if "space" in lowered and "disk" in lowered or "no space" in lowered:
        return "not enough disk space"
    return text[:200]


class ModelManager:
    """The Models page's view of the machine, and the three things it can do to it."""

    _BYTES_CACHE_TTL_SEC = 5.0

    def __init__(self, session, on_downloaded=None) -> None:
        self.session = session
        self._on_downloaded = on_downloaded
        self.downloads = Downloader(on_done=self._handle_downloaded)
        self._cache_lock = threading.Lock()
        self._installed_cache: dict[tuple[str, str, int], tuple[float, int]] = {}
        self._legacy_cache: tuple[str, int, float, int] | None = None

    def _handle_downloaded(self, job: Download) -> None:
        self.invalidate_cache()
        if self._on_downloaded is not None:
            self._on_downloaded(job)

    def invalidate_cache(self) -> None:
        """Drop cached byte counts after a download, delete, or legacy cleanup."""
        with self._cache_lock:
            self._installed_cache.clear()
            self._legacy_cache = None

    def _installed_bytes(self, variant: str) -> int:
        fn = parakeet.installed_bytes
        key = (variant, str(parakeet.MODELS_DIR), id(fn))
        now = time.monotonic()
        with self._cache_lock:
            cached = self._installed_cache.get(key)
            if cached is not None and now - cached[0] < self._BYTES_CACHE_TTL_SEC:
                return cached[1]
        value = fn(variant)
        with self._cache_lock:
            self._installed_cache[key] = (time.monotonic(), value)
        return value

    def _legacy_bytes(self) -> int:
        fn = parakeet.legacy_bytes
        models_dir = str(parakeet.MODELS_DIR)
        now = time.monotonic()
        with self._cache_lock:
            if (self._legacy_cache is not None and self._legacy_cache[0] == models_dir
                    and self._legacy_cache[1] == id(fn)
                    and now - self._legacy_cache[2] < self._BYTES_CACHE_TTL_SEC):
                return self._legacy_cache[3]
        value = fn()
        with self._cache_lock:
            self._legacy_cache = (models_dir, id(fn), time.monotonic(), value)
        return value

    def _switch(self, jobs: dict[str, "Download"]) -> dict | None:
        """What is happening to the speech engine, for the status strip.

        The session's own account first (waiting for idle, loading, how the last one
        ended); otherwise the download a choice is waiting on, which is Flow Home's to
        report because it holds the bytes. Server state, so it is the same after a reload
        and in a second window.
        """
        read = getattr(self.session, "engine_switch", None)
        status = read() if callable(read) else None
        if status is not None:
            return status
        for spec in PARAKEET_SPECS:
            job = jobs.get(spec.name)
            if job is not None and job.state == "running" and job.then_use == "engine":
                total = job.total or spec.size
                return {"state": "downloading", "engine": "parakeet",
                        "variant": spec.variant, "name": spec.name, "reason": "",
                        "eta_sec": None, "done_bytes": job.done, "total_bytes": total,
                        "pct": min(100, round(100 * job.done / total)) if total else 0}
        for spec in PARAKEET_SPECS:
            job = jobs.get(spec.name)
            if job is not None and job.state == "failed" and job.then_use == "engine":
                return {"state": "failed", "engine": "parakeet", "variant": spec.variant,
                        "name": spec.name, "eta_sec": None,
                        "reason": f"the Parakeet {spec.variant} download failed ({job.error}) - "
                                  "Flow is still on the engine it had"}
        return None

    def _parakeet_variant(self, asr) -> str:
        """The variant the page shows as chosen: the one running, else the profile's."""
        if getattr(asr, "engine", "parakeet") == "parakeet" and getattr(asr, "variant", ""):
            return asr.variant
        profile = getattr(self.session, "profile", None)
        return parakeet.resolve_variant(getattr(profile, "parakeet_model", None))

    def in_use(self) -> dict[str, list[str]]:
        asr = getattr(self.session, "asr", None)
        if getattr(asr, "engine", "") != "parakeet":
            return {}
        spec = BY_VARIANT.get(self._parakeet_variant(asr))
        return {spec.name: ["partial", "final"]} if spec is not None else {}

    def snapshot(self) -> dict:
        """Everything the speech half of the page draws."""
        asr = getattr(self.session, "asr", None)
        jobs = self.downloads.jobs()
        using = self.in_use()
        device = getattr(asr, "device", "")
        engine_list = engines(self._parakeet_variant(asr))
        backend = parakeet.gpu_backend()[0]
        rows = []
        cached = 0
        for spec in SPECS.values():
            here = is_here(spec)
            job = jobs.get(spec.name)
            have = self._installed_bytes(spec.variant)
            cached += have
            size = parakeet.download_size(spec.variant)
            rtf = GPU_RTF.get(backend, spec.rtf) if spec.variant == "gpu" else spec.rtf
            rows.append({
                "name": spec.name,
                "catalog": True,
                "engine": spec.engine,
                "variant": spec.variant,
                "size": (have or size) if here else size,
                "size_text": human(have or size),
                "installed": here,
                "errors": spec.errors,
                "speed": round(1 / rtf, 1) if rtf else None,
                "speed_basis": (GPU_BASIS.get(backend, spec.basis) if spec.variant == "gpu"
                                else spec.basis),
                # Which GPU backend the speed is for ("CUDA" or "Vulkan"), for the GPU row.
                "backend": parakeet.BACKEND_LABEL.get(backend, "") if parakeet.is_gpu(spec.variant) else "",
                "note": spec.note,
                "maker": spec.maker,
                "family": spec.family,
                # Why this row cannot be downloaded for use here: its engine's runtime is
                # not installed. "" for every row that can.
                "blocked": parakeet.missing_runtime(spec.variant),
                "in_use": using.get(spec.name, []),
                "download": job.public() if job is not None and
                job.state in ("running", "paused", "failed") else None,
            })
        legacy = self._legacy_bytes()
        info = gpu() if device == "cuda" or sys.platform in ("win32", "darwin") else None
        return {
            "models": rows,
            "engine": getattr(asr, "engine", "parakeet"),
            "switch": self._switch(jobs),
            "engines": engine_list,
            "engine_switchable": callable(getattr(self.session, "set_engine", None)),
            "measured_on": MEASURED_ON,
            "device": device,
            "gpu": info,
            "loading": bool(getattr(asr, "loading", False)),
            "cache": {"path": str(parakeet.MODELS_DIR),
                      "bytes": cached, "text": human(cached),
                      # Parakeet's own folder, and what an earlier Flow's (sherpa-onnx)
                      # copy still takes — offered for removal, never removed unasked.
                      "parakeet_path": str(parakeet.MODELS_DIR),
                      "legacy_bytes": legacy,
                      "legacy_text": human(legacy)},
        }


def engines(variant: str = "fp32") -> list[dict]:
    """Build availability for the Parakeet selector."""
    variants = [{"key": spec.variant, "name": spec.name,
                 "label": {"fp32": "Accurate", "int8": "Light", "gpu": "GPU",
                           "v2-int8": "English v2", "v2-gpu": "English v2 GPU",
                           "koyal-hi-int8": "Hindi (Koyal)",
                           "qwen3-0.6b": "English & Hindi (Qwen3)"}[spec.variant],
                 "installed": parakeet.model_present(spec.variant),
                 "why": parakeet.missing_runtime(spec.variant),
                 "size_text": human(parakeet.download_size(spec.variant)),
                 "errors": spec.errors}
                for spec in PARAKEET_SPECS]
    ok = any(not v["why"] for v in variants)
    return [
        {"id": "parakeet", "label": "Parakeet", "maker": "NVIDIA",
         # Usable when any build can run: the GPU build needs no add-on, and the ONNX
         # builds need nothing else.
         "available": ok,
         "why": "" if ok else parakeet.INSTALL_HINT,
         "installed": bool(parakeet.installed_variants()),
         "threads": parakeet.default_threads(),
         "variant": variant,
         "is_gpu": parakeet.is_gpu(variant),
         "english_only": bool(getattr(parakeet.VARIANTS.get(variant), "english_only", False)),
         "backend": parakeet.BACKEND_LABEL.get(parakeet.gpu_backend()[0], ""),
         "variants": variants},
    ]
