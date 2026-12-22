"""Focused tests for i(t) parsing, analysis, RPC behavior, laziness, and export."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from engine.protocol import CancelledError
from engine.plugins.i_t.analysis import analyze_time_series
from engine.plugins.i_t.parser import parse_time_current_bytes
from engine.plugins.i_t.plugin import handle_action

REPO_ROOT = Path(__file__).resolve().parent.parent
DATASET_SCHEMA = json.loads((REPO_ROOT / "schemas" / "dataset.schema.json").read_text(encoding="utf-8"))


def _emit(_percent: float, _message: str, _stage: str | None = None) -> None:
    return None


def _decay_series() -> tuple[list[float], list[float]]:
    time_s = np.linspace(0, 10, 61)
    current_a = 2e-3 + 8e-3 * np.exp(-time_s / 2)
    return time_s.tolist(), current_a.tolist()


def test_parser_converts_time_and_current_units_and_matches_dataset_schema() -> None:
    raw = (
        "Instrument: potentiostat\n"
        "Time (ms);Current (µA)\n"
        "0,0;10,0\n"
        "100,0;6,0\n"
        "200,0;4,0\n"
        "300,0;3,0\n"
    ).encode("utf-8-sig")
    dataset = parse_time_current_bytes(raw, "sample.asc")
    Draft202012Validator(DATASET_SCHEMA).validate(dataset)
    series = {item["name"]: item for item in dataset["series"]}
    assert series["time"]["values"] == pytest.approx([0, 0.1, 0.2, 0.3])
    assert series["current"]["values"] == pytest.approx([10e-6, 6e-6, 4e-6, 3e-6])
    assert dataset["metadata"]["source_time_unit"] == "ms"
    assert dataset["metadata"]["normalized_current_unit"] == "A"


def test_analysis_detects_step_and_recovers_exponential_decay() -> None:
    before = np.full(10, 0.01)
    time_after = np.linspace(0.1, 5, 40)
    after = 0.002 + 0.008 * np.exp(-time_after / 1.2)
    current = np.concatenate([before, after]).tolist()
    time_s = np.concatenate([np.linspace(0, 0.09, 10), time_after + 0.1]).tolist()
    result = analyze_time_series(time_s, current)
    assert result["units"] == {"time": "s", "current": "A", "charge": "C"}
    assert result["steps"]
    assert result["metrics"]["step_count"] >= 1
    assert result["transients"]
    exponential = next(fit for fit in result["transients"][0]["fits"] if fit["model"] == "exponential")
    assert exponential["parameters"]["tau_s"] == pytest.approx(1.2, rel=0.08)
    assert result["metrics"]["charge_c"] > 0


def test_analysis_fits_cottrell_decay_when_present() -> None:
    time_s = np.linspace(0.01, 8, 80)
    current_a = 0.001 + 0.01 / np.sqrt(time_s + 0.05)
    result = analyze_time_series(time_s.tolist(), current_a.tolist())
    cottrell = [
        fit
        for transient in result["transients"]
        for fit in transient["fits"]
        if fit["model"] == "cottrell"
    ]
    assert cottrell
    assert max(fit["r_squared"] for fit in cottrell) > 0.99


def test_batch_progress_and_cancel_code_32001() -> None:
    time_s, current_a = _decay_series()
    params = {"items": [{"name": "one", "time_s": time_s, "current_a": current_a}]}
    progress: list[float] = []
    result = handle_action("batch_process", params, lambda pct, *_: progress.append(pct), threading.Event())
    assert result["summary"]["succeeded"] == 1
    assert progress[0] == 0
    assert progress[-1] == 100

    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(CancelledError) as exc:
        handle_action("batch_process", params, _emit, cancelled)
    assert exc.value.code == -32001


def test_plugin_imports_stay_lazy_and_prepare_action_is_thread_safe() -> None:
    lazy_code = (
        "import sys; "
        "import engine.plugins.i_t.plugin; "
        "import engine.plugins.i_t.parser; "
        "import engine.plugins.i_t.analysis; "
        "import engine.plugins.i_t.plotting; "
        "blocked=('matplotlib','numpy','scipy','pandas'); "
        "assert not [name for name in blocked if name in sys.modules]"
    )
    lazy = subprocess.run([sys.executable, "-c", lazy_code], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert lazy.returncode == 0, lazy.stdout + lazy.stderr

    prepare_code = (
        "from concurrent.futures import ThreadPoolExecutor; "
        "from engine.plugins.i_t.plugin import prepare_action; "
        "actions=['parse_files','analyze_time_series','export_figure','batch_process']*3; "
        "pool=ThreadPoolExecutor(max_workers=8); "
        "list(pool.map(prepare_action, actions)); pool.shutdown();"
    )
    prepared = subprocess.run([sys.executable, "-c", prepare_code], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr


def test_unit_export_overwrites_atomically_and_cleans_temporary_file(tmp_path: Path) -> None:
    time_s, current_a = _decay_series()
    target = tmp_path / "it.png"
    target.write_bytes(b"old")
    result: dict[str, Any] = handle_action(
        "export_figure",
        {
            "output_path": str(target),
            "series": [{"label": "sample", "time_s": time_s, "current_a": current_a}],
        },
        _emit,
        threading.Event(),
    )
    assert result["output_path"] == str(target)
    assert target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))
