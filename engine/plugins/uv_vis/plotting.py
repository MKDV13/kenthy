"""Lazy Matplotlib rendering and atomic UV-Vis figure export."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from engine.core.plotting import (
    matplotlib_render_context,
    prepare_plotting_dependencies as _prepare_core_plotting,
    save_figure_bytes,
)
from engine.core.style import (
    SUPPORTED_EXPORT_DPI,
    apply_origin_style,
    get_palette_colors,
    normalize_plot_style,
)

SUPPORTED_FORMATS = {"PNG": "image/png", "SVG": "image/svg+xml", "PDF": "application/pdf"}


def prepare_plotting_dependencies() -> None:
    """Load rendering modules before dispatching work to the executor."""
    _prepare_core_plotting(include_numpy=True)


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
    fmt: str | None = None,
    dpi: int | None = None,
    plot_style: dict[str, Any] | None = None,
    output_path: str | Path | None = None,
    return_base64: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Render absorbance and Tauc panels, optionally writing atomically."""
    if not series:
        raise ValueError("Nenhuma série UV-Vis foi fornecida para exportação.")
    style_input: dict[str, Any] = dict(plot_style) if isinstance(plot_style, dict) else {}
    merged_style = dict(style_input)
    if fmt is not None:
        fmt_key = str(fmt).strip().upper()
        if fmt_key not in SUPPORTED_FORMATS:
            raise ValueError(f"Formato não suportado: {fmt}")
        merged_style["format"] = fmt_key
    elif "format" in style_input:
        fmt_key = str(style_input["format"]).strip().upper()
        if fmt_key not in SUPPORTED_FORMATS:
            raise ValueError(f"Formato não suportado: {fmt_key}")
        merged_style["format"] = fmt_key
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
    fmt_key = str(style["format"]).strip().upper()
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
    with matplotlib_render_context(style) as plt:
        fig = None
        try:
            fig, axes = plt.subplots(
                1,
                3,
                figsize=(float(style["figure_width_in"]) * 2.1, float(style["figure_height_in"])),
                dpi=dpi_val,
            )
            colors = get_palette_colors(style)
            _draw_spectra(axes[0], series, colors, style)
            direct_unit = _draw_tauc(axes[1], series, colors, style, "direct")
            indirect_unit = _draw_tauc(axes[2], series, colors, style, "indirect")
            apply_origin_style(
                fig, axes[0], style, xlabel="Comprimento de onda (nm)", ylabel="Absorbância (AU)"
            )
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
            content = save_figure_bytes(
                fig,
                fmt=fmt_key,
                dpi=dpi_val,
                output_path=target,
                overwrite=overwrite,
                bbox_inches="tight",
                facecolor="white",
            )
        finally:
            if fig is not None:
                plt.close(fig)
    saved_path: str | None = str(target) if target is not None else None
    response: dict[str, Any] = {
        "plugin_id": "uv_vis",
        "format": fmt_key,
        "dpi": dpi_val,
        "mime_type": SUPPORTED_FORMATS[fmt_key],
        "byte_size": len(content),
        "output_path": saved_path,
        "plot_style": style,
    }
    if return_base64 or saved_path is None:
        encoded = base64.b64encode(content).decode("ascii")
        response["image_base64"] = encoded
        response["base64"] = encoded
    return response
