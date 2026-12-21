"""One private DeskDive stdio session per display share or control session.

Use on a worker event loop. Only the UI selects the Display, grants control and
calls resume. Keep the client in an async with block. Stop may race any operation.
"""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import stat
import struct
import tempfile
from urllib.parse import urlsplit
import zlib

from . import fs_safe
from .desktop_versions import SUPPORTED

_PROTOCOL = "2025-06-18"
_LIMIT = 16 * 1024 * 1024
_TOOLS = {
    "desktop_observe": {"monitor_id": "string", "max_size": "array"},
    "desktop_act": {"action": "object", "update": "object", "envelope": "object"},
    "overlay_annotate": {"shapes": "array", "envelope": "object", "base_revision": "integer"},
    "session_status": {}, "session_stop": {}, "session_resume": {},
}


class DeskDiveError(Exception):
    """Safe for the caller. Never include raw protocol content in diagnostics."""


def _require(condition):
    if not condition:
        raise DeskDiveError("Invalid or incompatible DeskDive response.")


@dataclass(frozen=True)
class Binary:
    path: Path
    sha256: str

    @classmethod
    def approve(cls, path: Path) -> Binary:
        """Only after explicit selection. Persist both fields, never auto-approve updates."""
        if not path.is_absolute():
            raise DeskDiveError("Select an absolute executable path.")
        try:
            if fs_safe.is_link(path):
                raise DeskDiveError("DeskDive is unavailable.")
            real = fs_safe.verify_owned_executable(path)
            fd = os.open(real, fs_safe._nofollow_read_flags())
            fd_owned = False
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise DeskDiveError("Select an executable file.")
                with os.fdopen(fd, "rb") as f:
                    fd_owned = True
                    return cls(real, hashlib.file_digest(f, "sha256").hexdigest())
            finally:
                if not fd_owned:
                    fs_safe._close_quietly(fd)
        except OSError:
            raise DeskDiveError("DeskDive is unavailable.") from None

    async def check(self) -> str:
        async with DeskDive(self) as client:
            return client.version


@dataclass(frozen=True)
class Display:
    id: str
    x: int
    y: int
    width: int
    height: int


@lru_cache(maxsize=1)
def _recover_empty_homes(root: str):
    """After parent death the child sees EOF but TemporaryDirectory cannot run."""
    for path in Path(root).glob("flow-desktop-*-*"):
        match = re.fullmatch(r"flow-desktop-([1-9][0-9]{0,9})-[a-z0-9_]{8}", path.name)
        if not match:
            continue
        try:
            st = path.lstat()
            if st.st_uid != os.getuid() or stat.S_ISLNK(st.st_mode):
                continue
            try:
                os.kill(int(match[1]), 0)
            except ProcessLookupError:
                path.rmdir()  # Never recurse into a directory left by another session.
        except (OSError, OverflowError):
            continue


class DeskDive:
    def __init__(self, binary: Binary, display: Display | None = None, *, control=False):
        if type(control) is not bool:
            raise DeskDiveError("Explicit control consent required.")
        self._binary = binary
        self._display = display
        self._control = control
        self._shared = False
        self._current = None
        self._pending = {}
        self._seq = 0
        self._starting = asyncio.Lock()
        self._proc = self._reader = self._home = None
        self._closed = self._stopped = False
        self._busy = asyncio.Lock()
        self._closing = asyncio.Lock()

    async def __aenter__(self):
        async with self._starting:
            return await self._open()

    async def _open(self):
        if self._closed or self._proc or os.name != "posix":
            raise DeskDiveError("DeskDive session unavailable.")
        if await asyncio.to_thread(Binary.approve, self._binary.path) != self._binary:
            raise DeskDiveError("DeskDive changed. Review the executable again.")
        try:
            await asyncio.to_thread(
                fs_safe.verify_owned_executable,
                self._binary.path,
                expected_sha256=self._binary.sha256,
            )
        except OSError:
            raise DeskDiveError("DeskDive changed. Review the executable again.") from None
        await asyncio.to_thread(_recover_empty_homes, tempfile.gettempdir())
        if self._closed or self._stopped:
            raise DeskDiveError("DeskDive startup cancelled.")
        self._home = tempfile.TemporaryDirectory(prefix=f"flow-desktop-{os.getpid()}-")
        root = self._home.name
        try:
            self._proc = await asyncio.create_subprocess_exec(
                str(self._binary.path), "mcp", cwd=root, start_new_session=True,
                env={"HOME": root, "TMPDIR": root, "PATH": "/usr/bin:/bin"},
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, limit=_LIMIT)
            self._reader = asyncio.create_task(self._read())
            if self._closed or self._stopped:
                self._kill()
                await self._proc.wait()
                await self._reader
                raise DeskDiveError("DeskDive startup cancelled.")
            async with asyncio.timeout(5):
                info = await self._rpc("initialize", dict(protocolVersion=_PROTOCOL,
                                       capabilities={}, clientInfo=dict(name="Flow", version="1")))
                _require(info["protocolVersion"] == _PROTOCOL and
                         info["serverInfo"]["name"] == "deskdive" and
                         info["serverInfo"]["version"] in SUPPORTED and
                         "tools" in info["capabilities"])
                self._proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
                tools = (await self._rpc("tools/list", {}))["tools"]
                _require(len(tools) == len(_TOOLS))
                self.version = info["serverInfo"]["version"]
                contract = {}
                for tool in tools:
                    schema = tool["inputSchema"]
                    _require(schema["type"] == "object" and isinstance(schema["properties"], dict))
                    contract[tool["name"]] = {key: prop["type"] for key, prop in schema["properties"].items()}
                expected = _TOOLS
                if SUPPORTED[self.version].incremental_observations:
                    expected = {**_TOOLS, "desktop_observe": {
                        **_TOOLS["desktop_observe"], "roi": "object", "since_observation_id": "integer"}}
                _require(contract == expected)
                inputs = {t["name"]: t["inputSchema"]["properties"] for t in tools}
                self.action_schema = inputs["desktop_act"]["action"]
                self.shapes_schema = inputs["overlay_annotate"]["shapes"]
                state = await self._tool("session_status")
                self._session = state["session_id"]
                _require(state["state"] == "ready" and isinstance(self._session, str) and self._session)
            return self
        except BaseException as exc:
            await self.close()
            if isinstance(exc, (OSError, KeyError, TypeError, ValueError)):
                raise DeskDiveError("DeskDive could not start.") from None
            raise

    async def __aexit__(self, *_):
        await self.close()

    async def _read(self):
        try:
            while line := await self._proc.stdout.readline():
                _require(len(line) <= _LIMIT and line.endswith(b"\n"))
                msg = json.loads(line)
                _require(isinstance(msg, dict) and msg.get("jsonrpc") == "2.0")
                if "method" in msg and "id" not in msg:
                    _require(isinstance(msg["method"], str))
                    continue
                _require(type(msg["id"]) is int)
                future = self._pending[msg["id"]]
                _require(not future.done())
                future.set_result(msg)
        except (OSError, ValueError, KeyError, TypeError, RecursionError, DeskDiveError):
            pass
        finally:
            self._stopped = True
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(DeskDiveError("DeskDive connection lost."))
            if not self._closed:
                self._kill()
                # A frame over the stream limit pauses the pipe transport.
                # Drain after killing so Process.wait can observe pipe closure.
                while await self._proc.stdout.read(65536):
                    pass

    def _kill(self):
        try:
            os.killpg(self._proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    async def _rpc(self, method, params, timeout=2):
        if self._closed or not self._proc or (self._stopped and params.get("name") != "session_stop"):
            raise DeskDiveError("DeskDive is stopped.")
        self._seq += 1
        key = self._seq
        try:
            data = json.dumps(dict(jsonrpc="2.0", id=key, method=method, params=params),
                              allow_nan=False).encode() + b"\n"
        except (TypeError, ValueError, RecursionError):
            raise DeskDiveError("Invalid DeskDive request.") from None
        if len(data) > 65536:
            raise DeskDiveError("DeskDive request too large.")
        future = self._pending[key] = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(timeout):
                self._proc.stdin.write(data)
                await self._proc.stdin.drain()
                reply = await future
        except (OSError, asyncio.CancelledError) as exc:
            await self.close()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise DeskDiveError("DeskDive did not respond. Check the desktop before retrying.") from None
        finally:
            self._pending.pop(key, None)
        if self._stopped and params.get("name") != "session_stop":
            raise DeskDiveError("DeskDive stopped.")
        if "error" in reply or not isinstance(reply.get("result"), dict):
            raise DeskDiveError("DeskDive rejected the request. Check session status.")
        return reply["result"]

    async def _tool(self, name, timeout=2, **args):
        reply = await self._rpc("tools/call", dict(name=name, arguments=args), timeout)
        if reply.get("isError", False) is not False:
            raise DeskDiveError("DeskDive could not verify the operation. Check before retrying.")
        if name == "desktop_observe":
            return reply
        data = reply.get("structuredContent")
        _require(isinstance(data, dict))
        return data

    async def close(self):
        async with self._closing:
            if self._closed:
                return
            self._closed = self._stopped = True
            self._current = None
            if self._proc:
                if self._pending:
                    self._kill()
                self._proc.stdin.close()
                try:
                    await asyncio.wait_for(self._proc.wait(), 0.6)
                except TimeoutError:
                    self._kill()
                    await self._proc.wait()
                await self._reader
            if self._home:
                self._home.cleanup()

    async def status(self) -> str:
        async with self._busy:
            return (await self._status())["state"]

    async def _status(self):
        data = await self._tool("session_status")
        _require(data.get("session_id") == self._session and data.get("state") in
                 ("ready", "running", "reviewing", "paused", "terminated", "editing"))
        _require(type(data.get("scene_revision")) is int)
        return data

    async def observe(self) -> Observation:
        async with self._busy:
            d = self._display
            if not d or not isinstance(d.id, str) or not d.id.strip() or min(d.width, d.height) <= 0:
                raise DeskDiveError("Select a display.")
            if self._shared and not self._control:
                raise DeskDiveError("Share once already used.")
            self._shared = True
            self._current = None
            result = await self._tool("desktop_observe", 10, monitor_id=d.id, max_size=[1600, 1600])
            image, envelope = await asyncio.to_thread(_decode, result, d, self._session, self.version)
            if self._stopped:
                raise DeskDiveError("DeskDive stopped.")
            self._current = image
            self._envelope = envelope
            return image

    def _consume(self, image):
        if image is None or self._current is not image:
            raise DeskDiveError("A fresh observation is required.")
        self._current = None
        return self._envelope

    async def annotate(self, image: Observation, shapes: list[dict]):
        async with self._busy:
            _require(isinstance(shapes, list) and 1 <= len(shapes) <= 64)
            for shape in shapes:
                _validate_action(shape, drawing=True)
            result = await self._tool("overlay_annotate", envelope=self._consume(image), shapes=shapes)
            _require(result.get("status") == "executed")

    async def clear(self):
        async with self._busy:
            self._current = None
            state = await self._status()
            result = await self._tool("overlay_annotate", base_revision=state["scene_revision"], shapes=[])
            _require(result.get("status") == "executed")

    async def act(self, image: Observation, action: dict) -> ActionResult:
        """One DeskDive action. Never retry on timeout or an uncertain verdict."""
        _validate_action(action)
        return await self._submit(image, action=action)

    async def semantic(self, image: Observation, intent: str, target: str,
                       expected_effect: str) -> ActionResult:
        _require(intent in ("open_url", "launch_app", "focus_window", "clipboard_paste"))
        _require(_plain(target) and _plain(expected_effect))
        if intent == "open_url":
            _require(len(target) <= 512)
            try:
                url = urlsplit(target)
                host = (url.hostname or "").rstrip(".").lower()
                _require(url.scheme == "https" and bool(host) and url.username is None
                         and not any(c.isspace() for c in target) and url.port != 0)
            except ValueError:
                raise DeskDiveError("Invalid desktop URL.") from None
            if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
                raise DeskDiveError("Local URLs are not allowed.")
            try:
                ip = ipaddress.ip_address(host.split("%", 1)[0])
            except ValueError:
                ip = None
            if ip is not None:
                mapped = getattr(ip, "ipv4_mapped", None)
                for addr in (ip, mapped) if mapped is not None else (ip,):
                    if (addr.is_loopback or addr.is_private or addr.is_link_local
                            or addr.is_unspecified or addr.is_multicast or addr.is_reserved):
                        raise DeskDiveError("Private or loopback URLs are not allowed.")
        elif intent in ("launch_app", "focus_window"):
            _require(not target.lstrip().startswith("-") and len(target) <= 512)
        update = dict(semantic_action=dict(intent=intent, target=target, expected_effect=expected_effect))
        return await self._submit(image, update=update)

    async def _submit(self, image, **payload):
        async with self._busy:
            if not self._control:
                raise DeskDiveError("Start a control session first.")
            # A physical takeover can start between the monitor poll and dispatch.
            envelope = self._consume(image)
            if (await self._status())["state"] not in ("ready", "running") or self._stopped:
                raise DeskDiveError("Desktop input is suspended.")
            data = await self._tool("desktop_act", 30, envelope=envelope, **payload)
            status = data.get("status")
            _require(status in ("executed", "verified", "reviewing"))
            verdict = data.get("verdict")
            if isinstance(verdict, dict) and len(verdict) == 1:
                verdict = next(iter(verdict))
            if status == "verified":
                _require(isinstance(verdict, str) and verdict.isidentifier() and len(verdict) <= 64)
            return ActionResult(status, verdict if status == "verified" else None)

    async def resume(self):
        """UI only. Never attempt to dismiss a local confirmation."""
        async with self._busy:
            if not self._control or (await self._status())["state"] != "paused":
                raise DeskDiveError("Only a paused control session can resume.")
            self._current = None
            data = await self._tool("session_resume")
            _require(data.get("state") in ("ready", "running"))

    async def stop(self):
        """Bypass the operation lock so an in-flight action can be interrupted."""
        if self._stopped:
            return
        self._stopped = True
        self._current = None
        try:
            data = await self._tool("session_stop", 1)
            _require(data.get("state") == "terminated")
        finally:
            await self.close()


def _point(value):
    _require(isinstance(value, dict) and set(value) == {"x", "y"})
    _require(all(type(v) in (float, int) and 0 <= v <= 1 for v in value.values()))


def _plain(value):
    return (isinstance(value, str) and 0 < len(value) <= 8192 and value.strip()
            and all(ord(ch) >= 32 and ord(ch) != 127 for ch in value))


def _target(value):
    _require(isinstance(value, dict) and len(value) == 1)
    if "point" in value:
        _point(value["point"])
    else:
        _require(_plain(value.get("query")))


def _validate_action(action, *, drawing=False):
    """Validate coordinates and action shape before consuming the observation."""
    _require(isinstance(action, dict) and len(action) == 1)
    kind, body = next(iter(action.items()))
    _require(drawing == (kind in ("circle", "arrow", "box", "label")))
    if kind == "text":
        _require(_plain(body) or (isinstance(body, str) and 0 < len(body) <= 8192 and not body.strip(" ")))
        return
    fields = {"circle": {"center", "radius_px"}, "arrow": {"from", "to"},
              "box": {"bounds"}, "label": {"at", "text"}, "move": {"target"},
              "click": {"target", "button", "count"}, "scroll": {"target", "delta"},
              "inspect": {"target"}, "drag": {"from", "to"}, "key": {"chord"},
              "wait": {"secs", "nanos"}}
    _require(isinstance(body, dict) and (set(body) == fields.get(kind) or (kind == "inspect" and not body)))
    if kind == "circle":
        _point(body.get("center"))
        radius = body.get("radius_px")
        _require(type(radius) in (int, float) and 0 < radius <= 4096)
    elif kind == "arrow":
        _point(body.get("from"))
        _point(body.get("to"))
    elif kind == "box":
        rect = body.get("bounds")
        _require(isinstance(rect, dict) and set(rect) == {"x", "y", "width", "height"})
        _require(all(type(v) is int and abs(v) <= 65536 for v in rect.values()) and min(rect["width"], rect["height"]) > 0)
    elif kind == "label":
        _point(body.get("at"))
        _require(_plain(body.get("text")) and len(body["text"]) <= 200)
    elif drawing:
        raise DeskDiveError("Expected an annotation.")
    elif kind in ("click", "move", "scroll", "inspect"):
        if kind != "inspect" or "target" in body:
            _target(body.get("target"))
        if kind == "click":
            _require(body.get("button") in ("left", "right", "middle") and
                     type(body.get("count")) is int and 1 <= body["count"] <= 3)
        if kind == "scroll":
            _require(type(body.get("delta")) is int and abs(body["delta"]) <= 1200)
    elif kind == "drag":
        _target(body.get("from"))
        _target(body.get("to"))
    elif kind == "key":
        chord = body.get("chord")
        _require(isinstance(chord, list) and 1 <= len(chord) <= 8 and all(_plain(k) and len(k) <= 32 for k in chord))
    elif kind == "wait":
        _require(type(body.get("secs")) is int and type(body.get("nanos")) is int and
                 0 <= body["secs"] < 30 and 0 <= body["nanos"] < 1_000_000_000)
    else:
        raise DeskDiveError("Unknown DeskDive action.")


@dataclass(frozen=True)
class ActionResult:
    status: str
    verdict: str | None


@dataclass(frozen=True, eq=False)
class Observation:
    width: int
    height: int
    data: bytes = field(repr=False)
    mime: str = "image/png"
    _png: bytes | None = field(default=None, repr=False, compare=False)

    @property
    def png(self) -> bytes:
        if self.mime == "image/png":
            return self.data
        cached = self._png
        if cached is None:
            from .desktop_mac import jpeg_png
            cached = jpeg_png(self.data, self.width, self.height)
            object.__setattr__(self, "_png", cached)
        return cached


def _decode(result, display, session, version="0.3.0"):
    try:
        text, image = result["content"]
        _require(text["type"] == "text" and image["type"] == "image")
        meta = json.loads(text["text"])
        bounds = dict(x=display.x, y=display.y, width=display.width, height=display.height)
        _require(meta["bounds"] == bounds and
                 [m["bounds"] for m in meta["monitors"] if m["id"] == display.id] == [bounds])
        w, h = meta["width"], meta["height"]
        _require(type(w) is type(h) is int and 0 < w <= 1600 and 0 < h <= 1600)
        _require(abs(w * display.height - h * display.width) <= max(display.width, display.height))
        env = meta["envelope"]
        _require(env["session_id"] == session and env["observation_id"] == meta["observation_id"])
        _require(isinstance(env["command_id"], str) and env["command_id"])
        for key in ("generation_id", "seq", "scene_revision", "observation_id"):
            _require(type(env[key]) is int and env[key] >= 0)
        raw = base64.b64decode(image["data"], validate=True)
        mime = image["mimeType"]
        if version in SUPPORTED and SUPPORTED[version].incremental_observations and mime == "image/jpeg":
            _validate_jpeg(raw, w, h)
            return Observation(w, h, raw, mime="image/jpeg"), env
        _require(mime == "image/png")
        _validate_png(raw, w, h)
        return Observation(w, h, raw), env
    except (ValueError, TypeError, KeyError, RecursionError, zlib.error, struct.error):
        raise DeskDiveError("Invalid DeskDive image.") from None


def _validate_jpeg(jpeg, w, h):
    """Validate bounded JPEG markers and SOF dimensions without full transcoding."""
    _require(len(jpeg) <= _LIMIT and jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9"))
    pos = 2
    end = len(jpeg) - 2
    while pos < end:
        _require(jpeg[pos] == 0xFF)
        while pos < end and jpeg[pos] == 0xFF:
            pos += 1
        _require(pos < end)
        marker = jpeg[pos]
        pos += 1
        if marker in (0x00, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xD9:
            break
        _require(pos + 2 <= len(jpeg))
        seg_len, = struct.unpack_from(">H", jpeg, pos)
        _require(seg_len >= 2 and pos + seg_len <= len(jpeg))
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            _require(seg_len >= 7)
            _prec, jh, jw = struct.unpack_from(">BHH", jpeg, pos + 2)
            _require(jw == w and jh == h)
            return
        if marker == 0xDA:
            break
        pos += seg_len
    raise DeskDiveError("Incomplete JPEG.")


def _validate_png(png, w, h):
    """Only the bounded, non-interlaced RGBA8 output of the qualified encoder."""
    _require(png.startswith(b"\x89PNG\r\n\x1a\n"))
    pos = 8
    compressed = bytearray()
    while pos < len(png):
        size, tag = struct.unpack_from(">I4s", png, pos)
        end = pos + 8 + size
        checksum, = struct.unpack_from(">I", png, end)
        _require(checksum == zlib.crc32(png[pos + 4:end]))
        data = png[pos + 8:end]
        if pos == 8:
            _require(tag == b"IHDR" and data == struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
        elif tag == b"IDAT":
            compressed.extend(data)
        elif tag == b"IEND":
            _require(not data and end + 4 == len(png))
            expected = h * (4 * w + 1)
            decoder = zlib.decompressobj()
            raw = decoder.decompress(compressed, expected + 1)
            _require(len(raw) == expected and decoder.eof and not decoder.unused_data
                     and max(raw[::4*w+1]) <= 4)
            return
        else:
            raise DeskDiveError("Unexpected PNG chunk.")
        pos = end + 4
    raise DeskDiveError("Incomplete PNG.")
