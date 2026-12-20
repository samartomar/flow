"""Explicit DeskDive release checks and atomic Apple silicon installs."""
import asyncio
import hashlib
import io
import json
from pathlib import Path
import platform
import re
import tarfile
import tempfile
from urllib.request import urlopen

from .deskdive import Binary, DeskDiveError
from .desktop_versions import DEFAULT, SUPPORTED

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
    with urlopen(FEED, timeout=10) as response:
        tag = json.loads(response.read(1024 * 1024))["tag_name"]
    if not isinstance(tag, str) or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise DeskDiveError("Unknown release tag.")
    return tag[1:]


def _check_target():
    current = Binary.approve(TARGET) if TARGET.exists() and not TARGET.is_symlink() else None
    if TARGET.is_symlink() or (current and current.sha256 not in UPSTREAM):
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
    with urlopen(url, timeout=30) as response:
        archive = response.read(32 * 1024 * 1024)
    if hashlib.sha256(archive).hexdigest() != release.archive:
        raise DeskDiveError("DeskDive archive verification failed.")
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=TARGET.parent) as folder:
        staged = Path(folder) / "deskdive"
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
            member = package.getmember("deskdive")
            if not member.isfile() or member.size > 64 * 1024 * 1024:
                raise DeskDiveError("Invalid release.")
            staged.write_bytes(package.extractfile(member).read())
        staged.chmod(0o755)
        binary = Binary.approve(staged)
        if binary.sha256 != release.executable or asyncio.run(binary.check()) != version:
            raise DeskDiveError("DeskDive executable verification failed.")
        if _check_target() != previous:
            raise DeskDiveError("DeskDive changed during the download.")
        staged.replace(TARGET)
    return Binary(TARGET.resolve(), release.executable)
