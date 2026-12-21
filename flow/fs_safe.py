"""Shared filesystem and path-containment security helpers.

Provides symlink- and junction-safe primitives for private directories,
atomic private file writes, bounded non-following reads, owned executable
verification, and safe resolution of deletable paths under an allowlisted root.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from pathlib import Path
import stat
import sys
import tempfile
from typing import NoReturn

PathLike = Path | str | os.PathLike[str]

_DEFAULT_LOGGER = logging.getLogger("flow.fs_safe")
_MARKER_MAX_BYTES = 4096


def _nofollow_read_flags() -> int:
    return (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )


def _close_quietly(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass


def is_link(path: PathLike) -> bool:
    """Return True if *path* is a symlink or a Windows directory junction."""
    p = Path(path)
    return p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())


def ensure_private_dir(path: PathLike) -> Path:
    """Create *path* with private permissions (``0o700`` on POSIX), refusing links.

    When *path* sits lexically under ``Path.home()``, every existing ancestor
    between *path* and ``Path.home()`` is also verified not to be a symlink or
    junction before creating missing directories.
    """
    p = Path(path)
    abs_p = Path(os.path.abspath(p))
    if is_link(abs_p):
        raise OSError("Refusing symlinked directory")

    try:
        home: Path | None = Path(os.path.abspath(Path.home()))
    except RuntimeError:
        home = None

    if home is not None and (abs_p == home or abs_p.is_relative_to(home)):
        cur = abs_p
        while cur != home:
            if is_link(cur):
                raise OSError("Refusing symlinked directory")
            parent = cur.parent
            if parent == cur:
                break
            cur = parent

    p.mkdir(parents=True, exist_ok=True, mode=0o700)

    if os.name == "posix":
        st = os.lstat(abs_p)
        if not stat.S_ISDIR(st.st_mode):
            raise OSError("Path is not a directory")
        if st.st_uid != os.getuid():
            raise OSError("Directory is not owned by current user")
        if (st.st_mode & 0o077) != 0:
            os.chmod(abs_p, 0o700)

    return p


def atomic_write_private(
    path: PathLike,
    data: bytes | str,
    *,
    encoding: str = "utf-8",
) -> None:
    """Atomically write *data* to *path* with ``0o600`` permissions on POSIX."""
    p = Path(path)
    abs_p = Path(os.path.abspath(p))
    if is_link(abs_p):
        raise OSError("Refusing symlinked file")

    ensure_private_dir(p.parent)
    raw = data.encode(encoding) if isinstance(data, str) else bytes(data)

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{p.name}.",
        suffix=".tmp",
        dir=str(p.parent),
    )
    tmp_path = Path(tmp_name)
    fd_owned = False
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            fd_owned = True
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        if is_link(abs_p):
            raise OSError("Refusing symlinked file")
        tmp_path.replace(p)
    except BaseException:
        if not fd_owned:
            _close_quietly(fd)
        tmp_path.unlink(missing_ok=True)
        raise


def open_read_nofollow(path: PathLike, *, max_bytes: int | None = None) -> bytes:
    """Read a regular file without following symlinks, optionally bounded by *max_bytes*."""
    if max_bytes is not None and max_bytes < 0:
        raise ValueError("max_bytes must be non-negative")

    p = Path(path)
    abs_p = Path(os.path.abspath(p))
    if is_link(abs_p):
        raise OSError("Refusing symlinked file")

    fd = os.open(p, _nofollow_read_flags())
    fd_owned = False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("Not a regular file")
        if max_bytes is not None and st.st_size > max_bytes:
            raise ValueError("File exceeds size limit")
        with os.fdopen(fd, "rb") as f:
            fd_owned = True
            if max_bytes is not None:
                buf = f.read(max_bytes + 1)
                if len(buf) > max_bytes:
                    raise ValueError("File exceeds size limit")
                return buf
            return f.read()
    finally:
        if not fd_owned:
            _close_quietly(fd)


def _is_trusted_homebrew_dir(directory: Path, uid: int) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        import grp
        admin_gid = grp.getgrnam("admin").gr_gid
    except (ImportError, KeyError):
        return False
    real_dir = Path(os.path.realpath(directory))
    if real_dir != Path("/opt/homebrew/bin") and not real_dir.is_relative_to(Path("/opt/homebrew/Cellar")):
        return False
    try:
        st = real_dir.stat()
    except OSError:
        return False
    return (
        st.st_uid in (uid, 0)
        and (st.st_mode & 0o002) == 0
        and ((st.st_mode & 0o020) == 0 or st.st_gid == admin_gid)
    )


def verify_owned_executable(
    path: PathLike,
    *,
    expected_sha256: str | None = None,
    allow_symlinks: bool = False,
    allow_homebrew: bool = False,
) -> Path:
    """Verify *path* is an executable owned by the current user or root and return its real path."""
    p = Path(path)
    p_abs = Path(os.path.abspath(p))
    linked = is_link(p_abs)
    if linked and not allow_symlinks:
        raise OSError("Refusing symlinked executable")

    real = p.resolve(strict=True)
    if linked and allow_homebrew and sys.platform == "darwin":
        if not real.is_relative_to(Path("/opt/homebrew/Cellar")):
            raise OSError("Refusing symlink outside Homebrew Cellar")
    if not real.is_file():
        raise OSError("Executable is not a regular file")

    if os.name == "posix":
        if not os.access(real, os.X_OK):
            raise OSError("Executable is not executable")
        st = real.stat()
        pst = real.parent.stat()
        uid = os.getuid()
        if st.st_uid not in (uid, 0) or pst.st_uid not in (uid, 0):
            raise OSError("Executable has untrusted owner")
        file_ok = (st.st_mode & 0o022) == 0 or (
            allow_homebrew
            and (st.st_mode & 0o002) == 0
            and _is_trusted_homebrew_dir(real.parent, uid)
        )
        parent_ok = (pst.st_mode & 0o022) == 0 or (
            allow_homebrew and _is_trusted_homebrew_dir(real.parent, uid)
        )
        if not file_ok or not parent_ok:
            raise OSError("Executable or parent directory is group- or world-writable")

    if expected_sha256 is not None:
        fd = os.open(real, _nofollow_read_flags())
        fd_owned = False
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("Executable is not a regular file")
            with os.fdopen(fd, "rb") as f:
                fd_owned = True
                actual = hashlib.file_digest(f, "sha256").hexdigest()
        finally:
            if not fd_owned:
                _close_quietly(fd)
        if not hmac.compare_digest(actual.lower(), expected_sha256.lower()):
            raise OSError("Executable digest mismatch")

    return real


def _is_safe_marker_name(name: str) -> bool:
    if not name or name in (".", ".."):
        return False
    if "/" in name or "\\" in name or "\x00" in name:
        return False
    if os.altsep and os.altsep in name:
        return False
    return True


def resolve_deletable(
    candidate: PathLike,
    allowed_root: PathLike,
    *,
    marker_name: str | None = None,
    expected_marker: str | None = None,
    logger: logging.Logger | None = None,
) -> Path:
    """Validate *candidate* sits strictly inside *allowed_root* and return its resolved path.

    Refuses symlinks/junctions (including intermediate path components), path
    traversal outside *allowed_root*, *allowed_root* itself, foreign ownership
    on POSIX, and missing/mismatched ownership markers when *marker_name* is set.
    Logs only the candidate basename and refusal reason before raising
    ``PermissionError``.
    """
    root = Path(allowed_root)
    cand = Path(candidate)
    log = logger if logger is not None else _DEFAULT_LOGGER

    def _refuse(reason: str) -> NoReturn:
        log.warning("Refused deletable path %r: %s", cand.name or "<empty>", reason)
        raise PermissionError(reason)

    root_abs = Path(os.path.abspath(root))
    cand_abs = Path(os.path.abspath(cand))

    if is_link(root_abs):
        _refuse("allowed root is a symlink")
    if is_link(cand_abs):
        _refuse("candidate is a symlink")

    root_real = Path(os.path.realpath(root_abs))
    for base in (root_abs, root_real):
        if cand_abs.is_relative_to(base):
            cur = base
            for part in cand_abs.relative_to(base).parts:
                cur = cur / part
                if is_link(cur):
                    _refuse("intermediate path component is a symlink")

    target_real = Path(os.path.realpath(cand_abs))

    try:
        rel = os.path.relpath(target_real, root_real)
    except ValueError:
        _refuse("target is outside allowed root")

    if (
        rel in ("", ".", "..")
        or rel.startswith(f"..{os.sep}")
        or (os.altsep and rel.startswith(f"..{os.altsep}"))
        or os.path.isabs(rel)
    ):
        _refuse("target is outside or equal to allowed root")

    if is_link(target_real):
        _refuse("resolved target is a symlink")

    try:
        st = os.lstat(target_real)
    except OSError:
        _refuse("target cannot be inspected")

    if os.name == "posix" and st.st_uid != os.getuid():
        _refuse("target is not owned by current user")

    if marker_name is not None:
        if not _is_safe_marker_name(marker_name):
            _refuse("invalid marker name")
        try:
            marker_bytes = open_read_nofollow(
                target_real / marker_name,
                max_bytes=_MARKER_MAX_BYTES,
            )
        except (OSError, ValueError):
            _refuse("missing or unreadable ownership marker")

        if expected_marker is not None:
            try:
                actual_marker = marker_bytes.decode("utf-8", "strict").strip()
            except UnicodeDecodeError:
                _refuse("invalid ownership marker encoding")
            if not hmac.compare_digest(
                actual_marker.encode("utf-8"),
                expected_marker.strip().encode("utf-8"),
            ):
                _refuse("ownership marker mismatch")

    return target_real
