"""A number in `.bench/` belongs to a build, and until now none of them said which.

Section 9 tracks `.bench/` results in git because "a measurement taken at a moment cannot
be re-taken" — and every one of those numbers is a word error rate or a latency produced
by a particular ctranslate2 release against a particular set of model weights, neither of
which announces itself. Item 10 put that identity in the app's diag trace, which on this
machine does not exist; so the pinning decision's own reopen condition — a revision hash
that changed between two runs — could not be checked from the results themselves.

The awkward part is that provenance contains a date, and item 14 verified a grammar
change by showing two consecutive `command_bench.py` outputs were **byte-identical**.
That idiom has to survive, so everything provenance goes under one key and a comparison
diffs around it.
"""

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow.diag import BENCH_KEY, bench_identity  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"

#: Every script under `scripts/` that writes a *measurement*. Confirmed by grepping for
#: json writers rather than by trusting a list: `gate_bench`, `rescue_bench`, `asr_bench`
#: and `polish_check` are all here and were all missing from the first list drawn up.
WRITERS = (
    "accent_bench.py", "asr_bench.py", "cold_start.py", "command_bench.py",
    "gate_bench.py", "guardrail_bench.py", "lexicon_bench.py", "live_check.py",
    "parakeet_bench.py", "parakeet_landing.py", "polish_check.py", "rescue_bench.py",
    "trigger_bias_bench.py",
)

#: Deliberately not on that list. These write a manifest of the *data* a benchmark reads
#: — which clips were downloaded, which recordings were ingested — and a manifest is an
#: input, not a result. Capture plans/runs likewise record visual evidence and review
#: status rather than a number a model produced, so there is no model revision to explain.
MANIFESTS = ("fetch_accent_data.py", "ingest_recordings.py", "reference_shots.py")

#: Not a result either: `build_mac_app.py` writes ~/.flow/flow-app.json, where Flow.app
#: finds the repository (docs/mac-app-plan.md). Configuration, with no number in it.
CONFIGS = ("build_mac_app.py",)


class TestEveryBenchResultNamesWhatProducedIt(unittest.TestCase):
    def test_each_writer_puts_an_identity_block_in_its_payload(self):
        # Two shapes, because `asr_bench` merges into a file that already exists and
        # assigns the key rather than writing a fresh dict literal.
        written = re.compile(rf'"{BENCH_KEY}"\s*(?:\]\s*=|:)\s*bench_identity\(')
        for name in WRITERS:
            body = (SCRIPTS / name).read_text(encoding="utf-8")
            with self.subTest(script=name):
                # `assertTrue`, not `assertRegex`: a failed `assertRegex` prints the
                # whole haystack, and the haystack here is a 400-line script.
                shared = name in ("parakeet_bench.py", "parakeet_landing.py")
                assigned = (f'"{BENCH_KEY}": parakeet_identity(' in body
                            or ('identity = parakeet_identity(' in body
                                and f'"{BENCH_KEY}": identity' in body))
                self.assertTrue(written.search(body) is not None or shared and assigned,
                                f"{name} writes a result with no provenance in it")

    def test_and_imports_it_rather_than_reimplementing_the_resolver(self):
        # The hash comes from the local HF cache's own `refs/main`, and two copies of
        # that walk would be two things to keep true.
        for name in WRITERS:
            body = (SCRIPTS / name).read_text(encoding="utf-8")
            with self.subTest(script=name):
                if name == "parakeet_landing.py":
                    self.assertRegex(body, r"from scripts\.parakeet_bench import \(")
                    self.assertIn("    parakeet_identity,", body)
                else:
                    self.assertRegex(body, r"from flow\.diag import [^\n]*bench_identity")

    def test_a_new_json_writer_cannot_slip_in_without_one(self):
        # The check that catches the *next* person: any script writing a json result
        # is either on the list above or is a data manifest, and nothing else.
        writes = {
            p.name for p in SCRIPTS.glob("*.py")
            if re.search(r"write_text\(\s*\n?\s*(json\.dumps|$)|json\.dumps\(",
                         p.read_text(encoding="utf-8"))
        }
        unexplained = writes - set(WRITERS) - set(MANIFESTS) - set(CONFIGS)
        self.assertEqual(unexplained, set(),
                         "a script writes json and is neither a bench nor a manifest")


class TestTheBlockItself(unittest.TestCase):
    def test_it_resolves_real_values_on_this_machine(self):
        block = bench_identity(models=("base.en",))
        self.assertRegex(block["faster-whisper"], r"^\d+\.\d+")
        self.assertRegex(block["ctranslate2"], r"^\d+\.\d+")
        self.assertRegex(block["date"], r"^\d{4}-\d{2}-\d{2}$")
        # The revision is the one part of this block that is a fact about the *cache*
        # rather than about the installation, and a machine that has never decoded has
        # no cache to read — a clean CI runner is exactly that machine. Skipped there
        # rather than failed, and skipped loudly: the sibling test below owns the cold
        # case, and asserting "uncached" here would quietly stop checking the hash on
        # the machine where a hash exists, which is the whole reason the block is
        # recorded (docs/decisions.md, model revision pinning).
        revision = block["models"]["base.en"]
        if revision == "uncached":
            self.skipTest("base.en is not in this machine's HF cache — nothing to hash")
        self.assertRegex(revision, r"^[0-9a-f]{8,}$")

    def test_a_model_that_is_not_cached_says_so_instead_of_lying(self):
        block = bench_identity(models=("no-such-model-anywhere",))
        self.assertEqual(block["models"]["no-such-model-anywhere"], "uncached")

    def test_the_repo_comes_from_the_library_not_from_a_prefix_guess(self):
        # `Systran/faster-whisper-<name>` holds for the .en tiers and for nothing else
        # that matters now. Guessing it made `large-v3-turbo` — the GPU default — record
        # "uncached" forever, which is the one value provenance must not silently take.
        from flow.diag import _hf_repo

        self.assertEqual(_hf_repo("large-v3-turbo"),
                         "mobiuslabsgmbh/faster-whisper-large-v3-turbo")
        self.assertEqual(_hf_repo("distil-large-v3"),
                         "Systran/faster-distil-whisper-large-v3")
        self.assertEqual(_hf_repo("small.en"), "Systran/faster-whisper-small.en")

    def test_an_explicit_repo_id_is_left_alone(self):
        # `--model` takes any CTranslate2 repo, and prefixing one would break a name
        # that was already correct.
        from flow.diag import _hf_repo

        self.assertEqual(_hf_repo("org/my-ct2-model"), "org/my-ct2-model")

    def test_an_unknown_short_name_still_resolves_to_something(self):
        # It has to produce a path so the caller can miss and say "uncached", rather
        # than raising inside a block that is written on a best-effort basis.
        from flow.diag import _hf_repo

        self.assertEqual(_hf_repo("not-a-model"), "Systran/faster-whisper-not-a-model")

    def test_the_gpu_default_resolves_on_this_machine(self):
        # The point of the fix, asserted against the cache rather than the mapping: a
        # correct repo id that still misses the cache would record "uncached" just the
        # same. Skipped, not failed, on a machine that has never decoded with it.
        from flow.asr import CUDA_MODEL

        revision = bench_identity(models=(CUDA_MODEL,))["models"][CUDA_MODEL]
        if revision == "uncached":
            self.skipTest(f"{CUDA_MODEL} is not in this machine's HF cache")
        self.assertRegex(revision, r"^[0-9a-f]{8,}$")

    def test_the_device_is_named_only_when_the_caller_knows_it(self):
        # Same rule as `clis`: absent beats guessed. A bench that did not track which
        # device it ran on must not have one invented for it.
        self.assertNotIn("device", bench_identity())
        self.assertEqual(bench_identity(device="cuda")["device"], "cuda")

    def test_a_cli_is_named_only_when_it_is_asked_for(self):
        # Each costs a process start, and most benches never touch a CLI.
        self.assertNotIn("clis", bench_identity())
        block = bench_identity(clis=("codex",))
        self.assertIn("codex", block["clis"])

    def test_every_value_survives_a_round_trip_through_json(self):
        # It is written into a result file, so anything unserialisable is a bench that
        # crashes at the last line after doing all the work.
        block = bench_identity(models=("base.en", "small.en"))
        self.assertEqual(json.loads(json.dumps(block)), block)

    def test_the_whole_of_it_is_under_one_key(self):
        # Item 14's idiom: two runs of the same bench are compared byte for byte, and
        # this block has a date in it. Under one key, a comparison can drop that key and
        # keep meaning what it meant — spread across the payload it could not.
        self.assertEqual(BENCH_KEY, "identity")
        payload = {"recall": {"n": 14}, BENCH_KEY: bench_identity()}
        without = {k: v for k, v in payload.items() if k != BENCH_KEY}
        self.assertEqual(without, {"recall": {"n": 14}})


class TestTheShippedResultsCarryIt(unittest.TestCase):
    """The one result this round could actually re-run.

    The rest need audio, models, or a person, so their files stay provenance-less until
    somebody re-runs them — which is a fact about the files, not about the writers, and
    the writers are what the checks above pin.
    """

    def test_command_bench_json_has_been_re_run_with_provenance(self):
        path = Path(__file__).resolve().parent.parent / ".bench" / "accent" / "command-bench.json"
        if not path.exists():
            self.skipTest("no command-bench.json in this tree")
        result = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn(BENCH_KEY, result)
        self.assertIn("date", result[BENCH_KEY])

    def test_and_names_no_model_because_it_loads_none(self):
        # The one bench with no audio in it: it measures the grammar, and a revision
        # hash for weights it never touched would be a provenance claim that is false.
        # An empty block says "nothing here depends on a model", which is the truth.
        path = Path(__file__).resolve().parent.parent / ".bench" / "accent" / "command-bench.json"
        if not path.exists():
            self.skipTest("no command-bench.json in this tree")
        result = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(result[BENCH_KEY]["models"], {})
        self.assertRegex(result[BENCH_KEY]["ctranslate2"], r"^\d+\.\d+")


if __name__ == "__main__":
    unittest.main()
