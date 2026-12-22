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
DEFAULT_LEGEND_LOC = "best"
SUPPORTED_EXPORT_FORMATS: tuple[str, ...] = ("PNG", "SVG", "PDF")
SUPPORTED_EXPORT_DPI: tuple[int, ...] = (150, 300, 600)
SUPPORTED_LEGEND_LOCS: tuple[str, ...] = (
    "best",
    "upper left",
    "upper right",
    "lower left",
    "lower right",
    "outside_right",
    "outside_top",
    "outside_bottom",
    "hidden",
    "none",
)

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
    "grayscale_pub": (
        "#111111",
        "#444444",
        "#737373",
        "#969696",
        "#2B2B2B",
        "#5E5E5E",
        "#BDBDBD",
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
        "decimal_comma": False,
        "legend_loc": "best",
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
        "decimal_comma": False,
        "legend_loc": "best",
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
        "decimal_comma": False,
        "legend_loc": "best",
        "font_family": "sans-serif",
        "font_size": 9.0,
        "line_width": 1.2,
        "marker_size": 3.0,
        "spine_width": 0.95,
        "figure_width_in": 3.5,
        "figure_height_in": 2.7,
    },
    "acs_single": {
        "preset": "acs_single",
        "palette": "okabe_ito",
        "dpi": 600,
        "format": "SVG",
        "grid": False,
        "ticks_in": True,
        "minor_ticks": True,
        "box_frame": True,
        "decimal_comma": False,
        "legend_loc": "best",
        "font_family": "sans-serif",
        "font_size": 8.5,
        "line_width": 1.1,
        "marker_size": 2.8,
        "spine_width": 0.85,
        "figure_width_in": 3.33,
        "figure_height_in": 2.5,
    },
    "acs_double": {
        "preset": "acs_double",
        "palette": "okabe_ito",
        "dpi": 600,
        "format": "SVG",
        "grid": False,
        "ticks_in": True,
        "minor_ticks": True,
        "box_frame": True,
        "decimal_comma": False,
        "legend_loc": "best",
        "font_family": "sans-serif",
        "font_size": 10.0,
        "line_width": 1.35,
        "marker_size": 3.4,
        "spine_width": 1.0,
        "figure_width_in": 7.0,
        "figure_height_in": 4.4,
    },
    "nature_single": {
        "preset": "nature_single",
        "palette": "paul_tol",
        "dpi": 600,
        "format": "PDF",
        "grid": False,
        "ticks_in": True,
        "minor_ticks": True,
        "box_frame": True,
        "decimal_comma": False,
        "legend_loc": "best",
        "font_family": "sans-serif",
        "font_size": 8.0,
        "line_width": 1.0,
        "marker_size": 2.6,
        "spine_width": 0.8,
        "figure_width_in": 3.5,
        "figure_height_in": 2.6,
    },
    "abnt_thesis": {
        "preset": "abnt_thesis",
        "palette": "classic_lab",
        "dpi": 300,
        "format": "PNG",
        "grid": False,
        "ticks_in": True,
        "minor_ticks": True,
        "box_frame": True,
        "decimal_comma": True,
        "legend_loc": "outside_top",
        "font_family": "serif",
        "font_size": 11.0,
        "line_width": 1.5,
        "marker_size": 3.8,
        "spine_width": 1.0,
        "figure_width_in": 6.3,
        "figure_height_in": 4.2,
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

_BOOL_FIELDS: tuple[str, ...] = ("grid", "ticks_in", "minor_ticks", "box_frame", "decimal_comma")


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

    legend_raw = str(data.get("legend_loc", "")).strip().lower()
    if legend_raw in SUPPORTED_LEGEND_LOCS:
        base["legend_loc"] = legend_raw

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


def format_linear_tick(
    value: float,
    _pos: int | None = None,
    *,
    decimal_comma: bool = False,
    zero_tol: float = 0.0,
) -> str:
    """Format a linear axis tick without ``-0`` artifacts or floating-point noise."""
    try:
        fval = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(fval):
        return ""
    if fval == 0.0 or (zero_tol > 0.0 and abs(fval) < zero_tol):
        fval = 0.0
    text = f"{fval:.6g}"
    if text == "-0" or text.startswith("-0e") or (
        text.startswith("-0.") and set(text[3:]) <= {"0"}
    ):
        text = "0"
    if decimal_comma:
        text = text.replace(".", ",")
    return text


def make_linear_tick_formatter(
    *,
    decimal_comma: bool = False,
    axis: Any = None,
    rel_zero_tol: float = 1e-12,
) -> Any:
    """Return a lazy Matplotlib ``FuncFormatter`` with scale-relative zero snapping."""
    import matplotlib.ticker as ticker  # noqa: PLC0415

    def _format(val: float, pos: int | None) -> str:
        tol = 0.0
        if axis is not None and rel_zero_tol > 0.0:
            lo, hi = axis.get_view_interval()
            span = abs(float(hi) - float(lo))
            if math.isfinite(span) and span > 0.0:
                tol = span * rel_zero_tol
        return format_linear_tick(val, pos, decimal_comma=decimal_comma, zero_tol=tol)

    return ticker.FuncFormatter(_format)


def format_bode_freq_tick(
    value: float,
    _pos: int | None = None,
    *,
    decimal_comma: bool = False,
) -> str:
    """Format a Bode logarithmic frequency tick in Hz using compact SI prefixes."""
    try:
        fval = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(fval) or fval <= 0.0:
        return ""
    if fval >= 1e9:
        return f"{format_linear_tick(fval / 1e9, decimal_comma=decimal_comma)}G"
    if fval >= 1e6:
        return f"{format_linear_tick(fval / 1e6, decimal_comma=decimal_comma)}M"
    if fval >= 1e3:
        return f"{format_linear_tick(fval / 1e3, decimal_comma=decimal_comma)}k"
    if fval >= 1e-2:
        return format_linear_tick(fval, decimal_comma=decimal_comma)
    exp = math.log10(fval)
    if abs(exp - round(exp)) < 1e-9:
        return rf"$10^{{{round(exp)}}}$"
    return format_linear_tick(fval, decimal_comma=decimal_comma)


def format_bode_freq_axis(
    ax: Any,
    *,
    decimal_comma: bool = False,
    axis: str = "x",
    minor_ticks: bool = True,
) -> Any:
    """Configure logarithmic Bode frequency ticks and SI-prefix formatter lazily."""
    if axis not in {"x", "y"}:
        raise ValueError(f"Eixo inválido para format_bode_freq_axis: '{axis}'. Use 'x' ou 'y'.")
    import matplotlib.ticker as ticker  # noqa: PLC0415

    if axis == "x":
        if ax.get_xscale() != "log":
            ax.set_xscale("log")
        target_axis = ax.xaxis
    else:
        if ax.get_yscale() != "log":
            ax.set_yscale("log")
        target_axis = ax.yaxis

    target_axis.set_major_locator(ticker.LogLocator(base=10.0, numticks=12))
    target_axis.set_major_formatter(
        ticker.FuncFormatter(
            lambda val, pos: format_bode_freq_tick(val, pos, decimal_comma=decimal_comma)
        )
    )
    if minor_ticks:
        target_axis.set_minor_locator(
            ticker.LogLocator(base=10.0, subs=tuple(range(2, 10)), numticks=12)
        )
        target_axis.set_minor_formatter(ticker.NullFormatter())
    else:
        target_axis.set_minor_locator(ticker.NullLocator())
    return ax


def apply_origin_style(
    fig: Any,
    ax: Any,
    style: Mapping[str, Any] | None = None,
    *,
    xlabel: str = "",
    ylabel: str = "",
    title: str | None = None,
    log_y: bool = False,
    legend_loc: str | None = None,
) -> dict[str, Any]:
    """Apply OriginPro publication styling to a Matplotlib ``(fig, ax)`` pair lazily."""
    import matplotlib.ticker as ticker  # noqa: PLC0415

    cfg = normalize_plot_style(style)
    font_family = str(cfg["font_family"])
    font_size = float(cfg["font_size"])
    spine_lw = float(cfg["spine_width"])
    ticks_in = bool(cfg["ticks_in"])
    minor_ticks = bool(cfg["minor_ticks"])
    box_frame = bool(cfg["box_frame"])
    show_grid = bool(cfg["grid"])
    decimal_comma = bool(cfg["decimal_comma"])
    tick_direction = "in" if ticks_in else "out"

    if legend_loc is not None:
        raw_loc = str(legend_loc).strip().lower()
    else:
        raw_loc = str(cfg.get("legend_loc", DEFAULT_LEGEND_LOC)).strip().lower()
    resolved_legend_loc = raw_loc if raw_loc in SUPPORTED_LEGEND_LOCS else DEFAULT_LEGEND_LOC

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

    x_is_linear = ax.get_xscale() == "linear"
    y_is_linear = (not log_y) and (ax.get_yscale() == "linear")

    if minor_ticks:
        if x_is_linear:
            ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(2))
        if y_is_linear:
            ax.yaxis.set_minor_locator(ticker.AutoMinorLocator(2))
    else:
        ax.xaxis.set_minor_locator(ticker.NullLocator())
        if not log_y:
            ax.yaxis.set_minor_locator(ticker.NullLocator())

    if x_is_linear:
        ax.xaxis.set_major_formatter(
            make_linear_tick_formatter(decimal_comma=decimal_comma, axis=ax.xaxis)
        )
    if y_is_linear:
        ax.yaxis.set_major_formatter(
            make_linear_tick_formatter(decimal_comma=decimal_comma, axis=ax.yaxis)
        )

    if show_grid:
        ax.grid(True, which="major", linestyle="--", linewidth=0.55, alpha=0.4, color="#888888")
    else:
        ax.grid(False)

    ax.set_xlabel(xlabel, fontsize=font_size, fontfamily=font_family, labelpad=6, color="#111111")
    ax.set_ylabel(ylabel, fontsize=font_size, fontfamily=font_family, labelpad=6, color="#111111")
    if title:
        title_pad = max(22, int(font_size * 2.2)) if resolved_legend_loc == "outside_top" else 8
        ax.set_title(
            title,
            fontsize=font_size + 1.0,
            fontfamily=font_family,
            pad=title_pad,
            color="#111111",
        )

    handles, labels = ax.get_legend_handles_labels()
    if resolved_legend_loc in {"none", "hidden"}:
        existing_leg = ax.get_legend()
        if existing_leg is not None:
            existing_leg.remove()
    elif handles:
        leg_font = max(7.0, font_size - 1.0)
        leg_prop = {"family": font_family, "size": leg_font}
        if resolved_legend_loc == "outside_right":
            ax.legend(
                handles,
                labels,
                loc="center left",
                bbox_to_anchor=(1.02, 0.5),
                frameon=True,
                fancybox=False,
                edgecolor="#111111",
                prop=leg_prop,
            )
        elif resolved_legend_loc == "outside_top":
            ax.legend(
                handles,
                labels,
                ncol=min(len(handles), 4),
                loc="lower center",
                bbox_to_anchor=(0.5, 1.02),
                frameon=False,
                prop=leg_prop,
            )
        elif resolved_legend_loc == "outside_bottom":
            ax.legend(
                handles,
                labels,
                ncol=min(len(handles), 4),
                loc="upper center",
                bbox_to_anchor=(0.5, -0.18),
                frameon=False,
                prop=leg_prop,
            )
        else:
            ax.legend(
                handles,
                labels,
                loc=resolved_legend_loc,
                frameon=True,
                fancybox=False,
                edgecolor="#cccccc",
                framealpha=0.92,
                prop=leg_prop,
            )

    return cfg
