"""Reconstruct a pinned native build or trial its patch against an upstream tag."""
import argparse
import asyncio
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ORIGIN = "https://github.com/lymvista/DeskDive.git"
# Base commit, enhanced tree, source delta. Candidate status never grants executable trust.
PATCHES = {
    "0.4.0": ("7b64b1cfecfab1099b7c26b4c460e9f05c746307",
              "1bd28ed9ee39a249a74731195a95293dfc45bac5", "macos.patch"),
    "0.4.1": ("91ef847994b316184cc77468f9408393e1b50841",
              "41d7983c68afd31d06d9ae69d0186c7696d45563", "macos-0.4.1.patch"),
}


def git(folder, *args):
    return subprocess.check_output(["git", "-C", folder, *args], text=True).strip()


def prepare(folder, version, onto=None):
    base, tree, patch = PATCHES[version]
    folder.mkdir()  # Only ever modify a fresh checkout.
    git(folder, "init", "-q")
    git(folder, "fetch", "--depth=1", ORIGIN, "refs/tags/v" + version)
    if git(folder, "rev-parse", "FETCH_HEAD^{commit}") != base:
        raise SystemExit("Unexpected base commit.")
    git(folder, "checkout", "-q", "--detach", base)
    git(folder, "apply", "--index", HERE / patch)
    if git(folder, "write-tree") != tree:
        raise SystemExit("Patched source tree mismatch.")
    print("Verified", version, tree, flush=True)
    if not onto:
        return
    git(folder, "fetch", "--depth=1", ORIGIN, "refs/tags/v" + onto)
    target = git(folder, "rev-parse", "FETCH_HEAD^{commit}")
    print("Trial only", onto, target, flush=True)
    print(git(folder, "diff", base, target, "--", "Cargo.toml", "Cargo.lock"), flush=True)
    # The only local changes here were made and verified above.
    git(folder, "restore", "--source=HEAD", "--staged", "--worktree", ".")
    git(folder, "checkout", "-q", "--detach", target)
    result = subprocess.run(["git", "-C", folder, "apply", "--3way", HERE / patch])
    if result.returncode:
        print("Review in", folder, file=sys.stderr)
        print(git(folder, "status", "--short"), file=sys.stderr)
        raise SystemExit(result.returncode)
    print("Review all staged changes before building. No candidate code was executed.")


def verify(folder, version):
    sys.path.insert(0, str(HERE.parents[1]))
    from flow.deskdive import Binary
    env = dict(os.environ, CARGO_PROFILE_RELEASE_LTO="false",
               CARGO_PROFILE_RELEASE_CODEGEN_UNITS="16", CARGO_TARGET_DIR=str(folder / "target"))

    def cargo(command, *args):
        subprocess.run(["cargo", command, "--locked", "--release", *args],
                       cwd=folder, env=env, check=True)

    suites = ("native_macos", "talkback", "control", "models_brain", "issue12_speech_vad", "cli")
    if version == "0.4.1":
        suites += ("recording",)
    cargo("test", "--lib", "--bin", "deskdive",
          *(arg for name in suites for arg in ("--test", name + "_suite")))
    cargo("clippy", "--lib", "--bin", "deskdive", "--", "-D", "warnings")
    cargo("build", "--bin", "deskdive")
    binary = Binary.approve(folder / "target/release/deskdive")
    if asyncio.run(binary.check()) != version:
        raise SystemExit("MCP version mismatch.")
    print("MCP verified", version, binary.sha256, binary.path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", choices=PATCHES)
    parser.add_argument("folder", type=Path, help="new directory to create")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--onto", help="trial a new tag, e.g. 0.4.1, without building it")
    mode.add_argument("--verify", action="store_true", help="run native tests, build and check MCP")
    args = parser.parse_args()
    if args.onto is not None and not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args.onto):
        parser.error("expected a numeric release")
    folder = args.folder.resolve()
    if folder.exists():
        parser.error("choose a new directory")
    prepare(folder, args.version, args.onto)
    if args.verify:
        verify(folder, args.version)


if __name__ == "__main__":
    main()
