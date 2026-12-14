"""Generated compact artboards keep Samar's primary-pill decision."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DESIGN = ROOT / "design" / "compact"


class CompactDesignGenerationTest(unittest.TestCase):
    def test_generated_artboards_use_primary_three_capsule_pill(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            for name in ("gen.py", "theme.py"):
                shutil.copy2(DESIGN / name, output / name)
            subprocess.run(
                [sys.executable, str(output / "gen.py")],
                cwd=output, check=True, capture_output=True, text=True,
            )
            for name in ("Main", "Refine", "Ask", "Workspace", "States"):
                with self.subTest(artboard=name):
                    html = (output / f"{name}.dc.html").read_text(encoding="utf-8")
                    self.assertIn("width: 192px", html)
                    self.assertNotIn("width: 120px", html)
                    self.assertNotIn("120 wide", html)
                    for mode in ("dictate", "refine", "ask"):
                        self.assertIn(f'data-mode="{mode}"', html)
                    self.assertEqual((DESIGN / f"{name}.dc.html").read_text(encoding="utf-8"), html)

            seeded = (DESIGN / "flow-compact.html").read_text(encoding="utf-8")
            marker = '<script type="application/json" id="appifact-doc">'
            start = seeded.index(marker) + len(marker)
            document = json.loads(seeded[start:seeded.index("</script>", start)])
            for name in ("Main.dc.html", "Refine.dc.html", "Ask.dc.html",
                         "Workspace.dc.html", "States.dc.html", "canvas.json"):
                self.assertEqual(document["content"]["files"][name],
                                 (DESIGN / name).read_text(encoding="utf-8"))

    def test_compact_guidance_cites_decision_without_old_rest_target(self):
        for name in ("README.md", "BUILD_BRIEF.md"):
            with self.subTest(document=name):
                guidance = (DESIGN / name).read_text(encoding="utf-8")
                self.assertIn("2026-12-13", guidance)
                self.assertIn("192×34", guidance)
                self.assertNotIn("120×34", guidance)
                self.assertNotIn("120 wide", guidance)


if __name__ == "__main__":
    unittest.main()
