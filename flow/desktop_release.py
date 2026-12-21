"""Explicit DeskDive release checks and atomic Apple silicon installs."""
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import tarfile
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from . import fs_safe
from .deskdive import Binary, DeskDiveError
from .desktop_versions import DEFAULT, SUPPORTED

_STDLIB_URLOPEN = urlopen
_ALLOWED_REDIRECT_HOSTS = frozenset({
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
})


class _ReleaseRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or host not in _ALLOWED_REDIRECT_HOSTS:
            raise DeskDiveError("Blocked unexpected DeskDive redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, *, timeout):
    if urlopen is not _STDLIB_URLOPEN:
        return urlopen(url, timeout=timeout)
    request = Request(url, headers={"User-Agent": "flow"})
    opener = build_opener(_ReleaseRedirectHandler())
    return opener.open(request, timeout=timeout)

RELEASES = "https://github.com/lymvista/deskdive/releases"
FEED = "https://api.github.com/repos/lymvista/deskdive/releases/latest"
TARGET = Path.home() / ".local/bin/deskdive"
VERSION = DEFAULT
DIGEST = SUPPORTED[VERSION].executable
UPSTREAM = {release.executable: version for version, release in SUPPORTED.items()}
# Playback acknowledgements are a native extension, independent of the MCP version.
TALKBACK_BUILDS = {
    "d2624f7eacf5a2d4e7dfc70da6ae90251538f639f509c80cd65fbbcd4fa394d2": "0.4.0",
    "6defc9b0e593f74e33a94ad96efdd7a264227f6e2e9271bb55dec2484ed437af": "0.4.0",
}
PATCHED = {
    **TALKBACK_BUILDS,
    # Local macOS input-switching build from DeskDive 0.4.0.
    "0f95dac2eb03834109e4744de2a40fc33247e012cd1707e8253badb935e2797e": "0.4.0",
    # Local native Splash voice build with adaptive microphone pickup.
    "0fe68e582a1447671c75f0ff8387b2853eef37b11df532cfe8e3511ba79d9e30": "0.4.0",
    # Native foreground Accessibility and exact edit verification.
    "723b4dee2bdba44cf16f8d46fa3aaa9e98a5f574e5a8caa03f7542d689e9836f": "0.4.0",
    # Native scoped background build.
    "c71729c4b0995674016b56bade67f4cbff75c8059d4aa46356f79a9694194eb4": "0.4.0",
    # Native HUD and voice background tasks.
    "de0b884ffbbbc0e30a67bd127b01a685d7d44681d0c3aace9a80361f42a0f8e8": "0.4.0",
}
BUILDS = {**UPSTREAM, **PATCHED}


def latest():
    try:
        with _open(FEED, timeout=10) as response:
            body = response.read(1024 * 1024 + 1)
    except (OSError, URLError, HTTPError, TimeoutError):
        raise DeskDiveError("Could not check DeskDive releases.") from None
    if len(body) > 1024 * 1024:
        raise DeskDiveError("Oversized release response.")
    try:
        tag = json.loads(body)["tag_name"]
    except (ValueError, KeyError, TypeError):
        raise DeskDiveError("Unknown release tag.") from None
    if not isinstance(tag, str) or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise DeskDiveError("Unknown release tag.")
    return tag[1:]


def _check_target():
    if fs_safe.is_link(TARGET.parent):
        raise DeskDiveError("Only upstream installations can be updated in place.")
    if os.name == "posix" and TARGET.parent.exists():
        try:
            pst = TARGET.parent.stat()
        except OSError:
            raise DeskDiveError("Only upstream installations can be updated in place.") from None
        if pst.st_uid not in (os.getuid(), 0) or (pst.st_mode & 0o022) != 0:
            raise DeskDiveError("Only upstream installations can be updated in place.")
    current = Binary.approve(TARGET) if TARGET.exists() and not fs_safe.is_link(TARGET) else None
    if fs_safe.is_link(TARGET) or (current and current.sha256 not in UPSTREAM):
        raise DeskDiveError("Only upstream installations can be updated in place.")
    return current


def install(version=VERSION):
    """Never replace an unknown executable, symlink or package manager install."""
    if not isinstance(version, str) or version not in SUPPORTED:
        raise DeskDiveError("Unsupported DeskDive version.")
    release = SUPPORTED[version]
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise DeskDiveError("Requires Apple silicon.")
    previous = _check_target()
    url = f"{RELEASES}/download/v{version}/deskdive-aarch64-apple-darwin.tar.gz"
    try:
        with _open(url, timeout=30) as response:
            archive = response.read(32 * 1024 * 1024 + 1)
    except (OSError, URLError, HTTPError, TimeoutError):
        raise DeskDiveError("Could not download DeskDive release.") from None
    if len(archive) > 32 * 1024 * 1024:
        raise DeskDiveError("DeskDive archive is too large.")
    if hashlib.sha256(archive).hexdigest() != release.archive:
        raise DeskDiveError("DeskDive archive verification failed.")
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=TARGET.parent) as folder:
        staged = Path(folder) / "deskdive"
        try:
            with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
                member = package.getmember("deskdive")
                if not member.isfile() or member.size > 64 * 1024 * 1024:
                    raise DeskDiveError("Invalid release.")
                extracted = package.extractfile(member)
                if extracted is None:
                    raise DeskDiveError("Invalid release.")
                data = extracted.read(64 * 1024 * 1024 + 1)
                if len(data) > 64 * 1024 * 1024:
                    raise DeskDiveError("Invalid release.")
                staged.write_bytes(data)
        except (tarfile.TarError, KeyError, EOFError):
            raise DeskDiveError("Invalid release.") from None
        staged.chmod(0o755)
        binary = Binary.approve(staged)
        if binary.sha256 != release.executable or asyncio.run(binary.check()) != version:
            raise DeskDiveError("DeskDive executable verification failed.")
        if _check_target() != previous:
            raise DeskDiveError("DeskDive changed during the download.")
        staged.replace(TARGET)
    return Binary(TARGET.resolve(), release.executable)
