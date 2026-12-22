"""Lazy plotting and atomic export hooks for the Kenthy plugin SDK template."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from engine.core.export_bundle import atomic_write_bytes
from engine.core.plotting import matplotlib_render_context, save_figure_bytes
from engine.protocol import CancelledError


def render_figure(
    x: list[float],
    y: list[float],
    output_path: str | Path,
    *,
    overwrite: bool = False,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Render a starter x-y figure and atomically save it to ``output_path``."""
    if not x or len(x) != len(y):
        raise ValueError("Series 'x' and 'y' must be non-empty and have equal length.")

    target = Path(output_path).expanduser()
    with matplotlib_render_context() as plt:
        figure = None
        try:
            figure, axes = plt.subplots()
            axes.plot(x, y)
            axes.set_xlabel("x (a.u.)")
            axes.set_ylabel("y (a.u.)")
            figure.tight_layout()
            content = save_figure_bytes(figure, fmt="PNG", dpi=300)
        finally:
            if figure is not None:
                plt.close(figure)

    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("Figure export cancelled before publishing the file.")
    atomic_write_bytes(target, content, overwrite=overwrite)
    return {"output_path": str(target), "format": "PNG", "dpi": 300}
