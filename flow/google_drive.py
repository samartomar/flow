"""Desktop authorization and immutable publications in Drive's private app data."""
import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import portable

SCOPE = "https://www.googleapis.com/auth/drive.appdata"
API = "https://www.googleapis.com/drive/v3/"


class SignInError(Exception):
    """Messages here can be shown directly in Settings."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _request(req, *, timeout=20):
    with build_opener(_NoRedirect).open(req, timeout=timeout) as response:
        raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Oversized Drive response")
        return portable.loads(raw.decode()) if raw else {}


def _authorize(client_id, browser, cancel):
    state = secrets.token_urlsafe()
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    result = []

    class Callback(BaseHTTPRequestHandler):
        timeout = 1

        def log_message(self, *args):
            pass  # The request line contains the authorization code.

        def do_GET(self):
            url = urlsplit(self.path)
            fields = parse_qs(url.query)
            states = fields.get("state", [])
            codes = fields.get("code", [])
            valid = url.path == "/" and len(states) == 1 and hmac.compare_digest(states[0], state)
            has_error = "error" in fields
            accept = valid and (has_error or len(codes) == 1)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(b"Return to Flow." if accept else b"Invalid request.")
            if accept:
                result.append(None if has_error else codes[0])

    class Listener(ThreadingHTTPServer):
        daemon_threads = True

        def __init__(self, server_address, RequestHandlerClass):
            self._slots = threading.BoundedSemaphore(8)
            super().__init__(server_address, RequestHandlerClass)

        def process_request(self, request, client_address):
            if not self._slots.acquire(blocking=False):
                self.shutdown_request(request)
                return
            try:
                super().process_request(request, client_address)
            except Exception:
                self._slots.release()
                raise

        def process_request_thread(self, request, client_address):
            try:
                super().process_request_thread(request, client_address)
            finally:
                self._slots.release()

        def handle_error(self, *args):
            pass

    with Listener(("127.0.0.1", 0), Callback) as server:
        redirect = f"http://127.0.0.1:{server.server_port}/"
        query = urlencode(dict(client_id=client_id, redirect_uri=redirect, scope=SCOPE,
                               response_type="code", access_type="offline", state=state,
                               prompt="consent select_account", code_challenge=challenge,
                               code_challenge_method="S256"))
        listener = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        listener.start()
        try:
            if not browser("https://accounts.google.com/o/oauth2/v2/auth?" + query):
                raise SignInError("Open your default browser and try again.")
            deadline = time.monotonic() + 180
            while not result and not cancel.wait(0.1):
                if time.monotonic() >= deadline:
                    raise SignInError("Sign-in timed out. Try again.")
        finally:
            server.shutdown()
            listener.join()
    if cancel.is_set() or not result[0]:
        raise SignInError("Sign-in cancelled. Your settings are unchanged.")
    return dict(code=result[0], redirect_uri=redirect, code_verifier=verifier)


class GoogleDrive:
    def __init__(self, client_id, secret, *, browser=webbrowser.open, request=_request):
        self.client_id = client_id
        self.secret = secret
        self.browser = browser
        self.request = request

    def _grant(self, **params):
        data = urlencode(dict(client_id=self.client_id, client_secret=self.secret, **params))
        try:
            tokens = self.request(Request("https://oauth2.googleapis.com/token", data.encode()))
        except HTTPError as exc:
            if exc.code in (400, 401):
                raise SignInError("Access expired. Reconnect to Google.") from None
            raise
        scope = (tokens.get("scope") if params.get("grant_type") == "authorization_code"
                 else tokens.get("scope", SCOPE))
        if not isinstance(scope, str) or scope.split() != [SCOPE]:
            raise SignInError("Drive app data access is required. Reconnect to Google.")
        drive = Drive(self.request, tokens["access_token"])
        user = drive.get("about", fields="user(permissionId,emailAddress,displayName,photoLink)")["user"]
        if not user.get("permissionId"):
            raise SignInError("Cannot verify this Google account. Reconnect.")
        return tokens, drive, user

    def connect(self, cancel):
        code = _authorize(self.client_id, self.browser, cancel)
        tokens, _, user = self._grant(grant_type="authorization_code", **code)
        if not tokens.get("refresh_token"):
            raise SignInError("Offline access is required. Reconnect to Google.")
        name = " ".join((user.get("displayName") or "").split())
        label = user.get("emailAddress") or name or user["permissionId"]
        return user["permissionId"], label, name, tokens["refresh_token"]

    def _refresh(self, identity, refresh):
        _, drive, user = self._grant(grant_type="refresh_token", refresh_token=refresh)
        if user["permissionId"] != identity:
            raise SignInError("Account changed. Disconnect and sign in again.")
        return drive, user

    def open(self, identity, refresh):
        drive, _ = self._refresh(identity, refresh)
        return drive

    def revoke(self, refresh_token):
        if not isinstance(refresh_token, str) or not refresh_token:
            return
        data = urlencode({"token": refresh_token}).encode("utf-8")
        req = Request(
            "https://oauth2.googleapis.com/revoke",
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            if self.request is _request:
                _request(req, timeout=3)
            else:
                self.request(req)
        except Exception:
            pass

    def photo(self, identity, refresh):
        _, user = self._refresh(identity, refresh)
        link = user.get("photoLink") or ""
        if not isinstance(link, str):
            return ""
        try:
            url = urlsplit(link)
            port = url.port
        except ValueError:
            return ""
        host = (url.hostname or "").lower()
        if (url.scheme != "https" or url.username or url.password
                or port is not None
                or not (host and not host.startswith(".") and host.endswith(".googleusercontent.com"))):
            return ""
        # The public thumbnail must never receive the Drive Authorization header.
        limit = 256 * 1024
        with build_opener(_NoRedirect).open(link, timeout=5) as response:
            mime = response.headers.get_content_type()
            if mime not in ("image/jpeg", "image/png", "image/webp"):
                return ""
            raw = response.read(limit + 1)
        if not raw or len(raw) > limit:
            return ""
        return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


# Bound pagination, retained JSON and per-key revision comparisons independently.
MAX_PAGES = 8
MAX_PUBLICATIONS = 16
MAX_SCAN_BYTES = 4 * 1024 * 1024


class Drive:
    def __init__(self, request, access):
        self.request = request
        self.headers = {"Authorization": "Bearer " + access}

    def get(self, path, **params):
        return self.request(Request(API + path + "?" + urlencode(params), headers=self.headers))

    def list(self):
        files = {}
        params = dict(spaces="appDataFolder", q="trashed=false and name='flow-settings.json'",
                      fields="nextPageToken,incompleteSearch,files(id)")
        remaining = MAX_SCAN_BYTES
        for _ in range(MAX_PAGES):
            page = self.get("files", **params)
            remaining -= len(json.dumps(page).encode())
            if page.get("incompleteSearch") or remaining < 0:
                raise OSError("Incomplete scan")
            for item in page["files"]:
                key = item["id"]
                if len(files) >= MAX_PUBLICATIONS or key in files:
                    raise OSError("Too many or repeated Drive copies")
                files[key] = self.get("files/" + quote(key, safe=""), alt="media")
                remaining -= len(json.dumps(files[key]).encode())
                if remaining < 0:
                    raise OSError("Drive scan is too large")
            if not page.get("nextPageToken"):
                return files
            params["pageToken"] = page["nextPageToken"]
        raise OSError("Too many Drive pages")

    def reserve(self):
        return self.get("files/generateIds", count=1, space="appDataFolder")["ids"][0]

    def create(self, key, document):
        boundary = secrets.token_hex(24)
        meta = dict(id=key, name="flow-settings.json", parents=["appDataFolder"])
        body = "".join(f"--{boundary}\r\nContent-Type: application/json\r\n\r\n"
                       f"{json.dumps(part, sort_keys=True)}\r\n" for part in (meta, document))
        headers = self.headers | {"Content-Type": "multipart/related; boundary=" + boundary}
        url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart"
        try:
            self.request(Request(url, (body + f"--{boundary}--\r\n").encode(), headers))
        except HTTPError as exc:
            if exc.code != 409:
                raise
        if self.get("files/" + quote(key, safe=""), alt="media") != document:
            raise ValueError("Unexpected Drive content")

    def remove(self, key):
        url = API + "files/" + quote(key, safe="")
        try:
            self.request(Request(url, headers=self.headers, method="DELETE"))
        except HTTPError as exc:
            if exc.code != 404:
                raise
