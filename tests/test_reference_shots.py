import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import reference_shots


MATRIX = """# Acceptance matrix

| ID | Surface/state | Exact reference HTML | Production route/window/native state | Required viewport, scale, theme, fixture and interactions | Existing production capture | Ticket | Current status and file:line evidence |
|---|---|---|---|---|---|---|---|
| H01 | Today default | `design/redesign/screens/home/default.html` | `#/home`; populated History | H; seven rows, hover second row | C52 | VF-03 | **wrong** — layout differs. |
| H02 | Today narrow | `design/redesign/screens/home/default-1024.html` | same, narrow HomeWindow | C; same fixture | C52 | VF-03 | **wrong** — layout differs. |
| FW01 | Conversation | `design/redesign/screens/flowwin/1-conversation.html` | conversation tab | FW; complete conversation | CFLOW | VF-13 | **wrong** — layout differs. |
| PIL01 | Rest | `design/redesign/screens/pill/1-rest-split.html` | idle CompactPill | PILL; compare 100/300 | CPILL | VF-14 | **unverified** — native proof absent. |
| S01 | Every day | `design/redesign/screens/settings/1-every-day.html` | Settings > Every day | SET; three switches | CPAGES | VF-09 | **wrong** — rows missing. |
| FR01 | Welcome | `design/redesign/screens/firstrun/1-welcome.html` | new profile `#/start` | FR; Set it up | CFIRST | VF-15 | **partial** — visual differs. |
| OS01 | Ready | `design/redesign/screens/os/1-menubar-health-light.html` | Flow.app Ready | OS; template icon | NONE | VF-16 | **wrong** — wrong icon. |
| DS01 | Colour roles | `design/redesign/system/index.html` | generated tokens | SYS; L/D | NONE | VF-01 | **partial** — old styling remains. |
"""


class TestCapturePlan(unittest.TestCase):
    def test_cli_expands_every_matrix_row_into_deterministic_equivalent_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            matrix = Path(tmp) / "matrix.md"
            plan = Path(tmp) / "plan.json"
            matrix.write_text(MATRIX, encoding="utf-8")

            self.assertEqual(reference_shots.main(["--matrix", str(matrix), "--plan", str(plan)]), 0)
            first = plan.read_bytes()
            self.assertEqual(reference_shots.main(["--matrix", str(matrix), "--plan", str(plan)]), 0)
            self.assertEqual(plan.read_bytes(), first)
            data = json.loads(first)

        self.assertEqual(data["schema"], "flow-visual-capture-plan/v1")
        self.assertEqual(len(data["rows"]), 8)
        by_id = {row["id"]: row for row in data["rows"]}
        self.assertEqual(by_id["H01"]["reference_html"], "design/redesign/screens/home/default.html")
        self.assertEqual(by_id["H01"]["production"], "#/home; populated History")
        self.assertEqual(by_id["H01"]["ticket"], "VF-03")
        self.assertEqual(by_id["H01"]["profile"], "H")
        self.assertEqual(
            {(case["theme"], case["text_scale"], case["device_scale"])
             for case in by_id["H01"]["cases"]},
            {(theme, text, device)
             for theme in ("light", "dark", "system")
             for text in (100, 200) for device in (1, 2)},
        )
        self.assertEqual({tuple(case["viewport"]) for case in by_id["H02"]["cases"]}, {(1024, 768)})
        self.assertEqual({tuple(case["viewport"]) for case in by_id["FW01"]["cases"]}, {(1440, 900)})
        self.assertEqual({tuple(case["native_size"]) for case in by_id["FW01"]["cases"]}, {(460, 640)})
        self.assertEqual({case["text_scale"] for case in by_id["PIL01"]["cases"]}, {100, 300})
        self.assertEqual({case["theme"] for case in by_id["OS01"]["cases"]}, {"light", "dark"})
        self.assertEqual({tuple(case["viewport"]) for case in by_id["DS01"]["cases"]}, {(1440, 900), (900, 900)})
        self.assertTrue(all(case["status"] == "unverified" for case in by_id["FW01"]["cases"]))
        self.assertIn("Screen Recording", by_id["FW01"]["cases"][0]["reason"])
        self.assertEqual(by_id["FR01"]["capture_adapter"], "browser-first-run")
        self.assertEqual(by_id["FR01"]["production_state"], "1-welcome")

    def test_pill_and_health_component_rows_require_both_native_platforms(self):
        source = MATRIX + (
            "| DS21 | Pill states | `design/redesign/screens/pill/1-rest-split.html` | CompactPill | PILL; every cell | CPILL | VF-14 | **partial** — native proof absent. |\n"
            "| DS22 | Health | `design/redesign/system/index.html` | Flow.app and Windows tray | OS; every health transition | NONE | VF-16 / VF-17 | **wrong** — wrong icons. |\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            matrix = Path(tmp) / "matrix.md"
            plan = Path(tmp) / "plan.json"
            matrix.write_text(source, encoding="utf-8")
            reference_shots.main(["--matrix", str(matrix), "--plan", str(plan)])
            rows = {row["id"]: row for row in json.loads(plan.read_text(encoding="utf-8"))["rows"]}

        for row_id in ("DS21", "DS22"):
            self.assertEqual(
                {case["platform"] for case in rows[row_id]["cases"]}, {"macos", "windows"})
            self.assertTrue(all(case["capture_adapter"] is None for case in rows[row_id]["cases"]))
            self.assertTrue(all("native" in case["reason"].lower() for case in rows[row_id]["cases"]))
            windows = next(case for case in rows[row_id]["cases"] if case["platform"] == "windows")
            self.assertIn("Windows-only", windows["reason"])


class TestCaptureRun(unittest.TestCase):
    def test_blocked_native_run_writes_manifest_and_never_passes_with_zero_captures(self):
        with tempfile.TemporaryDirectory() as tmp:
            matrix = Path(tmp) / "matrix.md"
            plan = Path(tmp) / "plan.json"
            out = Path(tmp) / "run"
            matrix.write_text(MATRIX, encoding="utf-8")
            reference_shots.main(["--matrix", str(matrix), "--plan", str(plan)])

            result = reference_shots.main([
                "--plan", str(plan), "--out", str(out), "--id", "FW01",
            ])
            manifest_path = out / "run-manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(result, 1)
        self.assertEqual(manifest["summary"]["captured_pairs"], 0)
        self.assertEqual(manifest["summary"]["unverified"], 24)
        self.assertEqual(manifest["selected_rows"], ["FW01"])
        self.assertTrue(manifest["command"])
        self.assertTrue(all(case["status"] == "unverified" for case in manifest["cases"]))
        self.assertTrue(all(case["blocked"] for case in manifest["cases"]))
        self.assertTrue(all(case["ticket"] == "VF-13" for case in manifest["cases"]))
        self.assertFalse(any(path.name == "pair.png" for path in out.rglob("*.png")))

    def test_production_state_exception_is_a_failure_not_a_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            matrix = Path(tmp) / "matrix.md"
            plan = Path(tmp) / "plan.json"
            out = Path(tmp) / "run"
            matrix.write_text(MATRIX, encoding="utf-8")
            reference_shots.main(["--matrix", str(matrix), "--plan", str(plan)])
            data = json.loads(plan.read_text(encoding="utf-8"))
            row = next(row for row in data["rows"] if row["id"] == "FR01")
            for case in row["cases"]:
                case["production_state"] = "state-that-does-not-exist"
            plan.write_text(json.dumps(data), encoding="utf-8")

            result = reference_shots.main([
                "--plan", str(plan), "--out", str(out), "--id", "FR01",
            ])
            manifest = json.loads((out / "run-manifest.json").read_text(encoding="utf-8"))

        self.assertEqual(result, 1)
        self.assertEqual(manifest["summary"]["captured_pairs"], 0)
        self.assertEqual(manifest["summary"]["fail"], 12)
        self.assertTrue(all(case["status"] == "fail" for case in manifest["cases"]))
        self.assertTrue(all("state exception" in case["reason"] for case in manifest["cases"]))
        self.assertFalse(any(out.rglob("reference.png")))

    def test_variant_filters_select_only_the_requested_equivalent_case(self):
        with tempfile.TemporaryDirectory() as tmp:
            matrix = Path(tmp) / "matrix.md"
            plan = Path(tmp) / "plan.json"
            out = Path(tmp) / "run"
            matrix.write_text(MATRIX, encoding="utf-8")
            reference_shots.main(["--matrix", str(matrix), "--plan", str(plan)])
            data = json.loads(plan.read_text(encoding="utf-8"))
            row = next(row for row in data["rows"] if row["id"] == "FR01")
            for case in row["cases"]:
                case["production_state"] = "state-that-does-not-exist"
            plan.write_text(json.dumps(data), encoding="utf-8")

            result = reference_shots.main([
                "--plan", str(plan), "--out", str(out), "--id", "FR01",
                "--theme", "light", "--text-scale", "100", "--device-scale", "1",
            ])
            manifest = json.loads((out / "run-manifest.json").read_text(encoding="utf-8"))

        self.assertEqual(result, 1)
        self.assertEqual(manifest["summary"]["fail"], 1)
        self.assertEqual(manifest["summary"]["unverified"], 0)
        self.assertEqual(manifest["cases"][0]["theme"], "light")
        self.assertEqual(manifest["cases"][0]["text_scale"], 100)
        self.assertEqual(manifest["cases"][0]["device_scale"], 1)


if __name__ == "__main__":
    unittest.main()
