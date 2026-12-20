"""Offline Qwen speech helper in the optional MLX environment."""
import json
from pathlib import Path
import sys


def render(voice, text, speaker):
    import numpy as np

    for part in voice.generate(text=text, voice=speaker, lang_code="english", stream=True,
                               streaming_interval=0.32, max_tokens=min(1000, len(text) * 2 + 24),
                               verbose=False):
        audio = np.asarray(part.audio, dtype=np.float32)
        if audio.size:
            yield part.sample_rate, (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()


def main():
    status, sys.stdout = sys.stdout, sys.stderr
    import sounddevice as sd
    from mlx_audio.tts.utils import load_model

    voice = load_model(str(Path.cwd()))
    for line in sys.stdin:
        patches = render(voice, json.loads(line), sys.argv[1])
        first_chunk = next(patches, None)
        if first_chunk is None:
            print("done", file=status, flush=True)
            continue
        rate, first = first_chunk
        with sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16") as out:
            print("playing", file=status, flush=True)
            out.write(first)
            for _, patch in patches:
                out.write(patch)
        print("done", file=status, flush=True)


if __name__ == "__main__":
    main()
