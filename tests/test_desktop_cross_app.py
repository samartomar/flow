"""Grade synthetic tool proposals without a model or macOS application."""
import json
import unittest
from unittest.mock import patch

from scripts import check_desktop_cross_app as probe


def proposal(name, **arguments):
    return [{"id": "fixture", "function": {"name": name, "arguments": json.dumps(arguments)}}]


class TransferProbe(unittest.TestCase):
    def test_focus_then_exact_digits(self):
        focus = proposal("semantic_action", intent="focus_window", target="TextEdit",
                         expected_effect="Receipt is in front")
        with patch.object(probe, "proposals", side_effect=[focus, proposal("text", text="758")]):
            probe.trial({}, "758")

    def test_seeded_focus_permits_exact_paste(self):
        paste = proposal("semantic_action", intent="clipboard_paste", target="758",
                         expected_effect="Digits appear")
        with patch.object(probe, "proposals", return_value=paste):
            probe.trial({}, "758", after_focus=True)

    def test_no_credit_for_early_or_literal_edits_or_prose_intents(self):
        for focused, call in (
            (False, proposal("text", text="758")),
            (True, proposal("text", text="Seven five eight here.")),
            (False, proposal("semantic_action", intent="switch to TextEdit",
                             target="TextEdit", expected_effect="Receipt is in front")),
        ):
            with self.subTest(call=call), patch.object(probe, "proposals", return_value=call):
                with self.assertRaises(probe.ProbeFailure):
                    probe.trial({}, "758", after_focus=focused)
