"""Single-pass token-based Inverse Text Normalization (ITN) and high-confidence list formatting.

Pure Python stdlib, zero runtime dependencies, <1 ms per utterance.

Handles:
- Multiplier digit codes: ``triple seven`` -> ``777``, ``double oh seven`` -> ``007``,
  ``double five double six`` -> ``5566``, ``seven triple zero one`` -> ``70001``
- Western and Indian scaled numbers: ``eleven thousand two hundred forty`` -> ``11,240``,
  ``twelve hundred`` -> ``1,200``, ``four lakhs, fifty thousand`` -> ``4,50,000``,
  ``one lakh four thousand fifty`` -> ``1,04,050``, ``two crores fifty lakhs`` -> ``2,50,00,000``
- Tens + units (``forty-seven`` -> ``47``), 3-digit shorthand (``seven forty`` -> ``740``),
  and 4-digit teen+tens shorthand (``twelve thirty four`` -> ``1234``)
- Decimals and versions: ``three point five`` -> ``3.5``, ``one dot two dot zero`` -> ``1.2.0``
- Space-separated single-digit runs: ``zero zero seven`` -> ``007``, ``four oh four`` -> ``404``,
  ``one two three four five six`` -> ``123456`` (comma-separated lists stay spaced: ``1, 2, 3``)
- Explicit ``number <digit>`` labels: ``Number one`` -> ``Number 1``
- High-confidence list structure: explicit ``1 dot [,] <text>``, labeled
  ``question 1 ... question 2 ...``, strict short bare sequential lists, and
  multi-pause continuation across utterances.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

# ---------------------------------------------------------------------------
# Lexer tables
# ---------------------------------------------------------------------------

_UNIT_VALS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9,
}
_TEEN_VALS: dict[str, int] = {
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS_VALS: dict[str, int] = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_SCALE_W_VALS: dict[str, int] = {
    "thousand": 1_000,
    "million": 1_000_000,
    "billion": 1_000_000_000,
    "trillion": 1_000_000_000_000,
}
_SCALE_IN_VALS: dict[str, int] = {
    "lakh": 100_000,
    "lakhs": 100_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
}
_MULT_VALS: dict[str, int] = {"double": 2, "triple": 3, "quadruple": 4}
_DOT_WORDS = frozenset({"dot", "point", "period"})
_DIGITS: dict[str, str] = {"zero": "0", **{k: str(v) for k, v in _UNIT_VALS.items()}}
_SINGLE_DIGIT_WORDS = frozenset(set(_DIGITS) | {"oh", "o"} | {str(i) for i in range(10)})
_LIST_WORDS: dict[str, int] = {**_UNIT_VALS, **_TEEN_VALS, "twenty": 20}
_LIST_DOT_EXTS = frozenset({
    "com", "org", "net", "io", "ai", "gov", "edu", "co", "dev", "app",
    "py", "js", "ts", "md", "json", "txt", "html", "css", "swift", "sh",
    "xml", "yml", "yaml",
})
_TIME_WORDS = frozenset({"am", "pm", "a.m.", "p.m.", "a.m", "p.m", "o'clock", "o’clock"})

_TOKEN_RE = re.compile(
    r"\d+(?:\.\d+)+"                  # dotted decimal / version (3.5, 1.2.0)
    r"|\d+"                           # integer (7, 42, 2027)
    r"|[A-Za-z]+(?:['’][A-Za-z]+)*"   # word (including contractions / o'clock)
    r"|[^\sA-Za-z\d]",                # single punctuation symbol
)

_SCALE_KINDS = frozenset({"HUNDRED", "SCALE_W", "SCALE_IN"})
_BIG_SCALE_KINDS = frozenset({"SCALE_W", "SCALE_IN"})
_DIGIT_ATOM_KINDS = frozenset({"ZERO", "OH", "UNIT", "DIGIT"})
_PLAIN_DIGIT_KINDS = frozenset({"ZERO", "UNIT", "DIGIT"})


@dataclass(frozen=True, slots=True)
class Token:
    kind: str
    raw: str
    lower: str
    start: int
    end: int
    value: int = 0

    @property
    def is_spoken(self) -> bool:
        return self.kind not in ("DIGIT", "NUM", "PUNCT")

    @property
    def digit_char(self) -> str:
        if self.kind == "ZERO" or self.kind == "OH":
            return "0"
        if self.kind == "UNIT":
            return str(self.value)
        return self.raw


def _classify(raw: str) -> tuple[str, int]:
    if raw[0].isdigit():
        if len(raw) == 1:
            return "DIGIT", int(raw)
        return "NUM", 0
    if not raw[0].isalpha():
        return "PUNCT", 0
    low = raw.lower()
    if low == "zero":
        return "ZERO", 0
    if low in ("oh", "o"):
        return "OH", 0
    if low in _UNIT_VALS:
        return "UNIT", _UNIT_VALS[low]
    if low in _TEEN_VALS:
        return "TEEN", _TEEN_VALS[low]
    if low in _TENS_VALS:
        return "TENS", _TENS_VALS[low]
    if low == "hundred":
        return "HUNDRED", 100
    if low in _SCALE_W_VALS:
        return "SCALE_W", _SCALE_W_VALS[low]
    if low in _SCALE_IN_VALS:
        return "SCALE_IN", _SCALE_IN_VALS[low]
    if low in _MULT_VALS:
        return "MULT", _MULT_VALS[low]
    if low in _DOT_WORDS:
        return "DOT", 0
    if low == "and":
        return "AND", 0
    if low == "number":
        return "LABEL", 0
    return "WORD", 0


def _lex(text: str) -> list[Token]:
    out: list[Token] = []
    for m in _TOKEN_RE.finditer(text):
        raw = m.group(0)
        kind, val = _classify(raw)
        # "o'clock" is already lexed as one WORD; guard bare "o" followed immediately by apostrophe.
        if kind == "OH" and raw.lower() == "o" and m.end() < len(text) and text[m.end()] in ("'", "’"):
            kind, val = "WORD", 0
        out.append(Token(kind, raw, raw.lower(), m.start(), m.end(), val))
    return out


def _space_only(text: str, a: Token, b: Token) -> bool:
    sep = text[a.end:b.start]
    return bool(sep) and sep.isspace() and "\n" not in sep


def _touching_or_space(text: str, a: Token, b: Token) -> bool:
    sep = text[a.end:b.start]
    return sep == "" or (sep.isspace() and "\n" not in sep)


def _is_hyphen_between(text: str, tokens: list[Token], idx: int) -> bool:
    """True when `tokens[idx]` is `-` immediately between `idx - 1` and `idx + 1`."""
    return (
        0 < idx < len(tokens) - 1
        and tokens[idx].kind == "PUNCT"
        and tokens[idx].raw == "-"
        and _touching_or_space(text, tokens[idx - 1], tokens[idx])
        and _touching_or_space(text, tokens[idx], tokens[idx + 1])
    )


def _is_time_after(text: str, tokens: list[Token], after_idx: int) -> bool:
    if after_idx >= len(tokens):
        return False
    prev = tokens[after_idx - 1]
    nxt = tokens[after_idx]
    if not _space_only(text, prev, nxt):
        return False
    if nxt.lower in _TIME_WORDS:
        return True
    # Handle "a.m." / "p.m." lexed as a, ., m, .
    if (
        nxt.lower in ("a", "p")
        and after_idx + 2 < len(tokens)
        and tokens[after_idx + 1].raw == "."
        and tokens[after_idx + 2].lower == "m"
    ):
        return True
    return False


def _is_hyphen_word_after(text: str, tokens: list[Token], after_idx: int) -> bool:
    if after_idx + 1 >= len(tokens):
        return False
    prev = tokens[after_idx - 1]
    dash = tokens[after_idx]
    word = tokens[after_idx + 1]
    return (
        dash.kind == "PUNCT"
        and dash.raw == "-"
        and word.kind in ("WORD", "UNIT", "TEEN", "TENS", "HUNDRED", "SCALE_W", "SCALE_IN", "LABEL", "AND", "DOT")
        and text[prev.end:dash.start] == ""
        and text[dash.end:word.start] == ""
    )


def _format_int(val: int, *, indian: bool = False) -> str:
    if val < 1000:
        return str(val)
    if not indian:
        return f"{val:,}"
    s = str(val)
    tail = s[-3:]
    head = s[:-3]
    groups: list[str] = []
    while len(head) > 2:
        groups.append(head[-2:])
        head = head[:-2]
    if head:
        groups.append(head)
    groups.reverse()
    return ",".join(groups) + "," + tail


def _list_num_value(tok: Token) -> int | None:
    if tok.kind == "UNIT":
        return tok.value
    if tok.kind == "TEEN":
        return tok.value
    if tok.kind == "TENS" and tok.lower == "twenty":
        return 20
    if tok.kind in ("DIGIT", "NUM") and tok.raw.isdigit():
        v = int(tok.raw)
        if 1 <= v <= 20:
            return v
    return None


def _is_explicit_dot_marker(text: str, tokens: list[Token], k: int) -> bool:
    """True when `tokens[k]` starts `<1..20> (dot|period)[,] <non-digit non-ext>`."""
    if k + 2 >= len(tokens):
        return False
    if _list_num_value(tokens[k]) is None:
        return False
    dot = tokens[k + 1]
    if dot.kind != "DOT" or dot.lower not in ("dot", "period"):
        return False
    if not _space_only(text, tokens[k], dot):
        return False
    nxt_i = k + 2
    if tokens[nxt_i].kind == "PUNCT" and tokens[nxt_i].raw == ",":
        nxt_i += 1
        if nxt_i >= len(tokens):
            return False
    nxt = tokens[nxt_i]
    if not _space_only(text, tokens[nxt_i - 1], nxt):
        return False
    if nxt.kind == "PUNCT":
        return False
    if nxt.lower in _SINGLE_DIGIT_WORDS or nxt.lower in _LIST_DOT_EXTS:
        return False
    if nxt.kind in ("DIGIT", "NUM"):
        return False
    return True


def _consume_decimal_tail(
    text: str,
    tokens: list[Token],
    pos: int,
) -> tuple[str, int] | None:
    """If `tokens[pos:]` starts with `(point|dot) <digit-words>`, return `(frac, end_idx)`."""
    if pos + 1 >= len(tokens):
        return None
    prev = tokens[pos - 1]
    dot = tokens[pos]
    if dot.kind != "DOT" or dot.lower not in ("dot", "point"):
        return None
    if not _space_only(text, prev, dot):
        return None
    first = tokens[pos + 1]
    if not _space_only(text, dot, first):
        return None
    if first.kind not in _PLAIN_DIGIT_KINDS:
        return None
    frac_parts: list[str] = [first.digit_char]
    j = pos + 2
    while j < len(tokens):
        cur = tokens[j]
        if not _space_only(text, tokens[j - 1], cur):
            break
        if cur.kind not in _PLAIN_DIGIT_KINDS:
            break
        if _is_explicit_dot_marker(text, tokens, j):
            break
        if j + 1 < len(tokens) and _space_only(text, cur, tokens[j + 1]) and tokens[j + 1].kind in _SCALE_KINDS:
            break
        frac_parts.append(cur.digit_char)
        j += 1
    return "".join(frac_parts), j


# ---------------------------------------------------------------------------
# Matcher A: Multiplier code run ("double oh seven" -> "007")
# ---------------------------------------------------------------------------

def _try_multiplier_run(
    text: str,
    tokens: list[Token],
    i: int,
) -> tuple[int, int, str] | None:
    n = len(tokens)
    j = i
    parts: list[str] = []
    saw_mult = False
    ended_with_mult = False

    while j < n:
        if j > i and not _space_only(text, tokens[j - 1], tokens[j]):
            break
        tok = tokens[j]
        if tok.kind == "MULT" and j + 1 < n and _space_only(text, tok, tokens[j + 1]):
            dig = tokens[j + 1]
            if dig.kind in _DIGIT_ATOM_KINDS:
                parts.append(dig.digit_char * tok.value)
                saw_mult = True
                ended_with_mult = True
                j += 2
                continue
            break
        if tok.kind in _DIGIT_ATOM_KINDS:
            if tok.kind == "OH" and tok.lower == "o" and j + 1 < n and tokens[j + 1].raw in ("'", "’"):
                break
            if _is_explicit_dot_marker(text, tokens, j):
                break
            if j + 1 < n and _space_only(text, tok, tokens[j + 1]):
                nxt = tokens[j + 1]
                if nxt.kind in _SCALE_KINDS:
                    break
                if nxt.kind == "DOT" and nxt.lower in ("dot", "point"):
                    if j + 2 < n and _space_only(text, nxt, tokens[j + 2]) and tokens[j + 2].kind in _PLAIN_DIGIT_KINDS:
                        break
            parts.append(tok.digit_char)
            ended_with_mult = False
            j += 1
            continue
        break

    if not saw_mult:
        return None
    out = "".join(parts)
    # Allow decimal tail when ending on a multiplier pair (e.g. "triple seven point five" -> "777.5").
    if ended_with_mult:
        dec = _consume_decimal_tail(text, tokens, j)
        if dec is not None:
            frac, j = dec
            out = f"{out}.{frac}"
    return i, j, out


# ---------------------------------------------------------------------------
# Matcher B: Compound & scaled numbers (Western + Indian + shorthands)
# ---------------------------------------------------------------------------

def _parse_scaled(
    text: str,
    tokens: list[Token],
    start: int,
) -> tuple[int, int, bool] | None:
    """Parse scaled English number (`hundred`, `thousand`, `million`, `lakh`, `crore`, ...).

    Returns `(value, end_idx, indian_style)`.
    """
    n = len(tokens)
    i = start
    total = 0
    current = 0
    saw_scale = False
    indian = False
    last_scale = 0
    prev_was_big_scale = False

    while i < n:
        tok = tokens[i]
        # Separator between consecutive tokens
        if i > start:
            sep_prev = tokens[i - 1]
            is_comma_after_big = (
                prev_was_big_scale
                and tok.kind == "PUNCT"
                and tok.raw == ","
                and text[sep_prev.end:tok.start] == ""
                and i + 1 < n
                and _space_only(text, tok, tokens[i + 1])
            )
            if is_comma_after_big:
                # Allow comma after big scale ONLY if followed by a smaller scaled group
                # or a tens/teens/hundreds group (e.g. "Four lakhs, fifty thousand."),
                # NOT a flat list like "One hundred, two, three".
                nxt = tokens[i + 1]
                after_nxt = tokens[i + 2] if i + 2 < n else None
                nxt_has_scale = (
                    nxt.kind in ("UNIT", "TEEN", "TENS")
                    and after_nxt is not None
                    and _space_only(text, nxt, after_nxt)
                    and after_nxt.kind in _SCALE_KINDS
                    and (after_nxt.value < last_scale or after_nxt.kind == "HUNDRED")
                )
                nxt_is_compound = nxt.kind in ("TEEN", "TENS") and last_scale >= 1000
                if nxt_has_scale or nxt_is_compound:
                    i += 1
                    prev_was_big_scale = False
                    continue
                break
            is_hyphen = _is_hyphen_between(text, tokens, i)
            if is_hyphen:
                # Only allow hyphen between TENS and UNIT
                if (
                    tokens[i - 1].kind == "TENS"
                    and i + 1 < n
                    and tokens[i + 1].kind == "UNIT"
                ):
                    i += 1
                    prev_was_big_scale = False
                    continue
                break
            if not _space_only(text, sep_prev, tok):
                break

        if tok.kind == "AND":
            if not saw_scale or i + 1 >= n or not _space_only(text, tok, tokens[i + 1]):
                break
            nxt = tokens[i + 1]
            # Never swallow "and one of the reasons" into "101 of the reasons".
            if (
                nxt.kind == "UNIT"
                and nxt.lower == "one"
                and i + 2 < n
                and _space_only(text, nxt, tokens[i + 2])
                and tokens[i + 2].lower == "of"
            ):
                break
            if nxt.kind in ("UNIT", "TEEN", "TENS"):
                i += 1
                prev_was_big_scale = False
                continue
            break

        if tok.kind == "UNIT":
            if current % 100 != 0:
                break
            if i > start and not saw_scale and current != 0:
                break
            # Reject two consecutive units like "one two hundred".
            if i + 1 < n and _space_only(text, tok, tokens[i + 1]) and tokens[i + 1].kind == "UNIT":
                break
            current += tok.value
            prev_was_big_scale = False
            i += 1
        elif tok.kind == "TEEN":
            if current % 100 != 0:
                break
            if i > start and not saw_scale and current != 0:
                break
            current += tok.value
            prev_was_big_scale = False
            i += 1
        elif tok.kind == "TENS":
            if current % 100 != 0:
                break
            if i > start and not saw_scale and current != 0:
                break
            current += tok.value
            prev_was_big_scale = False
            i += 1
            if i < n:
                # Consume trailing unit after tens (space or hyphen).
                if (
                    tokens[i].kind == "UNIT"
                    and _space_only(text, tok, tokens[i])
                ):
                    current += tokens[i].value
                    i += 1
                elif (
                    _is_hyphen_between(text, tokens, i)
                    and tokens[i + 1].kind == "UNIT"
                ):
                    current += tokens[i + 1].value
                    i += 2
        elif tok.kind == "HUNDRED":
            if current == 0:
                break
            current *= 100
            saw_scale = True
            last_scale = 100 if last_scale < 100 else last_scale
            prev_was_big_scale = False
            i += 1
        elif tok.kind in _BIG_SCALE_KINDS:
            if current == 0:
                break
            if tok.kind == "SCALE_IN":
                indian = True
            total += current * tok.value
            current = 0
            saw_scale = True
            last_scale = tok.value
            prev_was_big_scale = True
            i += 1
        else:
            break

    if not saw_scale:
        return None
    while i > start and tokens[i - 1].kind in ("AND", "PUNCT"):
        i -= 1
    return total + current, i, indian


def _try_compound(
    text: str,
    tokens: list[Token],
    i: int,
) -> tuple[int, int, str] | None:
    n = len(tokens)
    tok = tokens[i]
    val: int | None = None
    end_i = i
    indian = False
    is_shorthand = False

    # B1. Scaled number (hundred / thousand / million / lakh / crore / ...)
    if tok.kind in ("UNIT", "TEEN", "TENS"):
        scaled = _parse_scaled(text, tokens, i)
        if scaled is not None:
            val, end_i, indian = scaled

    # B2. Tens + unit (21..99), space or hyphen
    if val is None and tok.kind == "TENS":
        if i + 1 < n and _space_only(text, tok, tokens[i + 1]) and tokens[i + 1].kind == "UNIT":
            val = tok.value + tokens[i + 1].value
            end_i = i + 2
        elif (
            i + 2 < n
            and _is_hyphen_between(text, tokens, i + 1)
            and tokens[i + 2].kind == "UNIT"
        ):
            val = tok.value + tokens[i + 2].value
            end_i = i + 3

    # B3. 3-digit shorthand (<1..9> <10..99>, e.g. "seven forty" -> "740", "seven forty six" -> "746")
    if val is None and tok.kind == "UNIT" and i + 1 < n and _space_only(text, tok, tokens[i + 1]):
        nxt = tokens[i + 1]
        if nxt.kind == "TEEN":
            val = tok.value * 100 + nxt.value
            end_i = i + 2
            is_shorthand = True
        elif nxt.kind == "TENS":
            val = tok.value * 100 + nxt.value
            end_i = i + 2
            if end_i < n and _space_only(text, nxt, tokens[end_i]) and tokens[end_i].kind == "UNIT":
                val += tokens[end_i].value
                end_i += 1
            elif (
                end_i + 1 < n
                and _is_hyphen_between(text, tokens, end_i)
                and tokens[end_i + 1].kind == "UNIT"
            ):
                val += tokens[end_i + 1].value
                end_i += 2
            is_shorthand = True

    # B4. 4-digit teen+tens shorthand (<11..19> <20..99>, e.g. "twelve thirty four" -> "1234")
    if (
        val is None
        and tok.kind == "TEEN"
        and tok.value >= 11
        and i + 1 < n
        and _space_only(text, tok, tokens[i + 1])
        and tokens[i + 1].kind == "TENS"
    ):
        nxt = tokens[i + 1]
        val = tok.value * 100 + nxt.value
        end_i = i + 2
        if end_i < n and _space_only(text, nxt, tokens[end_i]) and tokens[end_i].kind == "UNIT":
            val += tokens[end_i].value
            end_i += 1
        elif (
            end_i + 1 < n
            and _is_hyphen_between(text, tokens, end_i)
            and tokens[end_i + 1].kind == "UNIT"
        ):
            val += tokens[end_i + 1].value
            end_i += 2
        is_shorthand = True

    if val is None:
        return None
    if _is_hyphen_word_after(text, tokens, end_i):
        return None
    if is_shorthand:
        if _is_time_after(text, tokens, end_i):
            return None
        if end_i < n and _space_only(text, tokens[end_i - 1], tokens[end_i]) and tokens[end_i].kind in _SCALE_KINDS:
            return None

    formatted = str(val) if is_shorthand else _format_int(val, indian=indian)
    dec = _consume_decimal_tail(text, tokens, end_i)
    if dec is not None:
        frac, end_i = dec
        formatted = f"{formatted}.{frac}"
    return i, end_i, formatted


# ---------------------------------------------------------------------------
# Matcher C: Explicit `number <digit>` label
# ---------------------------------------------------------------------------

def _try_label_number(
    text: str,
    tokens: list[Token],
    i: int,
) -> tuple[int, int, str] | None:
    if tokens[i].kind != "LABEL" or i + 1 >= len(tokens):
        return None
    if not _space_only(text, tokens[i], tokens[i + 1]):
        return None
    dig = tokens[i + 1]
    if dig.kind not in ("ZERO", "UNIT"):
        return None
    # Leave "number one hundred" / "number one dot two" to matchers B / D.
    if i + 2 < len(tokens) and _space_only(text, dig, tokens[i + 2]):
        nxt = tokens[i + 2]
        if nxt.kind in _SCALE_KINDS or nxt.kind in ("TENS", "TEEN"):
            return None
        if nxt.kind == "DOT" and nxt.lower in ("dot", "point"):
            if i + 3 < len(tokens) and _space_only(text, nxt, tokens[i + 3]) and tokens[i + 3].kind in _PLAIN_DIGIT_KINDS:
                return None
    return i, i + 2, f"{tokens[i].raw} {dig.digit_char}"


# ---------------------------------------------------------------------------
# Matcher D: Decimals / versions, space-separated digit runs, comma digit lists
# ---------------------------------------------------------------------------

def _try_digit_seq(
    text: str,
    tokens: list[Token],
    i: int,
) -> tuple[int, int, str] | None:
    n = len(tokens)
    tok = tokens[i]
    if tok.kind not in ("ZERO", "UNIT", "DIGIT", "NUM"):
        return None
    if _is_explicit_dot_marker(text, tokens, i):
        return None

    # D1. Decimal / version ("three point five", "one dot two dot zero", "2 dot zero")
    if (
        i + 2 < n
        and _space_only(text, tok, tokens[i + 1])
        and tokens[i + 1].kind == "DOT"
        and tokens[i + 1].lower in ("dot", "point")
        and _space_only(text, tokens[i + 1], tokens[i + 2])
        and tokens[i + 2].kind in _PLAIN_DIGIT_KINDS
    ):
        parts = [tok.digit_char]
        saw_spoken = tok.is_spoken or tokens[i + 1].is_spoken
        j = i + 1
        while (
            j + 1 < n
            and _space_only(text, tokens[j - 1], tokens[j])
            and tokens[j].kind == "DOT"
            and tokens[j].lower in ("dot", "point")
            and _space_only(text, tokens[j], tokens[j + 1])
            and tokens[j + 1].kind in _PLAIN_DIGIT_KINDS
        ):
            grp: list[str] = [tokens[j + 1].digit_char]
            saw_spoken = saw_spoken or tokens[j + 1].is_spoken
            k = j + 2
            while k < n and _space_only(text, tokens[k - 1], tokens[k]):
                cur = tokens[k]
                if cur.kind not in _PLAIN_DIGIT_KINDS:
                    break
                if _is_explicit_dot_marker(text, tokens, k):
                    break
                if k + 1 < n and _space_only(text, cur, tokens[k + 1]) and tokens[k + 1].kind in _SCALE_KINDS:
                    break
                grp.append(cur.digit_char)
                saw_spoken = saw_spoken or cur.is_spoken
                k += 1
            parts.append("".join(grp))
            j = k
        if saw_spoken:
            return i, j, ".".join(parts)

    # D2. Space-separated single-digit run ("zero zero seven" -> "007", "four oh four" -> "404")
    if tok.kind in _PLAIN_DIGIT_KINDS:
        digits = [tok.digit_char]
        saw_spoken = tok.is_spoken
        j = i + 1
        while j < n and _space_only(text, tokens[j - 1], tokens[j]):
            cur = tokens[j]
            if cur.kind == "OH":
                # Inline "oh" only between two single digits (or another oh leading to one).
                look = j + 1
                while look < n and _space_only(text, tokens[look - 1], tokens[look]) and tokens[look].kind == "OH":
                    look += 1
                if (
                    look < n
                    and _space_only(text, tokens[look - 1], tokens[look])
                    and tokens[look].kind in _PLAIN_DIGIT_KINDS
                    and not _is_explicit_dot_marker(text, tokens, look)
                ):
                    digits.append("0")
                    saw_spoken = True
                    j += 1
                    continue
                break
            if cur.kind not in _PLAIN_DIGIT_KINDS:
                break
            if _is_explicit_dot_marker(text, tokens, j):
                break
            if j + 1 < n and _space_only(text, cur, tokens[j + 1]):
                nxt = tokens[j + 1]
                if nxt.kind in _SCALE_KINDS:
                    break
                if nxt.kind == "DOT" and nxt.lower in ("dot", "point"):
                    if j + 2 < n and _space_only(text, nxt, tokens[j + 2]) and tokens[j + 2].kind in _PLAIN_DIGIT_KINDS:
                        break
            digits.append(cur.digit_char)
            saw_spoken = saw_spoken or cur.is_spoken
            j += 1
        if len(digits) >= 2 and saw_spoken:
            return i, j, "".join(digits)

    # D3. Comma-separated digit list ("one, two, three" -> "1, 2, 3", "100, two, three" -> "100, 2, 3")
    items: list[str] = [tok.digit_char]
    saw_spoken = tok.is_spoken
    j = i + 1
    while (
        j + 1 < n
        and tokens[j].kind == "PUNCT"
        and tokens[j].raw == ","
        and text[tokens[j - 1].end:tokens[j].start] == ""
        and _space_only(text, tokens[j], tokens[j + 1])
        and tokens[j + 1].kind in ("ZERO", "UNIT", "DIGIT")
    ):
        cand = tokens[j + 1]
        # Skip ", one of" and ", <scaled/compound number>" so prose/compounds stay intact.
        if cand.kind == "UNIT" and cand.lower == "one" and j + 2 < n and _space_only(text, cand, tokens[j + 2]) and tokens[j + 2].lower == "of":
            break
        if j + 2 < n and _space_only(text, cand, tokens[j + 2]) and tokens[j + 2].kind in _SCALE_KINDS:
            break
        items.append(cand.digit_char)
        saw_spoken = saw_spoken or cand.is_spoken
        j += 2
    if len(items) >= 2 and saw_spoken:
        return i, j, ", ".join(items)

    return None


# ---------------------------------------------------------------------------
# Single-pass ITN driver
# ---------------------------------------------------------------------------

def _scan_itn(text: str) -> list[tuple[int, int, str]]:
    tokens = _lex(text)
    if not tokens:
        return []
    matches: list[tuple[int, int, str]] = []
    i = 0
    n = len(tokens)
    while i < n:
        res = (
            _try_multiplier_run(text, tokens, i)
            or _try_compound(text, tokens, i)
            or _try_label_number(text, tokens, i)
            or _try_digit_seq(text, tokens, i)
        )
        if res is not None:
            start_i, end_i, rep = res
            matches.append((tokens[start_i].start, tokens[end_i - 1].end, rep))
            i = end_i
        else:
            i += 1
    return matches


def format_numbers(text: str) -> str:
    """Apply single-pass token-based Inverse Text Normalization to `text`."""
    if not text:
        return text
    matches = _scan_itn(text)
    if not matches:
        return text
    parts: list[str] = []
    pos = 0
    for s, e, rep in matches:
        parts.append(text[pos:s])
        parts.append(rep)
        pos = e
    parts.append(text[pos:])
    return "".join(parts)


_ASCII_NUM_RE = re.compile(r"\b\d+(?:\.\d+)*\b")


def number_spans(text: str) -> list[tuple[int, int]]:
    """Character spans in `text` that are spoken numbers or existing numeric tokens."""
    spans = [(s, e) for s, e, _ in _scan_itn(text)]
    spans.extend(m.span() for m in _ASCII_NUM_RE.finditer(text))
    return spans


# ---------------------------------------------------------------------------
# High-confidence list formatting & multi-pause continuation
# ---------------------------------------------------------------------------

_LIST_TOKEN_RE = re.compile(
    r"^(?P<num>" + "|".join(_LIST_WORDS) + r"|[1-9]|1[0-9]|20)(?P<punct>[.,:;]?)$",
    re.I,
)
_LIST_BLOCK_PREV = frozenset({
    "the", "a", "an", "of", "to", "for", "in", "at", "by", "from", "with", "and",
    "or", "than", "about", "around", "over", "under", "between", "every", "each",
    "my", "your", "his", "her", "its", "our", "their", "this", "that", "these",
    "those", "plus", "minus", "times", "version", "step", "part", "page", "line",
    "chapter", "level", "tier", "option", "phase", "number",
})
_LIST_BLOCK_NEXT = frozenset({
    "of", "or", "to", "hundred", "thousand", "million", "billion", "trillion",
    "lakh", "lakhs", "crore", "crores",
    "day", "days", "week", "weeks", "month", "months", "year", "years",
    "hour", "hours", "minute", "minutes", "second", "seconds", "percent",
    "dollar", "dollars", "times", "more", "less", "dash", "point", "dot",
    "plus", "minus", "am", "pm", "o'clock", "o’clock",
})
_EXPLICIT_DOT_MARKER_RE = re.compile(
    r"(?:^|(?<=[\s,;:\n]))(?:number\s+)?(?P<num>"
    + "|".join(_LIST_WORDS)
    + r"|[1-9]|1[0-9]|20)\s+(?:dot|period),?\s+(?=\S)",
    re.I,
)
_LABELED_LIST_RE = re.compile(
    r"(?:^|(?<=[\s,;:.!?\n]))(?P<label>question|item|option|step)\s+"
    r"(?P<num>" + "|".join(_LIST_WORDS) + r"|[1-9]|1[0-9]|20)(?P<punct>[.,:;]?)\b",
    re.I,
)
_LAST_ITEM_LINE_RE = re.compile(r"^\s*(\d+)\.\s*(.*)$")
_LAST_LABELED_LINE_RE = re.compile(r"^\s*(Question|Item|Option|Step)\s+(\d+)(?:\.\s*.*)?$")

_MAX_BARE_ITEM_WORDS = 18


def _parse_list_num(tok: str) -> tuple[int, str] | None:
    m = _LIST_TOKEN_RE.match(tok.strip())
    if not m:
        return None
    raw = m.group("num").lower()
    val = _LIST_WORDS.get(raw)
    if val is None:
        val = int(raw)
    return val, m.group("punct")


def _cap_first(text: str) -> str:
    s = text.strip()
    if not s:
        return ""
    for i, ch in enumerate(s):
        if ch.isalpha():
            return s[:i] + ch.upper() + s[i + 1:] if ch.islower() else s
        if ch.isdigit():
            return s
    return s


def _clean_item_body(tokens: list[str]) -> str:
    body = " ".join(tokens).strip()
    body = re.sub(r"[,:;]+$", "", body).strip()
    return _cap_first(body)


def _format_explicit_dot_list(text: str) -> str | None:
    matches = []
    for m in _EXPLICIT_DOT_MARKER_RE.finditer(text):
        after = text[m.end():].split(None, 1)
        if not after:
            continue
        first_after = after[0].lower().strip(".,:;!?\"'")
        if first_after in _SINGLE_DIGIT_WORDS or first_after in _LIST_DOT_EXTS:
            continue
        num_raw = m.group("num").lower()
        num_val = _LIST_WORDS.get(num_raw) or int(num_raw)
        matches.append((m.start(), m.end(), num_val))
    if not matches:
        return None
    prefix = text[:matches[0][0]].strip(" ,;:")
    lines: list[str] = []
    if prefix:
        lines.append(prefix)
    for idx, (_s, end, num_val) in enumerate(matches):
        next_start = matches[idx + 1][0] if idx + 1 < len(matches) else len(text)
        body = _cap_first(text[end:next_start].strip(" ,;:"))
        lines.append(f"{num_val}. {body}" if body else f"{num_val}.")
    return "\n".join(lines)


def _format_labeled_list(text: str) -> str | None:
    hits: list[tuple[int, int, str, int]] = []
    for m in _LABELED_LIST_RE.finditer(text):
        num_raw = m.group("num").lower()
        num_val = _LIST_WORDS.get(num_raw) or int(num_raw)
        hits.append((m.start(), m.end(), m.group("label").lower(), num_val))
    if len(hits) < 2:
        return None
    for i, (_s, _e, label, num_val) in enumerate(hits):
        if num_val != 1:
            continue
        seq = [hits[i]]
        want = 2
        for j in range(i + 1, len(hits)):
            if hits[j][2] == label and hits[j][3] == want:
                seq.append(hits[j])
                want += 1
        if len(seq) >= 2:
            prefix = text[:seq[0][0]].rstrip(" ,;:")
            lines: list[str] = [prefix] if prefix else []
            for k, (_ms, me, lbl, n) in enumerate(seq):
                next_start = seq[k + 1][0] if k + 1 < len(seq) else len(text)
                body = _cap_first(text[me:next_start].strip(" ,;:"))
                lines.append(f"{lbl.capitalize()} {n}. {body}" if body else f"{lbl.capitalize()} {n}")
            return "\n".join(lines)
    return None


def _is_in_comma_digit_list(tokens: list[str], idx: int) -> bool:
    """True when `tokens[idx]` sits adjacent to another number across a comma (e.g. `1, 2, 3`)."""
    if idx > 0 and tokens[idx - 1].endswith(",") and _parse_list_num(tokens[idx - 1]) is not None:
        return True
    if tokens[idx].endswith(",") and idx + 1 < len(tokens) and _parse_list_num(tokens[idx + 1]) is not None:
        return True
    return False


def _body_is_coherent_item(body_tokens: list[str]) -> bool:
    if len(body_tokens) > _MAX_BARE_ITEM_WORDS:
        return False
    # Anti-hijacking: never span across multiple unrelated sentences hunting for N+1.
    sent_ends = sum(1 for t in body_tokens if t and t[-1] in ".!?")
    if sent_ends > 1:
        return False
    if sent_ends == 1 and body_tokens and body_tokens[-1][-1] not in ".!?":
        return False
    return True


def _split_sequential_from(
    tokens: list[str],
    start_num: int,
    *,
    allow_prefix_number: bool = False,
) -> list[tuple[int, list[str]]] | None:
    if not tokens:
        return None
    idx = 0
    if allow_prefix_number and tokens[0].lower().strip(".,:;") == "number" and len(tokens) >= 2:
        idx = 1
    first = _parse_list_num(tokens[idx])
    if first is None or first[0] != start_num:
        return None
    if _is_in_comma_digit_list(tokens, idx):
        return None
    if idx + 1 < len(tokens):
        nxt = tokens[idx + 1].lower().strip(".,:;!?\"'")
        if nxt in _LIST_BLOCK_NEXT:
            return None
    markers: list[tuple[int, int, int]] = [(idx, idx + 1, start_num)]
    want = start_num + 1
    scan = idx + 1
    while scan < len(tokens) and want <= 20:
        tok = tokens[scan]
        parsed = _parse_list_num(tok)
        if parsed is not None and parsed[0] == want and not _is_in_comma_digit_list(tokens, scan):
            prev_word = tokens[scan - 1].lower().strip(".,:;!?\"'")
            next_word = tokens[scan + 1].lower().strip(".,:;!?\"'") if scan + 1 < len(tokens) else ""
            if (
                prev_word not in _LIST_BLOCK_PREV
                and next_word not in _LIST_BLOCK_NEXT
                and scan > markers[-1][1]
            ):
                body_so_far = tokens[markers[-1][1]:scan]
                if not _body_is_coherent_item(body_so_far):
                    break
                markers.append((scan, scan + 1, want))
                want += 1
        scan += 1
    if len(markers) == 1:
        return None
    items: list[tuple[int, list[str]]] = []
    for i, (_ms, me, num_val) in enumerate(markers):
        body_end = markers[i + 1][0] if i + 1 < len(markers) else len(tokens)
        items.append((num_val, tokens[me:body_end]))
    if any(not body for _n, body in items[:-1]):
        return None
    if len(items) == 2 and not items[-1][1]:
        return None
    if not _body_is_coherent_item(items[-1][1]):
        return None
    return items


def _format_sequential_items(items: list[tuple[int, list[str]]]) -> list[str]:
    lines: list[str] = []
    for num_val, body_tokens in items:
        body = _clean_item_body(body_tokens)
        lines.append(f"{num_val}. {body}" if body else f"{num_val}.")
    return lines


def format_numbered_list(text: str) -> str:
    """Format spoken numbered answers into clean `1. ...\\n2. ...` lines when unambiguous."""
    stripped = str(text or "").strip()
    if not stripped or "\n" in stripped:
        return stripped
    # Path A: explicit "<num> dot[,] <non-digit>" markers anywhere in the utterance.
    explicit = _format_explicit_dot_list(stripped)
    if explicit is not None:
        return explicit
    # Path B: sequential labeled lists ("question 1 ... question 2 ...").
    labeled = _format_labeled_list(stripped)
    if labeled is not None:
        return labeled
    # Path C: strict bare sequential (1 -> 2 -> 3 ...) at start OR after lead-in punctuation.
    tokens = stripped.split()
    items = _split_sequential_from(tokens, 1, allow_prefix_number=False)
    if items:
        return "\n".join(_format_sequential_items(items))
    for pos in range(1, len(tokens) - 1):
        if tokens[pos - 1] and tokens[pos - 1][-1] in ".!?:,":
            parsed = _parse_list_num(tokens[pos])
            if parsed is not None and parsed[0] == 1:
                sub = _split_sequential_from(tokens[pos:], 1, allow_prefix_number=False)
                if sub:
                    prefix = " ".join(tokens[:pos])
                    return prefix + "\n" + "\n".join(_format_sequential_items(sub))
    return stripped


def continue_numbered_list(previous: str, text: str) -> str | None:
    """If `previous` ends on item `N.` (or `Question N`) and `text` starts with `N+1`, return `\\n<formatted>`."""
    prev_lines = [ln for ln in str(previous or "").splitlines() if ln.strip()]
    if not prev_lines:
        return None
    stripped = str(text or "").strip()
    if not stripped or stripped.startswith("\n"):
        return None
    lbl_m = _LAST_LABELED_LINE_RE.match(prev_lines[-1])
    if lbl_m:
        lbl = lbl_m.group(1).lower()
        prev_num = int(lbl_m.group(2))
        if 1 <= prev_num <= 19:
            want = prev_num + 1
            m = _LABELED_LIST_RE.match(stripped)
            if m and m.group("label").lower() == lbl:
                num_raw = m.group("num").lower()
                num_val = _LIST_WORDS.get(num_raw) or int(num_raw)
                if num_val == want:
                    body = _cap_first(stripped[m.end():].strip(" ,;:"))
                    return f"\n{lbl.capitalize()} {want}. {body}" if body else f"\n{lbl.capitalize()} {want}"
        return None
    last_m = _LAST_ITEM_LINE_RE.match(prev_lines[-1])
    if not last_m:
        return None
    prev_num = int(last_m.group(1))
    if not (1 <= prev_num <= 19):
        return None
    want = prev_num + 1
    exp = _format_explicit_dot_list(stripped)
    if exp is not None and exp.startswith(f"{want}."):
        return "\n" + exp
    tokens = stripped.split()
    idx = 1 if (len(tokens) >= 2 and tokens[0].lower().strip(".,:;") == "number") else 0
    first = _parse_list_num(tokens[idx]) if idx < len(tokens) else None
    if first is None or first[0] != want:
        return None
    if idx + 1 < len(tokens):
        nxt = tokens[idx + 1].lower().strip(".,:;!?\"'")
        if nxt in _LIST_BLOCK_NEXT:
            return None
    multi = _split_sequential_from(tokens, want, allow_prefix_number=True)
    if multi:
        return "\n" + "\n".join(_format_sequential_items(multi))
    body = _clean_item_body(tokens[idx + 1:])
    return f"\n{want}. {body}" if body else f"\n{want}."
