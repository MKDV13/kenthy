"""Thread-safe lazy Matplotlib rendering context and atomic figure export helpers.

Pure Layer-1 module: zero top-level imports of ``matplotlib``, ``numpy``,
``scipy``, ``pandas``, or ``xlrd``. All rendering runs under a re-entrant lock
and an explicit ``plt.rc_context(...)`` so global ``plt.rcParams`` is never
mutated across concurrent worker threads.
"""

from __future__ import annotations

import importlib
import io
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from engine.core.export_bundle import atomic_write_bytes
from engine.core.style import normalize_plot_style

_RENDER_LOCK = threading.RLock()

__all__ = [
    "build_style_rc_params",
    "load_matplotlib",
    "matplotlib_render_context",
    "prepare_plotting_dependencies",
    "save_figure_bytes",
]


def load_matplotlib() -> tuple[Any, Any]:
    """Lazily import Matplotlib configured with the headless ``Agg`` backend."""
    with _RENDER_LOCK:
        import matplotlib  # noqa: PLC0415

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt  # noqa: PLC0415

        return matplotlib, plt


def prepare_plotting_dependencies(*, include_numpy: bool = False) -> None:
    """Load plotting dependencies serially under the centralized render lock."""
    with _RENDER_LOCK:
        if include_numpy:
            importlib.import_module("numpy")
        load_matplotlib()


def build_style_rc_params(style: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return scoped ``rcParams`` dictionary derived from a normalized plot style."""
    cfg = normalize_plot_style(style)
    return {
        "font.family": str(cfg["font_family"]),
        "mathtext.fontset": "dejavusans",
    }


@contextmanager
def matplotlib_render_context(
    style: Mapping[str, Any] | None = None,
    *,
    rc_overrides: Mapping[str, Any] | None = None,
) -> Iterator[Any]:
    """Serialize Matplotlib rendering inside a scoped ``plt.rc_context``."""
    with _RENDER_LOCK:
        _, plt = load_matplotlib()
        rc_params = build_style_rc_params(style)
        if rc_overrides:
            rc_params.update(rc_overrides)
        with plt.rc_context(rc=rc_params):
            yield plt


def save_figure_bytes(
    fig: Any,
    *,
    fmt: str = "PNG",
    dpi: int = 300,
    output_path: str | Path | None = None,
    overwrite: bool = False,
    bbox_inches: str | None = "tight",
    facecolor: str | None = "white",
) -> bytes:
    """Serialize ``fig`` to bytes and optionally publish atomically to ``output_path``."""
    fmt_lower = str(fmt).strip().lower()
    buffer = io.BytesIO()
    fig.savefig(
        buffer,
        format=fmt_lower,
        dpi=int(dpi),
        bbox_inches=bbox_inches,
        facecolor=facecolor,
    )
    content = buffer.getvalue()
    if output_path is not None:
        atomic_write_bytes(output_path, content, overwrite=overwrite)
    return content
