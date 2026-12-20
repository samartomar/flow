"""The trace must never become a transcript.

A voice app's log is the one log that can quietly turn into a record of everything
somebody dictated, and that is worse than having no diagnostics at all. So the central
test here is not "does it record the right things" but "can the user's words get in" —
driven by pushing one sentinel string through every path a session has and then reading
the whole file back looking for it.

The second question is size. A trace that grows without limit is the same defect as an
unbounded queue, one file away.
"""

import json
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow.audio import BLOCK  # noqa: E402
from flow.diag import FIELDS, NEVER, REFUSED, Diag, NullDiag  # noqa: E402
from flow.session import CONVERSE, Session  # noqa: E402

LOUD = np.full(BLOCK, 0.2, dtype=np.float32)

#: One improbable string, put everywhere the user's words can reach: what they said,
#: what was drafted, what a rewrite returned, what the CLI answered, what they taught
#: it, and what the transcriber invented. If any path writes content, this comes out.
SENTINEL = "zarquon-flimflam-93471"


class SentinelAsr:
    def __init__(self) -> None:
        self.calls = 0

    def load(self, final=None) -> None: ...

    def text(self, audio, *, final=False, hotwords="") -> str:
        self.calls += 1
        return f"{SENTINEL} the deploy failed" if final else SENTINEL


class ConfidentAsr(SentinelAsr):
    """A transcriber that reports how well it heard, shaped like the real one.

    The reading is produced *by a decode* and drained by the reader, so a fake that
    simply returned a constant would not catch a caller reading it at the wrong moment.
    """

    def __init__(self, score: float | None = -0.87) -> None:
        super().__init__()
        self.score = score
        self._pending = score
        self.drained = 0

    def text(self, audio, *, final=False, hotwords="") -> str:
        self._pending = self.score
        return super().text(audio, final=final, hotwords=hotwords)

    def take_confidence(self):
        self.drained += 1
        out, self._pending = self._pending, None
        return out


class SentinelMic:
    def __init__(self) -> None:
        self._blocks: list[np.ndarray] = []
        self.level_db = -60.0
        self.dropped = 0
        self.device_name = f"{SENTINEL} Microphone"

    def start(self) -> None: ...

    def stop(self) -> None: ...

    @property
    def active(self) -> bool:
        return True

    def restart(self) -> None: ...

    def drain(self) -> list[np.ndarray]:
        out, self._blocks = self._blocks, []
        return out


class SentinelSpeaker:
    def __init__(self) -> None:
        self.speaking = False
        self.said: list[str] = []

    def say(self, text: str) -> bool:
        self.said.append(text)
        self.speaking = True
        return True

    def stop(self) -> None:
        self.speaking = False


class Temp(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "diag.jsonl"

    def lines(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(ln) for ln in
                self.path.read_text(encoding="utf-8").splitlines() if ln.strip()]


class TestTheWordsCannotGetIn(Temp):
    def test_submission_source_and_access_survive_disk_recording(self):
        diag = Diag(self.path)
        diag.write("ask_mic", effect="submitted", source="voice", op=5)
        diag.write("ask", op=5, project=True, access="plan")
        submitted, ask = self.lines()
        self.assertEqual(submitted["source"], "voice")
        self.assertEqual(submitted["op"], ask["op"])
        self.assertTrue(ask["project"])
        self.assertEqual(ask["access"], "plan")

    def drive(self) -> str:
        """Run one sentinel through every path a session has, and return the file."""
        diag = Diag(self.path)
        # A transcriber that reports a confidence, so the sweep exercises the field
        # added for it rather than walking past a `None`.
        asr, mic = ConfidentAsr(), SentinelMic()
        s = Session(asr=asr, mic=mic, diag=diag, speaker=SentinelSpeaker())
        s.start()

        # Speech, decoded to the sentinel, routed, appended.
        for _ in range(8):
            mic._blocks.append(LOUD)
        s.tick()
        for _ in range(20):
            mic._blocks.append(np.zeros(BLOCK, dtype=np.float32))
        s.wait_idle(timeout=5.0)

        # A local correction, which is also what the profile learns from.
        s.draft.set(f"{SENTINEL} needs a rewrite")
        s._route(f"change {SENTINEL} to {SENTINEL}-two")

        # A rewrite, and a rewrite that fails.
        with mock.patch("flow.session.refine",
                        return_value=(f"{SENTINEL} revised", "codex")):
            s._start_refine(f"make it {SENTINEL}")
            s.wait_idle(timeout=5.0)
        with mock.patch("flow.session.refine",
                        return_value=(None, f"codex exited 1: {SENTINEL} not found")):
            s._start_refine(f"make it {SENTINEL} again")
            s.wait_idle(timeout=5.0)

        # A question and its answer, spoken aloud.
        s.toggle_mode(to=CONVERSE)
        self.assertEqual(s.mode, CONVERSE)
        s.draft.set(f"what is {SENTINEL}")
        with mock.patch("flow.session.ask", return_value=(f"{SENTINEL} is a word", "codex")):
            s.send()
            s.wait_idle(timeout=5.0)

        # An overflow, a device restart, and a stale rewrite discarded.
        mic.dropped = 40
        s.tick()
        s.draft.set(f"{SENTINEL} again")
        with s._refine_lock:
            s._refine_op = 999
            s._refine_result = (999, -1, (f"{SENTINEL} stale", "codex"), ())
        s.pump_results()

        s.close()
        return self.path.read_text(encoding="utf-8")

    def test_the_sentinel_never_reaches_the_file(self):
        body = self.drive()
        self.assertNotIn(SENTINEL, body)

    def test_and_the_file_is_not_empty_which_would_prove_nothing(self):
        # A trace that recorded nothing would pass the test above for the wrong reason.
        self.drive()
        kinds = {r["kind"] for r in self.lines()}
        for expected in ("state", "decode", "route", "refine", "ask", "overflow"):
            self.assertIn(expected, kinds)

    def test_every_key_written_is_one_that_was_agreed(self):
        self.drive()
        for record in self.lines():
            for key in record:
                self.assertIn(key, FIELDS, f"{key} was written but is not allowed")

    def test_nothing_was_quietly_refused_either(self):
        # A REFUSED marker means a caller passed something that is not a token, which
        # is a defect in the caller even though the guard held.
        self.drive()
        for record in self.lines():
            self.assertNotIn(REFUSED, record.values(), f"a value was refused: {record}")


class TestHowWellItHeardReachesTheTrace(Temp):
    """Instrument only — nothing reads this to make a decision.

    `take_confidence()` has existed since the guardrail work and is consumed by
    `calibrate.py` and `guardrail_bench.py`; on the live path the router chose between a
    local edit and a ~7 s CLI call without ever seeing it. The gate that would have used
    it was declined for want of a real distribution, which is the thing this produces.
    """

    def spoken_route(self, asr) -> list[dict]:
        """Mic → decode → route, so what is asserted is the whole chain."""
        mic = SentinelMic()
        s = Session(asr=asr, mic=mic, diag=Diag(self.path))
        s.start()
        for _ in range(8):
            mic._blocks.append(LOUD)
        s.tick()
        for _ in range(20):
            mic._blocks.append(np.zeros(BLOCK, dtype=np.float32))
        s.wait_idle(timeout=5.0)
        s.close()
        return [r for r in self.lines() if r["kind"] == "route"]

    def test_the_route_record_carries_it(self):
        records = self.spoken_route(ConfidentAsr())
        self.assertEqual(len(records), 1)
        self.assertIn("confidence", records[0], "the router's own record does not say")
        self.assertEqual(records[0]["confidence"], -0.87)

    def test_the_field_is_named_on_the_allow_list(self):
        # The allow-list is the load-bearing half of the guard. A numeric value passes
        # the token regex on its own, so a field arriving unnamed would be written
        # anyway — which is the exact failure item 9 was built to prevent.
        self.assertIn("confidence", FIELDS)

    def test_a_transcriber_that_cannot_say_does_not_break_the_route(self):
        # Every fake in `test_session.py` predates the method, and so does any
        # Transcriber somebody swaps in. Unknown is a legitimate answer.
        records = self.spoken_route(SentinelAsr())
        self.assertEqual(len(records), 1)
        self.assertIsNone(records[0].get("confidence"))

    def test_a_decode_that_reported_nothing_records_unknown_not_confident(self):
        # None must never be read as a good score. It is written as null rather than
        # omitted so the distribution this exists to produce can count the gaps.
        records = self.spoken_route(ConfidentAsr(score=None))
        self.assertEqual(len(records), 1)
        self.assertIsNone(records[0]["confidence"])

    def test_the_worker_drains_it_beside_the_text_it_belongs_to(self):
        # Draining in the pump instead would read whatever the *next* decode left
        # behind: `take_confidence` clears as it reads, and the decode thread does not
        # wait for the UI thread.
        from flow.session import DecodeWorker

        asr = ConfidentAsr()
        w = DecodeWorker(asr)
        w.submit_final(LOUD)
        deadline = time.perf_counter() + 5.0
        out: list = []
        while not out and time.perf_counter() < deadline:
            out = w.results()
        w.close()
        # The fifth field is the utterance record CAP-01 added; this submits bare audio,
        # so it is None and the confidence question is unaffected.
        self.assertEqual([(k, c) for k, _t, _ms, c, _u, *_ in out], [("final", -0.87)])
        self.assertEqual(asr.drained, 1)

    def test_a_confidence_that_is_not_a_number_is_refused_not_written(self):
        # The belt under the allow-list. A Transcriber returning text here would be a
        # defect in that class, and the trace has to survive one.
        d = Diag(self.path)
        d.write("route", route="local", confidence="I heard every word of that")
        self.assertEqual(self.lines()[0]["confidence"], REFUSED)


class TestTheGuard(Temp):
    def test_a_field_nobody_agreed_to_is_dropped_and_counted(self):
        d = Diag(self.path)
        d.write("test", draft="the user's words")
        self.assertEqual(d.rejected, 1)
        self.assertEqual(self.lines()[0], {"t": mock.ANY, "kind": "test"})

    def test_a_sentence_in_an_allowed_field_is_still_refused(self):
        # The allow-list is about provenance; this is the belt underneath it.
        d = Diag(self.path)
        d.write("test", reason="the deploy failed again this morning")
        self.assertEqual(self.lines()[0]["reason"], REFUSED)

    def test_the_records_own_fields_cannot_be_overwritten(self):
        d = Diag(self.path)
        d.write("test", **{"kind": "something-else"})
        self.assertEqual(self.lines()[0]["kind"], "test")
        self.assertEqual(d.rejected, 1)

    def test_the_words_are_named_and_kept_off_the_allow_list(self):
        self.assertFalse(FIELDS & NEVER)

    def test_numbers_and_booleans_go_through_untouched(self):
        d = Diag(self.path)
        d.write("test", ms=1234, ok=True, op=7, provider=None)
        self.assertEqual(
            {k: v for k, v in self.lines()[0].items() if k != "t"},
            {"kind": "test", "ms": 1234, "ok": True, "op": 7, "provider": None},
        )

    def test_an_unwritable_path_is_not_a_crash(self):
        # A diagnostics writer that can raise takes the app down with it.
        Diag(self.dir / "no" / "such" / "dir" / "x.jsonl").write("test", ms=1)


class TestItStaysBounded(Temp):
    def test_it_rotates_once_and_stops_growing(self):
        d = Diag(self.path, max_bytes=2_000)
        for i in range(2_000):
            d.write("test", n=i, ms=i, op=i, chars=i)
        live = self.path.stat().st_size
        backup = self.path.with_suffix(".jsonl.1").stat().st_size
        self.assertLessEqual(live, 2_000)
        self.assertLessEqual(backup, 2_000)
        self.assertEqual(len(list(self.dir.iterdir())), 2, "a log directory appeared")

    def test_the_newest_records_are_the_ones_kept(self):
        # Rotating the wrong way round would keep the beginning of a long session and
        # throw away the part containing whatever just went wrong.
        d = Diag(self.path, max_bytes=2_000)
        for i in range(2_000):
            d.write("test", n=i)
        self.assertEqual(self.lines()[-1]["n"], 1_999)


class TestTracingIsSomethingTheAppTurnsOn(unittest.TestCase):
    def test_a_session_traces_nothing_by_default(self):
        # The tests build sessions in their hundreds. A default that wrote to
        # `~/.flow/diag.jsonl` would fill the real user's trace with runs that were
        # never theirs — which is exactly what the first version of this did.
        s = Session(asr=SentinelAsr(), mic=SentinelMic())
        self.addCleanup(s.close)
        self.assertIsInstance(s.diag, NullDiag)
        self.assertIsNone(s.diag.path)


if __name__ == "__main__":
    unittest.main()


class TestWhatProducedAMeasurement(Temp):
    """Half the numbers in the architecture doc are latencies and error rates, and
    every one belongs to a build. A ctranslate2 release changes the arithmetic and a
    model revision changes the weights; neither announces itself, so a result six
    months old could only be compared to a fresh one by hoping."""

    def record(self) -> dict:
        from flow.diag import record_identity

        diag = Diag(self.path)
        record_identity(diag)
        return {r["component"]: r["version"] for r in self.lines()}

    def test_the_packages_that_decide_the_numbers_are_named(self):
        got = self.record()
        for component in ("onnx-asr", "onnxruntime", "av", "numpy", "python", "os"):
            self.assertIn(component, got)
            self.assertTrue(got[component], f"{component} recorded empty")

    def test_the_os_is_a_token_that_survives_the_redaction_guard_on_a_mac_too(self):
        # A Mac's `platform.version()` is the Darwin kernel banner, which `_TOKEN` refuses.
        from flow.diag import _os_version, chip

        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch("platform.mac_ver", return_value=("27.2.1", ("", "", ""), "arm64")):
            self.assertEqual(_os_version(), "macos-27.2.1")
        if sys.platform == "darwin":
            got = self.record()
            self.assertTrue(got["os"].startswith("macos-"), got["os"])
            # A CI runner's VM may name no chip; then the record carries none.
            self.assertEqual(got.get("chip") or "", chip())
            self.assertNotIn("<refused>", got.values())

    def test_no_chip_is_recorded_off_a_mac(self):
        from flow.diag import chip

        with mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(chip(), "")

    def test_an_absent_package_is_recorded_as_absent_rather_than_omitted(self):
        # A missing line reads as "nobody looked". This has to read as "it was not here".
        from flow.diag import _packages

        with mock.patch("importlib.metadata.version", side_effect=Exception("nope")):
            self.assertTrue(all(v == "absent" for _n, v in _packages()))

    @unittest.skipUnless(sys.platform == "win32", "Windows-only: the PowerShell speech host")
    def test_every_value_survives_the_redaction_guard(self):
        # Versions and hashes are tokens; a path or a banner line would not be, and
        # would land in the file as <refused> instead.
        for version in self.record().values():
            self.assertNotEqual(version, REFUSED)

    def test_parakeet_adds_its_own_build(self):
        from flow.diag import record_identity

        diag = Diag(self.path)
        record_identity(diag, extra=[("engine", "parakeet-gpu"),
                                     ("parakeet.cpp", "v0.5.0-cuda")])
        got = {r["component"]: r["version"] for r in self.lines()}
        self.assertEqual(got["engine"], "parakeet-gpu")
        self.assertEqual(got["parakeet.cpp"], "v0.5.0-cuda")
        self.assertIn("python", got)  # appended to, not instead of

    def test_a_broken_probe_cannot_stop_the_app_starting(self):
        from flow.diag import record_identity

        with mock.patch("flow.diag.identity", side_effect=OSError("no")):
            record_identity(Diag(self.path))
        self.assertEqual(self.lines(), [])


class TestVersionProbesRunAResolvedPath(unittest.TestCase):
    """CLI-01, one process further out than anybody was looking.

    `identity()` labels a measurement, so it is the least suspicious code in the repo —
    and it starts `codex --version` and `claude --version` on a profiled startup thread,
    which means a diagnostic nobody reads was the earliest thing in the app to hand a bare
    name to `CreateProcess`. It runs before a single word has been dictated.
    """

    def test_the_probe_launches_an_absolute_path(self):
        from flow import diag as diag_mod

        with mock.patch.object(diag_mod, "_resolved_cli",
                               return_value="C:\\tools\\codex.EXE"), \
                mock.patch("subprocess.run") as ran:
            ran.return_value = mock.Mock(stdout="codex 1.2.3", stderr="")
            diag_mod._cli_version("codex")
        argv = ran.call_args.args[0]
        self.assertEqual(argv, ["C:\\tools\\codex.EXE", "--version"])

    def test_an_unresolvable_cli_is_not_probed_at_all(self):
        # Previously a bare name went to `Popen` and the OSError was swallowed into "".
        # The answer is the same string; what changed is that no process is started, so
        # there is no search for a workspace copy to win.
        from flow import diag as diag_mod

        with mock.patch.object(diag_mod, "_resolved_cli", return_value=None), \
                mock.patch("subprocess.run") as ran:
            self.assertEqual(diag_mod._cli_version("nosuchtool"), "")
        ran.assert_not_called()

    def test_it_asks_the_one_resolver_rather_than_its_own(self):
        # The point of the shared `refine.resolve` is that a second resolver cannot appear
        # without somebody noticing. This is the check that notices.
        from flow import diag as diag_mod
        from flow import refine as refine_mod

        with mock.patch.object(refine_mod, "resolve",
                               return_value="C:\\tools\\claude.EXE") as resolved:
            self.assertEqual(diag_mod._resolved_cli("claude"), "C:\\tools\\claude.EXE")
        self.assertEqual(resolved.call_args.args[0].name, "claude")

    def test_a_name_no_entry_claims_resolves_to_nothing(self):
        from flow import diag as diag_mod

        self.assertIsNone(diag_mod._resolved_cli("definitely-not-a-cli"))


class TestDiagHardeningAndPerf(Temp):
    def test_safe_rejects_non_finite_floats_and_trailing_newlines(self):
        d = Diag(self.path)
        d.write("test\n", ms=float("nan"), confidence=float("inf"), reason="ok\n")
        row = self.lines()[0]
        self.assertEqual(row["kind"], REFUSED)
        self.assertEqual(row["ms"], REFUSED)
        self.assertEqual(row["confidence"], REFUSED)
        self.assertEqual(row["reason"], REFUSED)

    def test_close_prevents_late_writes_from_touching_disk(self):
        d = Diag(self.path, background=True)
        d.write("test", ms=1)
        d.close()
        before = self.path.read_text(encoding="utf-8") if self.path.exists() else ""
        with mock.patch.object(d, "_append_batch") as append:
            d.write("test", ms=2)
        append.assert_not_called()
        after = self.path.read_text(encoding="utf-8") if self.path.exists() else ""
        self.assertEqual(before, after)

    def test_permissions_and_symlink_refusal(self):
        import os

        private_dir = self.dir / ".flow"
        trace = private_dir / "diag.jsonl"
        Diag(trace).write("test", ms=1)
        if os.name == "posix":
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            self.assertEqual(trace.stat().st_mode & 0o777, 0o600)
            target = self.dir / "victim.txt"
            target.write_text("keep", encoding="utf-8")
            link = self.dir / "link.jsonl"
            link.symlink_to(target)
            d = Diag(link)
            d.write("test", ms=1)
            self.assertEqual(target.read_text(encoding="utf-8"), "keep")
            self.assertTrue(d.error)

    def test_chip_is_cached_on_mac(self):
        from flow import diag as diag_mod

        diag_mod._CHIP_CACHE = None
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch("subprocess.run", return_value=mock.Mock(stdout="Apple M5 Pro\n")) as run:
            self.assertEqual(diag_mod.chip(), "Apple-M5-Pro")
            self.assertEqual(diag_mod.chip(), "Apple-M5-Pro")
        run.assert_called_once()
        diag_mod._CHIP_CACHE = None
