"""Offline unit tests for NOCA BYOK (OpenRouter :free, OpenAI, Groq, Keychain vault, Settings UI)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from flow import noca
from flow.home.services.settings import SettingsService


class _FakeVault:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.data.get(key)

    def save(self, key: str, token: str) -> None:
        self.data[key] = token

    def delete(self, key: str) -> None:
        self.data.pop(key, None)


class _FakeResp:
    def __init__(self, payload: dict) -> None:
        self._bytes = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._bytes

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


class NocaBYOKTest(unittest.TestCase):
    def test_presets_and_remote_endpoint_detection(self):
        self.assertEqual(
            noca._normalize_models_url("openrouter"),
            ("https://openrouter.ai/api/v1", "https://openrouter.ai/api/v1/models"),
        )
        self.assertEqual(
            noca._normalize_models_url("openai"),
            ("https://api.openai.com/v1", "https://api.openai.com/v1/models"),
        )
        self.assertEqual(
            noca._normalize_models_url("groq"),
            ("https://api.groq.com/openai/v1", "https://api.groq.com/openai/v1/models"),
        )
        self.assertFalse(noca.is_remote_endpoint(""))
        self.assertFalse(noca.is_remote_endpoint("8095"))
        self.assertFalse(noca.is_remote_endpoint("http://127.0.0.1:18870/v1"))
        self.assertFalse(noca.is_remote_endpoint("http://localhost:11434/v1"))
        self.assertTrue(noca.is_remote_endpoint("https://openrouter.ai/api/v1"))
        self.assertTrue(noca.is_remote_endpoint("https://api.openai.com/v1"))

    def test_openrouter_discovery_sorts_free_vision_tools_first_and_sends_headers(self):
        seen_headers: dict[str, str] = {}

        def fake_urlopen(req, timeout=0.35):
            nonlocal seen_headers
            seen_headers = {k.lower(): v for k, v in req.header_items()}
            return _FakeResp({
                "data": [
                    {
                        "id": "paid/text-only",
                        "context_length": 32768,
                        "architecture": {"input_modalities": ["text"]},
                        "pricing": {"prompt": "0.001", "completion": "0.002"},
                        "supported_parameters": ["tools"],
                    },
                    {
                        "id": "meta-llama/llama-free-text:free",
                        "context_length": 131072,
                        "architecture": {"input_modalities": ["text"]},
                        "pricing": {"prompt": "0", "completion": "0"},
                        "supported_parameters": ["tools"],
                    },
                    {
                        "id": "qwen/qwen-vl-plus:free",
                        "context_length": 65536,
                        "architecture": {"input_modalities": ["text", "image"]},
                        "pricing": {"prompt": "0", "completion": "0"},
                        "supported_parameters": ["tools"],
                    },
                    {
                        "id": "anthropic/claude-sonnet",
                        "context_length": 131072,
                        "architecture": {"input_modalities": ["text", "image"]},
                        "pricing": {"prompt": "0.003", "completion": "0.015"},
                        "supported_parameters": ["tools"],
                    },
                ]
            })

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            found = noca._probe_all_models_url(
                "https://openrouter.ai/api/v1",
                "https://openrouter.ai/api/v1/models",
                source="openrouter",
                timeout=3.0,
                api_key="sk-or-test-123456",
            )
        self.assertEqual(seen_headers.get("authorization"), "Bearer sk-or-test-123456")
        self.assertEqual(seen_headers.get("x-title"), "Flow")
        self.assertIn("http-referer", seen_headers)
        self.assertEqual(
            [m["id"] for m in found],
            [
                "qwen/qwen-vl-plus:free",
                "anthropic/claude-sonnet",
                "meta-llama/llama-free-text:free",
                "paid/text-only",
            ],
        )
        self.assertTrue(found[0]["free"])
        self.assertTrue(found[0]["vision"])
        self.assertTrue(found[0]["remote"])

    def test_vault_key_never_written_to_toml_snapshot_or_log_and_injected_via_env(self):
        secret = "sk-or-v1-super-secret-9f2a"
        vault = _FakeVault()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True,
                noca_auto_approve=True,
                noca_talkback=False,
                noca_continuous=False,
                noca_debug_log=True,
                noca_endpoint="https://openrouter.ai/api/v1",
                noca_model="qwen/qwen-vl-plus:free",
                save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root, vault=vault)
            mgr._native_ctrl = None
            self.addCleanup(mgr.close)
            with mock.patch.object(noca, "discover_models", return_value=[]):
                snap = mgr.set_api_key(secret)
            self.assertEqual(vault.data["noca:openrouter.ai"], secret)
            self.assertTrue(snap["api_key"]["has_key"])
            self.assertEqual(snap["api_key"]["key_hint"], "…9f2a")
            self.assertNotIn(secret, json.dumps(snap))

            remote_model = {
                "id": "qwen/qwen-vl-plus:free",
                "base_url": "https://openrouter.ai/api/v1",
                "context_window": 65536,
                "vision": True,
                "source": "openrouter",
            }
            cfg = noca.write_agent_config(mgr.config_path, mgr.state_dir, mgr.ca_path, remote_model)
            toml_text = cfg.read_text(encoding="utf-8")
            self.assertNotIn("api_key =", toml_text)
            self.assertNotIn(secret, toml_text)

            with mgr._lock:
                mgr._active_role_models = noca.resolve_role_models(remote_model)
            env = mgr._cli_env("svc-tok")
            self.assertEqual(env["NOCA_AGENT_MODELS__DEFAULT__API_KEY"], secret)
            self.assertEqual(env["NOCA_AGENT_MODELS__COMPUTER_USE__API_KEY"], secret)

            # _llm_chat_once attaches Bearer token + OpenRouter headers
            seen = {}

            def fake_chat(req, timeout=30.0):
                nonlocal seen
                seen = {k.lower(): v for k, v in req.header_items()}
                return _FakeResp({"choices": [{"message": {"content": "ok"}}]})

            with mock.patch("urllib.request.urlopen", side_effect=fake_chat):
                reply = mgr._llm_chat_once(remote_model, [{"role": "user", "content": "hi"}])
            self.assertEqual(reply, "ok")
            self.assertEqual(seen.get("authorization"), f"Bearer {secret}")
            self.assertEqual(seen.get("x-title"), "Flow")

    def test_missing_remote_api_key_fails_task_with_clear_settings_message(self):
        vault = _FakeVault()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = SimpleNamespace(
                noca_enabled=True, noca_auto_approve=True, noca_talkback=False,
                noca_continuous=False, noca_debug_log=False,
                noca_endpoint="https://openrouter.ai/api/v1",
                noca_model="qwen/qwen-vl-plus:free",
                save=lambda: True,
            )
            mgr = noca.NocaManager(profile=profile, root=root, vault=vault)
            mgr._native_ctrl = None
            self.addCleanup(mgr.close)
            remote_model = {
                "id": "qwen/qwen-vl-plus:free",
                "base_url": "https://openrouter.ai/api/v1",
                "context_window": 65536,
                "vision": True,
                "source": "openrouter",
            }
            with (
                mock.patch.object(noca.NocaManager, "installed", new_callable=mock.PropertyMock, return_value=True),
                mock.patch.object(noca, "discover_models", return_value=[remote_model]),
                mock.patch.object(noca, "match_instant_command", return_value=None),
            ):
                mgr.start_task("Open settings")
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    st = (mgr.snapshot().get("task") or {}).get("status")
                    if st == "failed":
                        break
                    time.sleep(0.02)
            task = mgr.snapshot()["task"]
            self.assertEqual(task["status"], "failed")
            self.assertIn("Add an API key for openrouter.ai", task["error"])

    def test_settings_service_and_ui_render_byok_controls(self):
        vault = _FakeVault()
        profile = SimpleNamespace(
            noca_enabled=True, noca_auto_approve=True, noca_talkback=False,
            noca_continuous=False, noca_debug_log=False,
            noca_endpoint="https://openrouter.ai/api/v1",
            noca_model="",
            save=lambda: True,
        )
        mgr = noca.NocaManager(profile=profile, vault=vault)
        api = SimpleNamespace(
            home=SimpleNamespace(noca=mgr, surface=None),
            _need_profile=lambda: profile,
        )
        svc = SettingsService(api)
        with mock.patch.object(noca, "discover_models", return_value=[]):
            snap1 = svc.noca_action({"action": "set_api_key", "api_key": "sk-or-test-abcd"})
            self.assertTrue(snap1["api_key"]["has_key"])
            self.assertEqual(snap1["api_key"]["key_hint"], "…abcd")
            snap2 = svc.noca_action({"action": "clear_api_key"})
            self.assertFalse(snap2["api_key"]["has_key"])

        if not shutil.which("node"):
            return
        js = Path(__file__).resolve().parents[1] / "flow" / "home" / "static" / "settings_speech_agent.js"
        script = f"""
const registered = {{}};
global.window = {{ FlowSettings: {{
  esc: (s) => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'),
  switchRow: (o) => `<button data-act="${{o.action}}">${{o.name}}</button>`,
  registerSection: (name, obj) => {{ registered[name] = obj; }},
}} }};
global.document = {{ addEventListener: () => {{}}, querySelector: () => null, querySelectorAll: () => [] }};
require({json.dumps(str(js))});
const html = registered.agent.render({{
  agent: {{preferences: {{selected: 'auto'}}}},
  ask: {{speaks: false}},
  projects: {{recent: []}},
  noca: {{
    supported: true, enabled: true, auto_approve: true, talkback: false, continuous: true,
    version: 'v0.0.2', installed: true, installing: false, busy: false,
    endpoint: 'https://openrouter.ai/api/v1',
    api_key: {{has_key: true, key_hint: '…9f2a', host: 'openrouter.ai', remote: true}},
    model: {{id: 'qwen/qwen-vl-plus:free', label: 'qwen-vl-plus:free', base_url: 'https://openrouter.ai/api/v1', vision: true, free: true, remote: true, source: 'openrouter'}},
    models: [
      {{id: 'qwen/qwen-vl-plus:free', label: 'qwen-vl-plus:free', base_url: 'https://openrouter.ai/api/v1', vision: true, free: true, remote: true, source: 'openrouter'}},
    ],
    services: {{terminal_ready: true, browser_ready: true, computer_up: true, computer_ready: true}},
  }},
}}, {{HERE: 'this Mac', icon: () => '', C: {{text: '#fff', soft: '#999'}}, current: () => 'settings', api: () => Promise.resolve({{}})}});
for (const token of ['OpenRouter', 'OpenAI', 'Groq', 'Custom', 'noca-segmented', 'noca-chip', 'noca-model-filter', 'noca-api-key', 'Keychain · openrouter.ai (…9f2a)', '[Free · Vision]', 'Remove key', 'Custom endpoint or port', 'Diagnostics', 'noca-status-bar']) {{
  if (!html.includes(token)) throw new Error('missing ' + token);
}}
console.log('OK');
"""
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
        self.assertEqual(proc.stdout.strip(), "OK")

    def test_remote_primary_never_hijacked_onto_local_fast_model(self):
        remote = {
            "id": "tencent/hy4.1-flash",
            "base_url": "https://openrouter.ai/api/v1",
            "vision": True,
            "source": "openrouter",
        }
        local_fast = {
            "id": "spark-x2.6-4b",
            "base_url": "http://127.0.0.1:18870/v1",
            "vision": False,
            "source": "splash",
        }
        routes = noca.resolve_role_models(remote, [remote, local_fast])
        for role in noca.NOCA_ROLES:
            self.assertEqual(routes[role]["id"], "tencent/hy4.1-flash", role)
            self.assertEqual(routes[role]["base_url"], "https://openrouter.ai/api/v1", role)

        # Also a local primary must never route planner/terminal onto a remote model.
        local_primary = {
            "id": "muse-glimmer-30b",
            "base_url": "http://127.0.0.1:18869/v1",
            "vision": True,
            "source": "splash",
        }
        remote_fast = {
            "id": "meta-llama/llama-4b-instruct:free",
            "base_url": "https://openrouter.ai/api/v1",
            "vision": False,
            "source": "openrouter",
        }
        routes_local = noca.resolve_role_models(local_primary, [local_primary, remote_fast])
        self.assertEqual(routes_local["planner"]["id"], "muse-glimmer-30b")

    def test_openrouter_chat_retries_without_reasoning_when_content_empty(self):
        vault = _FakeVault()
        vault.save("noca:openrouter.ai", "sk-or-test-key")
        with tempfile.TemporaryDirectory() as tmp:
            mgr = noca.NocaManager(root=Path(tmp), vault=vault)
            model = {
                "id": "tencent/hy4.1-flash",
                "base_url": "https://openrouter.ai/api/v1",
                "vision": True,
                "source": "openrouter",
            }
            payloads: list[dict] = []
            responses = [
                _FakeResp({"choices": [{"message": {"content": None, "reasoning": "thinking..."}}]}),
                _FakeResp({"choices": [{"message": {"content": '{"can_do": true}'}}]}),
            ]

            def fake_post(req, timeout=30.0):
                payloads.append(json.loads(req.data.decode("utf-8")))
                return responses.pop(0)

            with mock.patch("urllib.request.urlopen", side_effect=fake_post):
                reply = mgr._llm_chat_once(model, [{"role": "user", "content": "hi"}])

        self.assertEqual(reply, '{"can_do": true}')
        self.assertEqual(len(payloads), 2)
        self.assertEqual(payloads[0]["max_tokens"], 1536)
        self.assertEqual(payloads[0]["reasoning"], {"effort": "minimal"})
        self.assertNotIn("reasoning_effort", payloads[0])
        self.assertEqual(payloads[1]["reasoning"], {"effort": "none"})
        self.assertEqual(payloads[1]["max_tokens"], 2048)


if __name__ == "__main__":
    unittest.main()
