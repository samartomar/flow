"""Local Privacy Shield for Ask screen context, Dictation history, and NOCA.

Pure stdlib with zero network imports. Detects sensitive apps, window titles, and URLs
(password managers, banking/payment pages, token/auth consoles, private browsing) and
scrubs API keys, tokens, private keys, Luhn-valid payment card numbers, and
`AXSecureTextField` contents before anything leaves the Mac or is saved to history.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Sequence

REDACTED = "[REDACTED]"

DEFAULT_SENSITIVE_APPS: tuple[str, ...] = (
    "1password",
    "bitwarden",
    "keepassxc",
    "keepass",
    "dashlane",
    "lastpass",
    "nordpass",
    "enpass",
    "proton pass",
    "keychain access",
    "passwords",
    "authy",
    "authenticator",
    "securityagent",
    "ledger live",
    "trezor",
    "exodus",
)

# Short/ambiguous app names matched on word boundaries rather than loose substrings.
_WORD_BOUNDARY_APPS = frozenset({"passwords", "exodus", "trezor", "authy", "authenticator"})

_SENSITIVE_DOMAINS: tuple[str, ...] = (
    "chase.com",
    "bankofamerica",
    "wellsfargo",
    "citibank",
    "capitalone",
    "americanexpress",
    "paypal.com",
    "stripe.com",
    "venmo.com",
    "wise.com",
    "coinbase.com",
    "robinhood.com",
    "fidelity.com",
    "schwab.com",
    "vanguard.com",
    "hdfcbank",
    "icicibank",
    "netbanking",
    "accounts.google.com",
    "login.microsoftonline.com",
    "signin.aws.amazon.com",
    "openrouter.ai/keys",
    "platform.openai.com/api-keys",
    "console.anthropic.com",
    "github.com/settings/tokens",
    "private browsing",
    "inprivate",
)

_SENSITIVE_TITLE_WORDS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE))
    for label, pattern in (
        ("checkout", r"\bcheckout\b"),
        ("billing", r"\bbilling\b"),
        ("payment", r"\bpayments?\b"),
        ("incognito", r"\bincognito\b"),
        ("two-factor", r"\btwo[- ]factor\b"),
        ("2fa", r"\b2fa\b"),
        ("sign in", r"\bsign[- ]?in\b"),
        ("log in", r"\blog[- ]?in\b"),
        ("password", r"\bpasswords?\b"),
    )
)

_SECURE_ROLES = frozenset({
    "axsecuretextfield",
    "securetextfield",
    "secure_text_field",
    "password",
    "passwordfield",
    "password_field",
})

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        REDACTED,
    ),
    (re.compile(r"\bsk-or-v1-[A-Za-z0-9_-]{20,}\b"), REDACTED),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b"), REDACTED),
    (re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"), REDACTED),
    (re.compile(r"\bgsk_[A-Za-z0-9_-]{20,}\b"), REDACTED),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), REDACTED),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), REDACTED),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), REDACTED),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"), f"Bearer {REDACTED}"),
)

_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")

_TEXT_AX_KEYS = ("value", "name", "title", "text", "description", "selected_text")
_SECURE_REDACT_KEYS = ("value", "text", "title", "description", "selected_text")


@dataclass(frozen=True)
class ShieldDecision:
    blocked: bool
    reason: str
    kind: str = ""
    target: str = ""


def _normalize_app(name: str) -> str:
    raw = str(name or "").strip().lower()
    if raw.endswith(".app"):
        raw = raw[:-4]
    if raw.endswith(".exe"):
        raw = raw[:-4]
    return raw.strip()


def _matches_app(norm_app: str, pattern: str) -> bool:
    pat = _normalize_app(pattern)
    if not pat or not norm_app:
        return False
    if pat in _WORD_BOUNDARY_APPS:
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(pat)}(?![a-z0-9])", norm_app))
    return pat in norm_app


def check_target(
    *,
    app: str = "",
    title: str = "",
    url: str = "",
    enabled: bool = True,
    extra_apps: Sequence[str] = (),
    extra_patterns: Sequence[str] = (),
) -> ShieldDecision:
    """Return whether capturing/recording the target window should be blocked."""
    if not enabled:
        return ShieldDecision(False, "")
    norm_app = _normalize_app(app)
    if norm_app:
        for pat in DEFAULT_SENSITIVE_APPS:
            if _matches_app(norm_app, pat):
                return ShieldDecision(
                    True,
                    f"sensitive app ({app or pat})",
                    kind="app",
                    target=pat,
                )
        for pat in extra_apps or ():
            clean = str(pat or "").strip()
            if clean and _matches_app(norm_app, clean):
                return ShieldDecision(
                    True,
                    f"protected app ({app or clean})",
                    kind="custom_app",
                    target=clean,
                )

    haystacks = [
        ("url", str(url or "").strip()),
        ("title", str(title or "").strip()),
    ]
    for kind, raw in haystacks:
        if not raw:
            continue
        low = raw.lower()
        for dom in _SENSITIVE_DOMAINS:
            if dom in low:
                return ShieldDecision(
                    True,
                    f"sensitive page ({dom})",
                    kind=kind,
                    target=dom,
                )
        for label, rx in _SENSITIVE_TITLE_WORDS:
            if rx.search(raw):
                return ShieldDecision(
                    True,
                    f"sensitive page ({label})",
                    kind=kind,
                    target=label,
                )
        for pat in extra_patterns or ():
            clean = str(pat or "").strip()
            if clean and clean.lower() in low:
                return ShieldDecision(
                    True,
                    f"protected page ({clean})",
                    kind="custom_pattern",
                    target=clean,
                )
    return ShieldDecision(False, "")


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    if len(set(digits)) == 1:
        return False
    total = 0
    reverse = digits[::-1]
    for idx, ch in enumerate(reverse):
        num = ord(ch) - 48
        if idx % 2 == 1:
            num *= 2
            if num > 9:
                num -= 9
        total += num
    return (total % 10) == 0


def redact_secrets(text: str) -> tuple[str, int]:
    """Scrub secret tokens, private keys, and Luhn-valid card numbers from `text`."""
    if not isinstance(text, str) or not text:
        return text, 0
    cleaned = text
    total = 0
    for rx, repl in _SECRET_PATTERNS:
        cleaned, count = rx.subn(repl, cleaned)
        total += count

    def _card_repl(match: re.Match[str]) -> str:
        nonlocal total
        raw = match.group(0)
        digits = re.sub(r"[ -]", "", raw)
        if _luhn_valid(digits):
            total += 1
            return REDACTED
        return raw

    cleaned = _CARD_CANDIDATE_RE.sub(_card_repl, cleaned)
    return cleaned, total


def is_secure_ax_node(node: dict[str, Any]) -> bool:
    """True if an Accessibility node represents a password or protected text field."""
    if not isinstance(node, dict):
        return False
    for key in ("role", "subrole", "ax_role", "ax_subrole"):
        val = str(node.get(key) or "").strip().lower().replace("-", "_")
        if val in _SECURE_ROLES or "securetextfield" in val or "secure_text_field" in val:
            return True
    if node.get("protected") is True:
        return True
    return False


def _redact_ax_value(val: Any, *, force_redact: bool = False) -> tuple[Any, int]:
    if isinstance(val, str):
        if not val:
            return val, 0
        if force_redact:
            return (REDACTED, 0) if val == REDACTED else (REDACTED, 1)
        return redact_secrets(val)
    if isinstance(val, dict) and val.get("status") == "present":
        inner = val.get("value")
        if isinstance(inner, str) and inner:
            new_inner, count = _redact_ax_value(inner, force_redact=force_redact)
            if count:
                updated = dict(val)
                updated["value"] = new_inner
                return updated, count
    return val, 0


def _redact_ax_node(node: Any) -> tuple[Any, int]:
    if not isinstance(node, dict):
        return node, 0
    out = dict(node)
    total = 0
    secure = is_secure_ax_node(out)
    for key in _TEXT_AX_KEYS:
        if key not in out:
            continue
        force = secure and key in _SECURE_REDACT_KEYS
        new_val, count = _redact_ax_value(out[key], force_redact=force)
        if count:
            out[key] = new_val
            total += count
    children = out.get("children")
    if isinstance(children, list):
        new_children = []
        for child in children:
            red_child, c_count = _redact_ax_node(child)
            new_children.append(red_child)
            total += c_count
        out["children"] = new_children
    return out, total


def redact_ax_nodes(nodes: Sequence[Any]) -> tuple[list[Any], int]:
    """Return a redacted copy of an AX node list and the total number of redactions."""
    if not isinstance(nodes, (list, tuple)):
        return [], 0
    out: list[Any] = []
    total = 0
    for node in nodes:
        red, count = _redact_ax_node(node)
        out.append(red)
        total += count
    return out, total
