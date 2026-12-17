"""Record deterministic speech fixtures outside the frozen Windows package."""
import ctypes
import os
from pathlib import Path
import wave

import numpy as np

from scripts import selfdrive
from scripts.windows_prompts import SHORT, SPANISH, TECHNICAL

selfdrive.CACHE = Path(os.environ["RUNNER_TEMP"]) / "clips"


def write_clip(name, pcm):
    with wave.open(str(selfdrive.CACHE / f"{name}.wav"), "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(pcm.tobytes())


def spanish():
    import espeakng_loader as loader
    lib = loader.load_library()
    rate = lib.espeak_Initialize(2, 0, os.fsencode(Path(loader.get_data_path()).parent), 0)
    assert rate > 0 and lib.espeak_SetVoiceByName(b"es") == 0
    chunks = []

    @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)
    def collect(samples, count, events):
        if samples and count:
            chunks.append(ctypes.string_at(samples, count * 2))
        return 0

    lib.espeak_SetSynthCallback(collect)
    text = SPANISH.encode()
    assert lib.espeak_Synth(text, ctypes.c_size_t(len(text) + 1), 0, 1, 0, 1, None, None) == 0
    lib.espeak_Terminate()
    raw = np.frombuffer(b"".join(chunks), dtype="<i2")
    samples = np.arange(0, len(raw), rate / 16000)
    write_clip("spanish", np.interp(samples, np.arange(len(raw)), raw).astype("<i2"))
    print("Spanish voice eSpeak NG es", rate, "Hz", len(samples), "resampled samples")


if __name__ == "__main__":
    selfdrive.synth(SHORT, "short")
    selfdrive.synth(TECHNICAL, "technical")
    spanish()

    # The source control used hash seed 0 for selfdrive's room noise. Frozen
    # Python ignores PYTHONHASHSEED, so prepare once and reuse identical blocks.
    for name in ("short", "technical", "spanish"):
        path = selfdrive.CACHE / f"{name}.wav"
        np.save(path.with_suffix(".npy"), selfdrive.blocks(path, 120, 120))
