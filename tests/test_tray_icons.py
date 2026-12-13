import hashlib
import json
import unittest
from pathlib import Path
from unittest import mock

from flow import tray_icons
from scripts import make_tray_icons


ORACLE = json.loads((Path(__file__).with_name("tray_icon_oracle.json")).read_text())


class TestRuntimeTrayIcons(unittest.TestCase):
    def test_every_resource_and_pixel_matches_the_committed_icons(self):
        expected_names = {f"tray-{theme}-{health}.ico"
                          for theme in tray_icons.THEMES
                          for health in tray_icons.HEALTH}
        self.assertEqual(set(ORACLE), expected_names)
        for theme in tray_icons.THEMES:
            for health in tray_icons.HEALTH:
                name = f"tray-{theme}-{health}.ico"
                expected = ORACLE[name]
                with self.subTest(icon=name):
                    data = tray_icons.ico(health, theme)
                    self.assertEqual(hashlib.sha256(data).hexdigest(),
                                     expected["ico_sha256"])
                    for size in tray_icons.SIZES:
                        with self.subTest(icon=name, size=size):
                            pixels = tray_icons.render(size, health, theme)
                            self.assertEqual(pixels.shape, (size, size, 4))
                            self.assertEqual(pixels.dtype.name, "uint8")
                            self.assertEqual(hashlib.sha256(pixels.tobytes()).hexdigest(),
                                             expected["frames"][str(size)])

    def test_the_developer_exporter_uses_the_runtime_generator(self):
        with mock.patch.object(tray_icons, "ico", return_value=b"runtime resource") as ico:
            files = make_tray_icons.wanted()
        self.assertEqual(len(files), 10)
        self.assertEqual(set(files.values()), {b"runtime resource"})
        self.assertEqual(ico.call_count, 10)


if __name__ == "__main__":
    unittest.main()
