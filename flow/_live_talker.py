"""Mac Live TTS subprocess. Runs only in the explicitly selected MLX environment."""
import json
from pathlib import Path
import sys


def render(voice, text, speaker="ryan"):
    from amphionlive_mlx.talker import TalkerFrameInput
    import numpy as np

    state = voice.new_session(speaker)
    # Remove leading silence. Stop at the model's end-of-speech signal.
    audible = False
    for i in range(1200):
        frame = voice.step_frame(state, TalkerFrameInput(
            frame_index=i, reply_id=1, reply_started=i == 0, reply_finished=i == 1, reply_text=text))
        for patch in frame.pcm_patches:
            if not audible:
                samples = np.frombuffer(patch, dtype="<i2")
                onset = np.flatnonzero(np.abs(samples) > 100)
                if not len(onset):
                    continue
                patch = patch[2 * max(0, int(onset[0]) - 960):]
                audible = True
            yield patch
        if frame.reply_done_reason:
            break


def main():
    # Libraries may print startup messages. Reserve stdout for the protocol.
    status, sys.stdout = sys.stdout, sys.stderr
    sys.path.insert(0, str(Path.cwd().parent / "amphion4/AmphionLive/mac"))
    import sounddevice as sd
    from amphionlive_mlx.talker import MlxAudioTalkerBackend

    speaker = sys.argv[1] if len(sys.argv) > 1 else "ryan"
    voice = MlxAudioTalkerBackend(str(Path("qwen").resolve()), default_voice=speaker)
    for line in sys.stdin:
        patches = render(voice, json.loads(line), speaker)
        first = next(patches)
        with sd.RawOutputStream(samplerate=48000, channels=1, dtype="int16") as out:
            print("playing", file=status, flush=True)
            out.write(first)
            for patch in patches:
                out.write(patch)
        print("done", file=status, flush=True)


if __name__ == "__main__":
    main()
