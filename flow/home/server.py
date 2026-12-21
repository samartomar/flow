"""Flow Home's HTTP server: 127.0.0.1 only, one token per launch, and a fixed set of files.

A local port is reachable by every web page the user has open — a page on any site can
ask its browser to POST to `http://127.0.0.1:<port>/…`. So this server trusts nothing it
can be sent by accident, and three checks stand in front of every API call:

- **Host** must be this server's own `127.0.0.1:<port>` (or `localhost:<port>`). A DNS
  rebinding attack arrives with the attacker's host name here, which is what this stops.
- **Origin**, when a browser sends one, must be this server's own. A cross-site `fetch`
  always carries one.
- **The token**, a fresh random value per launch, must be in the `X-Flow-Token` header.
  Only the window Flow opened was given it (in the URL fragment, which never reaches a
  server). A custom header also forces a CORS preflight for any cross-site caller, and
  this server answers none — so the request is never sent.

POST bodies must be `application/json` for the same preflight reason, and are capped.
Nothing is served from a directory: `FILES` is the complete list of paths that return
anything but 404, so no spelling of a path can reach another file on the machine.
"""

from __future__ import annotations

from collections import deque
import hmac
import json
import secrets
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
FONTS = HERE.parent / "assets" / "fonts"

SURFACE_MODULES = ("editor note_format today history notes dictate refine transforms ask settings settings_listening settings_shortcuts "
                   "settings_speech_agent settings_mac_data start").split()

#: Every path that serves a file, and the file. Nothing else does.
FILES: dict[str, tuple[Path, str]] = {
    "/": (STATIC / "index.html", "text/html; charset=utf-8"),
    "/tokens.css": (STATIC / "tokens.css", "text/css; charset=utf-8"),
    "/app.css": (STATIC / "app.css", "text/css; charset=utf-8"),
    "/theme.js": (STATIC / "theme.js", "text/javascript; charset=utf-8"),
    "/runtime.js": (STATIC / "runtime.js", "text/javascript; charset=utf-8"),
    "/app.js": (STATIC / "app.js", "text/javascript; charset=utf-8"),
    **{
        f"/{name}.{suffix}": (STATIC / f"{name}.{suffix}", content_type)
        for name in SURFACE_MODULES
        for suffix, content_type in (("js", "text/javascript; charset=utf-8"),
                                     ("css", "text/css; charset=utf-8"))
        if (STATIC / f"{name}.{suffix}").is_file()
    },
    **{f"/fonts/{name}": (FONTS / name, "font/ttf") for name in (
        "IBMPlexSans-Regular.ttf", "IBMPlexSans-Medium.ttf", "IBMPlexSans-SemiBold.ttf",
        "IBMPlexMono-Regular.ttf", "IBMPlexMono-Medium.ttf",
    )},
    # Flow's icon: the .ico is the page's icon, which the Edge app window also takes for
    # its taskbar button; the .svg is the mark in the rail.
    "/flow.ico": (FONTS.parent / "flow.ico", "image/x-icon"),
    "/flow.svg": (FONTS.parent / "flow.svg", "image/svg+xml"),
}

#: The largest request body accepted. Every setting is a few hundred bytes.
MAX_BODY = 64 * 1024
# An editor save carries both the original and edited document. Allow for
# multi-byte text and JSON escaping without widening unrelated settings routes.
WRITING_BODY_LIMITS = {
    "/api/settings/transfer": 256 * 1024,  # JSON plus both sides of the review
    "/api/flow-window/editor": 2 * 1024 * 1024,
    "/api/transforms/preview": 640 * 1024,
    "/api/transforms/replace": 640 * 1024,
}

#: Sent on every response. The policy allows the page's own files and nothing else: no
#: inline script, no remote fonts, no framing by another site.
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cache-Control": "no-store",
}

#: Maximum concurrent HTTP worker threads to bound request flooding.
MAX_CONCURRENT_REQUESTS = 64

#: Lifetime of a single-use bootstrap code exchanged at `POST /api/auth`.
AUTH_CODE_TTL_SEC = 60.0
AUTH_MAX_FAILURES = 20
AUTH_WINDOW_SEC = 60.0
REQUEST_DEADLINE_SEC = 30.0

#: What a window from an earlier launch is told. Its token died with that process.
STALE = "this window belongs to a Flow that has quit - open Flow Home again from the pill"


class HomeServer(ThreadingHTTPServer):
    """The server. `handle(method, path, body) -> (status, payload)` answers the API."""

    daemon_threads = True

    def __init__(self, handle, token: str | None = None, port: int = 0, *, on_auth=None) -> None:
        self.handle_api = handle
        self.on_auth = on_auth
        self.token = token or secrets.token_urlsafe(32)
        # The native caption identifies this launch without displaying its API token.
        self._window_id = secrets.token_hex(8)
        #: Monotonic time of the last authenticated API call: a Home window polls every
        #: second or so, so a recent one means a window is open. See `connected`.
        self.last_seen = 0.0
        self._slots = threading.BoundedSemaphore(MAX_CONCURRENT_REQUESTS)
        self._auth_lock = threading.Lock()
        self._auth_codes: dict[str, float] = {}
        self._auth_failures: deque[float] = deque()
        super().__init__(("127.0.0.1", port), _Handler)
        self._thread: threading.Thread | None = None

    def issue_auth_code(self, ttl: float = AUTH_CODE_TTL_SEC) -> str:
        """Mint a single-use bootstrap code redeemable once at `POST /api/auth`."""
        now = time.monotonic()
        code = secrets.token_urlsafe(32)
        with self._auth_lock:
            expired = [k for k, exp in self._auth_codes.items() if exp <= now]
            for k in expired:
                del self._auth_codes[k]
            if len(self._auth_codes) >= 64:
                oldest = next(iter(self._auth_codes))
                del self._auth_codes[oldest]
            self._auth_codes[code] = now + ttl
        return code

    def consume_auth_code(self, code: str) -> bool:
        """Consume a single-use bootstrap code once if valid and unexpired."""
        if not isinstance(code, str) or not code:
            return False
        now = time.monotonic()
        encoded = code.encode("utf-8", "replace")
        with self._auth_lock:
            expired = [k for k, exp in self._auth_codes.items() if exp <= now]
            for k in expired:
                del self._auth_codes[k]
            matched = None
            for candidate in self._auth_codes:
                if hmac.compare_digest(encoded, candidate.encode("utf-8")):
                    matched = candidate
            if matched is None:
                return False
            del self._auth_codes[matched]
            return True

    def auth_rate_limited(self) -> bool:
        now = time.monotonic()
        cutoff = now - AUTH_WINDOW_SEC
        with self._auth_lock:
            while self._auth_failures and self._auth_failures[0] <= cutoff:
                self._auth_failures.popleft()
            return len(self._auth_failures) >= AUTH_MAX_FAILURES

    def record_auth_failure(self) -> None:
        now = time.monotonic()
        cutoff = now - AUTH_WINDOW_SEC
        with self._auth_lock:
            while self._auth_failures and self._auth_failures[0] <= cutoff:
                self._auth_failures.popleft()
            self._auth_failures.append(now)

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    @property
    def port(self) -> int:
        return self.server_address[1]

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def window_query(self) -> str:
        return f"window={self._window_id}"

    @property
    def window_title(self) -> str:
        return f"Flow Home ({self._window_id})"

    def start(self) -> None:
        self._thread = threading.Thread(target=self.serve_forever, daemon=True,
                                        name="flow-home")
        self._thread.start()

    def stop(self) -> None:
        try:
            self.shutdown()
        finally:
            self.server_close()

    def connected(self, within: float = 3.0) -> bool:
        """Whether a Home window has polled recently — that is, whether one is open."""
        return self.last_seen > 0 and time.monotonic() - self.last_seen < within


class _Handler(BaseHTTPRequestHandler):
    server: HomeServer
    protocol_version = "HTTP/1.1"
    server_version = "FlowHome"
    sys_version = ""
    timeout = 10

    def setup(self) -> None:
        super().setup()
        self._req_start = time.monotonic()
        try:
            self.connection.settimeout(self.timeout)
        except OSError:
            pass

    def parse_request(self) -> bool:
        self._req_start = time.monotonic()
        return super().parse_request()

    def log_message(self, *_args) -> None:
        # The console is Flow's own startup log; a line per poll would bury it.
        pass

    def do_GET(self) -> None:
        self._route("GET")

    def do_POST(self) -> None:
        self._route("POST")

    def do_HEAD(self) -> None:
        self._route("HEAD")

    def do_PUT(self) -> None:
        self._route("PUT")

    def do_DELETE(self) -> None:
        self._route("DELETE")

    def do_PATCH(self) -> None:
        self._route("PATCH")

    def do_OPTIONS(self) -> None:
        self._route("OPTIONS")

    # -- the checks ----------------------------------------------------------

    def _host_ok(self) -> bool:
        host = self.headers.get("Host", "")
        return host in (f"127.0.0.1:{self.server.port}", f"localhost:{self.server.port}")

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        return origin is None or origin in (
            self.server.origin, f"http://localhost:{self.server.port}")

    def _sec_fetch_site_ok(self) -> bool:
        site = self.headers.get("Sec-Fetch-Site")
        return site is None or site.strip().lower() in ("same-origin", "none")

    def _token_ok(self) -> bool:
        got = self.headers.get("X-Flow-Token", "")
        return hmac.compare_digest(got.encode("utf-8", "replace"),
                                   self.server.token.encode("utf-8"))

    # -- the answers ---------------------------------------------------------

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        # **A client is allowed to disconnect before it reads its reply**, and Flow Home's
        # client does exactly that whenever the tab closes, the page navigates, or a poll
        # is superseded by the next one. Windows reports that as WinError 10053,
        # `ConnectionAbortedError`, out of the `sendall` below — a whole traceback on the
        # console for an ordinary event, on a request that had already been answered
        # correctly. So the write is guarded, and the answer is dropped rather than
        # retried: there is nobody left to receive it.
        #
        # `ConnectionResetError` and `BrokenPipeError` are the same event on the other two
        # paths — a peer that resets, and a socket closed between `end_headers` and
        # `write` — and all three are here because Flow Home is a local server that real
        # browsers talk to, not a test fixture.
        try:
            self.send_response(status)
            for key, value in HEADERS.items():
                self.send_header(key, value)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if status >= 400:
                # A refusal may not have read the body it refused, and on a kept-alive
                # connection those unread bytes would be parsed as the next request.
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            # The socket is gone, so the keep-alive state is a lie and the next request
            # has nowhere to go. Said by setting the flag rather than by logging: this is
            # a browser closing a tab, not a fault, and `log_message` is silent for the
            # same reason a line per poll would bury the startup diagnostics.
            self.close_connection = True

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _body(self, limit: int = MAX_BODY) -> tuple[int, dict | None]:
        """Parse a JSON object body, checking framing, Content-Type, and length before reading."""
        if "Transfer-Encoding" in self.headers:
            return 501, None
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return 400, None
        cl_values = self.headers.get_all("Content-Length") or []
        if len(cl_values) > 1:
            return 400, None
        try:
            length = int(cl_values[0]) if cl_values else 0
        except ValueError:
            return 400, None
        if length < 0 or length > limit:
            return 400, None
        raw = b"{}"
        if length:
            deadline = getattr(self, "_req_start", time.monotonic()) + REQUEST_DEADLINE_SEC
            buf = bytearray()
            try:
                while len(buf) < length:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return 408, None
                    try:
                        self.connection.settimeout(min(self.timeout, left))
                    except OSError:
                        pass
                    chunk = self.rfile.read(min(65536, length - len(buf)))
                    if not chunk:
                        return 400, None
                    buf.extend(chunk)
            except TimeoutError:
                return 408, None
            except OSError:
                return 400, None
            finally:
                try:
                    self.connection.settimeout(self.timeout)
                except OSError:
                    pass
            raw = bytes(buf)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return 400, None
        return (200, body) if isinstance(body, dict) else (400, None)

    def _route(self, method: str) -> None:
        if time.monotonic() - getattr(self, "_req_start", time.monotonic()) > REQUEST_DEADLINE_SEC:
            self._json(408, {"error": "request timeout"})
            return
        if not self._host_ok():
            self._json(421, {"error": "wrong host"})
            return
        if "Transfer-Encoding" in self.headers:
            self._json(501, {"error": "transfer-encoding not supported"})
            return
        cl_values = self.headers.get_all("Content-Length") or []
        if len(cl_values) > 1:
            self._json(400, {"error": "invalid content-length"})
            return
        if method in ("GET", "HEAD") and cl_values:
            try:
                if int(cl_values[0]) != 0:
                    self._json(400, {"error": "unexpected request body"})
                    return
            except ValueError:
                self._json(400, {"error": "invalid content-length"})
                return
        url = urlsplit(self.path)
        path = url.path
        if path.startswith("/api/"):
            if not self._origin_ok() or not self._sec_fetch_site_ok():
                self._json(403, {"error": "not from Flow Home"})
                return
            if method not in ("GET", "POST"):
                self._json(405, {"error": "method not allowed"})
                return
            if path == "/api/auth" and method == "POST":
                if self.server.auth_rate_limited():
                    self._json(429, {"error": "too many failed attempts"})
                    return
                err_status, parsed = self._body(MAX_BODY)
                if parsed is None:
                    msg = ("request timeout" if err_status == 408
                           else "transfer-encoding not supported" if err_status == 501
                           else "expected a JSON object")
                    self._json(err_status, {"error": msg})
                    return
                if not self.server.consume_auth_code(parsed.get("code", "")):
                    self.server.record_auth_failure()
                    self._json(401, {"error": STALE})
                    return
                if self.server.on_auth is not None:
                    try:
                        self.server.on_auth()
                    except OSError:
                        pass
                self.server.last_seen = time.monotonic()
                self._json(200, {"token": self.server.token})
                return
            if not self._token_ok():
                self._json(401, {"error": STALE})
                return
            body: dict = {}
            if method == "POST":
                err_status, parsed = self._body(WRITING_BODY_LIMITS.get(path, MAX_BODY))
                if parsed is None:
                    msg = ("request timeout" if err_status == 408
                           else "transfer-encoding not supported" if err_status == 501
                           else "expected a JSON object")
                    self._json(err_status, {"error": msg})
                    return
                body = parsed
            self.server.last_seen = time.monotonic()
            try:
                status, payload = self.server.handle_api(method, path, body)
            except Exception:
                traceback.print_exc()
                self._json(500, {"error": "internal server error"})
                return
            self._json(status, payload)
            return
        if method not in ("GET", "HEAD"):
            self._json(405, {"error": "not here"})
            return
        entry = FILES.get(path)
        if entry is None:
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        file, ctype = entry
        try:
            data = file.read_bytes()
        except OSError:
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        if path == "/" and url.query == self.server.window_query:
            data = data.replace(b"<title>Flow</title>",
                                f"<title>{self.server.window_title}</title>".encode(), 1)
        self._send(200, data, ctype)
