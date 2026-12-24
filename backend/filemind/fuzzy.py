"""Fuzzy matching, Chinese pinyin/English abbreviation keys, highlight mapping, and query syntax."""

from __future__ import annotations

import itertools
import re
from typing import Any

from pypinyin import Style, lazy_pinyin, pinyin
from rapidfuzz import fuzz

MAX_POLYPHONE_COMBOS = 8

_TOKEN_SPLIT_RE = re.compile(r"[^A-Za-z0-9]+")
_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|\d+")
_SYNTAX_SIZE_RE = re.compile(r"^([<>]=?)?(\d+(?:\.\d+)?)([bkmg]?b?)?$", re.IGNORECASE)
_HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

SOURCE_ALIASES = {
    "wechat": "wechat",
    "wx": "wechat",
    "微信": "wechat",
    "browser": "browser",
    "dl": "browser",
    "浏览器": "browser",
    "feishu": "feishu",
    "fs": "feishu",
    "lark": "feishu",
    "飞书": "feishu",
}


def _is_cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"


def _en_words(text: str) -> list[str]:
    words: list[str] = []
    for chunk in _TOKEN_SPLIT_RE.split(text):
        if not chunk:
            continue
        sub = _CAMEL_RE.findall(chunk)
        words.extend(sub if sub else [chunk])
    return words


def _build_en_abbrs(name: str) -> list[str]:
    stem = name.rsplit(".", 1)[0] if "." in name else name
    words = _en_words(stem)
    if not words:
        return []
    abbrs: list[str] = []
    # Full word-initials including digits tokens (e.g. Q4_Sales_Report -> q4sr)
    full_init = "".join(w.lower() if w.isdigit() else w[0].lower() for w in words if w)
    if full_init:
        abbrs.append(full_init)
    # Alpha-only initials (e.g. Q4_Sales_Report -> qsr)
    alpha_words = [w for w in words if any(c.isalpha() for c in w)]
    if alpha_words:
        alpha_init = "".join(w[0].lower() for w in alpha_words)
        if alpha_init and alpha_init not in abbrs:
            abbrs.append(alpha_init)
    # Also first char of every token (Q4_Sales_Report -> qsr)
    first_chars = "".join(w[0].lower() for w in words if w)
    if first_chars and first_chars not in abbrs:
        abbrs.append(first_chars)
    return abbrs


def _char_first_letters(name: str) -> list[tuple[int, list[str]]]:
    """Return [(char_index, [possible lowercase initials])] for searchable characters."""
    result: list[tuple[int, list[str]]] = []
    for idx, ch in enumerate(name):
        if _is_cjk(ch):
            opts = pinyin(ch, style=Style.FIRST_LETTER, heteronym=True)
            letters: list[str] = []
            if opts and opts[0]:
                for item in opts[0]:
                    if item:
                        c = item[0].lower()
                        if c.isascii() and c.isalnum() and c not in letters:
                            letters.append(c)
            if not letters:
                letters = [ch.lower()]
            result.append((idx, letters))
        elif ch.isascii() and ch.isalnum():
            result.append((idx, [ch.lower()]))
    return result


def build_name_keys(name: str) -> tuple[str, str, str]:
    """Return (pinyin_full, pinyin_abbr_multi, en_abbr_multi) for a filename."""
    if not name:
        return "", "", ""

    stem = name.rsplit(".", 1)[0] if "." in name else name

    # Full pinyin concatenated (lowercase)
    full_parts = lazy_pinyin(stem, style=Style.NORMAL)
    pinyin_full = "".join(p.lower() for p in full_parts if p).strip()

    # Polyphone-aware first-letter abbreviations (capped at MAX_POLYPHONE_COMBOS)
    per_char_opts: list[list[str]] = []
    for ch in stem:
        if _is_cjk(ch):
            opts = pinyin(ch, style=Style.FIRST_LETTER, heteronym=True)
            uniq: list[str] = []
            if opts and opts[0]:
                for item in opts[0]:
                    if item:
                        c = item[0].lower()
                        if c.isascii() and c.isalnum() and c not in uniq:
                            uniq.append(c)
            per_char_opts.append(uniq or [""])
        elif ch.isascii() and ch.isalnum():
            per_char_opts.append([ch.lower()])

    abbr_combos: list[str] = []
    if per_char_opts:
        # Always include primary combination first
        primary = "".join(opts[0] for opts in per_char_opts)
        if primary:
            abbr_combos.append(primary)
        # Generate bounded polyphone variations
        if any(len(o) > 1 for o in per_char_opts):
            limited = [o[:2] for o in per_char_opts]
            for combo in itertools.product(*limited):
                s = "".join(combo)
                if s and s not in abbr_combos:
                    abbr_combos.append(s)
                    if len(abbr_combos) >= MAX_POLYPHONE_COMBOS:
                        break
    pinyin_abbr = " ".join(abbr_combos)

    en_abbr = " ".join(_build_en_abbrs(name))
    return pinyin_full, pinyin_abbr, en_abbr


def _subsequence_indices(target: str, query: str) -> list[int] | None:
    indices: list[int] = []
    pos = 0
    for qch in query:
        found = target.find(qch, pos)
        if found == -1:
            return None
        indices.append(found)
        pos = found + 1
    return indices


def compute_name_match_indices(name: str, query: str) -> list[int]:
    """Return sorted character indices in `name` to highlight for `query`."""
    q = (query or "").strip().lower()
    if not name or not q:
        return []

    name_lower = name.lower()

    # 1. Direct substring match
    idx = name_lower.find(q)
    if idx != -1:
        return list(range(idx, idx + len(q)))

    # Only run pinyin/en abbreviation matching for ASCII queries
    q_clean = re.sub(r"\s+", "", q)
    if not q_clean:
        return []

    # 2. Pinyin first-letter contiguous match (polyphone-aware)
    char_letters = _char_first_letters(name)
    m = len(q_clean)
    n = len(char_letters)
    if m <= n:
        for start in range(n - m + 1):
            ok = True
            for offset in range(m):
                if q_clean[offset] not in char_letters[start + offset][1]:
                    ok = False
                    break
            if ok:
                return [char_letters[start + offset][0] for offset in range(m)]

    # 3. English word-initial / camelCase abbreviation match
    word_starts: list[tuple[int, str]] = []
    for match in re.finditer(r"[A-Za-z0-9]+", name):
        chunk = match.group(0)
        base = match.start()
        sub_matches = list(_CAMEL_RE.finditer(chunk))
        if sub_matches:
            for sm in sub_matches:
                word_starts.append((base + sm.start(), sm.group(0).lower()))
        else:
            word_starts.append((base, chunk.lower()))

    if word_starts:
        # Try matching query sequentially across word starts
        wi = 0
        qi = 0
        matched: list[int] = []
        while wi < len(word_starts) and qi < len(q_clean):
            w_pos, w_text = word_starts[wi]
            if w_text.startswith(q_clean[qi]):
                matched.append(w_pos)
                qi += 1
                # Also allow consuming digits inside a token like "Q4"
                if len(w_text) > 1 and qi < len(q_clean) and w_text[1:].startswith(q_clean[qi]):
                    matched.append(w_pos + 1)
                    qi += 1
            wi += 1
        if qi == len(q_clean):
            return sorted(set(matched))

    # 4. Pinyin first-letter subsequence match
    if not _HAS_CJK_RE.search(q_clean):
        pos = 0
        sub_matched: list[int] = []
        for qch in q_clean:
            found = False
            while pos < n:
                orig_idx, opts = char_letters[pos]
                pos += 1
                if qch in opts:
                    sub_matched.append(orig_idx)
                    found = True
                    break
            if not found:
                sub_matched = []
                break
        if sub_matched:
            return sub_matched

    # 5. Direct character subsequence match
    sub = _subsequence_indices(name_lower, q_clean)
    if sub is not None:
        return sub

    return []


def _parse_size_bytes(raw: str) -> tuple[str, int] | None:
    m = _SYNTAX_SIZE_RE.match(raw.strip())
    if not m:
        return None
    op = m.group(1) or ">="
    num = float(m.group(2))
    unit = (m.group(3) or "b").lower().rstrip("b")
    mult = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}.get(unit, 1)
    return op, int(num * mult)


def parse_query_syntax(raw_q: str) -> dict[str, Any]:
    """Parse optional inline filters: ext:pdf from:wechat size:>10m @offline."""
    result: dict[str, Any] = {
        "q": "",
        "ext": None,
        "source_app": None,
        "min_size": None,
        "max_size": None,
        "only_offline": False,
    }
    if not raw_q:
        return result

    free_parts: list[str] = []
    for tok in raw_q.strip().split():
        low = tok.lower()
        if low == "@offline":
            result["only_offline"] = True
        elif low.startswith("ext:") and len(low) > 4:
            val = low[4:].strip()
            result["ext"] = val if val.startswith(".") else f".{val}"
        elif low.startswith("from:") and len(low) > 5:
            val = low[5:].strip()
            result["source_app"] = SOURCE_ALIASES.get(val, val)
        elif low.startswith("size:") and len(low) > 5:
            parsed = _parse_size_bytes(low[5:])
            if parsed:
                op, val = parsed
                if op.startswith(">"):
                    result["min_size"] = val
                else:
                    result["max_size"] = val
            else:
                free_parts.append(tok)
        else:
            free_parts.append(tok)

    result["q"] = " ".join(free_parts).strip()
    return result


def fuzzy_score_filename(
    name: str,
    pinyin_abbr: str,
    pinyin_full: str,
    en_abbr: str,
    query: str,
) -> float:
    """Return a 0..100+ relevance score for filename/abbreviation/fuzzy match."""
    q = (query or "").strip().lower()
    if not q or not name:
        return 0.0

    q_compact = re.sub(r"\s+", "", q)
    name_low = name.lower()
    stem_low = name_low.rsplit(".", 1)[0] if "." in name_low else name_low

    # Tier 1: Exact name/stem
    if q == name_low or q == stem_low:
        return 120.0
    # Tier 2: Prefix match
    if name_low.startswith(q):
        return 108.0
    # Tier 3: Substring match
    if q in name_low:
        return 96.0

    # Tier 4: Pinyin / English abbreviation exact or substring match
    abbr_tokens = [t for t in pinyin_abbr.split() if t]
    en_tokens = [t for t in en_abbr.split() if t]

    for tok in abbr_tokens:
        if q_compact == tok:
            return 94.0
        if tok.startswith(q_compact):
            return 90.0
        if len(q_compact) >= 2 and q_compact in tok:
            return 84.0

    for tok in en_tokens:
        if q_compact == tok:
            return 94.0
        if tok.startswith(q_compact):
            return 90.0
        if len(q_compact) >= 2 and q_compact in tok:
            return 84.0

    # Tier 5: Full pinyin match
    if pinyin_full and len(q_compact) >= 2:
        if pinyin_full.startswith(q_compact):
            return 86.0
        if q_compact in pinyin_full:
            return 80.0

    # Tier 6: Subsequence match on filename / primary pinyin abbr
    if len(q_compact) >= 2:
        if _subsequence_indices(name_low, q_compact) is not None:
            return 72.0
        if abbr_tokens and _subsequence_indices(abbr_tokens[0], q_compact) is not None:
            return 68.0
        if _HAS_CJK_RE.search(q_compact) and pinyin_full:
            pass

    # Tier 7: Typo-tolerant edit distance via rapidfuzz
    best_fuzz = max(
        fuzz.WRatio(q, stem_low),
        fuzz.partial_ratio(q_compact, stem_low),
    )
    if pinyin_full and not _HAS_CJK_RE.search(q_compact) and len(q_compact) >= 3:
        best_fuzz = max(best_fuzz, fuzz.partial_ratio(q_compact, pinyin_full) * 0.9)

    if best_fuzz >= 72:
        return round(40.0 + (best_fuzz - 72.0) * 1.1, 2)

    return 0.0
