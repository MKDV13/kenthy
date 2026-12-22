"""Lazy plotting and atomic export hooks for the Kenthy plugin SDK template."""

from __future__ import annotations

import io
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from engine.protocol import CancelledError


def _atomic_write(target: Path, content: bytes, *, overwrite: bool = False) -> None:
    """Write in the destination directory, then atomically publish the finished file."""
    if not target.parent.is_dir():
        raise ValueError(f"Output directory does not exist: {target.parent}")
    if not overwrite and target.exists():
        raise FileExistsError(f"Output file already exists: {target}")
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    temporary = Path(temporary_name)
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

    import matplotlib  # noqa: PLC0415

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415

    target = Path(output_path).expanduser()
    figure = None
    try:
        figure, axes = plt.subplots()
        axes.plot(x, y)
        axes.set_xlabel("x (a.u.)")
        axes.set_ylabel("y (a.u.)")
        figure.tight_layout()
        output = io.BytesIO()
        figure.savefig(output, format="png", dpi=300, bbox_inches="tight")
        content = output.getvalue()
    finally:
        if figure is not None:
            plt.close(figure)

    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("Figure export cancelled before publishing the file.")
    _atomic_write(target, content, overwrite=overwrite)
    return {"output_path": str(target), "format": "PNG", "dpi": 300}
