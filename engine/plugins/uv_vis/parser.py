"""Lazy parser for tabular, Cary paired, matrix, and multi-block UV-Vis spectra."""

from __future__ import annotations

import importlib
import logging
import math
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from engine.core.tabular import (
    decode_bytes_safe,
    dedupe_headers,
    detect_dialect_and_block,
    is_overflow_token,
    merge_header_unit_tokens,
    parse_float_token,
    split_line,
    split_stem_and_ext,
)

logger = logging.getLogger("kenthy.plugins.uv_vis.parser")
_DEPENDENCY_LOCK = threading.Lock()

_COMMENT_PREFIX_RE = re.compile(r"^\s*(?://|[#%!;])+\s*")
_WAVELENGTH_WORD_RE = re.compile(
    r"(?:wavelength|wavelen|lambda|λ|comprimento\s+de\s+onda|(?<![a-z])wl(?![a-z])|(?<![a-z])nm(?![a-z]))",
    re.IGNORECASE,
)
_ABSORBANCE_WORD_RE = re.compile(
    r"(?:absorbance|absorb[aâ]ncia|(?<![a-z])abs(?![a-z])|(?<![a-z])au(?![a-z])|optical\s+density|(?<![a-z])od(?![a-z]))",
    re.IGNORECASE,
)
_TRANSMITTANCE_WORD_RE = re.compile(
    r"(?:transmittance|transmit[aâ]ncia|(?<![a-z])trans(?![a-z])|%\s*t(?![a-z])|t\s*%|transm\.?)",
    re.IGNORECASE,
)
_INDEX_COL_RE = re.compile(
    r"^(?:index|idx|point|pt|no\.?|num(?:ber)?|#|scan|row|seq)$",
    re.IGNORECASE,
)
_NON_UV_HEADER_RE = re.compile(
    r"(?:voltage|tens[aã]o|current|corrente|frequency|frequ[eê]ncia|impedance|imped[aâ]ncia|phase|fase|z'|z'')",
    re.IGNORECASE,
)
_UNIT_NM_RE = re.compile(r"(?<![a-z])(?:nm|nanomet(?:er|re)s?)(?![a-z])", re.IGNORECASE)
_UNIT_UM_RE = re.compile(
    r"(?<![a-z])(?:µm|μm|um|micromet(?:er|re)s?|microns?)(?![a-z])",
    re.IGNORECASE,
)
_UNIT_ANG_RE = re.compile(r"(?:[ÅÅ]|(?<![a-z])[aå]ngstr[oö]ms?(?![a-z]))", re.IGNORECASE)
_UNIT_CELL_RE = re.compile(
    r"^[\(\[]?\s*(?:nm|µm|μm|um|Å|Å|angstroms?|au|%\s*t|t\s*%|%|fraction|fra[cç][aã]o|rel\.?)\s*[\)\]]?$",
    re.IGNORECASE,
)
_PREAMBLE_UNIT_RE = re.compile(
    r"(?:x[\s_-]*units?|wavelength\s*units?|unidade\s*(?:x|de\s+comprimento))\s*[:=]\s*([^\s,;]+)",
    re.IGNORECASE,
)
_SAMPLE_LABEL_RE = re.compile(
    r"^(?:sample(?:\s+name)?|amostra|spectrum|espectro|title|label|name)\s*[:=]\s*(.+)$",
    re.IGNORECASE,
)
_DATA_MARKER_RE = re.compile(r"^(?:\[data\]|\[dados\]|data:|dados:)$", re.IGNORECASE)
_FOOTER_SENTINEL_RE = re.compile(
    r"^(?:collection\s+time|operator|scan\s+rate|peak\s+(?:table|pick|list)|"
    r"\[?summary\]?|instrument\s+parameters|scan\s+parameters|"
    r"measurement\s+parameters|method\s*[:=]|end\s+of\s+data|end\s+data|#\s*end\b)",
    re.IGNORECASE,
)


def prepare_parse_dependencies() -> None:
    """Load numerical dependencies on the RPC reader thread before worker dispatch."""
    with _DEPENDENCY_LOCK:
        importlib.import_module("numpy")


def _clean_text(value: str) -> str:
    return value.replace("\ufeff", "").replace("\xa0", " ").replace("\u200b", "").strip()


def _clean_header(value: str) -> str:
    text = _COMMENT_PREFIX_RE.sub("", _clean_text(value))
    return text.strip().strip('"').strip("'").lower()


def _strip_comment_line(line: str) -> str:
    return _COMMENT_PREFIX_RE.sub("", _clean_text(line)).strip()


def _detect_wavelength_unit(header: str, fallback: str = "nm") -> tuple[float, str]:
    clean = _clean_text(header)
    if _UNIT_ANG_RE.search(clean):
        return 0.1, "Å"
    if _UNIT_UM_RE.search(clean):
        return 1000.0, "µm"
    if _UNIT_NM_RE.search(clean):
        return 1.0, "nm"
    return _unit_scale(fallback)


def _unit_scale(unit: str) -> tuple[float, str]:
    clean = _clean_text(unit)
    if _UNIT_ANG_RE.search(clean):
        return 0.1, "Å"
    if _UNIT_UM_RE.search(clean):
        return 1000.0, "µm"
    return 1.0, "nm"


def _is_wavelength_header(value: str) -> bool:
    clean = _clean_header(value)
    if not clean:
        return False
    return bool(
        _WAVELENGTH_WORD_RE.search(clean)
        or _UNIT_UM_RE.search(clean)
        or _UNIT_ANG_RE.search(clean)
    )


def _is_absorbance_header(value: str) -> bool:
    clean = _clean_header(value)
    return bool(clean and _ABSORBANCE_WORD_RE.search(clean))


def _is_transmittance_header(value: str) -> bool:
    clean = _clean_header(value)
    return bool(clean and _TRANSMITTANCE_WORD_RE.search(clean))


def _is_percent_transmittance_header(value: str) -> bool:
    clean = _clean_header(value)
    return "%" in clean or "percent" in clean or "pct" in clean


def _is_unit_row(tokens: list[str]) -> bool:
    non_empty = [_clean_text(tok) for tok in tokens if _clean_text(tok)]
    if len(non_empty) < 2:
        return False
    hits = sum(1 for tok in non_empty if _UNIT_CELL_RE.match(tok))
    return hits >= max(2, (len(non_empty) + 1) // 2)


def _is_footer_line(line: str) -> bool:
    return bool(_FOOTER_SENTINEL_RE.match(_clean_text(line)))


def _is_data_marker(line: str) -> bool:
    return bool(_DATA_MARKER_RE.match(_clean_text(line)))


def _preamble_wavelength_unit(lines: list[str]) -> str:
    for raw in lines:
        match = _PREAMBLE_UNIT_RE.search(_clean_text(raw))
        if match:
            _, unit = _unit_scale(match.group(1))
            return unit
    return "nm"


def _extract_sample_title(lines: list[str]) -> str | None:
    for raw in reversed(lines):
        stripped = _clean_text(raw)
        if not stripped or _is_data_marker(stripped) or _is_footer_line(stripped):
            continue
        match = _SAMPLE_LABEL_RE.match(stripped)
        if match:
            candidate = match.group(1).strip().strip('"').strip("'")
            if candidate:
                return candidate
        if stripped.startswith(("#", "!", "//")):
            candidate = _strip_comment_line(stripped)
            if candidate and not _WAVELENGTH_WORD_RE.search(candidate):
                return candidate
    return None


def _split_header_line(line: str, sep: str) -> list[str]:
    stripped = _strip_comment_line(line) if _clean_text(line).startswith(("#", "!", "%", "//")) else line
    tokens = split_line(stripped, sep)
    if len(tokens) > 1 and tokens[-1] == "":
        tokens = tokens[:-1]
    return tokens


def _trim_trailing_empty(tokens: list[str]) -> list[str]:
    out = list(tokens)
    while out and not out[-1].strip():
        out.pop()
    return out


def _is_header_like_line(line: str, sep: str) -> bool:
    stripped = _clean_text(line)
    if not stripped or _is_footer_line(stripped) or _is_data_marker(stripped):
        return False
    tokens = _split_header_line(stripped, sep)
    if len(tokens) < 2:
        return False
    if any(_is_wavelength_header(tok) for tok in tokens):
        return True
    non_num = sum(1 for tok in tokens if tok and math.isnan(parse_float_token(tok, "auto")) and not is_overflow_token(tok))
    return non_num >= 2 and any(_is_absorbance_header(tok) or _is_transmittance_header(tok) for tok in tokens)


def _extract_cary_sample_names(
    lines: list[str],
    header_idx: int,
    sep: str,
    wl_indices: list[int],
) -> list[str | None]:
    names: list[str | None] = [None] * len(wl_indices)
    for idx in range(header_idx - 1, max(-1, header_idx - 4), -1):
        raw = _clean_text(lines[idx])
        if not raw:
            continue
        if _is_data_marker(raw) or _is_footer_line(raw):
            break
        if _SAMPLE_LABEL_RE.match(raw):
            break
        tokens = split_line(raw, sep)
        if len(tokens) < 2:
            continue
        if ":" in tokens[0] and not tokens[1].strip():
            continue
        found_any = False
        for pos, wl_col in enumerate(wl_indices):
            if wl_col < len(tokens):
                cand = tokens[wl_col].strip().strip('"').strip("'")
                if cand and math.isnan(parse_float_token(cand, "auto")) and not _is_wavelength_header(cand):
                    names[pos] = cand
                    found_any = True
        if found_any:
            return names
        break
    return names


def _resolve_header_and_data_start(
    lines: list[str],
    header_idx: int,
    has_header: bool,
    sep: str,
    block_start: int,
) -> tuple[int, list[str], int, bool]:
    if not has_header:
        return header_idx, [], header_idx, False

    raw_tokens = _split_header_line(lines[header_idx], sep)
    if _is_unit_row(raw_tokens):
        unit_tokens = raw_tokens
        for prev in range(header_idx - 1, block_start - 1, -1):
            if not _clean_text(lines[prev]):
                continue
            prev_tokens = _split_header_line(lines[prev], sep)
            if len(prev_tokens) >= 2:
                merged = _merge_unit_row(prev_tokens, unit_tokens)
                return prev, merged, header_idx + 1, True
            break

    data_start = header_idx + 1
    while data_start < len(lines) and not _clean_text(lines[data_start]):
        data_start += 1
    if data_start < len(lines):
        next_tokens = _split_header_line(lines[data_start], sep)
        if _is_unit_row(next_tokens):
            merged = _merge_unit_row(raw_tokens, next_tokens)
            return header_idx, merged, data_start + 1, True

    return header_idx, raw_tokens, data_start, True


def _merge_unit_row(headers: list[str], unit_row: list[str]) -> list[str]:
    merged: list[str] = []
    for idx, hdr in enumerate(headers):
        unit = unit_row[idx].strip().strip("()[]") if idx < len(unit_row) else ""
        if unit and _UNIT_CELL_RE.match(unit) and unit.lower() not in hdr.lower():
            merged.append(f"{hdr} ({unit})".strip())
        else:
            merged.append(hdr)
    return merged


def _align_header_to_data_cols(headers: list[str], data_cols: int) -> list[str]:
    if data_cols > 0 and len(headers) > data_cols:
        merged = merge_header_unit_tokens(headers, data_cols)
        if merged is not None:
            return merged
    return headers


def _has_subsequent_spectrum(lines: list[str], start_idx: int) -> bool:
    for idx in range(start_idx, len(lines)):
        raw = _clean_text(lines[idx])
        if not raw:
            continue
        if _is_data_marker(raw):
            return True
        for sep_cand in ("\t", ";", ",", "|", r"\s+"):
            toks = _split_header_line(raw, sep_cand)
            if len(toks) >= 2 and any(_is_wavelength_header(tok) for tok in toks):
                return True
    return False


def _is_boundary_line(line: str, sep: str, decimal: str, rows_seen: int) -> tuple[bool, bool]:
    """Return ``(is_boundary, is_footer)`` for a line inside a data block."""
    raw = _clean_text(line)
    if not raw:
        return False, False
    if _is_data_marker(raw):
        return True, False
    if _is_footer_line(raw):
        return True, True
    if _SAMPLE_LABEL_RE.match(raw):
        return rows_seen >= 1, False
    if raw.startswith(("#", "!", "//")):
        return rows_seen >= 3, False
    if _is_header_like_line(raw, sep):
        return True, False

    tokens = split_line(raw, sep)
    useful = _trim_trailing_empty(tokens)
    if not useful:
        return False, False

    has_numeric_or_overflow = False
    for tok in useful:
        cleaned = _clean_text(tok)
        if not cleaned:
            continue
        if is_overflow_token(cleaned) or cleaned.lower() in {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "na", "n/a", "---", "--", "-"}:
            has_numeric_or_overflow = True
            continue
        val = parse_float_token(cleaned, decimal)
        if math.isfinite(val):
            has_numeric_or_overflow = True
        else:
            return rows_seen >= 1, False
    return (not has_numeric_or_overflow and rows_seen >= 1), False


def _cell_at(row: list[str], idx: int | None) -> str:
    if idx is None or idx < 0 or idx >= len(row):
        return ""
    return _clean_text(row[idx])


def _is_missing_token(token: str) -> bool:
    return not token or token.lower() in {
        "nan",
        "+nan",
        "-nan",
        "inf",
        "+inf",
        "-inf",
        "infinity",
        "+infinity",
        "-infinity",
        "na",
        "n/a",
        "null",
        "none",
        "---",
        "--",
        "-",
    }


def _dedupe_and_sort(
    raw_points: list[tuple[float, float | None, float | None]],
) -> tuple[list[float], list[float], list[float] | None, int]:
    grouped: dict[float, list[tuple[float, float | None, float | None]]] = {}
    for wl, ab, tr in raw_points:
        key = round(wl, 9)
        grouped.setdefault(key, []).append((wl, ab, tr))

    wavelengths: list[float] = []
    absorbances: list[float] = []
    transmittances: list[float] = []
    has_all_trans = all(tr is not None for _, _, tr in raw_points) and len(raw_points) > 0

    for key in sorted(grouped.keys()):
        bucket = grouped[key]
        wl_mean = sum(item[0] for item in bucket) / len(bucket)
        ab_vals = [item[1] for item in bucket if item[1] is not None]
        if not ab_vals:
            continue
        ab_mean = sum(ab_vals) / len(ab_vals)
        if not (math.isfinite(wl_mean) and math.isfinite(ab_mean)):
            continue
        wavelengths.append(wl_mean)
        absorbances.append(ab_mean)
        if has_all_trans:
            tr_vals = [item[2] for item in bucket if item[2] is not None]
            transmittances.append(sum(tr_vals) / len(tr_vals))

    merged_count = len(raw_points) - len(wavelengths)
    if has_all_trans and len(transmittances) == len(wavelengths):
        return wavelengths, absorbances, transmittances, max(0, merged_count)
    return wavelengths, absorbances, None, max(0, merged_count)


def _unique_name(candidate: str, used: set[str]) -> str:
    base = candidate.strip() or "Espectro UV-Vis"
    name = base
    suffix = 2
    while name in used:
        name = f"{base}_{suffix}"
        suffix += 1
    used.add(name)
    return name


def _build_dataset_from_slice(
    data_rows: list[list[str]],
    wl_idx: int,
    abs_idx: int | None,
    trans_idx: int | None,
    *,
    decimal: str,
    sep: str,
    encoding: str,
    filename: str,
    name: str,
    layout: str,
    wl_scale: float,
    src_wl_unit: str,
    trans_header_percent: bool,
) -> dict[str, Any] | None:
    raw_candidates: list[tuple[float, float | None, float | None]] = []
    overflow_count = 0
    overflow_wls: list[float] = []
    dropped_non_finite = 0

    for row in data_rows:
        wl_tok = _cell_at(row, wl_idx)
        abs_tok = _cell_at(row, abs_idx)
        trans_tok = _cell_at(row, trans_idx)
        if not wl_tok and not abs_tok and not trans_tok:
            continue

        wl_overflow = is_overflow_token(wl_tok)
        y_overflow = (abs_idx is not None and is_overflow_token(abs_tok)) or (
            trans_idx is not None and is_overflow_token(trans_tok)
        )
        wl_val = parse_float_token(wl_tok, decimal)
        if wl_overflow or y_overflow:
            overflow_count += 1
            if math.isfinite(wl_val) and wl_val > 0.0:
                overflow_wls.append(wl_val * wl_scale)
            continue
        if not math.isfinite(wl_val):
            if wl_tok:
                dropped_non_finite += 1
            continue
        wl_nm = wl_val * wl_scale
        if wl_nm <= 0.0:
            dropped_non_finite += 1
            continue

        ab_val: float | None = None
        if abs_idx is not None:
            if not abs_tok or _is_missing_token(abs_tok):
                if abs_tok:
                    dropped_non_finite += 1
            else:
                parsed_ab = parse_float_token(abs_tok, decimal)
                if math.isfinite(parsed_ab):
                    ab_val = parsed_ab
                else:
                    dropped_non_finite += 1

        tr_val: float | None = None
        if trans_idx is not None:
            if not trans_tok or _is_missing_token(trans_tok):
                if trans_tok:
                    dropped_non_finite += 1
            else:
                parsed_tr = parse_float_token(trans_tok, decimal)
                if math.isfinite(parsed_tr):
                    tr_val = parsed_tr
                else:
                    dropped_non_finite += 1

        if ab_val is None and tr_val is None:
            continue
        raw_candidates.append((wl_nm, ab_val, tr_val))

    if not raw_candidates:
        return None

    positive_tr = [tr for _, _, tr in raw_candidates if tr is not None and tr > 0.0]
    trans_is_percent = trans_header_percent or (bool(positive_tr) and max(positive_tr) > 2.0)

    normalized_points: list[tuple[float, float | None, float | None]] = []
    for wl_nm, ab_val, tr_val in raw_candidates:
        tr_frac: float | None = None
        if tr_val is not None:
            candidate_t = tr_val / 100.0 if trans_is_percent else tr_val
            if not math.isfinite(candidate_t) or candidate_t <= 0.0:
                dropped_non_finite += 1
                if ab_val is None:
                    continue
            else:
                tr_frac = candidate_t
                if ab_val is None:
                    ab_val = -math.log10(tr_frac)

        if ab_val is None or not math.isfinite(ab_val):
            dropped_non_finite += 1
            continue
        normalized_points.append((wl_nm, ab_val, tr_frac))

    wavelengths, absorbances, transmittances, merged_dups = _dedupe_and_sort(normalized_points)
    if len(wavelengths) < 3:
        return None

    series: list[dict[str, Any]] = [
        {"name": "wavelength", "label": "Comprimento de onda", "unit": "nm", "values": wavelengths},
        {"name": "absorbance", "label": "Absorbância", "unit": "AU", "values": absorbances},
    ]
    if transmittances is not None:
        series.append(
            {
                "name": "transmittance",
                "label": "Transmitância",
                "unit": "fração",
                "values": transmittances,
            }
        )

    clean_file = filename.replace("\\", "/").rsplit("/", 1)[-1]
    return {
        "id": str(uuid.uuid4()),
        "name": name,
        "plugin_id": "uv_vis",
        "source_file": clean_file,
        "series": series,
        "outlier_mask": [False] * len(wavelengths),
        "metadata": {
            "parser": "uv_vis",
            "delimiter": "whitespace" if sep == r"\s+" else sep,
            "decimal": decimal,
            "encoding": encoding,
            "layout": layout,
            "source_wavelength_unit": src_wl_unit,
            "wavelength_scale_to_nm": wl_scale,
            "normalization": "A = -log10(T) when absorbance is absent",
            "transmittance_stored_as": "fraction",
            "transmittance_input_percent": trans_is_percent if trans_idx is not None else False,
            "overflow_points_count": overflow_count,
            "overflow_wavelengths_nm": overflow_wls,
            "dropped_non_finite_count": dropped_non_finite,
            "duplicate_wavelengths_merged": merged_dups,
            "sorted_ascending": True,
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def _collect_block_rows(
    lines: list[str],
    data_start: int,
    sep: str,
    decimal: str,
) -> tuple[list[list[str]], int, bool]:
    rows: list[list[str]] = []
    idx = data_start
    hit_footer = False
    while idx < len(lines):
        raw = lines[idx]
        if not _clean_text(raw):
            idx += 1
            continue
        is_break, is_footer = _is_boundary_line(raw, sep, decimal, len(rows))
        if is_break:
            hit_footer = is_footer
            break
        rows.append(split_line(raw, sep))
        idx += 1
    return rows, idx, hit_footer


def _slice_specs(
    headers: list[str],
    wl_indices: list[int],
    slice_idx: int,
    data_cols: int,
    has_header: bool,
) -> tuple[int, list[int]]:
    wl_col = wl_indices[slice_idx]
    slice_end = wl_indices[slice_idx + 1] if slice_idx + 1 < len(wl_indices) else max(len(headers), data_cols)
    value_cols: list[int] = []
    for col in range(wl_col + 1, slice_end):
        hdr = headers[col] if col < len(headers) else ""
        if has_header and _INDEX_COL_RE.match(_clean_header(hdr)):
            continue
        value_cols.append(col)
    return wl_col, value_cols


def _parse_block_datasets(
    lines: list[str],
    block_start: int,
    *,
    filename: str,
    stem: str,
    encoding: str,
    fallback_unit: str,
    used_names: set[str],
    block_number: int,
) -> tuple[list[dict[str, Any]], int, bool, str | None]:
    sub_lines = lines[block_start:]
    sep, decimal, rel_header_idx, has_header, _ = detect_dialect_and_block(sub_lines)
    abs_header_idx = block_start + rel_header_idx

    abs_header_idx, headers, data_start, has_header = _resolve_header_and_data_start(
        lines, abs_header_idx, has_header, sep, block_start
    )
    data_rows, next_idx, hit_footer = _collect_block_rows(lines, data_start, sep, decimal)
    if not data_rows:
        return [], max(next_idx, abs_header_idx + 1), hit_footer, "Bloco de dados vazio."

    max_cols = max(len(_trim_trailing_empty(row)) for row in data_rows)
    if max_cols < 2:
        return [], next_idx, hit_footer, "Nenhuma coluna de absorbância ou transmitância foi encontrada."

    if has_header:
        headers = _align_header_to_data_cols(headers, max_cols)
        wl_indices = [idx for idx, hdr in enumerate(headers) if _is_wavelength_header(hdr)]
        if not wl_indices:
            if any(_NON_UV_HEADER_RE.search(_clean_header(hdr)) for hdr in headers):
                return [], next_idx, hit_footer, "Cabeçalho de comprimento de onda (nm) não encontrado."
            return [], next_idx, hit_footer, "Cabeçalho de comprimento de onda (nm) não encontrado."
        deduped_headers = dedupe_headers(headers)
    else:
        headers = [f"Col_{i + 1}" for i in range(max_cols)]
        deduped_headers = headers
        wl_indices = [0]

    block_title = _extract_sample_title(lines[block_start:abs_header_idx])
    cary_names = (
        _extract_cary_sample_names(lines, abs_header_idx, sep, wl_indices)
        if len(wl_indices) >= 2
        else [None]
    )

    datasets: list[dict[str, Any]] = []
    for s_pos in range(len(wl_indices)):
        wl_col, value_cols = _slice_specs(headers, wl_indices, s_pos, max_cols, has_header)
        if not value_cols:
            continue
        wl_hdr = headers[wl_col] if wl_col < len(headers) else ""
        wl_scale, src_wl_unit = _detect_wavelength_unit(wl_hdr, fallback_unit)
        cary_name = cary_names[s_pos] if s_pos < len(cary_names) else None

        abs_cols = [c for c in value_cols if has_header and _is_absorbance_header(headers[c])]
        trans_cols = [c for c in value_cols if has_header and _is_transmittance_header(headers[c])]

        if has_header and len(value_cols) == 2 and len(abs_cols) == 1 and len(trans_cols) == 1:
            layout = "cary_paired" if len(wl_indices) >= 2 else ("sequential_block" if block_number > 1 else "single")
            base_name = cary_name or block_title or (f"{stem}_{block_number}" if block_number > 1 else stem)
            ds = _build_dataset_from_slice(
                data_rows,
                wl_col,
                abs_cols[0],
                trans_cols[0],
                decimal=decimal,
                sep=sep,
                encoding=encoding,
                filename=filename,
                name=_unique_name(base_name, used_names),
                layout=layout,
                wl_scale=wl_scale,
                src_wl_unit=src_wl_unit,
                trans_header_percent=_is_percent_transmittance_header(headers[trans_cols[0]]),
            )
            if ds is not None:
                datasets.append(ds)
            continue

        if len(value_cols) >= 2:
            for val_col in value_cols:
                is_trans = has_header and _is_transmittance_header(headers[val_col])
                col_label = deduped_headers[val_col] if has_header else f"{stem}_Col{val_col + 1}"
                if cary_name:
                    base_name = f"{cary_name}_{col_label}"
                elif block_title and has_header:
                    base_name = f"{block_title}_{col_label}"
                else:
                    base_name = col_label
                layout = "cary_paired" if len(wl_indices) >= 2 else "matrix"
                ds = _build_dataset_from_slice(
                    data_rows,
                    wl_col,
                    None if is_trans else val_col,
                    val_col if is_trans else None,
                    decimal=decimal,
                    sep=sep,
                    encoding=encoding,
                    filename=filename,
                    name=_unique_name(base_name, used_names),
                    layout=layout,
                    wl_scale=wl_scale,
                    src_wl_unit=src_wl_unit,
                    trans_header_percent=is_trans and _is_percent_transmittance_header(headers[val_col]),
                )
                if ds is not None:
                    datasets.append(ds)
            continue

        val_col = value_cols[0]
        is_trans = has_header and _is_transmittance_header(headers[val_col])
        if len(wl_indices) >= 2:
            layout = "cary_paired"
            base_name = cary_name or f"{stem}_{s_pos + 1}"
        elif block_number > 1:
            layout = "sequential_block"
            base_name = block_title or f"{stem}_{block_number}"
        else:
            layout = "single"
            base_name = block_title or stem
        ds = _build_dataset_from_slice(
            data_rows,
            wl_col,
            None if is_trans else val_col,
            val_col if is_trans else None,
            decimal=decimal,
            sep=sep,
            encoding=encoding,
            filename=filename,
            name=_unique_name(base_name, used_names),
            layout=layout,
            wl_scale=wl_scale,
            src_wl_unit=src_wl_unit,
            trans_header_percent=is_trans and _is_percent_transmittance_header(headers[val_col]),
        )
        if ds is not None:
            datasets.append(ds)

    return datasets, next_idx, hit_footer, None


def parse_spectra_bytes(content: bytes, filename: str = "spectrum.csv") -> list[dict[str, Any]]:
    """Parse one or more UV-Vis spectra from raw file bytes."""
    prepare_parse_dependencies()
    if not content:
        raise ValueError("O arquivo está vazio.")

    text, encoding = decode_bytes_safe(content)
    lines = text.splitlines()
    if not any(_clean_text(line) for line in lines):
        raise ValueError("O arquivo está vazio.")

    stem, _ = split_stem_and_ext(filename)
    fallback_unit = _preamble_wavelength_unit(lines[:80])
    datasets: list[dict[str, Any]] = []
    used_names: set[str] = set()
    first_error: str | None = None
    cursor = 0
    block_number = 0

    while cursor < len(lines):
        while cursor < len(lines) and not _clean_text(lines[cursor]):
            cursor += 1
        if cursor >= len(lines):
            break

        if datasets and _is_footer_line(lines[cursor]):
            if not _has_subsequent_spectrum(lines, cursor + 1):
                break
            cursor += 1
            continue

        block_number += 1
        block_datasets, next_cursor, hit_footer, block_err = _parse_block_datasets(
            lines,
            cursor,
            filename=filename,
            stem=stem,
            encoding=encoding,
            fallback_unit=fallback_unit,
            used_names=used_names,
            block_number=block_number,
        )
        if block_err and first_error is None:
            first_error = block_err
        datasets.extend(block_datasets)

        if next_cursor <= cursor:
            cursor += 1
        else:
            cursor = next_cursor

        if hit_footer and not _has_subsequent_spectrum(lines, cursor):
            break

    if not datasets:
        raise ValueError(first_error or "O espectro precisa de pelo menos três pontos válidos.")

    if len(datasets) > 1 and all(
        ds["metadata"]["layout"] in ("single", "sequential_block") for ds in datasets
    ):
        for ds in datasets:
            ds["metadata"]["layout"] = "sequential_block"

    return datasets


def parse_spectrum_bytes(content: bytes, filename: str = "spectrum.csv") -> dict[str, Any]:
    """Parse a UV-Vis file and return its first ScientificDataset."""
    return parse_spectra_bytes(content, filename)[0]
