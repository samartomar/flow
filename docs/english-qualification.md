# English Dictate smoke check, 17 December 2026

## Choosing the build

[NVIDIA Unified English](https://huggingface.co/nvidia/parakeet-unified-en-0.6b/tree/fe53cd885760c96b6a5f51a0bfd362cb4584a98b)
ships a NeMo RNN-T checkpoint under the NVIDIA Open Model License. I checked
compatibility before running v2. Flow's [parakeet.cpp v0.6.1](https://github.com/mudler/parakeet.cpp/tree/v0.6.1)
does not list this architecture. The [Unified GGUF](https://huggingface.co/handy-computer/parakeet-unified-en-0.6b-gguf)
targets transcribe.cpp. The [ONNX export](https://huggingface.co/bobNight/parakeet-unified-en-0.6b-onnx/tree/09e9060322d99c5f070010724786e6ee090fd51d)
has different graph filenames and a WordPiece vocabulary without numeric IDs.
Flow's onnx-asr 0.12.0 NeMo adapter requires token/ID pairs and decodes SentencePiece
word boundaries. This was a format check only. No Unified transcription was measured.

Both English paths use [NVIDIA Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2)
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The publishers below
converted and quantized the weights. Flow downloads those files unchanged. Retain
attribution, the license link and the conversion notice when distributing them.

| Build | Conversion and pinned revision | Verified model bytes | Runtime |
| --- | --- | ---: | --- |
| CPU v2-int8 | [istupakov ONNX](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v2-onnx/tree/0bbb45a3365852604aef28b538a8f066f4ccaa85) | 661,331,545 | onnx-asr 0.12.0, ONNX Runtime 1.28.0 CPU, 8 threads |
| Metal v2-gpu | [mudler GGUF Q8_0](https://huggingface.co/mudler/parakeet-cpp-gguf/tree/07a08a3a405d20c5434b9a1442f6e6cf571f57ad) | 903,835,936 | parakeet.cpp v0.6.1 Metal |
| Metal v3 control | [mudler GGUF Q8_0](https://huggingface.co/mudler/parakeet-cpp-gguf/tree/741158ae71e64ef5c89385862c18f777d07a97a1) | 940,663,680 | same Metal helper |

The MIT-licensed helper is shared. Add 2,587,801 bytes for its pinned Metal archive
on a clean install. This Mac already had the helper. Flow verified its executable.
Model sizes exclude the helper. See [the catalog](../flow/parakeet.py) for SHA-256 pins.

## Mac results

On an Apple M5 Pro with macOS 27.2.1 I verified the cache against the file hashes,
set HF_HUB_OFFLINE=1 and blocked non-loopback Python socket connections with an
audit hook. The Metal helper uses localhost. This checks offline use at the
application boundary, without disconnecting the machine.

I fed the same mono 16 kHz PCM16 WAVs to ScriptedMic during Session.talk_start()
and talk_end(), using 120 ms of seeded room noise at each end. The harness passed
the completed Dictate draft to Flow's Mac paste helper and read back a separate
AppKit NSTextView. A private pasteboard and PID-scoped Cmd-V isolated the editor.
This bypasses the physical microphone, chord, pill and normal target selection.
Times include release through editor readback with the model loaded.

| Expected | English CPU | English Metal | v3 Metal |
| --- | --- | --- | --- |
| Please send the report tomorrow. | Exact, 171 ms | Exact, 128 ms | Exact, 128 ms |
| Please schedule a meeting with Priya on Friday. | Priyar for Priya, 151 ms | Priyar for Priya, 100 ms | Priyar for Priya, 64 ms |
| Run the Python script in Docker. | Exact, 103 ms | Exact, 83 ms | Exact, 82 ms |
| Uh for me I think it's Harry Potter like | For me, I think it's Harry Porter. (103 ms) | For me, I think it's Harry Potter. (68 ms) | For me I think it's Harry Potter. Next. (75 ms) |
| Two seconds of silence | Empty | Empty | Empty |
| Buenos días, ¿cómo estás? | — | — | Exact, 67 ms |

The first and third clips use Samantha. The second uses Rishi (en_IN).
The fourth is human Indian-accented English from EdAcc, speaker EDACC-C09-A,
row 441. The Spanish control uses Mónica. Recordings stayed local.

No unexpected language changes occurred. V3 added “Next.” to the human clip.
All three paths omitted the opening “uh” and trailing “like”. No English path
invented additional words. None showed a conspicuous delay. Load times on this
run were 671 ms for CPU v2, 264 ms for Metal v2 and 269 ms for Metal v3.
The CPU run selected the fallback build explicitly. It demonstrates real CPU
recognition, leaving automatic failure recovery for the startup integration check.

## Windows status

Windows replay is **blocked on a Windows host**. The existing CPU catalog records
the v2 INT8 build on Windows. The [November CUDA comparison](audit-2026-11-23/README.md)
ran v2 Q8_0 on a GTX 1070 with the same helper version and reported 15.54 errors
per 100 words, median 86 ms and no inventions on eight silent clips. This is prior
evidence only. English prefers that build on CUDA. Vulkan has no verified English
GPU run, so English selects v2 INT8 CPU there. Repeat the editor clips on Windows
CPU and CUDA and verify CPU recovery after GPU initialization failure before
closing #80. Vulkan v2 acceleration remains unqualified.
