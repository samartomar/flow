"""Context-aware developer vocabulary post-processor for Flow.

Pure Python stdlib + `flow.phonetic`. Zero new runtime dependencies, no network calls,
and no foreground-app / window-title guessing ("You choose, Flow does not guess").

Two independent signals gate every automatic correction:
  1. Domain context: at least `min_anchors` independent technical anchor terms from the
     same domain must appear elsewhere in the utterance (excluding the span being
     considered, so a word can never self-activate).
  2. Match evidence: either (a) an explicit known ASR misrecognition phrase in that
     active domain, or (b) a phonetic match via Double Metaphone + similarity strictly
     gated by low per-word ASR confidence from `word_scores`.

User-declared corrections from `~/.flow/lexicon.txt` always take precedence via
`protected` character spans.
"""

from __future__ import annotations

import difflib
import json
import math
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Mapping, Sequence

from .phonetic import double_metaphone

VOCAB_PATH = Path(__file__).resolve().parent / "dev_vocab.json"

#: Default thresholds swept against stock Parakeet v2-gpu (Metal) and v2-int8 (ONNX CPU)
#: on the developer-dictation + ambiguous-negative + held-out + 300-clip EDACC benchmarks:
#:   - v2-gpu word conf (min token prob): misses p50=0.631, negatives min=0.761
#:     -> word_conf_max=0.62
#:   - v2-int8 token min_score (min token log-prob, matching parakeet.cpp's min-over-tokens
#:     aggregation): ln(0.62) ≈ -0.48 puts CPU and GPU on the same mathematical scale.
DEFAULT_WORD_CONF_MAX = 0.62
DEFAULT_TOKEN_LOGPROB_MAX = -0.48
DEFAULT_PHONETIC_MIN_SIM = 0.75

#: Token pattern keeping dotted/hyphenated/underscored tech identifiers (`pyproject.toml`,
#: `next.js`, `cert-manager`, `parking_lot`) intact while stripping surrounding punctuation.
_TOKEN_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._'-]*[A-Za-z0-9_]|[A-Za-z0-9_]")

#: Common ordinary English words that must never be phonetically rewritten even if
#: spoken with low ASR confidence inside a technical sentence.
_COMMON_WORDS = frozenset({
    "about", "above", "after", "again", "against", "almost", "already", "also",
    "always", "another", "around", "because", "before", "being", "below", "between",
    "both", "build", "check", "could", "create", "delete", "deploy", "does", "doing",
    "done", "down", "during", "each", "either", "else", "enable", "error", "errors",
    "every", "file", "files", "first", "fixed", "format", "from", "function", "good",
    "great", "group", "handler", "have", "here", "high", "image", "index", "input",
    "inside", "install", "instead", "into", "just", "keep", "know", "last", "later",
    "layout", "left", "less", "like", "line", "lines", "list", "local", "logs", "long",
    "look", "made", "main", "make", "many", "merge", "metrics", "migrate", "model",
    "models", "module", "more", "most", "move", "much", "must", "name", "need", "needs",
    "never", "next", "node", "none", "only", "open", "other", "output", "over", "page",
    "part", "pass", "path", "plan", "please", "point", "port", "push", "pushing",
    "query", "quick", "read", "ready", "really", "redeploy", "refactor", "remove",
    "replace", "repo", "request", "restart", "result", "return", "review", "reviews",
    "right", "role", "route", "router", "running", "same", "scale", "scaling", "schema",
    "schemas", "script", "search", "second", "secret", "secrets", "server", "service",
    "setup", "should", "show", "since", "size", "small", "some", "something", "spec",
    "staging", "start", "state", "static", "status", "still", "stop", "store", "stored",
    "string", "struct", "support", "switch", "sync", "system", "table", "tables",
    "take", "task", "tasks", "test", "tests", "than", "that", "their", "them", "then",
    "there", "these", "they", "thing", "think", "this", "those", "through", "time",
    "token", "tokens", "tool", "tools", "type", "under", "until", "update", "updated",
    "using", "valid", "validate", "value", "values", "verify", "version", "very",
    "want", "watch", "well", "were", "what", "when", "where", "which", "while", "will",
    "with", "within", "without", "word", "words", "work", "worker", "workers", "works",
    "would", "write", "your",
})


@dataclass(frozen=True)
class _Token:
    start: int
    end: int
    raw: str
    norm: str
    sent_id: int = 0


@dataclass(frozen=True)
class _AliasRule:
    domain: str
    target: str
    min_anchors: int
    low_conf_offsets: tuple[int, ...] | None = None


@dataclass(frozen=True)
class _PhoneticTerm:
    canonical: str
    norm: str
    primary: str
    alternate: str


def _norm_token(word: str) -> str:
    return word.strip(".,!?;:\"'()[]{}").lower()


_ISTIO_CONTEXT = frozenset({"kubernetes", "prometheus", "grafana"})

_SENT_BREAK_RE = re.compile(r"[.!?\n\r]")


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    sent_id = 0
    prev_end = 0
    for m in _TOKEN_RE.finditer(text):
        if tokens and _SENT_BREAK_RE.search(text[prev_end:m.start()]):
            sent_id += 1
        tokens.append(_Token(m.start(), m.end(), m.group(0), m.group(0).lower(), sent_id))
        prev_end = m.end()
    return tokens


_COMPACT_SEP_RE = re.compile(r"[._'-]")


def _valid_score(entry: Mapping[str, object]) -> tuple[float, str] | None:
    raw_score = entry.get("score")
    if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
        val = float(raw_score)
        if math.isfinite(val):
            return val, str(entry.get("scale", "word"))
    return None


def _match_word_score(
    tok_norm: str,
    ws_norms: Sequence[str],
    word_scores: Sequence[Mapping[str, object]],
    j: int,
) -> tuple[tuple[float, str] | None, int] | None:
    """Try matching `tok_norm` at `word_scores[j]`. Returns `(score_entry, next_ws_idx)` or None."""
    w_norm = ws_norms[j]
    if w_norm == tok_norm or (w_norm and tok_norm in w_norm.split()):
        return _valid_score(word_scores[j]), j + 1
    # Handle merged SentencePiece tokens where a subword lacked a leading space
    # (e.g. `Trifigingress` while text has `Trifig ingress`).
    if w_norm and len(tok_norm) >= 3:
        if w_norm.startswith(tok_norm):
            return _valid_score(word_scores[j]), j
        if w_norm.endswith(tok_norm):
            return _valid_score(word_scores[j]), j + 1
        if tok_norm in w_norm:
            return _valid_score(word_scores[j]), j
    # Handle split ASR tokens for a single compound identifier (`cert-manager` -> `cert` `manager`,
    # `pyproject.toml` -> `pyproject` `.` `toml`).
    compact_tok = _COMPACT_SEP_RE.sub("", tok_norm)
    if w_norm and len(compact_tok) > len(w_norm) and compact_tok.startswith(_COMPACT_SEP_RE.sub("", w_norm)):
        combined = _COMPACT_SEP_RE.sub("", w_norm)
        parts = [j]
        k = j + 1
        limit = min(len(ws_norms), j + 6)
        while k < limit and len(combined) < len(compact_tok):
            piece = _COMPACT_SEP_RE.sub("", ws_norms[k])
            if piece:
                if not compact_tok.startswith(combined + piece):
                    break
                combined += piece
                parts.append(k)
            k += 1
        if combined == compact_tok and len(parts) > 1:
            entries = [s for idx in parts if (s := _valid_score(word_scores[idx])) is not None]
            if entries:
                min_entry = min(entries, key=lambda item: item[0])
                return min_entry, k
            return None, k
    return None


def _align_word_scores(
    tokens: Sequence[_Token], word_scores: Sequence[Mapping[str, object]]
) -> list[tuple[float, str] | None]:
    """Align ASR `word_scores` entries to tokenized words in O(N)."""
    aligned: list[tuple[float, str] | None] = [None] * len(tokens)
    if not tokens or not word_scores:
        return aligned

    ws_norms = [_norm_token(str(entry.get("word", ""))) for entry in word_scores]
    ws_idx = 0
    n_ws = len(word_scores)
    n_tok = len(tokens)
    for t_idx, tok in enumerate(tokens):
        if ws_idx >= n_ws:
            break
        # Fast path: look ahead up to 4 entries for a match.
        fast_limit = min(n_ws, ws_idx + 4)
        matched = None
        for j in range(ws_idx, fast_limit):
            matched = _match_word_score(tok.norm, ws_norms, word_scores, j)
            if matched is not None:
                break
        if matched is None and fast_limit < n_ws:
            # Handle >4 removed/rewritten words without jumping over entries that match upcoming tokens.
            upcoming = {t.norm for t in tokens[t_idx + 1 : min(n_tok, t_idx + 6)]}
            for j in range(fast_limit, n_ws):
                cand = _match_word_score(tok.norm, ws_norms, word_scores, j)
                if cand is not None:
                    skipped = ws_norms[ws_idx:j]
                    if not any(w and w in upcoming for w in skipped):
                        matched = cand
                    break
        if matched is not None:
            aligned[t_idx], ws_idx = matched
    return aligned


def _metaphone_close(a: str, b: str) -> bool:
    """True if two Double Metaphone codes are identical or within 1 edit (same length +/-1)."""
    if not a or not b:
        return False
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1 or max(len(a), len(b)) < 3:
        return False
    # Fast single-edit / substitution check
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    shorter, longer = (a, b) if len(a) < len(b) else (b, a)
    i = j = diffs = 0
    while i < len(shorter) and j < len(longer):
        if shorter[i] == longer[j]:
            i += 1
            j += 1
        else:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
    return True


def _is_contiguous_phrase(text: str, tokens: Sequence[_Token], start: int, end: int) -> bool:
    """True when adjacent tokens in `[start, end)` are separated only by whitespace.

    Prevents multi-word aliases and anchors from crossing sentence or clause boundaries
    such as periods, commas, semicolons, or newlines.
    """
    for k in range(start, end - 1):
        gap = text[tokens[k].end:tokens[k + 1].start]
        if not gap or not gap.isspace() or "\n" in gap or "\r" in gap:
            return False
    return True


def _preserve_lead_case(original: str, replacement: str) -> str:
    """Preserve sentence-initial capitalization on an unchanged leading word."""
    if not original or not replacement or not original[0].isupper() or not replacement[0].islower():
        return replacement
    orig_first = original.split(None, 1)[0]
    repl_first = replacement.split(None, 1)[0]
    if orig_first.lower() == repl_first.lower():
        return replacement[0].upper() + replacement[1:]
    return replacement
def _overlaps(a: tuple[int, int], spans: Sequence[tuple[int, int]]) -> bool:
    s0, e0 = a
    return any(s0 < e1 and s1 < e0 for s1, e1 in spans)


class DevVocabCorrector:
    """Pre-indexed, domain-grouped contextual developer vocabulary corrector."""

    def __init__(
        self,
        data: Mapping[str, object],
        *,
        word_conf_max: float = DEFAULT_WORD_CONF_MAX,
        token_logprob_max: float = DEFAULT_TOKEN_LOGPROB_MAX,
        phonetic_min_sim: float = DEFAULT_PHONETIC_MIN_SIM,
    ) -> None:
        self.word_conf_max = word_conf_max
        self.token_logprob_max = token_logprob_max
        self.phonetic_min_sim = phonetic_min_sim

        # Pre-indexed structures (built once at load time):
        # 1. anchor_index: tuple[lower_words] -> tuple[domain_names]
        anchor_map: dict[tuple[str, ...], list[str]] = {}
        self._max_anchor_len = 1

        # 2. alias_index: tuple[lower_words] -> list[_AliasRule]
        alias_map: dict[tuple[str, ...], list[_AliasRule]] = {}
        self._max_alias_len = 1

        # 3. Phonetic indices per domain:
        #    - exact_phonetic[domain][metaphone_key] -> list[_PhoneticTerm]
        #    - domain_terms[domain] -> list[_PhoneticTerm]
        self._exact_phonetic: dict[str, dict[str, list[_PhoneticTerm]]] = {}
        self._domain_terms: dict[str, list[_PhoneticTerm]] = {}
        self._canonical_lower: set[str] = set()

        domains = data.get("domains")
        if not isinstance(domains, Mapping):
            domains = {}

        for domain, cfg in domains.items():
            if not isinstance(cfg, Mapping):
                continue

            for anchor in cfg.get("anchors") or ():
                if not isinstance(anchor, str):
                    continue
                key = tuple(t.norm for t in _tokenize(anchor))
                if not key:
                    continue
                self._max_anchor_len = max(self._max_anchor_len, len(key))
                bucket = anchor_map.setdefault(key, [])
                if domain not in bucket:
                    bucket.append(domain)

            aliases = cfg.get("aliases") or {}
            if isinstance(aliases, Mapping):
                for wrong, spec in aliases.items():
                    if not isinstance(wrong, str):
                        continue
                    if isinstance(spec, str):
                        target, min_anchors, require_low_conf = spec, 1, False
                    elif isinstance(spec, Mapping):
                        target = str(spec.get("to", "")).strip()
                        min_anchors = int(spec.get("min_anchors", 1))
                        require_low_conf = bool(spec.get("require_low_conf", False))
                    else:
                        continue
                    if not target:
                        continue
                    key = tuple(t.norm for t in _tokenize(wrong))
                    if not key:
                        continue
                    low_conf_offsets = None
                    if require_low_conf:
                        # Unchanged context (e.g. "server" in "Tokyo server") cannot
                        # justify a correction. For merged words like "red is" → "Redis",
                        # either source word can supply the low-confidence signal.
                        replacement = tuple(t.norm for t in _tokenize(target))
                        low_conf_offsets = tuple(
                            i for i, word in enumerate(key)
                            if len(key) != len(replacement) or word != replacement[i]
                        )
                    self._max_alias_len = max(self._max_alias_len, len(key))
                    alias_map.setdefault(key, []).append(
                        _AliasRule(
                            domain=domain,
                            target=target,
                            min_anchors=min_anchors,
                            low_conf_offsets=low_conf_offsets,
                        )
                    )

            no_phonetic = {
                str(w).strip().lower()
                for w in (cfg.get("no_phonetic") or ())
                if isinstance(w, str)
            }
            exact_idx: dict[str, list[_PhoneticTerm]] = {}
            term_list: list[_PhoneticTerm] = []
            for term in cfg.get("terms") or ():
                if not isinstance(term, str) or not term.strip():
                    continue
                clean_term = term.strip()
                norm = clean_term.lower()
                self._canonical_lower.add(norm)
                # Phonetic fallback is single-word only, length >= 4, not excluded
                if " " in clean_term or len(norm) < 4 or norm in no_phonetic:
                    continue
                p_key, a_key = double_metaphone(clean_term)
                if not p_key or len(p_key) < 3:
                    continue
                entry = _PhoneticTerm(
                    canonical=clean_term, norm=norm, primary=p_key, alternate=a_key
                )
                term_list.append(entry)
                for k in {p_key, a_key}:
                    if k:
                        exact_idx.setdefault(k, []).append(entry)

            self._exact_phonetic[domain] = exact_idx
            self._domain_terms[domain] = term_list

        self._anchor_index: dict[tuple[str, ...], tuple[str, ...]] = {
            k: tuple(v) for k, v in anchor_map.items()
        }
        self._alias_index: dict[tuple[str, ...], tuple[_AliasRule, ...]] = {
            k: tuple(v) for k, v in alias_map.items()
        }

    @classmethod
    def from_file(
        cls,
        path: Path | str = VOCAB_PATH,
        *,
        word_conf_max: float = DEFAULT_WORD_CONF_MAX,
        token_logprob_max: float = DEFAULT_TOKEN_LOGPROB_MAX,
        phonetic_min_sim: float = DEFAULT_PHONETIC_MIN_SIM,
    ) -> DevVocabCorrector:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            data,
            word_conf_max=word_conf_max,
            token_logprob_max=token_logprob_max,
            phonetic_min_sim=phonetic_min_sim,
        )

    def _detect_anchors(
        self, text: str, tokens: Sequence[_Token]
    ) -> dict[str, list[tuple[int, int, int]]]:
        """Return `{domain: [(tok_start, tok_end, sent_id), ...]}` for all anchor occurrences."""
        n = len(tokens)
        norms = [t.norm for t in tokens]
        hits: dict[str, list[tuple[int, int, int]]] = {}
        max_len = min(self._max_anchor_len, n)
        for length in range(1, max_len + 1):
            for i in range(n - length + 1):
                if length > 1 and not _is_contiguous_phrase(text, tokens, i, i + length):
                    continue
                domains = self._anchor_index.get(tuple(norms[i:i + length]))
                if domains:
                    span = (i, i + length, tokens[i].sent_id)
                    for d in domains:
                        hits.setdefault(d, []).append(span)
        return hits

    @staticmethod
    def _independent_anchor_count(
        anchor_hits: Mapping[str, Sequence[tuple[int, int, int]]],
        domain: str,
        tok_start: int,
        tok_end: int,
        sent_id: int,
    ) -> int:
        """Count maximum non-overlapping anchor spans in `domain` within the same sentence
        outside `[tok_start, tok_end)`.

        Prevents both overlapping anchors (`helm` inside `helm chart`) from double-counting
        and anchors in one sentence from leaking into an unrelated sentence.
        """
        spans = anchor_hits.get(domain)
        if not spans:
            return 0
        outside = [
            (s0, e0) for s0, e0, sid in spans
            if sid == sent_id and (e0 <= tok_start or s0 >= tok_end)
        ]
        if not outside:
            return 0
        outside.sort(key=lambda span: (span[1], span[0]))
        count = 0
        last_end = -1
        for s0, e0 in outside:
            if s0 >= last_end:
                count += 1
                last_end = e0
        return count

    def _is_low_confidence(self, score_entry: tuple[float, str] | None) -> bool:
        if score_entry is None:
            return False
        score, scale = score_entry
        if scale == "token":
            return score <= self.token_logprob_max
        return score <= self.word_conf_max

    def _best_phonetic_match(
        self, token: _Token, active_domains: Sequence[str]
    ) -> str | None:
        """Find a unique high-similarity phonetic candidate in `active_domains`."""
        heard = token.raw
        norm = token.norm
        if len(norm) < 4 or norm in _COMMON_WORDS or norm in self._canonical_lower:
            return None
        p_heard, a_heard = double_metaphone(heard)
        if not p_heard or len(p_heard) < 3:
            return None
        heard_keys = {p_heard, a_heard}

        # Collect candidate terms from active domains:
        # 1. Exact Double Metaphone bucket (O(1) per domain).
        seen: set[str] = set()
        candidates: list[_PhoneticTerm] = []
        for domain in active_domains:
            exact_idx = self._exact_phonetic.get(domain)
            if exact_idx:
                for key in heard_keys:
                    for term in exact_idx.get(key, ()):
                        if term.canonical not in seen:
                            seen.add(term.canonical)
                            candidates.append(term)

        # 2. If no exact phonetic hit, check 1-edit metaphone neighbors in active domains
        #    (only runs on low-confidence tokens, typically 0-2 per utterance).
        if not candidates:
            len_norm = len(norm)
            for domain in active_domains:
                for term in self._domain_terms.get(domain, ()):
                    if abs(len(term.norm) - len_norm) > 2:
                        continue
                    if _metaphone_close(p_heard, term.primary) or (
                        a_heard and _metaphone_close(a_heard, term.alternate)
                    ):
                        if term.canonical not in seen:
                            seen.add(term.canonical)
                            candidates.append(term)

        if not candidates:
            return None

        best_score = 0.0
        second_score = 0.0
        best_term: str | None = None
        for term in candidates:
            if term.norm == norm:
                return None
            # Blend phonetic similarity with orthographic ratio so accidental
            # metaphone collisions on unrelated spellings cannot fire.
            orth = difflib.SequenceMatcher(None, norm, term.norm).ratio()
            # Exact metaphone match allows slightly lower orthography (e.g. Kubectel/kubectl),
            # while near-metaphone requires stronger orthographic match (e.g. EKCE/PKCE, Rustfant/rustfmt).
            exact_meta = bool(heard_keys & {term.primary, term.alternate})
            if exact_meta:
                if orth < 0.55:
                    continue
                keyed = difflib.SequenceMatcher(None, p_heard, term.primary).ratio()
                score = max(orth, 0.5 + 0.5 * keyed * max(orth, 0.5))
            else:
                if orth < 0.65:
                    continue
                score = orth

            if score > best_score:
                second_score = best_score
                best_score = score
                best_term = term.canonical
            elif score > second_score:
                second_score = score

        if best_term is None or best_score < self.phonetic_min_sim:
            return None
        # Conservative tie-break: if two distinct terms are almost tied, abstain.
        if second_score > 0.0 and (best_score - second_score) < 0.03:
            return None
        return best_term

    def _v2_int8_phrases(
        self, text: str, tokens: Sequence[_Token], norms: Sequence[str],
        aligned: Sequence[tuple[float, str] | None] | None,
    ) -> Iterator[tuple[int, int, str]]:
        """Yield token ranges for v2-int8 confusions, using only same-sentence context."""
        context: set[str] = set()
        for i, tok in enumerate(tokens):
            if i == 0 or tok.sent_id != tokens[i - 1].sent_id:
                context = set()
                for j in range(i, len(tokens)):
                    if tokens[j].sent_id != tok.sent_id:
                        break
                    context.add(norms[j])
                    if j > i and _is_contiguous_phrase(text, tokens, j - 1, j + 1):
                        context.add(norms[j - 1] + " " + norms[j])

            word = tok.norm
            following = (norms[i + 1] if i + 1 < len(tokens)
                         and _is_contiguous_phrase(text, tokens, i, i + 2) else "")
            previous = (norms[i - 1] if i and _is_contiguous_phrase(text, tokens, i - 1, i + 1)
                        else "")
            third = (norms[i + 2] if following and i + 2 < len(tokens)
                     and _is_contiguous_phrase(text, tokens, i + 1, i + 3) else "")

            # These two compound spellings preserve the recognized words.
            if previous == "pytorch" and word == "data" and following == "loader":
                yield i, i + 2, "DataLoader"
            if (word == "tool" and following == "chain"
                    and context.intersection(("rustup", "rust up", "rustfmt", "rustc", "cargo clippy"))):
                if previous == "rust" or (
                    previous == "the" and i >= 2
                    and norms[i - 2] in ("switch", "install", "upgrade", "pin", "update")
                    and _is_contiguous_phrase(text, tokens, i - 2, i)
                ):
                    yield i, i + 2, "toolchain"

            # In "ice chio" the uncertain sound is the second token.
            if (word == "ice" and following in ("geo", "chio") and third == "sidecar"
                    and not context.isdisjoint(_ISTIO_CONTEXT)
                    and aligned and self._is_low_confidence(aligned[i + 1])):
                yield i, i + 2, "Istio"

            if not aligned or not self._is_low_confidence(aligned[i]):
                continue
            if (word in ("minx", "ginks") and following == "ingress"
                    and context.intersection(("helm", "kubernetes", "kubectl", "k8s"))):
                yield i, i + 1, "Nginx"
            elif (word in ("daker", "decur", "decre") and following == "file"
                  and context.intersection(("container image", "buildkit", "build kit"))
                  and context.intersection(("build", "rebuild", "built", "layers", "docker"))):
                yield i, i + 2, "Dockerfile"
            elif (word in ("icegeo", "icechio") and following == "sidecar"
                  and not context.isdisjoint(_ISTIO_CONTEXT)):
                yield i, i + 1, "Istio"
            elif (word in ("yogicorn", "uticorn") and following in ("worker", "workers")
                  and context.intersection(("fastapi", "celery", "asyncio", "asgi"))):
                yield i, i + 1, "uvicorn"
            elif word == "frotobov" and previous == "grpc":
                yield i, i + 1, "protobuf"
            elif (previous == "angular" and word == "on" and following == "rx"
                  and third == "store" and "rxjs" in context):
                yield i, i + 2, "NgRx"

    def apply_with_edits(
        self,
        text: str,
        *,
        word_scores: Sequence[Mapping[str, object]] = (),
        protected: Sequence[tuple[int, int]] = (),
        variant: str = "",
    ) -> tuple[str, list[tuple[int, int, str, str]]]:
        """Apply contextual developer vocabulary corrections and return
        `(corrected_text, [(char_start, char_end, original, replacement), ...])`."""
        if not text:
            return text, []
        tokens = _tokenize(text)
        if not tokens:
            return text, []

        anchor_hits = self._detect_anchors(text, tokens)
        norms = [t.norm for t in tokens]
        n = len(tokens)

        replacements: list[tuple[int, int, str]] = []
        taken_spans: list[tuple[int, int]] = list(protected)
        aligned = _align_word_scores(tokens, word_scores) if word_scores else None

        # Stage A: Explicit known misrecognition phrases (longest match first).
        max_len = min(self._max_alias_len, n)
        for length in range(max_len, 0, -1):
            for i in range(n - length + 1):
                rules = self._alias_index.get(tuple(norms[i:i + length]))
                if not rules:
                    continue
                if length > 1 and not _is_contiguous_phrase(text, tokens, i, i + length):
                    continue
                c0, c1 = tokens[i].start, tokens[i + length - 1].end
                if _overlaps((c0, c1), taken_spans):
                    continue
                sent_id = tokens[i].sent_id
                # Pick first satisfied rule; require independent anchors in the same sentence.
                chosen: str | None = None
                for rule in rules:
                    if rule.low_conf_offsets is not None:
                        if aligned is None or not any(
                            self._is_low_confidence(aligned[i + offset])
                            for offset in rule.low_conf_offsets
                        ):
                            continue
                    if rule.min_anchors <= 0 or (
                        self._independent_anchor_count(
                            anchor_hits, rule.domain, i, i + length, sent_id
                        )
                        >= rule.min_anchors
                    ):
                        chosen = _preserve_lead_case(text[c0:c1], rule.target)
                        break
                if chosen is not None and chosen != text[c0:c1]:
                    replacements.append((c0, c1, chosen))
                    taken_spans.append((c0, c1))

        # Stage B: Confidence-gated phonetic fallback (only when domains are active and
        # per-word ASR scores are available).
        if anchor_hits and aligned is not None:
            for i, tok in enumerate(tokens):
                c0, c1 = tok.start, tok.end
                if _overlaps((c0, c1), taken_spans):
                    continue
                if not self._is_low_confidence(aligned[i]):
                    continue
                active = [
                    d for d in anchor_hits
                    if self._independent_anchor_count(anchor_hits, d, i, i + 1, tok.sent_id) >= 1
                ]
                if not active:
                    continue
                match = self._best_phonetic_match(tok, active)
                if match is not None:
                    is_sent_start = i == 0 or tok.sent_id != tokens[i - 1].sent_id
                    if (is_sent_start and tok.raw[0].isupper() and match[0].islower()
                            and not (len(match) > 1 and match[1].isupper())):
                        match = match[0].upper() + match[1:]
                    else:
                        match = _preserve_lead_case(tok.raw, match)
                    if match != tok.raw:
                        replacements.append((c0, c1, match))
                        taken_spans.append((c0, c1))

        # Existing corrections and protected Dictionary spans take precedence.
        if variant == "v2-int8":
            for start, end, target in self._v2_int8_phrases(text, tokens, norms, aligned):
                span = (tokens[start].start, tokens[end - 1].end)
                if not _overlaps(span, taken_spans):
                    replacements.append((*span, target))
                    taken_spans.append(span)

        if not replacements:
            return text, []

        replacements.sort(key=lambda r: r[0])
        edits = [(c0, c1, text[c0:c1], repl) for c0, c1, repl in replacements]
        parts: list[str] = []
        cursor = 0
        for c0, c1, repl in replacements:
            parts.append(text[cursor:c0])
            parts.append(repl)
            cursor = c1
        parts.append(text[cursor:])
        return "".join(parts), edits

    def apply(
        self,
        text: str,
        *,
        word_scores: Sequence[Mapping[str, object]] = (),
        protected: Sequence[tuple[int, int]] = (),
        variant: str = "",
    ) -> str:
        """Apply contextual developer vocabulary corrections to `text`."""
        return self.apply_with_edits(
            text, word_scores=word_scores, protected=protected, variant=variant,
        )[0]


_DEFAULT_LOCK = threading.Lock()
_DEFAULT_CORRECTOR: DevVocabCorrector | None = None


def default_corrector() -> DevVocabCorrector:
    """Return the process-wide pre-indexed corrector, loading `dev_vocab.json` once."""
    global _DEFAULT_CORRECTOR
    if _DEFAULT_CORRECTOR is not None:
        return _DEFAULT_CORRECTOR
    with _DEFAULT_LOCK:
        if _DEFAULT_CORRECTOR is None:
            _DEFAULT_CORRECTOR = DevVocabCorrector.from_file(VOCAB_PATH)
    return _DEFAULT_CORRECTOR
