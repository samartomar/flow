"""Speech models for Flow Home's Models page: what exists, what is here, and getting more.

**The numbers are measurements, and say whose.** `CATALOG` carries the table in
`flow/asr.py` (the `CUDA_MODEL` block): word error on 300 clips of accented English from
EdAcc, and real-time factor, both measured on the development machine's GTX 1070 at int8.
The page labels them that way. They are a fair comparison between models and not a
promise about somebody else's voice or card — Voice's accuracy check is what measures
theirs.

**The Whisper list is short on purpose** (decisions.md 2026-10-05). Parakeet on the GPU is the
primary engine now, so Whisper keeps the rows that do a job Parakeet cannot: `large-v3`
and `small` (the GPU pair, multilingual: Hindi and Hinglish come out as English text) and
`small.en` and `base.en` (the CPU pair, the default install's). Five models that were
within a point or two of each other, and none of them better than Parakeet, left the list;
they are `RETIRED` below, which exists so the page can still name one a profile or a
`--final-model` flag asks for and offer to remove the copy on disk - never to remove it
unasked. `asr.reports_no_speech` still guards any of them a flag brings back.

**Parakeet is a row here and not a tier choice.** It is a second *engine* (`flow/parakeet.py`),
so it lives in `SPECS` beside `CATALOG` but never in `CATALOG` or `BY_NAME`: everything that
chooses a Whisper tier — the dropdowns, `model_use`, the pending-download swap — reads
`BY_NAME` and so cannot be handed it. Its speed is measured on a CPU where the others'
is on the GTX 1070, which `Spec.basis` says wherever the number is shown. Choosing it is
`Session.set_engine`, not `set_models`.

**Downloads report bytes.** faster-whisper downloads through `huggingface_hub` with the
progress bar switched off (`faster_whisper.utils.disabled_tqdm`), which is why a first
run said "loading the model" over three gigabytes. This calls `snapshot_download` with
the same file patterns and a progress class of its own, which `huggingface_hub` 1.x
feeds with byte counts for the whole snapshot. A version that does not is still counted,
in files.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

from .. import parakeet
from ..asr import WHISPER_PINS, WHISPER_REVISIONS

#: The files faster-whisper downloads for a model, and nothing else — the same list
#: `faster_whisper.utils.download_model` asks for, so a model fetched here is one it
#: finds in the cache and never fetches again.
ALLOW_PATTERNS = [
    "config.json",
    "preprocessor_config.json",
    "model.bin",
    "tokenizer.json",
    "vocabulary.*",
]


@dataclass(frozen=True)
class Spec:
    """One model Flow can run."""

    name: str
    repo: str
    #: What the download weighs, about — measured as the models sit on disk here.
    size: int
    #: Errors per 100 words on the EdAcc slice (GTX 1070 int8 for Whisper). None: not measured.
    errors: float | None = None
    #: Real-time factor on the same card. None: not measured there.
    rtf: float | None = None
    #: A few words for the row, when the model has a job only it does.
    note: str = ""
    #: Which engine runs it: "whisper" (faster-whisper) or "parakeet" (onnx-asr).
    engine: str = "whisper"
    #: What `rtf` was measured on when that is not `MEASURED_ON`'s GTX 1070. "" means it
    #: was; anything else is shown beside the speed so the column is never mislabelled.
    basis: str = ""
    #: Which build of the model, for the Parakeet rows: `parakeet.VARIANTS`' key.
    variant: str = ""

    @property
    def revision(self) -> str:
        """The Hugging Face commit a Whisper row downloads and loads; "" for Parakeet.

        Read from `asr.WHISPER_PINS`, the table the load path uses, rather than typed a
        second time here: a download pinned to one commit and a load pinned to another
        would fetch a model and then not find it.
        """
        if self.engine != "whisper":
            return ""
        pin = WHISPER_PINS.get(self.name)
        return pin[1] if pin and pin[0] == self.repo else ""

    @property
    def maker(self) -> str:
        """Who made the weights: Whisper is OpenAI's, Parakeet is NVIDIA's."""
        return "NVIDIA" if self.engine == "parakeet" else "OpenAI"

    @property
    def family(self) -> str:
        """The model family, for the row's second line: "Whisper, by OpenAI"."""
        return "Parakeet" if self.engine == "parakeet" else "Whisper"


_MB = 1024 * 1024

CATALOG: tuple[Spec, ...] = (
    Spec("large-v3", "Systran/faster-whisper-large-v3", 2970 * _MB, 16.8, 0.190,
         note="hears Hindi and Hinglish and writes English - Parakeet cannot"),
    Spec("small.en", "Systran/faster-whisper-small.en", 464 * _MB, 19.4, 0.070,
         note="the most accurate model a CPU can run in time"),
    Spec("small", "Systran/faster-whisper-small", 464 * _MB, None, 0.070,
         note="multilingual (Hindi too); the live preview on a GPU"),
    Spec("base.en", "Systran/faster-whisper-base.en", 141 * _MB, None, None,
         note="the live preview on a CPU"),
)

#: What left the list on 2026-10-05, with the measurements they left on (same 300 EdAcc
#: clips, GTX 1070 int8). Never offered, never downloaded; kept so a profile or a flag that
#: still names one has a repo to find, a size to show and a copy to remove. Each is within
#: a point or two of `large-v3` and none beats Parakeet's 14.5, and the three that are not
#: OpenAI's lose the silence guard (`asr.reports_no_speech`).
RETIRED: tuple[Spec, ...] = (
    Spec("large-v2", "Systran/faster-whisper-large-v2", 2970 * _MB, 17.0, 0.211),
    Spec("distil-large-v3.5", "distil-whisper/distil-large-v3.5-ct2", 1510 * _MB, 16.0, 0.104),
    Spec("large-v3-turbo", "mobiuslabsgmbh/faster-whisper-large-v3-turbo", 1620 * _MB, 17.8,
         0.116),
    Spec("distil-large-v3", "Systran/faster-distil-whisper-large-v3", 1510 * _MB, 18.1, 0.111),
    Spec("medium.en", "Systran/faster-whisper-medium.en", 1530 * _MB, 18.3, 0.131),
)

BY_NAME = {spec.name: spec for spec in CATALOG}
BY_RETIRED = {spec.name: spec for spec in RETIRED}

#: Parakeet TDT 0.6B v3, in the three builds `flow/parakeet.py` ships, measured 2026-10-05
#: on the same 300 EdAcc clips (`scripts/parakeet_bench.py`) — the two ONNX builds' real-time
#: factor on a **CPU with 8 threads**, not the GTX 1070, hence `basis`; the GPU build's on the
#: GTX 1070 itself, **the same basis as the Whisper rows**, so it carries none. `repo` is the directory name under
#: `~/.flow/models`, not a Hugging Face repo, and `variant` is `parakeet.VARIANTS`' key.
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
PARAKEET_SPECS = (PARAKEET, PARAKEET_INT8, PARAKEET_GPU, PARAKEET_V2_INT8, PARAKEET_V2_GPU)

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

#: Every row the page lists. `BY_NAME` stays Whisper-only on purpose — see the docstring.
SPECS = {**BY_NAME, **{spec.name: spec for spec in PARAKEET_SPECS}}
BY_VARIANT = {spec.variant: spec for spec in PARAKEET_SPECS}

#: What `errors` and `rtf` were measured on, said wherever they are shown.
MEASURED_ON = "300 clips of accented English (EdAcc), on a GTX 1070"


def human(size: int) -> str:
    """Bytes as somebody reads a download: '2.9 GB', '464 MB'."""
    if size >= 1024 ** 3:
        return f"{size / 1024 ** 3:.1f} GB"
    return f"{size / _MB:.0f} MB"


def cache_dir() -> str:
    """Where huggingface_hub keeps models on this machine, as it resolves it."""
    try:
        from huggingface_hub import constants

        return str(constants.HF_HUB_CACHE)
    except Exception:
        return ""


def on_disk() -> dict[str, int]:
    """{repo id: bytes} for every repo in the cache. Empty when there is no cache."""
    try:
        from huggingface_hub import scan_cache_dir

        info = scan_cache_dir()
    except Exception:
        return {}
    return {repo.repo_id: repo.size_on_disk for repo in info.repos}


def complete(repo: str) -> bool:
    """Whether a finished copy of `repo` is in the cache — `model.bin` is the last file a
    download writes into the snapshot, so its presence means the rest is there too.

    At the pinned commit, when the repo has one. A download by commit hash writes no
    `refs/main`, so the default lookup would call a pinned download missing; and an older
    unpinned copy at some other commit is not the model the load path will open.
    """
    try:
        from huggingface_hub import try_to_load_from_cache

        return isinstance(try_to_load_from_cache(
            repo, "model.bin", revision=WHISPER_REVISIONS.get(repo)), str)
    except Exception:
        return False


def delete(repo: str) -> bool:
    """Remove every revision of `repo` from the cache. True when anything was removed."""
    try:
        from huggingface_hub import scan_cache_dir

        info = scan_cache_dir()
        hashes = [rev.commit_hash for r in info.repos if r.repo_id == repo
                  for rev in r.revisions]
        if not hashes:
            return False
        info.delete_revisions(*hashes).execute()
        return True
    except Exception:
        return False


def is_here(spec: Spec) -> bool:
    """Whether a finished copy of `spec` is on this PC, whichever engine runs it."""
    if spec.engine == "parakeet":
        return parakeet.model_present(spec.variant)
    return complete(spec.repo)


def remove(spec: Spec) -> bool:
    """Delete `spec` from this PC. True when anything was removed."""
    if spec.engine != "parakeet":
        return delete(spec.repo)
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
    return not root.exists()


# -- the machine ---------------------------------------------------------------------


_GPU: dict | None = None


def gpu() -> dict | None:
    """{"name", "memory_mb"} for the first NVIDIA card, from `nvidia-smi`, or None. On a
    Mac, the Apple GPU instead (`_apple_gpu`).

    Asked once per process: the card does not change mid-session, and the query is a
    process start. CTranslate2 reports whether CUDA works but not what the card is
    called, and a page that says "GPU" without naming it cannot be checked by the person
    reading it.
    """
    global _GPU
    if _GPU is not None:
        return _GPU or None
    _GPU = {}
    if sys.platform == "darwin":
        _GPU = _apple_gpu()
        return _GPU or None
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, creationflags=flags,
        ).stdout.strip().splitlines()
        if out:
            name, _, memory = out[0].partition(",")
            _GPU = {"name": name.strip(), "memory_mb": int(float(memory.strip() or 0))}
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return _GPU or None


def _apple_gpu() -> dict:
    """{"name", "memory_mb": None} for an Apple silicon GPU, or {} on an Intel Mac.

    The name is the chip's ("Apple M5 Pro, 20-core GPU, Metal"), from the GPU driver's own
    registry entry - `ioreg`, 23 ms measured on an M5 Pro, where `system_profiler` takes
    most of a second. **No memory figure**, deliberately: the page writes "N GB video
    memory" after it, and an Apple GPU has no memory of its own - it shares the Mac's, so
    any number there would be the machine's RAM under a label that says otherwise.
    """
    try:
        out = subprocess.run(["ioreg", "-rc", "AGXAccelerator", "-d1"], capture_output=True,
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


def compute_types(device: str) -> list[str]:
    """What CTranslate2 can run on `device` here — the set gpu-pascal.md reads a card by."""
    try:
        import ctranslate2

        return sorted(ctranslate2.get_supported_compute_types(device))
    except Exception:
        return []


# -- downloads -----------------------------------------------------------------------


class Cancelled(Exception):
    """Raised inside the download's progress callback to stop it."""


@dataclass
class Download:
    """One download's state, as the page shows it."""

    name: str
    state: str = "running"  # running | done | failed | cancelled
    done: int = 0
    total: int = 0
    #: Files, for a huggingface_hub that does not report bytes.
    files_done: int = 0
    files_total: int = 0
    error: str = ""
    #: Swap to this model when the download finishes: "final", "partial" or "".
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

    def __post_init__(self) -> None:
        self.started_at = self.last_byte_at = float(self.clock())

    def progress(self, done: int, total: int) -> None:
        if done > self.done:
            self.last_byte_at = float(self.clock())
            self.slow_ignored = False
        self.done = done
        self.total = total or self.total

    def keep_going(self) -> None:
        self.slow_ignored = True

    def public(self) -> dict:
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
                "files_done": self.files_done, "files_total": self.files_total,
                "error": self.error, "slow": slow,
                "projected_seconds": round(projected, 1) if projected is not None else None,
                "actions": actions}


def _progress_class(job: Download):
    """A tqdm the snapshot download can drive, which records into `job` and draws nothing.

    `huggingface_hub` builds three bars from the class it is handed: the snapshot's bytes
    ("Reconstructing…"), the bytes on the wire ("Downloading bytes"), and the count of
    files. The first is the one that ends at the model's size on disk; the file count is
    what is left when a version reports no bytes. Every update checks for cancel, and
    raising there is what stops the download: the exception comes out of the worker
    thread and out of `snapshot_download`.
    """
    from tqdm.auto import tqdm as base

    class _Bar(base):
        def __init__(self, *args, **kwargs):
            desc = str(kwargs.get("desc") or "")
            self._kind = ("bytes" if desc.startswith("Reconstructing")
                          else "wire" if desc.startswith("Downloading") else "files")
            self._count = 0
            kwargs["disable"] = True
            super().__init__(*args, **kwargs)
            if self._kind == "files" and kwargs.get("total"):
                job.files_total = int(kwargs["total"])

        def update(self, n=1):
            if job.cancel is not None and job.cancel.is_set():
                raise Cancelled()
            self._count += int(n or 0)
            if self._kind == "bytes":
                job.progress(self._count, int(self.total or 0))
            elif self._kind == "files":
                job.files_done = self._count
                if self.total:
                    job.files_total = int(self.total)
            return super().update(n)

    return _Bar


class Downloader:
    """Downloads on threads of their own, one per model, with their state kept for the page."""

    def __init__(self, on_done=None) -> None:
        self._jobs: dict[str, Download] = {}
        self._lock = threading.Lock()
        #: Called with the finished `Download` on its thread. Home uses it to swap to a
        #: model somebody chose before it was here.
        self.on_done = on_done

    def jobs(self) -> dict[str, Download]:
        with self._lock:
            return dict(self._jobs)

    def start(self, spec: Spec, then_use: str = "", *, repair: bool = False,
              resume_from: int | None = None) -> Download:
        """Start downloading `spec`, or return the download already running."""
        with self._lock:
            previous = self._jobs.get(spec.name)
            if (previous is not None and previous.state == "running"
                    and not previous.cancel.is_set()):
                if then_use:
                    previous.then_use = then_use
                return previous
            if resume_from is None:
                resume_from = previous.done if previous is not None \
                    and previous.state == "paused" else 0
            job = Download(spec.name, total=spec.size, then_use=then_use, done=resume_from,
                           cancel=threading.Event(), repair=repair,
                           resume_state=getattr(previous, "resume_state", None))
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
        return self.start(spec, then_use=job.then_use, repair=job.repair,
                          resume_from=job.done)

    def keep_going(self, name: str) -> bool:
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
            if spec.engine == "parakeet":
                self._run_parakeet(spec, job)
            else:
                from huggingface_hub import snapshot_download

                # The commit `asr` loads, so the copy fetched here is the one it opens.
                snapshot_download(spec.repo, revision=spec.revision or None,
                                  allow_patterns=ALLOW_PATTERNS,
                                  tqdm_class=_progress_class(job))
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
            with self._lock:
                if job.pause_requested:
                    state, error = "paused", ""
                elif job.cancel.is_set():
                    state, error = "cancelled", ""
                if state == "done" and job.total and job.done < job.total:
                    job.done = job.total
                job.state, job.error = state, error
            job.finished.set()
        if job.state == "done" and self.on_done is not None:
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

    #: How long the cache scan is trusted. It walks the cache directory, and the page
    #: asks for it every couple of seconds while a download is running.
    SCAN_TTL = 2.0

    def __init__(self, session, on_downloaded=None) -> None:
        self.session = session
        self.downloads = Downloader(on_done=on_downloaded)
        self._scan: tuple[float, dict[str, int]] = (0.0, {})

    def _disk(self) -> dict[str, int]:
        when, sizes = self._scan
        if time.monotonic() - when > self.SCAN_TTL:
            sizes = on_disk()
            self._scan = (time.monotonic(), sizes)
        return sizes

    def forget_scan(self) -> None:
        self._scan = (0.0, {})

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
        # A download that was only there to switch engines and did not finish: Flow is still
        # on the engine it had, and the strip says why instead of leaving a row's small
        # print to. It ends when the person chooses Whisper (`Api.model_engine` clears
        # `then_use`), retries, or cancels - the same ways a waiting switch ends.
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
        if getattr(asr, "engine", "whisper") == "parakeet" and getattr(asr, "variant", ""):
            return asr.variant
        profile = getattr(self.session, "profile", None)
        return parakeet.resolve_variant(getattr(profile, "parakeet_model", None))

    def unlisted(self) -> list[tuple[Spec, int]]:
        """`(spec, bytes on disk)` for every retired model that is here and not needed.

        Not needed means neither running now nor named by the profile: the profile names
        what a switch back to Whisper would load, and removing that would turn a switch
        into a download.
        """
        profile = getattr(self.session, "profile", None)
        keep = set(self.in_use()) | {getattr(profile, "partial_model", None),
                                     getattr(profile, "final_model", None)}
        sizes = self._disk()
        return [(spec, sizes[spec.repo]) for spec in RETIRED
                if sizes.get(spec.repo) and spec.name not in keep]

    def remove_unlisted(self) -> list[str]:
        """Delete the models `unlisted` names, through the same `delete` as a row's trash can.

        Returns the names removed. Only ever called for a person's press: nothing in Flow
        deletes a model on its own.
        """
        gone = [spec.name for spec, _size in self.unlisted() if delete(spec.repo)]
        self.forget_scan()
        return gone

    def in_use(self) -> dict[str, list[str]]:
        """{model name: ["partial"] / ["final"] / both} for what the session runs now."""
        asr = getattr(self.session, "asr", None)
        out: dict[str, list[str]] = {}
        if getattr(asr, "engine", "whisper") == "parakeet":
            spec = BY_VARIANT.get(getattr(asr, "variant", ""), PARAKEET)
            return {spec.name: ["partial", "final"]}
        names = getattr(asr, "names", None)
        if isinstance(names, tuple) and len(names) == 2:
            out.setdefault(names[0], []).append("partial")
            out.setdefault(names[1], []).append("final")
        return out

    def snapshot(self) -> dict:
        """Everything the speech half of the page draws."""
        from ..asr import default_models, reports_no_speech, resolve_device

        asr = getattr(self.session, "asr", None)
        sizes = self._disk()
        jobs = self.downloads.jobs()
        using = self.in_use()
        #: **What the person asked for, and what is actually running — never guessed.**
        #:
        #: Both used to be read off the live transcriber with a hardcoded fallback, which
        #: is wrong in the one direction that matters. `device` fell back to `"cpu"` and
        #: `device_asked` to `"auto"` whenever `asr` was None — and `asr` is None for the
        #: whole warm-up, which is exactly when somebody opens Settings to check whether
        #: the GPU is being used. So on a machine decoding on `large-v3` in CUDA, the page
        #: said "cpu" and the dropdown said "Automatic" until the model had loaded. The
        #: stored preference is the answer to the first question and the profile is where
        #: it lives, so it is read from there and resolved through the real probe, which
        #: is the same `resolve_device` the startup line uses — one answer, not two.
        asked_device = getattr(asr, "_device", None) if asr is not None else None
        if not asked_device:
            asked_device = (getattr(getattr(self.session, "profile", None),
                                    "decode_device", None)
                            or "auto")
        device = getattr(asr, "device", None) if asr is not None else None
        if not device or device == "auto":
            device = resolve_device(asked_device)
        engine_list = engines(self._parakeet_variant(asr))
        backend = parakeet.gpu_backend()[0]
        rows = []
        for spec in SPECS.values():
            here = is_here(spec)
            job = jobs.get(spec.name)
            if spec.engine == "parakeet":
                have = parakeet.installed_bytes(spec.variant)
                # What a download would fetch here: for the GPU build, with its helper.
                size = parakeet.download_size(spec.variant)
            else:
                have = sizes.get(spec.repo)
                size = spec.size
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
                # What the speed was measured on when it was not the GPU the page's
                # footnote names: "" for the Whisper rows and the GPU build, "CPU" for the
                # two ONNX builds.
                "speed_basis": (GPU_BASIS.get(backend, spec.basis) if spec.variant == "gpu"
                                else spec.basis),
                # Which GPU backend the speed is for ("CUDA" or "Vulkan"), for the GPU row.
                "backend": parakeet.BACKEND_LABEL.get(backend, "") if parakeet.is_gpu(spec.variant) else "",
                "note": spec.note,
                "maker": spec.maker,
                "family": spec.family,
                # Why this row cannot be downloaded for use here: its engine's runtime is
                # not installed. "" for every row that can.
                "blocked": parakeet.missing_runtime(spec.variant) if spec.engine == "parakeet" else "",
                "in_use": using.get(spec.name, []),
                "download": job.public() if job is not None and
                job.state in ("running", "paused", "failed") else None,
            })
        # A model named by a flag or a hand-edited profile that is not in the catalog is
        # still the model in use, and the page must not pretend otherwise. One that left
        # the list says so, with the measurements it left on; one Flow never listed says it
        # was chosen outside Flow Home. Either way a model with no silence signal says what
        # that costs, since the badge that used to say it belonged to the catalog rows.
        for name, roles in using.items():
            if name not in SPECS:
                gone = BY_RETIRED.get(name)
                note = "no longer listed - still works" if gone else "chosen outside Flow Home"
                if not reports_no_speech(name):
                    note += "; invents words in silence"
                have = sizes.get(gone.repo) if gone else None
                rows.append({"name": name, "catalog": False, "engine": "whisper", "variant": "",
                             "speed_basis": "", "backend": "", "family": "Whisper",
                             "size": have, "size_text": human(have) if have else "",
                             "installed": True, "blocked": "",
                             "errors": gone.errors if gone else None,
                             "speed": round(1 / gone.rtf, 1) if gone and gone.rtf else None,
                             "note": note, "maker": gone.maker if gone else "",
                             "in_use": roles, "download": None})
        unlisted = self.unlisted()
        unlisted_bytes = sum(size for _spec, size in unlisted)
        cached = (sum(sizes.get(s.repo, 0) for s in (*CATALOG, *RETIRED))
                  + sum(parakeet.installed_bytes(s.variant) for s in PARAKEET_SPECS))
        # A Mac is asked too: Whisper never runs on its GPU (CTranslate2 has no Metal), but
        # Parakeet's GPU build does, and the page names the GPU it would run on.
        info = gpu() if device == "cuda" or sys.platform in ("win32", "darwin") else None
        asked = getattr(asr, "asked", (None, None)) if asr is not None else (None, None)
        if not (isinstance(asked, tuple) and len(asked) == 2):
            asked = (None, None)
        auto_partial, auto_final = default_models(device)
        required = (asked[0] or auto_partial, asked[1] or auto_final)
        if getattr(asr, "engine", "whisper") == "parakeet":
            whisper_names = getattr(self.session, "whisper_model_names", None)
            if callable(whisper_names):
                required = whisper_names() or required
        # Only catalog models can be downloaded here. The offline engine loader
        # resolves local directories, retired models and other launch overrides.
        missing = [row["name"] for row in rows if row["name"] in required
                   and row["name"] in BY_NAME and not row["installed"]]
        return {
            "models": rows,
            "whisper_downloads_needed": missing,
            "engine": getattr(asr, "engine", "whisper"),
            "switch": self._switch(jobs),
            "engines": engine_list,
            "engine_switchable": callable(getattr(self.session, "set_engine", None)),
            "measured_on": MEASURED_ON,
            "device": device,
            "device_asked": asked_device,
            "why_cpu": _why_cpu(device),
            "gpu": info,
            "compute_types": compute_types(device),
            "loading": bool(getattr(asr, "loading", False)),
            "automatic": {"partial": auto_partial, "final": auto_final},
            "chosen": {"partial": asked[0], "final": asked[1]},
            # Models Flow stopped listing that are still on this PC and nothing is using:
            # the page offers to remove them, by name, and never does it unasked.
            "unlisted": {"names": [spec.name for spec, _size in unlisted],
                         "bytes": unlisted_bytes, "text": human(unlisted_bytes)},
            "cache": {"path": cache_dir(),
                      "bytes": cached, "text": human(cached),
                      # Parakeet's own folder, and what an earlier Flow's (sherpa-onnx)
                      # copy still takes — offered for removal, never removed unasked.
                      "parakeet_path": str(parakeet.MODELS_DIR),
                      "legacy_bytes": parakeet.legacy_bytes(),
                      "legacy_text": human(parakeet.legacy_bytes())},
            "swappable": callable(getattr(asr, "swap", None)),
        }


def engines(variant: str = "fp32") -> list[dict]:
    """The speech engines the page's selector offers, and whether each can be chosen here.

    A list rather than two fixed buttons, so a third (Apple's, on a Mac) is one more entry
    and not a restructure. In the order the page draws them: Parakeet first, because it is
    the primary engine on a PC with a GPU (decisions.md 2026-10-05). `available` is whether the *runtime* is installed — the model
    download is a separate step the page offers — and `why` is what to say when it is not.
    Parakeet also carries its two builds and which one is chosen.
    """
    variants = [{"key": spec.variant, "name": spec.name,
                 "label": {"fp32": "Accurate", "int8": "Light", "gpu": "GPU",
                           "v2-int8": "English v2", "v2-gpu": "English v2 GPU"}[spec.variant],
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
         "why": "" if ok else parakeet.ADDON_HINT,
         "installed": bool(parakeet.installed_variants()),
         "threads": parakeet.default_threads(),
         "variant": variant,
         "is_gpu": parakeet.is_gpu(variant),
         "english_only": parakeet.VARIANTS[variant].english_only,
         "backend": parakeet.BACKEND_LABEL.get(parakeet.gpu_backend()[0], ""),
         "variants": variants},
        {"id": "whisper", "label": "Whisper", "maker": "OpenAI",
         "available": True, "why": "", "installed": True},
    ]


def _why_cpu(device: str) -> str:
    if device != "cpu":
        return ""
    try:
        from ..asr import cuda_reason

        return cuda_reason()
    except Exception:
        return ""
