# -*- mode: python ; coding: utf-8 -*-
"""What the Windows bundle needs, and why each line of it is here.

A spec file is a measurement of a dependency tree, not a scratch artifact — every entry
below is something the bundle was observed to need, so it is committed and it explains
itself. Built with:

    uv run --locked --extra voice --extra edge --extra parakeet --group build pyinstaller --noconfirm packaging/flow.spec

A dependency group rather than a dependency: PyInstaller is a build tool and never enters
the venv Flow runs in unless `--group build` asks for it, which is the same argument
`pyproject.toml` makes for hatchling. A group rather than `--with`, because `--with`
resolved PyInstaller outside uv.lock on every run; the group is lock-pinned and
hash-verified. R16's three runtime dependencies are unchanged by anything in this file.

**onedir, never onefile.** A onefile exe unpacks itself into a temp directory on every
launch — a cost paid at every start for a download that is the same size — and it is the
shape antivirus heuristics are most suspicious of, which matters for an unsigned build
that already asks the user past SmartScreen once. A zip of a onedir tree is the same
download with neither cost.

**The models are not in here.** `base.en` (141 MiB) and `small.en` (464 MiB) download to
the Hugging Face cache on first decode, exactly as they do for a dev install, and the
startup line names the path. Bundling them would quadruple the download and freeze two
files that are meant to be swappable with `--model`.
"""

import os
import sys

from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_submodules,
    copy_metadata,
)

# Measured, not assumed: `collect_all("ctranslate2")` put a second copy of the 57 MB
# `ctranslate2.dll` under `_internal/ctranslate2/` beside the one PyInstaller's own
# dependency scan of `_ext.pyd` already places at `_internal/`. 114 MB for one engine.
# So faster_whisper gets `collect_all` (it has data files to carry) and ctranslate2 is
# left to the scan, which is what actually resolves the DLL at runtime — the launch
# check below the build is what says that is true rather than plausible.

ROOT = os.path.dirname(SPECPATH)  # noqa: F821 — PyInstaller injects SPECPATH
sys.path.insert(0, ROOT)

datas = []
# A release builder may supply the same public desktop client as the Mac build.
client = os.environ.get("FLOW_GOOGLE_DESKTOP_FILE")
if client:
    if os.path.basename(client) != "google-desktop.json":
        raise ValueError("Name the desktop client file google-desktop.json")
    datas.append((client, "flow"))
binaries = []
hiddenimports = collect_submodules("flow")

# `faster_whisper` carries data files nothing imports — its tokenizer config, and the
# VAD asset it ships whether or not anything uses it — so an import scan alone leaves
# the package half-built.
fw_datas, fw_binaries, fw_hidden = collect_all("faster_whisper")
datas += fw_datas
binaries += fw_binaries
hiddenimports += fw_hidden

# `sounddevice` is a CFFI wrapper around a PortAudio DLL that ships in a *separate*
# top-level package, `_sounddevice_data`, which nothing imports by name — so it is
# invisible to import analysis and its absence is not an ImportError but a bundle with
# no microphone at all.
datas += collect_data_files("_sounddevice_data")
_sd_datas, _sd_binaries, _sd_hidden = collect_all("sounddevice")
datas += _sd_datas
binaries += _sd_binaries
hiddenimports += _sd_hidden

# The two voice engines Flow Home's Better voices card offers (decisions.md 2026-09-23,
# "Better voices from Flow Home"). A frozen download cannot install anything into itself,
# so it carries both — release.yml syncs the `voice` and `edge` extras before building.
# Both are imported lazily (`flow/piper.py`, `flow/edge.py`), which an import scan cannot
# see, and Piper carries espeak-ng's data and its bridge beside its modules; `collect_all`
# takes all three. Skipped when absent, so a local build without the extras still builds
# — and says on its Models page that this download cannot add them.
import importlib.util as _util  # noqa: E402

#: Data files `collect_all` would take that no voice Flow offers ever opens. Piper's Hebrew
#: diacritization model is loaded only by a voice whose `phoneme_type` is Hebrew
#: (`PiperVoice.phonemize`, piper-tts 1.6), and Flow's voices are English. It was 18.9 MB
#: of v0.6.0's 161 MB zip (docs/architecture.md, "Where a release comes from"). Its modules
#: stay, so nothing that imports them breaks; only a Hebrew voice would miss the file.
UNUSED_DATA = {"nakdimon.onnx"}

for _pkg in ("piper", "edge_tts"):
    if _util.find_spec(_pkg) is not None:
        _d, _b, _h = collect_all(_pkg)
        datas += [(src, dest) for src, dest in _d
                  if os.path.basename(src) not in UNUSED_DATA]
        binaries += _b
        hiddenimports += _h

# PyInstaller collects modules, not distributions, so a frozen bundle carries no
# `.dist-info` unless it is asked for one — and `flow --version` is
# `importlib.metadata.version("flow")` (see `flow/version.py`). Without this the exe
# answers "no package metadata", which is the wrong copy to be unable to identify: the
# zip is what a stranger downloads, the download link always serves the newest one, and
# the exe is the only thing that can tell them which one they got. Resolved at build
# time against the installed project, so a build environment with no `flow` installed
# fails here rather than shipping a bundle that cannot name itself.
datas += copy_metadata("flow")
for _pkg in ("onnx-asr", "onnxruntime"):
    datas += copy_metadata(_pkg)
hiddenimports += collect_submodules("onnx_asr")
datas += collect_data_files("onnx_asr")  # Mel filter banks loaded on the first model load.

# Files Flow reads off its own package directory at runtime rather than imports: the IBM
# Plex faces both pills draw with and Flow Home's page serves, and Flow Home's page itself
# (`flow/home/server.py` serves a fixed list of files from there). `collect_submodules`
# finds modules only, so without these the bundle carries neither.
datas += [
    (os.path.join(ROOT, "flow", "assets", "fonts"), os.path.join("flow", "assets", "fonts")),
    (os.path.join(ROOT, "flow", "home", "static"), os.path.join("flow", "home", "static")),
    # Flow's icon, read at runtime by the tray, the pill's windows and Flow Home.
    (os.path.join(ROOT, "flow", "assets", "flow.ico"), os.path.join("flow", "assets")),
    (os.path.join(ROOT, "flow", "assets", "flow.svg"), os.path.join("flow", "assets")),
]

a = Analysis(  # noqa: F821
    [os.path.join(SPECPATH, "entrypoint.py")],  # noqa: F821
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,  # onedir: everything else lands beside the exe
    name="flow",
    # The same icon the tray and the windows wear (decisions.md 2026-09-23), so the .exe
    # in Explorer and on the taskbar is recognisably the thing on screen.
    icon=os.path.join(ROOT, "flow", "assets", "flow.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX is refused deliberately. It is the single strongest heuristic signal to a
    # Windows AV engine, and this build is already unsigned — buying a smaller download
    # with a higher chance of being quarantined is the wrong trade for the first thing
    # a stranger runs.
    upx=False,
    # A console, because Flow's startup lines *are* its diagnostics: which CLI it found,
    # which models, where the trace is, which hotkeys registered. The README tells people
    # to read them first when something is not working, so they need somewhere to appear.
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# Start menu users get a windowed launcher. Both entry points share the same
# Python archive and installed libraries.
desktop = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Flow Desktop",
    icon=os.path.join(ROOT, "flow", "assets", "flow.ico"),
    console=False,
    upx=False,
)

coll = COLLECT(  # noqa: F821
    exe,
    desktop,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="flow",
)
