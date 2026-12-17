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

## Integrated Mac replay (#83)

I launched Flow with an empty profile and copies of the verified model caches.
The Settings API drove each change. At each ready state the label, session
build and saved choice agreed. During the switch to v3, Settings continued
to report English until v3 loaded. A fresh offline process restored v3 and
then switched back to cached English. The network restrictions and editor
were the same as above. This bypassed the pill, physical keys, microphone
and browser clicks. It did not test a fresh network download.

| Mac build | Dictate editor readback | Refine, Ask and hands-free |
| --- | --- | --- |
| English only, v2 Metal | Short and technical exact. “Priyar” for “Priya”. Human clip “For me I think it's Harry Potter.” | All received “Please send the report tomorrow.” |
| Multilingual, v3 Metal | “Buenos días, ¿cómo estás?” before and after restart | All received “Buenos días, ¿cómo estás?” |
| English only, v2 Metal restored | Short exact after switching back | Skipped repeat |
| English only, v2 INT8 CPU | Automatic recovery after a simulated Metal helper launch failure. Short and technical exact. “Priyar” for “Priya”. Human clip “For me I think it's Harry Porter. Like” | All received “Please send the report tomorrow.” |

Refine and Ask prompts contained the words shown before a controlled agent
returned a fixed response. Hands-free used the local speech gate. On each
build, silence left the draft untouched, produced no paste and triggered
neither agent. The spoken English command “Delete the last word” removed
“tomorrow” or “estás” from the hands-free draft. Neither English build
inserted a new word or changed language. The trailing “Like” was in the
source recording. Realtime Live was outside this check.

See the [startup](../tests/test_first_run.py),
[Settings](../tests/test_home_settings_speech_agent.py),
[Home engine](../tests/test_home_engine.py) and
[decoder switch](../tests/test_engine_switch.py) regression tests.

## Windows CPU results

[Windows Server 2025 replay](https://github.com/samartomar/flow/actions/runs/49991899071)
passed at [5151d3f](https://github.com/samartomar/flow/commit/5151d3f19de29b30e7f1c9f46737bca2f7b5bc70).
The runner generated three local SAPI clips, verified both caches and launched
a fresh process with HF_HUB_OFFLINE=1 and a Python audit hook blocking socket
connections and DNS lookup. Both models ran on CPU with onnx-asr 0.12.0 and
ONNX Runtime 1.28.0. English used the same 661,331,545-byte INT8 build as the
Mac. The [multilingual INT8 control](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx/tree/96a516af41686ac16739edcdf3f3292d8cab5789)
weighed 670,619,803 bytes. The link points to an identical copy after the original upstream revision `8f23f0c` became unavailable. Load times were 2.92 s and 2.74 s respectively.

The harness replayed identical clips into each Dictate session, bypassing the
physical chord, microphone and pill. Flow pasted every spoken draft into a
separate foreground Win32 edit control. Editor readback matched every draft.
Times include release through readback.

| Expected | English v2 CPU | Multilingual v3 CPU |
| --- | --- | --- |
| Please send the report tomorrow. | Exact, 341 ms | Ple send the report tomorrow. (356 ms) |
| Please schedule a meeting with Priya on Friday. | Exact, 472 ms | Exact, 476 ms |
| Run the Python script in Docker. | Exact, 382 ms | Exact, 427 ms |
| Silence | Empty, no paste | Empty, no paste |

Neither model switched language or added words. Windows used synthetic speech
only. The human Indian-accented recording was checked on Mac.

## Windows acceleration

The [November CUDA comparison](audit-2026-11-23/README.md) ran v2 Q8_0 on a
GTX 1070 with the same helper version and reported 15.54 errors per 100 words,
median 86 ms and no inventions on eight silent clips. English prefers that
build on CUDA. Vulkan has no verified English GPU run, so English selects v2
INT8 CPU there. The Windows runner exercised CPU directly. CUDA editor replay
and automatic CPU recovery from GPU initialization failure remain unverified
by this run.

## Integrated Windows startup and switching (#83)

[Windows CPU replay at 370454e](https://github.com/samartomar/flow/actions/runs/49993550768)
ran Flow's startup with a fresh profile and CPU device selection. The harness
replaced the microphone and pill with scripted input and a session pump. It
called the Settings model API directly and read the separate Win32 editor.
Only English v2 downloaded at startup. Selecting Multilingual downloaded v3.
A fresh process with Python network access blocked restored v3, then switched
back to cached English. At each step the active build, saved profile and
verified weights agreed. Both POSTs and all four GETs returned 200.

An [earlier cached switch](https://github.com/samartomar/flow/actions/runs/49992895871)
returned 503. The rerun used the longer build request deadline. About 3.6 s
elapsed from the preceding command result to the successful offline switch
response. That interval includes model loading.

| Dictate stage | Short phrase | Priya sentence | Python and Docker |
| --- | --- | --- | --- |
| First launch, English | Exact, 390 ms | Exact, 443 ms | Exact, 320 ms |
| Multilingual after download | Exact, 375 ms | “Ple” for “Please”, 454 ms | Exact, 399 ms |
| Multilingual after offline restart | “Ple” for “Please”, 356 ms | “Ple” for “Please”, 424 ms | Exact, 350 ms |
| Cached English offline | Exact, 375 ms | Exact, 444 ms | Exact, 399 ms |

The expected sentences are in the Windows CPU table above. Every spoken
sentence landed via Flow paste. Silence produced no draft or paste in any
stage. Saying “Delete the last two words” changed the draft “One two three
four” to “One two” in all four stages. The runner had only US English SAPI
voices. This Windows run skipped human Indian-accented English, Spanish on
v3, Refine, Ask and hands-free replay. The draft edit above tested a spoken
command in Dictate. The Mac table records separate coverage for those checks.

### Windows cross-feature follow-up

[Windows CPU replay at 0e7844b](https://github.com/samartomar/flow/actions/runs/49994377214)
repeated those four stages with scripted microphone input. Refine and Ask
returned fixed responses so the check could inspect the recognized text sent
to each agent. Spanish came from eSpeak NG, resampled from 22,050 to 16,000 Hz.
Human Indian-accented English remains untested on Windows.

- Both English v2 stages pasted all three English sentences exactly into
  the Win32 editor. Hands-free Dictate, Refine and Ask heard “Please send
  **a** report tomorrow.” for “Please send **the** report tomorrow.”
  Deleting the last word left “Please send a report”.
- Both v3 stages reproduced the English results in the integrated table.
  For “Buenos días, ¿cómo estás?” the editor read “Buenos días,¿cómo estás?”
  after 555 ms and 534 ms respectively. Hands-free Dictate, Refine and Ask
  also omitted the space after the comma. Deleting the last word left
  “Buenos días,¿cómo”.
- At every stage the two-word deletion left “One two”. Silence left no
  draft, triggered no paste and called neither agent.
