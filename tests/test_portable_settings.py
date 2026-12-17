import json
import unittest
from unittest.mock import patch

from test_home import Pumped

from flow.lexicon import Lexicon
from flow.profile import Profile


class TestOfflineSettings(unittest.TestCase):
    def request(self, device, action, status=200, **body):
        code, result = device.call("POST", "/api/settings/transfer", {"action": action, **body})
        self.assertEqual(code, status, result)
        return result

    def test_export_only_selected_user_text_and_supported_preferences(self):
        device = Pumped(self)
        device.profile.workspace = "/private/project"
        device.profile.style_edits = {"prompt": "private"}
        device.profile.pairs["private -> secret"] = 3
        device.home.lexicon_path.write_text("# private\nSamir\nSAMIR\nwrong -> secret\n")
        result = self.request(device, "export", categories=["preferences", "terms"])
        file = json.loads(result["file"])
        self.assertEqual(set(file), {"version", "preferences", "terms"})
        self.assertEqual(file["version"], 1)
        self.assertEqual(file["terms"], ["Samir"])
        prefs = file["preferences"]
        self.assertEqual(len(prefs.pop("languages")), 25)
        self.assertEqual(prefs, {"theme": "light", "cleanup_level": "light",
                                 "refine_kind": "prompt", "answer_style": "default"})
        self.assertNotIn("private", result["file"])
        self.assertNotIn("secret", result["file"])
        pairs = self.request(device, "export", categories=["pairs"])
        self.assertEqual(json.loads(pairs["file"]), {"version": 1, "pairs": [["wrong", "secret"]]})

    def test_preview_cancel_then_choose_across_platforms_and_restart(self):
        for source, target in (("darwin", "win32"), ("win32", "darwin")):
            with self.subTest(target=target), patch("sys.platform", source):
                a = Pumped(self)
                a.profile.theme = "dark"
                a.profile.languages = ["fr"]
                a.profile.cleanup_level = "none"
                a.profile.refine_kind = "email"
                a.profile.answer_style = "concise"
                a.profile.mic_device = "Source"
                a.home.lexicon_path.write_text("Kubernetes\nsemir -> Samir\n")
                file = self.request(a, "export", categories=["preferences", "terms", "pairs"])
            with patch("sys.platform", target):
                b = Pumped(self)
                b.profile.warm = False
                b.profile.chord = ""
                b.profile.hotkeys = {"quit": ""}
                b.profile.mic_device = "Target"
                b.profile.save()
                before = b.profile.path.read_bytes()
                b.home.lexicon_path.write_text("# notes\nSemir -> Sameer # keep\n")
                preview = self.request(b, "preview", **file)
                self.assertEqual(b.profile.path.read_bytes(), before)
                self.assertEqual(Lexicon(b.home.lexicon_path).apply("semir"), "Sameer")
                changes = {row["key"]: row for row in preview["changes"]}
                self.assertEqual(changes["pair:semir"]["local"], ["Semir", "Sameer"])
                self.assertEqual(changes.pop("theme")["incoming"], "dark")
                self.request(b, "apply", choices=list(changes), reviewed=preview["changes"], **file)
                saved = Profile(b.profile.path)
                self.assertEqual((saved.theme, saved.cleanup_level, saved.languages),
                                 ("light", "none", ["fr"]))
                self.assertEqual((saved.refine_kind, saved.answer_style), ("email", "concise"))
                self.assertEqual((saved.chord, saved.hotkeys, saved.mic_device, saved.warm),
                                 ("", {"quit": ""}, "Target", False))
                dictionary = Lexicon(b.home.lexicon_path)
                self.assertEqual(dictionary.apply("Hello SEMIR"), "Hello Samir")
                self.assertEqual(dictionary.terms(), ["Kubernetes"])
                self.assertIn("# keep", b.home.lexicon_path.read_text())

    def test_bad_file_cannot_partly_apply_a_valid_theme(self):
        device = Pumped(self)
        for bad in ('{"version":1, "preferences":{"theme":"dark"}, "terms":["x\\ny"]}',
                    '{"version":1, "preferences":{"theme":"dark"}, "pairs":[["a","b"],["A","c"]]}',
                    '{"version":1, "preferences":{"theme":"dark"}, "terms":["\\udfff"]}',
                    '{"version":1, "preferences":{"theme":"dark"}, "terms":["a\\u0000"]}',
                    '{"version":1,"preferences":{"theme":"dark","theme":"dark"}}',
                    '{"version":2,"preferences":{"theme":"dark"}}', '{"version":1,'):
            with self.subTest(bad=bad):
                self.request(device, "preview", 400, file=bad)
                self.request(device, "apply", 400, file=bad, choices=["theme"], reviewed=[
                    {"key": "theme", "local": "light", "incoming": "dark"}
                ])
                self.assertFalse(device.profile.path.exists())
                self.assertFalse(device.home.lexicon_path.exists())

    def test_unsupported_choices_are_explained_and_omissions_are_local(self):
        device = Pumped(self)
        device.profile.cleanup_level = "none"
        file = json.dumps({"version": 1, "preferences": {
            "theme": "system", "languages": ["xx"], "chord": "cmd", "answer_style": "custom"}})
        preview = self.request(device, "preview", file=file)
        self.assertEqual(len(preview["skipped"]), 3)
        self.request(device, "apply", choices=["theme"], reviewed=preview["changes"], file=file)
        saved = Profile(device.profile.path)
        self.assertEqual(saved.theme, "system")
        self.assertEqual(saved.cleanup_level, "none")
        self.assertEqual(saved.chord, "ctrl+win")

    def test_review_samples_then_download_only_approved_categories(self):
        device = Pumped(self)
        device.home.lexicon_path.write_text("Keep\nprivate -> secret\n")
        device.profile.refine_kind = "personal"
        review = self.request(device, "review")
        self.assertEqual(review["terms"], ["Keep"])
        self.assertNotIn("refine_kind", review["preferences"])
        with patch("flow.exports.Path.home", return_value=device.folder):
            downloads = device.folder / "Downloads"
            downloads.mkdir()
            result = self.request(device, "download", categories=["terms"], reviewed=review)
            file = (downloads / result["name"]).read_text()
            self.assertEqual(json.loads(file), {"version": 1, "terms": ["Keep"]})

    def test_settings_preview_requires_approval_and_private_text_is_opt_in(self):
        from test_home_settings_mac_data import run_script
        result = run_script(r"""
(async () => {
  const calls = [];
  context.run = fn => fn();
  context.api = async (path, body) => {
    calls.push(body);
    return {preferences:{theme:"dark"}, terms:["<secret>"], pairs:[["a","b"]]};
  };
  const html = sections.data.render({}, context);
  assert.match(html, /Export settings/);
  assert.match(html, /Import settings/);
  await sections.data.actions["data-export"]({}, context);
  assert.equal(calls.length, 1);
  const modal = modalCalls[0];
  assert.match(modal.body, /&lt;secret&gt;/);
  assert.doesNotMatch(modal.body, /value="(terms|pairs)" checked/);
  await modal.onConfirm(["preferences"]);
  assert.equal(calls[1].action, "download");
  assert.deepEqual(calls[1].categories, ["preferences"]);
})().catch(error => { console.error(error); process.exit(1); });
""")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_approval_cannot_silently_include_later_edits(self):
        device = Pumped(self)
        file = json.dumps({"version": 1, "preferences": {"theme": "dark"}})
        preview = self.request(device, "preview", file=file)
        device.profile.theme = "system"
        self.request(device, "apply", 400, file=file, choices=["theme"], reviewed=preview["changes"])
        self.assertEqual(device.profile.theme, "system")
