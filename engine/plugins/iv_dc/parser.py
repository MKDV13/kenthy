"""Universal multi-dialect I×V DC parser (CSV/TXT/DAT/TSV/LabWorks/Keithley 4200 XLS).

Pure layer-1 module: zero side effects on stdout, zero cross-plugin imports,
and strict JSON-safe output compatible with ``schemas/dataset.schema.json``.
"""

from __future__ import annotations

import csv
import importlib
import io
import logging
import math
import re
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import numpy as np
    import pandas as pd

logger = logging.getLogger("kenthy.plugins.iv_dc.parser")

_RE_NUM_DOT = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eEdD][+-]?\d+)?$")
_RE_NUM_COMMA = re.compile(r"^[+-]?(?:\d+(?:,\d+)?|,\d+)(?:[eEdD][+-]?\d+)?$")
_RE_THOUSAND_BR = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+,\d+(?:[eEdD][+-]?\d+)?$")
_RE_THOUSAND_US = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+\.\d+(?:[eEdD][+-]?\d+)?$")
_RE_INT_SCI = re.compile(r"^[+-]?\d+(?:[eEdD][+-]?\d+)?$")
_RE_TIME_STAMP = re.compile(r"^\d{1,4}:\d{2}(?::\d{2}(?:[.,]\d+)?)?$")
_RE_DATE_STAMP = re.compile(r"^\d{1,4}[/-]\d{1,2}[/-]\d{1,4}(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?$")
_RE_UNIT_SECTION = re.compile(r"(?:\(([^)]+)\)|\[([^\]]+)\]|/\s*([a-zA-Zµμ]+)\s*$)")

_OVERFLOW_TOKENS = frozenset({"oflo", "+oflo", "-oflo", "ovld", "overload", "overflow"})
_NON_FINITE_TOKENS = _OVERFLOW_TOKENS | frozenset(
    {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}
)
_NULL_TOKENS = frozenset({"", "null", "none", "na", "n/a", "---", "--", "-"}) | _NON_FINITE_TOKENS

_BINARY_MAGIC_PREFIXES = (
    b"\x89PNG\r\n\x1a\n",
    b"%PDF-",
    b"\xff\xd8\xff",
    b"GIF8",
    b"PK\x03\x04",
)

_VOLTAGE_LONG_ALIASES = (
    "source voltage",
    "voltage",
    "potential",
    "potencial",
    "tensão",
    "tensao",
    "we(1).potential",
    "ewe",
    "volt",
    "bias",
    "drainv",
    "anodev",
    "gatev",
    "smu1_v",
    "smu2_v",
    "v (v)",
    "v (mv)",
    "e (v)",
    "e (mv)",
)
_CURRENT_LONG_ALIASES = (
    "measure current",
    "current density (ma/cm²)",
    "current density (ma/cm2)",
    "current density",
    "densidade de corrente",
    "current",
    "corrente",
    "we(1).current",
    "curr",
    "corr",
    "draini",
    "anodei",
    "gatei",
    "smu1_i",
    "smu2_i",
    "i (a)",
    "i (ma)",
    "i (µa)",
    "i (ua)",
    "i (na)",
    "i (pa)",
    "j (ma/cm²)",
    "j (ma/cm2)",
)
_TIME_LONG_ALIASES = (
    "time stamp (sec)",
    "time stamp",
    "timestamp",
    "elapsed",
    "time (s)",
    "tempo (s)",
    "time",
    "tempo",
)

_VOLTAGE_EXACT_TOKENS = frozenset(
    {
        "v",
        "e",
        "ewe",
        "vdc",
        "vbias",
        "vd",
        "vds",
        "vg",
        "vf",
        "u",
        "drainv",
        "anodev",
        "sourcev",
        "tensao",
        "potential",
        "potencial",
        "voltage",
        "volt",
        "bias",
    }
)
_CURRENT_EXACT_TOKENS = frozenset(
    {
        "i",
        "im",
        "id",
        "ids",
        "idc",
        "imeas",
        "if",
        "draini",
        "anodei",
        "sourcei",
        "curr",
        "corr",
        "current",
        "corrente",
        "j",
        "jd",
        "jdc",
        "jmeas",
        "currentdensity",
        "densidadecorrente",
        "densidadedecorrente",
    }
)
_TIME_EXACT_TOKENS = frozenset({"t", "time", "tempo", "sec", "timestamp"})


@dataclass
class ParseOptions:
    """Optional manual overrides for tabular parsing."""

    sep: str = "auto"
    decimal: str = "auto"
    encoding: str = "auto"
    skip_extra: int = 0
    col_v: str | None = None
    col_i: str | None = None
    col_t: str | None = None
    voltage_scale_override: float | None = None
    current_scale_override: float | None = None
    convert_header_units: bool = True
    sheet_name: str | int | None = None


@dataclass
class ParsedTable:
    """Intermediate tabular extraction result."""

    df: pd.DataFrame
    df_raw: pd.DataFrame
    numeric_columns: list[str]
    encoding_used: str
    sep_used: str
    decimal_used: str
    header_row_index: int
    has_header: bool
    parser_origin: str
    extra_meta: dict[str, str]
    warnings: list[str]


def _strip_accents(text: str) -> str:
    norm = unicodedata.normalize("NFKD", str(text))
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


def _base_column_token(name: str) -> str:
    without_unit = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", str(name))
    without_unit = without_unit.split("/", 1)[0]
    lowered = _strip_accents(without_unit).casefold()
    return re.sub(r"[^a-z0-9]+", "", lowered)


def _norm_alias_token(text: str) -> str:
    return re.sub(r"[\s_\-\(\)\[\]]+", "", _strip_accents(str(text)).strip().casefold())


def _split_stem_and_ext(filename: str) -> tuple[str, str]:
    clean = str(filename or "").replace("\\", "/").split("/")[-1].strip()
    if not clean:
        return "Amostra", ""
    base, dot, ext_cand = clean.rpartition(".")
    if dot and base and 1 <= len(ext_cand) <= 5 and ext_cand.isalnum() and not ext_cand.isdigit():
        return base, ext_cand.casefold()
    return clean, ""


def _is_bool_like(val: Any) -> bool:
    if isinstance(val, bool):
        return True
    cls = type(val)
    return cls.__module__ == "numpy" and cls.__name__ == "bool_"


def _is_numpy_float(val: Any) -> bool:
    cls = type(val)
    return cls.__module__ == "numpy" and "float" in cls.__name__.lower()


def _is_numpy_number(val: Any) -> bool:
    cls = type(val)
    if cls.__module__ != "numpy":
        return False
    name = cls.__name__.lower()
    return any(tok in name for tok in ("int", "float", "uint"))


def _normalize_signed_zeros(arr: np.ndarray) -> np.ndarray:
    import numpy as np  # noqa: PLC0415

    out = np.asarray(arr, dtype=float).copy()
    out[out == 0.0] = 0.0
    return out


def _clean_token(val: Any) -> str:
    s = str(val).strip().strip('"').strip("'")
    return s.replace("\ufeff", "").replace("\xa0", "").replace("\u200b", "").replace("−", "-").strip()


def _is_overflow_token(val: Any) -> bool:
    if val is None or _is_bool_like(val):
        return False
    return _clean_token(val).lower() in _OVERFLOW_TOKENS


def _is_explicit_non_finite(val: Any) -> bool:
    if val is None or _is_bool_like(val):
        return False
    if isinstance(val, float) or _is_numpy_float(val):
        return math.isinf(float(val))
    return _clean_token(val).lower() in _NON_FINITE_TOKENS


def decode_bytes_safe(content: bytes, forced_encoding: str = "auto") -> tuple[str, str]:
    """Decode text bytes safely across UTF-16, UTF-8-BOM, UTF-8, CP1252, and Latin-1."""
    if not content:
        return "", "utf-8"
    if any(content.startswith(prefix) for prefix in _BINARY_MAGIC_PREFIXES):
        raise ValueError("Arquivo binário não suportado como tabela de texto I×V.")

    if forced_encoding and forced_encoding != "auto":
        try:
            text = content.decode(forced_encoding, errors="replace")
        except LookupError as exc:
            raise ValueError(f"Codificação '{forced_encoding}' desconhecida.") from exc
        return text.replace("\r\n", "\n").replace("\r", "\n"), forced_encoding

    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = content.decode("utf-16", errors="replace")
        return text.replace("\r\n", "\n").replace("\r", "\n"), "utf-16"

    if content.startswith(b"\xef\xbb\xbf"):
        text = content.decode("utf-8-sig", errors="replace")
        return text.replace("\r\n", "\n").replace("\r", "\n"), "utf-8-sig"

    sample = content[: min(2048, len(content))]
    null_ratio = sample.count(b"\x00") / max(1, len(sample))
    if null_ratio > 0.20:
        cand = "utf-16-le" if sample[1::2].count(b"\x00") >= sample[0::2].count(b"\x00") else "utf-16-be"
        try:
            text = content.decode(cand)
            return text.replace("\r\n", "\n").replace("\r", "\n"), cand
        except UnicodeDecodeError as exc:
            logger.debug("UTF-16 heuristic failed (%s), falling back to UTF-8/CP1252", exc)

    for enc in ("utf-8", "cp1252"):
        try:
            text = content.decode(enc)
            return text.replace("\r\n", "\n").replace("\r", "\n"), enc
        except UnicodeDecodeError as exc:
            logger.debug("Decode with %s failed: %s", enc, exc)

    text = content.decode("latin-1", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n"), "latin-1"


def _finite_float_or_nan(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        return math.nan
    return value if math.isfinite(value) else math.nan


def parse_float_token(val: Any, decimal: str = "auto") -> float:
    """Parse a scientific numeric token supporting `.`/`,` decimals and Fortran `D` exponents."""
    if val is None or _is_bool_like(val):
        return math.nan
    if isinstance(val, (int, float)) or _is_numpy_number(val):
        fval = float(val)
        return fval if math.isfinite(fval) else math.nan

    s = _clean_token(val)
    if not s or s.lower() in _NULL_TOKENS:
        return math.nan

    if ("d" in s or "D" in s) and re.search(r"\d[dD][+-]?\d+$", s):
        s = re.sub(r"([0-9])[dD]([+-]?\d+)$", r"\1e\2", s)

    if decimal == ".":
        if "," not in s:
            return _finite_float_or_nan(s)
        if _RE_THOUSAND_US.match(s):
            return _finite_float_or_nan(s.replace(",", ""))
        if "." not in s and _RE_NUM_COMMA.match(s):
            return _finite_float_or_nan(s.replace(",", "."))
        return math.nan

    if decimal == ",":
        if _RE_THOUSAND_BR.match(s):
            return _finite_float_or_nan(s.replace(".", "").replace(",", "."))
        if "." not in s:
            return _finite_float_or_nan(s.replace(",", "."))
        if "," not in s and _RE_NUM_DOT.match(s):
            return _finite_float_or_nan(s)
        return math.nan

    has_comma = "," in s
    has_dot = "." in s
    if not has_comma:
        return _finite_float_or_nan(s)
    if not has_dot:
        if s.count(",") > 1 and re.match(r"^[+-]?\d{1,3}(?:,\d{3})+$", s):
            return _finite_float_or_nan(s.replace(",", ""))
        return _finite_float_or_nan(s.replace(",", "."))

    mantissa = re.split(r"[eE]", s)[0]
    if mantissa.rfind(",") > mantissa.rfind("."):
        if _RE_THOUSAND_BR.match(s):
            return _finite_float_or_nan(s.replace(".", "").replace(",", "."))
    elif _RE_THOUSAND_US.match(s):
        return _finite_float_or_nan(s.replace(",", ""))
    return math.nan


def _convert_series_float(series: pd.Series, decimal: str = "auto") -> pd.Series:
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    if pd.api.types.is_bool_dtype(series):
        return pd.Series(np.nan, index=series.index, name=series.name, dtype=float)
    if pd.api.types.is_numeric_dtype(series):
        out = pd.to_numeric(series, errors="coerce").astype(float)
        return out.where(np.isfinite(out), np.nan)
    values = [parse_float_token(v, decimal=decimal) for v in series]
    return pd.Series(values, index=series.index, name=series.name, dtype=float)


def _normalize_numeric_columns(df_raw: pd.DataFrame, decimal: str) -> tuple[pd.DataFrame, list[str]]:
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    df_out = pd.DataFrame(index=df_raw.index)
    numeric_cols: list[str] = []
    for col in df_raw.columns:
        name = str(col)
        raw_col = df_raw[col]
        if pd.api.types.is_bool_dtype(raw_col):
            df_out[name] = raw_col.copy()
            continue
        if pd.api.types.is_numeric_dtype(raw_col):
            s_num = pd.to_numeric(raw_col, errors="coerce").astype(float)
            df_out[name] = s_num
            if int(np.isfinite(s_num.to_numpy(dtype=float)).sum()) >= 1:
                numeric_cols.append(name)
            continue

        non_empty = int((raw_col.notna() & (raw_col.astype(str).str.strip() != "")).sum())
        if non_empty == 0:
            df_out[name] = raw_col
            continue

        s_num = _convert_series_float(raw_col, decimal=decimal)
        valid_count = int(np.isfinite(s_num.to_numpy(dtype=float)).sum())
        if valid_count >= min(2, non_empty) and (valid_count / max(1, non_empty)) >= 0.5:
            df_out[name] = s_num
            numeric_cols.append(name)
        else:
            df_out[name] = raw_col.map(lambda v: "" if pd.isna(v) else str(v).strip())
    return df_out, numeric_cols


def _split_line(line: str, sep: str) -> list[str]:
    if sep == r"\s+":
        return [t.strip() for t in re.split(r"\s+", line.strip()) if t.strip()]
    try:
        reader = csv.reader([line], delimiter=sep, quotechar='"', skipinitialspace=True)
        return [t.strip() for t in next(reader)]
    except csv.Error:
        return [t.strip() for t in line.split(sep)]


def _merge_header_unit_tokens(header_tokens: list[str], data_cols: int) -> list[str] | None:
    if len(header_tokens) <= data_cols or data_cols <= 0:
        return None
    merged: list[str] = []
    for tok in header_tokens:
        clean = tok.strip()
        is_unit = bool(re.match(r"^[\(\[][^\]\)]{1,14}[\)\]]$", clean))
        if is_unit and merged:
            merged[-1] = f"{merged[-1]} {clean}".strip()
        else:
            merged.append(clean)
    return merged if len(merged) == data_cols else None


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
        if _RE_NUM_DOT.match(t) or _RE_THOUSAND_US.match(t):
            return True, ("." in t)
        return False, False
    if _RE_NUM_COMMA.match(t) or _RE_THOUSAND_BR.match(t):
        return True, ("," in t)
    return False, False


def _evaluate_numeric_line(line: str, sep: str, decimal: str) -> tuple[bool, int, int, int]:
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", "!", "//")):
        return False, 0, 0, 0
    tokens = _split_line(stripped, sep)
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
    tokens = _split_line(stripped, sep)
    useful = tokens[:-1] if (len(tokens) > 3 and tokens[-1] == "") else tokens
    if len(useful) < 2 or _is_neutral_token(_clean_token(useful[0])):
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


def _dedupe_headers(raw_headers: list[str]) -> list[str]:
    out: list[str] = []
    seen: dict[str, int] = {}
    for idx, raw in enumerate(raw_headers):
        name = str(raw).strip().strip('"').strip("'")
        if not name or name.lower().startswith("unnamed"):
            name = f"Col_{idx + 1}"
        count = seen.get(name, 0) + 1
        seen[name] = count
        out.append(name if count == 1 else f"{name}_{count}")
    return out


def _find_first_numeric_row(lines: list[str], start_idx: int, sep: str, dec: str) -> int | None:
    limit = min(len(lines), start_idx + 250)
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
    lines: list[str], first_num_idx: int, search_start: int, sep: str, dec: str, col_modal: int
) -> tuple[int, bool]:
    for h in range(first_num_idx - 1, max(-1, search_start - 1), -1):
        if not lines[h].strip():
            continue
        ok_h, _, _, _ = _evaluate_numeric_line(lines[h], sep, dec)
        if ok_h:
            break
        if _is_partial_empty_data_line(lines[h], sep, dec):
            continue
        for sep_h in (sep, ",", ";", "\t", r"\s+"):
            toks_h = _split_line(lines[h], sep_h)
            if toks_h and toks_h[-1] == "":
                toks_h = toks_h[:-1]
            toks_adj = _merge_header_unit_tokens(toks_h, col_modal) or toks_h
            if len(toks_adj) >= 2 and (sep_h == sep or abs(len(toks_adj) - col_modal) <= 2):
                return h, True
        break
    return first_num_idx, False


def detect_dialect_and_block(
    lines: list[str], sep_override: str = "auto", dec_override: str = "auto"
) -> tuple[str, str, int, bool, int | None]:
    """Detect delimiter, decimal mark, header row, and end of numeric block."""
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
    seps = [sep_override] if sep_override != "auto" else ["\t", ";", ",", r"\s+"]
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
                + (1.5 if sep_c in ("\t", ";", ",") else 0.0)
                + (0.2 if dec_evid_total == 0 and dec_c == "." else 0.0)
            )
            header_idx, has_header = _find_header_above(
                lines, first_num, start_search, sep_c, dec_c, col_modal
            )
            if score > best_score:
                best_score = score
                best_cfg = (sep_c, dec_c, header_idx, has_header, end_idx)

    return best_cfg


def map_iv_columns(columns: list[str]) -> dict[str, str | None]:
    """Map real table column names to ``time``, ``voltage``, and ``current`` safely."""
    used: set[str] = set()
    mapping: dict[str, str | None] = {"time": None, "voltage": None, "current": None}
    alias_groups = (
        ("time", _TIME_LONG_ALIASES),
        ("voltage", _VOLTAGE_LONG_ALIASES),
        ("current", _CURRENT_LONG_ALIASES),
    )

    for role, aliases in alias_groups:
        norm_aliases = [_norm_alias_token(a) for a in aliases]
        low_aliases = [a.casefold() for a in aliases]
        found: str | None = None
        for col in columns:
            if col in used:
                continue
            c_low = col.strip().casefold()
            c_norm = _norm_alias_token(col)
            if c_low in low_aliases or c_norm in norm_aliases:
                found = col
                break
        if found is None:
            for col in columns:
                if col in used:
                    continue
                c_low = col.strip().casefold()
                c_norm = _norm_alias_token(col)
                if any(a in c_low for a in low_aliases) or any(a and a in c_norm for a in norm_aliases):
                    found = col
                    break
        if found is not None:
            used.add(found)
            mapping[role] = found

    exact_groups = (
        ("voltage", _VOLTAGE_EXACT_TOKENS),
        ("current", _CURRENT_EXACT_TOKENS),
        ("time", _TIME_EXACT_TOKENS),
    )
    for role, tokens in exact_groups:
        if mapping[role] is not None:
            continue
        for col in columns:
            if col not in used and _base_column_token(col) in tokens:
                mapping[role] = col
                used.add(col)
                break

    if mapping["voltage"] is None:
        for col in columns:
            if col not in used and _base_column_token(col) == "source":
                mapping["voltage"] = col
                used.add(col)
                break
    if mapping["current"] is None:
        for col in columns:
            if col not in used and _base_column_token(col) == "measure":
                mapping["current"] = col
                used.add(col)
                break

    return mapping


def detect_current_density_header(column_name: str) -> tuple[bool, str | None]:
    """Detect whether a column header represents current density ``J``."""
    txt = str(column_name or "").strip()
    rules = (
        (r"(?:[µuμ]a\s*/\s*cm(?:\^?2|²)|[µuμ]a\s*cm\s*-2)", "µA/cm²"),
        (r"(?:ma\s*/\s*cm(?:\^?2|²)|ma\s*cm\s*-2)", "mA/cm²"),
        (r"(?:(?<![a-zA-Z])a\s*/\s*cm(?:\^?2|²)|(?<![a-zA-Z])a\s*cm\s*-2)", "A/cm²"),
        (r"(?:(?<![a-zA-Z])a\s*/\s*m(?:\^?2|²)|(?<![a-zA-Z])a\s*m\s*-2)", "A/m²"),
    )
    for pattern, label in rules:
        if re.search(pattern, txt, flags=re.IGNORECASE):
            return True, label
    tok = _base_column_token(txt)
    if tok in {"j", "jd", "jdc", "jmeas", "currentdensity", "densidadecorrente", "densidadedecorrente"}:
        return True, None
    return False, None


def detect_header_unit_factor(column_name: str, quantity: str) -> tuple[float, str]:
    """Detect unit scale factor to SI from explicit header annotations."""
    if quantity == "current":
        is_j, j_unit = detect_current_density_header(column_name)
        if is_j and j_unit is not None:
            return 1.0, j_unit

    candidates = [
        next((g for g in m.groups() if g), "").strip()
        for m in _RE_UNIT_SECTION.finditer(str(column_name or ""))
    ]
    candidates = [c for c in candidates if c]

    if quantity == "voltage":
        rules = (
            (r"(?<![a-zA-Z])[µuμ]v(?![a-zA-Z])", 1e-6, "µV"),
            (r"(?<![a-zA-Z])mv(?![a-zA-Z])", 1e-3, "mV"),
            (r"(?<![a-zA-Z])v(?![a-zA-Z])", 1.0, "V"),
        )
        default = (1.0, "V")
    elif quantity == "current":
        rules = (
            (r"(?<![a-zA-Z])pa(?![a-zA-Z])", 1e-12, "pA"),
            (r"(?<![a-zA-Z])na(?![a-zA-Z])", 1e-9, "nA"),
            (r"(?<![a-zA-Z])[µuμ]a(?![a-zA-Z])", 1e-6, "µA"),
            (r"(?<![a-zA-Z])ma(?![a-zA-Z])", 1e-3, "mA"),
            (r"(?<![a-zA-Z])a(?![a-zA-Z])", 1.0, "A"),
        )
        default = (1.0, "A")
    else:
        return 1.0, ""

    for chunk in candidates:
        for pattern, factor, label in rules:
            if re.search(pattern, chunk, flags=re.IGNORECASE):
                return factor, label
    return default


def classify_sweep(v: np.ndarray, *, tol_dv: float = 1e-12) -> dict[str, Any]:
    """Classify each sample as forward (+1, ΔV > 0) or reverse (-1, ΔV < 0)."""
    import numpy as np  # noqa: PLC0415

    v_arr = np.asarray(v, dtype=float)
    if v_arr.ndim != 1 or len(v_arr) < 2:
        raise ValueError("São necessários ao menos 2 pontos de tensão para classificar a varredura.")

    dv = np.diff(v_arr, prepend=v_arr[0])
    if len(dv) > 1 and abs(dv[0]) <= tol_dv:
        dv[0] = dv[1]

    dirs = np.where(dv > tol_dv, 1, np.where(dv < -tol_dv, -1, 0))
    first_non_zero = next((int(d) for d in dirs if d != 0), 1)
    last_sign = first_non_zero
    for idx in range(len(dirs)):
        if dirs[idx] == 0:
            dirs[idx] = last_sign
        else:
            last_sign = int(dirs[idx])

    inversions = np.where(dirs[1:] != dirs[:-1])[0] + 1
    has_fwd = bool(np.any(dirs > 0))
    has_rev = bool(np.any(dirs < 0))
    return {
        "sweep_sign": dirs.astype(int),
        "has_forward": has_fwd,
        "has_reverse": has_rev,
        "has_hysteresis": bool(has_fwd and has_rev),
        "inversion_indices": [int(i) for i in inversions],
        "n_inversions": int(len(inversions)),
    }


def detect_saturation(
    v: np.ndarray,
    i: np.ndarray,
    *,
    min_plateau_points: int = 3,
    tol_rel_current: float = 1e-4,
    tol_dv: float = 1e-9,
) -> dict[str, Any]:
    """Detect current compliance/saturation plateaus (SMU-agnostic)."""
    import numpy as np  # noqa: PLC0415

    v_arr = np.asarray(v, dtype=float)
    i_arr = np.asarray(i, dtype=float)
    finite = np.isfinite(v_arr) & np.isfinite(i_arr)
    sat_mask = np.zeros(len(i_arr), dtype=bool)
    if int(np.sum(finite)) < int(min_plateau_points):
        return {
            "saturation_detected": False,
            "n_saturated_points": 0,
            "saturation_current_a": None,
            "saturation_indices": [],
        }

    abs_i = np.abs(i_arr)
    i_max_abs = float(np.nanmax(abs_i[finite]))
    if not math.isfinite(i_max_abs) or i_max_abs <= 1e-12:
        return {
            "saturation_detected": False,
            "n_saturated_points": 0,
            "saturation_current_a": None,
            "saturation_indices": [],
        }

    top_floor = 0.999 * i_max_abs
    tol_abs = max(1e-15, float(tol_rel_current) * i_max_abs)
    n = len(i_arr)
    idx = 0
    while idx < n:
        if not (finite[idx] and abs_i[idx] >= top_floor):
            idx += 1
            continue
        end = idx
        dv_accum = 0.0
        while end + 1 < n and finite[end + 1] and abs_i[end + 1] >= top_floor:
            if abs(i_arr[end + 1] - i_arr[idx]) <= tol_abs:
                dv_accum = max(dv_accum, abs(float(v_arr[end + 1] - v_arr[idx])))
                end += 1
            else:
                break
        if (end - idx + 1) >= int(min_plateau_points) and dv_accum > float(tol_dv):
            sat_mask[idx : end + 1] = True
        idx = end + 1

    sat_indices = [int(k) for k in np.flatnonzero(sat_mask)]
    return {
        "saturation_detected": bool(sat_indices),
        "n_saturated_points": len(sat_indices),
        "saturation_current_a": i_max_abs if sat_indices else None,
        "saturation_indices": sat_indices,
    }


def _try_parse_labworks(content: bytes, options: ParseOptions) -> ParsedTable | None:
    text, enc = decode_bytes_safe(content, options.encoding)
    lines = text.splitlines()
    if 0 < options.skip_extra < len(lines):
        lines = lines[options.skip_extra :]
    if len(lines) < 4:
        return None

    top = [ln.strip().lower() for ln in lines[:80]]
    has_sig = any("labworks log data file" in s for s in top)
    idx_header = next((i for i, s in enumerate(top) if s == "[header]"), None)
    idx_data = next((i for i, ln in enumerate(lines) if ln.strip().lower() in ("[data]", "[dados]")), None)
    if idx_data is None or (not has_sig and idx_header is None):
        return None

    meta_hdr: dict[str, str] = {}
    start_hdr = (idx_header + 1) if idx_header is not None else 0
    for ln in lines[start_hdr:idx_data]:
        s = ln.strip()
        for sep_kv in ("=", ":", ","):
            if sep_kv in s:
                k, v = s.split(sep_kv, 1)
                if k.strip():
                    meta_hdr[k.strip().lower()] = v.strip()
                break

    idx_cols = next((i for i in range(idx_data + 1, len(lines)) if lines[i].strip()), None)
    if idx_cols is None:
        return None
    hdr_line = lines[idx_cols]
    if options.sep != "auto":
        sep = options.sep
    elif hdr_line.count("\t") >= 2:
        sep = "\t"
    elif hdr_line.count(";") > hdr_line.count(",") and hdr_line.count(";") >= 1:
        sep = ";"
    else:
        sep = ","

    raw_cols = _split_line(hdr_line, sep)
    if raw_cols and raw_cols[-1] == "":
        raw_cols = raw_cols[:-1]
    if len(raw_cols) < 2:
        return None
    cols = _dedupe_headers(raw_cols)
    n_cols = len(cols)

    candidates: list[list[str]] = []
    skipped = 0
    for ln in lines[idx_cols + 1 :]:
        s = ln.strip()
        if not s:
            continue
        if s.startswith("[") and s.endswith("]"):
            break
        toks = _split_line(s, sep)
        if len(toks) > n_cols and toks[-1] == "":
            toks = toks[:-1]
        if len(toks) < n_cols or any(t.strip() == "" for t in toks[:n_cols]):
            skipped += 1
            continue
        candidates.append(toks[:n_cols])
    if len(candidates) < 2:
        return None

    sample_txt = " ".join(" ".join(r) for r in candidates[:20])
    dec = (
        options.decimal
        if options.decimal != "auto"
        else ("," if (sep != "," and "," in sample_txt and "." not in sample_txt) else ".")
    )
    valid_rows = [
        toks for toks in candidates if sum(1 for t in toks if math.isfinite(parse_float_token(t, dec))) >= 2
    ]
    skipped += len(candidates) - len(valid_rows)
    if len(valid_rows) < 2:
        return None

    import pandas as pd  # noqa: PLC0415

    df_raw = pd.DataFrame(valid_rows, columns=cols)
    df_num, numeric_cols = _normalize_numeric_columns(df_raw, dec)
    df_num = df_num.dropna(how="all").reset_index(drop=True)
    if len(df_num) < 2 or len(numeric_cols) < 2:
        return None

    warnings = (
        [f"{skipped} linha(s) incompleta(s) ignorada(s) no bloco [Data] LabWorks."]
        if skipped > 0
        else []
    )
    return ParsedTable(
        df=df_num,
        df_raw=df_raw,
        numeric_columns=numeric_cols,
        encoding_used=enc,
        sep_used=sep,
        decimal_used=dec,
        header_row_index=idx_cols + 1,
        has_header=True,
        parser_origin="labworks",
        extra_meta=meta_hdr,
        warnings=warnings,
    )


def _extract_xls_sheet_table(sheet: Any) -> tuple[pd.DataFrame, int] | None:
    """Locate the tabular header and numeric body inside an ``xlrd`` sheet."""
    if sheet.nrows < 2 or sheet.ncols < 2:
        return None

    rows = [sheet.row_values(r) for r in range(sheet.nrows)]
    first_data: int | None = None
    for r_idx, row in enumerate(rows):
        finite_nums = sum(
            1
            for cell in row
            if not isinstance(cell, bool) and math.isfinite(parse_float_token(cell, "."))
        )
        if finite_nums >= 2:
            first_data = r_idx
            break
    if first_data is None:
        return None

    hdr_idx = first_data - 1 if first_data > 0 else None
    if hdr_idx is not None:
        raw_hdr = [str(c).strip() for c in rows[hdr_idx]]
        non_empty_hdr = sum(1 for c in raw_hdr if c)
        if non_empty_hdr >= 2:
            cols = _dedupe_headers(raw_hdr)
            data_rows = rows[first_data:]
        else:
            cols = [f"Col_{c + 1}" for c in range(sheet.ncols)]
            data_rows = rows[first_data:]
    else:
        cols = [f"Col_{c + 1}" for c in range(sheet.ncols)]
        data_rows = rows[first_data:]

    import pandas as pd  # noqa: PLC0415

    trimmed_rows = [
        (r[: len(cols)] + [""] * max(0, len(cols) - len(r))) for r in data_rows
    ]
    df_raw = pd.DataFrame(trimmed_rows, columns=cols)
    keep = [c for c in df_raw.columns if (df_raw[c].astype(str).str.strip() != "").any()]
    if len(keep) < 2:
        return None
    return df_raw[keep], (hdr_idx if hdr_idx is not None else first_data)


def _parse_xls_keithley(content: bytes, filename: str, options: ParseOptions) -> ParsedTable:
    """Parse binary ``.xls`` files (including Keithley 4200 exports) via ``xlrd`` silently."""
    import xlrd  # noqa: PLC0415

    # Redirect xlrd's logfile to StringIO so warnings never pollute JSON-RPC stdout.
    try:
        workbook = xlrd.open_workbook(file_contents=content, logfile=io.StringIO())
    except (xlrd.XLRDError, ValueError, OSError) as exc:
        raise ValueError(f"Falha ao ler arquivo .xls '{filename}': {exc}") from exc

    sheet_names = list(workbook.sheet_names())
    if not sheet_names:
        raise ValueError(f"O arquivo .xls '{filename}' não contém planilhas.")

    candidates: list[str] = []
    if options.sheet_name is not None:
        if isinstance(options.sheet_name, int):
            if 0 <= options.sheet_name < len(sheet_names):
                candidates = [sheet_names[options.sheet_name]]
            else:
                raise ValueError(f"Índice de aba inválido ({options.sheet_name}) em '{filename}'.")
        elif options.sheet_name in sheet_names:
            candidates = [str(options.sheet_name)]
        else:
            raise ValueError(f"Aba '{options.sheet_name}' não encontrada em '{filename}'.")
    else:
        data_first = [s for s in sheet_names if s.strip().lower() == "data"]
        others = [s for s in sheet_names if s not in data_first]
        preferred = [s for s in others if s.strip().lower() not in {"settings", "summary", "info"}]
        fallback = [s for s in others if s not in preferred]
        candidates = data_first + preferred + fallback

    for name in candidates:
        sheet = workbook.sheet_by_name(name)
        extracted = _extract_xls_sheet_table(sheet)
        if extracted is None:
            continue
        df_raw, hdr_row = extracted
        df_num, numeric_cols = _normalize_numeric_columns(df_raw, ".")
        df_num = df_num.dropna(how="all").reset_index(drop=True)
        if len(df_num) >= 2 and len(numeric_cols) >= 2:
            return ParsedTable(
                df=df_num,
                df_raw=df_raw,
                numeric_columns=numeric_cols,
                encoding_used="biff-xls",
                sep_used="xls",
                decimal_used=".",
                header_row_index=hdr_row,
                has_header=True,
                parser_origin="keithley_xls",
                extra_meta={"sheet_name": name},
                warnings=[],
            )

    raise ValueError(f"Nenhuma aba tabular numérica I×V encontrada em '{filename}'.")


def _try_mixed_table(content: bytes, options: ParseOptions) -> ParsedTable | None:
    import pandas as pd  # noqa: PLC0415

    text, enc = decode_bytes_safe(content, options.encoding)
    lines = text.splitlines()
    if 0 < options.skip_extra < len(lines):
        lines = lines[options.skip_extra :]
    useful = [
        (idx, ln)
        for idx, ln in enumerate(lines)
        if ln.strip() and not ln.strip().startswith(("#", "!", "//"))
    ]
    if len(useful) < 2:
        return None

    seps = [options.sep] if options.sep != "auto" else ["\t", ";", ",", r"\s+"]
    decs = [options.decimal] if options.decimal != "auto" else [".", ","]
    best: tuple[int, int, str, str, int, list[str], list[list[str]], bool] | None = None

    for sep in seps:
        tokenized: list[tuple[int, list[str]]] = []
        for idx, ln in useful:
            toks = _split_line(ln, sep)
            if toks and toks[-1] == "":
                toks = toks[:-1]
            tokenized.append((idx, toks))
        counts = [len(t) for _, t in tokenized if len(t) >= 2]
        if not counts:
            continue
        target_cols = max(set(counts), key=counts.count)
        block = [(idx, t) for idx, t in tokenized if len(t) == target_cols]
        if len(block) < 2:
            continue

        hdr_toks = [t.strip().strip('"').strip("'") for t in block[0][1]]
        numeric_hdr = sum(1 for tok in hdr_toks if math.isfinite(parse_float_token(tok, decs[0])))
        has_hdr = numeric_hdr < max(1, target_cols // 2)
        cols = _dedupe_headers(hdr_toks) if has_hdr else [f"Col_{i + 1}" for i in range(target_cols)]
        rows = [t for _, t in (block[1:] if has_hdr else block)]
        df_cand = pd.DataFrame(rows, columns=cols, dtype=str)
        for dec in decs:
            _, num_cols = _normalize_numeric_columns(df_cand, dec)
            if len(num_cols) < 2:
                continue
            score = (len(num_cols), len(df_cand))
            if best is None or score > (best[0], best[1]):
                best = (score[0], score[1], sep, dec, block[0][0], cols, rows, has_hdr)

    if best is None:
        return None
    _, _, sep_ok, dec_ok, start_idx, cols_ok, rows_ok, has_hdr_ok = best
    df_raw = pd.DataFrame(rows_ok, columns=cols_ok, dtype=str)
    df_num, numeric_cols = _normalize_numeric_columns(df_raw, dec_ok)
    df_num = df_num.dropna(how="all").reset_index(drop=True)
    return ParsedTable(
        df=df_num,
        df_raw=df_raw,
        numeric_columns=numeric_cols,
        encoding_used=enc,
        sep_used=sep_ok,
        decimal_used=dec_ok,
        header_row_index=start_idx + options.skip_extra,
        has_header=has_hdr_ok,
        parser_origin="mixed_fallback",
        extra_meta={},
        warnings=[],
    )


def _parse_text_table(content: bytes, options: ParseOptions) -> ParsedTable | None:
    import pandas as pd  # noqa: PLC0415

    text, enc = decode_bytes_safe(content, options.encoding)
    lines = text.splitlines()
    proc_lines = lines[options.skip_extra :] if options.skip_extra > 0 else lines
    if not proc_lines:
        return None

    sep, dec, start_idx, has_header, end_idx = detect_dialect_and_block(
        proc_lines, sep_override=options.sep, dec_override=options.decimal
    )
    region = proc_lines[start_idx:end_idx] if end_idx is not None else proc_lines[start_idx:]
    non_empty = [ln for ln in region if ln.strip()]
    if not non_empty:
        return None

    hdr_names: list[str] | None = None
    if has_header and len(non_empty) >= 2:
        data_toks = _split_line(non_empty[1], sep)
        if data_toks and data_toks[-1] == "":
            data_toks = data_toks[:-1]
        hdr_toks = _split_line(non_empty[0], sep)
        if hdr_toks and hdr_toks[-1] == "":
            hdr_toks = hdr_toks[:-1]
        merged = _merge_header_unit_tokens(hdr_toks, len(data_toks))
        if merged is not None:
            hdr_names = merged
        elif len(hdr_toks) < 2 or abs(len(hdr_toks) - len(data_toks)) >= 2:
            for sh in (",", ";", "\t", r"\s+"):
                if sh == sep:
                    continue
                alt = _split_line(non_empty[0], sh)
                if alt and alt[-1] == "":
                    alt = alt[:-1]
                alt_adj = _merge_header_unit_tokens(alt, len(data_toks)) or alt
                if len(alt_adj) >= 2 and abs(len(alt_adj) - len(data_toks)) <= 2:
                    hdr_names = alt_adj
                    break

    try:
        if hdr_names is not None:
            df_raw = pd.read_csv(
                io.StringIO("\n".join(non_empty[1:])),
                sep=sep,
                header=None,
                dtype=str,
                engine="python",
                on_bad_lines="skip",
                keep_default_na=False,
            )
            cols = [
                hdr_names[i].strip() if i < len(hdr_names) and hdr_names[i].strip() else f"Col_{i + 1}"
                for i in range(df_raw.shape[1])
            ]
            df_raw.columns = _dedupe_headers(cols)
        else:
            df_raw = pd.read_csv(
                io.StringIO("\n".join(non_empty)),
                sep=sep,
                header=0 if has_header else None,
                index_col=False,
                dtype=str,
                engine="python",
                on_bad_lines="skip",
                keep_default_na=False,
            )
            cols = [str(c) if has_header else f"Col_{i + 1}" for i, c in enumerate(df_raw.columns)]
            df_raw.columns = _dedupe_headers(cols)
    except (pd.errors.EmptyDataError, pd.errors.ParserError) as exc:
        logger.debug("read_csv failed for detected dialect (%s, %s): %s", sep, dec, exc)
        return None

    keep_cols = [c for c in df_raw.columns if (df_raw[c].astype(str).str.strip() != "").any()]
    df_raw = df_raw[keep_cols]
    df_num, numeric_cols = _normalize_numeric_columns(df_raw, dec)
    df_num = df_num.dropna(how="all").reset_index(drop=True)
    if len(df_num) < 2 or len(numeric_cols) < 2:
        return None

    return ParsedTable(
        df=df_num,
        df_raw=df_raw,
        numeric_columns=numeric_cols,
        encoding_used=enc,
        sep_used=sep,
        decimal_used=dec,
        header_row_index=start_idx + options.skip_extra,
        has_header=has_header,
        parser_origin="universal",
        extra_meta={},
        warnings=[],
    )


def _select_columns(table: ParsedTable, options: ParseOptions) -> tuple[str, str, str | None]:
    cols_num = table.numeric_columns
    mapping = map_iv_columns(cols_num)

    if table.parser_origin == "labworks" and table.extra_meta:
        src_fn = table.extra_meta.get("source function", "").lower()
        meas_fn = table.extra_meta.get("measure function", "").lower()
        if "current" in src_fn and "volt" in meas_fn:
            col_src = next((c for c in cols_num if _base_column_token(c) == "source"), None)
            col_meas = next((c for c in cols_num if _base_column_token(c) == "measure"), None)
            if col_src and col_meas:
                mapping["voltage"] = col_meas
                mapping["current"] = col_src

    col_v = options.col_v if (options.col_v and options.col_v in table.df.columns) else mapping["voltage"]
    col_i = options.col_i if (options.col_i and options.col_i in table.df.columns) else mapping["current"]
    col_t = options.col_t if (options.col_t and options.col_t in table.df.columns) else mapping["time"]

    if col_v is None or col_i is None:
        if len(cols_num) >= 3:
            col_t = col_t or cols_num[0]
            col_v = col_v or cols_num[1]
            col_i = col_i or cols_num[2]
        elif len(cols_num) == 2:
            col_v = col_v or cols_num[0]
            col_i = col_i or cols_num[1]

    if col_v is None or col_i is None or col_v == col_i:
        available = ", ".join(map(str, table.df.columns))
        raise ValueError(
            f"Não foi possível identificar colunas distintas de Tensão e Corrente. Disponíveis: {available}."
        )
    return str(col_v), str(col_i), (str(col_t) if col_t else None)


def prepare_parse_dependencies() -> None:
    """Load native parsing dependencies before dispatching parsing to a worker."""
    importlib.import_module("numpy")
    importlib.import_module("pandas")


def parse_iv_bytes(
    content: bytes,
    filename: str = "dados.csv",
    options: ParseOptions | None = None,
) -> dict[str, Any]:
    """Parse raw bytes of an I×V file into a ``schemas/dataset.schema.json`` dataset dict."""
    if not content or (not content.strip() and not filename.lower().endswith(".xls")):
        raise ValueError(f"O arquivo '{filename}' está vazio.")

    opts = options or ParseOptions()
    stem, ext = _split_stem_and_ext(filename)

    if ext == "xls":
        table = _parse_xls_keithley(content, filename, opts)
    else:
        table = _try_parse_labworks(content, opts)
        if table is None:
            table = _parse_text_table(content, opts)
        if table is None:
            table = _try_mixed_table(content, opts)
        if table is None:
            raise ValueError(
                f"Não foi possível reconhecer uma tabela numérica I×V em '{filename}'."
            )

    col_v, col_i, col_t = _select_columns(table, opts)
    if opts.voltage_scale_override is not None:
        factor_v, unit_v_src = float(opts.voltage_scale_override), "custom"
    elif opts.convert_header_units:
        factor_v, unit_v_src = detect_header_unit_factor(col_v, "voltage")
    else:
        factor_v, unit_v_src = 1.0, "V"

    if opts.current_scale_override is not None:
        factor_i, unit_i_src = float(opts.current_scale_override), "custom"
        is_j_input, j_unit = False, None
    elif opts.convert_header_units:
        is_j_input, j_unit = detect_current_density_header(col_i)
        if is_j_input:
            factor_i, unit_i_src = 1.0, j_unit or "mA/cm²"
            j_unit = unit_i_src
        else:
            factor_i, unit_i_src = detect_header_unit_factor(col_i, "current")
    else:
        factor_i, unit_i_src = 1.0, "A"
        is_j_input, j_unit = detect_current_density_header(col_i)

    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    v_raw = pd.to_numeric(table.df[col_v], errors="coerce").to_numpy(dtype=float) * factor_v
    i_raw = pd.to_numeric(table.df[col_i], errors="coerce").to_numpy(dtype=float) * factor_i
    if col_t and col_t in table.df.columns:
        t_raw = pd.to_numeric(table.df[col_t], errors="coerce").to_numpy(dtype=float)
        t_clean = np.where(np.isfinite(t_raw), t_raw, np.arange(len(table.df), dtype=float))
    else:
        t_clean = np.arange(len(table.df), dtype=float)

    valid_mask = np.isfinite(v_raw) & np.isfinite(i_raw)
    n_non_finite_discarded = int(len(table.df) - int(np.sum(valid_mask)))
    if int(np.sum(valid_mask)) < 2:
        raise ValueError(
            f"Menos de 2 pares válidos (Tensão, Corrente) encontrados em '{filename}'."
        )

    n_overflow = int(sum(1 for val in table.df_raw[col_i] if _is_overflow_token(val)))
    v_ok = _normalize_signed_zeros(v_raw[valid_mask])
    i_ok = _normalize_signed_zeros(i_raw[valid_mask])
    t_ok = _normalize_signed_zeros(t_clean[valid_mask])

    sweep = classify_sweep(v_ok)
    sat = detect_saturation(v_ok, i_ok)

    warnings = list(table.warnings)
    if n_overflow > 0:
        warnings.append(
            f"{filename}: {n_overflow} leitura(s) de sobrecarga (OFLO/OVLD) ignorada(s)."
        )
    elif n_non_finite_discarded > 0:
        warnings.append(
            f"{filename}: {n_non_finite_discarded} ponto(s) não finito(s) ignorado(s)."
        )
    if sat["saturation_detected"] and sat["saturation_current_a"] is not None:
        unit_lbl = j_unit if is_j_input and j_unit else "A"
        warnings.append(
            f"{filename}: possível saturação/compliance ({sat['n_saturated_points']} pts "
            f"em |I| ≈ {sat['saturation_current_a']:.3e} {unit_lbl})."
        )

    current_unit = j_unit if (is_j_input and j_unit) else "A"
    current_label = "Densidade de Corrente, J" if is_j_input else "Corrente, I"
    n_pts = len(v_ok)

    return {
        "id": f"iv-{uuid.uuid4().hex[:12]}",
        "name": stem,
        "plugin_id": "iv_dc",
        "source_file": str(filename),
        "series": [
            {
                "name": "voltage",
                "label": "Tensão, V",
                "unit": "V",
                "values": [float(x) for x in v_ok],
            },
            {
                "name": "current",
                "label": current_label,
                "unit": current_unit,
                "values": [float(x) for x in i_ok],
            },
            {
                "name": "time",
                "label": "Tempo, t",
                "unit": "s",
                "values": [float(x) for x in t_ok],
            },
            {
                "name": "sweep_sign",
                "label": "Direção da Varredura",
                "unit": "adim",
                "values": [float(x) for x in sweep["sweep_sign"]],
            },
        ],
        "outlier_mask": [False] * n_pts,
        "metadata": {
            "parser_origin": table.parser_origin,
            "encoding_used": table.encoding_used,
            "sep_used": table.sep_used,
            "decimal_used": table.decimal_used,
            "header_row_index": table.header_row_index,
            "has_header": table.has_header,
            "source_col_v": col_v,
            "source_col_i": col_i,
            "source_col_t": col_t,
            "source_unit_v": unit_v_src,
            "source_unit_i": unit_i_src,
            "voltage_scale_to_v": float(factor_v),
            "current_scale_to_a": float(factor_i),
            "input_is_current_density": bool(is_j_input),
            "input_j_unit": j_unit,
            "n_points": n_pts,
            "n_non_finite_discarded": n_non_finite_discarded,
            "n_overflow_discarded": n_overflow,
            "has_forward": sweep["has_forward"],
            "has_reverse": sweep["has_reverse"],
            "has_hysteresis": sweep["has_hysteresis"],
            "n_inversions": sweep["n_inversions"],
            "inversion_indices": sweep["inversion_indices"],
            "saturation_detected": sat["saturation_detected"],
            "n_saturated_points": sat["n_saturated_points"],
            "saturation_current_a": sat["saturation_current_a"],
            "saturation_indices": sat["saturation_indices"],
            "available_columns": list(table.df.columns),
            "extra_meta": table.extra_meta,
            "warnings": warnings,
        },
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
