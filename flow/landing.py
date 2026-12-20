"""The landing checks shared by the pill and the Flow window (R9/R16)."""

from __future__ import annotations

NOT_PASTED = "not_pasted"
SECURE_INPUT = "secure_input"
_CODES = {NOT_PASTED, SECURE_INPUT}


def check(probe, target=None) -> str:
    """Return a provable target refusal, or "" when the OS cannot tell.

    A probe answers a failure code, False for a known non-editable target,
    True for an editable one, or None when its evidence is inconclusive.
    Exceptions are inconclusive too: landing checks must never strand words
    merely because an accessibility probe failed.
    """
    if not callable(probe):
        return ""
    try:
        answer = probe(target)
    except Exception:
        return ""
    if answer is False:
        return NOT_PASTED
    if answer is True or answer is None:
        return ""
    return answer if isinstance(answer, str) and answer in _CODES else ""
