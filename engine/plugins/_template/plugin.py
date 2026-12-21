"""Reference lone-wolf plugin template for Kenthy.

Rules for every real plugin under ``engine/plugins/<slug>/``:
1. Directory name must match ``manifest.json["id"]``.
2. Zero imports from other plugins (strictly self-contained).
3. Never print or log to ``stdout`` — use ``logging.getLogger(__name__)`` instead.
4. Respect ``cancel_event`` during long loops and return JSON-serializable dicts
   without ``NaN``/``Infinity``.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from engine.protocol import CancelledError, ErrorCode, RpcError

logger = logging.getLogger(__name__)

ProgressEmitter = Callable[[float, str, str | None], None]


def handle_action(
    action: str,
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    """Dispatch a single declared action for this plugin."""
    if action != "ping":
        raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"Unsupported action '{action}'")

    logger.info("Template plugin received ping action")
    emit_progress(0.0, "Starting template ping", "init")
    if cancel_event.is_set():
        raise CancelledError("Template ping cancelled before completion")
    emit_progress(100.0, "Template ping completed", "done")
    return {
        "ok": True,
        "echo": params.get("message", "pong"),
    }
