"""Session-only transcription for DeskDive's 16 kHz WAV speech adapter."""
import hmac
import io
import json
import secrets
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np


def _samples(body):
    # DeskDive 0.3 sends the WAV as the final multipart field, up to 30 s.
    boundary, _, fields = body.partition(b"\r\n")
    if not boundary.startswith(b"--") or len(boundary) > 128:
        raise ValueError
    header, _, data = fields.partition(b'Content-Type: audio/wav\r\n\r\n')
    trailer = b"\r\n" + boundary + b"--\r\n"
    if b'name="file"' not in header or not data.endswith(trailer):
        raise ValueError
    data = data[:-len(trailer)]
    with wave.open(io.BytesIO(data), "rb") as wav:
        count = wav.getnframes()
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
            raise ValueError
        samples = np.frombuffer(wav.readframes(count), dtype="<i2")
        if not 0 < count <= 480000 or len(samples) != count:
            raise ValueError
        return samples.astype(np.float32) / 32768


class _Speech(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass  # The request path contains the session token.

    def do_POST(self):
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_port
        if (host not in (f"127.0.0.1:{port}", f"localhost:{port}")
                or not hmac.compare_digest(self.path, self.server.route) or self.headers.get("Origin")):
            self.send_error(403)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1_000_000:
                raise ValueError
            samples = _samples(self.rfile.read(size))
        except (ValueError, EOFError, wave.Error):
            self.send_error(400)
            return
        try:
            text = self.server.transcribe(samples)
        except Exception:
            # DeskDive 0.3 stops consuming microphone events on HTTP errors.
            # An empty final transcript discards this clip without executing it.
            text = ""
            self.server.notice("DeskDive · Transcription failed. Please repeat your request.")
        data = json.dumps({"text": text}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class FlowVoice(ThreadingHTTPServer):
    """Expose a CPU-only recognizer to native DeskDive."""
    daemon_threads = True
    def __init__(self, session):
        self.session = session
        self.notice = lambda message: None
        token = secrets.token_hex(24)
        self.route = f"/{token}/v1/audio/transcriptions"
        super().__init__(("127.0.0.1", 0), _Speech)
        self.endpoint = f"{self.server_port}/{token}"
        threading.Thread(target=self.serve_forever, args=(0.05,),
                         daemon=True, name="deskdive-voice").start()

    def transcribe(self, samples):
        return self.session.worker.desktop_text(samples)

    def close(self):
        self.shutdown()
        self.server_close()
