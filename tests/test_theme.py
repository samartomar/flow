"""The redesign's one token source drives Home, the pill and its design generator."""

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "design" / "redesign" / "system" / "tokens.py"
SPEC = importlib.util.spec_from_file_location("flow_design_tokens", SOURCE)
tokens = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(tokens)

sys.path.insert(0, str(ROOT))


class TestOneTokenSource(unittest.TestCase):
    def test_every_generated_consumer_equals_the_source_output(self):
        outputs = {
            ROOT / "design" / "redesign" / "system" / "tokens.css":
                tokens.render_css("../../../flow/assets/fonts/"),
            ROOT / "design" / "redesign" / "system" / "flow_palette.py":
                tokens.render_python(),
            ROOT / "flow" / "home" / "static" / "tokens.css":
                tokens.render_css("/fonts/"),
            ROOT / "flow" / "home" / "static" / "app.css": tokens.render_home_css(),
            ROOT / "flow" / "theme.py": tokens.render_python(),
            ROOT / "design" / "compact" / "theme.py": tokens.render_compact(),
        }
        for path, expected in outputs.items():
            with self.subTest(path=path.relative_to(ROOT)):
                self.assertTrue(path.is_file(), path)
                self.assertEqual(path.read_text(encoding="utf-8"), expected)

    def test_home_tokens_are_light_by_default_with_dark_and_system_remaps(self):
        css = tokens.render_css("/fonts/")
        self.assertIn(":root, [data-theme=light]", css)
        self.assertIn("[data-theme=dark]", css)
        self.assertIn("@media (prefers-color-scheme: dark) { [data-theme=system]", css)
        self.assertIn("url(/fonts/IBMPlexSans-Regular.ttf)", css)
        self.assertNotIn("../../../flow", css)
        self.assertNotIn("fonts.googleapis.com", css)

    def test_the_design_generator_has_no_second_palette_or_remote_font(self):
        source = (ROOT / "design" / "compact" / "gen.py").read_text(encoding="utf-8")
        self.assertIn("from theme import (", source)
        self.assertIn("RECOVER, STRIP", source)
        self.assertNotIn("fonts.googleapis.com", source)
        self.assertNotRegex(source, r"#[0-9A-Fa-f]{6}")
        self.assertNotRegex(source, r"font-size: [0-9.]+px")
        self.assertNotRegex(source, r"border-radius: [0-9.]+px")
        self.assertNotIn('>Type</b>', source)
        self.assertNotIn("Type mode", source)

    def test_the_pill_keeps_its_rest_geometry_and_decided_constants(self):
        from flow import theme

        self.assertEqual((theme.PILL_W, theme.PILL_H, theme.PILL_RADIUS), (120, 34, 17))
        self.assertEqual(theme.RECOVER, "#F68C36")
        self.assertEqual(theme.DIMBAR_RECOVER, "#4D3324")
        self.assertEqual(theme.STROKE, 1.4)

    def test_the_tk_surfaces_consume_the_generated_palette(self):
        from flow import theme, ui, ui_compact

        self.assertIs(ui.SHELL, theme.SHELL)
        self.assertIs(ui_compact.RECOVER, theme.RECOVER)
        self.assertIs(ui.RECOVER_ACCENT, theme.RECOVER)
        self.assertIs(ui_compact.STRIP, theme.STRIP)
        self.assertEqual(ui_compact.PILL_W, theme.PILL_W)


class TestMeaningColourContrast(unittest.TestCase):
    def test_every_meaning_colour_passes_on_its_real_background(self):
        self.assertEqual(tokens.check_contrast(), [])

    def test_the_text_threshold_is_independently_measured(self):
        self.assertGreaterEqual(tokens.contrast(tokens.LIGHT["ink"], tokens.LIGHT["sheet"]), 4.5)
        self.assertGreaterEqual(tokens.contrast(tokens.DARK["ink"], tokens.DARK["sheet"]), 4.5)
        self.assertAlmostEqual(tokens.contrast("#000000", "#FFFFFF"), 21.0)


if __name__ == "__main__":
    unittest.main()
