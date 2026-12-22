"""Lazy tabular parser for chronoamperometry time-current(-voltage) series."""

from __future__ import annotations

import importlib
import io
import logging
import math
import re
import threading
import uuid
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

logger = logging.getLogger("kenthy.plugins.i_t.parser")
_DEPENDENCY_LOCK = threading.Lock()
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

_COMMENT_PREFIX_RE = re.compile(r"^\s*(?://|[#!])+\s*")
_TIME_HEADERS = ("time stamp", "timestamp", "elapsed", "tempo", "time")
_CURRENT_HEADERS = (
    "current density",
    "measure current",
    "amperage",
    "corrente",
    "current",
    "smu1_i",
    "draini",
    "imeas",
    "curr",
    "corr",
)
_VOLTAGE_HEADERS = (
    "source voltage",
    "potential",
    "potencial",
    "tensão",
    "tensao",
    "voltage",
    "smu1_v",
    "drainv",
    "anodev",
    "vbias",
    "bias",
    "ewe",
    "vdc",
)
_TIME_EXACT = frozenset({"t", "sec"})
_CURRENT_EXACT = frozenset({"i"})
_VOLTAGE_EXACT = frozenset({"v", "e", "u"})
_TIME_SYMBOL_RE = re.compile(r"^t\s*[\[(/]")
_CURRENT_SYMBOL_RE = re.compile(r"^i\s*[\[(/]")
_VOLTAGE_SYMBOL_RE = re.compile(r"^[ve]\s*[\[(/]")
_UNIT_CELL_RE = re.compile(
    r"^[\(\[]?\s*(?:ms|msec|µs|μs|us|usec|s|sec|min|h|hr|hrs|"
    r"[mµuμnpf]?a|[mµuμk]?v)\s*[\)\]]?$",
    re.IGNORECASE,
)


def prepare_parse_dependencies() -> None:
    """Load numerical dependencies before executor-thread dispatch."""
    with _DEPENDENCY_LOCK:
        importlib.import_module("numpy")


def _clean_header(value: str) -> str:
    cleaned = value.replace("\ufeff", "").replace("\xa0", " ").replace("\u200b", "")
    cleaned = _COMMENT_PREFIX_RE.sub("", cleaned)
    return cleaned.strip().strip('"').strip("'").lower()


def _header_base_token(clean: str) -> str:
    return re.split(r"[\s\[(/]", clean, maxsplit=1)[0].strip()


def _matches_role(clean: str, role: str) -> bool:
    if not clean:
        return False
    base = _header_base_token(clean)
    if role == "time":
        return (
            any(word in clean for word in _TIME_HEADERS)
            or base in _TIME_EXACT
            or bool(_TIME_SYMBOL_RE.match(clean))
        )
    if role == "current":
        return (
            any(word in clean for word in _CURRENT_HEADERS)
            or base in _CURRENT_EXACT
            or bool(_CURRENT_SYMBOL_RE.match(clean))
        )
    if role == "voltage":
        return (
            any(word in clean for word in _VOLTAGE_HEADERS)
            or base in _VOLTAGE_EXACT
            or bool(_VOLTAGE_SYMBOL_RE.match(clean))
        )
    return False


def _find_column(
    headers: list[str],
    role: str,
    exclude: set[int] | None = None,
) -> int | None:
    blocked = exclude or set()
    for idx, header in enumerate(headers):
        if idx in blocked:
            continue
        if _matches_role(_clean_header(header), role):
            return idx
    return None


def _match_columns(headers: list[str]) -> tuple[int, int, int | None] | None:
    time_idx = _find_column(headers, "time")
    if time_idx is None:
        return None
    current_idx = _find_column(headers, "current", {time_idx})
    if current_idx is None:
        return None
    voltage_idx = _find_column(headers, "voltage", {time_idx, current_idx})
    return time_idx, current_idx, voltage_idx


def _is_unit_row(tokens: list[str]) -> bool:
    non_empty = [tok.strip() for tok in tokens if tok.strip()]
    if len(non_empty) < 2:
        return False
    hits = sum(1 for tok in non_empty if _UNIT_CELL_RE.match(tok))
    return hits >= max(2, (len(non_empty) + 1) // 2)


def _merge_unit_row(headers: list[str], unit_row: list[str]) -> list[str]:
    merged: list[str] = []
    for idx, hdr in enumerate(headers):
        unit = unit_row[idx].strip().strip("()[]") if idx < len(unit_row) else ""
        if unit and _UNIT_CELL_RE.match(unit) and unit.lower() not in hdr.lower():
            merged.append(f"{hdr} ({unit})".strip())
        else:
            merged.append(hdr)
    return merged


def _time_factor(header: str) -> tuple[float, str]:
    clean = _clean_header(header).replace("μ", "µ")
    if re.search(r"(?<![a-z])(?:ms|msec|milliseconds?)(?![a-z])", clean):
        return 1e-3, "ms"
    if re.search(r"(?<![a-z])(?:µs|us|usec|microseconds?)(?![a-z])", clean):
        return 1e-6, "µs"
    if re.search(r"(?<![a-z])(?:min|minutes?)(?![a-z])", clean):
        return 60.0, "min"
    if re.search(r"(?<![a-z])(?:h|hr|hrs|hours?)(?![a-z])", clean):
        return 3600.0, "h"
    return 1.0, "s"


def _current_factor(header: str) -> tuple[float, str]:
    clean = _clean_header(header).replace("μ", "µ")
    for pattern, factor, canonical in (
        (r"(?<![a-z])ma(?![a-z])", 1e-3, "mA"),
        (r"(?<![a-z])(?:µa|ua)(?![a-z])", 1e-6, "µA"),
        (r"(?<![a-z])na(?![a-z])", 1e-9, "nA"),
        (r"(?<![a-z])pa(?![a-z])", 1e-12, "pA"),
        (r"(?<![a-z])fa(?![a-z])", 1e-15, "fA"),
    ):
        if re.search(pattern, clean):
            return factor, canonical
    return 1.0, "A"


def _voltage_factor(header: str) -> tuple[float, str]:
    clean = _clean_header(header).replace("μ", "µ")
    if re.search(r"(?<![a-z])mv(?![a-z])", clean):
        return 1e-3, "mV"
    if re.search(r"(?<![a-z])(?:µv|uv)(?![a-z])", clean):
        return 1e-6, "µV"
    if re.search(r"(?<![a-z])kv(?![a-z])", clean):
        return 1e3, "kV"
    return 1.0, "V"


def _split_header_line(line: str, sep: str) -> list[str]:
    stripped = _COMMENT_PREFIX_RE.sub("", line) if line.lstrip().startswith(("#", "!", "//")) else line
    tokens = split_line(stripped, sep)
    if len(tokens) > 1 and tokens[-1] == "":
        tokens = tokens[:-1]
    return tokens


def _align_headers(headers: list[str], data_cols: int) -> list[str]:
    if data_cols > 0 and len(headers) > data_cols:
        merged = merge_header_unit_tokens(headers, data_cols)
        if merged is not None:
            return merged
    merged_free = merge_header_unit_tokens(headers)
    return merged_free if merged_free is not None else headers


def _cell_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return repr(value)
    return str(value).strip()


def _extract_xls_rows(
    content: bytes,
    filename: str,
) -> tuple[list[str], list[list[str]], tuple[int, int, int | None]]:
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
            [_cell_str(cell) for cell in sheet.row_values(r)]
            for r in range(sheet.nrows)
        ]
        for idx, row in enumerate(rows):
            columns = _match_columns(row)
            if columns is None:
                continue
            headers = list(row)
            data_start = idx + 1
            while data_start < len(rows) and not any(tok.strip() for tok in rows[data_start]):
                data_start += 1
            if data_start < len(rows) and _is_unit_row(rows[data_start]):
                headers = _merge_unit_row(headers, rows[data_start])
                data_start += 1
            return headers, rows[data_start:], columns

    raise ValueError("Cabeçalhos de tempo e corrente não encontrados no arquivo .xls.")


def _extract_text_rows(
    content: bytes,
) -> tuple[list[str], list[list[str]], tuple[int, int, int | None], str, str, str]:
    text, encoding = decode_bytes_safe(content)
    lines = text.splitlines()
    if not any(line.strip() for line in lines):
        raise ValueError("O arquivo está vazio.")

    sep, decimal, header_idx, has_header, end_idx = detect_dialect_and_block(lines)
    block_slice_end = end_idx if end_idx is not None else len(lines)

    candidate_indices: list[int] = []
    if has_header and 0 <= header_idx < len(lines):
        candidate_indices.append(header_idx)
    for idx in range(min(header_idx, len(lines) - 1), -1, -1):
        if idx not in candidate_indices and lines[idx].strip():
            candidate_indices.append(idx)

    resolved_idx: int | None = None
    resolved_headers: list[str] = []
    resolved_cols: tuple[int, int, int | None] | None = None
    for idx in candidate_indices:
        raw_tokens = _split_header_line(lines[idx], sep)
        if len(raw_tokens) < 2:
            continue
        if _is_unit_row(raw_tokens):
            continue
        data_probe_idx = idx + 1
        while data_probe_idx < block_slice_end and not lines[data_probe_idx].strip():
            data_probe_idx += 1
        if data_probe_idx < block_slice_end:
            probe_tokens = _split_header_line(lines[data_probe_idx], sep)
            if _is_unit_row(probe_tokens):
                raw_tokens = _merge_unit_row(raw_tokens, probe_tokens)
                data_probe_idx += 1
                while data_probe_idx < block_slice_end and not lines[data_probe_idx].strip():
                    data_probe_idx += 1
            data_cols = len(split_line(lines[data_probe_idx], sep)) if data_probe_idx < block_slice_end else len(raw_tokens)
        else:
            data_cols = len(raw_tokens)

        aligned = _align_headers(raw_tokens, data_cols)
        cols = _match_columns(aligned)
        if cols is not None:
            resolved_idx = idx
            resolved_headers = aligned
            resolved_cols = cols
            break

    if resolved_idx is None or resolved_cols is None:
        raise ValueError("Cabeçalhos de tempo e corrente não encontrados.")

    data_start = resolved_idx + 1
    while data_start < block_slice_end and not lines[data_start].strip():
        data_start += 1
    if data_start < block_slice_end and _is_unit_row(_split_header_line(lines[data_start], sep)):
        data_start += 1

    data_rows = [
        split_line(line, sep)
        for line in lines[data_start:block_slice_end]
        if line.strip() and not line.lstrip().startswith(("#", "!", "//"))
    ]
    delimiter_label = "whitespace" if sep == r"\s+" else sep
    return resolved_headers, data_rows, resolved_cols, delimiter_label, decimal, encoding


def parse_time_current_bytes(
    content: bytes,
    filename: str = "chronoamperometry.csv",
) -> dict[str, Any]:
    """Parse delimited or binary .xls time-current data into the ScientificDataset shape."""
    prepare_parse_dependencies()
    if not content:
        raise ValueError("O arquivo está vazio.")

    if content.startswith(_OLE2_MAGIC):
        headers, data_rows, (time_idx, current_idx, voltage_idx) = _extract_xls_rows(
            content, filename
        )
        delimiter_label = "xls"
        decimal = "."
        encoding = "xls"
    else:
        (
            headers,
            data_rows,
            (time_idx, current_idx, voltage_idx),
            delimiter_label,
            decimal,
            encoding,
        ) = _extract_text_rows(content)

    time_factor, source_time_unit = _time_factor(headers[time_idx])
    current_factor, source_current_unit = _current_factor(headers[current_idx])
    voltage_factor, source_voltage_unit = (
        _voltage_factor(headers[voltage_idx]) if voltage_idx is not None else (1.0, "V")
    )

    times: list[float] = []
    currents: list[float] = []
    voltages: list[float] = []
    voltage_all_finite = voltage_idx is not None
    t0_bruto: float | None = None
    n_oflo_discarded = 0
    n_non_finite_discarded = 0

    for row_idx, row in enumerate(data_rows, start=1):
        time_tok = row[time_idx].strip() if time_idx < len(row) else ""
        current_tok = row[current_idx].strip() if current_idx < len(row) else ""
        voltage_tok = (
            row[voltage_idx].strip()
            if voltage_idx is not None and voltage_idx < len(row)
            else ""
        )
        if not time_tok and not current_tok and not voltage_tok:
            continue

        t_raw = parse_float_token(time_tok, decimal)
        if math.isfinite(t_raw):
            t_scaled_probe = t_raw * time_factor
            if math.isfinite(t_scaled_probe) and t0_bruto is None:
                t0_bruto = t_scaled_probe

        if is_overflow_token(time_tok) or is_overflow_token(current_tok):
            n_oflo_discarded += 1
            logger.debug("Skipping overflow chronoamperometry row %d in %s", row_idx, filename)
            continue

        i_raw = parse_float_token(current_tok, decimal)
        if not math.isfinite(t_raw) or not math.isfinite(i_raw):
            n_non_finite_discarded += 1
            logger.debug("Skipping non-finite chronoamperometry row %d in %s", row_idx, filename)
            continue

        t_s = t_raw * time_factor
        i_a = i_raw * current_factor
        if not (math.isfinite(t_s) and math.isfinite(i_a)):
            n_non_finite_discarded += 1
            continue

        times.append(t_s)
        currents.append(i_a)
        if voltage_idx is not None and voltage_all_finite:
            v_raw = parse_float_token(voltage_tok, decimal)
            v_val = v_raw * voltage_factor
            if math.isfinite(v_val):
                voltages.append(v_val)
            else:
                voltage_all_finite = False

    if len(times) < 3:
        raise ValueError("A série precisa de pelo menos três pontos válidos.")
    if any(right <= left for left, right in zip(times, times[1:], strict=False)):
        raise ValueError("Os tempos devem ser estritamente crescentes.")

    clean_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    stem, _ = split_stem_and_ext(clean_name) if clean_name else ("", "")
    dataset_name = stem or "Série i(t)"

    series: list[dict[str, Any]] = [
        {"name": "time", "label": "Tempo", "unit": "s", "values": times},
        {"name": "current", "label": "Corrente", "unit": "A", "values": currents},
    ]
    metadata: dict[str, Any] = {
        "parser": "i_t",
        "delimiter": delimiter_label,
        "decimal": decimal,
        "encoding": encoding,
        "source_time_unit": source_time_unit,
        "source_current_unit": source_current_unit,
        "normalized_time_unit": "s",
        "normalized_current_unit": "A",
        "t0_bruto": t0_bruto,
        "n_oflo_discarded": n_oflo_discarded,
        "n_non_finite_discarded": n_non_finite_discarded,
    }
    if voltage_idx is not None and voltage_all_finite and len(voltages) == len(times):
        series.append({"name": "voltage", "label": "Tensão", "unit": "V", "values": voltages})
        metadata["source_voltage_unit"] = source_voltage_unit
        metadata["normalized_voltage_unit"] = "V"

    return {
        "id": str(uuid.uuid4()),
        "name": dataset_name,
        "plugin_id": "i_t",
        "source_file": clean_name,
        "series": series,
        "outlier_mask": [False] * len(times),
        "metadata": metadata,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
