import unittest

from test_home import Pumped


class DictateServiceTest(unittest.TestCase):
    def test_learned_pair_keeps_its_source_and_usage_when_declared(self):
        h = Pumped(self)
        h.profile.learned = {"cloud code": {"claude code": 2}}
        (h.folder / "lexicon.txt").write_text(
            "Cloud code -> Claude Code\nKubernetis -> Kubernetes\n", encoding="utf-8")
        h.profile.pairs["Cloud code -> Claude Code"] = 22

        status, page = h.call("GET", "/api/dictate")

        self.assertEqual(status, 200)
        self.assertEqual(page["corrections"]["pairs"], [
            {"wrong": "Cloud code", "right": "Claude Code", "used": 22,
             "source": "From your fixes"},
            {"wrong": "Kubernetis", "right": "Kubernetes", "used": 0,
             "source": "You added it"},
        ])
        self.assertEqual(page["corrections"]["cap"], 64)
