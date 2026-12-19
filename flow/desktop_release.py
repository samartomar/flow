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
VERSION = "0.4.0"
ARCHIVE = "726eefe14506d3f5a627aa057bf930af58cc1e002e9d81d744d1926808361cee"
DIGEST = "8752453a86e7cd00d11f558a6fa30bfa57aa1dad3a5ef07be8439a9c78464ce4"
BUILDS = {
    "51aa27048815f0117f7ed1f692b6c781e548de7f3c57eb570b8b224c707956e8": "0.3.0",
    DIGEST: VERSION,
}


def latest():
    with urlopen(FEED, timeout=10) as response:
        tag = json.loads(response.read(1024 * 1024))["tag_name"]
    if not isinstance(tag, str) or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise DeskDiveError("Unknown release tag.")
    return tag[1:]


def install():
    """Never replace an unknown executable, symlink or package manager install."""
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise DeskDiveError("Requires Apple silicon.")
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
        if TARGET.is_symlink() or (TARGET.exists() and Binary.approve(TARGET).sha256 not in BUILDS):
            raise DeskDiveError("Unrecognized installation.")
        staged.replace(TARGET)
    return Binary(TARGET, DIGEST)
