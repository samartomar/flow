"""Generate Flow's short capture tones with the Python standard library only."""

import math
import struct
import wave
from pathlib import Path

RATE = 16000
OUT = Path(__file__).resolve().parent.parent / "flow" / "assets"


def tone(path: Path, frequencies: tuple[int, ...]) -> None:
    frames = bytearray()
    for frequency in frequencies:
        count = int(RATE * 0.07)
        for index in range(count):
            envelope = min(1.0, index / 100, (count - index - 1) / 100)
            sample = int(0.16 * envelope * math.sin(2 * math.pi * frequency * index / RATE) * 32767)
            frames.extend(struct.pack("<h", sample))
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(RATE)
        output.writeframes(frames)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    tone(OUT / "start.wav", (660, 880))
    tone(OUT / "stop.wav", (880, 660))
