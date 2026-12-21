"""Global OriginPro-inspired publication style presets and colorblind-safe palettes.

Pure layer-1 module: zero top-level imports of ``matplotlib``, ``numpy``,
``scipy``, or ``pandas``. Matplotlib is imported lazily inside
``apply_origin_style`` so engine cold start stays lightweight.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

DEFAULT_PRESET = "origin_publication"
DEFAULT_PALETTE = "okabe_ito"
SUPPORTED_EXPORT_FORMATS: tuple[str, ...] = ("PNG", "SVG", "PDF")
SUPPORTED_EXPORT_DPI: tuple[int, ...] = (150, 300, 600)

PLOT_PALETTES: dict[str, tuple[str, ...]] = {
    "okabe_ito": (
        "#0072B2",
        "#D55E00",
        "#009E73",
        "#CC79A7",
        "#E69F00",
        "#56B4E9",
        "#333333",
    ),
    "paul_tol": (
        "#4477AA",
        "#EE6677",
        "#228833",
        "#CCBB44",
        "#66CCEE",
        "#AA3377",
        "#BBBBBB",
    ),
    "classic_lab": (
        "#1F1F1F",
        "#D62728",
        "#1F77B4",
        "#2CA02C",
        "#9467BD",
        "#FF7F0E",
        "#8C564B",
    ),
}

PLOT_PRESETS: dict[str, dict[str, Any]] = {
    "origin_publication": {
        "preset": "origin_publication",
        "palette": "okabe_ito",
        "dpi": 300,
        "format": "PNG",
        "grid": False,
        "ticks_in": True,
        "minor_ticks": True,
        "box_frame": True,
        "font_family": "sans-serif",
        "font_size": 11.0,
        "line_width": 1.5,
        "marker_size": 3.8,
        "spine_width": 1.1,
        "figure_width_in": 7.2,
        "figure_height_in": 5.0,
    },
    "presentation": {
        "preset": "presentation",
        "palette": "okabe_ito",
        "dpi": 300,
        "format": "PNG",
        "grid": True,
        "ticks_in": True,
        "minor_ticks": False,
        "box_frame": True,
        "font_family": "sans-serif",
        "font_size": 13.5,
        "line_width": 2.2,
        "marker_size": 5.2,
        "spine_width": 1.4,
        "figure_width_in": 8.6,
        "figure_height_in": 5.4,
    },
    "compact_paper": {
        "preset": "compact_paper",
        "palette": "paul_tol",
        "dpi": 600,
        "format": "SVG",
        "grid": False,
        "ticks_in": True,
        "minor_ticks": True,
        "box_frame": True,
        "font_family": "sans-serif",
        "font_size": 9.0,
        "line_width": 1.2,
        "marker_size": 3.0,
        "spine_width": 0.95,
        "figure_width_in": 3.5,
        "figure_height_in": 2.7,
    },
}

_FLOAT_BOUNDS: dict[str, tuple[float, float]] = {
    "font_size": (6.0, 36.0),
    "line_width": (0.4, 6.0),
    "marker_size": (1.0, 16.0),
    "spine_width": (0.4, 4.0),
    "figure_width_in": (2.0, 24.0),
    "figure_height_in": (2.0, 24.0),
}

_BOOL_FIELDS: tuple[str, ...] = ("grid", "ticks_in", "minor_ticks", "box_frame")


def _coerce_finite_float(raw: Any, default: float, min_val: float, max_val: float) -> float:
    if isinstance(raw, bool) or raw is None:
        return default
    if isinstance(raw, (int, float)):
        val = float(raw)
    else:
        try:
            val = float(str(raw).strip())
        except ValueError:
            return default
    if not math.isfinite(val):
        return default
    return float(max(min_val, min(max_val, val)))


def _coerce_dpi(raw: Any, default: int) -> int:
    if isinstance(raw, bool) or raw is None:
        return default
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, float):
        if not math.isfinite(raw):
            return default
        val = int(round(raw))
    else:
        try:
            parsed = float(str(raw).strip())
        except ValueError:
            return default
        if not math.isfinite(parsed):
            return default
        val = int(round(parsed))
    return val if val in SUPPORTED_EXPORT_DPI else default


def normalize_plot_style(raw: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Normalize a raw style mapping into a JSON-safe dict matching ``dataset.schema.json``."""
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}

    preset_raw = str(data.get("preset", "")).strip().lower()
    preset_id = preset_raw if preset_raw in PLOT_PRESETS else DEFAULT_PRESET
    base = dict(PLOT_PRESETS[preset_id])

    palette_raw = str(data.get("palette", "")).strip().lower()
    if palette_raw in PLOT_PALETTES:
        base["palette"] = palette_raw

    fmt_raw = str(data.get("format", "")).strip().upper()
    if fmt_raw in SUPPORTED_EXPORT_FORMATS:
        base["format"] = fmt_raw

    if "dpi" in data:
        base["dpi"] = _coerce_dpi(data.get("dpi"), int(base["dpi"]))

    for field in _BOOL_FIELDS:
        if field in data and isinstance(data[field], bool):
            base[field] = data[field]

    font_family_raw = data.get("font_family")
    if isinstance(font_family_raw, str) and font_family_raw.strip():
        base["font_family"] = font_family_raw.strip()

    for field, (low, high) in _FLOAT_BOUNDS.items():
        if field in data:
            base[field] = _coerce_finite_float(data.get(field), float(base[field]), low, high)

    return base


def get_palette_colors(palette_or_style: str | Mapping[str, Any] | None = None) -> list[str]:
    """Return the hex color list for a palette name or normalized plot style dict."""
    if isinstance(palette_or_style, Mapping):
        key = str(palette_or_style.get("palette", DEFAULT_PALETTE)).strip().lower()
    elif isinstance(palette_or_style, str):
        key = palette_or_style.strip().lower()
    else:
        key = DEFAULT_PALETTE
    return list(PLOT_PALETTES.get(key, PLOT_PALETTES[DEFAULT_PALETTE]))


def apply_origin_style(
    fig: Any,
    ax: Any,
    style: Mapping[str, Any] | None = None,
    *,
    xlabel: str = "",
    ylabel: str = "",
    title: str | None = None,
    log_y: bool = False,
    legend_loc: str = "best",
) -> dict[str, Any]:
    """Apply OriginPro publication styling to a Matplotlib ``(fig, ax)`` pair lazily."""
    import matplotlib.pyplot as plt  # noqa: PLC0415
    import matplotlib.ticker as ticker  # noqa: PLC0415

    cfg = normalize_plot_style(style)
    font_size = float(cfg["font_size"])
    spine_lw = float(cfg["spine_width"])
    ticks_in = bool(cfg["ticks_in"])
    minor_ticks = bool(cfg["minor_ticks"])
    box_frame = bool(cfg["box_frame"])
    show_grid = bool(cfg["grid"])
    tick_direction = "in" if ticks_in else "out"

    plt.rcParams["font.family"] = str(cfg["font_family"])
    plt.rcParams["mathtext.fontset"] = "dejavusans"
    if fig is not None:
        fig.patch.set_facecolor("white")

    ax.set_facecolor("white")
    for side in ("left", "bottom", "right", "top"):
        spine = ax.spines[side]
        visible = box_frame or side in ("left", "bottom")
        spine.set_visible(visible)
        spine.set_linewidth(spine_lw)
        spine.set_color("#111111")

    ax.tick_params(
        which="both",
        direction=tick_direction,
        top=box_frame,
        right=box_frame,
        labelsize=max(7.0, font_size - 1.0),
        colors="#111111",
    )
    ax.tick_params(which="major", length=5.5, width=spine_lw)
    ax.tick_params(which="minor", length=3.0 if minor_ticks else 0.0, width=max(0.6, spine_lw * 0.72))

    if minor_ticks:
        ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(2))
        if not log_y:
            ax.yaxis.set_minor_locator(ticker.AutoMinorLocator(2))
    else:
        ax.xaxis.set_minor_locator(ticker.NullLocator())
        if not log_y:
            ax.yaxis.set_minor_locator(ticker.NullLocator())

    if show_grid:
        ax.grid(True, which="major", linestyle="--", linewidth=0.55, alpha=0.4, color="#888888")
    else:
        ax.grid(False)

    ax.set_xlabel(xlabel, fontsize=font_size, labelpad=6, color="#111111")
    ax.set_ylabel(ylabel, fontsize=font_size, labelpad=6, color="#111111")
    if title:
        ax.set_title(title, fontsize=font_size + 1.0, pad=8, color="#111111")

    handles, labels = ax.get_legend_handles_labels()
    if handles and legend_loc != "none":
        leg_font = max(7.0, font_size - 1.0)
        if legend_loc == "outside_right":
            ax.legend(
                handles,
                labels,
                loc="center left",
                bbox_to_anchor=(1.02, 0.5),
                frameon=True,
                fancybox=False,
                edgecolor="#111111",
                fontsize=leg_font,
            )
        else:
            ax.legend(
                handles,
                labels,
                loc=legend_loc,
                frameon=True,
                fancybox=False,
                edgecolor="#cccccc",
                framealpha=0.92,
                fontsize=leg_font,
            )

    return cfg
