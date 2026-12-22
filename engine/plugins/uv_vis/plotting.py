"""Lazy Matplotlib rendering and atomic UV-Vis figure export."""

from __future__ import annotations

import base64
import importlib
import io
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from engine.core.style import (
    SUPPORTED_EXPORT_DPI,
    apply_origin_style,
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
    """Load rendering modules before dispatching work to the executor."""
    with _PLOT_LOCK:
        importlib.import_module("numpy")
        _load_matplotlib()


def _atomic_write(target: Path, content: bytes, *, overwrite: bool = False) -> None:
    if not target.parent.is_dir():
        raise ValueError(f"O diretório de destino não existe: {target.parent}")
    if not overwrite and target.exists():
        raise FileExistsError(f"O arquivo de destino já existe: {target}")
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temp_path, target)
        elif os.name == "nt":
            os.rename(temp_path, target)
        else:
            os.link(temp_path, target)
    finally:
        temp_path.unlink(missing_ok=True)


def _draw_spectra(ax: Any, series: list[dict[str, Any]], colors: list[str], style: dict[str, Any]) -> None:
    for idx, item in enumerate(series):
        ax.plot(
            item["wavelength_nm"],
            item["absorbance_au"],
            color=str(item.get("color") or colors[idx % len(colors)]),
            linewidth=float(style["line_width"]),
            label=str(item.get("label") or f"Série {idx + 1}"),
        )


def _draw_tauc(
    ax: Any,
    series: list[dict[str, Any]],
    colors: list[str],
    style: dict[str, Any],
    method: str,
) -> str:
    from engine.plugins.uv_vis.analysis import analyze_spectrum  # noqa: PLC0415

    y_unit: str | None = None
    for idx, item in enumerate(series):
        result = analyze_spectrum(
            item["wavelength_nm"],
            item["absorbance_au"],
            thickness_cm=item.get("thickness_cm"),
            fit_min_ev=item.get("fit_min_ev"),
            fit_max_ev=item.get("fit_max_ev"),
        )
        if y_unit is None:
            y_unit = str(result["tauc"][method]["y_unit"])
        color = str(item.get("color") or colors[idx % len(colors)])
        tauc = result["tauc"][method]
        label = str(item.get("label") or f"Série {idx + 1}")
        ax.plot(
            tauc["photon_energy_ev"],
            tauc["tauc_y"],
            color=color,
            linewidth=float(style["line_width"]),
            label=label,
        )
        if tauc["fit_energy_ev"]:
            ax.plot(
                tauc["fit_energy_ev"],
                tauc["fit_y"],
                color=color,
                linewidth=float(style["line_width"]) * 0.85,
                linestyle=":",
            )
    return y_unit or "unid. relativas"


def render_uv_vis_figure(
    series: list[dict[str, Any]],
    *,
    fmt: str = "PNG",
    dpi: int = 300,
    plot_style: dict[str, Any] | None = None,
    output_path: str | Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Render absorbance and Tauc panels, optionally writing atomically."""
    if not series:
        raise ValueError("Nenhuma série UV-Vis foi fornecida para exportação.")
    fmt_key = fmt.strip().upper()
    if fmt_key not in SUPPORTED_FORMATS:
        raise ValueError(f"Formato não suportado: {fmt}")
    if isinstance(dpi, bool) or dpi not in SUPPORTED_EXPORT_DPI:
        raise ValueError(f"DPI deve ser um de {SUPPORTED_EXPORT_DPI}.")
    style = normalize_plot_style({**(plot_style or {}), "format": fmt_key, "dpi": dpi})
    prepare_plotting_dependencies()
    _, plt = _load_matplotlib()
    fig = None
    try:
        fig, axes = plt.subplots(
            1,
            3,
            figsize=(float(style["figure_width_in"]) * 2.1, float(style["figure_height_in"])),
        )
        colors = get_palette_colors(style)
        _draw_spectra(axes[0], series, colors, style)
        direct_unit = _draw_tauc(axes[1], series, colors, style, "direct")
        indirect_unit = _draw_tauc(axes[2], series, colors, style, "indirect")
        apply_origin_style(fig, axes[0], style, xlabel="Comprimento de onda (nm)", ylabel="Absorbância (AU)")
        apply_origin_style(
            fig,
            axes[1],
            style,
            xlabel="Energia do fóton (eV)",
            ylabel=f"(αhν)² ({direct_unit})",
            title="Tauc direto",
        )
        apply_origin_style(
            fig,
            axes[2],
            style,
            xlabel="Energia do fóton (eV)",
            ylabel=f"(αhν)¹ᐟ² ({indirect_unit})",
            title="Tauc indireto",
        )
        fig.tight_layout()
        output = io.BytesIO()
        fig.savefig(output, format=fmt_key.lower(), dpi=dpi, bbox_inches="tight", facecolor="white")
        content = output.getvalue()
    finally:
        if fig is not None:
            plt.close(fig)
    response: dict[str, Any] = {
        "format": fmt_key,
        "dpi": dpi,
        "mime_type": SUPPORTED_FORMATS[fmt_key],
        "base64": base64.b64encode(content).decode("ascii"),
    }
    if output_path is not None:
        target = Path(output_path).expanduser()
        _atomic_write(target, content, overwrite=overwrite)
        response["output_path"] = str(target)
        response.pop("base64")
    return response
