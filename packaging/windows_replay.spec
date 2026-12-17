"""CI only. Build the normal package, then a sibling launcher outside COLLECT."""
from pathlib import Path

spec = Path(SPECPATH) / "flow.spec"
exec(compile(spec.read_bytes(), str(spec), "exec"))

# Same PYZ, runtime hooks, and installed _internal. Replace only entrypoint.py.
assert Path(a.scripts[-1][1]).name == "entrypoint.py"
driver = str(Path(ROOT) / "scripts" / "windows_replay.py")
EXE(pyz, a.scripts[:-1] + [("windows_replay", driver, "PYSOURCE")], [],
    exclude_binaries=True, name="replay", console=True, upx=False)
