"""Lazy, dependency-light parser for tabular and legacy .xls EIS spectra."""

from __future__ import annotations

import csv
import io
import logging
import math
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("kenthy.plugins.eis.parser")

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_BINARY_MAGIC_PREFIXES = (
    b"\x89PNG\r\n\x1a\n",
    b"%PDF-",
    b"\xff\xd8\xff",
    b"GIF8",
    b"PK\x03\x04",
)

_UNIT_TOKEN_RE = re.compile(r"^[\(\[][^\]\)]{1,18}[\)\]]$|^/\s*[A-Za-zµμΩΩ°%]+$")
_UNIT_CELL_RE = re.compile(
    r"^[\(\[]?\s*(?:[µuμmMkKG]?(?:hz|ohm|ω|Ω)|deg(?:rees?)?|rad(?:ians?)?|°)\s*[\)\]]?$",
    re.IGNORECASE,
)
_RE_NUM_DOT = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_RE_NUM_COMMA = re.compile(r"^[+-]?(?:\d+(?:,\d+)?|,\d+)(?:[eE][+-]?\d+)?$")
_RE_THOUSAND_BR = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+,\d+(?:[eE][+-]?\d+)?$")
_RE_THOUSAND_US = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+\.\d+(?:[eE][+-]?\d+)?$")
_RE_INT_BR_THOUSAND = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+$")
_RE_INT_US_THOUSAND = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+$")
_FORTRAN_EXP_RE = re.compile(r"(\d)[dD]([+-]?\d+)$")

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
    return re.sub(r"^[#%!]+\s*", "", text).strip()


def _strip_comment_prefix(line: str) -> str:
    return re.sub(r"^\s*[#%!]+", "", line).strip()


def _decode_bytes(content: bytes) -> str:
    if not content:
        raise ValueError("O arquivo está vazio.")
    if any(content.startswith(prefix) for prefix in _BINARY_MAGIC_PREFIXES):
        raise ValueError("Arquivo binário não suportado como tabela de texto EIS.")

    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    if content.startswith(b"\xef\xbb\xbf"):
        return content.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")

    sample = content[: min(2048, len(content))]
    if sample.count(b"\x00") / max(1, len(sample)) > 0.20:
        encoding = (
            "utf-16-le" if sample[1::2].count(b"\x00") >= sample[0::2].count(b"\x00") else "utf-16-be"
        )
        try:
            return content.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeError as exc:
            logger.debug("BOM-less UTF-16 decode (%s) failed: %s", encoding, exc)

    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            return content.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeError:
            continue
    raise ValueError("Não foi possível decodificar o arquivo.")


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


def _merge_header_unit_tokens(tokens: list[str]) -> list[str]:
    merged: list[str] = []
    for token in tokens:
        clean = token.strip()
        if not clean:
            continue
        if merged and _UNIT_TOKEN_RE.match(clean):
            merged[-1] = f"{merged[-1]} {clean}"
        else:
            merged.append(clean)
    return merged


def _split_line(line: str, delimiter: str | None) -> list[str]:
    normalized = _normalize_text(line)
    if delimiter is None:
        return [tok for tok in re.split(r"\s+", normalized.strip()) if tok]
    if delimiter == r"\s{2,}":
        return [tok.strip() for tok in re.split(r"\s{2,}", normalized.strip()) if tok.strip()]
    try:
        tokens = next(csv.reader([normalized], delimiter=delimiter, skipinitialspace=True))
    except csv.Error:
        tokens = normalized.split(delimiter)
    return [tok.strip() for tok in tokens]


def _is_unit_row(row: list[str], min_cols: int) -> bool:
    non_empty = [cell.strip() for cell in row if cell.strip()]
    if len(non_empty) < min(2, min_cols):
        return False
    hits = sum(1 for cell in non_empty if _UNIT_CELL_RE.match(_normalize_text(cell)))
    return hits >= max(2, len(non_empty) // 2)


def _build_table_match(
    rows: list[list[str]],
    header_index: int,
    headers: list[str],
    columns: _ColumnMap,
    delimiter_label: str,
) -> _TableMatch:
    data_start = header_index + 1
    combined = list(headers)
    if data_start < len(rows) and _is_unit_row(rows[data_start], len(headers)):
        unit_row = rows[data_start]
        combined = [
            f"{header} ({unit_row[idx].strip().strip('()[]')})"
            if idx < len(unit_row) and unit_row[idx].strip()
            else header
            for idx, header in enumerate(headers)
        ]
        data_start += 1
    return _TableMatch(
        rows=rows,
        header_index=header_index,
        data_start=data_start,
        headers=combined,
        columns=columns,
        delimiter_label=delimiter_label,
    )


def _split_data_rows(
    lines: list[str],
    start_idx: int,
    delimiter: str | None,
    expected_cols: int,
) -> list[list[str]]:
    out: list[list[str]] = []
    for line in lines[start_idx:]:
        tokens = _split_line(line, delimiter)
        if delimiter == r"\s{2,}" and len(tokens) < expected_cols:
            ws_tokens = _split_line(line, None)
            if len(ws_tokens) >= expected_cols:
                tokens = ws_tokens
        out.append(tokens)
    return out


def _locate_table_in_text(text: str) -> _TableMatch | None:
    lines = [line for line in text.splitlines() if line.strip()]
    delimiters: tuple[str | None, ...] = ("\t", ";", ",", "|", r"\s{2,}", None)
    for line_idx, raw_line in enumerate(lines):
        candidate_line = _strip_comment_prefix(raw_line)
        if not candidate_line:
            continue
        for delimiter in delimiters:
            raw_tokens = _split_line(candidate_line, delimiter)
            if len(raw_tokens) < 3:
                continue
            headers = (
                _merge_header_unit_tokens(raw_tokens)
                if delimiter in (None, r"\s{2,}")
                else raw_tokens
            )
            if len(headers) < 3:
                continue
            columns = _match_columns(headers)
            if columns is None:
                continue
            rows_before = [
                headers if idx == line_idx else _split_line(line, delimiter)
                for idx, line in enumerate(lines[: line_idx + 1])
            ]
            # Preserve unit row merging if immediately following line is a unit row
            next_idx = line_idx + 1
            unit_tokens: list[str] = []
            if next_idx < len(lines):
                cand_unit = _split_line(_strip_comment_prefix(lines[next_idx]), delimiter)
                if delimiter == r"\s{2,}" and len(cand_unit) < len(headers):
                    ws_unit = _split_line(_strip_comment_prefix(lines[next_idx]), None)
                    if len(ws_unit) >= len(headers):
                        cand_unit = ws_unit
                if _is_unit_row(cand_unit, len(headers)):
                    unit_tokens = cand_unit
            all_rows = rows_before
            if unit_tokens:
                all_rows.append(unit_tokens)
                data_lines_start = line_idx + 2
            else:
                data_lines_start = line_idx + 1
            data_rows = _split_data_rows(lines, data_lines_start, delimiter, len(headers))
            all_rows.extend(data_rows)
            label = "whitespace" if delimiter in (None, r"\s{2,}") else delimiter
            return _build_table_match(all_rows, line_idx, headers, columns, label)
    return None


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
            if columns is not None:
                return _build_table_match(rows, idx, row, columns, "xls")

    raise ValueError("Cabeçalhos EIS não encontrados no arquivo .xls.")


def _clean_number_token(value: str) -> str:
    token = _normalize_text(value).strip().strip('"').strip("'").replace(" ", "")
    return _FORTRAN_EXP_RE.sub(r"\1e\2", token)


def _detect_decimal_separator(rows: list[list[str]], indices: list[int], delimiter: str) -> str:
    comma_votes = 0
    dot_votes = 0
    for row in rows[:80]:
        for idx in indices:
            if idx >= len(row):
                continue
            token = _clean_number_token(row[idx])
            if not token:
                continue
            if _RE_THOUSAND_BR.match(token):
                comma_votes += 3
            elif _RE_THOUSAND_US.match(token):
                dot_votes += 3
            elif "," in token and "." not in token and _RE_NUM_COMMA.match(token):
                comma_votes += 1
            elif "." in token and "," not in token and _RE_NUM_DOT.match(token):
                dot_votes += 1
    if comma_votes > dot_votes:
        return ","
    if dot_votes > comma_votes:
        return "."
    return "," if delimiter == ";" else "."


def _parse_float(value: str, decimal: str) -> float:
    token = _clean_number_token(value)
    if not token:
        raise ValueError("Célula numérica vazia.")
    if decimal == ",":
        if _RE_THOUSAND_BR.match(token) or _RE_INT_BR_THOUSAND.match(token):
            token = token.replace(".", "").replace(",", ".")
        elif "," in token and "." not in token:
            token = token.replace(",", ".")
    else:
        if _RE_THOUSAND_US.match(token) or _RE_INT_US_THOUSAND.match(token):
            token = token.replace(",", "")
        elif "," in token and "." not in token:
            token = token.replace(",", ".")
    result = float(token)
    if not math.isfinite(result):
        raise ValueError("O arquivo contém valores não finitos.")
    return result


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
        r"(?<![A-Za-z])([µumkMG])(?:Ω|ohm)(?![A-Za-z])",
        normalized,
        flags=re.IGNORECASE,
    )
    if exact_prefix is not None:
        prefix = exact_prefix.group(1)
        if prefix == "M":
            return 1e6, "MΩ"
        if prefix == "m":
            return 1e-3, "mΩ"
        if prefix in ("G", "g"):
            return 1e9, "GΩ"
        if prefix in ("k", "K"):
            return 1e3, "kΩ"
        if prefix in ("µ", "u"):
            return 1e-6, "µΩ"
    return 1.0, "Ω"


def _phase_factor(header: str) -> tuple[float, str]:
    clean = _clean_header(header)
    if "rad" in clean:
        return 180.0 / math.pi, "rad"
    return 1.0, "°"


def _is_negated_header(header: str) -> bool:
    clean = _clean_header(header)
    return bool(re.match(r"^(?:-|neg\.?\s+)", clean))


def _extract_series(table: _TableMatch, filename: str) -> tuple[
    list[float], list[float], list[float], list[float], dict[str, str]
]:
    cols = table.columns
    headers = table.headers
    freq_factor, src_freq_unit = _frequency_factor(headers[cols.frequency])
    phase_factor, src_phase_unit = (
        _phase_factor(headers[cols.phase]) if cols.phase is not None else (1.0, "derived")
    )
    negate_phase = cols.phase is not None and _is_negated_header(headers[cols.phase])

    data_rows = table.rows[table.data_start :]
    sample_indices = [
        idx for idx in (cols.frequency, cols.real, cols.imag, cols.magnitude, cols.phase) if idx is not None
    ]
    decimal = _detect_decimal_separator(data_rows, sample_indices, table.delimiter_label)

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

    for row_number, row in enumerate(data_rows, start=table.data_start + 1):
        try:
            f_val = _parse_float(row[cols.frequency], decimal) * freq_factor
            if cartesian:
                assert cols.real is not None and cols.imag is not None
                re_val = _parse_float(row[cols.real], decimal) * real_factor
                im_val = _parse_float(row[cols.imag], decimal) * imag_factor
                if negate_imag:
                    im_val = -im_val
                if cols.phase is not None:
                    try:
                        p_val = _parse_float(row[cols.phase], decimal) * phase_factor
                        if negate_phase:
                            p_val = -p_val
                    except (IndexError, ValueError):
                        p_val = math.degrees(math.atan2(im_val, re_val))
                else:
                    p_val = math.degrees(math.atan2(im_val, re_val))
            else:
                assert cols.magnitude is not None and cols.phase is not None
                mag_val = _parse_float(row[cols.magnitude], decimal) * real_factor
                p_val = _parse_float(row[cols.phase], decimal) * phase_factor
                if negate_phase:
                    p_val = -p_val
                rad = math.radians(p_val)
                re_val = mag_val * math.cos(rad)
                im_val = mag_val * math.sin(rad)
        except (IndexError, ValueError):
            logger.debug("Skipping non-numeric EIS row %d in %s", row_number, filename)
            continue

        frequency.append(f_val)
        real.append(re_val)
        imaginary.append(im_val)
        measured_phase.append(p_val)

    unit_meta = {
        "decimal_separator": decimal,
        "source_frequency_unit": src_freq_unit,
        "source_z_real_unit": src_real_unit,
        "source_z_imag_unit": src_imag_unit,
        "source_phase_unit": src_phase_unit,
        "mode": "cartesian" if cartesian else "polar",
    }
    return frequency, real, imaginary, measured_phase, unit_meta


def parse_eis_bytes(content: bytes, filename: str = "spectrum.csv") -> dict[str, Any]:
    """Parse frequency and complex impedance columns into a normalized dataset."""
    if not content:
        raise ValueError("O arquivo está vazio.")

    if content.startswith(_OLE2_MAGIC):
        table = _extract_xls_table(content, filename)
    else:
        text = _decode_bytes(content)
        found = _locate_table_in_text(text)
        if found is None:
            raise ValueError("Cabeçalhos de frequência e impedância (Z'/Z'' ou |Z|/Fase) não encontrados.")
        table = found

    frequency, real, imaginary, measured_phase, unit_meta = _extract_series(table, filename)

    if len(frequency) < 3:
        raise ValueError("O espectro precisa de pelo menos três pontos válidos.")
    if any(value <= 0 for value in frequency):
        raise ValueError("As frequências devem ser positivas.")
    if len(set(frequency)) != len(frequency):
        raise ValueError("As frequências devem ser únicas.")

    order = sorted(range(len(frequency)), key=frequency.__getitem__)
    frequency = [frequency[index] for index in order]
    real = [real[index] for index in order]
    imaginary = [imaginary[index] for index in order]
    measured_phase = [measured_phase[index] for index in order]
    magnitude = [math.hypot(re_val, im_val) for re_val, im_val in zip(real, imaginary, strict=True)]
    if any(
        not math.isfinite(value)
        for series in (frequency, real, imaginary, measured_phase, magnitude)
        for value in series
    ):
        raise ValueError("Os valores normalizados excedem os limites numéricos representáveis.")

    clean_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    return {
        "id": str(uuid.uuid4()),
        "name": clean_name.rsplit(".", 1)[0] or "Espectro EIS",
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
            "normalized_frequency_unit": "Hz",
            "normalized_impedance_unit": "Ω",
            "normalized_phase_unit": "°",
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
