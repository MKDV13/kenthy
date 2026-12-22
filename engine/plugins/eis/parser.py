"""Lazy, dependency-light parser for tabular, ZPlot .z, and legacy .xls EIS spectra."""

from __future__ import annotations

import io
import logging
import math
import re
import statistics
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from engine.core.tabular import (
    decode_bytes_safe,
    detect_dialect_and_block,
    is_overflow_token,
    merge_header_unit_tokens,
    parse_float_token,
    split_line,
    split_stem_and_ext,
)

logger = logging.getLogger("kenthy.plugins.eis.parser")

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

_UNIT_CELL_RE = re.compile(
    r"^[\(\[]?\s*(?:[µuμmMkKGT]?(?:hz|ohm|ω|Ω)|deg(?:rees?)?|rad(?:ians?)?|°)\s*[\)\]]?$",
    re.IGNORECASE,
)
_COMMENT_PREFIX_RE = re.compile(r"^\s*(?://|[#%!])+\s*")

_REAL_RE = re.compile(
    r"(?:^|[\s_\-\(\[/])(?:"
    r"z\s*['](?!')"
    r"|z\s*[\._\-]?\s*(?:real|re)(?![a-z])"
    r"|z\s*[\(\[]\s*(?:real|re)\s*[\)\]]"
    r"|z[_\-\.]?r(?![a-z])"
    r"|re\s*[\(\[_ ]?\s*z\s*[\)\]]?"
    r"|real\s*[\(\[]\s*z\s*[\)\]]"
    r"|real\s+impedance|impedance\s+real"
    r"|real(?=$|[\s\(\[/])"
    r")"
)
_IMAG_RE = re.compile(
    r"(?:^|[\s_\-\(\[/])(?:"
    r"z\s*(?:''|\")"
    r"|z\s*[\._\-]?\s*(?:imag(?:inary)?|im)(?![a-z])"
    r"|z\s*[\(\[]\s*(?:imag(?:inary)?|im)\s*[\)\]]"
    r"|z[_\-\.]?i(?![a-z])"
    r"|im(?:ag(?:inary)?)?\s*[\(\[_ ]?\s*z\s*[\)\]]?"
    r"|imaginary\s+impedance|impedance\s+imag"
    r"|imag(?:inary|in[aá]ria)?(?=$|[\s\(\[/])"
    r")"
)
_FREQ_RE = re.compile(
    r"(?:^|[\s_\-\(\[/])(?:"
    r"frequ(?:ency|ência|encia)|freq"
    r"|f\s*(?=[\(\[/]|$)"
    r")"
)
_MAG_RE = re.compile(
    r"(?:^|[\s_\-\(\[/])(?:"
    r"\|z\|"
    r"|z\s*[\._\-]?\s*(?:mod(?:ulus)?|mag(?:nitude)?|abs)(?![a-z])"
    r"|abs\s*[\(\[]\s*z\s*[\)\]]"
    r"|magnitude|modulus|impedanc[ea]|imped[aâ]ncia"
    r"|z(?=\s*(?:[\(\[/]|$))"
    r")"
)
_PHASE_RE = re.compile(
    r"(?:^|[\s_\-\(\[/])(?:"
    r"phase|fase|zphz|z[_\-\.]?phase|angle|theta|θ|phi|φ"
    r")"
)

_ZPLOT_DEFAULT_HEADERS = (
    "Freq (Hz)",
    "Ampl",
    "Bias",
    "Time (s)",
    "Z' (Ω)",
    "Z'' (Ω)",
)

_IMPEDANCE_PREFIX_MAP = (
    ("T", 1e12, "TΩ"),
    ("G", 1e9, "GΩ"),
    ("M", 1e6, "MΩ"),
    ("k", 1e3, "kΩ"),
    ("K", 1e3, "kΩ"),
    ("m", 1e-3, "mΩ"),
    ("µ", 1e-6, "µΩ"),
    ("u", 1e-6, "µΩ"),
    ("μ", 1e-6, "µΩ"),
)


@dataclass(frozen=True)
class _ColumnMap:
    frequency: int
    real: int | None
    imag: int | None
    magnitude: int | None
    phase: int | None


@dataclass(frozen=True)
class _TableMatch:
    rows: list[list[str]]
    header_index: int
    data_start: int
    headers: list[str]
    columns: _ColumnMap
    delimiter_label: str
    decimal: str
    encoding: str
    column_detection: str
    warnings: tuple[str, ...] = ()


def _normalize_text(value: str) -> str:
    return (
        value.replace("\ufeff", "")
        .replace("\xa0", " ")
        .replace("\u200b", "")
        .replace("\u2212", "-")
        .replace("\u2126", "Ω")
        .replace("’", "'")
        .replace("‘", "'")
        .replace("`", "'")
        .replace("´", "'")
        .replace("′", "'")
        .replace("″", "''")
        .replace("”", '"')
        .replace("“", '"')
    )


def _clean_header(value: str) -> str:
    text = _normalize_text(value).strip().lower()
    return _COMMENT_PREFIX_RE.sub("", text).strip()


def _strip_comment_prefix(line: str) -> str:
    return _COMMENT_PREFIX_RE.sub("", _normalize_text(line)).strip()


def _is_comment_line(line: str) -> bool:
    stripped = line.lstrip()
    return stripped.startswith(("#", "%", "!", "//"))


def _match_columns(headers: list[str]) -> _ColumnMap | None:
    freq_idx: int | None = None
    real_idx: int | None = None
    imag_idx: int | None = None
    mag_idx: int | None = None
    phase_idx: int | None = None

    for idx, raw in enumerate(headers):
        clean = _clean_header(raw)
        if not clean:
            continue
        if real_idx is None and _REAL_RE.search(clean) and not _IMAG_RE.search(clean):
            real_idx = idx
            continue
        if imag_idx is None and _IMAG_RE.search(clean):
            imag_idx = idx
            continue
        if freq_idx is None and _FREQ_RE.search(clean):
            freq_idx = idx
            continue
        if phase_idx is None and _PHASE_RE.search(clean):
            phase_idx = idx
            continue
        if (
            mag_idx is None
            and _MAG_RE.search(clean)
            and "z'" not in clean
            and 'z"' not in clean
            and "real" not in clean
            and "imag" not in clean
        ):
            mag_idx = idx

    if freq_idx is None:
        return None
    has_cartesian = real_idx is not None and imag_idx is not None
    has_polar = mag_idx is not None and phase_idx is not None
    if not has_cartesian and not has_polar:
        return None
    return _ColumnMap(
        frequency=freq_idx,
        real=real_idx,
        imag=imag_idx,
        magnitude=mag_idx,
        phase=phase_idx,
    )


def _is_unit_row(row: list[str], min_cols: int) -> bool:
    non_empty = [cell.strip() for cell in row if cell.strip()]
    if len(non_empty) < min(2, min_cols):
        return False
    hits = sum(1 for cell in non_empty if _UNIT_CELL_RE.match(_normalize_text(cell)))
    return hits >= max(2, len(non_empty) // 2)


def _merge_unit_row(headers: list[str], unit_row: list[str]) -> list[str]:
    return [
        f"{header} ({unit_row[idx].strip().strip('()[]')})"
        if idx < len(unit_row) and unit_row[idx].strip()
        else header
        for idx, header in enumerate(headers)
    ]


def _trim_trailing_empty(tokens: list[str]) -> list[str]:
    out = list(tokens)
    while len(out) > 1 and not out[-1].strip():
        out.pop()
    return out


def _split_header_line(line: str, sep: str, col_modal: int) -> list[str]:
    stripped = _strip_comment_prefix(line) if _is_comment_line(line) else _normalize_text(line)
    if sep == r"\s+":
        ws2_tokens = _trim_trailing_empty(split_line(stripped, r"\s{2,}"))
        if len(ws2_tokens) >= 3 and _match_columns(ws2_tokens) is not None:
            return ws2_tokens
        tokens = _trim_trailing_empty(split_line(stripped, sep))
        if col_modal > 0 and len(tokens) > col_modal:
            merged = merge_header_unit_tokens(tokens, col_modal)
            if merged is not None:
                return merged
        merged_free = merge_header_unit_tokens(tokens)
        return merged_free if merged_free is not None else tokens
    tokens = _trim_trailing_empty(split_line(stripped, sep))
    if col_modal > 0 and len(tokens) > col_modal:
        merged = merge_header_unit_tokens(tokens, col_modal)
        if merged is not None:
            return merged
    return tokens


def _compute_col_modal(rows: list[list[str]], decimal: str) -> int:
    counts: dict[int, int] = {}
    sampled = 0
    for row in rows:
        if not row:
            continue
        trimmed = _trim_trailing_empty(row)
        numeric_count = sum(
            1
            for tok in trimmed
            if tok.strip() and math.isfinite(parse_float_token(tok, decimal))
        )
        if numeric_count < 2:
            continue
        width = len(trimmed)
        counts[width] = counts.get(width, 0) + 1
        sampled += 1
        if sampled >= 25:
            break
    if not counts:
        return 0
    best_freq = max(counts.values())
    return max(width for width, freq in counts.items() if freq == best_freq)


def _is_partially_empty_row(row: list[str], decimal: str) -> bool:
    trimmed = _trim_trailing_empty(row)
    if not trimmed:
        return False
    has_num = any(math.isfinite(parse_float_token(tok, decimal)) for tok in trimmed if tok.strip())
    has_empty = any(not tok.strip() for tok in trimmed)
    return has_num and has_empty


def _collect_block_rows(
    lines: list[str],
    start_idx: int,
    end_idx: int,
    sep: str,
) -> list[list[str]]:
    out: list[list[str]] = []
    for raw in lines[start_idx:end_idx]:
        if not raw.strip() or _is_comment_line(raw):
            continue
        out.append(split_line(_normalize_text(raw), sep))
    return out


def _is_monotonic_positive(values: list[float]) -> tuple[bool, float]:
    if len(values) < 3 or any(not math.isfinite(v) or v <= 0.0 for v in values):
        return False, 0.0
    v_min = min(values)
    v_max = max(values)
    if v_max <= v_min or v_min <= 0.0:
        return False, 0.0
    inc = sum(1 for a, b in zip(values, values[1:], strict=False) if b > a)
    dec = sum(1 for a, b in zip(values, values[1:], strict=False) if b < a)
    steps = len(values) - 1
    if max(inc, dec) / steps >= 0.9:
        return True, v_max / v_min
    return False, 0.0


def _is_integer_index(values: list[float]) -> bool:
    if len(values) < 3:
        return False
    rounded = [round(v) for v in values]
    if any(abs(v - r) > 1e-9 for v, r in zip(values, rounded, strict=True)):
        return False
    diffs = [b - a for a, b in zip(rounded, rounded[1:], strict=False)]
    return rounded[0] in (0, 1) and all(d == 1 for d in diffs)


def _extract_numeric_columns(
    data_rows: list[list[str]],
    col_modal: int,
    decimal: str,
) -> list[list[float]]:
    columns: list[list[float]] = [[] for _ in range(col_modal)]
    for row in data_rows:
        if len(row) < col_modal:
            continue
        parsed = [parse_float_token(row[idx], decimal) for idx in range(col_modal)]
        if any(not math.isfinite(v) for v in parsed):
            continue
        for idx, val in enumerate(parsed):
            columns[idx].append(val)
    return columns


def _fallback_zplot_table(
    lines: list[str],
    data_start: int,
    end_idx: int,
    sep: str,
    decimal: str,
    encoding: str,
    col_modal: int,
) -> _TableMatch | None:
    if col_modal < 6:
        return None
    data_rows = _collect_block_rows(lines, data_start, end_idx, sep)
    columns = _extract_numeric_columns(data_rows, col_modal, decimal)
    if len(columns[0]) < 3:
        return None
    is_mono, _ = _is_monotonic_positive(columns[0])
    if not is_mono:
        return None
    headers = list(_ZPLOT_DEFAULT_HEADERS) + [
        f"Col_{idx + 1}" for idx in range(len(_ZPLOT_DEFAULT_HEADERS), col_modal)
    ]
    label = "whitespace" if sep == r"\s+" else sep
    return _TableMatch(
        rows=data_rows,
        header_index=-1,
        data_start=0,
        headers=headers,
        columns=_ColumnMap(frequency=0, real=4, imag=5, magnitude=None, phase=None),
        delimiter_label=label,
        decimal=decimal,
        encoding=encoding,
        column_detection="zplot_positional",
        warnings=(
            "Arquivo ZPlot (.z) lido sem cabeçalho explícito; colunas mapeadas como Freq=col1, Z'=col5, Z''=col6.",
        ),
    )


def _fallback_positional_table(
    lines: list[str],
    data_start: int,
    end_idx: int,
    sep: str,
    decimal: str,
    encoding: str,
    col_modal: int,
) -> _TableMatch | None:
    if col_modal < 3:
        return None
    data_rows = _collect_block_rows(lines, data_start, end_idx, sep)
    columns = _extract_numeric_columns(data_rows, col_modal, decimal)
    if not columns or len(columns[0]) < 3:
        return None

    freq_idx: int | None = None
    col0_ok, col0_ratio = _is_monotonic_positive(columns[0])
    if col0_ok:
        if (
            col_modal >= 4
            and _is_integer_index(columns[0])
            and _is_monotonic_positive(columns[1])[0]
            and _is_monotonic_positive(columns[1])[1] >= 10.0
        ):
            freq_idx = 1
        elif col0_ratio > 1.0:
            freq_idx = 0

    if freq_idx is None:
        best_ratio = 1.0
        for idx, values in enumerate(columns):
            ok, ratio = _is_monotonic_positive(values)
            if ok and ratio > best_ratio:
                best_ratio = ratio
                freq_idx = idx

    if freq_idx is None:
        return None

    remaining = [idx for idx in range(col_modal) if idx != freq_idx]
    if len(remaining) < 2:
        return None
    real_idx, imag_idx = remaining[0], remaining[1]

    headers = [f"Col_{idx + 1}" for idx in range(col_modal)]
    headers[freq_idx] = "Freq (Hz)"
    headers[real_idx] = "Z' (Ω)"
    headers[imag_idx] = "Z'' (Ω)"
    label = "whitespace" if sep == r"\s+" else sep
    return _TableMatch(
        rows=data_rows,
        header_index=-1,
        data_start=0,
        headers=headers,
        columns=_ColumnMap(
            frequency=freq_idx,
            real=real_idx,
            imag=imag_idx,
            magnitude=None,
            phase=None,
        ),
        delimiter_label=label,
        decimal=decimal,
        encoding=encoding,
        column_detection="positional_monotonic",
        warnings=(
            f"Cabeçalhos EIS ausentes; fallback posicional/monotônico aplicou "
            f"Freq=col{freq_idx + 1}, Z'=col{real_idx + 1}, Z''=col{imag_idx + 1}.",
        ),
    )


def _try_match_header_line(
    lines: list[str],
    idx: int,
    block_end: int,
    sep: str,
    col_modal: int,
    decimal: str,
    encoding: str,
) -> _TableMatch | None:
    raw_line = lines[idx]
    if not raw_line.strip():
        return None
    headers = _split_header_line(raw_line, sep, col_modal)
    if len(headers) < 3:
        return None
    if _is_unit_row(headers, len(headers)):
        return None
    columns = _match_columns(headers)
    if columns is None:
        return None

    data_start = idx + 1
    while data_start < block_end and not lines[data_start].strip():
        data_start += 1
    if data_start < block_end and not _is_comment_line(lines[data_start]):
        next_tokens = _trim_trailing_empty(split_line(_normalize_text(lines[data_start]), sep))
        if _is_unit_row(next_tokens, len(headers)):
            headers = _merge_unit_row(headers, next_tokens)
            data_start += 1

    data_rows = _collect_block_rows(lines, data_start, block_end, sep)
    label = "whitespace" if sep == r"\s+" else sep
    return _TableMatch(
        rows=data_rows,
        header_index=idx,
        data_start=0,
        headers=headers,
        columns=columns,
        delimiter_label=label,
        decimal=decimal,
        encoding=encoding,
        column_detection="header",
    )


def _scan_alternate_delimiters(
    lines: list[str],
    limit_idx: int,
    block_end: int,
    decimal: str,
    encoding: str,
) -> _TableMatch | None:
    for idx in range(max(0, min(limit_idx, len(lines)))):
        raw_line = lines[idx]
        if not raw_line.strip():
            continue
        for sep_cand in ("\t", ";", ",", "|", r"\s+"):
            sample_rows = _collect_block_rows(lines, idx + 1, min(block_end, idx + 30), sep_cand)
            col_modal = _compute_col_modal(sample_rows, decimal)
            match = _try_match_header_line(
                lines, idx, block_end, sep_cand, col_modal, decimal, encoding
            )
            if match is not None:
                return match
    return None


def _locate_table_in_text(text: str, encoding: str, ext: str) -> _TableMatch | None:
    lines = text.splitlines()
    if not any(line.strip() for line in lines):
        raise ValueError("O arquivo está vazio.")

    sep, decimal, header_idx, has_header, end_idx = detect_dialect_and_block(lines)
    block_end = end_idx if end_idx is not None else len(lines)

    has_end_comments = any(
        line.strip().lower().startswith("end comments") for line in lines
    )
    end_comments_idx = next(
        (
            idx
            for idx, line in enumerate(lines)
            if line.strip().lower().startswith("end comments")
        ),
        None,
    )

    first_data_probe = header_idx + 1 if has_header else header_idx
    while first_data_probe < block_end and (
        not lines[first_data_probe].strip() or _is_comment_line(lines[first_data_probe])
    ):
        first_data_probe += 1
    probe_rows = _collect_block_rows(lines, first_data_probe, min(block_end, first_data_probe + 35), sep)
    col_modal = _compute_col_modal(probe_rows, decimal)

    candidate_indices: list[int] = []
    if has_header and 0 <= header_idx < len(lines):
        candidate_indices.append(header_idx)
    if end_comments_idx is not None:
        for idx in range(end_comments_idx - 1, max(-1, end_comments_idx - 5), -1):
            if idx not in candidate_indices and lines[idx].strip():
                candidate_indices.append(idx)
        for idx in range(end_comments_idx + 1, min(block_end, end_comments_idx + 5)):
            if idx not in candidate_indices and lines[idx].strip():
                candidate_indices.append(idx)
    for idx in range(min(header_idx, len(lines) - 1), -1, -1):
        if idx not in candidate_indices and lines[idx].strip():
            candidate_indices.append(idx)

    for idx in candidate_indices:
        raw_tokens = _trim_trailing_empty(split_line(_normalize_text(lines[idx]), sep))
        if _is_partially_empty_row(raw_tokens, decimal):
            continue
        match = _try_match_header_line(lines, idx, block_end, sep, col_modal, decimal, encoding)
        if match is not None:
            return match

    alt_match = _scan_alternate_delimiters(lines, max(header_idx + 1, 1), block_end, decimal, encoding)
    if alt_match is not None:
        return alt_match

    data_start = header_idx + 1 if has_header else header_idx
    while data_start < block_end and (
        not lines[data_start].strip() or _is_comment_line(lines[data_start])
    ):
        data_start += 1
    if has_header and data_start < block_end:
        cand_row = _trim_trailing_empty(split_line(_normalize_text(lines[data_start]), sep))
        if _is_unit_row(cand_row, col_modal or len(cand_row)):
            data_start += 1

    if col_modal == 0:
        col_modal = _compute_col_modal(
            _collect_block_rows(lines, data_start, min(block_end, data_start + 35), sep),
            decimal,
        )

    if ext == "z" or has_end_comments:
        zplot = _fallback_zplot_table(lines, data_start, block_end, sep, decimal, encoding, col_modal)
        if zplot is not None:
            return zplot

    return _fallback_positional_table(lines, data_start, block_end, sep, decimal, encoding, col_modal)


def _extract_xls_table(content: bytes, filename: str) -> _TableMatch:
    import xlrd  # noqa: PLC0415

    try:
        workbook = xlrd.open_workbook(file_contents=content, logfile=io.StringIO())
    except (xlrd.XLRDError, ValueError, OSError) as exc:
        raise ValueError(f"Falha ao ler arquivo .xls '{filename}': {exc}") from exc

    sheet_names = list(workbook.sheet_names())
    if not sheet_names:
        raise ValueError(f"O arquivo .xls '{filename}' não contém planilhas.")

    preferred = [name for name in sheet_names if name.strip().lower() == "data"]
    ordered = preferred + [name for name in sheet_names if name not in preferred]

    for name in ordered:
        sheet = workbook.sheet_by_name(name)
        rows = [
            [str(cell).strip() if not isinstance(cell, float) else repr(cell) for cell in sheet.row_values(r)]
            for r in range(sheet.nrows)
        ]
        for idx, row in enumerate(rows):
            columns = _match_columns(row)
            if columns is None:
                continue
            headers = list(row)
            data_start = idx + 1
            while data_start < len(rows) and not any(cell.strip() for cell in rows[data_start]):
                data_start += 1
            if data_start < len(rows) and _is_unit_row(rows[data_start], len(headers)):
                headers = _merge_unit_row(headers, rows[data_start])
                data_start += 1
            return _TableMatch(
                rows=rows[data_start:],
                header_index=idx,
                data_start=0,
                headers=headers,
                columns=columns,
                delimiter_label="xls",
                decimal=".",
                encoding="xls",
                column_detection="header",
            )

    raise ValueError("Cabeçalhos EIS não encontrados no arquivo .xls.")


def _frequency_factor(header: str) -> tuple[float, str]:
    normalized = _normalize_text(header)
    if re.search(r"(?<![A-Za-z])mHz(?![A-Za-z])", normalized):
        return 1e-3, "mHz"
    if re.search(r"(?<![A-Za-z])MHz(?![A-Za-z])", normalized):
        return 1e6, "MHz"
    clean = normalized.lower().replace("μ", "µ")
    if re.search(r"(?<![a-z])ghz(?![a-z])", clean):
        return 1e9, "GHz"
    if re.search(r"(?<![a-z])khz(?![a-z])", clean):
        return 1e3, "kHz"
    if re.search(r"(?<![a-z])mhz(?![a-z])", clean):
        return 1e6, "MHz"
    return 1.0, "Hz"


def _impedance_factor(header: str) -> tuple[float, str]:
    normalized = _normalize_text(header).replace("μ", "µ")
    exact_prefix = re.search(
        r"(?<![A-Za-z])([µumkKMGT])(?:Ω|[Oo][Hh][Mm])(?![A-Za-z])",
        normalized,
    )
    if exact_prefix is not None:
        prefix = exact_prefix.group(1)
        for token, factor, unit in _IMPEDANCE_PREFIX_MAP:
            if prefix == token:
                return factor, unit
    return 1.0, "Ω"


def _phase_factor(header: str) -> tuple[float, str]:
    clean = _clean_header(header)
    if "rad" in clean:
        return 180.0 / math.pi, "rad"
    return 1.0, "°"


def _is_negated_header(header: str) -> bool:
    clean = _clean_header(header)
    return bool(re.match(r"^(?:-|neg\.?\s+)", clean))


def _cell_at(row: list[str], idx: int | None) -> str:
    if idx is None or idx < 0 or idx >= len(row):
        return ""
    return row[idx].strip()


def _extract_series(table: _TableMatch, filename: str) -> tuple[
    list[float],
    list[float],
    list[float],
    list[float],
    dict[str, Any],
    bool,
    bool,
]:
    cols = table.columns
    headers = table.headers
    decimal = table.decimal
    freq_factor, src_freq_unit = _frequency_factor(headers[cols.frequency])
    has_phase_col = cols.phase is not None
    phase_factor, src_phase_unit = (
        _phase_factor(headers[cols.phase]) if cols.phase is not None else (1.0, "derived")
    )
    negate_phase = cols.phase is not None and _is_negated_header(headers[cols.phase])

    cartesian = cols.real is not None and cols.imag is not None
    if cartesian:
        assert cols.real is not None and cols.imag is not None
        real_factor, src_real_unit = _impedance_factor(headers[cols.real])
        imag_factor, src_imag_unit = _impedance_factor(headers[cols.imag])
        negate_imag = _is_negated_header(headers[cols.imag])
    else:
        assert cols.magnitude is not None and cols.phase is not None
        mag_factor, src_real_unit = _impedance_factor(headers[cols.magnitude])
        real_factor = mag_factor
        imag_factor = mag_factor
        src_imag_unit = src_real_unit
        negate_imag = False

    frequency: list[float] = []
    real: list[float] = []
    imaginary: list[float] = []
    measured_phase: list[float] = []
    n_oflo_discarded = 0
    n_non_finite_discarded = 0
    any_measured_phase = False

    for row_number, row in enumerate(table.rows[table.data_start :], start=table.data_start + 1):
        freq_tok = _cell_at(row, cols.frequency)
        if cartesian:
            req_tokens = (freq_tok, _cell_at(row, cols.real), _cell_at(row, cols.imag))
        else:
            req_tokens = (freq_tok, _cell_at(row, cols.magnitude), _cell_at(row, cols.phase))

        if not any(req_tokens):
            continue
        if any(is_overflow_token(tok) for tok in req_tokens):
            n_oflo_discarded += 1
            logger.debug("Skipping overflow EIS row %d in %s", row_number, filename)
            continue
        if any(not tok for tok in req_tokens):
            n_non_finite_discarded += 1
            logger.debug("Skipping partially empty EIS row %d in %s", row_number, filename)
            continue

        f_raw = parse_float_token(freq_tok, decimal)
        if not math.isfinite(f_raw):
            n_non_finite_discarded += 1
            continue
        f_val = f_raw * freq_factor

        if cartesian:
            assert cols.real is not None and cols.imag is not None
            re_raw = parse_float_token(req_tokens[1], decimal)
            im_raw = parse_float_token(req_tokens[2], decimal)
            if not (math.isfinite(re_raw) and math.isfinite(im_raw)):
                n_non_finite_discarded += 1
                continue
            re_val = re_raw * real_factor
            im_val = im_raw * imag_factor
            if negate_imag:
                im_val = -im_val
            phase_tok = _cell_at(row, cols.phase)
            p_raw = parse_float_token(phase_tok, decimal) if has_phase_col and phase_tok else math.nan
            if math.isfinite(p_raw):
                p_val = p_raw * phase_factor
                if negate_phase:
                    p_val = -p_val
                any_measured_phase = True
            else:
                p_val = math.degrees(math.atan2(im_val, re_val))
        else:
            mag_raw = parse_float_token(req_tokens[1], decimal)
            p_raw = parse_float_token(req_tokens[2], decimal)
            if not (math.isfinite(mag_raw) and math.isfinite(p_raw)):
                n_non_finite_discarded += 1
                continue
            mag_val = mag_raw * real_factor
            p_val = p_raw * phase_factor
            if negate_phase:
                p_val = -p_val
            any_measured_phase = True
            rad = math.radians(p_val)
            re_val = mag_val * math.cos(rad)
            im_val = mag_val * math.sin(rad)

        if not (math.isfinite(f_val) and math.isfinite(re_val) and math.isfinite(im_val) and math.isfinite(p_val)):
            n_non_finite_discarded += 1
            continue

        frequency.append(f_val)
        real.append(re_val)
        imaginary.append(im_val)
        measured_phase.append(p_val)

    unit_meta: dict[str, Any] = {
        "decimal_separator": decimal,
        "encoding": table.encoding,
        "column_detection": table.column_detection,
        "source_frequency_unit": src_freq_unit,
        "source_z_real_unit": src_real_unit,
        "source_z_imag_unit": src_imag_unit,
        "source_phase_unit": src_phase_unit,
        "mode": "cartesian" if cartesian else "polar",
        "n_oflo_discarded": n_oflo_discarded,
        "n_non_finite_discarded": n_non_finite_discarded,
    }
    return frequency, real, imaginary, measured_phase, unit_meta, negate_imag, any_measured_phase


def _maybe_invert_capacitive_imag(
    frequency: list[float],
    real: list[float],
    imaginary: list[float],
    measured_phase: list[float],
    *,
    mode: str,
    negated_by_header: bool,
    has_measured_phase: bool,
    negated_phase_header: bool,
    enabled: bool,
) -> tuple[list[float], list[float], bool, str, str | None]:
    if negated_by_header:
        return imaginary, measured_phase, True, "header", None
    if mode != "cartesian" or not enabled:
        return imaginary, measured_phase, False, "none", None

    order = sorted(range(len(frequency)), key=frequency.__getitem__)
    re_sorted = [real[idx] for idx in order]
    im_sorted = [imaginary[idx] for idx in order]
    ph_sorted = [measured_phase[idx] for idx in order]
    mag_sorted = [math.hypot(r, i) for r, i in zip(re_sorted, im_sorted, strict=True)]

    non_zero = [val for val in im_sorted if abs(val) > 0.0]
    if not non_zero:
        return imaginary, measured_phase, False, "none", None
    pos_fraction = sum(1 for val in non_zero if val > 0.0) / len(non_zero)
    if pos_fraction < 0.75 or statistics.median(im_sorted) <= 0.0:
        return imaginary, measured_phase, False, "none", None

    k = max(1, len(order) // 3)
    mag_low = statistics.median(mag_sorted[:k])
    mag_high = statistics.median(mag_sorted[-k:])
    im_low = statistics.median(abs(v) for v in im_sorted[:k])
    im_high = statistics.median(abs(v) for v in im_sorted[-k:])
    inductive_trend = mag_high > 1.05 * mag_low and im_high > 1.05 * im_low

    if has_measured_phase and not negated_phase_header:
        med_phase = statistics.median(ph_sorted)
        if med_phase > 2.0 and mag_high > 1.05 * mag_low:
            return imaginary, measured_phase, False, "none", None
        if med_phase >= -2.0 and inductive_trend:
            return imaginary, measured_phase, False, "none", None
    elif inductive_trend:
        return imaginary, measured_phase, False, "none", None

    inverted_imag = [-val for val in imaginary]
    updated_phase = (
        measured_phase
        if has_measured_phase
        else [math.degrees(math.atan2(im_v, re_v)) for re_v, im_v in zip(real, inverted_imag, strict=True)]
    )
    warning = (
        "Sinal da parte imaginária Z'' invertido automaticamente (heurística capacitiva: "
        "maioria dos valores de Z'' era positiva sem sinal '-' no cabeçalho)."
    )
    return inverted_imag, updated_phase, True, "capacitive_heuristic", warning


def _deduplicate_sorted_frequencies(
    frequency: list[float],
    real: list[float],
    imaginary: list[float],
    measured_phase: list[float],
    *,
    has_measured_phase: bool,
) -> tuple[list[float], list[float], list[float], list[float], int]:
    out_freq: list[float] = []
    out_real: list[float] = []
    out_imag: list[float] = []
    out_phase: list[float] = []

    idx = 0
    total = len(frequency)
    while idx < total:
        f_val = frequency[idx]
        end = idx + 1
        while end < total and frequency[end] == f_val:
            end += 1
        if end - idx == 1:
            out_freq.append(f_val)
            out_real.append(real[idx])
            out_imag.append(imaginary[idx])
            out_phase.append(measured_phase[idx])
        else:
            re_mean = math.fsum(real[idx:end]) / (end - idx)
            im_mean = math.fsum(imaginary[idx:end]) / (end - idx)
            out_freq.append(f_val)
            out_real.append(re_mean)
            out_imag.append(im_mean)
            if has_measured_phase:
                sin_sum = math.fsum(math.sin(math.radians(p)) for p in measured_phase[idx:end])
                cos_sum = math.fsum(math.cos(math.radians(p)) for p in measured_phase[idx:end])
                out_phase.append(math.degrees(math.atan2(sin_sum, cos_sum)))
            else:
                out_phase.append(math.degrees(math.atan2(im_mean, re_mean)))
        idx = end

    merged_count = total - len(out_freq)
    return out_freq, out_real, out_imag, out_phase, merged_count


def parse_eis_bytes(
    content: bytes,
    filename: str = "spectrum.csv",
    *,
    deduplicate_frequencies: bool = False,
    auto_invert_capacitive_imag: bool = True,
) -> dict[str, Any]:
    """Parse frequency and complex impedance columns into a normalized dataset."""
    if not content:
        raise ValueError("O arquivo está vazio.")

    clean_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    stem, ext = split_stem_and_ext(clean_name)

    if content.startswith(_OLE2_MAGIC):
        table = _extract_xls_table(content, filename)
    else:
        text, encoding = decode_bytes_safe(content)
        found = _locate_table_in_text(text, encoding, ext)
        if found is None:
            raise ValueError("Cabeçalhos de frequência e impedância (Z'/Z'' ou |Z|/Fase) não encontrados.")
        table = found

    (
        frequency,
        real,
        imaginary,
        measured_phase,
        unit_meta,
        negated_by_header,
        has_measured_phase,
    ) = _extract_series(table, filename)

    if len(frequency) < 3:
        raise ValueError("O espectro precisa de pelo menos três pontos válidos.")
    if any(value <= 0 for value in frequency):
        raise ValueError("As frequências devem ser positivas.")

    warnings: list[str] = list(table.warnings)
    order = sorted(range(len(frequency)), key=frequency.__getitem__)
    frequency = [frequency[index] for index in order]
    real = [real[index] for index in order]
    imaginary = [imaginary[index] for index in order]
    measured_phase = [measured_phase[index] for index in order]

    duplicate_frequencies_merged = 0
    if len(set(frequency)) != len(frequency):
        if not deduplicate_frequencies:
            raise ValueError("As frequências devem ser únicas.")
        (
            frequency,
            real,
            imaginary,
            measured_phase,
            duplicate_frequencies_merged,
        ) = _deduplicate_sorted_frequencies(
            frequency,
            real,
            imaginary,
            measured_phase,
            has_measured_phase=has_measured_phase,
        )
        warnings.append(
            f"Frequências duplicadas mescladas por média complexa: {duplicate_frequencies_merged} ponto(s) removido(s)."
        )

    if len(frequency) < 3:
        raise ValueError("O espectro precisa de pelo menos três pontos válidos.")

    negated_phase_header = (
        table.columns.phase is not None and _is_negated_header(table.headers[table.columns.phase])
    )
    (
        imaginary,
        measured_phase,
        imag_sign_inverted,
        imag_sign_inversion_source,
        invert_warning,
    ) = _maybe_invert_capacitive_imag(
        frequency,
        real,
        imaginary,
        measured_phase,
        mode=str(unit_meta["mode"]),
        negated_by_header=negated_by_header,
        has_measured_phase=has_measured_phase,
        negated_phase_header=negated_phase_header,
        enabled=auto_invert_capacitive_imag,
    )
    if invert_warning is not None:
        warnings.append(invert_warning)

    magnitude = [math.hypot(re_val, im_val) for re_val, im_val in zip(real, imaginary, strict=True)]
    if any(
        not math.isfinite(value)
        for series in (frequency, real, imaginary, measured_phase, magnitude)
        for value in series
    ):
        raise ValueError("Os valores normalizados excedem os limites numéricos representáveis.")

    return {
        "id": str(uuid.uuid4()),
        "name": stem or "Espectro EIS",
        "plugin_id": "eis",
        "source_file": clean_name,
        "series": [
            {"name": "frequency", "label": "Frequência", "unit": "Hz", "values": frequency},
            {"name": "z_real", "label": "Z' real", "unit": "Ω", "values": real},
            {"name": "z_imag", "label": "Z'' imaginária", "unit": "Ω", "values": imaginary},
            {"name": "magnitude", "label": "|Z|", "unit": "Ω", "values": magnitude},
            {"name": "phase", "label": "Fase", "unit": "°", "values": measured_phase},
        ],
        "outlier_mask": [False] * len(frequency),
        "metadata": {
            "parser": "eis",
            "delimiter": table.delimiter_label,
            **unit_meta,
            "imag_sign_inverted": imag_sign_inverted,
            "imag_sign_inversion_source": imag_sign_inversion_source,
            "duplicate_frequencies_merged": duplicate_frequencies_merged,
            "warnings": warnings,
            "normalized_frequency_unit": "Hz",
            "normalized_impedance_unit": "Ω",
            "normalized_phase_unit": "°",
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
