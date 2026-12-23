# Hindi & Hinglish Model Qualification, 24 December 2026

Evaluated locally on an **Apple M5 Pro** (macOS, 8 CPU threads for CPU runs, Metal GPU for accelerated runs) to find models that support Hindi without degrading Flow's English accuracy, latency, silence gate (P2), or zero-extra-dependency footprint (R16).

Compact per-run JSON summaries live under `.bench/hindi/`.

## Test Suites

- **Hindi (`google/fleurs` `hi_in` test):** 80 human read-speech clips (945.0 s), scored with NFC-normalized Unicode WER & CER (preserving Devanagari `\u0900-\u097F` + ASCII `[a-z0-9]`, stripping `।`/`॥`/punctuation).
- **Hinglish (`dianavdavidson/MUCS-Hinglish` test):** 40 human code-mixed software-tutorial clips (253.7 s), same Unicode scorer plus Latin-script percentage.
- **English regression (Flow's EdAcc slice):** 60 `indian` + 60 `us-control` clips from `.bench/accent/manifest-edacc.jsonl`, scored with Flow's exact `scripts/accent_bench.wer_counts`.
- **Silence / noise gate (P2):** Flow's 12 clips from `scripts/parakeet_bench.py` (4 synthetic silence/noise, 4 quiet room/fan recordings, 4 spoken recordings).
- **Partial latency gate (R4):** Prefixes of 2, 5, 10, 15, 20, 28 s against Flow's 1.5 s budget (`scripts/asr_bench.PARTIAL_BUDGET_SEC`).

## Results Summary

| Model | Runtime | License | Disk | Load | Peak RSS | FLEURS Hi WER / CER | MUCS Hinglish WER / Latin % | EdAcc Indian / US (auto) | Silence (P2) | RTF (Hi / En) | R4 Pass | Punct / Digits | New Flow deps |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| Parakeet v3 Metal *(control)* | parakeet.cpp Metal | CC BY 4.0 | 941 MB | 0.41 s | ~1.0 GB | — | — | 15.48% / 16.36% | 0 / 8 | — / 0.010 | yes | Yes / Yes | none |
| Parakeet v2 Metal *(control)* | parakeet.cpp Metal | CC BY 4.0 | 904 MB | 0.32 s | ~1.0 GB | — | — | 16.20% / 17.32% | 0 / 8 | — / 0.009 | yes | Yes / Yes | none |
| **Qwen3-ASR-0.6B (`Q8_0`)** | **transcribe.cpp v0.6.0 Metal** | **Apache-2.0** | **850 MB** | **0.08 s** | **424 MB** | **19.76% / 11.26%** | 50.62%\* / 27.4% | **16.00% / 15.40%** (115/120 EN) | **0 / 8** | **0.047 / 0.024** | **28 s** | **Yes / Yes** | **none (ctypes)** |
| Qwen3-ASR-0.6B (8-bit MLX) | mlx-audio Metal | Apache-2.0 | 1.0 GB | 0.59 s | 1.16 GB | 19.12% / 10.70% | 50.80%\* / 24.3% | 16.00% / 15.66% (115/120 EN) | 0 / 8 | 0.039 / 0.024 | 28 s | Yes / Yes | mlx-audio |
| **Koyal-hi-120M (`int8`)** | **onnx-asr 0.12.0 CPU** | **CC BY 4.0** | **201 MB** | **0.31 s** | **1.39 GB** | **9.63% / 3.65%** | 56.46% / 0.0% | Hindi-only | **0 / 8** | **0.011 / —** | **28 s** | **Yes / Yes** | **none (onnx-asr)** |
| SraVaani-1.5 *(not shipped)* | TorchScript FP16 CPU | MIT (gated) | 938 MB | 0.50 s | 2.63 GB | 14.28% / 13.50% | 47.96%\* / 41.9% | 45.20% / 57.22% | 0 / 8 | 0.055 / 0.099 | 28 s | No / Words | torch+transformers |
| Shruti `hi/onnx-int8` *(not shipped)* | onnxruntime CPU | Apache-2.0 | 53 MB | 0.96 s | 435 MB | 19.91% / 12.40% | 26.73% / 37.8% | 38.18% / 51.01% | 2 / 8 | 0.050 / 0.064 | 20 s (b5) | No / Words | none |
| Whisper-small Hindi LoRA *(not shipped)* | CT2 int8 CPU | Apache+MIT | 253 MB | 1.68 s | 677 MB | 23.96% / 9.82% (b5) | 69.91% / 0.0% | 71.21% / 28.70% | 8 / 8 | 0.363 / 0.150 | 2 s (b5) | Yes / Yes | ctranslate2 |

*\*On MUCS-Hinglish, Qwen3-ASR and SraVaani-1.5 transcribed trailing adjacent-sentence bleed omitted from MUCS reference cuts and capitalized English terms, inflating raw WER.*

## Shipped Builds & Pins

Both qualified additions are opt-in in **Settings → Speech**; Parakeet English remains the default.

| Build key | Model & pinned revision | Verified bytes | Runtime |
| --- | --- | ---: | --- |
| `qwen3-0.6b` | `handy-computer/Qwen3-ASR-0.6B-gguf` @ `7e7c69a577fa2725dfedbe34b5e999336e30a19b` (`Qwen3-ASR-0.6B-Q8_0.gguf`, SHA-256 `f081b2d5e23bd669d92cc331d722a8a0681943b8e6f34b48996fd5c319b5acd8`) | 850,423,456 | `handy-computer/transcribe.cpp` `v0.6.0` via pure-stdlib `ctypes` (`flow/transcribe_runtime.py`) |
| `koyal-hi-int8` | `adalat-ai/koyal-hi-120m-1.0-onnx` @ `7430294230d0eb468efaba028bf410226a8c5ca4` (`encoder-model.int8.onnx`, `decoder_joint-model.int8.onnx`, `vocab.txt`, `config.json`) | 200,873,088 | Existing `onnx-asr 0.12.0` (`nemo-conformer-tdt`, bundled `nemo80.onnx`) |

## Why These Two

- **`Qwen3-ASR-0.6B` (`qwen3-0.6b`)** is the first local model measured that handles **English + Hindi in one model with zero manual switching**: on EdAcc auto-detect it matches Parakeet v2 on Indian English (`16.00%` vs `16.20%`) and beats both Parakeet v2 and v3 on US English (`15.40%` vs `16.36–17.32%`), keeps `0 / 8` silence inventions, passes the 28 s R4 prefix gate, and loads in 76 ms with memory-mapped Metal weights via `transcribe.cpp` (zero new Python dependencies).
- **`Koyal-hi-120M` (`koyal-hi-int8`)** is a fast, zero-new-dependency drop-in for dedicated Hindi dictation: `9.63%` WER / `3.65%` CER on FLEURS Hindi with Rich Orthography (punctuation + formatted digits), `93×` real time on CPU (`0.011` RTF), `0.31 s` load, and `0 / 8` silence inventions inside Flow's existing `onnx-asr`.
