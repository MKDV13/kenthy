"""Lazy Nyquist/Bode plotting with atomic figure export."""

from __future__ import annotations

import base64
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
    fmt: str = "PNG",
    dpi: int = 300,
    plot_style: dict[str, Any] | None = None,
    output_path: str | Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Render Nyquist and Bode views for one or more normalized spectra."""
    if not series:
        raise ValueError("Nenhum espectro EIS foi fornecido para exportação.")
    format_key = fmt.strip().upper()
    if format_key not in SUPPORTED_FORMATS:
        raise ValueError(f"Formato não suportado: {fmt}")
    if isinstance(dpi, bool) or dpi not in SUPPORTED_EXPORT_DPI:
        raise ValueError(f"DPI deve ser um de {SUPPORTED_EXPORT_DPI}.")
    style = normalize_plot_style({**(plot_style or {}), "format": format_key, "dpi": dpi})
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
        axes[1].xaxis.set_minor_locator(LogLocator(base=10, subs="auto"))
        axes[1].yaxis.set_minor_locator(LogLocator(base=10, subs="auto"))
        axes[2].xaxis.set_minor_locator(LogLocator(base=10, subs="auto"))
        fig.tight_layout()
        output = io.BytesIO()
        fig.savefig(output, format=format_key.lower(), dpi=dpi, bbox_inches="tight", facecolor="white")
        content = output.getvalue()
    finally:
        if fig is not None:
            plt.close(fig)

    response: dict[str, Any] = {
        "format": format_key,
        "dpi": dpi,
        "mime_type": SUPPORTED_FORMATS[format_key],
        "base64": base64.b64encode(content).decode("ascii"),
    }
    if output_path is not None:
        target = Path(output_path).expanduser()
        _atomic_write(target, content, overwrite=overwrite)
        response["output_path"] = str(target)
        response.pop("base64")
    return response
