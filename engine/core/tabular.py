"""Pure Layer-1 tabular text decoding, numeric token parsing, and dialect detection.

Zero heavy scientific imports (``numpy``, ``scipy``, ``pandas``, ``matplotlib``,
``xlrd``) so engine cold start stays fast and plugins can share one hardened core.
"""

from __future__ import annotations

import csv
import logging
import math
import re
from collections import Counter
from collections.abc import Sequence
from typing import Any

logger = logging.getLogger("kenthy.core.tabular")

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0"
OLE2_MAGIC = _OLE2_MAGIC
_BINARY_MAGIC_PREFIXES = (
    b"\x89PNG\r\n\x1a\n",
    b"%PDF-",
    b"\xff\xd8\xff",
    b"GIF8",
    b"PK\x03\x04",
    _OLE2_MAGIC,
)

_RE_NUM_DOT = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eEdD][+-]?\d+)?$")
_RE_NUM_COMMA = re.compile(r"^[+-]?(?:\d+(?:,\d*)?|,\d+)(?:[eEdD][+-]?\d+)?$")
_RE_THOUSAND_BR = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+,\d+(?:[eEdD][+-]?\d+)?$")
_RE_THOUSAND_US = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+\.\d+(?:[eEdD][+-]?\d+)?$")
_RE_INT_BR_THOUSAND = re.compile(r"^[+-]?[1-9]\d{0,2}(?:\.\d{3})+$")
_RE_INT_US_THOUSAND = re.compile(r"^[+-]?[1-9]\d{0,2}(?:,\d{3})+$")
_RE_INT_SCI = re.compile(r"^[+-]?\d+(?:[eEdD][+-]?\d+)?$")
_FORTRAN_EXP_RE = re.compile(r"([0-9.,])[dD]([+-]?\d+)$")
_RE_TIME_STAMP = re.compile(r"^\d{1,4}:\d{2}(?::\d{2}(?:[.,]\d+)?)?$")
_RE_DATE_STAMP = re.compile(r"^\d{1,4}[/-]\d{1,2}[/-]\d{1,4}(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?$")
_RE_UNIT_TOKEN = re.compile(r"^[\(\[][^\]\)]{1,18}[\)\]]$|^/\s*[A-Za-zµμΩΩ°%]+$")

_OVERFLOW_TOKENS = frozenset(
    {"oflo", "+oflo", "-oflo", "ovld", "+ovld", "-ovld", "overload", "overflow"}
)
_NON_FINITE_TOKENS = _OVERFLOW_TOKENS | frozenset(
    {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}
)
_NULL_TOKENS = frozenset({"", "null", "none", "na", "n/a", "---", "--", "-"}) | _NON_FINITE_TOKENS

__all__ = [
    "OLE2_MAGIC",
    "decode_bytes_safe",
    "dedupe_headers",
    "detect_dialect_and_block",
    "is_binary_bytes",
    "is_ole2_bytes",
    "is_overflow_token",
    "merge_header_unit_tokens",
    "parse_float_token",
    "split_line",
    "split_stem_and_ext",
]


def is_ole2_bytes(content: bytes) -> bool:
    """Return ``True`` when ``content`` starts with the legacy OLE2/XLS magic header."""
    return content.startswith(_OLE2_MAGIC)


def is_binary_bytes(content: bytes) -> bool:
    """Return ``True`` when ``content`` starts with a known non-text binary signature."""
    return any(content.startswith(prefix) for prefix in _BINARY_MAGIC_PREFIXES)


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _clean_token(val: Any) -> str:
    raw = str(val).strip().strip('"').strip("'")
    return (
        raw.replace("\ufeff", "")
        .replace("\xa0", "")
        .replace("\u200b", "")
        .replace("\u2212", "-")
        .strip()
    )


def _is_bool_like(val: Any) -> bool:
    if isinstance(val, bool):
        return True
    cls = type(val)
    return cls.__module__ == "numpy" and cls.__name__ in {"bool", "bool_"}


def _is_numpy_float(val: Any) -> bool:
    cls = type(val)
    return cls.__module__ == "numpy" and "float" in cls.__name__.lower()


def _is_numpy_number(val: Any) -> bool:
    cls = type(val)
    if cls.__module__ != "numpy":
        return False
    name = cls.__name__.lower()
    return any(tok in name for tok in ("int", "float", "uint"))


def _is_explicit_non_finite(val: Any) -> bool:
    if val is None or _is_bool_like(val):
        return False
    if isinstance(val, float) or _is_numpy_float(val):
        return math.isinf(float(val))
    return _clean_token(val).lower() in _NON_FINITE_TOKENS


def _finite_float_or_nan(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        return math.nan
    return value if math.isfinite(value) else math.nan


def decode_bytes_safe(content: bytes, forced_encoding: str = "auto") -> tuple[str, str]:
    """Decode text bytes safely across UTF-16, UTF-8-BOM, UTF-8, CP1252, and Latin-1."""
    if not content:
        return "", "utf-8"
    if is_binary_bytes(content):
        raise ValueError("Arquivo binário não suportado como tabela de texto.")

    if forced_encoding and forced_encoding != "auto":
        try:
            text = content.decode(forced_encoding, errors="replace")
        except LookupError as exc:
            raise ValueError(f"Codificação '{forced_encoding}' desconhecida.") from exc
        return _normalize_newlines(text), forced_encoding

    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return _normalize_newlines(content.decode("utf-16", errors="replace")), "utf-16"

    if content.startswith(b"\xef\xbb\xbf"):
        return _normalize_newlines(content.decode("utf-8-sig", errors="replace")), "utf-8-sig"

    sample = content[: min(2048, len(content))]
    null_ratio = sample.count(b"\x00") / max(1, len(sample))
    if null_ratio > 0.20:
        cand = (
            "utf-16-le"
            if sample[1::2].count(b"\x00") >= sample[0::2].count(b"\x00")
            else "utf-16-be"
        )
        try:
            return _normalize_newlines(content.decode(cand)), cand
        except UnicodeDecodeError as exc:
            logger.debug("UTF-16 heuristic failed (%s), falling back to UTF-8/CP1252", exc)

    for enc in ("utf-8", "cp1252"):
        try:
            return _normalize_newlines(content.decode(enc)), enc
        except UnicodeDecodeError as exc:
            logger.debug("Decode with %s failed: %s", enc, exc)

    return _normalize_newlines(content.decode("latin-1", errors="replace")), "latin-1"


def is_overflow_token(val: Any) -> bool:
    """Return ``True`` when ``val`` represents an instrument overflow/overload marker."""
    if val is None or _is_bool_like(val):
        return False
    return _clean_token(val).lower() in _OVERFLOW_TOKENS


def parse_float_token(val: Any, decimal: str = "auto") -> float:
    """Parse a numeric token supporting BR/US decimals, thousands, and Fortran ``D`` exponents."""
    if val is None or _is_bool_like(val):
        return math.nan
    if isinstance(val, (int, float)) or _is_numpy_number(val):
        fval = float(val)
        return fval if math.isfinite(fval) else math.nan

    s = _clean_token(val)
    if not s or s.lower() in _NULL_TOKENS:
        return math.nan

    if "d" in s or "D" in s:
        s = _FORTRAN_EXP_RE.sub(r"\1e\2", s)

    if decimal == ".":
        if "," not in s:
            return _finite_float_or_nan(s)
        if _RE_THOUSAND_US.match(s) or _RE_INT_US_THOUSAND.match(s):
            return _finite_float_or_nan(s.replace(",", ""))
        if "." not in s and _RE_NUM_COMMA.match(s):
            return _finite_float_or_nan(s.replace(",", "."))
        return math.nan

    if decimal == ",":
        if _RE_THOUSAND_BR.match(s) or _RE_INT_BR_THOUSAND.match(s):
            return _finite_float_or_nan(s.replace(".", "").replace(",", "."))
        if "." not in s:
            return _finite_float_or_nan(s.replace(",", "."))
        if "," not in s and _RE_NUM_DOT.match(s):
            return _finite_float_or_nan(s)
        return math.nan

    has_comma = "," in s
    has_dot = "." in s
    if not has_comma:
        if s.count(".") > 1 and _RE_INT_BR_THOUSAND.match(s):
            return _finite_float_or_nan(s.replace(".", ""))
        return _finite_float_or_nan(s)
    if not has_dot:
        if s.count(",") > 1 and _RE_INT_US_THOUSAND.match(s):
            return _finite_float_or_nan(s.replace(",", ""))
        return _finite_float_or_nan(s.replace(",", "."))

    mantissa = re.split(r"[eE]", s)[0]
    if mantissa.rfind(",") > mantissa.rfind("."):
        if _RE_THOUSAND_BR.match(s):
            return _finite_float_or_nan(s.replace(".", "").replace(",", "."))
    elif _RE_THOUSAND_US.match(s):
        return _finite_float_or_nan(s.replace(",", ""))
    return math.nan


def split_line(line: str, sep: str | None) -> list[str]:
    """Split a single line using a literal delimiter or whitespace regex mode."""
    if sep is None or sep == r"\s+":
        return [tok.strip() for tok in re.split(r"\s+", line.strip()) if tok.strip()]
    if sep == r"\s{2,}":
        return [tok.strip() for tok in re.split(r"\s{2,}", line.strip()) if tok.strip()]
    try:
        reader = csv.reader([line], delimiter=sep, quotechar='"', skipinitialspace=True)
        return [tok.strip() for tok in next(reader)]
    except (csv.Error, StopIteration):
        return [tok.strip() for tok in line.split(sep)]


def merge_header_unit_tokens(
    header_tokens: Sequence[str],
    data_cols: int | None = None,
) -> list[str] | None:
    """Merge trailing unit tokens like ``(V)``, ``[mA]``, or ``/Hz`` onto preceding headers."""
    if data_cols is not None:
        if len(header_tokens) <= data_cols or data_cols <= 0:
            return None
        merged: list[str] = []
        for tok in header_tokens:
            clean = tok.strip()
            if merged and _RE_UNIT_TOKEN.match(clean):
                merged[-1] = f"{merged[-1]} {clean}".strip()
            else:
                merged.append(clean)
        return merged if len(merged) == data_cols else None

    merged_free: list[str] = []
    for tok in header_tokens:
        clean = tok.strip()
        if not clean:
            continue
        if merged_free and _RE_UNIT_TOKEN.match(clean):
            merged_free[-1] = f"{merged_free[-1]} {clean}".strip()
        else:
            merged_free.append(clean)
    return merged_free


def dedupe_headers(raw_headers: Sequence[str]) -> list[str]:
    """Normalize blank/``Unnamed`` headers and guarantee unique column names."""
    out: list[str] = []
    used: set[str] = set()
    for idx, raw in enumerate(raw_headers):
        name = str(raw).strip().strip('"').strip("'")
        if not name or name.lower().startswith("unnamed"):
            name = f"Col_{idx + 1}"
        candidate = name
        suffix = 2
        while candidate in used:
            candidate = f"{name}_{suffix}"
            suffix += 1
        used.add(candidate)
        out.append(candidate)
    return out


def split_stem_and_ext(filename: str) -> tuple[str, str]:
    """Split ``filename`` into ``(stem, lowercase_ext_without_dot)`` safely."""
    clean = str(filename or "").replace("\\", "/").split("/")[-1].strip()
    if not clean:
        return "Amostra", ""
    base, dot, ext_cand = clean.rpartition(".")
    if dot and base and 1 <= len(ext_cand) <= 5 and ext_cand.isalnum() and not ext_cand.isdigit():
        return base, ext_cand.casefold()
    return clean, ""


def _is_neutral_token(token: str) -> bool:
    return (
        not token
        or token.lower() in _NULL_TOKENS
        or bool(_RE_TIME_STAMP.match(token))
        or bool(_RE_DATE_STAMP.match(token))
    )


def _token_compatible(token: str, decimal: str) -> tuple[bool, bool]:
    t = _clean_token(token)
    if _is_neutral_token(t):
        return True, False
    if _RE_INT_SCI.match(t):
        return True, False
    if decimal == ".":
        if _RE_NUM_DOT.match(t) or _RE_THOUSAND_US.match(t) or _RE_INT_US_THOUSAND.match(t):
            return True, ("." in t)
        return False, False
    if _RE_NUM_COMMA.match(t) or _RE_THOUSAND_BR.match(t) or _RE_INT_BR_THOUSAND.match(t):
        return True, ("," in t)
    return False, False


def _evaluate_numeric_line(line: str, sep: str, decimal: str) -> tuple[bool, int, int, int]:
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", "!", "//")):
        return False, 0, 0, 0
    tokens = split_line(stripped, sep)
    useful = tokens[:-1] if (len(tokens) > 3 and tokens[-1] == "") else tokens
    if len(useful) < 2:
        return False, len(useful), 0, 0

    n_num = 0
    n_explicit_nf = 0
    n_dec_evid = 0
    for tok in useful:
        ok, evid = _token_compatible(tok, decimal)
        if not ok:
            return False, len(useful), 0, 0
        t = _clean_token(tok)
        if not _is_neutral_token(t):
            n_num += 1
        elif _is_explicit_non_finite(t):
            n_explicit_nf += 1
        if evid:
            n_dec_evid += 1

    if n_num < 2 and not (n_num >= 1 and n_explicit_nf >= 1):
        return False, len(useful), n_num, n_dec_evid
    return True, len(useful), n_num, n_dec_evid


def _is_partial_empty_data_line(line: str, sep: str, decimal: str) -> bool:
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", "!", "//")):
        return False
    tokens = split_line(stripped, sep)
    useful = tokens[:-1] if (len(tokens) > 3 and tokens[-1] == "") else tokens
    if len(useful) < 2:
        return False
    n_num = 0
    n_empty = 0
    for tok in useful:
        ok, _ = _token_compatible(tok, decimal)
        if not ok:
            return False
        if _is_neutral_token(_clean_token(tok)):
            n_empty += 1
        else:
            n_num += 1
    return n_num >= 1 and n_empty >= 1


def _find_first_numeric_row(
    lines: Sequence[str], start_idx: int, sep: str, dec: str
) -> int | None:
    limit = min(len(lines), start_idx + 500)
    for i in range(start_idx, limit):
        ok1, c1, _, _ = _evaluate_numeric_line(lines[i], sep, dec)
        if not ok1:
            continue
        confirmations = 1
        seen = 0
        j = i + 1
        while j < len(lines) and seen < 5:
            if lines[j].strip():
                seen += 1
                ok_j, c_j, _, _ = _evaluate_numeric_line(lines[j], sep, dec)
                if ok_j and abs(c_j - c1) <= 1:
                    confirmations += 1
            j += 1
        if confirmations >= min(3, 1 + seen):
            return i
    return None


def _find_header_above(
    lines: Sequence[str],
    first_num_idx: int,
    search_start: int,
    sep: str,
    dec: str,
    col_modal: int,
) -> tuple[int, bool]:
    for h in range(first_num_idx - 1, max(-1, search_start - 1), -1):
        if not lines[h].strip():
            continue
        ok_h, _, _, _ = _evaluate_numeric_line(lines[h], sep, dec)
        if ok_h:
            break
        if _is_partial_empty_data_line(lines[h], sep, dec):
            continue
        for sep_h in (sep, ",", ";", "\t", "|", r"\s+"):
            toks_h = split_line(lines[h], sep_h)
            if toks_h and toks_h[-1] == "":
                toks_h = toks_h[:-1]
            toks_adj = merge_header_unit_tokens(toks_h, col_modal) or toks_h
            if len(toks_adj) >= 2 and (sep_h == sep or abs(len(toks_adj) - col_modal) <= 2):
                return h, True
        break
    return first_num_idx, False


def detect_dialect_and_block(
    lines: Sequence[str],
    sep_override: str = "auto",
    dec_override: str = "auto",
) -> tuple[str, str, int, bool, int | None]:
    """Detect delimiter, decimal mark, header row, and end index of the numeric block."""
    if not lines:
        return ",", ".", 0, False, None

    marker_idx = next(
        (
            idx + 1
            for idx, line in enumerate(lines)
            if line.strip().lower() in ("[data]", "[dados]", "data:")
            or line.strip().lower().startswith("end comments")
        ),
        None,
    )
    start_search = marker_idx if marker_idx is not None else 0
    seps = [sep_override] if sep_override != "auto" else ["\t", ";", ",", "|", r"\s+"]
    decs = [dec_override] if dec_override != "auto" else [".", ","]

    best_score = -1e9
    best_cfg: tuple[str, str, int, bool, int | None] = (",", ".", start_search, True, None)

    for sep_c in seps:
        for dec_c in decs:
            first_num = _find_first_numeric_row(lines, start_search, sep_c, dec_c)
            if first_num is None:
                continue

            col_counts: list[int] = []
            valid_rows = 0
            tested_rows = 0
            dec_evid_total = 0
            end_idx: int | None = None
            for k in range(first_num, len(lines)):
                s_line = lines[k].strip()
                if not s_line:
                    continue
                ok_k, ck, _, evk = _evaluate_numeric_line(s_line, sep_c, dec_c)
                if tested_rows < 25:
                    tested_rows += 1
                    if ok_k:
                        valid_rows += 1
                        col_counts.append(ck)
                        dec_evid_total += evk
                if not ok_k and valid_rows >= 3:
                    has_more = False
                    ahead = 0
                    m = k + 1
                    while m < len(lines) and ahead < 10:
                        if lines[m].strip():
                            ahead += 1
                            if _evaluate_numeric_line(lines[m], sep_c, dec_c)[0]:
                                has_more = True
                                break
                        m += 1
                    if not has_more:
                        end_idx = k
                        break

            if valid_rows == 0 or not col_counts:
                continue
            counts = Counter(col_counts)
            max_freq = max(counts.values())
            col_modal = min(col for col, freq in counts.items() if freq == max_freq)
            validity = valid_rows / max(1, tested_rows)
            consistency = sum(1 for c in col_counts if c == col_modal) / len(col_counts)
            score = (
                validity * 100.0
                + consistency * 40.0
                + min(col_modal, 8) * 4.0
                + dec_evid_total * 2.5
                + (1.5 if sep_c in ("\t", ";", ",", "|") else 0.0)
                + (0.2 if dec_evid_total == 0 and dec_c == "." else 0.0)
            )
            header_idx, has_header = _find_header_above(
                lines, first_num, start_search, sep_c, dec_c, col_modal
            )
            if score > best_score:
                best_score = score
                best_cfg = (sep_c, dec_c, header_idx, has_header, end_idx)

    return best_cfg
