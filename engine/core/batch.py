"""Pure Layer-1 batch runner with cooperative cancellation and per-item fault isolation.

Zero heavy scientific imports (``numpy``, ``scipy``, ``pandas``, ``matplotlib``,
``xlrd``) so engine cold start stays fast.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from engine.protocol import CancelledError

logger = logging.getLogger("kenthy.core.batch")

ProgressEmitter = Callable[[float, str, str | None], None]
T = TypeVar("T")


def check_cancelled(
    cancel_event: threading.Event | None,
    message: str = "Operação cancelada.",
) -> None:
    """Raise ``CancelledError`` if cooperative cancellation was requested."""
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError(message)


def _clamp_percent(value: float) -> float:
    fval = float(value)
    if not math.isfinite(fval):
        return 0.0
    return round(max(0.0, min(100.0, fval)), 2)


def run_batch(
    items: Sequence[T],
    process_item: Callable[[T, int], Any],
    *,
    emit_progress: ProgressEmitter | None = None,
    cancel_event: threading.Event | None = None,
    item_label: Callable[[T, int], str] | None = None,
    stage: str = "batch",
    init_message: str | None = None,
    done_message: str | None = None,
    cancel_message: str = "Processamento em lote cancelado.",
    fail_fast: bool = False,
) -> dict[str, Any]:
    """Run ``process_item`` sequentially over ``items`` with progress and isolation.

    Cooperative cancellation via ``cancel_event`` (or ``CancelledError`` raised
    by ``process_item``) always propagates and is never swallowed into ``errors``.
    """

    def _emit(pct: float, msg: str, stg: str | None = None) -> None:
        if emit_progress is not None:
            emit_progress(_clamp_percent(pct), msg, stg)

    check_cancelled(cancel_event, cancel_message)
    started = time.monotonic()
    total = len(items)

    if total == 0:
        _emit(0.0, init_message or "Nenhum item para processar.", "init")
        _emit(100.0, done_message or "Lote vazio concluído.", "done")
        return {
            "results": [],
            "errors": [],
            "summary": {
                "total": 0,
                "succeeded": 0,
                "failed": 0,
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            },
        }

    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    _emit(0.0, init_message or f"Iniciando lote de {total} item(ns)...", "init")

    for idx, item in enumerate(items):
        check_cancelled(cancel_event, f"{cancel_message} ({idx}/{total})")
        label = item_label(item, idx) if item_label is not None else f"item_{idx + 1}"
        try:
            value = process_item(item, idx)
        except CancelledError:
            raise
        except Exception as exc:
            logger.warning("Batch item %d (%s) failed: %s", idx, label, exc)
            if fail_fast:
                raise
            errors.append({"index": idx, "item": label, "error": str(exc)})
        else:
            results.append({"index": idx, "item": label, "result": value})

        check_cancelled(cancel_event, f"{cancel_message} ({idx + 1}/{total})")
        pct = ((idx + 1) / total) * 100.0
        _emit(pct, f"Processado {idx + 1}/{total}: {label}", stage)

    if done_message is not None:
        _emit(100.0, done_message, "done")

    return {
        "results": results,
        "errors": errors,
        "summary": {
            "total": total,
            "succeeded": len(results),
            "failed": len(errors),
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        },
    }
