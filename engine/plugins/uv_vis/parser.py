"""Lazy parser for tabular UV-Vis spectra."""

from __future__ import annotations

import csv
import importlib
import logging
import math
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("kenthy.plugins.uv_vis.parser")
_DEPENDENCY_LOCK = threading.Lock()
_WAVELENGTH_WORDS = ("wavelength", "lambda", "comprimento de onda", "nm")
_ABSORBANCE_WORDS = ("absorbance", "absorbancia", "absorbância", "abs")
_TRANSMITTANCE_WORDS = ("transmittance", "transmitancia", "transmitância", "trans")


def prepare_parse_dependencies() -> None:
    """Load numerical dependencies on the RPC reader thread before worker dispatch."""
    with _DEPENDENCY_LOCK:
        importlib.import_module("numpy")


def _delimiter_for(text: str) -> str | None:
    sample = "\n".join(line for line in text.splitlines() if line.strip())[:4096]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        lines = sample.splitlines()
        first = lines[0] if lines else ""
        counts = {delimiter: first.count(delimiter) for delimiter in (",", ";", "\t", "|")}
        candidate = max(counts, key=counts.get)
        return candidate if counts[candidate] > 0 else None


def _split_row(line: str, delimiter: str | None) -> list[str]:
    if delimiter is None:
        return re.split(r"\s+", line.strip())
    return next(csv.reader([line], delimiter=delimiter, skipinitialspace=True))


def _clean_header(value: str) -> str:
    return value.replace("\ufeff", "").replace("\xa0", " ").strip().lower()


def _is_wavelength_header(value: str) -> bool:
    header = _clean_header(value)
    return any(word in header for word in _WAVELENGTH_WORDS)


def _find_column(headers: list[str], candidates: tuple[str, ...]) -> int | None:
    for idx, header in enumerate(headers):
        if any(word in _clean_header(header) for word in candidates):
            return idx
    return None


def _parse_number(value: str, decimal: str) -> float:
    token = value.strip().replace("−", "-").replace("\u00a0", "")
    if decimal == ",":
        token = token.replace(",", ".")
    elif "," in token and "." not in token:
        token = token.replace(",", ".")
    parsed = float(token)
    if not math.isfinite(parsed):
        raise ValueError("O arquivo contém valores não finitos.")
    return parsed


def _parse_rows(text: str) -> tuple[list[list[str]], str | None]:
    delimiter = _delimiter_for(text)
    rows = [_split_row(line, delimiter) for line in text.splitlines() if line.strip()]
    return rows, delimiter


def parse_spectrum_bytes(content: bytes, filename: str = "spectrum.csv") -> dict[str, Any]:
    """Parse a UV-Vis file into the shared ScientificDataset wire shape."""
    prepare_parse_dependencies()
    if not content:
        raise ValueError("O arquivo está vazio.")
    text = None
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeError:
            continue
    if text is None:
        raise ValueError("Não foi possível decodificar o arquivo.")

    rows, delimiter = _parse_rows(text)
    header_idx = next(
        (idx for idx, row in enumerate(rows) if any(_is_wavelength_header(cell) for cell in row)),
        None,
    )
    if header_idx is None:
        raise ValueError("Cabeçalho de comprimento de onda (nm) não encontrado.")
    headers = rows[header_idx]
    wavelength_idx = next(idx for idx, cell in enumerate(headers) if _is_wavelength_header(cell))
    absorbance_idx = _find_column(headers, _ABSORBANCE_WORDS)
    transmittance_idx = _find_column(headers, _TRANSMITTANCE_WORDS)
    transmittance_percent = (
        transmittance_idx is not None
        and ("%" in headers[transmittance_idx] or "percent" in _clean_header(headers[transmittance_idx]))
    )
    if absorbance_idx is None and transmittance_idx is None:
        remaining = [idx for idx in range(len(headers)) if idx != wavelength_idx]
        if not remaining:
            raise ValueError("Nenhuma coluna de absorbância ou transmitância foi encontrada.")
        absorbance_idx = remaining[0]

    wavelengths: list[float] = []
    absorbances: list[float] = []
    transmittances: list[float] = []
    saw_transmittance = transmittance_idx is not None
    for row_idx, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        try:
            wavelength = _parse_number(row[wavelength_idx], ",") if delimiter == ";" else _parse_number(row[wavelength_idx], ".")
            absorbance = (
                _parse_number(row[absorbance_idx], ",") if absorbance_idx is not None else None
            )
            transmittance = (
                _parse_number(row[transmittance_idx], ",")
                if transmittance_idx is not None
                else None
            )
        except (IndexError, ValueError):
            logger.debug("Skipping non-numeric UV-Vis row %d in %s", row_idx, filename)
            continue
        if wavelength <= 0:
            continue
        if transmittance is not None:
            transmittance_fraction = (
                transmittance / 100.0 if transmittance_percent or transmittance > 1.0 else transmittance
            )
            if not 0.0 < transmittance_fraction <= 1.0:
                continue
            if absorbance is None:
                absorbance = -math.log10(transmittance_fraction)
            transmittances.append(transmittance_fraction)
        if absorbance is None or absorbance < 0:
            continue
        wavelengths.append(wavelength)
        absorbances.append(absorbance)

    if len(wavelengths) < 3:
        raise ValueError("O espectro precisa de pelo menos três pontos válidos.")
    series: list[dict[str, Any]] = [
        {"name": "wavelength", "label": "Comprimento de onda", "unit": "nm", "values": wavelengths},
        {"name": "absorbance", "label": "Absorbância", "unit": "AU", "values": absorbances},
    ]
    if saw_transmittance and len(transmittances) == len(wavelengths):
        series.append(
            {
                "name": "transmittance",
                "label": "Transmitância",
                "unit": "fração",
                "values": transmittances,
            }
        )
    clean_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    return {
        "id": str(uuid.uuid4()),
        "name": clean_name.rsplit(".", 1)[0] or "Espectro UV-Vis",
        "plugin_id": "uv_vis",
        "source_file": clean_name,
        "series": series,
        "outlier_mask": [False] * len(wavelengths),
        "metadata": {
            "parser": "uv_vis",
            "delimiter": delimiter or "whitespace",
            "normalization": "A = -log10(T) when absorbance is absent",
            "transmittance_stored_as": "fraction",
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
