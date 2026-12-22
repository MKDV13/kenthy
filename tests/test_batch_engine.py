"""Unit tests for the pure Layer-1 batch runner (engine.core.batch)."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

import pytest

from engine.core import check_cancelled, run_batch
from engine.protocol import CancelledError, ErrorCode

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_import_batch_module_does_not_load_heavy_libraries() -> None:
    code = (
        "import sys; "
        "import engine.core; "
        "import engine.core.batch; "
        "forbidden = ('numpy', 'pandas', 'scipy', 'matplotlib', 'matplotlib.pyplot', 'xlrd'); "
        "loaded = [m for m in forbidden if m in sys.modules]; "
        "assert not loaded, f'Eager heavy imports detected: {loaded}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_run_batch_monotonic_progress_and_summary() -> None:
    events: list[tuple[float, str, str | None]] = []
    res = run_batch(
        ["a", "b", "c", "d"],
        lambda item, idx: {"item": item, "doubled": idx * 2},
        emit_progress=lambda pct, msg, stage: events.append((pct, msg, stage)),
        cancel_event=threading.Event(),
        item_label=lambda item, _idx: str(item),
    )

    assert res["errors"] == []
    assert len(res["results"]) == 4
    assert res["results"][2] == {"index": 2, "item": "c", "result": {"item": "c", "doubled": 4}}
    assert res["summary"]["total"] == 4
    assert res["summary"]["succeeded"] == 4
    assert res["summary"]["failed"] == 0
    assert res["summary"]["elapsed_ms"] >= 0

    percents = [evt[0] for evt in events]
    assert percents[0] == 0.0
    assert percents[-1] == 100.0
    assert percents == sorted(percents)


def test_run_batch_isolates_item_failures_and_supports_fail_fast() -> None:
    def flaky(val: int, _idx: int) -> int:
        if val == 2:
            raise ValueError("curva corrompida")
        return val * 10

    res = run_batch([1, 2, 3], flaky, item_label=lambda v, _i: f"c{v}")
    assert len(res["results"]) == 2
    assert [r["result"] for r in res["results"]] == [10, 30]
    assert len(res["errors"]) == 1
    assert res["errors"][0]["index"] == 1
    assert res["errors"][0]["item"] == "c2"
    assert "curva corrompida" in res["errors"][0]["error"]
    assert res["summary"]["total"] == 3
    assert res["summary"]["succeeded"] == 2
    assert res["summary"]["failed"] == 1

    with pytest.raises(ValueError, match="curva corrompida"):
        run_batch([1, 2, 3], flaky, fail_fast=True)


def test_run_batch_cooperative_cancellation_never_swallowed() -> None:
    # 1) Pre-cancelled event
    pre_cancel = threading.Event()
    pre_cancel.set()
    with pytest.raises(CancelledError) as pre_err:
        check_cancelled(pre_cancel, "parado antes")
    assert pre_err.value.code == ErrorCode.REQUEST_CANCELLED

    with pytest.raises(CancelledError) as batch_pre_err:
        run_batch([1, 2, 3], lambda x, _i: x, cancel_event=pre_cancel)
    assert batch_pre_err.value.code == ErrorCode.REQUEST_CANCELLED

    # 2) Mid-flight cancel triggered during progress callback
    mid_cancel = threading.Event()
    processed: list[int] = []

    def on_progress(pct: float, _msg: str, _stage: str | None) -> None:
        if pct >= 25.0:
            mid_cancel.set()

    with pytest.raises(CancelledError) as mid_err:
        run_batch(
            [1, 2, 3, 4],
            lambda x, _i: processed.append(x) or x,
            emit_progress=on_progress,
            cancel_event=mid_cancel,
        )
    assert mid_err.value.code == ErrorCode.REQUEST_CANCELLED
    assert processed == [1]

    # 3) CancelledError raised inside item handler propagates immediately
    def cancel_inside(x: int, _i: int) -> int:
        if x == 2:
            raise CancelledError("cancelado no item 2")
        return x

    with pytest.raises(CancelledError, match="item 2"):
        run_batch([1, 2, 3], cancel_inside)


def test_run_batch_empty_input() -> None:
    events: list[float] = []
    res = run_batch([], lambda x, _i: x, emit_progress=lambda p, _m, _s: events.append(p))
    assert res["results"] == []
    assert res["errors"] == []
    assert res["summary"]["total"] == 0
    assert res["summary"]["succeeded"] == 0
    assert res["summary"]["failed"] == 0
    assert events == [0.0, 100.0]
