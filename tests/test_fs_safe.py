"""Tests for flow.fs_safe filesystem and path-containment primitives."""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock

from flow import fs_safe


class _RecordingHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class IsLinkTests(unittest.TestCase):
    def test_regular_file_dir_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg = root / "file.txt"
            reg.write_text("hi", encoding="utf-8")
            subdir = root / "subdir"
            subdir.mkdir()

            self.assertFalse(fs_safe.is_link(reg))
            self.assertFalse(fs_safe.is_link(str(reg)))
            self.assertFalse(fs_safe.is_link(subdir))
            self.assertFalse(fs_safe.is_link(root / "missing"))

            file_link = root / "file_link"
            dir_link = root / "dir_link"
            broken_link = root / "broken_link"
            file_link.symlink_to(reg)
            dir_link.symlink_to(subdir, target_is_directory=True)
            broken_link.symlink_to(root / "does_not_exist")

            self.assertTrue(fs_safe.is_link(file_link))
            self.assertTrue(fs_safe.is_link(dir_link))
            self.assertTrue(fs_safe.is_link(broken_link))

    def test_junction_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "dir"
            target.mkdir()
            with mock.patch.object(Path, "is_junction", return_value=True, create=True):
                self.assertTrue(fs_safe.is_link(target))


class EnsurePrivateDirTests(unittest.TestCase):
    def test_creates_private_dir_and_tightens_existing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            new_dir = root / "nested" / "private"
            result = fs_safe.ensure_private_dir(new_dir)
            self.assertEqual(result, new_dir)
            self.assertTrue(new_dir.is_dir())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.lstat(new_dir).st_mode), 0o700)

            loose_dir = root / "loose"
            loose_dir.mkdir(mode=0o755)
            if os.name == "posix":
                os.chmod(loose_dir, 0o755)
                self.assertEqual(stat.S_IMODE(os.lstat(loose_dir).st_mode), 0o755)
            fs_safe.ensure_private_dir(loose_dir)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.lstat(loose_dir).st_mode), 0o700)

    def test_refuses_symlinked_dir_and_trailing_slash(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real_dir = root / "real"
            real_dir.mkdir()
            link_dir = root / "link"
            link_dir.symlink_to(real_dir, target_is_directory=True)

            with self.assertRaises(OSError):
                fs_safe.ensure_private_dir(link_dir)
            with self.assertRaises(OSError):
                fs_safe.ensure_private_dir(f"{link_dir}{os.sep}")

    def test_refuses_symlinked_ancestor_under_mocked_home(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_home = root / "home"
            fake_home.mkdir()
            outside = root / "outside"
            outside.mkdir()
            ancestor_link = fake_home / ".config"
            ancestor_link.symlink_to(outside, target_is_directory=True)

            with mock.patch("flow.fs_safe.Path.home", return_value=fake_home):
                with self.assertRaises(OSError):
                    fs_safe.ensure_private_dir(ancestor_link / "flow" / "state")
                ok_dir = fake_home / ".local" / "flow"
                fs_safe.ensure_private_dir(ok_dir)
                self.assertTrue(ok_dir.is_dir())

    def test_refuses_existing_file_and_foreign_owner(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            file_path = root / "not_a_dir"
            file_path.write_text("x", encoding="utf-8")
            with self.assertRaises(OSError):
                fs_safe.ensure_private_dir(file_path)

            if os.name == "posix":
                owned_dir = root / "foreign"
                owned_dir.mkdir(mode=0o700)
                fake_stat = mock.Mock(
                    st_mode=stat.S_IFDIR | 0o700,
                    st_uid=os.getuid() + 1,
                )
                with mock.patch("flow.fs_safe.os.lstat", return_value=fake_stat):
                    with self.assertRaises(OSError):
                        fs_safe.ensure_private_dir(owned_dir)


class AtomicWritePrivateTests(unittest.TestCase):
    def test_writes_creates_0600_and_overwrites_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "sub" / "secret.json"
            fs_safe.atomic_write_private(target, '{"ok": true}')
            self.assertEqual(target.read_text(encoding="utf-8"), '{"ok": true}')
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.lstat(target).st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(os.lstat(target.parent).st_mode), 0o700)

            fs_safe.atomic_write_private(target, b"updated-bytes")
            self.assertEqual(target.read_bytes(), b"updated-bytes")
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.lstat(target).st_mode), 0o600)

    def test_leaves_no_tmp_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            parent = Path(td) / "dir"
            target = parent / "data.txt"
            with mock.patch("flow.fs_safe.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    fs_safe.atomic_write_private(target, "payload")
            self.assertFalse(target.exists())
            self.assertEqual(list(parent.iterdir()), [])

            if os.name == "posix":
                with mock.patch("flow.fs_safe.os.fchmod", side_effect=OSError("chmod failed")):
                    with self.assertRaises(OSError):
                        fs_safe.atomic_write_private(target, "payload")
                self.assertEqual(list(parent.iterdir()), [])

    def test_refuses_symlink_target(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real = root / "real.txt"
            real.write_text("original", encoding="utf-8")
            link = root / "link.txt"
            link.symlink_to(real)

            with self.assertRaises(OSError):
                fs_safe.atomic_write_private(link, "overwritten")
            self.assertEqual(real.read_text(encoding="utf-8"), "original")


class OpenReadNofollowTests(unittest.TestCase):
    def test_reads_regular_file_and_enforces_max_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "data.bin"
            payload = b"0123456789"
            path.write_bytes(payload)

            self.assertEqual(fs_safe.open_read_nofollow(path), payload)
            self.assertEqual(fs_safe.open_read_nofollow(path, max_bytes=10), payload)
            with self.assertRaises(ValueError):
                fs_safe.open_read_nofollow(path, max_bytes=9)
            with self.assertRaises(ValueError):
                fs_safe.open_read_nofollow(path, max_bytes=-1)

    def test_enforces_max_bytes_even_if_fstat_size_grows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "growing.bin"
            path.write_bytes(b"abcdef")
            real_fstat = os.fstat

            def small_fstat(fd: int):
                st = real_fstat(fd)
                return mock.Mock(st_mode=st.st_mode, st_size=2)

            with mock.patch("flow.fs_safe.os.fstat", side_effect=small_fstat):
                with self.assertRaises(ValueError):
                    fs_safe.open_read_nofollow(path, max_bytes=4)

    def test_refuses_symlink_directory_and_fifo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg = root / "reg.txt"
            reg.write_bytes(b"hello")
            link = root / "link.txt"
            link.symlink_to(reg)
            subdir = root / "dir"
            subdir.mkdir()

            with self.assertRaises(OSError):
                fs_safe.open_read_nofollow(link)
            with self.assertRaises(OSError):
                fs_safe.open_read_nofollow(subdir)

            if os.name == "posix" and hasattr(os, "mkfifo"):
                fifo = root / "pipe"
                os.mkfifo(fifo)
                with self.assertRaises(OSError):
                    fs_safe.open_read_nofollow(fifo)


class VerifyOwnedExecutableTests(unittest.TestCase):
    def _make_exec(self, path: Path, content: bytes = b"#!/bin/sh\nexit 0\n", mode: int = 0o700) -> str:
        path.write_bytes(content)
        if os.name == "posix":
            os.chmod(path, mode)
        return hashlib.sha256(content).hexdigest()

    def test_valid_executable_and_digest_check(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bindir = Path(td) / "bin"
            bindir.mkdir(mode=0o700)
            exe = bindir / "tool"
            digest = self._make_exec(exe)

            resolved = fs_safe.verify_owned_executable(exe, expected_sha256=digest.upper())
            self.assertEqual(resolved, exe.resolve(strict=True))
            self.assertEqual(fs_safe.verify_owned_executable(exe), exe.resolve(strict=True))

            with self.assertRaises(OSError):
                fs_safe.verify_owned_executable(exe, expected_sha256="0" * 64)

    def test_symlink_policy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bindir = Path(td) / "bin"
            bindir.mkdir(mode=0o700)
            exe = bindir / "real_tool"
            digest = self._make_exec(exe)
            link = bindir / "link_tool"
            link.symlink_to(exe)

            with self.assertRaises(OSError):
                fs_safe.verify_owned_executable(link)
            resolved = fs_safe.verify_owned_executable(
                link, expected_sha256=digest, allow_symlinks=True
            )
            self.assertEqual(resolved, exe.resolve(strict=True))
            with self.assertRaises(OSError):
                fs_safe.verify_owned_executable(
                    link, allow_symlinks=True, allow_homebrew=True
                )
            with mock.patch.object(fs_safe.sys, "platform", "win32"):
                with self.assertRaises(OSError):
                    fs_safe.verify_owned_executable(
                        link, allow_symlinks=True, allow_homebrew=True
                    )

    @unittest.skipUnless(os.name == "posix", "POSIX permissions and ownership")
    def test_rejects_writable_file_parent_nonexec_and_foreign_owner(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bindir = root / "bin"
            bindir.mkdir(mode=0o700)

            non_exec = bindir / "non_exec"
            self._make_exec(non_exec, mode=0o600)
            with self.assertRaises(OSError):
                fs_safe.verify_owned_executable(non_exec)

            writable = bindir / "writable"
            self._make_exec(writable, mode=0o777)
            with self.assertRaises(OSError):
                fs_safe.verify_owned_executable(writable)

            self._make_exec(writable, mode=0o722)
            with self.assertRaises(OSError):
                fs_safe.verify_owned_executable(writable)

            bad_parent = root / "bad_parent"
            bad_parent.mkdir(mode=0o777)
            os.chmod(bad_parent, 0o777)
            exe_in_bad_parent = bad_parent / "tool"
            self._make_exec(exe_in_bad_parent, mode=0o700)
            with self.assertRaises(OSError):
                fs_safe.verify_owned_executable(exe_in_bad_parent)

            good_exe = bindir / "good"
            self._make_exec(good_exe, mode=0o700)
            foreign_stat = mock.Mock(st_uid=os.getuid() + 999, st_mode=stat.S_IFREG | 0o700)
            parent_stat = mock.Mock(st_uid=os.getuid(), st_mode=stat.S_IFDIR | 0o700)
            with mock.patch.object(Path, "stat", side_effect=[foreign_stat, parent_stat]):
                with self.assertRaises(OSError):
                    fs_safe.verify_owned_executable(good_exe)


class ResolveDeletableTests(unittest.TestCase):
    def _make_logger(self) -> tuple[logging.Logger, _RecordingHandler]:
        logger = logging.getLogger(f"test.fs_safe.{id(self)}")
        logger.handlers.clear()
        logger.propagate = False
        handler = _RecordingHandler()
        logger.addHandler(handler)
        return logger, handler

    def test_accepts_valid_child_including_dotdot_prefix_name_and_marker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "allowed"
            root.mkdir()
            dotdot_cache = root / "..cache"
            dotdot_cache.mkdir()
            marker = dotdot_cache / ".flow-owner"
            marker.write_text("flow-cache-v1\n", encoding="utf-8")

            logger, handler = self._make_logger()
            resolved = fs_safe.resolve_deletable(
                dotdot_cache,
                root,
                marker_name=".flow-owner",
                expected_marker="flow-cache-v1",
                logger=logger,
            )
            self.assertEqual(resolved, Path(os.path.realpath(dotdot_cache)))
            self.assertEqual(handler.records, [])

    def test_rejects_root_traversal_symlinks_and_marker_failures_with_logging(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "allowed"
            root.mkdir()
            outside = base / "outside"
            outside.mkdir()
            child = root / "child"
            child.mkdir()
            nested_parent = root / "sub"
            nested_parent.mkdir()

            child_link = root / "child_link"
            child_link.symlink_to(outside, target_is_directory=True)

            ancestor_link = root / "ancestor_link"
            ancestor_link.symlink_to(outside, target_is_directory=True)
            (outside / "deep").mkdir()

            root_link = base / "root_link"
            root_link.symlink_to(root, target_is_directory=True)

            secret_marker = "SUPER_SECRET_MARKER_VALUE"
            wrong_child = root / "wrong_marker_dir"
            wrong_child.mkdir()
            (wrong_child / ".owner").write_text(secret_marker, encoding="utf-8")

            logger, handler = self._make_logger()

            cases: list[tuple[Path, Path, dict]] = [
                (root, root, {}),
                (root / ".." / "outside", root, {}),
                (child_link, root, {}),
                (ancestor_link / "deep", root, {}),
                (child, root_link, {}),
                (child, root, {"marker_name": ".owner", "expected_marker": "expected"}),
                (wrong_child, root, {"marker_name": ".owner", "expected_marker": "expected"}),
                (child, root, {"marker_name": "../escape"}),
                (root / "nonexistent", root, {}),
            ]

            for cand, allowed, kwargs in cases:
                before = len(handler.records)
                with self.subTest(cand=cand, allowed=allowed, kwargs=kwargs):
                    with self.assertRaises(PermissionError):
                        fs_safe.resolve_deletable(cand, allowed, logger=logger, **kwargs)
                    self.assertEqual(len(handler.records), before + 1)
                    msg = handler.records[-1].getMessage()
                    self.assertIn(cand.name, msg)
                    self.assertNotIn(str(base), msg)
                    self.assertNotIn(secret_marker, msg)

    @unittest.skipUnless(os.name == "posix", "POSIX ownership check")
    def test_rejects_foreign_owned_target(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "allowed"
            root.mkdir()
            child = root / "child"
            child.mkdir()
            logger, handler = self._make_logger()

            foreign_stat = mock.Mock(st_uid=os.getuid() + 1, st_mode=stat.S_IFDIR | 0o700)
            with mock.patch("flow.fs_safe.os.lstat", return_value=foreign_stat):
                with self.assertRaises(PermissionError):
                    fs_safe.resolve_deletable(child, root, logger=logger)
            self.assertEqual(len(handler.records), 1)


if __name__ == "__main__":
    unittest.main()
