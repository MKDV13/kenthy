"""Lazy, dependency-light parser for tabular EIS spectra."""

from __future__ import annotations

import csv
import logging
import math
import re
import uuid
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("kenthy.plugins.eis.parser")

_FREQUENCY_HEADERS = ("frequency", "freq", "frequência", "frequencia")
_REAL_HEADERS = ("zreal", "zre", "z'", "z′", "real impedance", "impedance real", "re(z)", "real(z)")
_IMAG_HEADERS = ("zimag", "zim", "z''", "z″", "imaginary impedance", "impedance imag", "im(z)", "imag(z)")
_PHASE_HEADERS = ("phase", "fase", "angle", "theta", "θ")


def _clean(value: str) -> str:
    return value.replace("\ufeff", "").replace("\xa0", " ").strip().lower()


def _find_column(headers: list[str], candidates: tuple[str, ...]) -> int | None:
    for index, header in enumerate(headers):
        clean = _clean(header)
        if candidates == _REAL_HEADERS:
            if re.search(r"z\s*(?:'(?!')|′(?![′″]))", clean):
                return index
            if any(word in clean for word in ("zreal", "zre", "real impedance", "impedance real", "re(z)", "real(z)")):
                return index
            continue
        if candidates == _IMAG_HEADERS:
            if re.search(r"z\s*(?:''|″|′′)", clean):
                return index
            if any(word in clean for word in ("zimag", "zim", "imaginary impedance", "impedance imag", "im(z)", "imag(z)")):
                return index
            continue
        if any(candidate in clean for candidate in candidates):
            return index
        if candidates == _FREQUENCY_HEADERS and re.match(r"^f\s*[\[(]", clean):
            return index
    return None


def _delimiter_for(text: str) -> str | None:
    sample = "\n".join(line for line in text.splitlines() if line.strip())[:4096]
    for line in sample.splitlines():
        for delimiter in (";", "\t", "|", ","):
            if line.count(delimiter) < 2:
                continue
            headers = _split_row(line, delimiter)
            if (
                _find_column(headers, _FREQUENCY_HEADERS) is not None
                and _find_column(headers, _REAL_HEADERS) is not None
                and _find_column(headers, _IMAG_HEADERS) is not None
            ):
                return delimiter
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    first = next(iter(sample.splitlines()), "")
    counts = {delimiter: first.count(delimiter) for delimiter in (";", "\t", "|", ",")}
    candidate = max(counts, key=counts.get)
    if counts[candidate]:
        return candidate
    return None


def _split_row(line: str, delimiter: str | None) -> list[str]:
    if delimiter is None:
        return re.split(r"\s+", line.strip())
    return next(csv.reader([line], delimiter=delimiter, skipinitialspace=True))


def _number(value: str, decimal_comma: bool) -> float:
    token = value.strip().replace("−", "-").replace("\u00a0", "")
    if decimal_comma:
        token = token.replace(".", "").replace(",", ".") if "," in token else token
    elif "," in token and "." not in token:
        token = token.replace(",", ".")
    result = float(token)
    if not math.isfinite(result):
        raise ValueError("O arquivo contém valores não finitos.")
    return result


def _frequency_factor(header: str) -> tuple[float, str]:
    if re.search(r"\bmHz\b", header):
        return 1e-3, "mHz"
    clean = _clean(header).replace("μ", "µ")
    if re.search(r"\bkhz\b", clean):
        return 1e3, "kHz"
    if re.search(r"\bmhz\b", clean):
        return 1e6, "MHz"
    return 1.0, "Hz"


def _impedance_factor(header: str) -> tuple[float, str]:
    milli_or_mega = re.search(
        r"(?<![A-Za-z])([mM])(?:Ω|ohm)(?![A-Za-z])", header, re.IGNORECASE
    )
    if milli_or_mega is not None:
        if milli_or_mega.group(1) == "M":
            return 1e6, "MΩ"
        return 1e-3, "mΩ"
    clean = _clean(header).replace("μ", "µ").replace("ω", "ohm").replace("Ω", "ohm")
    for unit, factor in (("kohm", 1e3), ("mohm", 1e-3), ("µohm", 1e-6), ("uohm", 1e-6)):
        if unit in clean:
            return factor, unit.replace("u", "µ")
    return 1.0, "Ω"


def _phase_factor(header: str) -> tuple[float, str]:
    clean = _clean(header)
    if "rad" in clean:
        return 180.0 / math.pi, "rad"
    return 1.0, "°"


def _decode(content: bytes) -> str:
    if not content:
        raise ValueError("O arquivo está vazio.")
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeError:
            continue
    raise ValueError("Não foi possível decodificar o arquivo.")


def parse_eis_bytes(content: bytes, filename: str = "spectrum.csv") -> dict[str, Any]:
    """Parse frequency and complex impedance columns into a normalized dataset."""
    text = _decode(content)
    delimiter = _delimiter_for(text)
    rows = [_split_row(line, delimiter) for line in text.splitlines() if line.strip()]
    header_index = next(
        (
            index
            for index, row in enumerate(rows)
            if _find_column(row, _FREQUENCY_HEADERS) is not None
            and _find_column(row, _REAL_HEADERS) is not None
            and _find_column(row, _IMAG_HEADERS) is not None
        ),
        None,
    )
    if header_index is None:
        raise ValueError("Cabeçalhos de frequência, Z' e Z'' não encontrados.")

    headers = rows[header_index]
    frequency_index = _find_column(headers, _FREQUENCY_HEADERS)
    real_index = _find_column(headers, _REAL_HEADERS)
    imag_index = _find_column(headers, _IMAG_HEADERS)
    phase_index = _find_column(headers, _PHASE_HEADERS)
    if frequency_index is None or real_index is None or imag_index is None:
        raise ValueError("Colunas de frequência e impedância inválidas.")

    frequency_factor, source_frequency_unit = _frequency_factor(headers[frequency_index])
    real_factor, source_real_unit = _impedance_factor(headers[real_index])
    imag_factor, source_imag_unit = _impedance_factor(headers[imag_index])
    phase_factor, source_phase_unit = (
        _phase_factor(headers[phase_index]) if phase_index is not None else (1.0, "derived")
    )
    decimal_comma = delimiter == ";"
    frequency: list[float] = []
    real: list[float] = []
    imaginary: list[float] = []
    measured_phase: list[float] = []
    negative_imaginary = _clean(headers[imag_index]).lstrip().startswith("-")

    for row_number, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        try:
            f_value = _number(row[frequency_index], decimal_comma) * frequency_factor
            re_value = _number(row[real_index], decimal_comma) * real_factor
            im_value = _number(row[imag_index], decimal_comma) * imag_factor
            if negative_imaginary:
                im_value = -im_value
            phase_value = (
                _number(row[phase_index], decimal_comma) * phase_factor
                if phase_index is not None
                else math.degrees(math.atan2(im_value, re_value))
            )
        except (IndexError, ValueError):
            logger.debug("Skipping non-numeric EIS row %d in %s", row_number, filename)
            continue
        frequency.append(f_value)
        real.append(re_value)
        imaginary.append(im_value)
        measured_phase.append(phase_value)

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
    magnitude = [math.hypot(re_value, im_value) for re_value, im_value in zip(real, imaginary, strict=True)]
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
            "delimiter": delimiter or "whitespace",
            "source_frequency_unit": source_frequency_unit,
            "source_z_real_unit": source_real_unit,
            "source_z_imag_unit": source_imag_unit,
            "source_phase_unit": source_phase_unit,
            "normalized_frequency_unit": "Hz",
            "normalized_impedance_unit": "Ω",
            "normalized_phase_unit": "°",
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
