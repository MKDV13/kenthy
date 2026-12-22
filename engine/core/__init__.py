"""Pure shared utilities for the Kenthy Python scientific engine."""

from engine.core.batch import (
    ProgressEmitter,
    check_cancelled,
    run_batch,
)
from engine.core.style import (
    DEFAULT_PALETTE,
    DEFAULT_PRESET,
    PLOT_PALETTES,
    PLOT_PRESETS,
    SUPPORTED_EXPORT_FORMATS,
    apply_origin_style,
    get_palette_colors,
    normalize_plot_style,
)
from engine.core.tabular import (
    decode_bytes_safe,
    dedupe_headers,
    detect_dialect_and_block,
    is_overflow_token,
    merge_header_unit_tokens,
    parse_float_token,
    split_line,
    split_stem_and_ext,
)

__all__ = [
    "DEFAULT_PALETTE",
    "DEFAULT_PRESET",
    "PLOT_PALETTES",
    "PLOT_PRESETS",
    "SUPPORTED_EXPORT_FORMATS",
    "ProgressEmitter",
    "apply_origin_style",
    "check_cancelled",
    "decode_bytes_safe",
    "dedupe_headers",
    "detect_dialect_and_block",
    "get_palette_colors",
    "is_overflow_token",
    "merge_header_unit_tokens",
    "normalize_plot_style",
    "parse_float_token",
    "run_batch",
    "split_line",
    "split_stem_and_ext",
]
