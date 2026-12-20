"""CI only. Build the normal package, then a sibling launcher outside COLLECT."""
from pathlib import Path

spec = Path(SPECPATH) / "flow.spec"
exec(compile(spec.read_bytes(), str(spec), "exec"))

# Same PYZ, runtime hooks, and installed _internal. Replace only entrypoint.py.
entry = [s for s in a.scripts if Path(s[1]).name == "entrypoint.py"]
assert len(entry) == 1, f"expected one entrypoint.py in {a.scripts}"
kept = [s for s in a.scripts if Path(s[1]).name != "entrypoint.py"]
driver = str(Path(ROOT) / "scripts" / "windows_replay.py")
EXE(pyz, kept + [("windows_replay", driver, "PYSOURCE")], [],
    exclude_binaries=True, name="replay", console=True, upx=False)
