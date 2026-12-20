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

RELEASES = "https://github.com/lymvista/deskdive/releases"
FEED = "https://api.github.com/repos/lymvista/deskdive/releases/latest"
TARGET = Path.home() / ".local/bin/deskdive"
VERSION = "0.4.1"
ARCHIVE = "ac26897444fafcc3293e45ff486a774e16a71e9b2b8cd2c8c7f46e4036376ee3"
DIGEST = "f5eef29ac5415812319df50666b694e8b076ed087e1876c08d68b1b45041c39f"
UPSTREAM = {
    "51aa27048815f0117f7ed1f692b6c781e548de7f3c57eb570b8b224c707956e8": "0.3.0",
    "8752453a86e7cd00d11f558a6fa30bfa57aa1dad3a5ef07be8439a9c78464ce4": "0.4.0",
    DIGEST: VERSION,
}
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
    if TARGET.is_symlink() or (TARGET.exists() and Binary.approve(TARGET).sha256 not in UPSTREAM):
        raise DeskDiveError("Only upstream installations can be updated in place.")


def install():
    """Never replace an unknown executable, symlink or package manager install."""
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise DeskDiveError("Requires Apple silicon.")
    _check_target()
    url = f"{RELEASES}/download/v{VERSION}/deskdive-aarch64-apple-darwin.tar.gz"
    with urlopen(url, timeout=30) as response:
        archive = response.read(32 * 1024 * 1024)
    if hashlib.sha256(archive).hexdigest() != ARCHIVE:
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
        if binary.sha256 != DIGEST or asyncio.run(binary.check()) != VERSION:
            raise DeskDiveError("DeskDive executable verification failed.")
        _check_target()
        staged.replace(TARGET)
    return Binary(TARGET, DIGEST)
