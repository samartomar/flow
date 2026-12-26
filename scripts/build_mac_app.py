"""Build and install Flow.app on this Mac (docs/mac-app-plan.md, Phase 1).

    uv run python scripts/build_mac_app.py            # build if changed, install, done
    uv run python scripts/build_mac_app.py --open     # and open it
    uv run python scripts/build_mac_app.py --force    # rebuild even if unchanged

The native bundle uses what macOS already has: `swiftc` from the Command Line Tools, `sips` and
`iconutil` for the icon, `/usr/bin/openssl` and `security` for the certificate, and
`codesign` (free, no Apple account). The app goes to ~/Applications/Flow.app and the
repository's path to ~/.flow/flow-app.json, outside the bundle, so moving the checkout
does not change the app. The launcher uses the checkout's Python environment.
The build syncs the locked Mac requirements there if CPU recognition is missing.

**A rebuild keeps the permissions.** macOS knows an app by its signature's designated
requirement. An ad-hoc signature's is the code hash, so every rebuild was a new app and
Microphone, Input Monitoring and Accessibility had to be granted again, with the old
switch left in System Settings looking on and doing nothing (2026-12-08). So Flow.app is
signed with one certificate made on this Mac the first time this runs
(`~/.flow/signing/`, its own keychain, no password prompt and nothing added to the login
keychain). Its requirement is `certificate leaf = H"…"`, the same on every rebuild.
Measured: `codesign` signs with it although macOS does not trust it, and trust is not
what TCC checks. Shipping to other Macs wants an Apple Developer ID instead, for the
same reason and for Gatekeeper. If the certificate cannot be made, the build falls back
to ad-hoc and says what that costs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SOURCE = REPO / "native" / "flow_app.swift"
#: The key helper, built into the app so a first launch needs no Swift toolchain
#: (Mac parity slice 3). Not part of the fingerprint: a helper change must not rebuild,
#: re-sign and so risk the grants. Flow uses the bundled copy only while its recorded
#: source hash matches the repo's (`keys_mac.bundled`), and compiles its own otherwise.
KEYS_SOURCE = REPO / "native" / "flow_keys.swift"
HUD_SOURCE = REPO / "native" / "flow_noca_hud.swift"
CTRL_SOURCE = REPO / "native" / "flow_noca_ctrl.swift"
ICON = REPO / "flow" / "assets" / "flow.ico"
DEST = Path.home() / "Applications" / "Flow.app"
CONFIG = Path.home() / ".flow" / "flow-app.json"

BUNDLE_ID = "dev.samartomar.flow"
#: Shown by macOS in the Microphone dialog, under "“Flow” would like to access the
#: microphone." Says when, and that the words stay on this Mac.
MIC_REASON = "Flow transcribes speech on this Mac while you dictate."


def info_plist(version: str) -> dict:
    """The app's Info.plist. `LSUIElement`: a menu-bar app with no Dock tile, the Mac's
    counterpart of Windows' tray icon (decided 2026-12-08)."""
    return {
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleName": "Flow",
        "CFBundleDisplayName": "Flow",
        "CFBundleExecutable": "Flow",
        "CFBundleIconFile": "Flow",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "LSMinimumSystemVersion": "13.0",
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": MIC_REASON,
        # Flow Home is served on 127.0.0.1 and shown in the app's own WKWebView (Mac
        # parity slice 4): plain HTTP to this machine only, nothing further.
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    }


def version() -> str:
    """Flow's version as numbers, which is all a bundle version may hold; "0" when the
    package metadata is not there."""
    import re

    from flow.version import version as flow_version  # noqa: PLC0415 - the repo's own

    found = re.match(r"\d+(?:\.\d+)*", flow_version())
    return found.group(0) if found else "0"


def fingerprint(plist: bytes) -> str:
    """What decides a rebuild: the launcher's source, its Info.plist, and its icon.
    The version is left out of the plist on purpose, so a Flow release does not cost the
    grants."""
    h = hashlib.sha256()
    h.update(SOURCE.read_bytes())
    h.update(plist)
    h.update(ICON.read_bytes())
    return h.hexdigest()[:16]


def png_256(ico: bytes) -> bytes | None:
    """The 256 px PNG inside Flow's .ico (`scripts/make_icon.py` stores it as PNG)."""
    _, _, count = struct.unpack_from("<HHH", ico, 0)
    for i in range(count):
        w, h, *_rest, size, offset = struct.unpack_from("<BBBBHHII", ico, 6 + 16 * i)
        data = ico[offset:offset + size]
        if w == 0 and h == 0 and data[:8] == b"\x89PNG\r\n\x1a\n":
            return data
    return None


def make_icns(work: Path) -> Path | None:
    png = png_256(ICON.read_bytes())
    if png is None:
        return None
    base = work / "flow-256.png"
    base.write_bytes(png)
    iconset = work / "Flow.iconset"
    iconset.mkdir()
    for size in (16, 32, 128, 256):
        for scale in (1, 2):
            px = size * scale
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            subprocess.run(["sips", "-z", str(px), str(px), str(base),
                            "--out", str(iconset / name)], check=True, capture_output=True)
    out = work / "Flow.icns"
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True,
                   capture_output=True)
    return out


SIGNING = Path.home() / ".flow" / "signing"
IDENTITY = "Flow Local Signing"
#: `/usr/bin/openssl` is LibreSSL on every Mac; its PKCS#12 defaults are what `security
#: import` reads. A Homebrew OpenSSL 3+ writes AES ones it refuses.
OPENSSL = "/usr/bin/openssl"
CERT_CONFIG = f"""[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = {IDENTITY}
[ext]
basicConstraints = critical, CA:false
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
"""


def _keychain() -> tuple[Path, str] | None:
    """The signing keychain and its password, made once. None when it cannot be."""
    import secrets

    chain = SIGNING / "flow-signing.keychain-db"
    secret = SIGNING / "keychain-password"
    if chain.is_file() and secret.is_file():
        return chain, secret.read_text(encoding="utf-8").strip()
    SIGNING.parent.mkdir(parents=True, exist_ok=True)
    SIGNING.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(SIGNING, 0o700)
    password = secrets.token_hex(16)
    p12_pass = secrets.token_hex(16)
    run = lambda *a, input_text=None: subprocess.run(  # noqa: E731
        list(a), input=input_text, text=True, check=True, capture_output=True
    )
    try:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "c.cnf").write_text(CERT_CONFIG, encoding="utf-8")
            run(OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "7300",
                "-keyout", str(t / "k.pem"), "-out", str(t / "c.pem"),
                "-config", str(t / "c.cnf"))
            run(OPENSSL, "pkcs12", "-export", "-inkey", str(t / "k.pem"),
                "-in", str(t / "c.pem"), "-out", str(t / "c.p12"),
                "-passout", "stdin", input_text=f"{p12_pass}\n")
            if chain.exists():
                chain.unlink()
            run("/usr/bin/security", "-i",
                input_text=f"create-keychain -p {shlex.quote(password)} {shlex.quote(str(chain))}\n")
            if chain.exists():
                os.chmod(chain, 0o600)
            security_script = "\n".join([
                f"set-keychain-settings {shlex.quote(str(chain))}",
                f"unlock-keychain -p {shlex.quote(password)} {shlex.quote(str(chain))}",
                (f"import {shlex.quote(str(t / 'c.p12'))} -k {shlex.quote(str(chain))} "
                 f"-P {shlex.quote(p12_pass)} -T /usr/bin/codesign"),
                (f"set-key-partition-list -S apple-tool:,apple: "
                 f"-k {shlex.quote(password)} {shlex.quote(str(chain))}"),
                "",
            ])
            run("/usr/bin/security", "-i", input_text=security_script)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Could not make Flow's signing certificate ({exc}).", file=sys.stderr)
        return None
    tmp_secret = SIGNING / f".keychain-password.{os.getpid()}.tmp"
    fd = os.open(tmp_secret, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(password + "\n")
        os.chmod(tmp_secret, 0o600)
        os.replace(tmp_secret, secret)
    except BaseException:
        tmp_secret.unlink(missing_ok=True)
        raise
    print(f"Made Flow's signing certificate in {SIGNING}. Keep this folder: a new one "
          "means granting the permissions once more.")
    return chain, password


def sign_args() -> list[str]:
    """`codesign` arguments: Flow's own certificate, or ad-hoc when there is none."""
    made = _keychain()
    if made is not None:
        chain, password = made
        cmd = f"unlock-keychain -p {shlex.quote(password)} {shlex.quote(str(chain))}\n"
        unlocked = subprocess.run(["security", "-i"], input=cmd, text=True,
                                  capture_output=True)
        if unlocked.returncode == 0:
            return ["--sign", IDENTITY, "--keychain", str(chain)]
    print("Signing ad-hoc: macOS will treat this build as a new app, and Flow.app will "
          "ask for its permissions again.", file=sys.stderr)
    return ["--sign", "-"]


def build(dest: Path, force: bool) -> bool:
    """Build and install. True when a new launcher was installed."""
    is_default_dest = dest == DEST
    plist = plistlib.dumps(info_plist("0"))
    want = fingerprint(plist)
    have = {}
    if is_default_dest and CONFIG.is_file():
        try:
            have = json.loads(CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            have = {}
    current = (dest / "Contents" / "MacOS" / "Flow").is_file()
    rebuild = force or not current or (is_default_dest and have.get("built") != want)
    if rebuild:
        if current:
            print("Rebuilding Flow.app.")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            app = work / "Flow.app"
            (app / "Contents" / "MacOS").mkdir(parents=True)
            (app / "Contents" / "Resources").mkdir()
            subprocess.run(["xcrun", "swiftc", "-O", "-swift-version", "5", "-o",
                            str(app / "Contents" / "MacOS" / "Flow"), str(SOURCE)],
                           check=True)
            keys_bin = app / "Contents" / "MacOS" / "flow-keys"
            keys = subprocess.run(
                ["xcrun", "swiftc", "-O", "-parse-as-library", "-o",
                 str(keys_bin), str(KEYS_SOURCE)])
            if keys.returncode == 0:
                subprocess.run(
                    ["codesign", "--force", *sign_args(), "--identifier",
                     f"{BUNDLE_ID}.keys", str(keys_bin)], check=True)
                (app / "Contents" / "Resources" / "flow-keys.sha256").write_text(
                    hashlib.sha256(KEYS_SOURCE.read_bytes()).hexdigest() + "\n",
                    encoding="utf-8")
                (app / "Contents" / "Resources" / "flow-keys-bin.sha256").write_text(
                    hashlib.sha256(keys_bin.read_bytes()).hexdigest() + "\n",
                    encoding="utf-8")
            else:
                print("The key helper did not build into Flow.app; Flow will compile it "
                      "on first launch instead.", file=sys.stderr)
            hud_bin = app / "Contents" / "MacOS" / "flow-noca-hud"
            hud = subprocess.run(
                ["xcrun", "swiftc", "-O", "-warnings-as-errors", "-swift-version", "5",
                 "-parse-as-library", "-o", str(hud_bin), str(HUD_SOURCE)])
            if hud.returncode == 0:
                subprocess.run(
                    ["codesign", "--force", *sign_args(), "--identifier",
                     f"{BUNDLE_ID}.noca-hud", str(hud_bin)], check=True)
                (app / "Contents" / "Resources" / "flow-noca-hud.sha256").write_text(
                    hashlib.sha256(HUD_SOURCE.read_bytes()).hexdigest() + "\n",
                    encoding="utf-8")
                (app / "Contents" / "Resources" / "flow-noca-hud-bin.sha256").write_text(
                    hashlib.sha256(hud_bin.read_bytes()).hexdigest() + "\n",
                    encoding="utf-8")
            else:
                print("The NOCA HUD helper did not build into Flow.app; Flow will compile it "
                      "on first use instead.", file=sys.stderr)
            ctrl_bin = app / "Contents" / "MacOS" / "flow-noca-ctrl"
            ctrl = subprocess.run(
                ["xcrun", "swiftc", "-O", "-warnings-as-errors", "-swift-version", "5",
                 "-parse-as-library", "-o", str(ctrl_bin), str(CTRL_SOURCE)])
            if ctrl.returncode == 0:
                subprocess.run(
                    ["codesign", "--force", *sign_args(), "--identifier",
                     f"{BUNDLE_ID}.noca-ctrl", str(ctrl_bin)], check=True)
                (app / "Contents" / "Resources" / "flow-noca-ctrl.sha256").write_text(
                    hashlib.sha256(CTRL_SOURCE.read_bytes()).hexdigest() + "\n",
                    encoding="utf-8")
                (app / "Contents" / "Resources" / "flow-noca-ctrl-bin.sha256").write_text(
                    hashlib.sha256(ctrl_bin.read_bytes()).hexdigest() + "\n",
                    encoding="utf-8")
            else:
                print("The NOCA controller helper did not build into Flow.app; Flow will compile it "
                      "on first use instead.", file=sys.stderr)
            (app / "Contents" / "Info.plist").write_bytes(
                plistlib.dumps(info_plist(version())))
            icns = make_icns(work)
            if icns is not None:
                shutil.copy(icns, app / "Contents" / "Resources" / "Flow.icns")
            subprocess.run(["codesign", "--force", *sign_args(), "--identifier",
                            BUNDLE_ID, str(app)], check=True)
            dest.parent.mkdir(parents=True, exist_ok=True)
            stage_dir = Path(tempfile.mkdtemp(prefix=f".{dest.name}.new.", dir=dest.parent))
            staged = stage_dir / dest.name
            backup = dest.parent / f".{dest.name}.old.{os.getpid()}"
            try:
                shutil.copytree(app, staged, symlinks=True)
                if backup.is_symlink():
                    backup.unlink()
                elif backup.exists():
                    shutil.rmtree(backup)
                moved_old = False
                if dest.is_symlink():
                    dest.unlink()
                elif dest.exists():
                    os.replace(dest, backup)
                    moved_old = True
                try:
                    os.replace(staged, dest)
                except BaseException:
                    if moved_old and not dest.exists() and backup.exists():
                        os.replace(backup, dest)
                    raise
                if moved_old and backup.exists():
                    shutil.rmtree(backup, ignore_errors=True)
            finally:
                if stage_dir.exists():
                    shutil.rmtree(stage_dir, ignore_errors=True)
        print(f"Installed {dest}")
    else:
        print(f"Flow.app is up to date at {dest} (permissions kept)")
    if is_default_dest:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"repo": str(REPO), "built": want}, indent=2) + "\n"
        tmp_cfg = CONFIG.with_name(f".{CONFIG.name}.{os.getpid()}.tmp")
        fd = os.open(tmp_cfg, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
        except BaseException:
            tmp_cfg.unlink(missing_ok=True)
            raise
        os.replace(tmp_cfg, CONFIG)
    return rebuild


def main(argv: list[str] | None = None) -> int:
    if sys.platform != "darwin":
        print("Flow.app is built on a Mac.", file=sys.stderr)
        return 1
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--force", action="store_true", help="rebuild even if unchanged")
    ap.add_argument("--open", action="store_true", help="open Flow.app when done")
    ap.add_argument("--dest", type=Path, default=DEST, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    # Flow.app always launches this interpreter, even if a different Python built it.
    env_dir = REPO / ".venv"
    python = env_dir / "bin" / "python"
    if not python.is_file() or subprocess.run(
        [str(python), "-c", "from av import AudioFrame; from flow.parakeet import runtime_installed; "
         "raise SystemExit(not runtime_installed()[0])"], cwd=REPO,
    ).returncode:
        subprocess.run(
            [os.environ.get("UV") or "uv", "sync", "--locked", "--inexact"],
            cwd=REPO, env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(env_dir)}, check=True,
        )
    build(args.dest, args.force)
    if args.open:
        subprocess.run(["open", str(args.dest)], check=False)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(REPO))
    raise SystemExit(main())
