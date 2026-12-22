"""Lazy tabular parser for chronoamperometry time-current series."""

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

logger = logging.getLogger("kenthy.plugins.i_t.parser")
_DEPENDENCY_LOCK = threading.Lock()
_TIME_HEADERS = ("time", "tempo", "timestamp", "time stamp")
_CURRENT_HEADERS = ("current", "corrente", "current density", "amperage")


def prepare_parse_dependencies() -> None:
    """Load numerical dependencies before executor-thread dispatch."""
    with _DEPENDENCY_LOCK:
        importlib.import_module("numpy")


def _delimiter_for(text: str) -> str | None:
    sample = "\n".join(line for line in text.splitlines() if line.strip())[:4096]
    for line in sample.splitlines():
        clean = _clean_header(line)
        if (
            _find_column([clean], _TIME_HEADERS) is not None
            and _find_column([clean], _CURRENT_HEADERS) is not None
        ):
            counts = {delimiter: line.count(delimiter) for delimiter in (";", "\t", "|", ",")}
            candidate = max(counts, key=counts.get)
            if counts[candidate]:
                return candidate
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        first = next(iter(sample.splitlines()), "")
        counts = {delimiter: first.count(delimiter) for delimiter in (",", ";", "\t", "|")}
        candidate = max(counts, key=counts.get)
        return candidate if counts[candidate] else None


def _split_row(line: str, delimiter: str | None) -> list[str]:
    if delimiter is None:
        return re.split(r"\s+", line.strip())
    return next(csv.reader([line], delimiter=delimiter, skipinitialspace=True))


def _clean_header(value: str) -> str:
    return value.replace("\ufeff", "").replace("\xa0", " ").strip().lower()


def _find_column(headers: list[str], candidates: tuple[str, ...]) -> int | None:
    for idx, header in enumerate(headers):
        clean = _clean_header(header)
        if any(word in clean for word in candidates):
            return idx
        if candidates == _TIME_HEADERS and re.match(r"^t\s*[\[(]", clean):
            return idx
        if candidates == _CURRENT_HEADERS and re.match(r"^i\s*[\[(/]", clean):
            return idx
    return None


def _parse_number(value: str, decimal_comma: bool) -> float:
    token = value.strip().replace("−", "-").replace("\u00a0", "")
    if decimal_comma:
        token = token.replace(".", "").replace(",", ".") if "," in token else token
    elif "," in token and "." not in token:
        token = token.replace(",", ".")
    result = float(token)
    if not math.isfinite(result):
        raise ValueError("O arquivo contém valores não finitos.")
    return result


def _time_factor(header: str) -> tuple[float, str]:
    clean = _clean_header(header).replace("μ", "µ")
    if re.search(r"\b(ms|msec|millisecond)", clean):
        return 1e-3, "ms"
    if re.search(r"\b(µs|us|usec|microsecond)", clean):
        return 1e-6, "µs"
    if re.search(r"\b(min|minute)", clean):
        return 60.0, "min"
    if re.search(r"\b(h|hour)", clean):
        return 3600.0, "h"
    return 1.0, "s"


def _current_factor(header: str) -> tuple[float, str]:
    clean = _clean_header(header).replace("μ", "µ")
    for token, factor in (("ma", 1e-3), ("µa", 1e-6), ("ua", 1e-6), ("na", 1e-9), ("pa", 1e-12)):
        if re.search(rf"\b{token}\b", clean):
            return factor, token.replace("u", "µ")
    return 1.0, "A"


def parse_time_current_bytes(content: bytes, filename: str = "chronoamperometry.csv") -> dict[str, Any]:
    """Parse delimited time-current data into the shared ScientificDataset shape."""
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

    delimiter = _delimiter_for(text)
    rows = [_split_row(line, delimiter) for line in text.splitlines() if line.strip()]
    header_idx = next(
        (
            idx
            for idx, row in enumerate(rows)
            if _find_column(row, _TIME_HEADERS) is not None
            and _find_column(row, _CURRENT_HEADERS) is not None
        ),
        None,
    )
    if header_idx is None:
        raise ValueError("Cabeçalhos de tempo e corrente não encontrados.")
    headers = rows[header_idx]
    time_idx = _find_column(headers, _TIME_HEADERS)
    current_idx = _find_column(headers, _CURRENT_HEADERS)
    if time_idx is None or current_idx is None:
        raise ValueError("Colunas de tempo e corrente inválidas.")

    time_factor, source_time_unit = _time_factor(headers[time_idx])
    current_factor, source_current_unit = _current_factor(headers[current_idx])
    decimal_comma = delimiter == ";"
    times: list[float] = []
    currents: list[float] = []
    for row_idx, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        try:
            time_value = _parse_number(row[time_idx], decimal_comma) * time_factor
            current_value = _parse_number(row[current_idx], decimal_comma) * current_factor
        except (IndexError, ValueError):
            logger.debug("Skipping non-numeric chronoamperometry row %d in %s", row_idx, filename)
            continue
        times.append(time_value)
        currents.append(current_value)
    if len(times) < 3:
        raise ValueError("A série precisa de pelo menos três pontos válidos.")
    if any(right <= left for left, right in zip(times, times[1:], strict=False)):
        raise ValueError("Os tempos devem ser estritamente crescentes.")

    clean_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    return {
        "id": str(uuid.uuid4()),
        "name": clean_name.rsplit(".", 1)[0] or "Série i(t)",
        "plugin_id": "i_t",
        "source_file": clean_name,
        "series": [
            {"name": "time", "label": "Tempo", "unit": "s", "values": times},
            {"name": "current", "label": "Corrente", "unit": "A", "values": currents},
        ],
        "outlier_mask": [False] * len(times),
        "metadata": {
            "parser": "i_t",
            "delimiter": delimiter or "whitespace",
            "source_time_unit": source_time_unit,
            "source_current_unit": source_current_unit,
            "normalized_time_unit": "s",
            "normalized_current_unit": "A",
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
