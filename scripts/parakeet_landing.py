"""Replay recorded audio at Flow's capture boundary and read a real Windows edit control.

The probe calls the same hold and release handlers as the chord. It bypasses the physical
keyboard and microphone, while the gate, final decoder, command router, pill and Windows
paste all run normally. Use decoder-only parakeet_bench.py for the full EdAcc comparison.
"""
from __future__ import annotations

import argparse
import ctypes
import json
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

from flow import inject, parakeet
from flow.audio import BLOCK
from flow.diag import Diag
from flow.session import Session
from flow.ui_compact import CompactPill
from scripts.accent_bench import BENCH, load_wav, wer_counts
from scripts.parakeet_bench import (
    OfficialServer,
    load_resampled,
    official_identity,
    parakeet_identity,
    sha256,
    silence_cases,
    start_custom_weights,
    verify_shipped_weights,
)
from scripts.selfdrive import ScriptedMic
from scripts.send_check import EDIT_TITLE, _kill_tree, _u, bring_to_front, edit_text, window_titled


class DecodeTrace(Diag):
    def __init__(self):
        super().__init__(None)
        self.final_ms = None

    def write(self, event, **fields):
        if event == "decode" and fields.get("route") == "final":
            self.final_ms = fields["ms"]


def replay(pill, mic, hwnd, audio, trace, quiet):
    if _u.GetForegroundWindow() != hwnd:
        raise RuntimeError("the edit control lost foreground")
    empty = ctypes.create_unicode_buffer("")
    _u.SendMessageW(hwnd, 0x000C, 0, ctypes.cast(empty, ctypes.c_void_p))  # WM_SETTEXT
    trace.final_ms = None
    pill._talk_start()
    padded = np.pad(audio, (2 * BLOCK, (-len(audio)) % BLOCK))
    mic._queue.extend(padded.reshape(-1, BLOCK))
    while not mic.empty:
        pill.session.tick()
    released = time.perf_counter()
    pill._talk_end(send=True)

    landed = ""
    elapsed = None
    deadline = released + (1.0 if quiet else 3.0)
    while time.perf_counter() < deadline:
        pill.update()
        landed = edit_text(hwnd)
        if landed:
            elapsed = round((time.perf_counter() - released) * 1000, 3)
            break
        time.sleep(0.005)
    return {"landed": landed, "release_to_landing_ms": elapsed, "final_decode_ms": trace.final_ms}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("variant", choices=parakeet.VARIANTS)
    parser.add_argument("--backend", choices=("cuda", "vulkan"))
    parser.add_argument("--models-dir", type=Path)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--weights-sha256", help="expected hash for comparison GGUF weights")
    parser.add_argument("--weights-revision", help="repo@revision for comparison GGUF weights")
    parser.add_argument("--official-server", type=Path)
    parser.add_argument("--official-weights", type=Path)
    parser.add_argument("--runtime-archive", type=Path)
    parser.add_argument("--non-english", type=Path, help="JSONL with wav paths and original-language ref")
    parser.add_argument("--limit", type=int, default=12, help="English clips to replay")
    parser.add_argument("--repeat", type=int, default=2, help="Repeat the same sequence")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.models_dir:
        parakeet.MODELS_DIR = args.models_dir
    identity = {}
    if args.official_server:
        if (args.variant != "gpu" or not args.official_weights or not args.runtime_archive
                or not args.backend):
            parser.error("an official GPU run requires its pinned weights and runtime archive")
        identity.update(official_identity(args.backend, args.runtime_archive,
                                          args.official_server, args.official_weights))

        def starter(backend, _model_dir):
            server = OfficialServer(args.official_server.resolve(), args.official_weights.resolve(),
                                    f"{backend}:0")
            try:
                server.start()
            except BaseException:
                server.stop()
                raise
            return server

        asr = parakeet.ParakeetGpuTranscriber(args.backend, starter=starter)
    elif parakeet.is_gpu(args.variant) and args.weights_sha256:
        file = parakeet.VARIANTS[args.variant].files[0].name
        if (not args.model_dir or not args.backend or not args.weights_revision
                or sha256(args.model_dir / file) != args.weights_sha256):
            parser.error("comparison weights require a directory, backend, revision and matching hash")
        identity.update({"weights-sha256": args.weights_sha256,
                         "weights-revision": args.weights_revision})
        asr = parakeet.ParakeetGpuTranscriber(
            args.backend, args.model_dir, variant=args.variant,
            starter=lambda backend, root: start_custom_weights(backend, root / file),
        )
    elif parakeet.is_gpu(args.variant):
        verify_shipped_weights(args.variant, args.model_dir)
        asr = parakeet.ParakeetGpuTranscriber(args.backend, args.model_dir, variant=args.variant)
    else:
        verify_shipped_weights(args.variant, args.model_dir)
        asr = parakeet.ParakeetTranscriber(args.variant, args.model_dir)
    manifest = BENCH / "manifest-edacc.jsonl"
    identity["english-manifest-sha256"] = sha256(manifest)
    rows = [json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines()]
    groups = sorted({row["group"] for row in rows})
    # Interleave accents so a short run still covers each group.
    rows = [row for batch in zip(*([r for r in rows if r["group"] == g] for g in groups),
                                 strict=True) for row in batch]
    cases = [(row["wav"], load_wav(BENCH / row["wav"]), row["ref"], "english")
             for row in rows[:args.limit]]
    quiet_cases = [(name, audio, "", "quiet") for name, (audio, empty)
                   in silence_cases().items() if empty]
    if len(quiet_cases) != 8:
        parser.error(f"expected eight quiet controls, found {len(quiet_cases)}")
    cases.extend(quiet_cases)
    if args.non_english:
        identity["non-english-manifest-sha256"] = sha256(args.non_english)
        for line in args.non_english.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            path = args.non_english.parent / row["wav"]
            cases.append((row["wav"], load_resampled(path), row["ref"], "non-english"))
    trace = DecodeTrace()
    mic = ScriptedMic()
    session = Session(asr=asr, mic=mic, profile=None, diag=trace)

    def send(text, target=None, submit=False, remove=""):
        if target != hwnd:
            return "probe target is no longer selected"
        accepted = inject.paste(text, hwnd=target, submit=submit, remove=remove)
        return "" if accepted else "Windows refused the paste"

    asr.load()
    identity = parakeet_identity(args.variant, args.variant, asr.device, identity)
    pill = CompactPill(session, on_send=send)
    target = subprocess.Popen([sys.executable, str(Path(__file__).with_name("send_check.py")),
                               "--target"], creationflags=subprocess.CREATE_NO_WINDOW)
    results = []
    try:
        hwnd = window_titled(EDIT_TITLE)
        if not hwnd or not bring_to_front(hwnd, pill):
            raise RuntimeError("could not focus a separate Windows edit control")
        until = time.perf_counter() + 0.25
        while time.perf_counter() < until:
            pill.update()
            time.sleep(0.01)
        for run in range(args.repeat):
            for name, audio, ref, category in cases:
                row = replay(pill, mic, hwnd, audio, trace, not ref)
                if category == "english":
                    row["errors"], row["words"] = wer_counts(ref, row["landed"])
                row.update(clip=name, repeat=run + 1, ref=ref, category=category)
                results.append(row)
                print(f"{name}: {row['release_to_landing_ms']} ms, "
                      f"final {row['final_decode_ms']} ms -> {row['landed']!r}", flush=True)
    finally:
        _kill_tree(target.pid)
        session.close()
        asr.unload()
        pill.destroy()
        payload = {"identity": identity, "clips": results}
        args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
