# Developing Flow

How the source is laid out, how it is tested, and how a distributable is built.
[docs/architecture.md](architecture.md) is the runtime reference underneath this —
data flow, threads, the event stream and the tuning constants with their measurements.

## Layout

```
flow/
  __main__.py  entry point: parses flags, prints diagnostics, wires the pieces together
  session.py   state machine, threaded decoder, draft + undo, mode, rescue, learning
  edits.py     edit-vs-append routing, verb snapping, and the local string operations
  phonetic.py  vendored Double Metaphone + the span search the router and edits share
  refine.py    agent-CLI adapter: semantic rewrite, prompt polish (P5), converse ask (P9)
  asr.py       transcriber contract, drop diagnostics and GPU library discovery
  parakeet.py  build selection, downloads, ONNX CPU recognition and GPU helper
  clean.py     rejecting text the model invented rather than heard, with the evidence
  audio.py     mic capture and the speech gate (RMS, adaptive floor, pre-roll)
  calibrate.py first-run measurement of this room and this voice (P8)
  profile.py   what Flow learned about one person, stored locally (P8/P4)
  lexicon.py   saved corrections, re-read on change
  thread.py    what has already been sent, bounded (P6)
  speak.py     spoken replies through one long-lived System.Speech host (P9)
  ui.py        the pill, the draft bubble and the hand editor (tkinter), DPI-aware
  inject.py    clipboard + SendInput, and terminal-safe paste (ctypes, P7)
  hotkey.py    RegisterHotKey on its own message-loop thread (ctypes)
  keys_mac.py, inject_mac.py, windows_mac.py, mac_app.py
               the Mac's hands, paste, window questions and Flow.app link
native/       Swift compiled on a Mac: flow_keys (event tap, paste), flow_stt
               (on-device decoder), flow_app (Flow.app: menu bar and permissions)
  diag.py      the wordless trace, and the identity block every benchmark records
scripts/       benchmarks, probes, the soak test and the self-drive harness
tests/         ~3,100 tests: routing, state machine, filters, phonetics, resilience
docs/          what Flow is for, the roadmap, the analysis, the recording kit
```

`tkinter` and `ctypes` are stdlib, which is how the GUI, global hotkeys, text injection,
DPI awareness and speech synthesis all cost zero dependencies.

See [docs/architecture.md](architecture.md) for the runtime data flow, the threads,
the event stream and the tuning constants with the measurements behind them.

## Development

```bash
uv run python -m unittest discover -s tests
```

About 3,100 tests, ~90 s, no microphone or model required — the fakes are injectable precisely so
the routing logic, where the subtle bugs live, can be tested without either.

On macOS or Linux, isolate a suspected runaway in a named group with
`uv run python scripts/test_guard.py --mib 1024 --seconds 120 test_transforms test_ui_compact`.
Verbose output identifies the active test. The watchdog samples the Python worker's
resident memory every 100 ms, so a fast allocation can overshoot the threshold.
It stops the process group with exit status 124 on either limit. Memory in child
processes is excluded, and children that create separate process groups can outlive it.

**The interpreter is pinned.** `.python-version` holds `3.12`, which is what CI installs and
what the README promises `uv` will fetch, so `uv sync` builds the same venv here as it does
there instead of whichever Python the machine happened to offer. It is a floor for
*development* and not a ceiling for users: `requires-python` stays `>=3.12`, and the suite is
green on 3.12.13 and 3.14.7 both. Pinned so that when two interpreters disagree, the
disagreement is a finding rather than a surprise — it was one on 2026-08-15, when a 3.14 venv
ran seven tests red over a change to what `ntpath.isabs` calls absolute (decisions.md).

The end-to-end harness is the one that catches what unit tests cannot:

```bash
uv run python scripts/selfdrive.py
```

A Windows SAPI voice speaks each utterance to a WAV; the WAV is fed to a real `Session` as
microphone blocks, through the real gate, Parakeet, the real router and
the real apply. 64 checks covering dictation, five correction shapes, undo, rescue, send,
converse against the live CLI, a spoken follow-up, the asking-state UI, calibration, the
learning loop, window placement and the chips. It found two real defects on its first
outings, both of which every layer-specific harness had missed.

There is one thing it cannot see, and it is the one that mattered most. It clicks chips
with `event_generate`, which hands Tk an event without Windows ever being involved — so
its clicks cannot move the focus, and for the whole life of the project it stayed green
while a *real* click on Send pasted into nothing at all. That needs a real mouse:

```bash
uv run python scripts/send_check.py --live
```

It opens an ordinary window and a console, clicks Send where the chip is actually drawn,
and reads back what arrived in each. Before the fix: 6 of 12 checks, nothing delivered
anywhere, and Send reporting success. After: 18 of 18.

### The scripts

| Script | What it answers |
|---|---|
| `devices.py` | which input devices exist, by index |
| `mic_check.py` | does the real capture path deliver blocks |
| `listen.py` | headless partials-while-speaking, held draft on stop |
| `live_check.py` | a person, a real microphone, this loop — the guided session |
| `selfdrive.py` | does the whole app work, driven by synthesised speech |
| `soak.py` | does a long session drift in memory or latency (R8) |
| `accent_bench.py` | per-accent WER and false-reject rate (P1/P2) |
| `accent_report.py` | print those numbers from the results files, so a published table is regenerated rather than retyped |
| `cold_start.py` | time to first word in a fresh interpreter, split by stage; run it after a reboot, since a warm page cache understates it |
| `asr_bench.py` | decode latency, and the R4 partial-latency gate |
| `command_bench.py` | does the hardened grammar catch more commands without eating dictation (P3) |
| `parakeet_bench.py` | measure Parakeet recognition |
| `windows_replay.py` | exercise the packaged Windows application with recorded inputs |
| `polish_check.py` | does the polish verb keep the facts, and does it fit the budget (P5) |
| `refine_check.py` | end-to-end check of the CLI refine path |
| `inject_check.py` | clipboard and paste-target classification, without side effects |
| `send_check.py` | do the words a pressed Send hands over actually arrive — `--live` opens a window and a console and clicks the chip with the real mouse |
| `fetch_accent_data.py` | pull per-accent evaluation slices into `.bench/` |
| `ingest_recordings.py` | turn a volunteer's phone recording into scored clips (P3) |
| `voices.py` | which voices this machine has, and what each one sounds like — `--speak` says a line in each, `--wav` writes them |
| `tk_probe.py` | the window attributes the pill depends on |
| `ui_probe.py` | render the pill and bubble against a fake session that walks every state — `--hold STATE` pins one, `--bare` drops the draft, `--sent` presses Send so the card it leaves behind can be looked at |
| `build_mac_app.py` | build, sign with Flow's own certificate (`~/.flow/signing`) and install Flow.app on a Mac; rebuilds only when the launcher changed |
| `mac_capture.py` | the visual checks (`compact_shots`, `shots`, `surface_probe`, Home pages) on macOS |

A clean `uv sync --frozen` includes `onnx-asr[cpu]` and PyAV. Start
`uv run flow --home` online to prepare English only. Windows CUDA users
can add `--extra cuda` to `uv run`. Optional extras include `edge` for
Microsoft Natural replies, `voice` for Piper and `live` for WebRTC.
Use Settings → Speech to select Multilingual. Record the build,
backend and platform with each result. See [qualification](english-qualification.md)
and [historical experiments](history/recognition.md).

### Building a distributable

```bash
uv build
```

Hatchling writes a wheel and source archive under `dist/`. Check
the wheel in a fresh environment using the version in `pyproject.toml`.

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv dist/flow-0.8.4-py3-none-any.whl
uv run --no-sync flow --help
```

`scripts/` and `tests/` are deliberately outside the wheel. They are development tools that
want the repo — the benchmarks read `.bench/`, and the self-drive harness shells out.

For Windows Setup and the portable bundle see [installation](guide.md#windows-setup).

## Why `.bench/` is in the repository

It was git-ignored for most of this project's life, on the reasoning that `scripts/`
reproduces it. That is true of the audio and false of everything else:

- **A result is a measurement taken at a moment.** Re-running `accent_bench.py` produces
  a new number, not the old one. The `-shipped` / `-proposed` pairs under
  `.bench/accent/` are the A/B comparisons the tuning decisions were made on, and this
  project decides almost nothing without a before and an after.
- **A recording is a person.** The clips under `.bench/recorded/` came from volunteers
  reading the sheet in [docs/recording-kit.md](recording-kit.md). They are the only
  material that answers P1 and P3 at all, they are not on the internet, and losing that
  directory loses them.
- **The generated fixtures are cheap to store and slow to remake** — a cold self-drive
  run spends minutes synthesising WAVs one at a time through PowerShell.

**The accent corpora are excluded** (`.bench/accent/edacc/`, `edacc-short/`, `aesrc/` —
about 98 MB). They are re-downloadable with `scripts/fetch_accent_data.py`, so storing
them buys only repository size; and the AESRC slice comes from a community re-upload
that declares no licence, which `fetch_accent_data.py` flags as local internal eval only
— not a claim that survives being committed anywhere. Their **manifests are kept**, so a
fresh fetch can be checked against the rows an old result was computed from.

[`.bench/README.md`](../.bench/README.md) is the full inventory: what is tracked, what is
not, and which harness remakes each thing that is missing.
