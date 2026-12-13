"""The redesign's one token source drives Home, the pill and its design generator."""

import importlib.util
import re
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "design" / "redesign" / "system" / "tokens.py"
SPEC = importlib.util.spec_from_file_location("flow_design_tokens", SOURCE)
tokens = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(tokens)

SYSTEM = SOURCE.parent
sys.path.insert(0, str(SYSTEM))
import build_index  # noqa: E402
import icons  # noqa: E402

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

    def test_home_app_css_contains_the_generated_component_layer(self):
        components = (ROOT / "design" / "redesign" / "system" / "components.css"
                      ).read_text(encoding="utf-8")
        self.assertIn(components, tokens.render_home_css())

    def test_home_type_uses_token_sizes_and_never_tracked_uppercase(self):
        allowed = {float(size) for _name, size, _leading, _weight in tokens.TYPE}
        paths = sorted((ROOT / "flow" / "home" / "static").glob("*.css"))
        for path in paths:
            css = path.read_text(encoding="utf-8")
            matches = re.findall(r"font-size\s*:\s*([0-9.]+)(px|rem)", css)
            matches += re.findall(r"font\s*:\s*(?:[0-9]+\s+)?([0-9.]+)(px|rem)", css)
            used = {float(size) * (16 if unit == "rem" else 1) for size, unit in matches}
            with self.subTest(path=path.name):
                self.assertLessEqual(used, allowed)
                self.assertNotIn("text-transform: uppercase", css)

    def test_existing_home_controls_reach_generated_component_states(self):
        css = tokens.render_home_css()
        for selector in (
            '.switch[role="switch"]::before',
            '.switch[role="switch"][aria-checked="true"]::before',
            ".seg button:hover",
            ".seg button:focus-visible",
            ".icon-btn[disabled]",
            ".app select:focus-visible",
        ):
            with self.subTest(selector=selector):
                self.assertIn(selector, css)
        self.assertIn('.pill-stack .strip {', css)
        self.assertEqual(css.count("\n.strip {"), 1, "only Home's own speech strip is unscoped")

    def test_every_home_custom_property_has_a_token_or_local_definition(self):
        css = tokens.render_css("/fonts/") + tokens.render_home_css()
        defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", css))
        used = set(re.findall(r"var\((--[a-z0-9-]+)", css))
        self.assertEqual(used - defined, set())

    def test_generated_icons_and_catalogue_equal_their_source_output(self):
        outputs = {
            SYSTEM / "icons.svg": icons.render_sprite(),
            SYSTEM / "icons.md": icons.render_markdown(),
            SYSTEM / "index.html": build_index.render(),
        }
        for path, expected in outputs.items():
            with self.subTest(path=path.name):
                self.assertEqual(path.read_text(encoding="utf-8"), expected)
        self.assertEqual(icons.S, tokens.STROKE)

    def test_catalogue_disabled_and_select_controls_are_real_controls(self):
        class Controls(HTMLParser):
            def __init__(self):
                super().__init__()
                self.disabled_states = []
                self.selects = 0

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                classes = attrs.get("class", "").split()
                if "is-disabled" in classes and tag in ("button", "input", "select"):
                    self.disabled_states.append((tag, "disabled" in attrs))
                if tag == "select" and "select" in classes:
                    self.selects += 1

        controls = Controls()
        controls.feed(build_index.render())
        self.assertEqual(controls.selects, 4)
        self.assertTrue(controls.disabled_states)
        self.assertTrue(all(disabled for _tag, disabled in controls.disabled_states))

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

    def test_the_pill_keeps_its_primary_geometry_and_decided_constants(self):
        from flow import theme

        self.assertEqual((theme.PRIMARY_PILL_W, theme.PILL_H, theme.PILL_RADIUS), (192, 34, 17))
        self.assertEqual(theme.RECOVER, "#F68C36")
        self.assertEqual(theme.DIMBAR_RECOVER, "#4D3324")
        self.assertEqual(theme.STROKE, 1.4)

    def test_the_tk_surfaces_consume_the_generated_palette(self):
        from flow import theme, ui, ui_compact

        self.assertIs(ui.SHELL, theme.SHELL)
        self.assertIs(ui_compact.RECOVER, theme.RECOVER)
        self.assertIs(ui.RECOVER_ACCENT, theme.RECOVER)
        self.assertIs(ui_compact.STRIP, theme.STRIP)
        self.assertEqual(ui_compact.PILL_W, theme.PRIMARY_PILL_W)


class TestMeaningColourContrast(unittest.TestCase):
    def test_every_meaning_colour_passes_on_its_real_background(self):
        self.assertEqual(tokens.check_contrast(), [])

    def test_component_state_contrast_is_measured_on_actual_backgrounds(self):
        report, failures = tokens.render_contrast()
        for theme in ("light", "dark"):
            for pair in ("primary hover button label", "destructive solid label",
                         "secondary button label", "quiet button label", "tooltip text",
                         "lit keycap text", "switch knob"):
                with self.subTest(pair=f"{theme} · {pair}"):
                    self.assertIn(f"{theme} · {pair}", report)
        self.assertIn("pill · primary button label", report)
        self.assertIn("pill · secondary button label", report)
        self.assertEqual(failures, [])

    def test_the_text_threshold_is_independently_measured(self):
        self.assertGreaterEqual(tokens.contrast(tokens.LIGHT["ink"], tokens.LIGHT["sheet"]), 4.5)
        self.assertGreaterEqual(tokens.contrast(tokens.DARK["ink"], tokens.DARK["sheet"]), 4.5)
        self.assertAlmostEqual(tokens.contrast("#000000", "#FFFFFF"), 21.0)


if __name__ == "__main__":
    unittest.main()
