"""Check synthetic speech against local Parakeet and Ollama on macOS.

Run with `python -m scripts.check_desktop_voice`. Requires an installed Metal
Parakeet v2 and an Ollama server with qwen3-vl:2b. Uses no microphone or desktop.
"""

import base64
from contextlib import closing, ExitStack
import http.client
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4
import wave

from flow import screen
from flow.parakeet import VARIANTS, _Helper, variant_dir, verify_runtime


MODEL = "qwen3-vl:2b"
TURNS = (("What color is the square?", "square", "blue"),
         ("What color is the circle?", "circle", "red"),
         ("What color is the background?", "background", "white"),
         ("What was the first color you answered?", "first", "blue"))


def speech_clip(text, directory):
    aiff = directory / "speech.aiff"
    wav = directory / "speech.wav"
    subprocess.run(["say", "-o", aiff, text], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", aiff, wav],
                   check=True)
    data = io.BytesIO()
    with wave.open(str(wav), "rb") as source, wave.open(data, "wb") as clip:
        clip.setparams(source.getparams())
        clip.writeframes(source.readframes(source.getnframes()) + b"\x00\x00" * 6400)
    return data.getvalue()


def transcribe(port, wav):
    # DeskDive's whisper-1 adapter sends the model first and the WAV last.
    boundary = uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\nwhisper-1\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
            'Content-Type: audio/wav\r\n\r\n').encode() + wav + f'\r\n--{boundary}--\r\n'.encode()
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=35)) as conn:
        conn.request("POST", "/v1/audio/transcriptions", body,
                     {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        response = conn.getresponse()
        if response.status != 200:
            raise SystemExit(f"Transcription returned HTTP {response.status}")
        return json.load(response)["text"].strip()


def picture(directory):
    rows = bytearray()
    for y in range(320):
        for x in range(512):
            if 64 <= x <= 208 and 88 <= y <= 232:
                rows.extend(b"\x00\x00\xff")
            elif (x - 376) ** 2 + (y - 160) ** 2 <= 72 ** 2:
                rows.extend(b"\xff\x00\x00")
            else:
                rows.extend(b"\xff\xff\xff")
    png, jpeg = directory / "picture.png", directory / "picture.jpeg"
    png.write_bytes(screen.png(bytes(rows), 512, 320))
    subprocess.run(["sips", "-s", "format", "jpeg", png, "--out", jpeg],
                   check=True, stdout=subprocess.DEVNULL)
    return base64.b64encode(jpeg.read_bytes()).decode("ascii")


def ollama(path, payload):
    with closing(http.client.HTTPConnection("127.0.0.1", 11434, timeout=90)) as conn:
        conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise SystemExit(f"Ollama returned HTTP {response.status} for {path}")
        for record in response:
            yield json.loads(record)


def answer(history):
    text = []
    thinking = []
    for record in ollama("/api/chat", {"model": MODEL, "stream": True, "messages": history}):
        message = record.get("message", {})
        text.append(message.get("content", ""))
        thinking.append(message.get("thinking", ""))
        if record.get("done") is True and record.get("done_reason") != "length":
            reply = {"role": "assistant", "content": "".join(text)}
            if any(thinking):
                reply["thinking"] = "".join(thinking)
            return reply
    raise SystemExit("Ollama returned an incomplete chat response")


def main():
    model, = ollama("/api/show", {"model": MODEL})
    if model.get("remote_host") or model.get("remote_model") or "vision" not in model.get("capabilities", []):
        raise SystemExit(f"Expected an installed local vision model for {MODEL}")

    history = []
    with ExitStack() as stack:
        directory = Path(stack.enter_context(TemporaryDirectory(prefix="flow-check-voice-")))
        image = picture(directory)
        # A separate helper keeps the active app's recognizer and its state untouched.
        exe = Path(shutil.copy2(verify_runtime("metal"), directory))
        variant = "v2-gpu"
        helper = _Helper(exe, variant_dir(variant) / VARIANTS[variant].files[0].name)
        stack.callback(helper.stop)
        helper.start()
        for prompt, keyword, expected in TURNS:
            wav = speech_clip(f"{prompt} Answer with one word.", directory)
            started = monotonic()
            transcript = transcribe(helper.port, wav)
            if not re.search(rf"\b{keyword}\b", transcript, re.IGNORECASE):
                raise SystemExit(f"Voice turn missed {keyword!r}: {transcript!r}")
            print(f"Parakeet ({monotonic() - started:.2f}s) {transcript}", flush=True)
            history.append({"role": "user", "content": transcript})
            if keyword != "first":
                history[-1]["images"] = [image]
            started = monotonic()
            reply = answer(history)
            history[-1].pop("images", None)
            history.append(reply)
            text = reply["content"].strip()
            if text.casefold().rstrip(".!?") != expected:
                raise SystemExit(f"Vision turn missed {expected!r}: {text!r}")
            print(f"Ollama ({monotonic() - started:.2f}s) {text}", flush=True)


if __name__ == "__main__":
    main()
