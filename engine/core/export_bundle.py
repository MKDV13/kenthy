"""Pure Layer-1 CSV and ZIP bundle export helpers with atomic writes.

Zero heavy scientific imports (``numpy``, ``scipy``, ``pandas``, ``matplotlib``,
``xlrd``). Uses only the Python standard library (including ``zipfile``) so the
engine cold start stays fast and bundles remain reproducible.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import math
import os
import re
import tempfile
import zipfile
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MANIFEST_SCHEMA_VERSION = "1.0.0"

CSV_DIALECTS: dict[str, dict[str, str]] = {
    "intl": {
        "encoding": "utf-8",
        "delimiter": ",",
        "decimal": ".",
        "lineterminator": "\n",
    },
    "excel_br": {
        "encoding": "utf-8-sig",
        "delimiter": ";",
        "decimal": ",",
        "lineterminator": "\r\n",
    },
}

_DIALECT_ALIASES: dict[str, str] = {
    "intl": "intl",
    "international": "intl",
    "en": "intl",
    "us": "intl",
    "csv": "intl",
    "excel_br": "excel_br",
    "excel-br": "excel_br",
    "excelbr": "excel_br",
    "br": "excel_br",
    "pt_br": "excel_br",
    "pt-br": "excel_br",
}

_FORMAT_MIME_TYPES: dict[str, str] = {
    "PNG": "image/png",
    "SVG": "image/svg+xml",
    "PDF": "application/pdf",
    "CSV": "text/csv",
    "JSON": "application/json",
    "TXT": "text/plain",
}

_INVALID_ARCNAME_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")

__all__ = [
    "CSV_DIALECTS",
    "MANIFEST_SCHEMA_VERSION",
    "atomic_write_bytes",
    "build_export_manifest",
    "export_figure_bundle_zip",
    "format_csv_bytes",
    "resolve_csv_dialect",
    "write_csv_file",
]


def resolve_csv_dialect(dialect: str = "intl") -> tuple[str, dict[str, str]]:
    """Normalize a CSV dialect name and return ``(canonical_name, spec)``."""
    key = str(dialect).strip().lower()
    canonical = _DIALECT_ALIASES.get(key)
    if canonical is None:
        supported = ", ".join(sorted(CSV_DIALECTS))
        raise ValueError(f"Dialeto CSV inválido: '{dialect}'. Suportados: {supported}.")
    return canonical, dict(CSV_DIALECTS[canonical])


def atomic_write_bytes(target: str | Path, content: bytes, *, overwrite: bool = False) -> Path:
    """Atomically write ``content`` to ``target`` via ``mkstemp`` + replace/rename + cleanup."""
    target_path = Path(target).expanduser()
    if not str(target_path).strip():
        raise ValueError("O caminho de destino não pode estar vazio.")
    if not target_path.parent.is_dir():
        raise ValueError(f"O diretório de destino não existe: {target_path.parent}")
    if not overwrite and target_path.exists():
        raise FileExistsError(f"O arquivo de destino já existe: {target_path}")

    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target_path.name}.",
        suffix=".tmp",
        dir=target_path.parent,
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temp_path, target_path)
        elif os.name == "nt":
            os.rename(temp_path, target_path)
        else:
            os.link(temp_path, target_path)
    finally:
        temp_path.unlink(missing_ok=True)
    return target_path


def _sanitize_json_value(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    cls = type(value)
    if cls.__module__ == "numpy":
        if cls.__name__ == "bool_":
            return bool(value)
        if "int" in cls.__name__.lower() or "uint" in cls.__name__.lower():
            return int(value)
        if "float" in cls.__name__.lower():
            fval = float(value)
            return fval if math.isfinite(fval) else None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Mapping):
        return {str(k): _sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return [_sanitize_json_value(item) for item in value]
    return str(value)


def _format_csv_cell(value: Any, *, decimal: str, zero_tol: float = 1e-15) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    cls = type(value)
    if cls.__module__ == "numpy":
        name = cls.__name__.lower()
        if cls.__name__ == "bool_":
            return "true" if bool(value) else "false"
        if "int" in name or "uint" in name:
            return str(int(value))
        if "float" in name:
            value = float(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return ""
        if abs(value) < zero_tol:
            value = 0.0
        text = repr(value)
        if text == "-0.0" or text == "-0":
            text = "0.0"
        if decimal != ".":
            text = text.replace(".", decimal)
        return text
    return str(value)


def format_csv_bytes(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any] | Mapping[str, Any]],
    *,
    dialect: str = "intl",
) -> bytes:
    """Serialize tabular data to CSV bytes using ``intl`` or ``excel_br`` dialect."""
    _, spec = resolve_csv_dialect(dialect)
    header_list = [str(h) for h in headers]
    if not header_list:
        raise ValueError("Cabeçalhos CSV não podem estar vazios.")

    buffer = io.StringIO(newline="")
    writer = csv.writer(
        buffer,
        delimiter=spec["delimiter"],
        lineterminator=spec["lineterminator"],
        quoting=csv.QUOTE_MINIMAL,
    )
    writer.writerow(header_list)
    decimal = spec["decimal"]
    for row in rows:
        if isinstance(row, Mapping):
            formatted = [
                _format_csv_cell(row.get(col), decimal=decimal)
                for col in header_list
            ]
        else:
            formatted = [_format_csv_cell(cell, decimal=decimal) for cell in row]
        writer.writerow(formatted)
    return buffer.getvalue().encode(spec["encoding"])


def write_csv_file(
    target: str | Path,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any] | Mapping[str, Any]],
    *,
    dialect: str = "intl",
    overwrite: bool = False,
) -> dict[str, Any]:
    """Write a CSV file atomically and return JSON-safe export metadata."""
    canonical, spec = resolve_csv_dialect(dialect)
    content = format_csv_bytes(headers, rows, dialect=canonical)
    saved_path = atomic_write_bytes(target, content, overwrite=overwrite)
    return {
        "output_path": str(saved_path),
        "format": "CSV",
        "mime_type": "text/csv",
        "dialect": canonical,
        "encoding": spec["encoding"],
        "delimiter": spec["delimiter"],
        "decimal": spec["decimal"],
        "row_count": len(rows),
        "byte_size": len(content),
    }


def _sanitize_arcname(raw_name: str, fallback: str) -> str:
    normalized = str(raw_name).replace("\\", "/").strip()
    # Reject drive prefixes (e.g. C:/...) and collapse traversal segments.
    if re.match(r"^[A-Za-z]:", normalized):
        normalized = normalized.split(":", 1)[1]
    parts: list[str] = []
    for raw_part in normalized.split("/"):
        segment = raw_part.strip()
        if not segment or segment in {".", ".."}:
            continue
        cleaned = _INVALID_ARCNAME_CHARS_RE.sub("_", segment).strip("._")
        if cleaned:
            parts.append(cleaned)
    if not parts:
        return fallback
    candidate = "/".join(parts)
    if candidate.upper() == "MANIFEST.JSON":
        return f"_{candidate}"
    return candidate


def _dedupe_arcname(candidate: str, used: set[str]) -> str:
    if candidate not in used and candidate.upper() != "MANIFEST.JSON":
        used.add(candidate)
        return candidate
    path = Path(candidate)
    stem = path.stem or "file"
    suffix = path.suffix
    parent = path.parent.as_posix()
    index = 2
    while True:
        name = f"{stem}_{index}{suffix}"
        full = name if parent == "." else f"{parent}/{name}"
        if full not in used and full.upper() != "MANIFEST.JSON":
            used.add(full)
            return full
        index += 1


def _resolve_figure_bytes(item: Mapping[str, Any]) -> bytes:
    content = item.get("content")
    if isinstance(content, (bytes, bytearray)):
        return bytes(content)
    encoded = item.get("image_base64") or item.get("base64")
    if isinstance(encoded, str) and encoded.strip():
        return base64.b64decode(encoded, validate=True)
    path_raw = item.get("output_path") or item.get("path")
    if isinstance(path_raw, (str, Path)) and str(path_raw).strip():
        return Path(path_raw).expanduser().read_bytes()
    raise ValueError("Figura do pacote ZIP deve fornecer 'content', 'image_base64'/'base64' ou 'output_path'.")


def _infer_figure_arcname(item: Mapping[str, Any], index: int, fmt_upper: str) -> str:
    explicit = item.get("arcname") or item.get("filename")
    if isinstance(explicit, str) and explicit.strip():
        return _sanitize_arcname(explicit, f"figures/figure_{index + 1}.{fmt_upper.lower()}")
    path_raw = item.get("output_path") or item.get("path")
    if isinstance(path_raw, (str, Path)) and str(path_raw).strip():
        return _sanitize_arcname(
            f"figures/{Path(path_raw).name}",
            f"figures/figure_{index + 1}.{fmt_upper.lower()}",
        )
    label = str(item.get("label") or item.get("name") or f"figure_{index + 1}")
    ext = fmt_upper.lower()
    return _sanitize_arcname(f"figures/{label}.{ext}", f"figures/figure_{index + 1}.{ext}")


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_export_manifest(
    entries: Sequence[Mapping[str, Any]],
    *,
    plugin_id: str | None = None,
    project_name: str | None = None,
    app_version: str = "0.2.0",
    plot_style: Mapping[str, Any] | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a JSON-safe ``MANIFEST.json`` payload for exported figure/data bundles."""
    manifest: dict[str, Any] = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "app_version": str(app_version),
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "plugin_id": str(plugin_id) if plugin_id is not None else None,
        "project_name": str(project_name) if project_name is not None else None,
        "plot_style": _sanitize_json_value(plot_style) if plot_style is not None else None,
        "file_count": len(entries),
        "files": [_sanitize_json_value(entry) for entry in entries],
        "metadata": _sanitize_json_value(metadata) if metadata is not None else {},
    }
    return manifest


def export_figure_bundle_zip(
    target: str | Path | None = None,
    *,
    figures: Sequence[Mapping[str, Any]] = (),
    csv_files: Sequence[Mapping[str, Any]] = (),
    extra_files: Sequence[Mapping[str, Any]] = (),
    plugin_id: str | None = None,
    project_name: str | None = None,
    app_version: str = "0.2.0",
    plot_style: Mapping[str, Any] | None = None,
    metadata: Mapping[str, Any] | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Package figures, CSV tables, extra assets, and ``MANIFEST.json`` into a ZIP bundle."""
    used_names: set[str] = set()
    archive_items: list[tuple[str, bytes]] = []
    manifest_entries: list[dict[str, Any]] = []

    for index, fig_item in enumerate(figures):
        data = _resolve_figure_bytes(fig_item)
        fmt_upper = str(fig_item.get("format", "PNG")).strip().upper() or "PNG"
        mime_type = str(
            fig_item.get("mime_type")
            or _FORMAT_MIME_TYPES.get(fmt_upper, "application/octet-stream")
        )
        raw_arc = _infer_figure_arcname(fig_item, index, fmt_upper)
        arcname = _dedupe_arcname(raw_arc, used_names)
        archive_items.append((arcname, data))
        entry: dict[str, Any] = {
            "arcname": arcname,
            "kind": "figure",
            "format": fmt_upper,
            "mime_type": mime_type,
            "byte_size": len(data),
            "sha256": _sha256_hex(data),
        }
        for key in ("dpi", "mode", "label", "plugin_id"):
            if fig_item.get(key) is not None:
                entry[key] = fig_item[key]
        manifest_entries.append(entry)

    for index, csv_item in enumerate(csv_files):
        raw_dialect = str(csv_item.get("dialect", "intl"))
        canonical_dialect, _ = resolve_csv_dialect(raw_dialect)
        if isinstance(csv_item.get("content"), (bytes, bytearray)):
            csv_bytes = bytes(csv_item["content"])
        else:
            headers = csv_item.get("headers")
            rows = csv_item.get("rows", ())
            if not isinstance(headers, Sequence) or isinstance(headers, (str, bytes)):
                raise ValueError("Item CSV do pacote ZIP deve fornecer 'content' ou 'headers' + 'rows'.")
            csv_bytes = format_csv_bytes(headers, rows, dialect=canonical_dialect)
        raw_name = str(csv_item.get("arcname") or csv_item.get("filename") or f"data/table_{index + 1}.csv")
        arcname = _dedupe_arcname(_sanitize_arcname(raw_name, f"data/table_{index + 1}.csv"), used_names)
        archive_items.append((arcname, csv_bytes))
        manifest_entries.append(
            {
                "arcname": arcname,
                "kind": "csv",
                "format": "CSV",
                "dialect": canonical_dialect,
                "mime_type": "text/csv",
                "byte_size": len(csv_bytes),
                "sha256": _sha256_hex(csv_bytes),
            }
        )

    for index, extra_item in enumerate(extra_files):
        raw_content = extra_item.get("content")
        if isinstance(raw_content, (bytes, bytearray)):
            extra_bytes = bytes(raw_content)
        elif isinstance(raw_content, str):
            extra_bytes = raw_content.encode("utf-8")
        else:
            raise ValueError("Item extra do pacote ZIP deve fornecer 'content' em bytes ou str.")
        raw_name = str(extra_item.get("arcname") or extra_item.get("filename") or f"extra/item_{index + 1}")
        arcname = _dedupe_arcname(_sanitize_arcname(raw_name, f"extra/item_{index + 1}"), used_names)
        mime_type = str(extra_item.get("mime_type") or "application/octet-stream")
        archive_items.append((arcname, extra_bytes))
        manifest_entries.append(
            {
                "arcname": arcname,
                "kind": "extra",
                "mime_type": mime_type,
                "byte_size": len(extra_bytes),
                "sha256": _sha256_hex(extra_bytes),
            }
        )

    manifest = build_export_manifest(
        manifest_entries,
        plugin_id=plugin_id,
        project_name=project_name,
        app_version=app_version,
        plot_style=plot_style,
        metadata=metadata,
    )
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("MANIFEST.json", manifest_bytes)
        for arcname, payload in archive_items:
            zf.writestr(arcname, payload)
    zip_bytes = buffer.getvalue()

    saved_path: str | None = None
    if target is not None:
        written = atomic_write_bytes(target, zip_bytes, overwrite=overwrite)
        saved_path = str(written)

    response: dict[str, Any] = {
        "output_path": saved_path,
        "format": "ZIP",
        "mime_type": "application/zip",
        "byte_size": len(zip_bytes),
        "file_count": len(manifest_entries),
        "manifest": manifest,
    }
    if saved_path is None:
        response["zip_base64"] = base64.b64encode(zip_bytes).decode("ascii")
    return response
