"""Lazy publication plotting and atomic export for chronoamperometry."""

from __future__ import annotations

import base64
import importlib
import io
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from engine.core.style import SUPPORTED_EXPORT_DPI, apply_origin_style, get_palette_colors, normalize_plot_style

_PLOT_LOCK = threading.Lock()
SUPPORTED_FORMATS = {"PNG": "image/png", "SVG": "image/svg+xml", "PDF": "application/pdf"}


def _load_matplotlib() -> tuple[Any, Any]:
    import matplotlib  # noqa: PLC0415

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415

    return matplotlib, plt


def prepare_plotting_dependencies() -> None:
    with _PLOT_LOCK:
        importlib.import_module("numpy")
        _load_matplotlib()


def _atomic_write(target: Path, content: bytes, *, overwrite: bool) -> None:
    if not target.parent.is_dir():
        raise ValueError(f"O diretório de destino não existe: {target.parent}")
    if not overwrite and target.exists():
        raise FileExistsError(f"O arquivo de destino já existe: {target}")
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    temporary = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary, target)
        elif os.name == "nt":
            os.rename(temporary, target)
        else:
            os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def render_time_current_figure(
    series: list[dict[str, Any]],
    *,
    fmt: str | None = None,
    dpi: int | None = None,
    plot_style: dict[str, Any] | None = None,
    output_path: str | Path | None = None,
    return_base64: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Render i(t) traces and mark detected steps/transient intervals."""
    if not series:
        raise ValueError("Nenhuma série i(t) foi fornecida para exportação.")
    style_input: dict[str, Any] = dict(plot_style) if isinstance(plot_style, dict) else {}
    merged_style = dict(style_input)
    if fmt is not None:
        format_key = str(fmt).strip().upper()
        if format_key not in SUPPORTED_FORMATS:
            raise ValueError(f"Formato não suportado: {fmt}")
        merged_style["format"] = format_key
    elif "format" in style_input:
        format_key = str(style_input["format"]).strip().upper()
        if format_key not in SUPPORTED_FORMATS:
            raise ValueError(f"Formato não suportado: {format_key}")
        merged_style["format"] = format_key
    if dpi is not None:
        if isinstance(dpi, bool) or not isinstance(dpi, int) or dpi not in SUPPORTED_EXPORT_DPI:
            raise ValueError(f"DPI deve ser um de {SUPPORTED_EXPORT_DPI}.")
        merged_style["dpi"] = dpi
    elif "dpi" in style_input:
        style_dpi = style_input["dpi"]
        if isinstance(style_dpi, bool) or not isinstance(style_dpi, int) or style_dpi not in SUPPORTED_EXPORT_DPI:
            raise ValueError(f"DPI deve ser um de {SUPPORTED_EXPORT_DPI}.")
        merged_style["dpi"] = style_dpi
    style = normalize_plot_style(merged_style)
    format_key = str(style["format"]).strip().upper()
    dpi_val = int(style["dpi"])
    target: Path | None = None
    if output_path is not None:
        if not str(output_path).strip():
            raise ValueError("O caminho de exportação não pode estar vazio.")
        target = Path(output_path).expanduser()
        if not target.parent.is_dir():
            raise ValueError(f"O diretório de destino não existe: {target.parent}")
        if not overwrite and target.exists():
            raise FileExistsError(f"O arquivo de destino já existe: {target}")
    prepare_plotting_dependencies()
    _, plt = _load_matplotlib()
    from engine.plugins.i_t.analysis import analyze_time_series  # noqa: PLC0415

    fig = None
    try:
        fig, ax = plt.subplots(
            figsize=(float(style["figure_width_in"]), float(style["figure_height_in"])),
            dpi=dpi_val,
        )
        colors = get_palette_colors(style)
        for index, item in enumerate(series):
            color = str(item.get("color") or colors[index % len(colors)])
            label = str(item.get("label") or f"Série {index + 1}")
            result = analyze_time_series(item["time_s"], item["current_a"])
            ax.plot(result["time_s"], result["current_a"], color=color, linewidth=float(style["line_width"]), label=label)
            for step in result["steps"]:
                ax.axvline(step["time_s"], color=color, linewidth=0.8, linestyle="--", alpha=0.75)
            for transient in result["transients"]:
                ax.axvspan(transient["start_time_s"], transient["end_time_s"], color=color, alpha=0.08)
        apply_origin_style(fig, ax, style, xlabel="Tempo (s)", ylabel="Corrente (A)")
        fig.tight_layout()
        output = io.BytesIO()
        fig.savefig(output, format=format_key.lower(), dpi=dpi_val, bbox_inches="tight", facecolor="white")
        content = output.getvalue()
    finally:
        if fig is not None:
            plt.close(fig)
    saved_path: str | None = None
    if target is not None:
        _atomic_write(target, content, overwrite=overwrite)
        saved_path = str(target)
    response: dict[str, Any] = {
        "plugin_id": "i_t",
        "format": format_key,
        "dpi": dpi_val,
        "mime_type": SUPPORTED_FORMATS[format_key],
        "byte_size": len(content),
        "output_path": saved_path,
        "plot_style": style,
    }
    if return_base64 or saved_path is None:
        encoded = base64.b64encode(content).decode("ascii")
        response["image_base64"] = encoded
        response["base64"] = encoded
    return response
