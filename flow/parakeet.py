"""NVIDIA Parakeet TDT English v2 and multilingual v3 through onnx-asr or parakeet.cpp.

**Why this exists.** It is the most accurate speech model Flow has measured, and it runs on
a CPU. 300 EdAcc clips of accented English, errors per 100 words, 2026-10-05, same scorer
(`scripts/accent_bench.wer_counts`) for every column, Parakeet on onnx-asr with 8 threads:

    group        parakeet fp32   parakeet int8   small.en   large-v3 (GTX 1070)
    indian            15.5            18.9          21.9
    japanese          20.3            23.9          23.4
    russian            9.4            10.4          15.1
    spanish           13.0            13.9          16.6
    us-control        17.2            19.9          22.1
    all               14.7            16.9          19.5          16.8

So the full-precision model beats `large-v3` on a GPU, and beats `small.en` in every accent
group, **Japanese-accented English included.** The int8 build does not: 23.9 against
`small.en`'s 23.4 is a tie in practice, and the int8 export run through sherpa-onnx (the
first runtime Flow shipped) was worse still at 26.3 and 17.3 overall. The Japanese gap is
the quantisation and not the model, which is why there are two variants below.

**Speed**, CPU with 8 threads, two full runs each (accuracy and log-probabilities came out
identical; speed moves a little): real-time factor 0.065-0.068 for fp32 (p50 338-349 ms, p95
881-902 ms per clip, load 4.4-4.9 s) and 0.067-0.076 for int8 (p50 350-400 ms, p95
966-1012 ms, load 3.2-3.4 s), against `small.en`'s ~0.54 on the same CPU: 13-15x real time.
`scripts/parakeet_bench.py` reproduces all of it, and writes
`.bench/accent/results-parakeet-<variant>.json`.

**Three variants, because the trade is real.** `fp32` is **2.4 GB** on disk and loads in about five
seconds; `int8` is **640 MB** and loads in about three. Same decode speed. int8 is the one for a
small disk, at 2.2 errors per 100 words more. The third, `gpu`, is below, and is the default
whenever it is downloaded and a backend exists.

**The GPU build** runs parakeet.cpp (MIT) as a helper process on the same weights, quantised to
q8_0 (940 MB), measured 2026-10-05 on the same 300 clips and the GTX 1070 the Whisper rows were
measured on (`scripts/parakeet_bench.py gpu`):

    backend   errors/100   RTF     real time   p50 / p95 per clip   load
    CUDA         14.5      0.020      50x        107 / 229 ms       1.3 s (about 27 s the first time)
    Vulkan       14.5      0.036      27x        211 / 386 ms       1.6 s

Per group (CUDA): indian 15.5, japanese 20.2, russian 9.4, spanish 13.1, us-control 16.4 - level
with fp32 everywhere, so the 8-bit weights cost nothing measurable. Silence: nothing invented on
any of the 8 clips, on either backend. It costs a process, ~1 GB of video memory while loaded
(measured +1.0 GiB CUDA, +0.9 Vulkan, returned when it is unloaded), a 36 MB (Vulkan) or 313 MB
(CUDA) helper, and trust in an executable that is not ours: its SHA-256 is pinned in this file
and checked before every launch (0.05 s for Vulkan's, 0.17 s for CUDA's, measured), and the
helper is bound to 127.0.0.1 and tied to Flow with a Windows Job Object so it cannot listen on
the network or outlive a hard kill. It needs no add-on and no onnxruntime, only a CUDA runtime
(`[cuda]`, NVIDIA's own wheels) or a Vulkan driver.

**On a Mac it is the Metal build** (`metal`, Apple silicon only): parakeet.cpp's own
`macos-metal-arm64` release, a 2.6 MB `.tar.gz` holding a 3.5 MB `parakeet-server` that links
nothing outside the OS (Metal, Accelerate, Foundation; checked with `otool -L`) and needs
macOS 14. Same model file, same HTTP shape, same word-confidence gate. Measured on an Apple
M5 Pro (20-core GPU, macOS 27.2), 2026-12-06, the same 300 clips:

    backend   errors/100   RTF     real time   p50 / p95 per clip   load        footprint
    Metal        14.5      0.010     103x         53 / 112 ms       0.4 s warm  1015 MB

Per group: indian 15.5, japanese 20.3, russian 9.3, spanish 12.9, us-control 16.4 - level with
CUDA's. Silence: nothing invented on any of the 8 clips. Mean word confidence p1 0.53, p5 0.68,
p50 0.89 against CUDA's 0.52 / 0.68 / 0.89, so `clean.WORD_CONF_MIN` (0.45) needs no Mac value.
The first load after the download took 6.9 s (Metal building its pipelines), 0.3-0.4 s after.
What differs is said
where it differs: the archive is a tarball (`_unpack`), the executable needs its mode bits
(`chmod 755`, which a zip on Windows never had to carry), there is no Job Object, so a helper
a hard kill left behind is stopped at the next start instead (`_reap_orphans`), and the memory
it takes is the Mac's unified memory rather than a card's.

**What it costs, stated rather than discovered.**

- The CPU build uses onnx-asr and onnxruntime from the base installation.
- *The model comes from Hugging Face*, `istupakov/parakeet-tdt-0.6b-v3-onnx` (the GPU build's,
  `mudler/parakeet-cpp-gguf`), pinned to one commit (`REVISION`) so a re-upload cannot change
  what a user gets, and every large file is checked against its published SHA-256. The GPU
  build's helper comes from a pinned GitHub release, with hashes for both archive and executable.
- Partials and finals use the same model.
- Parakeet ignores `hotwords`. Flow applies declared corrections after decoding
  and skips the second command pass.
- The model has no silence probability. In measurements on onnx-asr,
  fp32 returned nothing on every one of the 8. int8 invented twice: "Okay." (mean token
  log-probability -0.60, which the filler list catches) and "Ha ha" (-0.90, which
  `clean.TOKEN_LOGPROB_MIN` does); the sherpa int8 build invented "It is." at -1.10. Real
  speech sits at p1 -0.51, p5 -0.28, p50 -0.09 for fp32 and -0.57, -0.40, -0.11 for int8, so
  one threshold serves both. `clean.py` has the numbers and says how thin they are.

**Where the model lives.** `~/.flow/models/<variant name>/`, plain files. **Not the Hugging
Face cache**: onnxruntime 1.30+ refuses external weights reached through cache symlinks
("External data path escapes model dir"), and fp32's encoder is a 41 MB graph plus a 2.4 GB
`.data` file. `fetch()` puts it there — atomically (a scratch directory beside it, renamed
into place), cancellably, and with the size and checksum of every file verified.

**Threads.** `onnx-asr` takes a `SessionOptions`, so `intra_op_num_threads` is set explicitly to
`default_threads()` — 8 or every core on a smaller machine — rather than left to onnxruntime's
own default.

The CPU runtime is imported lazily on load.
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import hmac
import http.client
import importlib.util
import inspect
import io
import math
import os
import secrets
import shutil
import stat
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
import wave
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import numpy as np

from . import SAMPLE_RATE, fs_safe
from .asr import DROP_HISTORY, Drop
from .clean import apply_vocabulary, clean_speech, invented_reason, normalise
from .dev_vocab import DevVocabCorrector
from .lexicon import Lexicon

_ORIG_URLOPEN = urllib.request.urlopen

#: Where Flow keeps what it did not install itself, beside the profile and the voices.
MODELS_DIR = Path.home() / ".flow" / "models"

#: The model, as onnx-asr names it; the same graph in both variants.
ONNX_ASR_NAME = "nemo-parakeet-tdt-0.6b-v3"

#: Where the files come from, and **which commit of it**. A branch name would let a
#: re-upload change what every user gets; a commit hash cannot. Sizes and checksums below
#: match this revision. The old pin (8f23f0c) disappeared upstream on
#: 2026-12-17. All eight files match the original sizes and SHA-256 digests.
REPO = "istupakov/parakeet-tdt-0.6b-v3-onnx"
REVISION = "96a516af41686ac16739edcdf3f3292d8cab5789"


@dataclass(frozen=True)
class File:
    """One file of a model: its size, and its SHA-256 - required, never blank."""

    name: str
    size: int
    sha256: str


#: Files both variants need: the feature extractor graph, the vocabulary, the config.
_SHARED = (
    File("nemo128.onnx", 139_764,
         "a9fde1486ebfcc08f328d75ad4610c67835fea58c73ba57e3209a6f6cf019e9f"),
    # The hub publishes no SHA-256 for files small enough to skip LFS, so these two were
    # downloaded at the original pin on 2026-11-08 and hashed here; each file's git blob id was
    # checked against the hub's tree listing for that commit first. They used to be
    # blank, which let a swapped vocabulary through - it is read as model input.
    File("vocab.txt", 93_939,
         "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"),
    File("config.json", 97,
         "666903c76b9798caf2c210afd4f6cd60b08a8dbf9800ec8d7a3bc0d2148ac466"),
)


@dataclass(frozen=True)
class Variant:
    """One downloadable build of the model."""

    #: Stable build key used by the profile and API.
    key: str
    #: The catalog name and the directory under `MODELS_DIR`.
    name: str
    #: onnx-asr's `quantization` argument.
    quantization: str | None
    files: tuple[File, ...]
    #: Where the files come from, and at which commit. The ONNX builds share one repo; the
    #: GPU build's GGUF is another.
    repo: str = REPO
    revision: str = REVISION
    #: What runs it: "onnx" (onnx-asr, in this process) or "gpu" (parakeet.cpp's server,
    #: a helper process on the GPU).
    runtime: str = "onnx"
    english_only: bool = False
    precision: str = "int8"
    #: onnx-asr model identifier (ignored for `gpu` / `transcribe` runtimes).
    model_name: str = ""
    #: Optional display overrides for Settings -> Speech.
    label: str = ""
    hint: str = ""
    family: str = "Parakeet TDT"
    #: False for non-English-only models where English dev-vocab rules should stay off.
    dev_vocab_supported: bool = True

    @property
    def language(self) -> str:
        if self.label:
            return self.label
        return "English v2" if self.english_only else "Multilingual v3"

    @property
    def bytes(self) -> int:
        return sum(f.size for f in self.files)


VARIANTS: dict[str, Variant] = {
    "fp32": Variant("fp32", "parakeet-tdt-0.6b-v3", None, (
        File("encoder-model.onnx", 41_770_866,
             "98a74b21b4cc0017c1e7030319a4a96f4a9506e50f0708f3a516d02a77c96bb1"),
        File("encoder-model.onnx.data", 2_435_420_160,
             "9a22d372c51455c34f13405da2520baefb7125bd16981397561423ed32d24f36"),
        File("decoder_joint-model.onnx", 72_520_893,
             "e978ddf6688527182c10fde2eb4b83068421648985ef23f7a86be732be8706c1"),
        *_SHARED), precision="fp32"),
    "int8": Variant("int8", "parakeet-tdt-0.6b-v3-int8", "int8", (
        File("encoder-model.int8.onnx", 652_183_999,
             "6139d2fa7e1b086097b277c7149725edbab89cc7c7ae64b23c741be4055aff09"),
        File("decoder_joint-model.int8.onnx", 18_202_004,
             "eea7483ee3d1a30375daedc8ed83e3960c91b098812127a0d99d1c8977667a70"),
        *_SHARED)),
    # The GPU build: parakeet.cpp's GGUF, quantised to q8_0. The same graph as the two above
    # and measured no worse than fp32 (14.5 against 14.7 errors per 100 words), at a
    # quarter the size. Hugging Face `mudler/parakeet-cpp-gguf`, one commit.
    "gpu": Variant("gpu", "parakeet-tdt-0.6b-v3-gpu", None, (
        File("tdt-0.6b-v3-q8_0.gguf", 940_663_680,
             "4d69a4a6683f4f2d952bad794c1357ca6eb628027695b4699c5a9ad4cd07d757"),),
        repo="mudler/parakeet-cpp-gguf",
        revision="741158ae71e64ef5c89385862c18f777d07a97a1", runtime="gpu", precision="Q8_0"),
    "v2-int8": Variant(
        "v2-int8", "parakeet-tdt-0.6b-v2-int8", "int8",
        (
            File("encoder-model.int8.onnx", 652_184_014,
                          "3e0581fda6ab843888b51e56d7ee78b6d5bc3237ec113af1f732d1d5286aa155"),
            File("decoder_joint-model.int8.onnx", 8_998_286,
                          "a449f49acd68979d418651dd2dcb737cc0f1bf0225e009e29ee326354edbf7d3"),
            File("nemo128.onnx", 139_764,
                          "a9fde1486ebfcc08f328d75ad4610c67835fea58c73ba57e3209a6f6cf019e9f"),
            File("vocab.txt", 9_384,
                          "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d"),
            File("config.json", 97,
                          "666903c76b9798caf2c210afd4f6cd60b08a8dbf9800ec8d7a3bc0d2148ac466"),
        ),
        repo="istupakov/parakeet-tdt-0.6b-v2-onnx",
        revision="adf8a747f5575a5305f17542fba5c695b2adea18",
        english_only=True,
    ),
    "v2-gpu": Variant("v2-gpu", "parakeet-tdt-0.6b-v2-gpu", None, (
        File("tdt-0.6b-v2-q8_0.gguf", 903_835_936,
             "2027e2e1a4dc60ccdd8558f93b15e7c0db4ef8895b4e82e889f3a6275d8119c6"),),
        repo="mudler/parakeet-cpp-gguf",
        revision="07a08a3a405d20c5434b9a1442f6e6cf571f57ad", runtime="gpu",
        english_only=True, precision="Q8_0"),
    # Opt-in Hindi (Rich Orthography: Devanagari with punctuation & digits) via onnx-asr.
    "koyal-hi-int8": Variant(
        "koyal-hi-int8", "koyal-hi-120m-1.0-int8", "int8",
        (
            File("encoder-model.int8.onnx", 185_341_627,
                 "105864927eba071e4974397d7034921f053ee96083a6a56a6a06160ef99612c2"),
            File("decoder_joint-model.int8.onnx", 15_525_158,
                 "968a68c582b2fe6b396ea3ecba2cb1be7dbf009283c2d284cac3ca6928942cbe"),
            File("vocab.txt", 6_038,
                 "2b079c26dfcb4e9246f9703f1f16aff11b1abd2950d28ca1d9af5a1cd79d6e54"),
            File("config.json", 265,
                 "81f3716a75219511ecec12e9df30080c50e7fc17cf4f48eb985bd0e98d6a3336"),
        ),
        repo="adalat-ai/koyal-hi-120m-1.0-onnx",
        revision="7430294230d0eb468efaba028bf410226a8c5ca4",
        model_name="nemo-conformer-tdt",
        label="Hindi (Koyal)",
        hint="Hindi Devanagari with punctuation · CPU",
        family="Koyal TDT",
        dev_vocab_supported=False,
    ),
    # Opt-in English + Hindi + 28 other languages via transcribe.cpp v0.6.0 (pure ctypes).
    "qwen3-0.6b": Variant(
        "qwen3-0.6b", "qwen3-asr-0.6b-q8_0", None,
        (
            File("Qwen3-ASR-0.6B-Q8_0.gguf", 850_423_456,
                 "f081b2d5e23bd669d92cc331d722a8a0681943b8e6f34b48996fd5c319b5acd8"),
        ),
        repo="handy-computer/Qwen3-ASR-0.6B-gguf",
        revision="7e7c69a577fa2725dfedbe34b5e999336e30a19b",
        runtime="transcribe",
        precision="Q8_0",
        label="English & Hindi (Qwen3)",
        hint="30 languages including English & Hindi",
        family="Qwen3-ASR",
    ),
}

#: About how long `load()` takes, in seconds, for the page to say "(about 3 s)". Measured
#: 2026-10-05 on this machine: fp32 4.4-4.9 s, int8 3.2-3.4 s. A promise of the order of
#: magnitude, not of the second - a colder disk or a smaller CPU takes longer. The GPU
#: build's depends on the backend, in `GPU_LOAD_SEC`.
LOAD_SEC = {"fp32": 5, "int8": 3, "v2-int8": 3, "koyal-hi-int8": 1, "qwen3-0.6b": 1}


def is_gpu(key: str | None) -> bool:
    return key in VARIANTS and VARIANTS[key].runtime == "gpu"


def is_transcribe(key: str | None) -> bool:
    return key in VARIANTS and VARIANTS[key].runtime == "transcribe"


def load_seconds(key: str) -> int | None:
    """About how long variant `key` takes to load here, for the page; None when unknown."""
    if is_gpu(key):
        backend = gpu_backend()[0]
        if backend in GPU_FIRST_LOAD_SEC and not (runtime_dir(backend) / LOADED_MARKER).exists():
            return GPU_FIRST_LOAD_SEC[backend]
        return GPU_LOAD_SEC.get(backend)
    return LOAD_SEC.get(key)

#: What the profile may hold: a variant, or "auto" — fp32 if it is here, else int8 if that
#: is, else fp32 (which is what will be downloaded).
VARIANT_CHOICES = ("auto", *VARIANTS)

#: What the first Parakeet (sherpa-onnx, int8) left on disk. Not read by this runtime, and
#: not deleted behind anybody's back: the Models page offers to remove it.
LEGACY_NAME = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
LEGACY_FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")

#: Per-socket-operation timeout while downloading. Not a deadline for the whole fetch,
#: which is gigabytes; a connection that has stopped answering is what this catches.
FETCH_TIMEOUT_SEC = 30.0
_CHUNK = 1024 * 1024

#: `intra_op_num_threads`. **8, or every core on a smaller machine.** The speeds above were
#: measured at 8 threads on a 24-thread box; a recogniser that takes every core of a 4-core
#: laptop starves the UI thread it shares the process with.
MAX_THREADS = 8


def default_threads() -> int:
    return max(1, min(MAX_THREADS, os.cpu_count() or 1))


class NotAvailable(RuntimeError):
    """This machine cannot run the Parakeet engine, with the reason in the message.

    Report the reason in setup so the user can repair or retry the requested build.
    """


class GpuStartFailed(NotAvailable):
    """The installed GPU helper could not initialize or decode its warm-up."""


class Cancelled(Exception):
    """`fetch(cancelled=...)` was told to stop. Not a failure, so not a `NotAvailable`."""


# -- is it here? ---------------------------------------------------------------

#: What to say when the runtime is missing, in one place so the probe and the import agree.
INSTALL_HINT = ("the Parakeet runtime is missing - reinstall Flow or run uv sync "
                "from the source checkout to restore onnx-asr")


def runtime_installed() -> tuple[bool, str]:
    """`(usable, why not)` for `onnx-asr` and `onnxruntime`, without importing either.

    The probe avoids loading native libraries before the selected model needs them.
    """
    for module in ("onnx_asr", "onnxruntime"):
        if sys.modules.get(module) is not None:
            continue
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            return False, INSTALL_HINT
    return True, ""


# -- the GPU build: parakeet.cpp's server as a helper process --------------------------

#: parakeet.cpp (MIT, github.com/mudler/parakeet.cpp), the release the helper comes from. A
#: tag and not a branch, and each zip is pinned by SHA-256 below — the digests GitHub itself
#: publishes for the assets, which match the ones computed from the downloads.
CPP_REPO = "mudler/parakeet.cpp"
CPP_VERSION = "v0.6.1"
#: The helper's file name in the Windows releases. The macOS release's has no extension, so
#: each `Runtime` carries its own (`Runtime.exe`); this stays for what is Windows by
#: construction (Setup's CUDA payload, `cuda_setup.py`).
SERVER_EXE = "parakeet-server.exe"

#: What `LOAD_SEC` is for the GPU build, by backend. Steady state is about a second and a
#: half (1.3 s CUDA, 1.2-1.6 s Vulkan, warm-up decode included). The **first** CUDA load on a
#: Pascal card (sm_61, which the release was not built for, so the kernels are JIT-compiled
#: from PTX) took **26.9 s** with the driver's cache disabled and 16 s in an earlier run, and
#: is fast once the driver has cached them. Flow cannot see that cache, so it remembers its
#: own first success in a marker file beside the helper and promises 30 s until it exists.
#: Metal, measured on an M5 Pro: 6.9 s the first time (pipelines compiled, the model just
#: downloaded), 0.3-0.4 s every time after, warm-up decode included.
GPU_LOAD_SEC = {"cuda": 2, "vulkan": 2, "metal": 1}
GPU_FIRST_LOAD_SEC = {"cuda": 30, "metal": 10}
LOADED_MARKER = ".loaded"


@dataclass(frozen=True)
class Runtime:
    """One backend's helper, as released: the archive, and the executable inside it.

    `zip` is the release archive whatever its format - a `.zip` for Windows, a `.tar.gz`
    for macOS (`_unpack` reads both by the name's suffix). The field kept its name because
    Setup's pins and the Models page's sizes read it.
    """

    backend: str
    zip: File
    #: SHA-256 and size of the extracted server executable. Pinned rather than recorded
    #: at install, so a file swapped on disk after the download is caught too — Flow is
    #: about to *execute* it, which is why it is hashed again before every launch.
    exe_sha256: str
    exe_bytes: int
    #: The executable's name inside the archive and on disk.
    exe: str = SERVER_EXE

    @property
    def dirname(self) -> str:
        return f"parakeet-cpp-{CPP_VERSION}-{self.backend}"


RUNTIMES: dict[str, Runtime] = {
    "cuda": Runtime(
        "cuda",
        File(f"parakeet-{CPP_VERSION}-bin-win-cuda-x64.zip", 313_314_291,
             "561880a4392048b169522d35545d03282f6baf2964c0f5ada77efed4074ed389"),
        "719d9400d498e77c6eb84d04489ac11266d56a19cbfa69d8697fb6a27bc3daac", 169_806_848),
    "vulkan": Runtime(
        "vulkan",
        File(f"parakeet-{CPP_VERSION}-bin-win-vulkan-x64.zip", 36_194_416,
             "1b9adfb041394ebd016865a15699614a3c095876e07e7c3d67669d5a00cdda86"),
        "0c834c36dfc2ceab0d25ade2633b7605b314ef0869dee45aa9716c7919e7b715", 59_278_848),
    # Apple silicon. Downloaded 2026-12-06 and hashed on an M5 Pro: the archive's SHA-256 is
    # the digest GitHub publishes for the asset, and the server inside it is a thin arm64
    # Mach-O, ad-hoc (linker) signed, minimum macOS 14.0, linking only system frameworks.
    "metal": Runtime(
        "metal",
        File(f"parakeet-{CPP_VERSION}-bin-macos-metal-arm64.tar.gz", 2_587_801,
             "bc97b5e6253e928d1127f48f08242324317495ef8708e31db1e09b9537d1bb74"),
        "868881f3da9bc9c5e72e57fe0d9e8a66bb84199cb374b7814e159d4f5917c6ba", 3_508_784,
        exe="parakeet-server"),
}

#: What the CUDA helper links beside the system: the runtime and cuBLAS, both from NVIDIA's
#: own wheels (`[cuda]`), never from a zip of somebody's making. Checked with a dependency
#: listing of the executable and by running it with nothing else on its PATH.
CUDA_DLLS = ("cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll")

BACKEND_LABEL = {"cuda": "CUDA", "vulkan": "Vulkan", "metal": "Metal"}

_backend_cache: tuple[str, str] | None = None
_nvidia_cache: bool | None = None


def _nvidia_smi() -> str | None:
    from .refine import trusted

    # Match Setup's Windows driver locations before looking on PATH.
    for variable, relative in (
        ("SystemRoot", "System32/nvidia-smi.exe"),
        ("ProgramFiles", "NVIDIA Corporation/NVSMI/nvidia-smi.exe"),
    ):
        root = os.environ.get(variable)
        if root:
            candidate = Path(root) / relative
            if trusted(str(candidate)) and candidate.is_file():
                return str(candidate)
    if os.name != "nt" and Path("/usr/bin/nvidia-smi").is_file():
        return "/usr/bin/nvidia-smi"
    return trusted(shutil.which("nvidia-smi"))


def _nvidia_present() -> bool:
    """Whether `nvidia-smi` sees a GPU. Asked once: the card does not change mid-session."""
    global _nvidia_cache
    if _nvidia_cache is None:
        _nvidia_cache = False
        try:
            exe = _nvidia_smi()
        except (OSError, AttributeError):
            # `shutil.which` on a Python whose `sys.platform` says win32 but is not
            # Windows (a test pretending to be one, on a Mac) reaches `_winapi`, which is
            # None there. A probe that cannot run is "no NVIDIA GPU", not a crash.
            exe = None
        if exe:
            try:
                out = subprocess.run([exe, "-L"], capture_output=True, text=True, timeout=10,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                _nvidia_cache = out.returncode == 0 and "GPU" in out.stdout
            except (OSError, subprocess.SubprocessError):
                pass
    return _nvidia_cache


def cuda_dirs() -> list[str]:
    """Directories that together hold every DLL the CUDA helper needs, or [] if one is missing.

    Windows Setup's private libraries first, followed by the NVIDIA wheels and PATH.
    """
    from .asr import _wheel_dll_dirs

    # shutil.which uses PATHEXT on Windows, which normally omits .DLL.
    cwd_real = os.path.realpath(os.getcwd())
    path_dirs: list[str] = []
    for raw_entry in os.get_exec_path():
        entry = raw_entry.strip('"')
        if not entry or not os.path.isabs(entry):
            continue
        if sys.platform == "win32" and not os.path.splitdrive(entry)[0]:
            continue
        if os.path.realpath(entry) == cwd_real:
            continue
        path_dirs.append(entry)
    found: dict[str, str] = {}
    setup_dirs = [str(Path(sys.executable).parent / "cuda")] if getattr(sys, "frozen", False) else []
    for directory in setup_dirs + _wheel_dll_dirs() + path_dirs:
        for name in CUDA_DLLS:
            if name not in found and (Path(directory) / name).is_file():
                found[name] = directory
        if len(found) == len(CUDA_DLLS):
            return sorted(set(found.values()))
    return []


def _vulkan_loader() -> bool:
    """Whether the loader can open a Vulkan instance with a physical device."""
    try:
        import ctypes

        class InstanceInfo(ctypes.Structure):
            _fields_ = [
                ("sType", ctypes.c_uint32), ("pNext", ctypes.c_void_p),
                ("flags", ctypes.c_uint32), ("pApplicationInfo", ctypes.c_void_p),
                ("enabledLayerCount", ctypes.c_uint32), ("ppEnabledLayerNames", ctypes.c_void_p),
                ("enabledExtensionCount", ctypes.c_uint32),
                ("ppEnabledExtensionNames", ctypes.c_void_p),
            ]

        vulkan = ctypes.WinDLL("vulkan-1.dll")
        create = vulkan.vkCreateInstance
        create.argtypes = (
            ctypes.POINTER(InstanceInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        enumerate_devices = vulkan.vkEnumeratePhysicalDevices
        enumerate_devices.argtypes = (
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p)
        destroy = vulkan.vkDestroyInstance
        destroy.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        destroy.restype = None
        instance = ctypes.c_void_p()
        info = InstanceInfo(sType=1)  # VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO
        if create(ctypes.byref(info), None, ctypes.byref(instance)) != 0:
            return False
        try:
            count = ctypes.c_uint32()
            return enumerate_devices(instance, ctypes.byref(count), None) == 0 and count.value > 0
        finally:
            destroy(instance, None)
    except (OSError, AttributeError):
        return False


def _apple_silicon() -> bool:
    """Whether this Mac has an Apple GPU, which every Apple silicon Mac has, with Metal.

    Asked of the kernel and not of `platform.machine()` alone: a Python running under
    Rosetta reports x86_64 on an arm64 Mac, and the arm64 helper would still run there
    natively. `hw.optional.arm64` is 1 on Apple silicon whatever the caller's architecture.
    """
    import platform

    if platform.machine() == "arm64":
        return True
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], capture_output=True,
                             text=True, timeout=5)
        return out.stdout.strip() == "1"
    except (OSError, subprocess.SubprocessError):
        return False


def _detect_backend() -> tuple[str, str]:
    """`(backend, why not)`: "cuda", "vulkan", "metal", or "" with the reason there is none.

    On a Mac the answer is Metal on Apple silicon and nothing on an Intel Mac: parakeet.cpp
    ships only a CPU build for macOS x64, which is not a GPU build, and the ONNX builds are
    already Flow's answer for a CPU (not measured against each other: no Intel Mac here).
    """
    if sys.platform == "darwin":
        if _apple_silicon():
            return "metal", ""
        return "", "the GPU build of Parakeet needs Apple silicon on a Mac (Metal)"
    if sys.platform != "win32":
        return "", "the GPU build of Parakeet runs on Windows and Apple silicon Macs only"
    nvidia = _nvidia_present()
    if nvidia and cuda_dirs():
        return "cuda", ""
    if _vulkan_loader():
        return "vulkan", ""
    if nvidia:
        action = ('run Flow Setup and select NVIDIA CUDA acceleration'
                  if getattr(sys, "frozen", False) else 'uv pip install -e ".[cuda]"')
        return "", f"an NVIDIA GPU was found but the CUDA runtime is missing - {action}"
    return "", "no GPU with a CUDA or Vulkan driver was found"


def clear_backend_cache() -> None:
    """Clear cached GPU backend detection so the next query re-probes hardware."""
    global _backend_cache, _nvidia_cache
    _backend_cache = None
    _nvidia_cache = None


def gpu_backend(*, refresh: bool = False) -> tuple[str, str]:
    """Which backend the GPU build would use on this PC, once: CUDA when the runtime is here
    and an NVIDIA GPU is, else Vulkan (any Vulkan GPU, no CUDA needed), else none."""
    global _backend_cache
    if refresh:
        clear_backend_cache()
    if _backend_cache is None:
        _backend_cache = _detect_backend()
    return _backend_cache


def runtime_dir(backend: str) -> Path:
    return MODELS_DIR / RUNTIMES[backend].dirname


def runtime_present(backend: str) -> bool:
    """Whether the helper for `backend` is installed: its executable, at the pinned size.

    A stat and not a hash — this is asked every time the page polls. The hash is checked
    where it matters, before the file is run (`verify_runtime`).
    """
    runtime = RUNTIMES.get(backend)
    if runtime is None:
        return False
    exe = runtime_dir(backend) / runtime.exe
    try:
        return exe.is_file() and exe.stat().st_size == runtime.exe_bytes
    except OSError:
        return False


def _expected_runtime_sha256(exe: Path) -> str | None:
    """Return pinned SHA-256 when *exe* is one of Flow's managed parakeet-server paths."""
    try:
        resolved = exe.resolve(strict=False)
    except OSError:
        resolved = exe
    for backend, runtime in RUNTIMES.items():
        candidate = runtime_dir(backend) / runtime.exe
        try:
            if exe == candidate or resolved == candidate.resolve(strict=False):
                return runtime.exe_sha256
        except OSError:
            if exe == candidate:
                return runtime.exe_sha256
    return None


def verify_runtime(backend: str) -> Path:
    """The helper's path, once its ownership, permissions, and SHA-256 have been checked.

    Run before **every** launch. Hashing the 170 MB CUDA executable takes about 0.2 s
    (measured, warm cache), which is cheap beside the seconds the load costs, and the
    alternative is executing whatever a file on disk has become since it was verified.
    """
    runtime = RUNTIMES[backend]
    exe = runtime_dir(backend) / runtime.exe
    if fs_safe.is_link(exe) or fs_safe.is_link(exe.parent):
        raise NotAvailable(f"{runtime.exe} cannot be a symbolic link - not running it. "
                           f"Delete {exe.parent} and download it again")
    if not runtime_present(backend):
        raise NotAvailable(f"the GPU helper is not installed yet ({exe})")
    if os.name == "posix" and not runtime.exe.endswith(".exe"):
        try:
            fs_safe.verify_owned_executable(exe, expected_sha256=runtime.exe_sha256)
            return exe
        except OSError as exc:
            if "digest mismatch" in str(exc):
                raise NotAvailable(
                    f"{runtime.exe} does not match the release it was downloaded from "
                    f"- not running it. Delete {exe.parent} and download it again"
                ) from exc
            raise NotAvailable(f"the GPU helper failed verification ({exc})") from exc
    if os.name == "posix":
        try:
            st = exe.stat()
            pst = exe.parent.stat()
            uid = os.getuid()
            if st.st_uid not in (uid, 0) or pst.st_uid not in (uid, 0):
                raise OSError("Executable has untrusted owner")
            if (st.st_mode & 0o022) != 0 or (pst.st_mode & 0o022) != 0:
                raise OSError("Executable or parent directory is group- or world-writable")
        except OSError as exc:
            raise NotAvailable(f"the GPU helper failed verification ({exc})") from exc
    try:
        fd = os.open(exe, fs_safe._nofollow_read_flags())
        fd_owned = False
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("Not a regular file")
            with os.fdopen(fd, "rb") as handle:
                fd_owned = True
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
        finally:
            if not fd_owned:
                fs_safe._close_quietly(fd)
    except OSError as exc:
        raise NotAvailable(f"could not read the GPU helper: {exc}") from exc
    if not hmac.compare_digest(digest.lower(), runtime.exe_sha256.lower()):
        raise NotAvailable(f"{runtime.exe} does not match the release it was downloaded from "
                           f"- not running it. Delete {exe.parent} and download it again")
    return exe


def variant_runtime(key: str | None) -> tuple[bool, str]:
    """`(usable, why not)` for what variant `key` runs on: onnx-asr for fp32 and int8, a GPU
    backend for the GPU build, or transcribe.cpp for Qwen3. No key means ONNX."""
    if is_gpu(key):
        backend, why = gpu_backend()
        if backend and key not in QUALIFIED_BUILDS.get(backend, ()):
            return False, f"Use the CPU build for English on {backend}."
        return bool(backend), why
    if is_transcribe(key):
        from . import transcribe_runtime

        rt, why = transcribe_runtime.platform_runtime()
        return rt is not None, why
    return runtime_installed()


def missing_runtime(key: str | None) -> str:
    """Explain why the selected build cannot run here, or return an empty string."""
    ok, why = variant_runtime(key)
    if ok:
        return ""
    if is_gpu(key) or is_transcribe(key):
        return why
    return INSTALL_HINT


def download_size(key: str) -> int:
    """Bytes a fresh download of variant `key` would fetch here: the model, plus the GPU
    build's helper when the backend's is not installed."""
    total = VARIANTS[key].bytes
    if is_gpu(key):
        backend = gpu_backend()[0]
        if backend in RUNTIMES and not runtime_present(backend):
            total += RUNTIMES[backend].zip.size
    elif is_transcribe(key):
        from . import transcribe_runtime

        rt, _ = transcribe_runtime.platform_runtime()
        if rt is not None and not transcribe_runtime.runtime_present(rt):
            total += rt.archive_size
    return total


def sources(key: str) -> str:
    """Where a download of variant `key` comes from, for the line that says so first."""
    return "huggingface.co and github.com" if (is_gpu(key) or is_transcribe(key)) else "huggingface.co"


def variant_dir(key: str) -> Path:
    return MODELS_DIR / VARIANTS[key].name


_SMALL_MODEL_FILE_MAX_BYTES = 10 * 1024 * 1024


def model_present(key: str, model_dir: Path | None = None, *,
                  verify_small_hashes: bool = False) -> bool:
    """Whether every file of variant `key` is in its directory, at exactly the right size.
    For the GPU build that includes the helper for the backend this PC would use.

    Refuses symlinks/junctions on `root` and every model file. When
    `verify_small_hashes` is True (used at CPU load time), also verifies SHA-256 for
    small metadata/preprocessor files (`<= 10 MiB`), while keeping fast exact byte-size
    checks for multi-hundred-MB `.onnx` weights.
    """
    root = Path(model_dir) if model_dir else variant_dir(key)
    if fs_safe.is_link(root):
        return False
    try:
        if not root.is_dir():
            return False
        for f in VARIANTS[key].files:
            path = root / f.name
            if fs_safe.is_link(path) or not path.is_file() or path.stat().st_size != f.size:
                return False
            if verify_small_hashes and f.size <= _SMALL_MODEL_FILE_MAX_BYTES:
                data = fs_safe.open_read_nofollow(path, max_bytes=_SMALL_MODEL_FILE_MAX_BYTES)
                if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), f.sha256.lower()):
                    return False
        files = True
    except (OSError, ValueError):
        return False
    if not files or model_dir is not None:
        return files
    if is_gpu(key):
        # The GPU build is the model *and* the helper for the backend this PC would use.
        backend = gpu_backend()[0]
        return bool(backend) and runtime_present(backend)
    if is_transcribe(key):
        from . import transcribe_runtime

        rt, _ = transcribe_runtime.platform_runtime()
        return rt is not None and transcribe_runtime.runtime_present(rt)
    return files


# A build enters these lists after qualifying on that hardware path. The shipped
# GPU weights remain the control on each GPU backend.
QUALIFIED_BUILDS = {
    "cpu": ("int8", "v2-int8"),
    "cuda": ("gpu", "v2-gpu"),
    "vulkan": ("gpu",),
    "metal": ("gpu", "v2-gpu"),
}


#: Opt-in Hindi / multilingual additions shown in Settings -> Speech after the primary
#: English & Multilingual Parakeet builds (never auto-selected as default on first run).
OPT_IN_BUILDS = ("qwen3-0.6b", "koyal-hi-int8")


def language_choices(backend: str, saved: str = "", *, use_cache: bool = True) -> tuple[str, tuple[str, ...]]:
    """Resolve qualified builds for startup and Settings, keeping English Parakeet default."""
    accelerated = qualified_builds(backend) if backend else ()
    cpu = qualified_builds("cpu")
    saved_variant = VARIANTS.get(saved)

    def choose(english: bool) -> str:
        candidates = [key for key in (*accelerated, *cpu)
                      if VARIANTS[key].english_only == english and key not in OPT_IN_BUILDS]
        if use_cache and saved_variant and saved not in OPT_IN_BUILDS:
            if saved in candidates:
                return saved
            # A failed helper can leave GPU weights on disk. Prefer cached
            # builds on the hardware that last worked, then any other cache.
            for key in sorted(candidates, key=lambda k: is_gpu(k) != is_gpu(saved)):
                if model_present(key):
                    return key
        return candidates[0] if candidates else preferred_build(english, cpu=True)

    english, multilingual = choose(True), choose(False)
    extras = tuple(key for key in OPT_IN_BUILDS if key in VARIANTS and not missing_runtime(key))
    choices = tuple(key for key in (english, multilingual) if key in accelerated or key in cpu) + extras
    if saved in extras:
        selected = saved
    elif saved_variant and saved not in OPT_IN_BUILDS and not saved_variant.english_only:
        selected = multilingual
    else:
        selected = english
    return selected, choices


def preferred_build(english: bool, *, cpu: bool = False) -> str:
    """Select hardware within one language choice, even before its weights are cached."""
    accelerated = () if cpu else QUALIFIED_BUILDS.get(gpu_backend()[0], ())
    return next(key for key in (*accelerated, *QUALIFIED_BUILDS["cpu"])
                if VARIANTS[key].english_only == english)


def qualified_builds(backend: str) -> tuple[str, ...]:
    """Prefer the smallest multilingual build and collapse equivalent weight choices."""
    choices = QUALIFIED_BUILDS.get(backend, ())
    if backend == "cpu" and sys.platform == "win32":
        choices += ("fp32",)
    keys = sorted(choices,
                  key=lambda key: (VARIANTS[key].english_only, VARIANTS[key].bytes))
    seen = set()
    result = []
    for key in keys:
        variant = VARIANTS[key]
        choice = (variant.english_only, variant.precision)
        if choice not in seen and not missing_runtime(key):
            seen.add(choice)
            result.append(key)
    return tuple(result)


def installed_variants() -> list[str]:
    return [key for key in VARIANTS if model_present(key)]


def resolve_variant(asked: str | None) -> str:
    """Auto means English on qualified hardware, regardless of cached weights."""
    return asked if asked in VARIANTS else preferred_build(True)


def installed_bytes(key: str, model_dir: Path | None = None) -> int:
    """What variant `key` takes on disk, for the Models page's size column. 0 when absent."""
    root = Path(model_dir) if model_dir else variant_dir(key)
    try:
        total = sum((root / f.name).stat().st_size for f in VARIANTS[key].files)
    except OSError:
        return 0
    if is_gpu(key) and model_dir is None:
        backend = gpu_backend()[0]
        if backend and runtime_present(backend):
            total += RUNTIMES[backend].exe_bytes
    elif is_transcribe(key) and model_dir is None:
        from . import transcribe_runtime

        rt, _ = transcribe_runtime.platform_runtime()
        if rt is not None and transcribe_runtime.runtime_present(rt):
            total += sum(f.size for f in rt.files)
    return total


def available(key: str | None = None, model_dir: Path | None = None) -> tuple[bool, str]:
    """`(usable, why not)`: the runtime is installed and variant `key` is on disk.

    Cheap and read-only — it never imports the runtime and never downloads, so it is
    safe to ask at startup. Fetching is `fetch()`'s job, and is only done on request.
    """
    key = key or resolve_variant("auto")
    ok, why = variant_runtime(key)
    if not ok:
        return False, why
    if not model_present(key, model_dir):
        root = Path(model_dir) if model_dir else variant_dir(key)
        return False, f"model not downloaded yet ({root})"
    return True, ""


def legacy_dir() -> Path:
    return MODELS_DIR / LEGACY_NAME


def _legacy_files() -> list[tuple[Path, int]]:
    """Only regular files under Flow's obsolete model directory are eligible."""
    root = legacy_dir()
    try:
        for parent in (MODELS_DIR.parent, MODELS_DIR, root):
            info = parent.lstat()
            if (not stat.S_ISDIR(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                return []
        files = []
        for name in LEGACY_FILES:
            child = root / name
            try:
                info = child.lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                continue
            files.append((child, info.st_size))
        return files
    except OSError:
        return []


def legacy_bytes() -> int:
    """Bytes that can be reclaimed from Flow's original Parakeet download."""
    return sum(size for _, size in _legacy_files())


def remove_legacy() -> bool:
    """Delete the old download after checking ownership again at the point of use."""
    files = _legacy_files()
    if not files:
        return False
    try:
        for child, _ in files:
            child.unlink()
    except OSError:
        return False
    try:
        legacy_dir().rmdir()
    except OSError:
        pass  # Any files outside the old model's manifest stay in the directory.
    return True


# -- getting it ----------------------------------------------------------------


def hub_url(name: str, repo: str = REPO, revision: str = REVISION) -> str:
    """Where one file of a model is, at a pinned revision."""
    return f"https://huggingface.co/{repo}/resolve/{revision}/{name}"


def release_url(name: str, repo: str = CPP_REPO, version: str = CPP_VERSION) -> str:
    """Where one asset of a parakeet.cpp release is, at a pinned tag."""
    return f"https://github.com/{repo}/releases/download/{version}/{name}"


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block HTTP/FTP downgrades during model and helper downloads."""

    def __init__(self, allow_file: bool = False) -> None:
        self._allowed = ("https", "file") if allow_file else ("https",)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        scheme = urllib.parse.urlparse(target).scheme.lower()
        if scheme not in self._allowed:
            raise NotAvailable(f"blocked insecure redirect to {scheme or 'unknown'}://")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url: str, out: Path, file: File, before: int, total: int,
              progress, cancelled, *, resume: bool = False) -> None:
    """One file, to `out`, with its size and checksum verified. Raises on any mismatch."""
    initial_scheme = urllib.parse.urlparse(url).scheme.lower()
    if initial_scheme not in ("https", "file"):
        raise NotAvailable(f"unsupported download URL scheme: {initial_scheme or 'none'}")
    allow_file = initial_scheme == "file"
    allowed_schemes = ("https", "file") if allow_file else ("https",)

    got = out.stat().st_size if resume and out.exists() else 0
    if got >= file.size:
        got = 0
    headers = {"User-Agent": "flow"}
    if got:
        headers["Range"] = f"bytes={got}-"
    request = urllib.request.Request(url, headers=headers)
    digest = hashlib.sha256()
    try:
        if urllib.request.urlopen is not _ORIG_URLOPEN:
            opening = urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SEC)
        else:
            opener = urllib.request.build_opener(_SafeRedirectHandler(allow_file=allow_file))
            opening = opener.open(request, timeout=FETCH_TIMEOUT_SEC)
        with opening as answer:
            final_url = answer.geturl() if hasattr(answer, "geturl") else ""
            if isinstance(final_url, str) and final_url:
                final_scheme = urllib.parse.urlparse(final_url).scheme.lower()
                if final_scheme and final_scheme not in allowed_schemes:
                    raise NotAvailable(f"blocked insecure redirect to {final_scheme}://")
            continued = bool(got) and getattr(answer, "status", None) == 206
            if continued:
                content_range = answer.headers.get("Content-Range", "")
                if not content_range.startswith(f"bytes {got}-"):
                    raise NotAvailable(f"{file.name} returned the wrong resume range")
                with open(out, "rb") as prefix:
                    for chunk in iter(lambda: prefix.read(_CHUNK), b""):
                        digest.update(chunk)
            else:
                got = 0
            said = answer.headers.get("Content-Length")
            expected = file.size - got if continued else file.size
            if said and int(said) != expected:
                raise NotAvailable(
                    f"{file.name} is {said} bytes on the server, expected {expected}")
            with open(out, "ab" if continued else "wb") as sink:
                while True:
                    if cancelled is not None and cancelled():
                        raise Cancelled()
                    chunk = answer.read(_CHUNK)
                    if not chunk:
                        break
                    if got + len(chunk) > file.size:
                        raise NotAvailable(f"{file.name} exceeded expected size {file.size}")
                    sink.write(chunk)
                    digest.update(chunk)
                    got += len(chunk)
                    if progress is not None:
                        progress(before + got, total)
    except (OSError, ValueError) as exc:
        raise NotAvailable(f"download failed: {exc}") from exc
    if got != file.size:
        raise NotAvailable(f"{file.name} is {got} bytes, expected {file.size}")
    # No "if file.sha256": a blank checksum is a download nobody verified, so it fails
    # here rather than passing as if it had matched.
    if digest.hexdigest() != file.sha256:
        raise NotAvailable(f"{file.name} failed its checksum")


def _scratch(parent: Path) -> Path:
    """A fresh directory beside the model, that becomes the model when it is renamed.

    **Not `tempfile.mkdtemp`.** On Windows, Python 3.12.4+ gives a `mkdtemp` directory a
    protected ACL - SYSTEM, Administrators and OWNER RIGHTS, nothing inherited - and the
    rename into `~/.flow/models` keeps it. A model folder is then readable only by the
    identity that downloaded it: found 2026-10-05, when two builds fetched under another
    identity were "Access is denied" to the owner's own Flow and showed as not downloaded.
    A plain `mkdir` inherits the parent's ACL, as every other folder Flow makes does; the
    random suffix is the only part of `mkdtemp` this needed.
    """
    try:
        parent.mkdir(parents=True, exist_ok=True)
        scratch = parent / f".parakeet-{uuid.uuid4().hex}"
        scratch.mkdir()
        return scratch
    except OSError as exc:
        raise NotAvailable(f"cannot write to {parent}: {exc}") from exc


@contextlib.contextmanager
def _resume_scratch(resume: dict | None, key: str, parent: Path, cancelled, pausing):
    saved = Path(resume[key]) if resume and resume.get(key) else None
    scratch = saved if saved is not None and saved.is_dir() else _scratch(parent)
    if resume is not None:
        resume[key] = scratch
    try:
        yield saved, scratch
    except BaseException:
        keep = cancelled is not None and cancelled() and pausing is not None and pausing()
        if not keep:
            shutil.rmtree(scratch, ignore_errors=True)
        raise
    else:
        if resume is not None:
            resume.pop(key, None)


def _install(scratch: Path, dest: Path, what: str) -> None:
    """Move a finished scratch directory into place, preserving any existing copy on error."""
    backup: Path | None = None
    if dest.exists():
        backup = dest.parent / f".backup-{dest.name}-{uuid.uuid4().hex}"
        for delay in (0.04, 0.08, 0.16, None):
            try:
                os.replace(dest, backup)
                break
            except OSError as exc:
                if delay is None or getattr(exc, "winerror", None) not in (5, 32):
                    raise NotAvailable(f"could not install the {what} at {dest}: {exc}") from exc
                time.sleep(delay)
    for delay in (0.04, 0.08, 0.16, None):
        try:
            os.replace(scratch, dest)
            break
        except OSError as exc:
            # Windows can briefly deny a directory rename while a newly closed file
            # is being scanned. Keep the verified scratch and allow the handle to close.
            if delay is None or getattr(exc, "winerror", None) not in (5, 32):
                if backup is not None and backup.exists():
                    try:
                        os.replace(backup, dest)
                    except OSError:
                        pass
                raise NotAvailable(f"could not install the {what} at {dest}: {exc}") from exc
            time.sleep(delay)
    if backup is not None and backup.exists():
        shutil.rmtree(backup, ignore_errors=True)


def _file_matches(path: Path, file: File) -> bool:
    if not file.sha256:
        return False
    try:
        if not path.is_file() or path.stat().st_size != file.size:
            return False
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest() == file.sha256
    except OSError:
        return False


def _fetch_files(variant: Variant, dest: Path, url_for, progress, cancelled,
                 before: int, total: int, *, resume: dict | None = None,
                 pausing=None) -> Path:
    """Every file of `variant`, verified, into `dest`, atomically."""
    with _resume_scratch(resume, "scratch", dest.parent, cancelled, pausing) as (saved, scratch):
        for file in variant.files:
            out = scratch / file.name
            if saved is not None and _file_matches(out, file):
                before += file.size
                if progress is not None:
                    progress(before, total)
                continue
            if saved is not None and out.exists():
                try:
                    if out.stat().st_size >= file.size:
                        out.unlink()
                except OSError:
                    pass
            _download(url_for(file.name), out, file, before, total,
                      progress, cancelled, resume=saved is not None)
            before += file.size
        if cancelled is not None and cancelled():
            raise Cancelled()
        _install(scratch, dest, "model")
        return dest


def _safe_match(filename: str, is_file: bool, name: str) -> int | None:
    """The depth of archive member `filename` when it is a regular file called `name` at a
    path that stays inside the archive, else None. Shared by the zip and tar readers."""
    parts = PurePosixPath(filename.replace("\\", "/")).parts
    if (is_file and parts and parts[-1] == name and ".." not in parts
            and not filename.startswith(("/", "\\"))
            and not (len(filename) > 1 and filename[1] == ":")):
        return len(parts)
    return None


def _member(archive: zipfile.ZipFile, name: str) -> zipfile.ZipInfo:
    """The one file called `name` in `archive`, wherever it sits — and never by its own path.

    Only the *basename* is matched, and a member whose path climbs out (`..`) or is absolute
    is not considered at all. The caller writes to a name it chose, so what an archive claims
    about where a file goes is never used.
    """
    found = []
    for info in archive.infolist():
        depth = _safe_match(info.filename, not info.is_dir(), name)
        if depth is not None:
            found.append((depth, info))
    if not found:
        raise NotAvailable(f"the release archive has no {name}")
    return min(found, key=lambda pair: pair[0])[1]


def _tar_member(archive, name: str):
    """`_member` for a tarball: regular files only, so a symlink or a device node called
    `parakeet-server` is never what gets copied out and executed."""
    found = []
    for info in archive.getmembers():
        depth = _safe_match(info.name, info.isreg(), name)
        if depth is not None:
            found.append((depth, info))
    if not found:
        raise NotAvailable(f"the release archive has no {name}")
    return min(found, key=lambda pair: pair[0])[1]


def _unpack(archive: Path, out: Path, names: tuple[str, ...]) -> None:
    """Copy `names` out of a release archive into `out`, by basename, nothing else.

    A `.zip` (the Windows releases) or a `.tar.gz` (the macOS one), told apart by the
    archive's pinned name rather than sniffed. Neither format's own extraction is used:
    `extractall` writes where the archive says, and this writes only where Flow says.
    """
    import tarfile

    if archive.name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(archive, "r:gz") as tf:
            for name in names:
                source = tf.extractfile(_tar_member(tf, name))
                if source is None:
                    raise NotAvailable(f"the release archive's {name} is not a file")
                with source, open(out / name, "wb") as sink:
                    shutil.copyfileobj(source, sink)
        return
    with zipfile.ZipFile(archive) as zf:
        for name in names:
            with zf.open(_member(zf, name)) as source, open(out / name, "wb") as sink:
                shutil.copyfileobj(source, sink)


def _make_runnable(exe: Path) -> None:
    """What a POSIX helper needs before it can be started; nothing on Windows.

    **The mode.** Copied out of an archive by bytes, the file is 0644, and a 0644 file is a
    `PermissionError` at `Popen`. 0755, as the release itself ships it.

    **Quarantine.** macOS stops an unsigned or ad-hoc-signed binary only when it carries
    `com.apple.quarantine`, and that attribute is written by apps that opt in (browsers,
    Mail) - not by `urllib`, and not on a file this process creates. So a helper fetched by
    Flow has none (checked on the M5 Pro: only `com.apple.provenance`, which Gatekeeper does
    not gate on, and the server ran). It is removed anyway, best effort, for the one path
    that can carry it: a release somebody downloaded in a browser and copied in by hand.
    """
    if sys.platform == "win32":
        return
    try:
        exe.chmod(0o755)
    except OSError as exc:
        raise NotAvailable(f"could not make the GPU helper executable: {exc}") from exc
    if sys.platform == "darwin":
        try:
            subprocess.run(["/usr/bin/xattr", "-d", "com.apple.quarantine", str(exe)],
                           capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass


def _fetch_runtime(runtime: Runtime, url_for, progress, cancelled, total: int,
                   *, resume: dict | None = None, pausing=None) -> Path:
    """The helper for one backend: the release archive, checked, and from it the server
    executable and its `LICENSE` — nothing else is extracted — into `runtime_dir`,
    atomically."""
    import tarfile

    dest = runtime_dir(runtime.backend)
    with _resume_scratch(resume, "runtime_scratch", dest.parent, cancelled, pausing) as (saved, scratch):
        # Named after the pinned asset, so `_unpack` reads the format the pin says it is.
        archive = scratch / runtime.zip.name
        if not (saved is not None and _file_matches(archive, runtime.zip)):
            if saved is not None and archive.exists():
                try:
                    if archive.stat().st_size >= runtime.zip.size:
                        archive.unlink()
                except OSError:
                    pass
            _download(url_for(runtime.zip.name), archive, runtime.zip, 0, total, progress,
                      cancelled, resume=saved is not None)
        out = scratch / "unpacked"
        out.mkdir(exist_ok=True)
        try:
            _unpack(archive, out, (runtime.exe, "LICENSE"))
        except (zipfile.BadZipFile, tarfile.TarError, EOFError, OSError) as exc:
            raise NotAvailable(f"could not unpack the GPU helper: {exc}") from exc
        exe = out / runtime.exe
        with exe.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if digest != runtime.exe_sha256 or exe.stat().st_size != runtime.exe_bytes:
            raise NotAvailable(f"{runtime.exe} in the release is not the one this Flow pins")
        _make_runnable(exe)
        if cancelled is not None and cancelled():
            raise Cancelled()
        _install(out, dest, "GPU helper")
        return dest


def _weights_match(variant: Variant, directory: Path) -> bool:
    try:
        for file in variant.files:
            with (directory / file.name).open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != file.sha256:
                    return False
        return True
    except OSError:
        return False


def fetch(key: str = "fp32", dest: Path | None = None, progress=None,
          cancelled=None, url_for=None, backend: str | None = None, runtime_url_for=None,
          *, repair: bool = False, pausing=None, resume: dict | None = None) -> Path:
    """Download variant `key` into `dest`, atomically. Returns `dest`.

    Every file goes into a scratch directory *beside* `dest`, verified as it lands, and the
    directory is renamed into place with one `os.replace` only once all of them are there —
    so an interrupted fetch leaves nothing at `dest` that `model_present` could mistake for
    a model. Ordinary cancel starts again; Pause keeps its scratch prefix and resumes it with
    an HTTP Range request. `progress(done,
    total)` is called per chunk with byte counts across the whole variant; the caller
    decides how often to show it. `cancelled`, when given, is asked before each chunk and
    before the rename; true raises `Cancelled` and, unless `pausing()` is also true, the
    scratch directory goes with it, so an ordinary cancel leaves what a failure does.
    `url_for(name)` overrides where the model's
    files come from (tests use `file://`); the default is its pinned revision on
    huggingface.co. Raises `NotAvailable`, with the reason, for every way this can fail.

    **The GPU build is two downloads**, and `dest` is its model's directory: the helper
    (the server and `LICENSE` out of the pinned release archive on github.com, for
    `backend` or the one `gpu_backend()` chose) unless it is already installed and
    verified, then the model. `runtime_url_for(name)` overrides the zip's source. Progress
    counts both, so the bar is one bar.
    """
    variant = VARIANTS[key]
    dest = Path(dest) if dest else variant_dir(key)
    url_for = url_for or (lambda name: hub_url(name, variant.repo, variant.revision))

    weights_match = repair and _weights_match(variant, dest)
    if variant.runtime == "transcribe":
        from . import transcribe_runtime

        rt, why = transcribe_runtime.platform_runtime()
        if rt is None:
            raise NotAvailable(why)
        need_rt = not transcribe_runtime.runtime_present(rt)
        if repair and not need_rt:
            try:
                transcribe_runtime.verify_runtime(rt)
            except NotAvailable:
                need_rt = True
        need_model = not weights_match if repair else not model_present(key, dest)
        total = (variant.bytes if need_model else 0) + (rt.archive_size if need_rt else 0)
        done = 0
        if need_rt:
            transcribe_runtime.fetch_runtime(
                rt, runtime_url_for or (lambda _name: rt.release_url),
                progress, cancelled, total, resume=resume, pausing=pausing,
            )
            done = rt.archive_size
        if need_model:
            _fetch_files(variant, dest, url_for, progress, cancelled, done, total,
                         resume=resume, pausing=pausing)
        return dest
    if variant.runtime != "gpu":
        if weights_match:
            return dest
        return _fetch_files(variant, dest, url_for, progress, cancelled, 0, variant.bytes,
                            resume=resume, pausing=pausing)
    backend = backend or gpu_backend()[0]
    if backend not in RUNTIMES:
        raise NotAvailable(gpu_backend()[1] or "no GPU backend for the Parakeet GPU build")
    runtime = RUNTIMES[backend]
    need_runtime = not runtime_present(backend)
    if repair and not need_runtime:
        try:
            verify_runtime(backend)
        except NotAvailable:
            need_runtime = True
    # Only what is missing: a model already here is not fetched again for the sake of a
    # helper (a second backend, or a deleted one), nor a helper for the sake of a model.
    need_model = not weights_match if repair else not model_present(key, dest)
    total = (variant.bytes if need_model else 0) + (runtime.zip.size if need_runtime else 0)
    done = 0
    if need_runtime:
        _fetch_runtime(runtime, runtime_url_for or release_url, progress, cancelled, total,
                       resume=resume, pausing=pausing)
        done = runtime.zip.size
    if need_model:
        _fetch_files(variant, dest, url_for, progress, cancelled, done, total,
                     resume=resume, pausing=pausing)
    return dest


# -- decoding ------------------------------------------------------------------


def _import_runtime():
    """The one place `onnx_asr` and `onnxruntime` are imported — when a model is built."""
    try:
        import onnx_asr
        import onnxruntime
    except ImportError as exc:
        raise NotAvailable(f"{INSTALL_HINT} ({exc})") from exc
    return onnx_asr, onnxruntime


def load_model(key: str, model_dir: Path | None = None, threads: int | None = None,
               backend: str | None = None):
    """Build the model for variant `key`: onnx-asr on the CPU, with results that carry
    per-token log-probabilities, or - for the GPU build - a started helper process on
    `backend`. Shared by the transcriber and the benchmark, so the benchmark measures the
    build Flow runs."""
    if is_gpu(key):
        return start_helper(backend or gpu_backend()[0], model_dir, key=key)
    onnx_asr, onnxruntime = _import_runtime()
    root = Path(model_dir) if model_dir else variant_dir(key)
    if fs_safe.is_link(root) or not root.is_dir():
        raise NotAvailable(f"model directory missing or unsafe ({root})")
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads if threads else default_threads()
    model_name = VARIANTS[key].model_name or ("nemo-parakeet-tdt-0.6b-v2" if key == "v2-int8" else ONNX_ASR_NAME)
    manager_cls = getattr(getattr(onnx_asr, "loader", None), "Manager", None)
    use_offline_manager = False
    if manager_cls is not None and hasattr(manager_cls, "create_asr"):
        try:
            use_offline_manager = "offline" in inspect.signature(manager_cls.create_asr).parameters
        except (TypeError, ValueError):
            use_offline_manager = False
    if use_offline_manager:
        manager = manager_cls(sess_options=options, providers=["CPUExecutionProvider"])
        model = manager.create_asr(
            model_name,
            local_dir=root,
            quantization=VARIANTS[key].quantization,
            offline=True,
        )
    else:
        prev_offline = os.environ.get("HF_HUB_OFFLINE")
        os.environ["HF_HUB_OFFLINE"] = "1"
        try:
            model = onnx_asr.load_model(
                model_name,
                path=root, quantization=VARIANTS[key].quantization,
                sess_options=options, providers=["CPUExecutionProvider"])
        finally:
            if prev_offline is None:
                os.environ.pop("HF_HUB_OFFLINE", None)
            else:
                os.environ["HF_HUB_OFFLINE"] = prev_offline
    return model.with_timestamps()


def mean_logprob(result) -> float | None:
    """The mean log-probability of the tokens in an onnx-asr result, or None.

    None, not 0.0, when the engine reported nothing: `clean.invented_reason` treats None
    as "no evidence" and a fabricated zero as "very confident".
    """
    probs = getattr(result, "logprobs", None)
    if probs is None or len(probs) == 0:
        return None
    values = [
        float(v)
        for v in probs
        if not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
    ]
    return float(np.mean(values)) if values else None


def token_word_scores(result) -> list[dict]:
    """Group SentencePiece tokens into displayed words, taking min subword log-prob
    (matching parakeet.cpp's min-over-tokens word confidence)."""
    tokens = getattr(result, "tokens", None)
    probs = getattr(result, "logprobs", None)
    text = (getattr(result, "text", "") or "").strip()
    if not isinstance(tokens, (list, tuple)) or not isinstance(probs, (list, tuple)) \
            or len(tokens) != len(probs):
        return []
    if tokens and len(tokens) == len(text.split()) \
            and not any(str(token).startswith(("▁", " ")) for token in tokens):
        return [{"word": word, "score": float(score), "scale": "token"}
                for word, score in zip(text.split(), probs)
                if not isinstance(score, bool) and isinstance(score, (int, float)) and math.isfinite(score)]
    grouped: list[tuple[str, list[float]]] = []
    for token, score in zip(tokens, probs):
        if not isinstance(token, str) or isinstance(score, bool) \
                or not isinstance(score, (int, float)) or not math.isfinite(score):
            continue
        piece = token.replace("▁", " ").strip()
        if not piece:
            continue
        if token.startswith(("▁", " ")) or not grouped:
            grouped.append((piece, []))
        else:
            word, scores = grouped[-1]
            grouped[-1] = (word + piece, scores)
        grouped[-1][1].append(float(score))
    return [{"word": word, "score": float(np.min(scores)), "scale": "token"}
            for word, scores in grouped if scores]


def decode(model, audio: np.ndarray) -> tuple[str, float | None]:
    """`(text, mean token log-probability)` for mono float32 audio at 16 kHz."""
    result = model.recognize(audio, sample_rate=SAMPLE_RATE)
    return (getattr(result, "text", "") or "").strip(), mean_logprob(result)


class ParakeetTranscriber:
    """Satisfies `asr.Transcriber` with one in-process onnx-asr model.

    Lazy: constructing it costs nothing, and `load()` — which `Session._warm` calls at a
    moment of its choosing — pays the 2 s (int8) or 5 s (fp32). `take_drops()` is what makes
    the hallucination gate attributable. There is deliberately no
    `take_confidence`: the session reads that on a segment `avg_logprob` scale and this
    engine's numbers are not on it, so absent is the honest answer, as for `native.py`.
    """

    #: Which engine this is, as `Session.engine`, the profile and the Models page name it.
    engine = "parakeet"
    #: Parakeet runs on the CPU here: that is the measurement, and the shipped wheel.
    device = "cpu"

    def __init__(self, variant: str = "fp32", model_dir: Path | None = None,
                 threads: int | None = None, lexicon: Lexicon | None = None, *,
                 dev_vocab: bool = True,
                 dev_corrector: DevVocabCorrector | None = None) -> None:
        if variant not in VARIANTS:
            raise ValueError(f"unknown Parakeet variant {variant!r}")
        #: Read by `Session` to tell a variant switch from a no-op.
        self.variant = variant
        self._dir = Path(model_dir) if model_dir else None
        self._threads = threads if threads else default_threads()
        #: The user's declared corrections, applied after the decode (P4).
        #: Its terms cannot bias this engine, so only the `wrong -> right` half is used.
        self.lexicon = lexicon if lexicon is not None else Lexicon()
        #: Whether Flow's contextual developer vocabulary post-processor runs on
        #: spans not already matched by `self.lexicon`.
        self.dev_vocab = dev_vocab and VARIANTS[variant].dev_vocab_supported
        self._dev_corrector = dev_corrector
        self._model = None
        self._loading = False
        #: One model, one decode at a time; also serialises load/unload against it.
        self._lock = threading.RLock()
        self._drops: list[Drop] = []
        self._drops_lock = threading.Lock()
        self._decode: dict | None = None
        self._recognised_scores: list[dict] = []

    # -- lifecycle ---------------------------------------------------------

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def loading(self) -> bool:
        """True while the model is being built, so the UI can name that wait."""
        return self._loading

    def load(self, final=None) -> None:
        """Load the model once for both partials and finals."""
        with self._lock:
            if self._model is not None:
                return
            self._loading = True
            try:
                root = self._dir or variant_dir(self.variant)
                if not model_present(self.variant, root, verify_small_hashes=True):
                    raise NotAvailable(f"model not downloaded yet ({root})")
                self._model = load_model(self.variant, root, self._threads)
            finally:
                self._loading = False

    def unload(self) -> None:
        """Release the model (up to 2.5 GB of RAM). The idle path calls this."""
        with self._lock:
            self._model = None

    def take_drops(self) -> list[Drop]:
        """Return and clear the recorded rejections."""
        with self._drops_lock:
            out, self._drops = self._drops, []
            return out

    def take_decode(self) -> dict | None:
        decode, self._decode = self._decode, None
        return decode

    def identity(self) -> list[tuple[str, str]]:
        """What decides this build's numbers, as (component, version) for the trace.

        The engine and build, the model at its pinned commit, and the runtime that ran it.
        """
        import importlib.metadata as md

        # Values are tokens, because `diag` refuses anything else: the repo is implied by
        # the model's name (each build has exactly one), so the commit alone pins it.
        variant = VARIANTS[self.variant]
        out = [("engine", f"parakeet-{self.variant}"),
               (f"model:{variant.name}", variant.revision)]
        for name in ("onnx-asr", "onnxruntime"):
            try:
                out.append((name, md.version(name)))
            except md.PackageNotFoundError:
                out.append((name, "absent"))
        return out

    # -- the one method the protocol asks for ------------------------------

    def text(self, audio: np.ndarray, *, final: bool = False,
             hotwords: str = "") -> str:
        """Transcribe mono float32 at 16 kHz.

        One model handles both tiers without hotword biasing. Metal can confirm a
        borderline final word with a louder replay. A decode the model itself doubts (`clean.TOKEN_LOGPROB_MIN`)
        is returned as "" and recorded in `take_drops()` with the evidence, so the refusal
        is never silent (P2).
        """
        block = np.ascontiguousarray(audio, dtype=np.float32)
        if block.size == 0:
            return ""
        with self._lock:
            self.load()
            self._recognised_scores = []
            raw, lp, conf = self._recognise(block)
            scores = self._recognised_scores
            if not raw:
                return ""
            reason = invented_reason(raw, None, None, None, mean_token_logprob=lp,
                                     mean_word_conf=conf)
            if (final and reason is None and self.device == "metal"
                    and conf is not None and conf < 0.5 and len(raw.split()) == 1):
                # On shipped Metal a room recording produced a single word at 0.4632.
                # At normal input level the same recording decoded empty. The paired
                # 300-clip control had no accepted single word below 0.5. Keep the
                # original whenever the louder replay still finds speech.
                if self._quiet_replay_empty(block):
                    reason = "unconfirmed-quiet-word"
        cleaned = clean_speech(raw) if reason is None else ""
        if reason is None and not cleaned:
            reason = "filler"
        if reason is not None:
            self._decode = {"heard": raw, "corrected": normalise(raw), "word_scores": scores}
            with self._drops_lock:
                self._drops.append(Drop(raw, reason, None, lp, final, conf))
                del self._drops[:-DROP_HISTORY]
            return ""
        corrected = apply_vocabulary(cleaned, self, word_scores=scores)
        self._decode = {"heard": raw, "corrected": corrected, "word_scores": scores}
        return corrected

    def _quiet_replay_empty(self, block: np.ndarray) -> bool:
        """Confirm silence at -20 dBFS peak, under the same model lock as the first pass."""
        peak = float(np.max(np.abs(block)))
        if peak == 0:
            return True
        if peak >= 0.1:
            return False
        try:
            raw, _, _ = self._recognise(block / peak * 0.1)
        except NotAvailable:
            return False  # A failed replay supplies no evidence to discard the first result.
        return not raw

    def _recognise(self, block: np.ndarray) -> tuple[str, float | None, float | None]:
        """`(text, mean token log-prob, mean word confidence)` - one of the two numbers,
        whichever this runtime reports; the other is None. Called with the lock held."""
        model = self._model
        if model is None:  # unloaded between load() and here
            raise NotAvailable("the Parakeet model was unloaded")
        result = model.recognize(block, sample_rate=SAMPLE_RATE)
        self._recognised_scores = token_word_scores(result)
        return (getattr(result, "text", "") or "").strip(), mean_logprob(result), None


# -- the GPU helper process --------------------------------------------------------

#: How long the helper may take to say it is listening. Generous against the 16 s first CUDA
#: load, and still a bound: a helper that has stopped answering must become a message.
GPU_START_TIMEOUT_SEC = 120.0
GPU_REQUEST_TIMEOUT_SEC = 60.0

_job_handle = None
_job_lock = threading.Lock()


def _bind_to_job(proc: subprocess.Popen) -> bool:
    """Tie `proc` to this process with a Windows Job Object, so it dies when Flow does.

    `KILL_ON_JOB_CLOSE`: when the last handle to the job closes - which Windows does when
    this process ends *for any reason*, a hard kill and a crash included - every process in
    the job is terminated. A GPU helper that outlived Flow would hold the model in video
    memory with nobody to talk to it, which `unload()` and `atexit` cover on a clean exit
    and cannot on any other. Best effort: False if this is not Windows or the OS said no,
    and the callers still stop the helper themselves. Off Windows, `_reap_orphans` is the
    substitute: it cannot stop a helper at the moment Flow dies, only at the next start.
    """
    global _job_handle
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class _Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _Io(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class _Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", _Io),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        with _job_lock:
            if _job_handle is None:
                job = kernel32.CreateJobObjectW(None, None)
                if not job:
                    return False
                info = _Extended()
                info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
                if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info),
                                                        ctypes.sizeof(info)):
                    kernel32.CloseHandle(job)
                    return False
                _job_handle = job  # held for the life of the process: closing it is the kill
            job_handle = _job_handle
        return bool(kernel32.AssignProcessToJobObject(job_handle, int(proc._handle)))
    except (OSError, AttributeError, ValueError):
        return False


#: Beside the helper, one file per running helper on a system with no Job Object:
#: `.helper-<helper pid>`, holding the pid of the Flow that started it.
_OWNER_PREFIX = ".helper-"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # it exists and is somebody else's: alive, and not ours to judge
    return True


def _command_of(pid: int) -> str:
    """The executable path of process `pid`, as `ps` reports it, or ""."""
    try:
        out = subprocess.run(["/bin/ps", "-o", "comm=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip()


def _same_executable(cmd: str, exe: Path) -> bool:
    if not cmd:
        return False
    try:
        return Path(cmd).resolve() == exe.resolve()
    except OSError:
        return os.path.realpath(cmd) == os.path.realpath(str(exe))


def _wait_dead(pid: int, timeout: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while _alive(pid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def _reap_orphans(exe: Path) -> int:
    """Stop helpers a previous Flow started from `exe` and did not live to stop. POSIX only.

    **Why this and not a Job Object.** Windows ends a helper with its parent
    (`_bind_to_job`); macOS has no equivalent a child can be put in from Python, so a Flow
    killed hard (`kill -9`, a crash, a force quit) leaves `parakeet-server` running with the
    model in memory - ~1 GB of a Mac's unified memory - and nobody to talk to it. Each start
    records `.helper-<pid>` with its owner's pid beside the executable, each clean stop
    removes it, and each start stops what the records say outlived its owner.

    Three checks before a kill, because killing the wrong process is worse than a leak: the
    owner is gone, the helper is still there, and it is still *this* executable (a pid can
    be reused). A helper whose owner is alive - another Flow, or a benchmark beside Flow -
    is left alone. Returns how many were stopped.
    """
    import signal

    sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
    stopped = 0
    try:
        records = list(exe.parent.glob(_OWNER_PREFIX + "*"))
    except OSError:
        return 0
    for record in records:
        try:
            helper = int(record.name[len(_OWNER_PREFIX):])
            owner = int(record.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            continue
        if owner and _alive(owner):
            continue
        still_alive = False
        if _alive(helper) and _same_executable(_command_of(helper), exe):
            try:
                os.kill(helper, signal.SIGTERM)
                stopped += 1
                if not _wait_dead(helper, 0.5):
                    try:
                        os.kill(helper, sigkill)
                    except ProcessLookupError:
                        pass
                    except OSError:
                        still_alive = True
                    if not still_alive:
                        still_alive = not _wait_dead(helper, 0.5)
            except ProcessLookupError:
                pass
            except OSError:
                still_alive = _alive(helper)
        if not still_alive:
            try:
                record.unlink()
            except OSError:
                pass
    return stopped


def _free_port() -> int:
    """A randomized high loopback port nothing is listening on."""
    for _ in range(16):
        port = 49152 + secrets.randbelow(16384)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _wav(audio: np.ndarray) -> bytes:
    """Mono float32 at 16 kHz as the 16-bit WAV the helper accepts."""
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(pcm)
    return out.getvalue()


def mean_word_conf(words) -> float | None:
    """The mean of the per-word confidences the helper reported, or None.

    A word's `conf` is NeMo's `max_prob`: the probability of the token the decoder emitted,
    the minimum over the word's tokens, in (0, 1]. None, not 1.0, when there are no words.
    """
    values = [
        float(w["conf"])
        for w in (words or [])
        if isinstance(w, dict)
        and not isinstance(w.get("conf"), bool)
        and isinstance(w.get("conf"), (int, float))
        and math.isfinite(w["conf"])
    ]
    return float(np.mean(values)) if values else None


def helper_word_scores(words) -> list[dict]:
    scores = []
    for item in words or []:
        word, conf = item.get("word", item.get("text", "")), item.get("conf")
        if (isinstance(word, str) and word.strip() and not isinstance(conf, bool)
                and isinstance(conf, (int, float)) and math.isfinite(conf)):
            scores.append({"word": word.strip(), "score": conf, "scale": "word"})
    return scores


class _Helper:
    """One running `parakeet-server`: started, waited on, asked, and stopped.

    A process and not the C API (`parakeet.dll` through ctypes) for the reason `native.py`
    gives: a crash in a native library is an exit code here and a dead interpreter there,
    and a process can be killed to free the GPU. Bound to **127.0.0.1** explicitly
    (`--host`; the default is the same, and the docker image's is not): a dictation engine
    is not something to leave listening on the LAN. One request at a time, which is all a
    dictation session makes.

    Upstream note: `parakeet.cpp` `parakeet-server` (`v0.6.1`) does not expose an
    `--api-key` or auth-token flag, so local access relies on loopback binding, randomized
    high ephemeral ports, pre-launch executable verification (`verify_owned_executable`),
    and bounded 2 MiB JSON response reads.
    """

    ready_message = "listening on"
    _MAX_RESPONSE_BYTES = 2 * 1024 * 1024

    def __init__(self, exe: Path, model: Path, env_dirs: list[str] | None = None,
                 prefix: list[str] | None = None) -> None:
        self.exe, self.model = Path(exe), Path(model)
        self.env_dirs = list(env_dirs or [])
        #: Words to put in front of the executable. Empty in the product; a test's stand-in
        #: for the server is a script, run as `[python, script, ...]`.
        self.prefix = list(prefix or [])
        self.port = 0
        self.proc: subprocess.Popen | None = None
        self._log = ""
        #: This helper's `.helper-<pid>` record, off Windows (`_reap_orphans`).
        self._record: Path | None = None

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def argv(self) -> list[str]:
        return [*self.prefix, str(self.exe), "--model", str(self.model), "--host", "127.0.0.1",
                "--port", str(self.port)]

    @staticmethod
    def _is_bind_conflict(message: str) -> bool:
        lowered = message.lower()
        return any(
            hint in lowered
            for hint in (
                "address already in use",
                "eaddrinuse",
                "failed to bind",
                "could not bind",
                "only one usage of each socket address",
            )
        )

    def start(self, timeout: float = GPU_START_TIMEOUT_SEC) -> None:
        """Launch the process and wait until it says it is listening, or raise why not."""
        for attempt in range(2):
            try:
                self._start_once(timeout)
                return
            except NotAvailable as exc:
                if attempt == 0 and self._is_bind_conflict(str(exc)):
                    continue
                raise

    def _start_once(self, timeout: float) -> None:
        if not self.prefix:
            try:
                fs_safe.verify_owned_executable(
                    self.exe,
                    expected_sha256=_expected_runtime_sha256(self.exe),
                )
            except OSError as exc:
                raise NotAvailable(f"could not start the GPU helper: {exc}") from exc
        self.port = _free_port()
        env = dict(os.environ)
        if self.env_dirs:
            env["PATH"] = os.pathsep.join(self.env_dirs + [env.get("PATH", "")])
        if sys.platform != "win32" and not self.prefix:
            _reap_orphans(self.exe)
        fd, self._log = tempfile.mkstemp(prefix="flow-parakeet-", suffix=".log")
        try:
            with os.fdopen(fd, "wb") as sink:
                self.proc = subprocess.Popen(
                    self.argv(), env=env, stdout=sink, stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            self._forget_log()
            raise NotAvailable(f"could not start the GPU helper: {exc}") from exc
        if not _bind_to_job(self.proc) and sys.platform != "win32":
            record = self.exe.parent / f"{_OWNER_PREFIX}{self.proc.pid}"
            try:
                record.write_text(f"{os.getpid()}\n", encoding="utf-8")
                self._record = record
            except OSError:
                pass  # only the clean-up after a hard kill; the helper itself is fine
        deadline = time.monotonic() + timeout
        try:
            while True:
                if self.ready_message in self.log_text():
                    return
                if self.proc.poll() is not None:
                    msg = self.failure()
                    self.stop()
                    raise NotAvailable(msg)
                if time.monotonic() > deadline:
                    self.stop()
                    raise NotAvailable(f"the GPU helper did not start within {timeout:.0f} s")
                time.sleep(0.05)
        except BaseException:
            self.stop()
            raise

    def log_text(self) -> str:
        try:
            return Path(self._log).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def failure(self) -> str:
        """Why the helper is not answering, in a sentence: its own last words, or what they mean."""
        text = self.log_text()
        lowered = text.lower()
        if "out of memory" in lowered or "cudamalloc failed" in lowered:
            # On a Mac the GPU's memory is the machine's memory, so "video memory" would
            # send the reader looking for a card that is not there.
            if sys.platform == "darwin":
                return "not enough free memory for Parakeet on this Mac's GPU"
            return "not enough video memory for Parakeet on this GPU"
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        code = self.proc.returncode if self.proc is not None else None
        tail = lines[-1] if lines else "no output"
        return f"the GPU helper stopped (exit {code}): {tail}"[:300]

    def recognise(self, audio: np.ndarray) -> dict:
        """POST one clip and return the helper's `verbose_json` with word confidences."""
        boundary = uuid.uuid4().hex
        parts = b"".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            for k, v in (("response_format", "verbose_json"),
                         ("timestamp_granularities[]", "word")))
        body = (parts + (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                         f'filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n').encode()
                + _wav(audio) + f"\r\n--{boundary}--\r\n".encode())
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                              timeout=GPU_REQUEST_TIMEOUT_SEC)
            try:
                conn.request("POST", "/v1/audio/transcriptions", body,
                             {"Content-Type": f"multipart/form-data; boundary={boundary}"})
                answer = conn.getresponse()
                payload = answer.read(self._MAX_RESPONSE_BYTES + 1)
                if len(payload) > self._MAX_RESPONSE_BYTES:
                    raise NotAvailable("the GPU helper returned an oversized response")
            finally:
                conn.close()
        except (OSError, http.client.HTTPException) as exc:
            if self.proc is not None:
                try:
                    # A helper that just died may not have finished dying: let its exit code
                    # be the answer rather than "did not answer".
                    self.proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
            if not self.alive:
                raise NotAvailable(self.failure()) from exc
            raise NotAvailable(f"the GPU helper did not answer: {exc}") from exc
        if answer.status != 200:
            raise NotAvailable(f"the GPU helper refused the audio (HTTP {answer.status})")
        import json

        try:
            return json.loads(payload)
        except ValueError as exc:
            raise NotAvailable("the GPU helper's answer was not JSON") from exc

    def stop(self, *, wait: bool = True) -> None:
        """Ask the process to end, then insist. Idempotent; frees the GPU's memory."""
        try:
            atexit.unregister(self.stop)
        except Exception:
            pass
        proc, self.proc = self.proc, None
        record, self._record = self._record, None
        log_path, self._log = self._log, ""

        def _finish() -> None:
            if proc is not None and proc.poll() is None:
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        pass
            if record is not None:
                try:
                    record.unlink()
                except OSError:
                    pass
            if log_path:
                try:
                    os.unlink(log_path)
                except OSError:
                    pass

        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        if wait:
            _finish()
        else:
            threading.Thread(target=_finish, name="parakeet-stop", daemon=True).start()

    def _forget_log(self) -> None:
        try:
            if self._log:
                os.unlink(self._log)
        except OSError:
            pass
        self._log = ""


def start_helper(backend: str, model_dir: Path | None = None, *, key: str = "gpu") -> _Helper:
    """A running, warmed helper for `backend`: verified, started, and one decode in.

    The executable's hash is checked first. The warm-up decode is what pays the first-run
    cost (CUDA kernels JIT-compiled on a card the release was not built for) here, where
    the Models page says "loading", rather than inside somebody's first sentence.
    """
    exe = verify_runtime(backend)
    root = Path(model_dir) if model_dir else variant_dir(key)
    model = root / VARIANTS[key].files[0].name
    if not model_present(key, root):
        raise NotAvailable(f"model not downloaded yet ({root})")
    dirs = cuda_dirs() if backend == "cuda" else []
    if backend == "cuda" and not dirs:
        raise NotAvailable('the CUDA runtime is not installed: uv pip install -e ".[cuda]"')
    helper = _Helper(exe, model, dirs)
    atexit.register(helper.stop)
    try:
        helper.start()
        helper.recognise(np.zeros(SAMPLE_RATE, dtype=np.float32))
    except NotAvailable as exc:
        helper.stop()
        if not _weights_match(VARIANTS[key], root):
            raise NotAvailable("the GPU weights failed verification - retry to repair them") from exc
        raise GpuStartFailed(str(exc)) from exc
    except BaseException:
        helper.stop()
        raise
    try:
        (runtime_dir(backend) / LOADED_MARKER).write_text("loaded once\n", encoding="utf-8")
    except OSError:
        pass  # only the page's promise of how long the next load takes
    return helper


def decode_full(model, audio: np.ndarray) -> tuple[str, float | None, float | None]:
    """`(text, mean token log-prob, mean word confidence)` from either runtime's model, for the
    benchmark: whichever number the runtime reports, and None for the other."""
    if isinstance(model, _Helper):
        answer = model.recognise(audio)
        return ((answer.get("text") or "").strip(), None,
                mean_word_conf(answer.get("words")))
    text, lp = decode(model, audio)
    return text, lp, None


class ParakeetGpuTranscriber(ParakeetTranscriber):
    """The GPU build: parakeet.cpp's server as a helper process, behind the same surface.

    Loading starts the process (hash-checked first) and warms it; unloading stops it, which
    is what returns the model's video memory; a helper that dies mid-session is a
    `NotAvailable` with its last words, and the next decode starts a fresh one. Its quality
    signal is the helper's per-word confidence rather than a token log-probability, so it is
    gated by `clean.WORD_CONF_MIN`.
    """

    def __init__(self, backend: str | None = None, model_dir: Path | None = None,
                 lexicon: Lexicon | None = None, starter=None, *,
                 variant: str = "gpu", dev_vocab: bool = True,
                 dev_corrector: DevVocabCorrector | None = None) -> None:
        super().__init__(variant, model_dir, None, lexicon,
                         dev_vocab=dev_vocab, dev_corrector=dev_corrector)
        self._backend = backend
        #: Overridable so tests need no real executable: `starter(backend, model_dir)`.
        self._starter = starter or (lambda backend, root: start_helper(backend, root, key=variant))

    def identity(self) -> list[tuple[str, str]]:
        """The ONNX components replaced by the helper: its release, backend and exact
        executable. The hash is the pinned one `verify_runtime` refuses to launch without,
        so it names the binary that actually ran - its first 16 hex digits, because the
        trace takes tokens of at most 40 characters and that is plenty to tell builds apart."""
        variant = VARIANTS[self.variant]
        out = [("engine", f"parakeet-{self.variant}"),
               (f"model:{variant.name}", variant.revision)]
        backend = self.backend
        if backend in RUNTIMES:
            out.append(("parakeet.cpp", f"{CPP_VERSION}-{backend}"))
            out.append((RUNTIMES[backend].exe, RUNTIMES[backend].exe_sha256[:16]))
        return out

    @property
    def backend(self) -> str:
        """"cuda", "vulkan" or "metal" - the backend this transcriber runs on, or would."""
        return self._backend or gpu_backend()[0]

    @property
    def device(self) -> str:  # type: ignore[override]
        return self.backend or "cpu"

    @property
    def loaded(self) -> bool:
        helper = self._model
        return helper is not None and helper.alive

    def transcription_port(self) -> int:
        """Current loopback server for native transcription clients."""
        with self._lock:
            self.load()
            if not self._model or not self._model.alive:
                raise NotAvailable("Parakeet server unavailable")
            return self._model.port

    def load(self, final=None) -> None:
        with self._lock:
            if self._model is not None and self._model.alive:
                return
            self._loading = True
            try:
                self._model = None
                backend = self._backend or gpu_backend()[0]
                if not backend:
                    raise NotAvailable(gpu_backend()[1])
                self._model = self._starter(backend, self._dir)
            finally:
                self._loading = False

    def unload(self, *, wait: bool = False) -> None:
        with self._lock:
            helper, self._model = self._model, None
        if helper is not None:
            try:
                helper.stop(wait=wait)
            except TypeError:
                helper.stop()

    def _recognise(self, block):
        helper = self._model
        if helper is None or not helper.alive:
            self._model = None
            raise NotAvailable(helper.failure() if helper is not None
                               else "the Parakeet GPU helper is not running")
        answer = helper.recognise(block)
        if not isinstance(answer, dict) or not isinstance(answer.get("text"), str):
            raise NotAvailable("the GPU helper returned no transcript field")
        words = answer.get("words")
        if words is not None and (not isinstance(words, list)
                                  or any(not isinstance(w, dict) for w in words)):
            raise NotAvailable("the GPU helper returned invalid word metadata")
        self._recognised_scores = helper_word_scores(words)
        return answer["text"].strip(), None, mean_word_conf(words)


def default_transcriber() -> ParakeetTranscriber:
    """The qualified English recognizer for a session without a saved preference."""
    build, _ = language_choices(gpu_backend()[0])
    return make_transcriber(build)


def make_transcriber(variant: str | None, lexicon: Lexicon | None = None, *,
                     dev_vocab: bool = True) -> ParakeetTranscriber:
    """The transcriber for a profile's `parakeet_model`, resolved to a build."""
    key = resolve_variant(variant)
    if is_gpu(key):
        return ParakeetGpuTranscriber(lexicon=lexicon, variant=key, dev_vocab=dev_vocab)
    if is_transcribe(key):
        from .transcribe_runtime import TranscribeTranscriber

        return TranscribeTranscriber(key, lexicon=lexicon, dev_vocab=dev_vocab)  # type: ignore[return-value]
    return ParakeetTranscriber(key, lexicon=lexicon, dev_vocab=dev_vocab)
