"""Tests for Flow's context-aware developer vocabulary corrector (`flow/dev_vocab.py`)."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from flow import parakeet
from flow.dev_vocab import VOCAB_PATH, DevVocabCorrector, default_corrector
from flow.lexicon import Lexicon, substitute_with_spans
from flow.profile import Profile


class DevVocabDataTests(unittest.TestCase):
    def test_bundled_vocab_compact_and_populated(self) -> None:
        raw = VOCAB_PATH.read_bytes()
        # Must stay compact (well under the 2 MB sdist guard).
        self.assertLess(len(raw), 150_000)
        data = json.loads(raw.decode("utf-8"))
        self.assertEqual(data["version"], 1)
        domains = data["domains"]
        self.assertGreaterEqual(len(domains), 6)
        total_terms = sum(len(cfg["terms"]) for cfg in domains.values())
        self.assertGreaterEqual(total_terms, 300)
        self.assertLessEqual(total_terms, 600)


class DevVocabCorrectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.corrector = default_corrector()

    def test_explicit_aliases_in_active_domain(self) -> None:
        cases = [
            (
                "Refactor the OAuth middleware to use PKCE instead of the implicit bread, then redeploy to staging.",
                "Refactor the OAuth middleware to use PKCE instead of the implicit grant, then redeploy to staging.",
            ),
            (
                "Refactor the OAuth middleware to use PKCE instead of the implicit thread, then redeploy to staging.",
                "Refactor the OAuth middleware to use PKCE instead of the implicit grant, then redeploy to staging.",
            ),
            (
                "Update DevOAT token validation to check JWKS and OIDC claims.",
                "Update the OAuth token validation to check JWKS and OIDC claims.",
            ),
            (
                "Deploy the Helm chart to the communities operator using cube cuttle.",
                "Deploy the Helm chart to the Kubernetes operator using kubectl.",
            ),
            (
                "Run pie test on the Fast API endpoints and check my pie errors.",
                "Run pytest on the FastAPI endpoints and check mypy errors.",
            ),
            (
                "Migrate the post gress tables and verify the sequel light cache.",
                "Migrate the Postgres tables and verify the SQLite cache.",
            ),
            (
                "Configure type script with web pack and e s lint in the React app.",
                "Configure TypeScript with Webpack and ESLint in the React app.",
            ),
        ]
        for heard, expected in cases:
            with self.subTest(heard=heard):
                self.assertEqual(self.corrector.apply(heard), expected)

    def test_ambiguous_ordinary_english_negatives_untouched(self) -> None:
        negatives = [
            "These communities need support.",
            "The apple pie tastes good.",
            "How should I react to this?",
            "Remove the rust from the door.",
            "Let us go to the store before it rains.",
            "Jason called about the implicit bread recipe.",
            "We are flying to Tokyo next week for vacation.",
            "The pie test at the bakery went well.",
            "The red is too bright for this living room.",
            "We had a rough morning in traffic.",
            "She took the helm of the sailboat.",
            "He poured coffee from a metal flask.",
            "My sequel to the novel is almost done.",
            "The postman delivered a package to the front porch.",
        ]
        for sentence in negatives:
            with self.subTest(sentence=sentence):
                scores = [
                    {"word": w, "score": 0.99, "scale": "word"}
                    for w in sentence.split()
                ]
                self.assertEqual(self.corrector.apply(sentence, word_scores=scores), sentence)

    def test_phonetic_fallback_requires_low_word_confidence_and_active_domain(self) -> None:
        heard = "Refactor the OAuth middleware to use EKCE instead of the implicit grant."
        low_scores = [
            {"word": "EKCE", "score": 0.50, "scale": "word"},
        ]
        high_scores = [
            {"word": "EKCE", "score": 0.95, "scale": "word"},
        ]
        # Low confidence + active auth domain -> corrected
        self.assertIn("PKCE", self.corrector.apply(heard, word_scores=low_scores))
        # High confidence -> preserved
        self.assertEqual(self.corrector.apply(heard, word_scores=high_scores), heard)
        # No word scores -> preserved
        self.assertEqual(self.corrector.apply(heard), heard)
        # Low confidence WITHOUT domain anchor -> preserved
        no_domain = "Please check EKCE tomorrow."
        self.assertEqual(self.corrector.apply(no_domain, word_scores=low_scores), no_domain)

    def test_phonetic_fallback_supports_onnx_token_logprob_scale(self) -> None:
        heard = "Run Kubectel apply on the Kubernetes deployment manifest."
        low_lp = [{"word": "Kubectel", "score": -0.72, "scale": "token"}]
        high_lp = [{"word": "Kubectel", "score": -0.08, "scale": "token"}]
        self.assertIn("kubectl", self.corrector.apply(heard, word_scores=low_lp))
        self.assertEqual(self.corrector.apply(heard, word_scores=high_lp), heard)

    def test_onnx_min_token_score_recovers_pkce_matching_gpu(self) -> None:
        # Regression for #89: multi-subword misrecognitions like EKCE have a low min
        # subword log-prob (-0.767 <= -0.48), matching GPU's min-over-tokens confidence.
        heard = "Refactor the OAuth middleware to use EKCE instead of the implicit grant."
        ws = [{"word": "EKCE", "score": -0.767, "scale": "token"}]
        self.assertIn("PKCE", self.corrector.apply(heard, word_scores=ws))

        # High confidence stays preserved.
        ws_confident = [{"word": "EKCE", "score": -0.12, "scale": "token"}]
        self.assertEqual(self.corrector.apply(heard, word_scores=ws_confident), heard)

        # Ordinary English sentence with no auth domain stays untouched even with low score.
        ordinary = "Please check EKCE tomorrow morning."
        self.assertEqual(self.corrector.apply(ordinary, word_scores=ws), ordinary)

    def test_overlapping_anchors_do_not_double_count_in_mixed_speech(self) -> None:
        # "Helm" inside "Helm chart" is one phrase, not two independent anchors;
        # `communities -> Kubernetes` (min_anchors=2) must NOT fire in mixed speech.
        mixed = "Check the Helm chart and thank the local communities for their support."
        self.assertEqual(self.corrector.apply(mixed), mixed)

        # With two truly independent anchors ("operator" + "Helm chart"), it still fires.
        k8s_setup = "The communities operator for Postgres needs an updated Helm chart."
        self.assertIn("Kubernetes operator", self.corrector.apply(k8s_setup))

    def test_postgis_excluded_from_phonetic_fallback(self) -> None:
        heard = "Check the Postgaz index and remind Jason to bring the lunch boxes."
        ws = [{"word": "Postgaz", "score": -0.90, "scale": "token"}]
        self.assertEqual(self.corrector.apply(heard, word_scores=ws), heard)

    def test_ambiguous_ordinary_words_and_names_protected_in_mixed_speech(self) -> None:
        protected_cases = [
            "The telephone operator helped local communities during the rollout.",
            "Review the GitHub pull request after you talk to Jason about dinner.",
            "Scale the Kubernetes cluster while the local communities host the festival.",
            "Compile the Rust binary before we book the hotel in Tokyo.",
            "Ask Sergei to review the Rust crate in Cargo.toml.",
            "The cargo flight connects Seattle with Tokyo.",
            "After the GitHub review, have Jason file a report.",
            "The Rust team met with Tokyo officials.",
            "After the GitHub review, thank Jason. File the report tomorrow.",
        ]
        for sentence in protected_cases:
            with self.subTest(sentence=sentence):
                ws = [{"word": w, "score": 0.99, "scale": "word"} for w in sentence.split()]
                self.assertEqual(self.corrector.apply(sentence, word_scores=ws), sentence)

    def test_multi_word_aliases_never_cross_punctuation_or_lose_lead_case(self) -> None:
        # Sentence boundary must never be crossed by a multi-word alias.
        cross = "Check the Helm chart for communities. Operator logs are clean."
        self.assertEqual(self.corrector.apply(cross), cross)

        # Sentence-initial capitalization is preserved on unchanged leading words.
        lead = "Bump tokyo in Cargo.toml before running clippy."
        self.assertEqual(self.corrector.apply(lead), "Bump Tokio in Cargo.toml before running clippy.")

    def test_anchors_do_not_leak_across_sentences(self) -> None:
        # Rust anchor in sentence 1 must not activate Tokyo server in sentence 2,
        # even when sentence 2 has low simulated confidence.
        s1 = "Check the Rust build. The Tokyo server is offline."
        low_s1 = [{"word": w, "score": 0.40, "scale": "word"} for w in s1.split()]
        self.assertEqual(self.corrector.apply(s1, word_scores=low_s1), s1)

        # Kubernetes anchor in sentence 1 fixes ConfigMap in sentence 1 only;
        # sentence 2 stays untouched.
        s2 = "Update the Kubernetes config map. Local communities cluster around the river."
        low_s2 = [{"word": w, "score": 0.40, "scale": "word"} for w in s2.split()]
        self.assertEqual(
            self.corrector.apply(s2, word_scores=low_s2),
            "Update the Kubernetes ConfigMap. Local communities cluster around the river.",
        )

    def test_ambiguous_collocations_require_low_confidence_even_in_same_sentence(self) -> None:
        # High-confidence "Tokyo server" stays untouched even inside a Rust sentence.
        s = "Check the Kubernetes config map Tokyo server settings for Rust."
        high_ws = [{"word": w, "score": 0.99, "scale": "word"} for w in s.split()]
        out, edits = self.corrector.apply_with_edits(s, word_scores=high_ws)
        self.assertEqual(out, "Check the Kubernetes ConfigMap Tokyo server settings for Rust.")
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0][2:], ("config map", "ConfigMap"))

        # Low-confidence "communities cluster" still corrects inside a K8s sentence.
        k8s = "Deploy the Helm chart to the communities cluster using cube cuttle."
        low_ws = [
            {"word": w, "score": 0.45 if w.lower() == "communities" else 0.99, "scale": "word"}
            for w in k8s.split()
        ]
        self.assertEqual(
            self.corrector.apply(k8s, word_scores=low_ws),
            "Deploy the Helm chart to the Kubernetes cluster using kubectl.",
        )

    def test_uncertain_context_word_cannot_trigger_an_alias(self) -> None:
        cases = [
            ("Deploy the Rust binary to the Tokyo server.", "server", None),
            ("During deployment, local communities cluster around the river.", "cluster", None),
            ("Start the Tokyo server with Rust.", "Tokyo", "Start the Tokio server with Rust."),
            ("Deploy to the communities cluster with Helm.", "communities",
             "Deploy to the Kubernetes cluster with Helm."),
        ]
        for text, uncertain, expected in cases:
            for scale, high, low in (("word", 0.99, 0.40), ("token", -0.01, -0.90)):
                with self.subTest(scale=scale, uncertain=uncertain):
                    scores = [
                        {"word": w, "scale": scale,
                         "score": low if w.rstrip(".") == uncertain else high}
                        for w in text.split()
                    ]
                    out, edits = self.corrector.apply_with_edits(text, word_scores=scores)
                    self.assertEqual(out, expected or text)
                    self.assertEqual(len(edits), 1 if expected else 0)

    def test_v2_int8_repairs_only_the_uncertain_technical_span(self) -> None:
        cases = [
            ("Check Ginks ingress with Helm.", "Ginks", "Ginks", "Nginx"),
            ("Check the Ice Chio sidecar in Grafana.", "Chio", "Ice Chio", "Istio"),
            ("Monitor the IceGeo sidecar with Prometheus.", "IceGeo", "IceGeo", "Istio"),
            ("Build the Daker file with BuildKit.", "Daker", "Daker file", "Dockerfile"),
            ("Start FastAPI with yogicorn workers.", "yogicorn", "yogicorn", "uvicorn"),
            ("Check the gRPC Frotobov schema.", "Frotobov", "Frotobov", "protobuf"),
            ("Update the Angular on Rx store with RxJS.", "on", "on Rx", "NgRx"),
        ]
        for text, uncertain, source, target in cases:
            with self.subTest(source=source):
                scores = [{"word": w, "scale": "token", "score": -0.9 if w == uncertain else -0.01}
                          for w in text.split()]
                start = text.index(source)
                span = (start, start + len(source))
                out, edits = self.corrector.apply_with_edits(text, variant="v2-int8", word_scores=scores)
                self.assertEqual(out, text.replace(source, target))
                self.assertEqual(edits, [(*span, source, target)])
                self.assertEqual(self.corrector.apply(
                    text, variant="v2-int8", word_scores=scores, protected=[span],
                ), text)
                self.assertEqual(self.corrector.apply(text, variant="v2-gpu", word_scores=scores), text)
                self.assertEqual(self.corrector.apply(text, variant="v2-int8"), text)
                for entry in scores:
                    entry["score"] = -0.01
                self.assertEqual(self.corrector.apply(text, variant="v2-int8", word_scores=scores), text)

    def test_v2_int8_normalizes_compounds_only_in_framework_context(self) -> None:
        for text, expected in [
            ("Pass the PyTorch data loader to training.", "Pass the PyTorch DataLoader to training."),
            ("Use rustup to switch the tool chain.", "Use rustup to switch the toolchain."),
            ("Pin the Rust tool chain with rustc.", "Pin the Rust toolchain with rustc."),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.corrector.apply(text, variant="v2-int8"), expected)
                self.assertEqual(self.corrector.apply(text, variant="v2-gpu"), text)
                self.assertEqual(self.corrector.apply(text), text)

    def test_v2_int8_rejects_weak_context_and_sentence_or_clause_boundaries(self) -> None:
        for text in [
            "Helm is installed. Restart the Minx ingress.",
            "Check Ginks, ingress is managed by Helm.",
            "Check the Ice Geo. Sidecar metrics are in Prometheus.",
            "We put the Daker file in the container image.",
            "The Angular team relies on Rx store data for RxJS.",
            "Use rustup before checking the tool chain on the bench.",
            "Use rustup to switch. The tool chain broke.",
            "The PyTorch demo needs a data loader.",
            "Can Sherry pick the GitHub commit for tomorrow?",
            "Check the virtual length of the Python simulation.",
        ]:
            with self.subTest(text=text):
                scores = [{"word": w, "scale": "token", "score": -0.9} for w in text.split()]
                self.assertEqual(self.corrector.apply(text, variant="v2-int8", word_scores=scores), text)

    def test_replacement_level_scorer_catches_adjacent_false_positive(self) -> None:
        import sys
        scripts_dir = str(Path(__file__).resolve().parent.parent / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from dev_vocab_bench import _score_replacements_positionally

        before = "Check the Kubernetes config map Tokyo server settings for Rust."
        ref = "Check the Kubernetes ConfigMap Tokyo server settings for Rust."
        edits = [
            (21, 31, "config map", "ConfigMap"),
            (32, 44, "Tokyo server", "Tokio server"),
        ]
        scored = _score_replacements_positionally(ref, before, edits)
        self.assertEqual(scored, [
            ("config map", "ConfigMap", True),
            ("Tokyo server", "Tokio server", False),
        ])

    def test_shipped_require_low_conf_aliases_protect_confident_ordinary_speech(self) -> None:
        # "red is" in databases domain requires low ASR confidence.
        mixed = "Check the Postgres theme because the red is too bright."
        high_ws = [{"word": w, "score": 0.99, "scale": "word"} for w in mixed.split()]
        self.assertEqual(self.corrector.apply(mixed, word_scores=high_ws), mixed)

        # Same alias fires when ASR confidence is low on "red"/"is".
        misheard = "Check the Postgres index and cache reads in red is."
        low_ws = [
            {"word": w, "score": 0.45 if w.strip(".").lower() in {"red", "is"} else 0.99, "scale": "word"}
            for w in misheard.split()
        ]
        self.assertEqual(
            self.corrector.apply(misheard, word_scores=low_ws),
            "Check the Postgres index and cache reads in Redis.",
        )

    def test_require_low_conf_alias_gate(self) -> None:
        custom = DevVocabCorrector({
            "version": 1,
            "domains": {
                "demo": {
                    "anchors": ["kubectl"],
                    "aliases": {
                        "ambig": {"to": "AmbigTech", "min_anchors": 1, "require_low_conf": True},
                    },
                    "terms": [],
                }
            },
        })
        text = "Run kubectl on ambig."
        # No scores or high confidence -> preserved
        self.assertEqual(custom.apply(text), text)
        self.assertEqual(
            custom.apply(text, word_scores=[{"word": "ambig", "score": 0.95, "scale": "word"}]),
            text,
        )
        # Low confidence + active anchor -> corrected
        self.assertEqual(
            custom.apply(text, word_scores=[{"word": "ambig", "score": 0.45, "scale": "word"}]),
            "Run kubectl on AmbigTech.",
        )

    def test_merged_sentencepiece_token_alignment(self) -> None:
        heard = "Check kubectl logs for the Trifig ingress pod and reload the YAML config."
        ws = [
            {"word": "Trifigingress", "score": -0.841, "scale": "token"},
        ]
        out = self.corrector.apply(heard, word_scores=ws)
        self.assertIn("Traefik ingress", out)

    def test_token_word_scores_uses_min_subword_logprob(self) -> None:
        result = SimpleNamespace(
            text="use EKCE",
            tokens=["▁use", "▁E", "K", "C", "E"],
            logprobs=[-0.01, -0.77, -0.05, -0.06, -0.07],
        )
        scores = parakeet.token_word_scores(result)
        self.assertEqual(scores, [
            {"word": "use", "score": -0.01, "scale": "token"},
            {"word": "EKCE", "score": -0.77, "scale": "token"},
        ])

    def test_user_lexicon_precedence_and_span_protection(self) -> None:
        # User explicitly wants `pytest -> pie test` and `communities -> my-team`.
        text = "Run pytest on the FastAPI endpoints for communities cluster Helm deployment."
        user_pairs = [("pytest", "pie test"), ("communities", "my-team")]
        after_user, protected = substitute_with_spans(text, user_pairs)
        self.assertIn("pie test", after_user)
        self.assertIn("my-team", after_user)
        after_dev = self.corrector.apply(after_user, protected=protected)
        # Dev corrector must NOT revert user's `pie test` back to `pytest` or touch `my-team`.
        self.assertIn("pie test", after_dev)
        self.assertIn("my-team", after_dev)

    def test_scale_5000_terms_under_2ms_p95(self) -> None:
        base = json.loads(VOCAB_PATH.read_text(encoding="utf-8"))
        # Expand to 5,000 terms across the 8 domains
        domains = list(base["domains"].keys())
        per_domain = 5000 // len(domains)
        for idx, d in enumerate(domains):
            extra = [f"SynthDevTerm{idx}_{j}" for j in range(per_domain)]
            base["domains"][d]["terms"].extend(extra)
        scaled = DevVocabCorrector(base)

        samples = [
            "Refactor the OAuth middleware to use EKCE instead of the implicit bread, then redeploy to staging.",
            "Deploy the Helm chart to the communities cluster using cube cuttle.",
            "Run pie test on the Fast API endpoints and check my pie errors.",
            "These communities need support and the apple pie tastes good.",
            "Check the Kubectel pod status and Redys cache latency in staging.",
        ]
        scores = [{"word": "EKCE", "score": 0.45, "scale": "word"}]
        # Warmup
        for s in samples:
            scaled.apply(s, word_scores=scores)
        times_ms = []
        for _ in range(40):
            for s in samples:
                t0 = time.perf_counter()
                scaled.apply(s, word_scores=scores)
                times_ms.append((time.perf_counter() - t0) * 1000.0)
        p95 = float(np.percentile(times_ms, 95))
        self.assertLess(p95, 2.0, f"5k-term p95 latency {p95:.3f} ms exceeded 2.0 ms budget")

    def test_underscore_anchor_activates_rust_domain(self) -> None:
        heard = "Use parking_lot with the tokyo runtime."
        self.assertEqual(self.corrector.apply(heard), "Use parking_lot with the Tokio runtime.")

    def test_align_word_scores_handles_many_removed_words_and_split_compounds(self) -> None:
        heard = "Check the cert-manager pod with Kubectel in Kubernetes."
        ws = [
            {"word": "Um", "score": 0.9, "scale": "word"},
            {"word": "uh", "score": 0.9, "scale": "word"},
            {"word": "erm", "score": 0.9, "scale": "word"},
            {"word": "hmm", "score": 0.9, "scale": "word"},
            {"word": "mmm", "score": 0.9, "scale": "word"},
            {"word": "Check", "score": 0.95, "scale": "word"},
            {"word": "the", "score": 0.95, "scale": "word"},
            {"word": "cert", "score": 0.90, "scale": "word"},
            {"word": "manager", "score": 0.91, "scale": "word"},
            {"word": "pod", "score": 0.95, "scale": "word"},
            {"word": "with", "score": 0.95, "scale": "word"},
            {"word": "Kubectel", "score": 0.40, "scale": "word"},
            {"word": "in", "score": 0.95, "scale": "word"},
            {"word": "Kubernetes", "score": 0.95, "scale": "word"},
        ]
        out = self.corrector.apply(heard, word_scores=ws)
        self.assertIn("kubectl", out)

    def test_stage_b_preserves_sentence_initial_capitalization(self) -> None:
        heard = "Kubectel failed on the Kubernetes pod. Kubectel timed out in Helm."
        ws = [
            {"word": "Kubectel", "score": 0.40, "scale": "word"},
            {"word": "failed", "score": 0.95, "scale": "word"},
            {"word": "on", "score": 0.95, "scale": "word"},
            {"word": "the", "score": 0.95, "scale": "word"},
            {"word": "Kubernetes", "score": 0.95, "scale": "word"},
            {"word": "pod", "score": 0.95, "scale": "word"},
            {"word": "Kubectel", "score": 0.40, "scale": "word"},
            {"word": "timed", "score": 0.95, "scale": "word"},
            {"word": "out", "score": 0.95, "scale": "word"},
            {"word": "in", "score": 0.95, "scale": "word"},
            {"word": "Helm", "score": 0.95, "scale": "word"},
        ]
        out = self.corrector.apply(heard, word_scores=ws)
        self.assertEqual(out, "Kubectl failed on the Kubernetes pod. Kubectl timed out in Helm.")


class ParakeetIntegrationTests(unittest.TestCase):
    def _fake_audio(self) -> np.ndarray:
        return np.ones(1600, dtype=np.float32) * 0.05

    def test_onnx_transcriber_applies_dev_vocab_and_preserves_decode_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lex_path = Path(tmp) / "lexicon.txt"
            lex_path.write_text("staging -> prod-stage\n", encoding="utf-8")
            t = parakeet.ParakeetTranscriber("v2-int8", lexicon=Lexicon(lex_path), dev_vocab=True)
            t._model = SimpleNamespace(
                recognize=lambda block, sample_rate=16000: SimpleNamespace(
                    text="Refactor the OAuth middleware to use EKCE instead of the implicit bread in staging.",
                    tokens=["▁Refactor", "▁the", "▁OAuth", "▁middleware", "▁to", "▁use", "▁EKCE",
                            "▁instead", "▁of", "▁the", "▁implicit", "▁bread", "▁in", "▁staging."],
                    logprobs=[-0.05, -0.02, -0.08, -0.04, -0.02, -0.03, -0.75,
                              -0.02, -0.01, -0.01, -0.05, -0.60, -0.02, -0.04],
                )
            )
            out = t.text(self._fake_audio(), final=True)
            self.assertEqual(
                out,
                "Refactor the OAuth middleware to use PKCE instead of the implicit grant in prod-stage.",
            )
            decode = t.take_decode()
            assert decode is not None
            self.assertIn("EKCE", decode["heard"])
            self.assertEqual(decode["corrected"], out)
            self.assertTrue(decode["word_scores"])

    def test_cpu_phrase_corrections_are_specific_to_v2_int8(self) -> None:
        raw = "Restart the Minx ingress with Helm."
        for variant, enabled, expected in (
            ("v2-int8", True, "Restart the Nginx ingress with Helm."),
            ("v2-int8", False, raw),
            ("int8", True, raw),
        ):
            with self.subTest(variant=variant, enabled=enabled):
                t = parakeet.ParakeetTranscriber(
                    variant, lexicon=Lexicon(Path("/nonexistent/lex")), dev_vocab=enabled,
                )
                t._model = SimpleNamespace(
                    recognize=lambda block, sample_rate=16000: SimpleNamespace(
                        text=raw, tokens=["▁" + w for w in raw.split()],
                        logprobs=[-0.01, -0.01, -0.85, -0.01, -0.01, -0.01],
                    )
                )
                self.assertEqual(t.text(self._fake_audio(), final=True), expected)

    def test_transcriber_dev_vocab_toggle_off(self) -> None:
        t = parakeet.ParakeetTranscriber("v2-int8", lexicon=Lexicon(Path("/nonexistent/lex")), dev_vocab=False)
        raw = "Refactor the OAuth middleware to use PKCE instead of the implicit bread."
        t._model = SimpleNamespace(
            recognize=lambda block, sample_rate=16000: SimpleNamespace(
                text=raw, tokens=[], logprobs=[-0.05],
            )
        )
        out = t.text(self._fake_audio(), final=True)
        self.assertEqual(out, raw)

    def test_gpu_transcriber_uses_shared_post_decode_hook(self) -> None:
        class FakeHelper:
            alive = True

            def recognise(self, block):
                return {
                    "text": "Run Kubectel apply on the Kubernetes deployment manifest.",
                    "words": [
                        {"word": "Run", "conf": 0.99},
                        {"word": "Kubectel", "conf": 0.42},
                        {"word": "apply", "conf": 0.95},
                        {"word": "on", "conf": 0.99},
                        {"word": "the", "conf": 0.99},
                        {"word": "Kubernetes", "conf": 0.94},
                        {"word": "deployment", "conf": 0.98},
                        {"word": "manifest.", "conf": 0.99},
                    ],
                }

            def stop(self):
                pass

        t = parakeet.ParakeetGpuTranscriber(
            backend="metal",
            lexicon=Lexicon(Path("/nonexistent/lex")),
            starter=lambda _b, _d: FakeHelper(),
            variant="v2-gpu",
            dev_vocab=True,
        )
        out = t.text(self._fake_audio(), final=True)
        self.assertEqual(out, "Run kubectl apply on the Kubernetes deployment manifest.")
        decode = t.take_decode()
        assert decode is not None
        self.assertIn("Kubectel", decode["heard"])
        self.assertEqual(decode["corrected"], out)
        self.assertEqual(len(decode["word_scores"]), 8)


class ProfileDevVocabTests(unittest.TestCase):
    def test_profile_dev_vocab_default_and_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p_path = Path(tmp) / "profile.json"
            p = Profile(p_path)
            self.assertTrue(p.dev_vocab)
            p.dev_vocab = False
            self.assertTrue(p.save())

            reloaded = Profile(p_path)
            self.assertTrue(reloaded.load())
            self.assertFalse(reloaded.dev_vocab)

    def test_home_settings_dev_vocab_endpoint_updates_profile_and_live_asr(self) -> None:
        from flow.home.services.settings import SettingsService

        with tempfile.TemporaryDirectory() as tmp:
            profile = Profile(Path(tmp) / "profile.json")
            asr = SimpleNamespace(dev_vocab=True)
            session = SimpleNamespace(profile=profile, asr=asr)
            fake_api = SimpleNamespace(
                session=session,
                _need_profile=lambda: profile,
                _call=lambda fn: fn(),
                _save=lambda: profile.save(),
                settings=lambda _body: {"dev_vocab": profile.dev_vocab},
            )
            svc = SettingsService(fake_api)

            res = svc.set_dev_vocab({"on": False})
            self.assertFalse(res["dev_vocab"])
            self.assertFalse(profile.dev_vocab)
            self.assertFalse(asr.dev_vocab)

            reloaded = Profile(profile.path)
            self.assertTrue(reloaded.load())
            self.assertFalse(reloaded.dev_vocab)

            res_on = svc.set_dev_vocab({"on": True})
            self.assertTrue(res_on["dev_vocab"])
            self.assertTrue(asr.dev_vocab)

    def test_cli_flag_and_home_speech_ui_present(self) -> None:
        root = Path(__file__).resolve().parent.parent
        main_src = (root / "flow" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("--no-dev-vocab", main_src)
        js_src = (root / "flow" / "home" / "static" / "settings_speech_agent.js").read_text(encoding="utf-8")
        self.assertIn("dev-vocab-toggle", js_src)
        self.assertIn("settings/dev_vocab", js_src)


if __name__ == "__main__":
    unittest.main()
