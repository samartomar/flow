"""Build the Windows release's third-party source archive from pinned inputs."""

import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from urllib.request import HTTPRedirectHandler, build_opener, urlopen
import zipfile

PACKAGING = Path(__file__).resolve().parent
_ORIG_URLOPEN = urlopen
_SHA256_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
LOCKED_PACKAGES = {
    "av": "18.0.0",
    "edge-tts": "7.3.1",
    "piper-tts": "1.8.0",
    "pyinstaller": "6.22.3",
}


def _validate_https_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError(f"Source URL must use https:// without credentials: {url!r}")
    return url


def _safe_filename(name: str) -> str:
    if (not name or "\x00" in name or "/" in name or "\\" in name
            or name in (".", "..") or Path(name).name != name):
        raise ValueError(f"Unsafe source filename: {name!r}")
    return name


class _SafeHttpsRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        try:
            _validate_https_url(target)
        except ValueError as exc:
            raise urllib.error.HTTPError(
                target, code, "blocked non-HTTPS redirect", headers, fp) from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(source, directory, source_dir):
    filename = _safe_filename(source["filename"])
    url = _validate_https_url(source["url"])
    expected_sha = source["sha256"]
    if not isinstance(expected_sha, str) or not _SHA256_RE.fullmatch(expected_sha):
        raise ValueError(f"Invalid SHA-256 digest for {filename}: {expected_sha!r}")

    base = directory.resolve()
    target = (directory / filename).resolve()
    if not target.is_relative_to(base):
        raise ValueError(f"Source target escaped staging directory: {target}")
    if (directory / filename).is_symlink() or target.is_symlink():
        raise ValueError(f"Refusing symlink target: {target}")

    cached = source_dir / filename if source_dir else None
    if cached is not None:
        if cached.is_symlink():
            raise ValueError(f"Refusing symlink cached source: {cached}")
        if cached.is_file():
            cached_resolved = cached.resolve()
            if not cached_resolved.is_relative_to(Path(source_dir).resolve()):
                raise ValueError(f"Cached source escaped source_dir: {cached}")
            shutil.copyfile(cached_resolved, target)
        else:
            cached = None
    if cached is None or not target.exists():
        if urlopen is not _ORIG_URLOPEN:
            opening = urlopen(url, timeout=90)
        else:
            opening = build_opener(_SafeHttpsRedirectHandler()).open(url, timeout=90)
        with opening as response:
            final_url = response.geturl() if hasattr(response, "geturl") else ""
            if isinstance(final_url, str) and final_url:
                _validate_https_url(final_url)
            with target.open("wb") as output:
                shutil.copyfileobj(response, output)
    with target.open("rb") as downloaded:
        actual = hashlib.file_digest(downloaded, "sha256").hexdigest()
    if actual != expected_sha.lower():
        raise ValueError(f"SHA-256 mismatch for {url}: {actual}")
    return target


def build(output, source_dir=None):
    manifest_path = PACKAGING / "windows-sources.json"
    sources = json.loads(manifest_path.read_text(encoding="utf-8"))
    lock_path = PACKAGING.parent / "uv.lock"
    with lock_path.open("rb") as file:
        packages = {
            package["name"]: package
            for package in tomllib.load(file)["package"]
            if package["name"] in LOCKED_PACKAGES
        }
    for name, version in LOCKED_PACKAGES.items():
        package = packages[name]
        if package["version"] != version:
            raise ValueError(f"Update Windows source provenance for {name} {package['version']}")
        sdist = package["sdist"]
        sdist_url = _validate_https_url(sdist["url"])
        sdist_name = _safe_filename(urllib.parse.urlsplit(sdist_url).path.rsplit("/", 1)[-1])
        sources.append({
            "filename": sdist_name,
            "url": sdist_url,
            "sha256": sdist["hash"].removeprefix("sha256:"),
        })
    with tempfile.TemporaryDirectory(dir=output.absolute().parent) as temp:
        directory = Path(temp)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            downloads = list(pool.map(lambda source: download(source, directory, source_dir), sources))
        archive_path = directory / output.name
        with zipfile.ZipFile(archive_path, "w") as archive:
            for path in (PACKAGING / "THIRD-PARTY-SOURCES.md", manifest_path, lock_path, *downloads):
                archive.write(path, path.name)
        archive_path.replace(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-dir", type=Path, help="reuse local archives with matching hashes")
    args = parser.parse_args()
    build(args.output, args.source_dir)
