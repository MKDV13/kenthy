"""Lazy Nyquist/Bode plotting with atomic figure export."""

from __future__ import annotations

import base64
import io
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from engine.core.style import (
    SUPPORTED_EXPORT_DPI,
    apply_origin_style,
    format_bode_freq_axis,
    get_palette_colors,
    normalize_plot_style,
)

_PLOT_LOCK = threading.Lock()
SUPPORTED_FORMATS = {"PNG": "image/png", "SVG": "image/svg+xml", "PDF": "application/pdf"}


def _load_matplotlib() -> tuple[Any, Any]:
    import matplotlib  # noqa: PLC0415

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415

    return matplotlib, plt


def prepare_plotting_dependencies() -> None:
    with _PLOT_LOCK:
        _load_matplotlib()


def _atomic_write(target: Path, content: bytes, *, overwrite: bool) -> None:
    if not target.parent.is_dir():
        raise ValueError(f"O diretório de destino não existe: {target.parent}")
    if not overwrite and target.exists():
        raise FileExistsError(f"O arquivo de destino já existe: {target}")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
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


def render_eis_figure(
    series: list[dict[str, Any]],
    *,
    fmt: str | None = None,
    dpi: int | None = None,
    plot_style: dict[str, Any] | None = None,
    output_path: str | Path | None = None,
    return_base64: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Render Nyquist and Bode views for one or more normalized spectra."""
    if not series:
        raise ValueError("Nenhum espectro EIS foi fornecido para exportação.")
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
    from matplotlib.ticker import LogLocator  # noqa: PLC0415

    from engine.plugins.eis.analysis import analyze_spectrum  # noqa: PLC0415

    fig = None
    try:
        fig, axes = plt.subplots(
            1,
            3,
            figsize=(float(style["figure_width_in"]), float(style["figure_height_in"])),
            dpi=dpi_val,
        )
        colors = get_palette_colors(style)
        for index, item in enumerate(series):
            result = analyze_spectrum(
                item["frequency_hz"],
                item["z_real_ohm"],
                item["z_imag_ohm"],
                item.get("phase_deg"),
            )
            color = str(item.get("color") or colors[index % len(colors)])
            label = str(item.get("label") or f"Espectro {index + 1}")
            axes[0].plot(
                result["z_real_ohm"],
                result["neg_z_imag_ohm"],
                marker="o",
                markersize=float(style["marker_size"]),
                linewidth=float(style["line_width"]),
                color=color,
                label=label,
            )
            axes[1].loglog(
                result["frequency_hz"],
                result["magnitude_ohm"],
                marker="o",
                markersize=float(style["marker_size"]),
                linewidth=float(style["line_width"]),
                color=color,
                label=label,
            )
            axes[2].semilogx(
                result["frequency_hz"],
                result["phase_deg"],
                marker="o",
                markersize=float(style["marker_size"]),
                linewidth=float(style["line_width"]),
                color=color,
                label=label,
            )
        labels = (
            ("Z' (Ω)", "−Z'' (Ω)"),
            ("Frequência (Hz)", "|Z| (Ω)"),
            ("Frequência (Hz)", "Fase (°)"),
        )
        for index, (ax, (xlabel, ylabel)) in enumerate(zip(axes, labels, strict=True)):
            axis_style = {**style, "minor_ticks": False} if index > 0 else style
            apply_origin_style(fig, ax, axis_style, xlabel=xlabel, ylabel=ylabel)
        decimal_comma = bool(style["decimal_comma"])
        minor_ticks = bool(style["minor_ticks"])
        format_bode_freq_axis(axes[1], decimal_comma=decimal_comma, minor_ticks=minor_ticks)
        axes[1].yaxis.set_minor_locator(LogLocator(base=10, subs="auto"))
        format_bode_freq_axis(axes[2], decimal_comma=decimal_comma, minor_ticks=minor_ticks)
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
        "plugin_id": "eis",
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
