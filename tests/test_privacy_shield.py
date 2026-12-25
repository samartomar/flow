from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from flow import noca, privacy_shield, profile as profile_mod


class TestPrivacyShield(unittest.TestCase):
    def test_detects_sensitive_apps_and_custom_apps(self):
        self.assertTrue(privacy_shield.check_target(app="1Password 8").blocked)
        self.assertTrue(privacy_shield.check_target(app="Keychain Access").blocked)
        self.assertTrue(privacy_shield.check_target(app="Bitwarden.app").blocked)
        self.assertTrue(privacy_shield.check_target(app="Passwords").blocked)
        self.assertFalse(privacy_shield.check_target(app="MyPasswordsNotes").blocked)
        self.assertFalse(privacy_shield.check_target(app="Calculator").blocked)
        self.assertTrue(
            privacy_shield.check_target(app="InternalVault", extra_apps=["InternalVault"]).blocked
        )
        self.assertFalse(
            privacy_shield.check_target(app="1Password 8", enabled=False).blocked
        )

    def test_detects_sensitive_titles_and_urls(self):
        self.assertTrue(privacy_shield.check_target(app="Google Chrome", title="OpenRouter API Keys", url="https://openrouter.ai/keys").blocked)
        self.assertTrue(privacy_shield.check_target(app="Safari", title="Chase - Sign In").blocked)
        self.assertTrue(privacy_shield.check_target(app="Google Chrome", title="Stripe Checkout").blocked)
        self.assertTrue(privacy_shield.check_target(app="Arc", title="New Tab (Incognito)").blocked)
        self.assertFalse(privacy_shield.check_target(app="Google Chrome", title="GitHub PR #144").blocked)

    def test_redacts_secrets_and_luhn_cards_only(self):
        samples = [
            "token sk-or-v1-abcdefghijklmnopqrstuvwxyz012345",
            "key sk-proj-1234567890abcdefghijklmnop",
            "ant sk-ant-api03-1234567890abcdefghij",
            "groq gsk_1234567890abcdefghijklmnop",
            "gh ghp_12345678901234567890123456",
            "aws AKIA1234567890ABCDEF",
            "Authorization: Bearer abcdefghijklmnopqrstuvwxyz12345",
            "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
            "card 4111 1111 1111 1111",
        ]
        for text in samples:
            cleaned, count = privacy_shield.redact_secrets(text)
            self.assertGreaterEqual(count, 1, text)
            self.assertIn("[REDACTED]", cleaned)

        # Non-Luhn 16-digit number should stay untouched.
        safe = "order id 4111 1111 1111 1112"
        cleaned, count = privacy_shield.redact_secrets(safe)
        self.assertEqual(count, 0)
        self.assertEqual(cleaned, safe)

    def test_redacts_secure_ax_nodes_and_nested_secrets(self):
        nodes = [
            {"ref": "1", "role": "AXSecureTextField", "value": "super-secret"},
            {
                "ref": "2",
                "role": "AXTextField",
                "value": {"status": "present", "value": "sk-or-v1-abcdefghijklmnopqrstuvwxyz123456"},
            },
            {
                "ref": "3",
                "role": "AXGroup",
                "children": [{"role": "secure_text_field", "text": "pin1234"}],
            },
        ]
        out, count = privacy_shield.redact_ax_nodes(nodes)
        self.assertGreaterEqual(count, 3)
        self.assertEqual(out[0]["value"], "[REDACTED]")
        self.assertEqual(out[1]["value"]["value"], "[REDACTED]")
        self.assertEqual(out[2]["children"][0]["text"], "[REDACTED]")
        # Original input is not mutated.
        self.assertEqual(nodes[0]["value"], "super-secret")

    def test_profile_persists_privacy_shield(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.json"
            p = profile_mod.Profile(path=path)
            self.assertTrue(p.privacy_shield)
            p.privacy_shield = False
            p.privacy_shield_apps = ["MyVault", "PayrollApp"]
            self.assertTrue(p.save())

            loaded = profile_mod.Profile(path=path)
            self.assertTrue(loaded.load())
            self.assertFalse(loaded.privacy_shield)
            self.assertEqual(loaded.privacy_shield_apps, ["MyVault", "PayrollApp"])

    def test_noca_fast_ax_blocks_sensitive_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = SimpleNamespace(
                noca_enabled=True,
                noca_auto_approve=True,
                noca_talkback=False,
                noca_continuous=False,
                noca_debug_log=False,
                noca_endpoint="",
                noca_model="",
                privacy_shield=True,
                privacy_shield_apps=[],
                save=lambda: True,
            )
            mgr = noca.NocaManager(profile=prof, root=Path(tmp))
            with mock.patch("sys.platform", "darwin"), \
                 mock.patch.object(
                     mgr,
                     "_computer_request",
                     return_value={
                         "ok": True,
                         "data": {
                             "roots": [
                                 {
                                     "root_id": "w1",
                                     "provider": "macos_ax",
                                     "app_name": "1Password",
                                     "title": "Vault",
                                     "focused": True,
                                 }
                             ]
                         },
                     },
                 ), \
                 mock.patch.object(mgr, "_fail_task") as fail_task:
                res = mgr._try_fast_ax_task(
                    "t1",
                    "click unlock",
                    {"id": "m", "base_url": "http://127.0.0.1:8095/v1"},
                    {"computer_ready": True},
                )
            self.assertEqual(res, "__PRIVACY_SHIELD_BLOCKED__")
            fail_task.assert_called_once()
            self.assertIn("Privacy Shield blocked 1Password", fail_task.call_args.args[1])

    def test_sitecustomize_redacts_outgoing_payload(self):
        ns: dict = {}
        exec(noca._SITECUSTOMIZE_SOURCE, ns)
        payload = {
            "role": "AXSecureTextField",
            "value": "my-pass",
            "note": "Bearer abcdefghijklmnopqrstuvwxyz12345",
        }
        red = ns["_redact_payload_value"](payload)
        self.assertEqual(red["value"], "[REDACTED]")
        self.assertEqual(red["note"], "Bearer [REDACTED]")


if __name__ == "__main__":
    unittest.main()
