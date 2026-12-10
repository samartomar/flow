"""Parakeet TDT 0.6B v3 on onnx-asr: accuracy, speed, and the numbers the gate rests on.

Answers, for one variant at a time (`fp32` or `int8`, see `flow/parakeet.py`):

  1. Errors per 100 words on the EdAcc accent slice, per group — scored with
     `accent_bench.wer_counts`, the same scorer every other model in `flow/home/models.py`
     was scored with, on the same `manifest-edacc.jsonl` clips.
  2. Speed on the CPU: real-time factor, per-clip p50/p95, and load time.
  3. The distribution of the quality number the hallucination gate reads, over those clips
     (p1/p5/p50, and the share below the bar): the **mean token log-probability** for the
     onnx-asr builds (`clean.TOKEN_LOGPROB_MIN`), or the **mean word confidence** the GPU
     helper reports (`clean.WORD_CONF_MIN`) — what real speech looks like to the gate, which
     is what the threshold has to stay clear of.
  4. What the model says to silence and noise: the eight clips with nothing in them
     (four synthetic, four recorded in a room with a fan) and the four recorded with speech
     in them for contrast — and the mean log-probability of anything it invents.

The model is built by `flow.parakeet.load_model` and decoded by `flow.parakeet.decode`, so
this measures what Flow runs, thread count included. It needs the `[parakeet]` extra:

    uv run --extra parakeet python scripts/parakeet_bench.py fp32 [--model-dir DIR]
    uv run --extra parakeet python scripts/parakeet_bench.py int8 --threads 8 --limit 50
    uv run --extra parakeet python scripts/parakeet_bench.py v2-int8 --model-dir DIR
    uv run python scripts/parakeet_bench.py gpu --backend vulkan --models-dir DIR

The `gpu` variant starts parakeet.cpp's server (`--backend cuda` or `vulkan`) from the
helper that `fetch("gpu")` installed under `--models-dir` (default `~/.flow/models`), and
needs neither the extra nor onnx-asr; `cuda` needs the `[cuda]` wheels.

Writes `.bench/accent/results-parakeet-<variant><tag>.json` (a few KB: per-clip numbers,
no audio). `--model-dir` points at a directory of the variant's files when they are not
under `~/.flow/models`. The recorded silence clips are 48 kHz and are resampled here;
`accent_bench.load_wav` does not resample, and the accent clips are already 16 kHz.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import time
import wave
import zipfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from accent_bench import BENCH, load_wav, wer_counts  # noqa: E402
from flow import parakeet  # noqa: E402
from flow.clean import TOKEN_LOGPROB_MIN, WORD_CONF_MIN  # noqa: E402
from flow.diag import bench_identity  # noqa: E402

SR = 16000
RECORDINGS = BENCH.parent

#: The recordings with nothing to hear, then the ones with speech in them. Same names the
#: spike used, so numbers compare across runs.
EMPTY = ["room", "fan45_quiet", "fan55_quiet", "setup_quiet"]
SPOKEN = ["acoustic", "fan45_speech", "fan55_speech", "setup_speech"]


def load_resampled(path: Path) -> np.ndarray:
    """A recording as mono float32 at 16 kHz, by linear interpolation (these are noise
    and speech for a gate measurement, not a fidelity test)."""
    with wave.open(str(path), "rb") as w:
        rate, channels = w.getframerate(), w.getnchannels()
        raw = w.readframes(w.getnframes())
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        a = a.reshape(-1, channels).mean(axis=1)
    if rate != SR:
        n = int(len(a) * SR / rate)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
    return a


def silence_cases() -> dict[str, tuple[np.ndarray, bool]]:
    """{name: (audio, expected_empty)} — seeded, so two runs hear the same noise."""
    rng = np.random.default_rng(11)
    cases = {
        "digital silence 3s": np.zeros(3 * SR, np.float32),
        "very quiet noise 3s": (rng.standard_normal(3 * SR) * 0.0003).astype(np.float32),
        "room-ish noise 3s": (rng.standard_normal(3 * SR) * 0.004).astype(np.float32),
        "loud noise 3s": (rng.standard_normal(3 * SR) * 0.05).astype(np.float32),
    }
    out = {name: (audio, True) for name, audio in cases.items()}
    for name in EMPTY + SPOKEN:
        path = RECORDINGS / f"{name}.wav"
        if path.exists():
            out[name] = (load_resampled(path), name in EMPTY)
    return out


def percentile(values: list[float], q: float) -> float | None:
    return float(np.percentile(values, q)) if values else None


OFFICIAL_REVISION = "541d1f99c6b0c3cd0b11a95167540bb8edefd82b"
OFFICIAL_RUNTIME = {
    "cuda": "bb10ec6dc4bbc0b385a3a8c104ec85e64453a66b55ed1b7634fb978ea3844279",
    "vulkan": "3427c6c73003fbb68faa6ff1c0a71adabf22a1814688da6bde05ed8a144a91ea",
}
OFFICIAL_SHA256 = "e3880d0aaaaf2c308ea2c35016b2b895c423eb3fda924c1b463d1c19b7f4d32e"


def sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_shipped_weights(key: str, directory: Path | None = None) -> None:
    directory = directory or parakeet.variant_dir(key)
    for file in parakeet.VARIANTS[key].files:
        path = directory / file.name
        if sha256(path) != file.sha256:
            raise ValueError(f"{file.name} does not match the shipped {key} control")


def official_identity(backend: str, archive: Path, exe: Path, weights: Path) -> dict:
    archive_hash = sha256(archive)
    if archive_hash != OFFICIAL_RUNTIME.get(backend):
        raise ValueError("official Windows runtime archive does not match the backend pin")
    model_hash = sha256(weights)
    if model_hash != OFFICIAL_SHA256:
        raise ValueError("official GGUF does not match its pin")
    binary_hash = sha256(exe)
    with zipfile.ZipFile(archive) as release:
        with release.open(f"{archive.stem}/bin/nemo-speech.exe") as binary:
            if hashlib.file_digest(binary, "sha256").hexdigest() != binary_hash:
                raise ValueError("official executable does not match the pinned archive")
    return {"runtime": "NVIDIA/NeMo-Speech.cpp@v0.3.1", "runtime_archive_sha256": archive_hash,
            "server-sha256": binary_hash, "weights-sha256": model_hash,
            "weights-revision": f"nvidia/parakeet-tdt-0.6b-v3@{OFFICIAL_REVISION}"}


def parakeet_identity(label: str, variant_key: str, backend: str,
                      overrides: dict | None = None) -> dict:
    import importlib.metadata as md

    variant = parakeet.VARIANTS[variant_key]
    model_key = f"parakeet-{label}"
    result = bench_identity(device=backend)
    result["flow-revision"] = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent.parent,
        capture_output=True, text=True, check=False,
    ).stdout.strip()
    result["os"] = platform.platform()
    result["cpu"] = platform.processor()
    result["models"][model_key] = f"{variant.repo}@{variant.revision}"
    result["weights-files"] = {file.name: file.sha256 for file in variant.files}
    if variant_key == "gpu":
        result["runtime"] = f"{parakeet.CPP_REPO}@{parakeet.CPP_VERSION}"
        result["server-sha256"] = parakeet.RUNTIMES[backend].exe_sha256
    else:
        result.update({name: md.version(name) for name in ("onnx-asr", "onnxruntime")})
    if overrides:
        result.update(overrides)
        if "weights-revision" in overrides:
            result["models"][model_key] = overrides["weights-revision"]
            result.pop("weights-files")
    return result


class OfficialServer(parakeet._Helper):
    """Benchmark NVIDIA's HTTP adapter without adding it to Flow's build choices."""

    ready_message = "serve session started"

    def __init__(self, exe: Path, model: Path, backend: str):
        super().__init__(exe, model)
        self.backend = backend

    def argv(self) -> list[str]:
        return [str(self.exe), "serve", "--asr-model", str(self.model), "--backend",
                self.backend, "--host", "127.0.0.1", "--port", str(self.port), "--no-ui",
                "--verbose"]

    def recognise(self, audio: np.ndarray) -> dict:
        answer = super().recognise(audio)
        # NeMo's HTTP API calls this field "confidence". Flow's shipped server calls it "conf".
        for word in answer.get("words") or ():
            word["conf"] = word.get("confidence")
        return answer


def start_custom_weights(backend: str, weights: Path):
    """Use the shipped helper with a separately pinned comparison artifact."""
    exe = parakeet.verify_runtime(backend)
    dirs = parakeet.cuda_dirs() if backend == "cuda" else []
    helper = parakeet._Helper(exe, weights.resolve(), dirs)
    try:
        helper.start()
        helper.recognise(np.zeros(SR, np.float32))
    except BaseException:
        helper.stop()
        raise
    return helper


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("variant", choices=sorted(parakeet.VARIANTS))
    ap.add_argument("--model-dir", default=None, help="the variant's files, if not installed")
    ap.add_argument("--backend", choices=sorted(parakeet.RUNTIMES), default=None,
                    help="gpu variant: which helper to run (default: what Flow would pick)")
    ap.add_argument("--models-dir", default=None,
                    help="where the helper and models were installed (default ~/.flow/models)")
    ap.add_argument("--threads", type=int, default=None,
                    help=f"intra-op threads (default {parakeet.default_threads()}, as Flow)")
    ap.add_argument("--manifest", default="manifest-edacc.jsonl")
    ap.add_argument("--limit", type=int, default=10**9, help="first N clips (smoke runs)")
    ap.add_argument("--tag", default="", help="suffix for the results file")
    ap.add_argument("--weights-revision", help="repo@revision for non-control --model-dir weights")
    ap.add_argument("--weights-sha256", help="expected checksum for non-control weights")
    ap.add_argument("--official-server", type=Path, help="verified NeMo-Speech.cpp binary")
    ap.add_argument("--official-weights", type=Path, help="pinned NVIDIA v3 Q8_0 GGUF")
    ap.add_argument("--runtime-archive", type=Path, help="archive the candidate came from")
    ap.add_argument("--device-index", type=int, default=0, help="official GPU device index")
    args = ap.parse_args()
    if args.official_server and (args.variant != "gpu" or not args.backend
                                 or not args.official_weights or not args.runtime_archive):
        ap.error("official comparison requires gpu, --backend, --official-weights and --runtime-archive")
    if args.official_weights and not args.official_server:
        ap.error("--official-weights requires --official-server")

    if args.models_dir:
        parakeet.MODELS_DIR = Path(args.models_dir)
    gpu = args.variant == "gpu"
    backend = (args.backend or parakeet.gpu_backend()[0]) if gpu else ""
    label = f"{args.variant}-{backend}" if gpu else args.variant
    threads = args.threads or parakeet.default_threads()
    model = None
    identity = {}
    if gpu and not args.official_server:
        weights = (Path(args.model_dir) if args.model_dir else parakeet.variant_dir("gpu"))
        weights /= parakeet.VARIANTS["gpu"].files[0].name
        digest = sha256(weights)
        expected = args.weights_sha256 or parakeet.VARIANTS["gpu"].files[0].sha256
        if digest != expected or bool(args.weights_sha256) != bool(args.weights_revision):
            ap.error("weights must match the shipped pin or supply a revision and matching SHA-256")
        identity["weights-sha256"] = digest
    if not gpu:
        verify_shipped_weights(args.variant, Path(args.model_dir) if args.model_dir else None)
    try:
        if args.official_server:
            label += "-official"
            identity.update(official_identity(backend, args.runtime_archive,
                                              args.official_server, args.official_weights))
            model = OfficialServer(args.official_server.resolve(), args.official_weights.resolve(),
                                   f"{backend}:{args.device_index}")
            identity["requested_device"] = model.backend
            t0 = time.perf_counter()
            model.start()
        else:
            t0 = time.perf_counter()
            if gpu and args.weights_sha256:
                model = start_custom_weights(backend, weights)
            else:
                model = parakeet.load_model(args.variant, args.model_dir, threads, backend or None)
        load_s = time.perf_counter() - t0
        if gpu:
            identity["runtime_device_log"] = [
                line for line in model.log_text().splitlines()
                if any(key in line.lower() for key in ("gtx", "radeon", "cuda", "vulkan", "metal"))
            ]
        print(f"parakeet {label}: load {load_s:.2f}s"
              + ("" if gpu else f", {threads} threads"), flush=True)
        run(args, model, label, gpu, backend, threads, load_s, identity)
    finally:
        if gpu and model is not None:
            model.stop()


def run(args, model, label, gpu, backend, threads, load_s, extra_identity) -> None:
    for _ in range(3):  # warm-up: kernel selection and allocator growth, off the clock
        parakeet.decode_full(model, np.zeros(3 * SR, np.float32))

    quiet = []
    for name, (audio, expected_empty) in silence_cases().items():
        text, lp, conf = parakeet.decode_full(model, audio)
        quality = lp if lp is not None else conf
        quiet.append({"name": name, "expected_empty": expected_empty, "text": text,
                      "mean_logprob": lp, "mean_word_conf": conf})
        shown = "-" if quality is None else f"{quality:.2f}"
        print(f"[{'silence' if expected_empty else 'speech '}] {name:20} -> {text!r} "
              f"({'conf' if gpu else 'mean lp'} {shown})", flush=True)

    rows = [json.loads(line) for line in (BENCH / args.manifest).open(encoding="utf-8")]
    rows = rows[:args.limit]
    groups: dict[str, dict] = {}
    clips, latencies, logprobs, confs = [], [], [], []
    for row in rows:
        audio = load_wav(BENCH / row["wav"])
        t = time.perf_counter()
        text, lp, conf = parakeet.decode_full(model, audio)
        took = time.perf_counter() - t
        errors, words = wer_counts(row["ref"], text)
        g = groups.setdefault(row["group"], {"errors": 0, "words": 0, "audio": 0.0,
                                             "decode": 0.0, "clips": 0, "empty": 0})
        g["errors"] += errors
        g["words"] += words
        g["audio"] += len(audio) / SR
        g["decode"] += took
        g["clips"] += 1
        g["empty"] += not text
        latencies.append(took)
        if lp is not None:
            logprobs.append(lp)
        if conf is not None:
            confs.append(conf)
        clips.append({"wav": row["wav"], "group": row["group"], "errors": errors,
                      "words": words, "seconds": len(audio) / SR, "decode_s": took,
                      "mean_logprob": lp, "mean_word_conf": conf, "text": text})

    print(f"\n{'group':12} {'errors/100':>10} {'clips':>6} {'words':>7} {'rtf':>6}")
    for name, g in sorted(groups.items()):
        print(f"{name:12} {100 * g['errors'] / g['words']:10.1f} {g['clips']:6d} "
              f"{g['words']:7d} {g['decode'] / g['audio']:6.3f}")
    errors = sum(g["errors"] for g in groups.values())
    words = sum(g["words"] for g in groups.values())
    audio_s = sum(g["audio"] for g in groups.values())
    decode_s = sum(g["decode"] for g in groups.values())
    values, bar = (confs, WORD_CONF_MIN) if gpu else (logprobs, TOKEN_LOGPROB_MIN)
    below = sum(v < bar for v in values)
    summary = {
        "errors_per_100": 100 * errors / words,
        "rtf": decode_s / audio_s,
        "p50_ms": 1000 * float(np.median(latencies)),
        "p95_ms": 1000 * float(np.percentile(latencies, 95)),
        "load_s": load_s,
        "empty_clips": sum(g["empty"] for g in groups.values()),
        "quality": "mean_word_conf" if gpu else "mean_logprob",
        "quality_p1": percentile(values, 1),
        "quality_p5": percentile(values, 5),
        "quality_p50": percentile(values, 50),
        "clips_below_threshold": below,
        "clips_with_quality": len(values),
        "threshold": bar,
        "clips": len(clips),
    }
    print(f"\nTOTAL parakeet {label}: errors/100 words={summary['errors_per_100']:.1f} "
          f"rtf={summary['rtf']:.3f} ({1 / summary['rtf']:.0f}x real time) "
          f"p50={summary['p50_ms']:.0f}ms p95={summary['p95_ms']:.0f}ms load={load_s:.2f}s "
          f"empty={summary['empty_clips']}")
    print(f"{'mean word conf' if gpu else 'mean token log-prob'} over {len(values)} clips: "
          f"p1={summary['quality_p1']} p5={summary['quality_p5']} "
          f"p50={summary['quality_p50']}; {below} below {bar}")
    invented = [q for q in quiet if q["expected_empty"] and q["text"]]
    print(f"silence/noise: {len(invented)} of "
          f"{sum(q['expected_empty'] for q in quiet)} empty clips invented text"
          + "".join(f"\n  {q['name']}: {q['text']!r} (quality "
                    f"{(q['mean_logprob'] if q['mean_logprob'] is not None else q['mean_word_conf'])})"
                    for q in invented))

    out = BENCH / f"results-parakeet-{label}{args.tag}.json"
    if args.weights_revision:
        extra_identity["weights-revision"] = args.weights_revision
    payload = {
        "identity": parakeet_identity(label, args.variant, backend or "cpu", extra_identity),
        "variant": args.variant, "backend": backend, "threads": None if gpu else threads,
        "summary": summary,
        "groups": groups, "silence": quiet, "clips": clips}
    out.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    print(f"detail -> {out}")


if __name__ == "__main__":
    main()
