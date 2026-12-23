"""Pure-stdlib ctypes binding and pinned native runtime for transcribe.cpp v0.6.0.

Lets Flow run `Qwen3-ASR-0.6B-Q8_0.gguf` (Apache-2.0, `handy-computer/Qwen3-ASR-0.6B-gguf`)
with **zero new Python runtime dependencies** (R16): on macOS arm64 (Metal) and Windows x86_64
(CPU/Vulkan), Flow downloads the pinned `handy-computer/transcribe.cpp` release archive,
verifies every extracted file against its SHA-256 digest before `dlopen`/load, and checks
both the library version and C ABI struct layouts before running inference.
"""

from __future__ import annotations

import ctypes
import hashlib
import hmac
import os
import platform
import shutil
import stat
import sys
import tarfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import SAMPLE_RATE, fs_safe
from .asr import DROP_HISTORY, Drop
from .clean import apply_vocabulary, clean_speech

REPO = "handy-computer/transcribe.cpp"
VERSION = "v0.6.0"
BASE_VERSION = "0.6.0"

# ABI struct IDs from transcribe.cpp v0.6.0 include/transcribe.h.
_ABI_MODEL_LOAD_PARAMS = 0
_ABI_SESSION_PARAMS = 1
_ABI_RUN_PARAMS = 2
_ABI_SEGMENT = 6
_ABI_TOKEN = 8

_OK = 0
_BACKEND_CPU = 1
_BACKEND_METAL = 2
_BACKEND_VULKAN = 3
_TASK_TRANSCRIBE = 0
_TIMESTAMPS_NONE = 0


@dataclass(frozen=True)
class NativeFile:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class NativeRuntime:
    platform_key: str
    archive_name: str
    archive_size: int
    archive_sha256: str
    library_name: str
    files: tuple[NativeFile, ...]

    @property
    def dirname(self) -> str:
        return f"transcribe-cpp-{VERSION}-{self.platform_key}"

    @property
    def release_url(self) -> str:
        return f"https://github.com/{REPO}/releases/download/{VERSION}/{self.archive_name}"


RUNTIMES: dict[str, NativeRuntime] = {
    "macos-arm64-metal": NativeRuntime(
        "macos-arm64-metal",
        "transcribe-native-0.6.0-macos-arm64-metal.tar.gz",
        2_823_711,
        "fd0449374270bf29e38669dbb503d9ab646b0ee6f04a6fff208f2e76c41bde2a",
        "libtranscribe.dylib",
        (
            NativeFile("contract.json", 113,
                       "3b8503be3b694e566aafa96f43ae55ea3d7427f5a8ef557d1adb1da7074cf80a"),
            NativeFile("libggml-base.dylib", 691_520,
                       "4ddd148cde174dd8f40c326ec81e1e372acdf719f05a933d7e61b4bc5f0a727c"),
            NativeFile("libggml-cpu.dylib", 934_816,
                       "de4e9eeb20f2fba16342332fd962edab619e2569e08ab242a194f133f3ef4ddd"),
            NativeFile("libggml-metal.dylib", 6_040_848,
                       "cd8fb672ad573d4f51e7cf026c6ec6529ae08a22e6c4393fbcd7c74b26f8445e"),
            NativeFile("libggml.dylib", 72_976,
                       "9c8788ee3bf70bce6fcdaac3f7857a21ceb51a75cf7f96bef005d9efc31327e2"),
            NativeFile("libtranscribe.dylib", 2_131_104,
                       "210a84a56b5541a6c7180cd644c97ff0366ed563ec0b1f6f47fe1287e497bea3"),
        ),
    ),
    "windows-x86_64-cpu-vulkan": NativeRuntime(
        "windows-x86_64-cpu-vulkan",
        "transcribe-native-0.6.0-windows-x86_64-cpu-vulkan.tar.gz",
        18_044_508,
        "d30604227513b5b6545544940806379b5d4e2349efd47265d4db6611cdab453f",
        "transcribe.dll",
        (
            NativeFile("contract.json", 125,
                       "659cb55b27f41e0a29821c6bc389139da5c2a9c7fa15a8211b59383cfb93b985"),
            NativeFile("ggml-base.dll", 712_192,
                       "1b654f23ed4e0a931966564eae842cbc592baa99ff186abf3c1f79faa472ba9c"),
            NativeFile("ggml-cpu-alderlake.dll", 1_114_624,
                       "7f403f19221aec401ac729d56b92a2e81ed349dc5cd85e155dd07b1fe5f7f269"),
            NativeFile("ggml-cpu-cannonlake.dll", 1_232_896,
                       "9213efa90456d00d7b638a19809ced43f1a0b3e2de76170a7483336e925e18d5"),
            NativeFile("ggml-cpu-cascadelake.dll", 1_235_456,
                       "fe92aafc4d3070afcb7e3880fafa746e8e2bbd309daddf27ae35e379b3feefc1"),
            NativeFile("ggml-cpu-haswell.dll", 1_116_160,
                       "45b56ae5547a86bb27ac4298fae6cb1a9444be6975fe99198192636b0ecd201e"),
            NativeFile("ggml-cpu-icelake.dll", 1_235_456,
                       "1c085e030e136b525521b595f98219a2704f9e93526b67de673016e2d40ae3ba"),
            NativeFile("ggml-cpu-sandybridge.dll", 1_094_144,
                       "5e9f9f9245db70a63aaf5fdfa7459ea66d46f7bb23083b871484e2fcdbe15858"),
            NativeFile("ggml-cpu-skylakex.dll", 1_232_896,
                       "f3742dd33d3546df7d54bf19202190dbf38d8269646bc0e840d7b655f5781cf8"),
            NativeFile("ggml-cpu-sse42.dll", 861_184,
                       "db4ff45b3fd9fa8b8f371760cdb98aed53a3141c77e7b53b1938239979061a81"),
            NativeFile("ggml-cpu-x64.dll", 862_208,
                       "c636957d6b10291e8af897e33328534d5ae39fef4abbf5629da22143aa8de3eb"),
            NativeFile("ggml-vulkan.dll", 43_355_648,
                       "fa8b8b13655cca70476c1792ad749aee3e2a60d2b376dea1c9979b2beeeefca2"),
            NativeFile("ggml.dll", 61_440,
                       "c2e0953c4ec01f71a0dfb991382d8c2d240a63ade24ec390d36dfb3319fe495a"),
            NativeFile("transcribe.dll", 2_636_288,
                       "5b6e946a852b995b1e2454c105bc418a5af30628e203d83e57ab4e6a55b852e7"),
        ),
    ),
}


def platform_runtime_key() -> str | None:
    machine = platform.machine().lower()
    if sys.platform == "darwin" and machine in ("arm64", "aarch64"):
        return "macos-arm64-metal"
    if sys.platform == "win32" and machine in ("amd64", "x86_64"):
        return "windows-x86_64-cpu-vulkan"
    return None


def platform_runtime() -> tuple[NativeRuntime | None, str]:
    key = platform_runtime_key()
    if key is None:
        return None, "Qwen3-ASR (transcribe.cpp) is currently available on Apple silicon and Windows x64."
    return RUNTIMES[key], ""


def runtime_dir(runtime: NativeRuntime, models_dir: Path | None = None) -> Path:
    from . import parakeet

    root = models_dir if models_dir is not None else parakeet.MODELS_DIR
    return root / runtime.dirname


def runtime_present(runtime: NativeRuntime, models_dir: Path | None = None) -> bool:
    root = runtime_dir(runtime, models_dir)
    if fs_safe.is_link(root) or not root.is_dir():
        return False
    for f in runtime.files:
        path = root / f.name
        try:
            if fs_safe.is_link(path) or not path.is_file() or path.stat().st_size != f.size:
                return False
        except OSError:
            return False
    return True


def verify_runtime(runtime: NativeRuntime, models_dir: Path | None = None) -> Path:
    from .parakeet import NotAvailable

    root = runtime_dir(runtime, models_dir)
    if fs_safe.is_link(root) or not root.is_dir():
        raise NotAvailable(f"transcribe.cpp runtime is missing ({root})")
    if os.name == "posix":
        try:
            pst = root.stat()
            uid = os.getuid()
            if pst.st_uid not in (uid, 0) or (pst.st_mode & 0o022) != 0:
                raise OSError("runtime directory has untrusted owner or permissions")
        except OSError as exc:
            raise NotAvailable(f"transcribe.cpp runtime failed verification ({exc})") from exc
    for f in runtime.files:
        path = root / f.name
        if fs_safe.is_link(path) or not path.is_file():
            raise NotAvailable(f"transcribe.cpp file missing or unsafe: {f.name}")
        if os.name == "posix":
            try:
                st = path.stat()
                if st.st_uid not in (os.getuid(), 0) or (st.st_mode & 0o022) != 0:
                    raise OSError(f"{f.name} has untrusted owner or permissions")
            except OSError as exc:
                raise NotAvailable(f"transcribe.cpp runtime failed verification ({exc})") from exc
        try:
            fd = os.open(path, fs_safe._nofollow_read_flags())
            fd_owned = False
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise OSError("not a regular file")
                with os.fdopen(fd, "rb") as handle:
                    fd_owned = True
                    digest = hashlib.file_digest(handle, "sha256").hexdigest()
            finally:
                if not fd_owned:
                    fs_safe._close_quietly(fd)
        except OSError as exc:
            raise NotAvailable(f"could not read transcribe.cpp file {f.name}: {exc}") from exc
        if not hmac.compare_digest(digest.lower(), f.sha256.lower()):
            raise NotAvailable(
                f"{f.name} does not match the pinned transcribe.cpp {VERSION} release. "
                f"Delete {root} and download it again."
            )
    return root / runtime.library_name


def extract_verified_archive(archive_path: Path, runtime: NativeRuntime, dest: Path) -> Path:
    """Extract only the pinned files of `runtime` from a verified tarball into `dest`."""
    from .parakeet import File, NotAvailable, _install, _scratch, _tar_member

    scratch = _scratch(dest.parent)
    try:
        with tarfile.open(archive_path, "r:gz") as tf:
            for nf in runtime.files:
                member = _tar_member(tf, nf.name)
                src = tf.extractfile(member)
                if src is None:
                    raise NotAvailable(f"cannot extract {nf.name} from {runtime.archive_name}")
                out = scratch / nf.name
                h = hashlib.sha256()
                got = 0
                with src, out.open("wb") as sink:
                    for chunk in iter(lambda: src.read(1024 * 1024), b""):
                        got += len(chunk)
                        if got > nf.size:
                            raise NotAvailable(f"{nf.name} exceeded expected size {nf.size}")
                        h.update(chunk)
                        sink.write(chunk)
                if got != nf.size or not hmac.compare_digest(h.hexdigest(), nf.sha256):
                    raise NotAvailable(f"{nf.name} failed checksum after extraction")
                if os.name == "posix" and nf.name.endswith(".dylib"):
                    os.chmod(out, 0o755)
            # Keep the MIT license alongside the extracted libraries.
            for lic in ("LICENSE",):
                try:
                    member = _tar_member(tf, lic)
                    src = tf.extractfile(member)
                    if src is not None:
                        with src, (scratch / "LICENSE").open("wb") as sink:
                            shutil.copyfileobj(src, sink)
                except NotAvailable:
                    pass
        _install(scratch, dest, "transcribe.cpp runtime")
        return dest
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise


def fetch_runtime(runtime: NativeRuntime, url_for, progress, cancelled,
                  total: int, *, resume: dict | None = None, pausing=None,
                  models_dir: Path | None = None) -> Path:
    from .parakeet import File, _download, _resume_scratch

    dest = runtime_dir(runtime, models_dir)
    archive_file = File(runtime.archive_name, runtime.archive_size, runtime.archive_sha256)
    with _resume_scratch(resume, "transcribe_runtime", dest.parent, cancelled, pausing) as (saved, scratch):
        archive_path = scratch / runtime.archive_name
        _download(url_for(runtime.archive_name), archive_path, archive_file,
                  0, total, progress, cancelled, resume=saved is not None)
        return extract_verified_archive(archive_path, runtime, dest)


# -- minimal ctypes ABI wrapper ---------------------------------------------------------


class _ModelLoadParams(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint64),
        ("backend", ctypes.c_int),
        ("device", ctypes.c_void_p),
        ("no_mmap", ctypes.c_bool),
        ("metadata_only", ctypes.c_bool),
    ]


class _SessionParams(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint64),
        ("n_threads", ctypes.c_int),
        ("kv_type", ctypes.c_int),
        ("n_ctx", ctypes.c_int32),
    ]


class _RunParams(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint64),
        ("task", ctypes.c_int),
        ("timestamps", ctypes.c_int),
        ("pnc", ctypes.c_int),
        ("itn", ctypes.c_int),
        ("diarize", ctypes.c_int),
        ("language", ctypes.c_char_p),
        ("target_language", ctypes.c_char_p),
        ("keep_special_tags", ctypes.c_bool),
        ("family", ctypes.c_void_p),
        ("spec_k_drafts", ctypes.c_int32),
        ("vocabulary", ctypes.POINTER(ctypes.c_char_p)),
        ("n_vocabulary", ctypes.c_int32),
        ("prompt", ctypes.c_char_p),
        ("prefix", ctypes.c_char_p),
        ("transcript_style", ctypes.c_int),
    ]


_ABI_CHECKS = (
    (_ModelLoadParams, _ABI_MODEL_LOAD_PARAMS),
    (_SessionParams, _ABI_SESSION_PARAMS),
    (_RunParams, _ABI_RUN_PARAMS),
)

_LIB_LOCK = threading.Lock()
_LOADED_LIBS: dict[Path, ctypes.CDLL] = {}
_LOG_CB_TYPE = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)
_QUIET_LOG = _LOG_CB_TYPE(lambda _level, _msg, _user: None)


def _strip_asr_header(raw: str) -> str:
    """Strip Qwen3-ASR's `language <Name><asr_text>` wrapper when reading `transcribe_raw_text`."""
    marker = "<asr_text>"
    if marker in raw:
        raw = raw.split(marker, 1)[1]
    return raw.strip()


def _configure_lib(lib: ctypes.CDLL) -> None:
    from .parakeet import NotAvailable

    lib.transcribe_version.restype = ctypes.c_char_p
    lib.transcribe_version.argtypes = []
    lib.transcribe_status_string.restype = ctypes.c_char_p
    lib.transcribe_status_string.argtypes = [ctypes.c_int]
    lib.transcribe_abi_struct_size.restype = ctypes.c_size_t
    lib.transcribe_abi_struct_size.argtypes = [ctypes.c_int]
    lib.transcribe_abi_struct_align.restype = ctypes.c_size_t
    lib.transcribe_abi_struct_align.argtypes = [ctypes.c_int]
    lib.transcribe_init_backends.restype = ctypes.c_int
    lib.transcribe_init_backends.argtypes = [ctypes.c_char_p]
    lib.transcribe_log_set.restype = None
    lib.transcribe_log_set.argtypes = [_LOG_CB_TYPE, ctypes.c_void_p]
    lib.transcribe_model_load_params_init.restype = None
    lib.transcribe_model_load_params_init.argtypes = [ctypes.POINTER(_ModelLoadParams)]
    lib.transcribe_session_params_init.restype = None
    lib.transcribe_session_params_init.argtypes = [ctypes.POINTER(_SessionParams)]
    lib.transcribe_run_params_init.restype = None
    lib.transcribe_run_params_init.argtypes = [ctypes.POINTER(_RunParams)]
    lib.transcribe_model_load_file.restype = ctypes.c_int
    lib.transcribe_model_load_file.argtypes = [
        ctypes.c_char_p, ctypes.POINTER(_ModelLoadParams), ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.transcribe_model_free.restype = None
    lib.transcribe_model_free.argtypes = [ctypes.c_void_p]
    lib.transcribe_session_init.restype = ctypes.c_int
    lib.transcribe_session_init.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(_SessionParams), ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.transcribe_session_free.restype = None
    lib.transcribe_session_free.argtypes = [ctypes.c_void_p]
    lib.transcribe_run.restype = ctypes.c_int
    lib.transcribe_run.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.c_int, ctypes.POINTER(_RunParams),
    ]
    lib.transcribe_raw_text.restype = ctypes.c_char_p
    lib.transcribe_raw_text.argtypes = [ctypes.c_void_p]
    lib.transcribe_detected_language.restype = ctypes.c_char_p
    lib.transcribe_detected_language.argtypes = [ctypes.c_void_p]

    version = (lib.transcribe_version() or b"").decode("ascii", "replace")
    if not version.startswith(BASE_VERSION):
        raise NotAvailable(f"transcribe.cpp version mismatch: got {version!r}, expected {BASE_VERSION}")
    for cls, abi_id in _ABI_CHECKS:
        if (ctypes.sizeof(cls) != lib.transcribe_abi_struct_size(abi_id)
                or ctypes.alignment(cls) != lib.transcribe_abi_struct_align(abi_id)):
            raise NotAvailable(f"transcribe.cpp ABI mismatch on {cls.__name__}")


def _load_lib(runtime: NativeRuntime, models_dir: Path | None = None) -> ctypes.CDLL:
    from .parakeet import NotAvailable

    lib_path = verify_runtime(runtime, models_dir).resolve()
    with _LIB_LOCK:
        cached = _LOADED_LIBS.get(lib_path)
        if cached is not None:
            return cached
        try:
            if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
                os.add_dll_directory(str(lib_path.parent))
            lib = ctypes.CDLL(str(lib_path))
        except OSError as exc:
            raise NotAvailable(f"could not load {lib_path.name}: {exc}") from exc
        _configure_lib(lib)
        status = lib.transcribe_init_backends(os.fsencode(str(lib_path.parent)))
        if status != _OK:
            msg = (lib.transcribe_status_string(status) or b"").decode("utf-8", "replace")
            raise NotAvailable(f"transcribe.cpp could not initialize compute backends: {msg}")
        lib.transcribe_log_set(_QUIET_LOG, None)
        _LOADED_LIBS[lib_path] = lib
        return lib


def preferred_backend() -> tuple[int, str]:
    key = platform_runtime_key()
    if key == "macos-arm64-metal":
        return _BACKEND_METAL, "metal"
    if key == "windows-x86_64-cpu-vulkan":
        from . import parakeet

        gb = parakeet.gpu_backend()[0]
        if gb == "vulkan":
            return _BACKEND_VULKAN, "vulkan"
    return _BACKEND_CPU, "cpu"


class _Handle:
    """One loaded model + session pair behind a single lock."""

    def __init__(self, lib: ctypes.CDLL, model_path: Path, backend_id: int, threads: int):
        from .parakeet import NotAvailable

        self._lib = lib
        self._model = ctypes.c_void_p()
        self._session = ctypes.c_void_p()
        mp = _ModelLoadParams()
        lib.transcribe_model_load_params_init(ctypes.byref(mp))
        mp.backend = backend_id
        status = lib.transcribe_model_load_file(os.fsencode(str(model_path)), ctypes.byref(mp), ctypes.byref(self._model))
        if status != _OK or not self._model.value:
            msg = (lib.transcribe_status_string(status) or b"").decode("utf-8", "replace")
            raise NotAvailable(f"could not load {model_path.name}: {msg}")
        sp = _SessionParams()
        lib.transcribe_session_params_init(ctypes.byref(sp))
        sp.n_threads = threads
        status = lib.transcribe_session_init(self._model, ctypes.byref(sp), ctypes.byref(self._session))
        if status != _OK or not self._session.value:
            lib.transcribe_model_free(self._model)
            self._model = ctypes.c_void_p()
            msg = (lib.transcribe_status_string(status) or b"").decode("utf-8", "replace")
            raise NotAvailable(f"could not create transcribe.cpp session: {msg}")

    def run(self, audio: np.ndarray) -> str:
        from .parakeet import NotAvailable

        block = np.ascontiguousarray(audio, dtype=np.float32)
        if block.size == 0:
            return ""
        rp = _RunParams()
        self._lib.transcribe_run_params_init(ctypes.byref(rp))
        rp.task = _TASK_TRANSCRIBE
        rp.timestamps = _TIMESTAMPS_NONE
        ptr = block.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        status = self._lib.transcribe_run(self._session, ptr, int(block.size), ctypes.byref(rp))
        if status != _OK:
            msg = (self._lib.transcribe_status_string(status) or b"").decode("utf-8", "replace")
            raise NotAvailable(f"transcribe.cpp decode failed: {msg}")
        raw = self._lib.transcribe_raw_text(self._session)
        return _strip_asr_header(raw.decode("utf-8", "replace")) if raw else ""

    def close(self) -> None:
        if self._session.value:
            self._lib.transcribe_session_free(self._session)
            self._session = ctypes.c_void_p()
        if self._model.value:
            self._lib.transcribe_model_free(self._model)
            self._model = ctypes.c_void_p()


class TranscribeTranscriber:
    """Satisfies `flow.asr.Transcriber` using `transcribe.cpp` (Qwen3-ASR-0.6B GGUF)."""

    engine = "parakeet"

    def __init__(self, variant: str = "qwen3-0.6b", model_dir: Path | None = None,
                 threads: int | None = None, lexicon=None, *, dev_vocab: bool = True):
        from . import parakeet
        from .lexicon import Lexicon

        self.variant = variant
        self._dir = Path(model_dir) if model_dir else None
        self._threads = threads if threads else parakeet.default_threads()
        self.lexicon = lexicon if lexicon is not None else Lexicon()
        self.dev_vocab = dev_vocab
        _, self.device = preferred_backend()
        self._handle: _Handle | None = None
        self._loading = False
        self._lock = threading.RLock()
        self._drops: list[Drop] = []
        self._drops_lock = threading.Lock()
        self._decode: dict | None = None

    @property
    def loaded(self) -> bool:
        return self._handle is not None

    @property
    def loading(self) -> bool:
        return self._loading

    def load(self, final=None) -> None:
        from . import parakeet

        with self._lock:
            if self._handle is not None:
                return
            self._loading = True
            try:
                runtime, why = platform_runtime()
                if runtime is None:
                    raise parakeet.NotAvailable(why)
                root = self._dir or parakeet.variant_dir(self.variant)
                variant = parakeet.VARIANTS[self.variant]
                model_path = root / variant.files[0].name
                if fs_safe.is_link(root) or fs_safe.is_link(model_path) or not model_path.is_file():
                    raise parakeet.NotAvailable(f"model not downloaded yet ({root})")
                if model_path.stat().st_size != variant.files[0].size:
                    raise parakeet.NotAvailable(f"{model_path.name} has unexpected size")
                lib = _load_lib(runtime)
                backend_id, device = preferred_backend()
                try:
                    self._handle = _Handle(lib, model_path, backend_id, self._threads)
                    self.device = device
                except parakeet.NotAvailable:
                    if backend_id == _BACKEND_CPU:
                        raise
                    self._handle = _Handle(lib, model_path, _BACKEND_CPU, self._threads)
                    self.device = "cpu"
            finally:
                self._loading = False

    def warmup(self) -> None:
        with self._lock:
            if self._handle is not None:
                self._handle.run(np.zeros(SAMPLE_RATE, dtype=np.float32))

    def unload(self) -> None:
        with self._lock:
            if self._handle is not None:
                self._handle.close()
                self._handle = None

    def take_drops(self) -> list[Drop]:
        with self._drops_lock:
            out, self._drops = self._drops, []
            return out

    def take_decode(self) -> dict | None:
        decode, self._decode = self._decode, None
        return decode

    def identity(self) -> list[tuple[str, str]]:
        from . import parakeet

        variant = parakeet.VARIANTS[self.variant]
        return [
            ("engine", f"parakeet-{self.variant}"),
            (f"model:{variant.name}", variant.revision),
            ("runtime", f"{REPO}@{VERSION}"),
            ("device", self.device),
        ]

    def text(self, audio: np.ndarray, *, final: bool = False, hotwords: str = "") -> str:
        block = np.ascontiguousarray(audio, dtype=np.float32)
        if block.size == 0:
            return ""
        with self._lock:
            self.load()
            assert self._handle is not None
            raw = self._handle.run(block)
        if not raw:
            return ""
        cleaned = clean_speech(raw)
        if not cleaned:
            self._decode = {"heard": raw, "corrected": raw, "word_scores": []}
            with self._drops_lock:
                self._drops.append(Drop(raw, "filler", None, None, final))
                del self._drops[:-DROP_HISTORY]
            return ""
        corrected = apply_vocabulary(cleaned, self)
        self._decode = {"heard": raw, "corrected": corrected, "word_scores": []}
        return corrected
